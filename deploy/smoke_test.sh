#!/bin/sh
# End-to-end check used locally and in CI: start the real server, use the API,
# stop it, start it again on the same database, and verify nothing was lost.
set -eu
PORT="${PORT:-18080}"
DB="$(mktemp -d)/smoke.db"
URL="http://127.0.0.1:$PORT"
PY="${PYTHON:-python3}"
PID=""

start() {
  $PY -m jobbroker serve --port "$PORT" --db "$DB" >/dev/null 2>&1 &
  PID=$!
  for _ in $(seq 1 50); do
    curl -fs "$URL/healthz" >/dev/null 2>&1 && return 0
    sleep 0.2
  done
  echo "server did not start" >&2; exit 1
}
stop() { [ -n "$PID" ] && kill "$PID" 2>/dev/null && wait "$PID" 2>/dev/null || true; PID=""; }
trap stop EXIT

post() { curl -fs -X POST -H 'Content-Type: application/json' -d "$2" "$URL$1"; }

start
J1=$(post /jobs '{"team":"vision","gpus":2,"estimated_minutes":30,"idempotency_key":"smoke-1"}')
J2=$(post /jobs '{"team":"vision","gpus":2,"estimated_minutes":30,"idempotency_key":"smoke-1"}')
[ "$J1" = "$J2" ] || { echo "idempotency broken"; exit 1; }
post /clock/advance '{"seconds":600}' >/dev/null
BEFORE=$(curl -fs "$URL/nodes")
stop

start          # same database file => state must be identical
AFTER=$(curl -fs "$URL/nodes")
[ "$BEFORE" = "$AFTER" ] || { echo "nodes changed over restart"; exit 1; }
curl -fs "$URL/jobs/job-000001" | grep -q '"status": *"running"' || { echo "job lost over restart"; exit 1; }
curl -fs "$URL/metrics" | grep -q 'broker_nodes' || { echo "metrics missing"; exit 1; }
echo "smoke test OK"
