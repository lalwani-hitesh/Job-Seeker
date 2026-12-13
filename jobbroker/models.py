"""Plain data classes and constants shared by the whole project.

Time rule used everywhere: all times are integer *seconds since the Unix epoch
(UTC)* of the SIMULATED clock. Conversion to text happens only at the edges
(the HTTP API and the reports).
"""
from dataclasses import dataclass, asdict
from datetime import datetime, timezone

# ---------------------------------------------------------------- constants
VALID_GPUS = (1, 2, 4, 8)
PRIORITY_LEVEL = {"low": 0, "normal": 1, "high": 2}

SPOT_PRICE_FACTOR = 0.35         # interruptible nodes cost 35% of on-demand
MIN_BILLED_SECONDS = 600         # every node is billed at least 10 minutes
SPOT_NOTICE_SECONDS = 120        # 2 minutes warning before a spot node is taken

# Job statuses
QUEUED, RUNNING = "queued", "running"
SUCCEEDED, FAILED, CANCELLED = "succeeded", "failed", "cancelled"
OPEN_STATUSES = (QUEUED, RUNNING)
FINAL_STATUSES = (SUCCEEDED, FAILED, CANCELLED)

# Node states
LAUNCHING, READY, DRAINING = "launching", "ready", "draining"   # alive (billing)
TERMINATED, LAUNCH_FAILED = "terminated", "launch_failed"       # gone
ALIVE_NODE_STATES = (LAUNCHING, READY, DRAINING)


@dataclass(frozen=True)
class NodeType:
    name: str
    gpus: int
    price_per_hour: float


# Ordered from smallest to largest.
NODE_TYPES = [
    NodeType("gpu-s", 1, 1.00),
    NodeType("gpu-m", 4, 4.50),
    NodeType("gpu-l", 8, 8.50),
]
NODE_TYPE_BY_NAME = {t.name: t for t in NODE_TYPES}


# ------------------------------------------------------------------ records
@dataclass
class Job:
    job_id: str
    team: str
    gpus: int
    estimated_minutes: int
    priority: str
    submitted_at: int
    status: str = QUEUED
    idempotency_key: str = None
    # What the simulator will do with the job (the scheduler never reads
    # sim_actual_seconds to make decisions - only the estimate).
    sim_actual_seconds: int = 0
    sim_outcome: str = SUCCEEDED
    # node_id is set while the job is reserved on a starting node or running.
    node_id: str = None
    run_id: str = None            # the currently open Run (while running)
    started_at: int = None        # start of the current attempt
    first_started_at: int = None  # start of the first attempt (for wait time)
    end_at: int = None            # when the simulator will finish the job
    finished_at: int = None
    attempts: int = 0             # number of times the job has started
    no_spot: bool = False         # True after a spot interruption

    def to_dict(self):
        return asdict(self)


@dataclass
class Run:
    """One attempt of a job on a node. These rows are the cost ledger."""
    run_id: str
    job_id: str
    team: str
    node_id: str
    gpus: int
    start: int
    end: int = None               # None while still running
    end_reason: str = None        # succeeded|failed|cancelled|interrupted


@dataclass
class Node:
    """A rented machine. Fields up to `terminated_at` belong to the provider."""
    node_id: str
    node_type: str
    gpus: int
    spot: bool
    price_per_hour: float         # price actually paid (spot already applied)
    launched_at: int
    ready_at: int = None          # when it will/did become ready
    fail_at: int = None           # set if this launch will never become ready
    notice_at: int = None         # spot: when the 2-minute warning is sent
    reclaim_at: int = None        # spot: when the node is taken back
    state: str = LAUNCHING
    terminated_at: int = None
    end_reason: str = None        # reaped|interrupted|launch_failed
    # Broker bookkeeping (when the node last became empty):
    idle_since: int = None

    def to_dict(self):
        return asdict(self)

    def billed_until(self, now):
        """End of the billed period: stop time (or now) but at least 10 minutes."""
        stop = self.terminated_at if self.terminated_at is not None else now
        return max(stop, self.launched_at + MIN_BILLED_SECONDS)


# ------------------------------------------------------------- errors
class ValidationError(ValueError):
    """The caller sent something invalid (HTTP 400)."""


class NotFound(KeyError):
    """Unknown job/node (HTTP 404)."""


class Conflict(Exception):
    """The request clashes with current state (HTTP 409)."""


# ------------------------------------------------------------- time helpers
def to_iso(ts):
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(text):
    """Parse an ISO-8601 time to epoch seconds. No offset means UTC."""
    text = text.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())
