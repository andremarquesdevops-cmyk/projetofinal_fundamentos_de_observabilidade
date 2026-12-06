"""pagamentos-api: simula um gateway de pagamento (com lentidão, recusa e falha de propósito)."""
import os
import random
import time
import uuid

from flask import Flask, jsonify, request
from opentelemetry.trace import Status, StatusCode
from prometheus_client import Counter, Histogram

from observability import init_observability, tracer

app = Flask(__name__)
log = init_observability(app)
tr = tracer()

TAXA_RECUSA = float(os.getenv("TAXA_RECUSA", "0.08"))
TAXA_FALHA = float(os.getenv("TAXA_FALHA", "0.05"))

COBRANCAS = Counter("pagamentos_cobrancas_total", "Cobranças por resultado", ["resultado"])
VALOR_APROVADO = Counter("pagamentos_valor_aprovado_reais_total", "Total aprovado em R$")
LATENCIA_GATEWAY = Histogram(
    "pagamentos_gateway_latencia_seconds",
    "Latência do gateway externo",
    buckets=(0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2),
)


@app.post("/cobrancas")
def cobrar():
    body = request.get_json(silent=True) or {}
    cliente = body.get("cliente", "anonimo")
    valor = float(body.get("valor", 0))

    with tr.start_as_current_span("antifraude") as span:
        score = round(random.random(), 3)
        span.set_attribute("cliente.id", cliente)
        span.set_attribute("pagamento.valor", valor)
        span.set_attribute("antifraude.score", score)
        time.sleep(random.uniform(0.01, 0.05))
        if valor > 80 and score > 0.7:
            span.add_event("suspeita_fraude", {"score": score})

    with tr.start_as_current_span("gateway_externo") as span:
        span.set_attribute("pagamento.gateway", "pagafacil")
        span.set_attribute("pagamento.valor", valor)

        inicio = time.perf_counter()
        if random.random() < 0.07:
            time.sleep(random.uniform(0.8, 1.6))  # gateway lento
        else:
            time.sleep(random.uniform(0.05, 0.3))
        LATENCIA_GATEWAY.observe(time.perf_counter() - inicio)

        sorteio = random.random()

        if sorteio < TAXA_FALHA:
            COBRANCAS.labels("erro").inc()
            span.set_status(Status(StatusCode.ERROR, "timeout no gateway"))
            span.add_event("gateway_timeout")
            log.error("gateway de pagamento indisponível", extra={"cliente": cliente, "valor": valor})
            return jsonify(erro="gateway indisponível"), 500

        if sorteio < TAXA_FALHA + TAXA_RECUSA:
            motivo = random.choice(["saldo_insuficiente", "cartao_expirado", "suspeita_fraude"])
            COBRANCAS.labels("recusado").inc()
            span.set_attribute("pagamento.motivo_recusa", motivo)
            span.add_event("pagamento_recusado", {"motivo": motivo})
            log.warning("pagamento recusado", extra={"cliente": cliente, "valor": valor, "motivo": motivo})
            return jsonify(status="recusado", motivo=motivo), 402

        cobranca_id = uuid.uuid4().hex[:12]
        COBRANCAS.labels("aprovado").inc()
        VALOR_APROVADO.inc(valor)
        span.set_attribute("pagamento.cobranca_id", cobranca_id)
        log.info("pagamento aprovado", extra={"cliente": cliente, "valor": valor, "cobranca_id": cobranca_id})
        return jsonify(status="aprovado", cobranca_id=cobranca_id), 201
