"""pedidos-api: recebe os pedidos e chama estoque e pagamentos."""
import itertools
import os
import threading
import time

import requests
from flask import Flask, jsonify, request
from opentelemetry.trace import Status, StatusCode
from prometheus_client import Counter, Histogram

from observability import init_observability, tracer

app = Flask(__name__)
log = init_observability(app)
tr = tracer()

ESTOQUE_URL = os.getenv("ESTOQUE_URL", "http://estoque-api:8000")
PAGAMENTOS_URL = os.getenv("PAGAMENTOS_URL", "http://pagamentos-api:8000")
TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "3"))

CARDAPIO = {
    "espresso": 6.50,
    "cappuccino": 9.90,
    "latte": 11.00,
    "mocha": 12.50,
    "pao-de-queijo": 5.00,
    "croissant": 8.75,
}

PEDIDOS = Counter("cafeteria_pedidos_total", "Pedidos por resultado", ["item", "resultado"])
VALOR_PEDIDO = Histogram("cafeteria_pedido_valor_reais", "Valor dos pedidos aprovados", buckets=(5, 10, 20, 30, 50, 75, 100))
CHAMADAS = Counter("cafeteria_dependencia_chamadas_total", "Chamadas para outros serviços", ["dependencia", "resultado"])

pedidos = {}
ids = itertools.count(1)
lock = threading.Lock()


def registrar(span, item, resultado):
    PEDIDOS.labels(item, resultado).inc()
    span.set_attribute("pedido.resultado", resultado)


@app.get("/cardapio")
def cardapio():
    r = requests.get(f"{ESTOQUE_URL}/estoque", timeout=TIMEOUT)
    r.raise_for_status()
    estoque = r.json()["itens"]
    itens = [{"item": nome, "preco": preco, "disponivel": estoque.get(nome, 0) > 0} for nome, preco in CARDAPIO.items()]
    return jsonify(itens=itens)


