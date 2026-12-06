# Evidências

Prints tirados com a stack rodando (`docker compose up -d --build`) e o loadgen gerando tráfego.

- `docker-compose-ps.png` / `docker-compose-ps.txt`: todos os serviços de pé
- `grafana-dashboard.png`: dashboard RED (métricas, logs, mapa de serviços e traces)
- `grafana-metricas-prometheus.png`: Explore com Prometheus, requisições por serviço e rota
- `grafana-logs-loki.png`: Explore com Loki, logs JSON com trace_id e o link pro trace
- `grafana-trace-tempo.png`: trace de um POST /pedidos passando pelos 3 serviços
- `grafana-service-graph.png`: service graph gerado pelo Tempo
