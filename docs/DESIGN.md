# Design, decisions and assumptions

## 1. Weighing what people asked for
| Voice | Weight I gave it | Why |
|---|---|---|
| ML engineers: "start within 10 min, ignore cost" | A *target*, not a guarantee. | A fresh node takes 4-8 min to boot, so ~10 min is only reachable if capacity is free. I measure "% started within 10 min" per team and let one knob (`big_node_pressure`) trade money for waiting. |
| Finance: "a third was idle, who is accountable?" | High - drives the cost report, reaper and spot use. | Idle is split into **team-held idle** and **platform overhead** (section 6) so someone owns every dollar. |
| Security: "teams never share a machine at the same time" | **Hard constraint**, not a preference. | Enforced in placement and re-checked by `check_invariants()` on every step in tests and replays. It is also the biggest cost driver (section 8). |
| Platform: "don't page us weekly" | High - shaped design and ops. | All failures are retried automatically (capacity bursts, failed launches, spot loss); alerts only fire on conditions a human can act on (RUNBOOK). Single process, SQLite, no external dependencies. |

## 2. Architecture in one paragraph
A `Broker` object owns jobs, runs (cost ledger) and a `FakeProvider` (nodes). Time is a
number (`broker.now`). `advance_to(t)` repeatedly jumps to the next event (node ready,
job end, reaper deadline, capacity retry) and runs a *step*: apply due events -> schedule
-> reap idle nodes. Next-event times are **derived from state, not stored in a queue**, so
a restart only needs the state itself. Randomness (boot time, failures, bursts, spot loss)
is seeded per launch, so runs are repeatable.

## 3. Scheduling
* **Placement**: for each queued job (in policy order) pick an existing node, ready nodes
  first, then the tightest fit; else launch a node. A job can be *reserved* on a node that
  is still booting (it stays `queued` until the node is ready), so a burst of jobs does not
  launch one node per job.
* **Isolation**: a node's *tenant* is the team of the jobs on/reserved for it. Only that
  team may be placed there. An empty node has no tenant and can be taken by anyone
  (assumption: data is wiped when a job ends; "at the same time" in the requirement).
* **Node sizing**: smallest type that fits the job *and the same team's waiting backlog*
  (capped at 8 GPUs). When 6 or more nodes are alive (`big_node_pressure`) always launch
  `gpu-l`, because the 10-node cap then matters more than idle GPUs.
* **Backfill**: a job that cannot be placed does not block later jobs.
* **Provider trouble**: `CapacityUnavailable` -> per-pool exponential back-off (60 s doubling to 10 min)
  and fall back to the next bigger node type. A node that never becomes ready is billed 15 min, its
  reserved jobs go back to the queue and a new node is launched. At the 10-node cap an empty
  node that nobody can use is given back to make room.