@app.post("/pedidos")
def criar_pedido():
    body = request.get_json(silent=True) or {}
    item = body.get("item")
    qtd = body.get("quantidade", 1)
    cliente = body.get("cliente", "anonimo")

    with tr.start_as_current_span("validar_pedido") as span:
        span.set_attribute("pedido.item", str(item))
        span.set_attribute("pedido.quantidade", qtd if isinstance(qtd, int) else -1)
        span.set_attribute("cliente.id", cliente)

        erros = []
        if item not in CARDAPIO:
            erros.append(f"item '{item}' não existe no cardápio")
        if not isinstance(qtd, int) or not 1 <= qtd <= 10:
            erros.append("quantidade deve ser inteiro entre 1 e 10")

        if erros:
            span.add_event("pedido_invalido", {"erros": erros})
            span.set_status(Status(StatusCode.ERROR, "pedido inválido"))
            registrar(span, str(item), "invalido")
            log.warning("pedido rejeitado na validação", extra={"cliente": cliente, "item": item, "erros": erros})
            return jsonify(erro="pedido inválido", detalhes=erros), 400

    valor = round(CARDAPIO[item] * qtd, 2)

    with tr.start_as_current_span("processar_pedido") as span:
        span.set_attribute("pedido.item", item)
        span.set_attribute("pedido.quantidade", qtd)
        span.set_attribute("pedido.valor", valor)
        span.set_attribute("cliente.id", cliente)

        # reserva no estoque
        r = requests.post(f"{ESTOQUE_URL}/reservas", json={"item": item, "quantidade": qtd}, timeout=TIMEOUT)
        if r.status_code == 409:
            CHAMADAS.labels("estoque", "sem_estoque").inc()
            span.add_event("sem_estoque", {"item": item, "quantidade": qtd})
            registrar(span, item, "sem_estoque")
            log.warning("pedido recusado: sem estoque", extra={"cliente": cliente, "item": item, "quantidade": qtd})
            return jsonify(erro="item esgotado", item=item), 409
        r.raise_for_status()
        CHAMADAS.labels("estoque", "ok").inc()
        reserva_id = r.json()["reserva_id"]
        span.add_event("estoque_reservado", {"reserva.id": reserva_id})

        # pagamento: se o gateway der 5xx tenta mais uma vez
        pagamento = None
        for tentativa in (1, 2):
            p = requests.post(f"{PAGAMENTOS_URL}/cobrancas", json={"cliente": cliente, "valor": valor}, timeout=TIMEOUT)
            if p.status_code < 500:
                pagamento = p
                break
            CHAMADAS.labels("pagamentos", "erro").inc()
            span.add_event("pagamento_falhou", {"tentativa": tentativa, "http.status_code": p.status_code})
            log.warning("falha no gateway de pagamento", extra={"tentativa": tentativa, "status": p.status_code})
            time.sleep(0.1)

        if pagamento is None:
            liberar_reserva(reserva_id)
            span.set_status(Status(StatusCode.ERROR, "gateway de pagamento indisponível"))
            registrar(span, item, "erro_pagamento")
            log.error("pedido falhou: gateway de pagamento indisponível", extra={"cliente": cliente, "valor": valor})
            return jsonify(erro="pagamento indisponível, tente novamente"), 502

        if pagamento.status_code == 402:
            CHAMADAS.labels("pagamentos", "recusado").inc()
            liberar_reserva(reserva_id)
            span.add_event("pagamento_recusado", {"motivo": pagamento.json().get("motivo", "")})
            registrar(span, item, "pagamento_recusado")
            log.warning("pedido recusado: pagamento negado", extra={"cliente": cliente, "valor": valor})
            return jsonify(erro="pagamento recusado"), 402

        CHAMADAS.labels("pagamentos", "ok").inc()

        with lock:
            pedido_id = next(ids)
            pedidos[pedido_id] = {
                "id": pedido_id,
                "cliente": cliente,
                "item": item,
                "quantidade": qtd,
                "valor": valor,
                "reserva_id": reserva_id,
                "cobranca_id": pagamento.json()["cobranca_id"],
                "status": "confirmado",
            }

        span.set_attribute("pedido.id", pedido_id)
        span.add_event("pedido_confirmado", {"pedido.id": pedido_id})
        registrar(span, item, "confirmado")
        VALOR_PEDIDO.observe(valor)
        log.info("pedido confirmado", extra={"pedido_id": pedido_id, "cliente": cliente, "item": item, "quantidade": qtd, "valor": valor})
        return jsonify(pedidos[pedido_id]), 201


def liberar_reserva(reserva_id):
    # pagamento não passou, devolve o item pro estoque
    with tr.start_as_current_span("compensar_reserva") as span:
        span.set_attribute("reserva.id", reserva_id)
        try:
            requests.delete(f"{ESTOQUE_URL}/reservas/{reserva_id}", timeout=TIMEOUT)
            log.info("reserva devolvida ao estoque", extra={"reserva_id": reserva_id})
        except requests.RequestException:
            span.set_status(Status(StatusCode.ERROR, "falha ao compensar reserva"))
            log.exception("falha ao devolver reserva", extra={"reserva_id": reserva_id})


@app.get("/pedidos/<int:pedido_id>")
def obter_pedido(pedido_id):
    pedido = pedidos.get(pedido_id)
    if not pedido:
        log.info("pedido não encontrado", extra={"pedido_id": pedido_id})
        return jsonify(erro="pedido não encontrado"), 404
    return jsonify(pedido)


@app.get("/pedidos")
def listar_pedidos():
    return jsonify(total=len(pedidos), ultimos=list(pedidos.values())[-20:])


@app.errorhandler(requests.RequestException)
def dependencia_fora(exc):
    log.exception("erro ao chamar serviço dependente")
    return jsonify(erro="serviço dependente indisponível"), 503
