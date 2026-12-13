# Packaging and delivery (Pipeline / delivery track)

## What gets shipped
One container image: `python:3.12-slim`, **no third-party packages** (nothing to pip-install,
patch or pin beyond the base image), runs as non-root user `10001`, state in a volume at
`/data/broker.db`, health check on `/healthz`, JSON logs (`LOG_FORMAT=json`).

## Configuration (12-factor: environment only)
| Variable | Default | Meaning |
|---|---|---|
| `BROKER_DB` | in-memory | SQLite path (`/data/broker.db` in the image) |
| `BROKER_POLICY` | `fair` | `fair` or `fifo` |
| `BROKER_IDLE_MINUTES` | `5` | idle node timeout |
| `BROKER_MAX_NODES` | `10` | node cap |
| `BROKER_USE_SPOT` | `true` | spot for low-priority short jobs |
| `BROKER_SEED`, `BROKER_START_TIME` | `42`, `2025-03-03T00:00:00Z` | simulation |
| `LOG_FORMAT` | `text` | `json` for log shipping |
No secrets exist. If real provider credentials are added later they come from the platform's
secret store as environment variables - never from the repo or image.

## Pipeline (`.github/workflows/ci.yml`)
Pull request / push to `main`: unit tests on Python 3.10 and 3.12 -> smoke test (real server,
restart on the same DB) -> replay of the trace (fails on any invariant violation, ~1 s) ->
image build + container health check. Every step needs only the repository and finishes in
about 2 minutes. **Release** is a separate manual workflow (not included) that tags the image with the
git SHA, pushes it, and deploys to a protected environment: nobody's laptop pushes to prod.

## Run it
```sh
docker compose up -d --build            # API on 127.0.0.1:8080, data in a named volume
sh deploy/smoke_test.sh                 # no Docker needed
```

## Rollout and rollback
* **Single replica only**: state is in-process + SQLite. Deploy with *stop old -> start new*
  (compose `restart`, or Kubernetes `strategy: Recreate`), never two copies on one DB.
* The service restores from the DB at start-up (about a second), so a deploy is a short blip, no data loss.
* **Rollback** = redeploy the previous image tag. The stored JSON documents only gain fields;
  new code must default missing fields (as dataclass defaults do), so rollback stays safe.
  Before any release that changes stored fields: copy the DB first (below).
* **Backup**: `sqlite3 /data/broker.db ".backup /backup/broker-$(date +%F).db"` is safe while running; schedule daily,
  keep 14. **Restore**: stop service, replace the file, start.

## Known gaps (honest list)
* The Docker image was built and run with `docker compose` on a laptop and `/healthz` answered. The unit tests
  and the smoke test were run locally. The GitHub Actions workflow was written, but its first run has not been
  checked yet (remove this line once the run is green).
* No authentication/TLS on the API: bind to localhost or put it behind the company's gateway.
* Single point of failure by design; see RUNBOOK for how it is watched.
