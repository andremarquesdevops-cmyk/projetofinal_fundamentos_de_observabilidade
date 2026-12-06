# Projeto Final - Fundamentos de Observabilidade

Grupo:
- André Felipe Marques da Silva - afms2@cesar.school
- Jackson Silva - jms10@cesar.school
- Matheus Barros - mprb@cesar.school

Não usamos o app da Aula 6. Fizemos uma aplicação nova em Flask com 3 serviços, para ter um trace passando por mais de um serviço.

## 1. Como o app funciona

É um sistema de pedidos de uma cafeteria, separado em 3 APIs Flask (rodando com gunicorn):

- **pedidos-api**: é a entrada. Recebe o pedido e chama os outros dois serviços. Rotas: `GET /cardapio`, `POST /pedidos`, `GET /pedidos`, `GET /pedidos/<id>`.
- **estoque-api**: guarda o saldo de cada item, faz e cancela reservas. A cada 45s uma thread repõe o estoque. Rotas: `GET /estoque`, `POST /reservas`, `DELETE /reservas/<id>`.
- **pagamentos-api**: simula um gateway de pagamento. Rota: `POST /cobrancas`.

Fluxo do `POST /pedidos`:

1. valida item e quantidade (400 se inválido)
2. chama `POST /reservas` no estoque (409 se o item esgotou)
3. chama `POST /cobrancas` no pagamentos
   - se der 500, tenta mais uma vez; se falhar de novo, responde 502
   - se for recusado, responde 402
4. se o pagamento não passou, chama `DELETE /reservas/<id>` para devolver o item
5. se deu tudo certo, responde 201

Deixamos o app com problemas de propósito, para ter o que observar: o pagamento recusa ~8% e falha ~5% das vezes, às vezes o gateway demora mais de 1s, ~5% das "consultas ao banco" do estoque ficam lentas e os itens acabam entre uma reposição e outra.

O serviço `loadgen` fica mandando ~4 req/s, misturando pedidos válidos, inválidos, consultas a pedidos que não existem etc.

Os 3 serviços usam a mesma imagem (`apps/Dockerfile`, o build-arg `APP` escolhe o código) e o mesmo módulo `apps/common/observability.py`, que configura logs, métricas e traces igual para todos.

## 2. Arquitetura

```mermaid
flowchart LR
    LG[loadgen] -->|HTTP| PED[pedidos-api]
    PED -->|HTTP + traceparent| EST[estoque-api]
    PED -->|HTTP + traceparent| PAG[pagamentos-api]

    PED & EST & PAG -. "stdout (lido pelo docker.sock)" .-> ALLOY[Alloy]
    PED & EST & PAG -- "OTLP/HTTP :4318" --> ALLOY
    ALLOY -- "HTTP push" --> LOKI[(Loki)]
    ALLOY -- "OTLP/gRPC :4317" --> TEMPO[(Tempo)]
    PROM[(Prometheus)] -- "scrape /metrics :8000" --> PED & EST & PAG
    TEMPO -- "remote_write" --> PROM

    GRAF[Grafana] --> PROM
    GRAF --> LOKI
    GRAF --> TEMPO
```

Caso o Mermaid não renderize:

```
loadgen -> pedidos-api -> estoque-api
                       -> pagamentos-api

apps --stdout--> Docker --docker.sock--> Alloy --push HTTP--> Loki --------+
apps --OTLP/HTTP :4318--> Alloy --OTLP/gRPC :4317--> Tempo ----------------+--> Grafana :3000
apps <--GET /metrics :8000 a cada 5s-- Prometheus <--remote_write-- Tempo -+
```

Todos os containers ficam na rede `cafeteria-obs` e se acham pelo nome do serviço. No host só expomos o Grafana (3000), o pedidos-api (8080), o Prometheus (9090) e a UI do Alloy (12345).

## 3. Responsabilidades

| Componente | Logs | Métricas | Traces |
|---|---|---|---|
| Apps Flask | geram (JSON no stdout) | geram e expõem em `/metrics` | geram (SDK OpenTelemetry) e enviam via OTLP |
| Alloy | coleta pelo docker.sock e manda pro Loki | - | recebe OTLP e repassa pro Tempo |
| Loki | guarda | - | - |
| Prometheus | - | coleta (scrape) e guarda | - |
| Tempo | - | gera métricas de service graph a partir dos spans | guarda |
| Grafana | mostra | mostra | mostra |

## 4. Caminho de cada sinal

### Log

1. O código faz `log.info("pedido confirmado", extra={...})`.
2. O `JsonFormatter` gera uma linha JSON e coloca o `trace_id` e o `span_id` do span atual:
   ```json
   {"ts":"2026-12-06T15:07:41.869+00:00","level":"info","service":"pedidos-api","logger":"pedidos-api","msg":"pedido confirmado","trace_id":"780f7cc25b46e28aff0197527ae0635e","span_id":"5e6eae1220a38336","pedido_id":6,"cliente":"cliente-034","item":"mocha","quantidade":2,"valor":25.0}
   ```
