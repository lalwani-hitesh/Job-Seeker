"""The Job Broker: accepts jobs, places them on nodes, starts/stops nodes.

How time works
--------------
There are no sleeps. The broker has a simulated clock (`self.now`).
advance_to(t) jumps from event to event (a node becoming ready, a job ending,
a reaper deadline ...) and, at each event time, runs one *step*:

    1. process_due   - apply things that happen "by themselves"
    2. schedule      - place queued jobs, launching nodes if needed
    3. reap_idle     - terminate nodes that were idle for too long

Because we stop at every event, every state change is recorded with its exact
time, and the next event time can always be recomputed from the saved state
(that is what makes restarts safe).

Key rules (details in docs/DESIGN.md)
-------------------------------------
* Security: a node only ever hosts jobs of ONE team at a time.
* A job may be "reserved" on a node that is still booting; it starts when the
  node becomes ready. Until then it is still `queued`.
* High priority never pre-empts a running job; it only goes first in the queue.
"""
import logging

from .config import BrokerConfig
from .cost import cost_report
from .models import (
    ALIVE_NODE_STATES, CANCELLED, Conflict, DRAINING, FAILED, FINAL_STATUSES, Job,
    LAUNCHING, NODE_TYPES, NotFound, Node, OPEN_STATUSES, PRIORITY_LEVEL, QUEUED, READY,
    RUNNING, Run, SUCCEEDED, ValidationError, VALID_GPUS, MIN_BILLED_SECONDS,
)
from .policy import make_policy
from .provider import CapacityUnavailable, FakeProvider
from .store import Store

log = logging.getLogger("jobbroker")


class NodeLoad:
    """How busy a node is: which team uses it and how many GPUs are taken."""

    def __init__(self):
        self.team = None
        self.used = 0

    def add(self, team, gpus):
        self.team = team
        self.used += gpus