## 4. Fairness (policy `fair`, default)
Order = **(priority level with ageing, team's recent GPU-seconds, submit time)**.
* Priority first: `high > normal > low`. *High does not pre-empt* running jobs (no
  checkpoints, so pre-empting wastes paid work); it only goes first. Not unlimited: ageing
  adds +1 level per 60 waited minutes (max level 2) so `low` cannot starve.
* Within a level the team that used the **fewest GPU-seconds in the last 24 h** goes first
  (equal weights; `team_weights` exists). Usage includes running jobs and, within one
  scheduling pass, the *estimated* use of jobs just placed, so one team's burst does not take
  everything in a single pass.
* Why not strict per-team quotas? Idle capacity would be wasted while a team is quiet.
* Alternative compared: `fifo` = priority then first-come-first-served.
* Known weakness: no cap on how much `high` a team may submit. A real system needs a
  per-team high-priority budget; cut for time.

## 5. Spot (interruptible) nodes
Used for **low-priority jobs with estimate <= 120 min** only (they tolerate a restart;
35% price). The provider reclaims a spot node at an average 5%/node-hour (exponential
time, 2-minute notice). On notice the node is *draining* (no new jobs; jobs that finish
within 2 minutes complete normally). At reclaim, still-running jobs lose progress, return to the
queue keeping their original submit time and are never put on spot again. Their wasted run
time stays in the cost ledger. Saving in the replay: ~3% of the bill - small, because few
jobs qualify.

## 6. Cost attribution (answer to Finance)
The node bill is split second by second (`cost.py`):
* **busy** - the used share of the node, charged to the job's team;
* **idle (held)** - unused GPUs while a team's job runs on the node, charged to that
  team (isolation means nobody else could use them; this also rewards batching jobs);
* **overhead** - node time with **no** job: boot, waiting to be reaped, 10-minute
  minimum, failed launches. Owned by the **platform** (tunable via reaper and sizing);
  shown as its own line and also spread over teams by busy cost, so team totals equal the
  provider bill (a test checks this against an independent calculation).

Reaper detail: a node is only terminated after `idle_minutes` of idleness **and** after its
10-minute minimum, because that time is already paid for and could still serve a job.

## 7. Restart safety
SQLite (WAL, `synchronous=FULL`). Jobs, nodes and runs (the cost history) are saved after each
API call/clock advance, in one transaction, changed rows only. Counters, retry timers and the
clock are stored too; idempotency keys are rebuilt from jobs. Nodes keep billing: they are
restored with their launch time. A test proves a stop/start in the middle of a run gives
**identical** results to an uninterrupted run; `deploy/smoke_test.sh` does it with the real
server. Limit: a crash loses at most the call in progress.

## 8. What the replay says (details: REPLAY_RESULTS.md)
* 494 rows -> 478 jobs: 14 exact duplicates collapsed by idempotency key, 2 rejected
  (3 and 16 GPUs are not valid requests), 15 timestamps with a UTC offset converted, 15 rows out of order sorted.
* The bottleneck is **structure, not ordering**: with no cap the same trace needs a peak of 26 nodes,
  but the cap is 10 and one-team-per-node fragments them (cap 20: p95 wait 29 min, cap 26+: 21 min,
  for the same ~$3,500 - measured with `max_nodes`). `fair` vs `fifo` are nearly identical
  on this trace; **node sizing and idle timeout move the numbers**:
  smallest-fit nodes = cheapest ($3,139) but vision waits p95 132 min; big nodes under pressure
  = $3,486, p95 64 min. The default favours waiting time, Finance can flip one setting.
* ~39% of the bill is idle/overhead (Finance's "a third"): most is *held idle* from isolation +
  big nodes. Biggest levers: shorter idle timeout (idle=2 min: -4% cost, p95 +7 min), spot (-3%), and
  a higher node cap (the cheapest way to cut waits). The ask to Security/Platform is therefore a
  business decision (cap, or allow shared nodes for trusted team pairs), not a code fix.

## 9. Assumptions
1. Simulation clock starts at the first trace row (service default `2025-03-03T00:00:00Z`).
2. Scheduler reads only the estimate; the trace's actual time only ends jobs.
3. A job restarted after a spot loss starts from zero.
4. Capacity bursts are per node type and pool (spot/on-demand); chance of a burst starting
   is 4% per launch attempt and lasts 5-20 min.
5. Percentiles are nearest-rank; wait = first start - submit.
6. Identical trace rows are the same submission sent twice (retry) - they get the same key.
7. `3`-GPU request is rejected rather than rounded up (silent rounding costs money).
8. Jobs longer than their estimate are never killed; the estimate is advisory.

## 10. Cut for time / next steps
1. Per-team limits on `high` priority; weighted shares from a config file.
2. Smarter packing: look at estimates to hold a node for a soon-finishing job; migrate jobs
   to consolidate nodes; allow mixed teams on a node when Security agrees.
3. Auth (API tokens per team) and per-team views of the cost report; rate limiting.
4. Real-time clock mode (`--realtime`) next to the simulated one.
5. Multi-replica operation (needs a shared DB such as Postgres and a leader lock).
6. Policy comparison over many seeds, with confidence ranges (5-seed averages were used only to choose defaults).