3. A linha vai pro stdout e o Docker guarda.
4. O Alloy descobre pelo `docker.sock` os containers com label `logging=alloy` (e do nosso projeto do compose), transforma o label `service` do compose em label do Loki, faz parse do JSON, usa o `ts` como timestamp, coloca o `level` como label e faz push HTTP pra `loki:3100/loki/api/v1/push`.
5. No Grafana consulta com LogQL, por exemplo `{service="pedidos-api", level="error"} | json`.

### Métrica

1. Em toda requisição um `after_request` incrementa `http_requests_total{method,route,status}` e registra a duração em `http_request_duration_seconds{method,route}`. As métricas de negócio são atualizadas no próprio código das rotas.
2. Cada serviço expõe as métricas em `GET /metrics` na porta 8000.
3. O Prometheus faz o scrape (pull) a cada 5s dos 3 serviços e adiciona o label `service`.
4. No Grafana consulta com PromQL, por exemplo `histogram_quantile(0.95, sum by (le, service) (rate(http_request_duration_seconds_bucket[1m])))`.

O Prometheus também faz scrape do Alloy, Loki, Tempo e dele mesmo, e recebe via remote_write as métricas que o Tempo gera (`traces_service_graph_*`).

### Trace

1. O `FlaskInstrumentor` cria um span para cada requisição. Se a requisição chega com o header `traceparent`, ele continua o mesmo trace.
2. Nas rotas criamos spans manuais (`validar_pedido`, `processar_pedido`, `reservar_item`, `antifraude`, `gateway_externo`...).
3. O `RequestsInstrumentor` cria um span para cada chamada HTTP de saída e coloca o `traceparent` no header. É isso que faz o trace continuar no estoque e no pagamentos.
4. O `BatchSpanProcessor` junta os spans e o exporter OTLP manda via HTTP pra `alloy:4318/v1/traces` (configurado pela env `OTEL_EXPORTER_OTLP_ENDPOINT`).
5. O Alloy recebe, faz batch e manda via OTLP/gRPC pra `tempo:4317`.
6. No Grafana consulta com TraceQL, por exemplo `{resource.service.name="pedidos-api" && status=error}`.

Um trace de `POST /pedidos` que pegamos no Tempo (11 spans, 3 serviços):

```
pedidos-api     POST /pedidos                  340.2ms
pedidos-api       validar_pedido                 0.0ms
pedidos-api       processar_pedido             338.1ms
pedidos-api         POST                        38.3ms
estoque-api           POST /reservas            34.2ms
estoque-api             reservar_item           32.5ms
estoque-api               db UPDATE estoque     31.7ms
pedidos-api         POST                       297.4ms
pagamentos-api        POST /cobrancas          293.5ms
pagamentos-api          antifraude              29.0ms
pagamentos-api          gateway_externo        262.6ms
```

### Resumo

| Sinal | App -> coletor | Coletor -> backend | Grafana lê de |
|---|---|---|---|
| Logs | stdout, Alloy lê via docker.sock | push HTTP pro Loki :3100 | Loki :3100 (LogQL) |
| Métricas | - | pull: Prometheus busca `/metrics` :8000 | Prometheus :9090 (PromQL) |
| Traces | push OTLP/HTTP pro Alloy :4318 | push OTLP/gRPC pro Tempo :4317 | Tempo :3200 (TraceQL) |

## 5. Decisões de instrumentação

### Logs

- Usamos JSON, uma linha por evento, para dar pra filtrar qualquer campo com `| json` no Loki.
- Toda linha gerada dentro de uma requisição tem `trace_id` e `span_id`. Geramos o JSON sem espaço depois do `:` para sair `"trace_id":"..."`, que é o formato que a regex do derivedFields espera.
- Cada requisição gera um log de acesso com método, rota, status e duração. O nível depende do status: info para 2xx, warn para 4xx e error para 5xx. Desligamos o access log do gunicorn porque ele não tem o trace_id.
- Logamos os eventos de negócio com os dados importantes em campos: pedido confirmado, pagamento recusado (com o motivo), estoque insuficiente/baixo, reserva devolvida, estoque reposto.
- Quando uma dependência falha logamos com o stack trace.
- Não logamos `/metrics` e `/health` porque o Prometheus e o healthcheck chamam o tempo todo.
- Só o `level` vira label no Loki. O `trace_id` fica na linha, porque como label ele criaria um stream por requisição.
- Usamos `warn` em vez de `warning` porque é o que o Grafana reconhece como nível.

### Métricas

Para o RED (rate, errors, duration) usamos as mesmas métricas nos 3 serviços:

- `http_requests_total{method, route, status}` (counter): taxa de requisições e de erros
- `http_request_duration_seconds{method, route}` (histogram): latência p50/p95/p99

