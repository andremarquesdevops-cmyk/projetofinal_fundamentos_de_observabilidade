"""estoque-api: saldo dos itens e reservas."""
import os
import random
import threading
import time
import uuid

from flask import Flask, jsonify, request
from opentelemetry.trace import Status, StatusCode
from prometheus_client import Counter, Gauge

from observability import init_observability, tracer

app = Flask(__name__)
log = init_observability(app)
tr = tracer()

ESTOQUE_INICIAL = {
    "espresso": 40,
    "cappuccino": 30,
    "latte": 25,
    "mocha": 15,
    "pao-de-queijo": 50,
    "croissant": 12,
}
REPOSICAO_SEGUNDOS = int(os.getenv("REPOSICAO_SEGUNDOS", "45"))

ESTOQUE = Gauge("estoque_disponivel_unidades", "Unidades disponíveis", ["item"])
RESERVAS = Counter("estoque_reservas_total", "Reservas por resultado", ["item", "resultado"])
REPOSICOES = Counter("estoque_reposicoes_total", "Reposições de estoque")

saldo = dict(ESTOQUE_INICIAL)
reservas = {}
lock = threading.Lock()


def atualizar_gauge():
    for item, qtd in saldo.items():
        ESTOQUE.labels(item).set(qtd)


def query_banco(operacao):
    # não tem banco de verdade, só simula a latência
    with tr.start_as_current_span(f"db {operacao}") as span:
        span.set_attribute("db.system", "inmemory")
        span.set_attribute("db.operation", operacao)
        if random.random() < 0.05:
            span.add_event("consulta_lenta")
            time.sleep(random.uniform(0.3, 0.8))
        else:
            time.sleep(random.uniform(0.005, 0.04))


@app.get("/estoque")
def listar():
    query_banco("SELECT estoque")
    with lock:
        return jsonify(itens=dict(saldo))


@app.post("/reservas")
def reservar():
    body = request.get_json(silent=True) or {}
    item = body.get("item")
    qtd = int(body.get("quantidade", 1))

    with tr.start_as_current_span("reservar_item") as span:
        span.set_attribute("estoque.item", str(item))
        span.set_attribute("estoque.quantidade", qtd)

        if item not in saldo:
            span.set_status(Status(StatusCode.ERROR, "item desconhecido"))
            log.warning("reserva de item desconhecido", extra={"item": item})
            return jsonify(erro="item desconhecido"), 404

        query_banco("UPDATE estoque")
        with lock:
            disponivel = saldo[item]
            span.set_attribute("estoque.disponivel_antes", disponivel)
            if disponivel < qtd:
                RESERVAS.labels(item, "sem_estoque").inc()
                span.add_event("estoque_insuficiente", {"disponivel": disponivel, "pedido": qtd})
                log.warning("estoque insuficiente", extra={"item": item, "disponivel": disponivel, "solicitado": qtd})
                return jsonify(erro="sem estoque", disponivel=disponivel), 409

            saldo[item] -= qtd
            reserva_id = uuid.uuid4().hex[:12]
            reservas[reserva_id] = (item, qtd)
            atualizar_gauge()
            restante = saldo[item]

        RESERVAS.labels(item, "ok").inc()
        span.set_attribute("reserva.id", reserva_id)
        log.info("itens reservados", extra={"reserva_id": reserva_id, "item": item, "quantidade": qtd, "restante": restante})
        if restante <= 3:
            log.warning("estoque baixo", extra={"item": item, "restante": restante})
        return jsonify(reserva_id=reserva_id, item=item, quantidade=qtd), 201


@app.delete("/reservas/<reserva_id>")
def cancelar(reserva_id):
    with lock:
        reserva = reservas.pop(reserva_id, None)
        if reserva:
            saldo[reserva[0]] += reserva[1]
            atualizar_gauge()

    if not reserva:
        log.warning("reserva não encontrada", extra={"reserva_id": reserva_id})
        return jsonify(erro="reserva não encontrada"), 404

    item, qtd = reserva
    RESERVAS.labels(item, "cancelada").inc()
    log.info("reserva cancelada", extra={"reserva_id": reserva_id, "item": item, "quantidade": qtd})
    return "", 204


def repositor():
    while True:
        time.sleep(REPOSICAO_SEGUNDOS)
        with tr.start_as_current_span("repor_estoque") as span:
            with lock:
                repostos = {i: ESTOQUE_INICIAL[i] - q for i, q in saldo.items() if q < ESTOQUE_INICIAL[i]}
                saldo.update(ESTOQUE_INICIAL)
                atualizar_gauge()
            span.set_attribute("estoque.itens_repostos", len(repostos))
            REPOSICOES.inc()
            log.info("estoque reposto", extra={"repostos": repostos})


atualizar_gauge()
threading.Thread(target=repositor, daemon=True).start()
