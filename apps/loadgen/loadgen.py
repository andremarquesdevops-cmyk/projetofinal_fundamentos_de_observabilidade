"""Gera tráfego contínuo no pedidos-api."""
import os
import random
import time

import requests

ALVO = os.getenv("ALVO", "http://pedidos-api:8000")
RPS = float(os.getenv("RPS", "4"))

ITENS = ["espresso", "cappuccino", "latte", "mocha", "pao-de-queijo", "croissant"]
CLIENTES = [f"cliente-{i:03d}" for i in range(1, 41)]

criados = []
s = requests.Session()


def pedido_valido():
    r = s.post(f"{ALVO}/pedidos", timeout=10, json={
        "item": random.choice(ITENS),
        "quantidade": random.choice([1, 1, 1, 2, 2, 3]),
        "cliente": random.choice(CLIENTES),
    })
    if r.status_code == 201:
        criados.append(r.json()["id"])
        del criados[:-200]
    return r


def pedido_invalido():
    payload = random.choice([
        {"item": "chá-de-boldo", "quantidade": 1},
        {"item": "latte", "quantidade": 0},
        {"item": "mocha", "quantidade": "muitos"},
        {},
    ])
    return s.post(f"{ALVO}/pedidos", json=payload, timeout=10)


def consultar_pedido():
    if criados and random.random() < 0.8:
        pid = random.choice(criados)
    else:
        pid = random.randint(90000, 99999)  # não existe, dá 404
    return s.get(f"{ALVO}/pedidos/{pid}", timeout=10)


def ver_cardapio():
    return s.get(f"{ALVO}/cardapio", timeout=10)


acoes = [pedido_valido, ver_cardapio, consultar_pedido, pedido_invalido]
pesos = [55, 20, 17, 8]

print(f"loadgen: ~{RPS} req/s em {ALVO}", flush=True)
n = 0
while True:
    acao = random.choices(acoes, weights=pesos)[0]
    try:
        r = acao()
        n += 1
        if n % 50 == 0:
            print(f"{n} requisições (última: {acao.__name__} -> {r.status_code})", flush=True)
    except requests.RequestException as e:
        print(f"erro: {e}", flush=True)
        time.sleep(2)
    time.sleep(random.expovariate(RPS))