Algumas escolhas:
- O label `route` usa o template da rota (`/pedidos/<int:pedido_id>`) e não o path, senão cada id viraria uma série nova.
- Usamos histogram e não summary para poder agregar os percentis no PromQL. Os buckets vão de 10ms a 5s, que cobre a latência do app.
- Cada observação leva um exemplar com o `trace_id`, para conseguir ir do gráfico de latência direto pro trace.

Métricas de negócio:
- `cafeteria_pedidos_total{item, resultado}`: quantos pedidos foram confirmados, inválidos, sem estoque, recusados ou com erro. Um 402 ou 409 não é erro do sistema, mas é importante pro negócio.
- `cafeteria_pedido_valor_reais`: distribuição do valor dos pedidos.
- `cafeteria_dependencia_chamadas_total{dependencia, resultado}`: como estão as chamadas para estoque e pagamentos, vistas pelo pedidos-api (inclui os retries).
- `estoque_disponivel_unidades{item}`: saldo atual, ajuda a entender os 409.
- `estoque_reservas_total` e `estoque_reposicoes_total`.
- `pagamentos_cobrancas_total{resultado}`: aprovadas, recusadas e com erro.
- `pagamentos_gateway_latencia_seconds`: latência só do gateway, separada da latência da requisição.

### Traces

- A auto-instrumentação de Flask e requests cobre as requisições que entram e saem e já faz a propagação do `traceparent`.
- Criamos spans manuais nas partes onde queríamos ver o tempo separado:
  - `validar_pedido` e `processar_pedido` no pedidos-api
  - `compensar_reserva`, para aparecer quando a reserva é devolvida
  - `reservar_item` e `db UPDATE/SELECT estoque`, para ver o tempo de "banco"
  - `antifraude` e `gateway_externo`, para separar o tempo do gateway
  - `repor_estoque`, que roda fora de requisição (thread)
- Atributos que usamos para filtrar no TraceQL: `pedido.item`, `pedido.valor`, `pedido.id`, `pedido.resultado`, `cliente.id`, `reserva.id`, `pagamento.motivo_recusa`, `antifraude.score`, entre outros. Exemplo: `{span.pedido.resultado="pagamento_recusado"}`.
- Eventos nos spans: `pedido_invalido`, `sem_estoque`, `estoque_reservado`, `pagamento_falhou` (com o número da tentativa, então o retry aparece no trace), `pagamento_recusado`, `pedido_confirmado`, `gateway_timeout`, `consulta_lenta`.
- Quando algo falha marcamos o span com status de erro, para a busca `{status=error}` funcionar.
- O `service.name` é igual ao label `service` do compose, que é o que faz o botão de logs no trace funcionar.
- Usamos sampling de 100% (`parentbased_always_on`) porque o volume é baixo.
- `/metrics` e `/health` não geram trace.

## 6. Correlação entre os sinais

Configurada em `grafana/provisioning/datasources/datasources.yaml`:

- **Log -> trace**: `derivedFields` no Loki com a regex `"trace_id":"(\w+)"`. Cada linha de log ganha o botão "Ver trace no Tempo".
- **Trace -> logs**: `tracesToLogsV2` no Tempo. O botão "Logs for this span" busca no Loki os logs com aquele trace_id e o mesmo `service`.
- **Métrica -> trace**: exemplars. No painel de latência aparecem pontos que abrem o trace.
- **Trace -> métricas**: `tracesToMetrics`, abre a taxa e o p95 do serviço.
- **Service graph**: o Tempo gera as métricas de service graph e o Grafana mostra o mapa `user -> pedidos-api -> estoque-api / pagamentos-api`.

Exemplo de uso: o p99 sobe no dashboard, clica num exemplar, o trace mostra o `gateway_externo` com 1,4s, e pelo "Logs for this span" dá pra ver os logs dos 3 serviços daquela requisição.

## 7. Itens de complexidade

- Mais de um serviço com context propagation: um trace passa por `pedidos-api`, `estoque-api` e `pagamentos-api`.
- Dashboard provisionado ("Cafeteria — RED & Observabilidade", abre como home do Grafana): RED por serviço, métricas de negócio, logs, mapa de serviços e traces lentos/com erro.
- Correlação entre logs, traces e métricas (seção 6).
- Spans manuais com atributos e eventos (seção 5).

## 8. Evidências

Os prints estão na pasta [`evidencias/`](../evidencias/):

- `docker-compose-ps.png` (e `.txt`): todos os serviços rodando
- `grafana-dashboard.png`: dashboard com as métricas
- `grafana-metricas-prometheus.png`: Explore com Prometheus
- `grafana-logs-loki.png`: Explore com Loki, com o link para o trace
- `grafana-trace-tempo.png`: trace passando pelos 3 serviços
- `grafana-service-graph.png`: mapa de serviços do Tempo
