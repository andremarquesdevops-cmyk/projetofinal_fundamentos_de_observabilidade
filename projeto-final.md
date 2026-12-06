# Projeto Final: Fundamentos de Observabilidade

## Contexto

> *Você entrou como engenharia de plataforma em um time que herdou uma aplicação sem nenhuma observabilidade. Ninguém sabe o que acontece lá dentro: quando algo fica lento ou quebra, a única saída é adivinhar. Sua missão é dar visibilidade a esse sistema: instrumentar os três pilares, subir a stack de observabilidade e deixar o time capaz de enxergar o que antes era invisível.*

- Grupos de até **5 pessoas**
- Entrega na **semana seguinte à última aula**, via atividade no **Google Classroom**
- Vale **75% da nota final da disciplina**
- **Não há apresentação em aula**

---

## O Resultado Esperado

Com **um único `docker compose up`**, a aplicação e toda a stack de observabilidade sobem e funcionam como esperado:

```
                ┌─ logs (stdout)  → Alloy → Loki ──────┐
aplicação ──────┼─ traces (OTLP)  → Alloy → Tempo ─────┼─→ Grafana
                └─ métricas (/metrics) ← Prometheus ───┘
```

- **Logs**: a aplicação escreve logs, o **Alloy** coleta e envia ao **Loki**
- **Traces**: o grupo instrumenta a aplicação com **OpenTelemetry**, e os traces chegam ao **Tempo** por OTLP, o protocolo do OpenTelemetry (recomendado: passando pelo Alloy, como nas aulas)
- **Métricas**: a aplicação expõe métricas e o **Prometheus** busca (scrape)
- **Grafana**: lê os três (Loki, Tempo e Prometheus já configurados como datasources, sem configuração manual depois de subir)

> **Dica**: a **Aula 6** faz exatamente isso, do zero, sobre o app da Aula 5. Se quiser, use a Aula 6 como base e repita os passos dela na aplicação do grupo.

### Partindo da Aula 6

Copie a pasta da prática da Aula 6 e, ao trocar a loja pelo app do grupo, confira:

- `compose.yaml`: o serviço do app mantém os labels `logging: "alloy"` (o Alloy coleta os logs) e `service`
- `OTEL_SERVICE_NAME` com o **mesmo valor** do label `service`: é o que faz o trace achar os logs
- `OTEL_EXPORTER_OTLP_ENDPOINT` apontando para o Alloy (porta 4318 em OTLP/HTTP ou 4317 em gRPC)
- `prometheus/prometheus.yml`: o target do app, com o nome do serviço no compose e a porta do `/metrics`
- O `trace_id` no log no formato que a regex do `derivedFields` procura (`"trace_id":"..."`), ou ajuste a regex
  - em outras linguagens, procure a instrumentação de log do OpenTelemetry: ela costuma colocar o `trace_id` na linha
- O painel `loja-red.json` usa `http_requests_total` e `http_request_duration_seconds` com o label `route`: se o app usar outros nomes, ajuste as queries

---

## Como Entregar

Envie pela atividade no **Google Classroom**:

- **Arquivo ZIP** com o repositório completo, ou
- **Link para o repositório**: se for privado, dê acesso ao professor antes da entrega

**Sobre o `.env` e secrets:** envie tudo que seja necessário para rodar o projeto. Se não for possível commitar o `.env`, envie-o separadamente via Classroom ou e-mail, ou inclua no `README.md` instruções claras de como criá-lo a partir de um `.env.example`.

---

## O que Entregar

**Repositório** contendo:

- O código da aplicação, **instrumentado** (logs, métricas e traces)
- Um `compose.yaml` (ou `docker-compose.yml`) que sobe **aplicação + stack de observabilidade**: Grafana, Loki, Alloy, Tempo e Prometheus
- Todos os arquivos de configuração da stack (Alloy, Prometheus, Tempo, Loki, provisioning do Grafana)
- Algo que gere tráfego na aplicação (script, serviço no compose ou passo a passo no `README.md`), para haver o que observar
- `README.md` com:
  - como subir tudo (`docker compose up` deve ser suficiente)
  - como gerar tráfego
  - como acessar o Grafana (URL, usuário e senha) e onde olhar cada sinal

**Documento** (Notion, Quip, PDF, Markdown...) explicando **como a stack funciona**:

1. **Arquitetura**: quais serviços existem e **quem fala com quem** (um diagrama ajuda muito)
2. **Responsabilidades**: qual componente é responsável pelo quê (quem gera, quem coleta, quem guarda, quem mostra cada sinal)
3. **Caminho de cada sinal**: como um log, uma métrica e um trace saem da aplicação e chegam ao Grafana (push ou pull, portas, protocolos)
4. **Decisões de instrumentação**: o que o grupo escolheu logar, medir e tracear, e por quê
5. (Requisito apenas se utilizar um app diferente) **Como o app funciona**: Ideia geral do que o código faz.

**Evidências** de que o grupo rodou tudo (no documento ou numa pasta do repositório):

- Screenshots do **Grafana** mostrando **métricas** (Prometheus), **logs** (Loki) e **traces** (Tempo) da aplicação
- Screenshot do `docker compose ps` com todos os serviços de pé

---

## Opções de Aplicação

| Opção | Descrição |
|-------|-----------|
| **App da Aula 6** | O mesmo app instrumentado em sala. Vale como base para quem quiser repetir a aula |
| **Apps utilizadas anteriormente** | Qualquer aplicação utilizada em outra disciplina, ou fora. |

---

## Critérios de Avaliação

Não basta entregar o repositório: o documento e as evidências também são obrigatórios. A nota é separada **por stack**, cada uma valendo **30%**:

| Stack | O que é avaliado |
|-------|------------------|
| **Métricas** | A aplicação expõe métricas, o Prometheus coleta e o Grafana mostra. Explicado no documento, com evidência |
| **Logs** | A aplicação gera logs úteis, o Alloy coleta, o Loki guarda e o Grafana mostra. Explicado no documento, com evidência |
| **Traces** | A aplicação tem instrumentação OpenTelemetry, os traces chegam ao Tempo e o Grafana mostra. Explicado no documento, com evidência |

**+10% de bônus por complexidade** (a nota do projeto não passa de 100%), por exemplo:

- Aplicação com mais de um serviço e **context propagation** entre eles (um trace atravessando os serviços)
- **Dashboard** provisionado no Grafana com os sinais relevantes (ex.: painel RED: taxa, erros e duração)
- **Correlação** entre os sinais configurada (ex.: do trace para os logs da mesma requisição pelo `trace_id`)
- Spans manuais com atributos e eventos úteis, além da auto-instrumentação

### Regras da avaliação

1. O professor vai rodar `docker compose up` na máquina dele, **sem modificar nada**. Se a stack não subir sem alguma modificação do professor no código ou na configuração, **a nota máxima do projeto passa a ser 50%**. 
2. Se for utilizado o App da aula 6, a nota de complexidade será 0, ou seja, o máximo que o grupo pode receber de nota é 90%.
3. Se não for entregue o documento de explicação, **a nota máxima do projeto passa a ser 50%**. 

