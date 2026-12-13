# HTTP API

JSON in, JSON out. Times are ISO-8601 UTC and refer to the **simulated clock**
(which only moves when you call `POST /clock/advance`; there are no real sleeps).
Errors: `{"error": "..."}` with 400 (invalid input), 404 (unknown), 409 (state conflict).
There is **no authentication** - run it on a trusted network only (see DEPLOYMENT.md).

| Method & path | Purpose |
|---|---|
| `POST /jobs` | submit a job -> `201` new job, `200` if the idempotency key was already used |
| `GET /jobs/{id}` | one job |
| `GET /jobs?status=queued&team=vision` | list jobs (filters optional) |
| `POST /jobs/{id}/cancel` | cancel a queued or running job (409 if already finished) |
| `POST /jobs/{id}/complete` | report completion `{"outcome":"succeeded"\|"failed"}` (running jobs only) |
| `GET /queue` | queued jobs in the order the scheduler would pick them |
| `GET /nodes[?all=true]` | alive nodes with team and GPUs used (`all=true` includes terminated) |
| `GET /cost?start=...&end=...` | GPU-hours and cost per team for a window (defaults: sim start .. now) |
| `GET /clock`, `POST /clock/advance` | read / move the simulated clock: `{"seconds": 600}` or `{"to": "2025-03-04T00:00:00Z"}` |
| `GET /healthz`, `GET /metrics` | liveness; Prometheus metrics |

## Submit body
```json
{"team": "vision", "gpus": 4, "estimated_minutes": 60, "priority": "normal",
 "idempotency_key": "ci-run-1234"}
```
* `gpus` must be 1, 2, 4 or 8; `priority` is `low|normal|high` (default `normal`).
* The key may also be sent as an `Idempotency-Key` header. Same key + same payload returns
  the original job; same key + different payload is `409`.
* Simulation extras (optional): `simulated_actual_minutes` (default = estimate) and
  `simulated_outcome` (`succeeded|failed|cancelled`) say how the simulator ends the job.

## Example
```sh
curl -s -X POST localhost:8080/jobs -H 'Content-Type: application/json' \
  -d '{"team":"vision","gpus":2,"estimated_minutes":30,"idempotency_key":"a1"}'
curl -s -X POST localhost:8080/clock/advance -d '{"seconds": 3600}'
curl -s localhost:8080/cost
```

## Cost report shape
`teams[]`: `gpu_hours, busy_cost, idle_cost, overhead_share, total_cost`;
`totals`: the same plus `overhead_cost` and `wasted_share` (= (idle + overhead) / total).
Attribution rules are in DESIGN.md section 6.
