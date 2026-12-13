# Job Broker (Northwind Labs take-home)

A simulated shared-GPU job broker: accepts jobs, places them on nodes, starts and stops
nodes to control cost, reports cost per team, survives restarts, and replays a week of
trace data. Python 3.10+, **standard library only** (no `pip install`).

```
make test        # 30 unit tests, ~2 s
make replay      # replay data/01a_trace.csv once
make compare     # policy comparison + sweeps  -> docs/REPLAY_RESULTS.md
make serve       # HTTP API on http://127.0.0.1:8080 (state in broker.db)
make smoke       # real server + restart check
```
(`make` is optional; every target is a plain `python3 -m ...` command, see the Makefile.)

| Read this | For |
|---|---|
| [docs/DESIGN.md](docs/DESIGN.md) | decisions, assumptions, what was cut, what I'd do next |
| [docs/REPLAY_RESULTS.md](docs/REPLAY_RESULTS.md) | trace replay: waits per team, cost, policy comparison |
| [docs/API.md](docs/API.md) | HTTP API |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), [docs/RUNBOOK.md](docs/RUNBOOK.md) | delivery / operations track |
| [docs/AI_USE.md](docs/AI_USE.md) | AI tools used, hours worked |

## Code map (`jobbroker/`)
| file | job |
|---|---|
| `models.py` | dataclasses (Job, Node, Run), constants, errors |
| `config.py` | every tunable setting (`BROKER_*` env vars for the service) |
| `provider.py` | fake cloud: launch/terminate, boot delay, failed launches, capacity bursts, spot interruptions |
| `broker.py` | **the core**: simulated clock, scheduling, reaper, job lifecycle |
| `policy.py` | queue ordering: `fair` (default) and `fifo` (baseline) |
| `cost.py` | cost report and attribution of idle time |
| `store.py` | SQLite persistence (restart safety) |
| `api.py`, `__main__.py` | HTTP API and command line |
| `replay.py` | trace loading/cleaning, replay, reports |

Start reading at `broker.py`: `advance_to()` -> `_step()` -> `_process_due()`, `_schedule()`, `_reap_idle()`.
