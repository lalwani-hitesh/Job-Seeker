# Runbook

Principle: the service heals itself (retries capacity errors, replaces failed nodes, re-queues
jobs from reclaimed spot nodes, reaps idle nodes). **Page only for what a human must fix**; everything
else is a ticket or a dashboard.

## Signals (`GET /metrics`, Prometheus format)
| Metric | Meaning |
|---|---|
| `broker_jobs{status}` | job counts; `queued` growing = capacity problem |
| `broker_oldest_queued_seconds` | age of the oldest waiting job |
| `broker_nodes{state}` | alive nodes (launching/ready/draining); 10 = at cap |
| `broker_gpus_used` / `broker_gpus_total` | utilisation; low ratio for hours = idle spend |
| `broker_capacity_errors_total`, `broker_launch_failures_total`, `broker_spot_interruptions_total` | provider trouble (counters) |

## Alerts
| Alert | Condition | Action | Severity |
|---|---|---|---|
| Service down | `/healthz` fails 3 min | restart container; check disk space on `/data` | **page** |
| Jobs stuck | `oldest_queued > 60 min` for 15 min **and** nodes < cap and no capacity errors in 15 min | scheduler bug: collect `/queue`, `/nodes`, logs | **page** |
| Waiting at cap | `oldest_queued > 30 min` and nodes = cap for 1 h | capacity decision, not an incident: raise the cap or talk to teams | ticket |
| Provider trouble | capacity errors > 20/h, or launch failures > 3 in 1 h | usually passes alone; if > 2 h, ask the provider | ticket |
| Idle spend | `gpus_used/gpus_total < 0.3` for 6 h while nodes > 0 | check the reaper setting and the cost report `wasted_share` | ticket |
| Weekly cost review | `/cost` `wasted_share` over target | Finance meeting input, not an alert | review |

## Common tasks
* **Is it healthy?** `curl :8080/healthz`; `curl :8080/nodes`; `curl :8080/queue`.
* **Where did the money go?** `curl ':8080/cost?start=2025-03-03T00:00:00Z&end=2025-03-10T00:00:00Z'`
  - `overhead_cost` is platform-owned (reaper/sizing), `idle_cost` is team-held.
* **A job is stuck** -> `GET /jobs/{id}`: `queued` with `node_id` set = waiting for a booting node;
  `queued` with null = no capacity (cap or provider burst) - see `/nodes`.
* **Stop wasting money now**: set `BROKER_IDLE_MINUTES=2` and redeploy; jobs and nodes are preserved.
* **Restart** (any reason): `docker compose restart broker`. State comes back from `/data/broker.db`;
  nodes stay alive and keep billing, as in a real cloud.
* **DB damaged**: stop the service, restore the latest backup (DEPLOYMENT.md), start. Jobs newer than the
  backup are lost: ask teams to resubmit with the same idempotency keys.
* **Logs**: JSON lines on stdout; search `"level": "WARNING"` for capacity errors, failed launches and spot losses.
