# Cafeteria - Projeto Final de Fundamentos de Observabilidade

Grupo:
- André Felipe Marques da Silva - afms2@cesar.school
- Jackson Silva - jms10@cesar.school
- Matheus Barros - mprb@cesar.school

App em Flask com 3 serviços (`pedidos-api`, `estoque-api`, `pagamentos-api`) instrumentado com logs, métricas e traces, junto com Grafana, Loki, Alloy, Tempo e Prometheus.

```
                ┌─ logs (stdout)      → Alloy → Loki ──┐
apps Flask ─────┼─ traces (OTLP)      → Alloy → Tempo ─┼─→ Grafana
                └─ métricas (/metrics) ← Prometheus ───┘
```

A explicação da stack (arquitetura, caminho dos sinais, decisões) está em [docs/como-a-stack-funciona.md](docs/como-a-stack-funciona.md).

## Subindo

Precisa de Docker com Compose v2 e das portas 3000, 8080, 9090 e 12345 livres.

```bash
docker compose up -d --build
```

Em uns 30s tudo sobe e o `loadgen` já começa a gerar tráfego. Para ver os containers:

```bash
docker compose ps
```

Para derrubar:

```bash
docker compose down -v
```

Não tem `.env`, toda a configuração está no `compose.yaml`.

## Gerando tráfego

O serviço `loadgen` já faz ~4 req/s sozinho (dá pra mudar com a env `RPS` no compose). Ele mistura pedidos válidos, inválidos (400), pedidos que não existem (404), e o próprio app gera itens esgotados (409), pagamentos recusados (402) e falhas do gateway (502).

Se quiser mandar mais coisa na mão:

```bash
./scripts/gerar-trafego.sh        # 100 pedidos
./scripts/gerar-trafego.sh 500
```

Ou com curl:

```bash
curl http://localhost:8080/cardapio
curl -X POST http://localhost:8080/pedidos -H 'Content-Type: application/json' \
     -d '{"item":"latte","quantidade":2,"cliente":"teste"}'
curl http://localhost:8080/pedidos/1
```

## Grafana

http://localhost:3000, usuário `admin` e senha `admin` (também abre sem login, só pra visualização).

Os datasources e o dashboard já sobem configurados.

Onde olhar:

- **Dashboard**: é a home, "Cafeteria — RED & Observabilidade" (pasta Cafeteria). Tem taxa, erros e latência por serviço, métricas de negócio, logs, mapa de serviços e traces lentos/com erro.
- **Métricas** (Explore > Prometheus):
  - `sum by (service, route) (rate(http_requests_total[1m]))`
  - `histogram_quantile(0.95, sum by (le, service) (rate(http_request_duration_seconds_bucket[1m])))`
  - `rate(cafeteria_pedidos_total[1m])`
- **Logs** (Explore > Loki):
  - `{service="pedidos-api"} | json`
  - `{service=~".+", level="error"}`
  - abrindo uma linha aparece o botão "Ver trace no Tempo"
- **Traces** (Explore > Tempo):
  - `{resource.service.name="pedidos-api" && name="POST /pedidos"}`
  - `{status=error}`
  - no span tem o botão "Logs for this span"
  - aba Service Graph mostra o mapa dos serviços

Outros links:
- Prometheus targets: http://localhost:9090/targets
- Alloy: http://localhost:12345
- App: http://localhost:8080/cardapio e http://localhost:8080/metrics

## Estrutura

```
compose.yaml
apps/
  Dockerfile              mesma imagem pros 3 serviços
  common/observability.py logs, métricas e traces
  pedidos/app.py
  estoque/app.py
  pagamentos/app.py
  loadgen/
alloy/config.alloy
loki/loki.yaml
tempo/tempo.yaml
prometheus/prometheus.yml
grafana/provisioning/     datasources e provider do dashboard
grafana/dashboards/       dashboard RED
scripts/gerar-trafego.sh
docs/                     documento da entrega
evidencias/               prints
```

## Problemas comuns

- `port is already allocated`: alguma outra stack (a da aula, por exemplo) está usando as portas. Dá `docker compose down` nela antes.
- Sem logs no Loki: ver em http://localhost:12345 se o `loki.source.docker` está ok (ele precisa do `/var/run/docker.sock`).
- Dashboard vazio logo depois de subir: esperar 1 minuto, as queries usam `rate(...[1m])`.
