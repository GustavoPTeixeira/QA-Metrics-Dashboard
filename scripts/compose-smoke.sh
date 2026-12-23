#!/usr/bin/env bash
# Sobe a stack do Docker Compose num projeto à parte e confere se ela funciona de ponta a ponta:
# build das imagens, API, tela, proxy de conexões, CORS, dados que sobrevivem a um reinício e começo vazio.
# Roda no CI (job "Docker Compose") e também serve para conferir um servidor antes de instalar.
# Não mexe numa instalação que já exista: usa outro nome de projeto (containers, imagens e volume
# próprios, apagados no final) e para antes de começar se as portas 8000 ou 3000 estiverem em uso.
#
# Uso: bash scripts/compose-smoke.sh   (precisa de docker compose, curl e jq)
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT=qa-metrics-smoke
API=http://localhost:8000
APP=http://localhost:3000
# Chave diferente do padrão do compose: prova que a API e o dashboard usam a que foi passada
KEY=smoke-test-key

# --env-file /dev/null: ignora o .env de uma instalação na mesma pasta; vale só o que o teste passa
compose() { docker compose -p "$PROJECT" --env-file /dev/null "$@"; }
fail() { echo "FALHOU: $*" >&2; exit 1; }
step() { echo; echo "==> $*"; }

for tool in curl jq; do
  command -v "$tool" >/dev/null || fail "precisa do $tool instalado"
done
docker compose version || fail "precisa do docker compose (v2)"

for url in "$API" "$APP"; do
  if curl -s -o /dev/null --max-time 2 "$url"; then
    fail "$url já responde: pare o que usa a porta antes de rodar o teste"
  fi
done

cleanup() {
  local status=$?
  if [ "$status" -ne 0 ]; then
    step "Logs dos containers (últimas 200 linhas)"
    compose logs --no-color --tail 200 || true
  fi
  step "Removendo containers, volume e imagens do teste"
  compose down -v --remove-orphans --rmi local || true
  exit "$status"
}
trap cleanup EXIT

wait_for() {  # url, nome
  for _ in $(seq 60); do
    if curl -fsS -o /dev/null --max-time 5 "$1" 2>/dev/null; then
      return 0
    fi
    sleep 2
  done
  fail "$2 não respondeu em 2 minutos ($1)"
}

start() {  # $1 = SEED_DEMO_DATA (1 = dados de demonstração num banco vazio); sem $1, vale o padrão do compose
  if [ $# -gt 0 ]; then export SEED_DEMO_DATA=$1; else unset SEED_DEMO_DATA; fi
  INGEST_API_KEY=$KEY compose up -d
  wait_for "$API/health" "A API"
  wait_for "$APP" "O dashboard"
}

cors_allows() {  # origem: a API devolve Access-Control-Allow-Origin para ela?
  local headers
  headers=$(curl -fsS -o /dev/null -D - -H "Origin: $1" "$API/api/metrics/recurrence" | tr -d '\r')
  grep -qix "access-control-allow-origin: $1" <<<"$headers"
}

expect_tickets() {  # quantidade esperada, quando
  local count
  count=$(curl -fsS "$API/api/metrics/issues?limit=100" | jq length)
  [ "$count" = "$1" ] || fail "esperava $1 tickets $2, vieram $count"
  echo "ok: $count tickets $2"
}

step "Build das imagens"
compose build

step "Primeira subida, com dados de demonstração"
start 1

totals=$(curl -fsS "$API/api/metrics/recurrence" | jq -c .totals)
echo "totais dos últimos 30 dias: $totals"
jq -e '.repeated == 4 and .duplicate_reports == 1 and .open == 12' <<<"$totals" >/dev/null \
  || fail "totais diferentes dos dados de demonstração (esperava repeated 4, duplicate_reports 1, open 12)"
expect_tickets 50 "depois do seed"

page=$(curl -fsS "$APP")
grep -q "QA Metrics Dashboard" <<<"$page" || fail "a tela não trouxe o título do dashboard"
echo "ok: tela"

curl -fsS "$APP/api/backend/connections" | jq -e 'type == "array"' >/dev/null \
  || fail "o proxy /api/backend/connections não devolveu a lista de conexões"
code=$(curl -s -o /dev/null -w '%{http_code}' -H "X-API-Key: qa-secret-token" "$API/api/connections")
[ "$code" = 401 ] || fail "a API aceitou a chave padrão (HTTP $code); esperava 401"
echo "ok: proxy de conexões com a chave passada, e a chave padrão recusada"
cors_allows "$APP" || fail "a API não aceita a origem padrão do dashboard ($APP)"
echo "ok: CORS aceita $APP"

step "Reinício com outro endereço: os dados ficam no volume e o CORS segue CORS_ORIGINS"
compose down
export CORS_ORIGINS=http://qa-server.test:3000
start 1
expect_tickets 50 "depois do reinício"
cors_allows "$CORS_ORIGINS" || fail "a API não aceita a origem de CORS_ORIGINS ($CORS_ORIGINS)"
echo "ok: CORS aceita $CORS_ORIGINS"
unset CORS_ORIGINS

step "Instalação nova com o padrão do compose: começa vazia"
compose down -v
start
expect_tickets 0 "numa instalação nova"

step "Stack do Docker Compose OK"