class Broker:
    def __init__(self, config=None, store=None):
        self.cfg = config or BrokerConfig()
        self.store = store
        self.policy = make_policy(self.cfg)
        self.now = self.cfg.start_time
        self.jobs = {}                 # job_id -> Job
        self.runs = {}                 # run_id -> Run
        self.provider = FakeProvider(self.cfg.provider)
        self.job_counter = 0
        self.run_counter = 0
        self.retry_after = {}          # capacity pool -> time we may retry
        self.backoff = {}              # capacity pool -> current backoff seconds
        self.keys = {}                 # idempotency key -> job_id
        self.stats = {"launch_failures": 0, "capacity_errors": 0, "interruptions": 0}
        if store is not None and not store.is_empty():
            self._restore()

    # ================================================================ API
    def submit_job(self, team, gpus, estimated_minutes, priority="normal",
                   idempotency_key=None, simulated_actual_minutes=None,
                   simulated_outcome=SUCCEEDED):
        """Create a job. Returns (job, created). Same key twice -> same job."""
        team = (team or "").strip() if isinstance(team, str) else ""
        if not team:
            raise ValidationError("team is required")
        if isinstance(gpus, bool) or gpus not in VALID_GPUS:
            raise ValidationError("gpus must be one of %s" % (VALID_GPUS,))
        if (isinstance(estimated_minutes, bool) or not isinstance(estimated_minutes, int)
                or estimated_minutes <= 0):
            raise ValidationError("estimated_minutes must be a positive integer")
        if priority not in PRIORITY_LEVEL:
            raise ValidationError("priority must be low, normal or high")
        if simulated_outcome not in (SUCCEEDED, FAILED, CANCELLED):
            raise ValidationError("simulated_outcome must be succeeded, failed or cancelled")
        if simulated_actual_minutes is None:
            simulated_actual_minutes = estimated_minutes
        if (isinstance(simulated_actual_minutes, bool)
                or not isinstance(simulated_actual_minutes, int) or simulated_actual_minutes <= 0):
            raise ValidationError("simulated_actual_minutes must be a positive integer")

        if idempotency_key is not None:
            existing = self.jobs.get(self.keys.get(idempotency_key))
            if existing is not None:
                same = (existing.team, existing.gpus, existing.estimated_minutes,
                        existing.priority) == (team, gpus, estimated_minutes, priority)
                if not same:
                    raise Conflict("idempotency key was already used for a different job")
                return existing, False

        self.job_counter += 1
        job = Job(
            job_id="job-%06d" % self.job_counter, team=team, gpus=gpus,
            estimated_minutes=estimated_minutes, priority=priority,
            submitted_at=self.now, idempotency_key=idempotency_key,
            sim_actual_seconds=simulated_actual_minutes * 60, sim_outcome=simulated_outcome,
        )
        self.jobs[job.job_id] = job
        if idempotency_key is not None:
            self.keys[idempotency_key] = job.job_id
        self._step()
        self._commit()
        return job, True

    def get_job(self, job_id):
        if job_id not in self.jobs:
            raise NotFound(job_id)
        return self.jobs[job_id]

    def cancel_job(self, job_id):
        job = self.get_job(job_id)
        if job.status in FINAL_STATUSES:
            raise Conflict("job is already %s" % job.status)
        self._finish_job(job, CANCELLED)
        self._step()
        self._commit()
        return job

    def complete_job(self, job_id, outcome=SUCCEEDED):
        """External completion report (instead of waiting for the sim clock)."""
        job = self.get_job(job_id)
        if outcome not in (SUCCEEDED, FAILED):
            raise ValidationError("outcome must be succeeded or failed")
        if job.status != RUNNING:
            raise Conflict("only running jobs can be completed (job is %s)" % job.status)
        self._finish_job(job, outcome)
        self._step()
        self._commit()
        return job

    def list_jobs(self, status=None, team=None):
        jobs = [j for j in self.jobs.values()
                if (status is None or j.status == status) and (team is None or j.team == team)]
        return sorted(jobs, key=lambda j: j.job_id)

    def queue(self):
        """Queued jobs in the order the scheduler would consider them."""
        queued = [j for j in self.jobs.values() if j.status == QUEUED]
        usage = self._team_usage()
        return sorted(queued, key=lambda j: self.policy.sort_key(j, self.now, usage))

    def node_views(self):
        """Every node with its current load (for the API)."""
        loads = self._node_loads()
        views = []
        for node in sorted(self.provider.nodes.values(), key=lambda n: n.node_id):
            load = loads.get(node.node_id, NodeLoad())
            views.append((node, load))
        return views

    def cost(self, window_start, window_end):
        return cost_report(self.provider.nodes.values(), self.runs.values(),
                           window_start, window_end, self.now)

    def advance_to(self, target):
        """Move the simulated clock to `target`, handling every event on the way."""
        if target < self.now:
            raise ValidationError("the clock cannot go backwards")
        same_time_steps = 0
        while True:
            nxt = self._next_event_time()
            if nxt is None or nxt > target:
                break
            if nxt <= self.now:
                same_time_steps += 1
                if same_time_steps > 100:      # safety net against endless loops
                    raise RuntimeError("scheduler is stuck at time %s" % self.now)
            else:
                same_time_steps = 0
            self.now = max(self.now, nxt)
            self._step()
        self.now = target
        self._commit()

    def drain(self, max_steps=100000):
        """Run until nothing is queued/running and all nodes are gone."""
        for _ in range(max_steps):
            nxt = self._next_event_time()
            if nxt is None:
                break
            self.advance_to(max(nxt, self.now))
        else:
            raise RuntimeError("drain() did not finish")

    def summary(self):
        """Counters used by /metrics and the replay report."""
        counts = {}
        for job in self.jobs.values():
            counts[job.status] = counts.get(job.status, 0) + 1
        alive = self.provider.alive_nodes()
        loads = self._node_loads()
        ready = [n for n in alive if n.state in (READY, DRAINING)]
        return {
            "now": self.now,
            "jobs_by_status": counts,
            "nodes_alive": len(alive),
            "nodes_by_state": {s: sum(1 for n in alive if n.state == s) for s in ALIVE_NODE_STATES},
            "gpus_total": sum(n.gpus for n in ready),
            "gpus_used": sum(loads[n.node_id].used for n in ready if n.node_id in loads),
            **self.stats,
        }

    # ============================================================ the step
    def _step(self):
        self._process_due()
        self._schedule()
        self._reap_idle()
        if self.cfg.check_invariants:
            check_invariants(self)

    def _next_event_time(self):
        times = []
        t = self.provider.next_event_time()
        if t is not None:
            times.append(t)
        has_unplaced = False
        for job in self.jobs.values():
            if job.status == RUNNING and job.end_at is not None:
                times.append(job.end_at)
            elif job.status == QUEUED and job.node_id is None:
                has_unplaced = True
        if has_unplaced:      # retry launching once a capacity cool-down is over
            times.extend(t for t in self.retry_after.values() if t > self.now)
        for node in self.provider.nodes.values():
            if node.state == READY and node.idle_since is not None:
                times.append(self._reap_deadline(node))
        return min(times) if times else None

    # ---------------------------------------------------- 1. process_due
    def _process_due(self):
        # a) jobs whose simulated end time has come
        for job in sorted(self.jobs.values(), key=lambda j: (j.end_at or 0, j.job_id)):
            if job.status == RUNNING and job.end_at is not None and job.end_at <= self.now:
                self._finish_job(job, job.sim_outcome, when=job.end_at)
        # b) cloud-side events
        for when, kind, node in self.provider.due_events(self.now):
            if kind == "ready":
                node.idle_since = when
                for job in self._jobs_reserved_on(node.node_id):
                    self._start_job(job, node, when)
            elif kind == "launch_failed":
                self.stats["launch_failures"] += 1
                log.warning("node %s never became ready", node.node_id)
                for job in self._jobs_reserved_on(node.node_id):
                    job.node_id = None          # back to the queue
            elif kind == "spot_notice":
                log.info("spot notice for %s", node.node_id)
            elif kind == "spot_reclaimed":
                self.stats["interruptions"] += 1
                log.warning("spot node %s taken back", node.node_id)
                for job in self._jobs_running_on(node.node_id):
                    self._interrupt_job(job, when)

    # ------------------------------------------------------- 2. schedule
    def _schedule(self):
        waiting = [j for j in self.jobs.values() if j.status == QUEUED and j.node_id is None]
        if not waiting:
            return
        loads = self._node_loads()
        usage = self._team_usage()
        while waiting:
            job = min(waiting, key=lambda j: self.policy.sort_key(j, self.now, usage))
            waiting.remove(job)
            node = self._find_node(job, loads)
            if node is None:
                node = self._launch_for(job, waiting, loads)
            if node is None:
                continue          # cannot place it now; try the next job (backfill)
            loads[node.node_id].add(job.team, job.gpus)
            job.node_id = node.node_id
            if node.state == READY:
                self._start_job(job, node, self.now)
            # charge the team the *estimated* use right away, so the next pick
            # in this same pass already sees it
            usage[job.team] = usage.get(job.team, 0) + job.gpus * job.estimated_minutes * 60

    def _spot_ok(self, job):
        return (self.cfg.use_spot and job.priority == "low" and not job.no_spot
                and job.estimated_minutes <= self.cfg.spot_max_estimate_minutes)

    def _find_node(self, job, loads):
        """Best existing node for the job: ready first, then the tightest fit."""
        best, best_key = None, None
        spot_ok = self._spot_ok(job)
        for node in self.provider.nodes.values():
            if node.state not in (READY, LAUNCHING):
                continue                       # draining nodes take no new jobs
            if node.spot and not spot_ok:
                continue
            load = loads.get(node.node_id)
            if load is None:
                load = loads[node.node_id] = NodeLoad()
            if load.team not in (None, job.team):
                continue                       # SECURITY: never mix teams
            free = node.gpus - load.used
            if free < job.gpus:
                continue
            key = (node.state != READY, load.team is None, free - job.gpus, node.node_id)
            if best_key is None or key < best_key:
                best, best_key = node, key
        return best

    def _launch_for(self, job, waiting, loads):
        """Launch a new node that fits the job (and, if useful, its team's backlog)."""
        spot_ok = self._spot_ok(job)
        # Size the node for this job plus the same team's other waiting jobs.
        backlog = job.gpus + sum(j.gpus for j in waiting if j.team == job.team)
        wanted = max(job.gpus, min(backlog, NODE_TYPES[-1].gpus))
        if len(self.provider.alive_nodes()) >= self.cfg.big_node_pressure:
            wanted = NODE_TYPES[-1].gpus   # node slots are scarce: use big nodes
        # Try the preferred (smallest fitting) type first, then bigger ones.
        candidates = []
        for node_type in NODE_TYPES:
            if node_type.gpus < wanted:
                continue
            if spot_ok:
                candidates.append((node_type, True))
            candidates.append((node_type, False))
        candidates = [c for c in candidates
                      if self.retry_after.get(self._pool(*c), 0) <= self.now]
        if not candidates:
            return None                        # all pools cooling down

        if len(self.provider.alive_nodes()) >= self.cfg.max_nodes:
            if not self._free_one_slot(loads):
                return None                    # at the node limit

        for node_type, spot in candidates:
            pool = self._pool(node_type, spot)
            try:
                node = self.provider.launch_node(node_type.name, self.now, spot=spot)
            except CapacityUnavailable:
                self.stats["capacity_errors"] += 1
                wait = self.backoff.get(pool, self.cfg.capacity_backoff_seconds)
                self.retry_after[pool] = self.now + wait
                self.backoff[pool] = min(wait * 2, self.cfg.capacity_backoff_max_seconds)
                log.warning("no capacity for %s, retry in %ss", pool, wait)
                continue
            self.backoff.pop(pool, None)
            loads[node.node_id] = NodeLoad()
            return node
        return None

    @staticmethod
    def _pool(node_type, spot):
        return "%s:%s" % (node_type.name, "spot" if spot else "od")

    def _free_one_slot(self, loads):
        """At the node limit: give back an empty ready node that nobody can use."""
        empty = [n for n in self.provider.nodes.values()
                 if n.state == READY and loads.get(n.node_id, NodeLoad()).used == 0]
        if not empty:
            return False
        victim = min(empty, key=lambda n: (n.idle_since or 0, n.node_id))
        self.provider.terminate_node(victim.node_id, self.now, "reaped")
        loads.pop(victim.node_id, None)
        return True

    # ------------------------------------------------------ 3. reap_idle
    def _reap_deadline(self, node):
        """Idle for more than N minutes - but never before the 10 minute minimum
        is used up, because that time is already paid for."""
        return max(node.idle_since + self.cfg.idle_minutes * 60,
                   node.launched_at + MIN_BILLED_SECONDS)

    def _reap_idle(self):
        loads = self._node_loads()
        for node in list(self.provider.nodes.values()):
            used = loads.get(node.node_id, NodeLoad()).used
            if node.state == DRAINING and used == 0:
                self.provider.terminate_node(node.node_id, self.now, "reaped")
            elif node.state == READY:
                if used > 0:
                    node.idle_since = None
                elif node.idle_since is None:
                    node.idle_since = self.now
                if node.idle_since is not None and self.now >= self._reap_deadline(node):
                    self.provider.terminate_node(node.node_id, self.now, "reaped")

    # ------------------------------------------------------- job helpers
    def _start_job(self, job, node, when):
        self.run_counter += 1
        run = Run(run_id="run-%06d" % self.run_counter, job_id=job.job_id, team=job.team,
                  node_id=node.node_id, gpus=job.gpus, start=when)
        self.runs[run.run_id] = run
        job.status = RUNNING
        job.run_id = run.run_id
        job.node_id = node.node_id
        job.started_at = when
        if job.first_started_at is None:
            job.first_started_at = when
        job.attempts += 1
        job.end_at = when + job.sim_actual_seconds
        node.idle_since = None

    def _close_run(self, job, when, reason):
        if job.run_id is not None:
            run = self.runs[job.run_id]
            run.end = when
            run.end_reason = reason
            job.run_id = None

    def _finish_job(self, job, outcome, when=None):
        when = self.now if when is None else when
        self._close_run(job, when, outcome)
        job.status = outcome
        job.finished_at = when
        job.end_at = None
        # job.node_id is kept on purpose: it tells where the job last ran.

    def _interrupt_job(self, job, when):
        """The spot node was taken back: put the job back in the queue.

        Progress is lost (jobs have no checkpoints), so it restarts from zero.
        It keeps its original submit time (so it is early in the line) and is
        never put on a spot node again.
        """
        self._close_run(job, when, "interrupted")
        job.status = QUEUED
        job.node_id = None
        job.started_at = None
        job.end_at = None
        job.no_spot = True

    def _jobs_reserved_on(self, node_id):
        return sorted((j for j in self.jobs.values()
                       if j.status == QUEUED and j.node_id == node_id),
                      key=lambda j: j.job_id)

    def _jobs_running_on(self, node_id):
        return [j for j in self.jobs.values() if j.status == RUNNING and j.node_id == node_id]

    def _node_loads(self):
        """node_id -> NodeLoad, from running and reserved jobs."""
        loads = {}
        for job in self.jobs.values():
            if job.status in OPEN_STATUSES and job.node_id is not None:
                loads.setdefault(job.node_id, NodeLoad()).add(job.team, job.gpus)
        return loads

    def _team_usage(self):
        """GPU-seconds used per team inside the fairness window (up to now)."""
        window_start = self.now - self.cfg.fair_window_hours * 3600
        usage = {}
        for run in self.runs.values():
            end = run.end if run.end is not None else self.now
            overlap = end - max(run.start, window_start)
            if overlap > 0:
                usage[run.team] = usage.get(run.team, 0) + run.gpus * overlap
        return usage

    # ------------------------------------------------------- persistence
    def _meta(self):
        return {
            "now": self.now,
            "job_counter": self.job_counter,
            "run_counter": self.run_counter,
            "retry_after": self.retry_after,
            "backoff": self.backoff,
            "stats": self.stats,
            "provider": self.provider.state_dict(),
        }

    def _commit(self):
        if self.store is not None:
            self.store.save(self._meta(), self.jobs, self.provider.nodes, self.runs)

    def _restore(self):
        meta, data = self.store.load()
        self.now = meta["now"]
        self.job_counter = meta["job_counter"]
        self.run_counter = meta["run_counter"]
        self.retry_after = meta["retry_after"]
        self.backoff = meta["backoff"]
        self.stats = meta["stats"]
        self.jobs = {d["job_id"]: Job(**d) for d in data["jobs"]}
        self.runs = {d["run_id"]: Run(**d) for d in data["runs"]}
        nodes = {d["node_id"]: Node(**d) for d in data["nodes"]}
        p = meta["provider"]
        self.provider = FakeProvider(
            self.cfg.provider, nodes=nodes, launch_attempts=p["launch_attempts"],
            node_counter=p["node_counter"], burst_until=p["burst_until"])
        self.keys = {j.idempotency_key: j.job_id for j in self.jobs.values()
                     if j.idempotency_key is not None}
        log.info("restored %d jobs, %d nodes at sim time %s",
                 len(self.jobs), len(nodes), self.now)


def check_invariants(broker):
    """Self-checks used by tests and replays. Raises AssertionError if broken."""
    loads = {}
    for job in broker.jobs.values():
        if job.status in OPEN_STATUSES and job.node_id is not None:
            loads.setdefault(job.node_id, []).append(job)
    for node_id, jobs in loads.items():
        node = broker.provider.nodes[node_id]
        assert node.state in ALIVE_NODE_STATES, "%s is on dead node %s" % (jobs[0].job_id, node_id)
        teams = {j.team for j in jobs}
        assert len(teams) == 1, "teams %s share %s" % (teams, node_id)
        assert sum(j.gpus for j in jobs) <= node.gpus, "%s is over-committed" % node_id
        for j in jobs:
            assert node.spot is False or j.priority == "low" and not j.no_spot, \
                "%s should not be on spot node %s" % (j.job_id, node_id)
    assert len(broker.provider.alive_nodes()) <= broker.cfg.max_nodes, "too many nodes"
    for job in broker.jobs.values():
        assert (job.status == RUNNING) == (job.run_id is not None), "run/status mismatch"
