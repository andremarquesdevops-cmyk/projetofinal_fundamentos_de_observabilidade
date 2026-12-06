#!/usr/bin/env bash
# uso: ./scripts/gerar-trafego.sh [qtd] [url]
set -u
N="${1:-100}"
BASE="${2:-http://localhost:8080}"
ITENS=(espresso cappuccino latte mocha pao-de-queijo croissant)

echo "Enviando $N pedidos para $BASE ..."
for i in $(seq 1 "$N"); do
  item="${ITENS[$((RANDOM % ${#ITENS[@]}))]}"
  qtd=$((RANDOM % 3 + 1))
  code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/pedidos" \
    -H 'Content-Type: application/json' \
    -d "{\"item\":\"$item\",\"quantidade\":$qtd,\"cliente\":\"script-$((RANDOM % 20))\"}")
  printf '%s pedido %-14s x%s -> %s\n' "$i" "$item" "$qtd" "$code"

  (( i % 5 == 0 ))  && curl -s -o /dev/null "$BASE/cardapio"
  (( i % 7 == 0 ))  && curl -s -o /dev/null "$BASE/pedidos/$((RANDOM % 50 + 1))"
  (( i % 10 == 0 )) && curl -s -o /dev/null -X POST "$BASE/pedidos" -H 'Content-Type: application/json' -d '{"item":"cha-de-boldo"}'
  (( i % 15 == 0 )) && curl -s -o /dev/null "$BASE/pedidos/999999"
  sleep 0.1
done
echo "Pronto. Veja em http://localhost:3000"
