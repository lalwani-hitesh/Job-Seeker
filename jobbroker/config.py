"""All tunable settings in one place."""
import os
from dataclasses import dataclass, field

from .models import parse_time


@dataclass
class ProviderConfig:
    """Behaviour of the fake cloud provider."""
    seed: int = 42
    ready_min_seconds: int = 4 * 60        # a node becomes ready after 4..8 min
    ready_max_seconds: int = 8 * 60
    launch_failure_rate: float = 0.03      # never becomes ready ...
    launch_failure_report_seconds: int = 15 * 60   # ... reported after 15 min
    # Capacity problems come in bursts: any launch attempt may start a burst
    # (for that node type) during which every launch fails.
    burst_start_probability: float = 0.04
    burst_min_seconds: int = 5 * 60
    burst_max_seconds: int = 20 * 60
    # Spot nodes are taken back at this average rate (5% of node-hours).
    spot_interruptions_per_hour: float = 0.05


@dataclass
class BrokerConfig:
    # --- scheduling / cost
    policy: str = "fair"                   # "fair" (default) or "fifo"
    idle_minutes: int = 5                  # reap nodes idle for longer than this
    max_nodes: int = 10
    big_node_pressure: int = 6             # with this many nodes alive, launch gpu-l only
    use_spot: bool = True                  # run low-priority jobs on spot nodes
    spot_max_estimate_minutes: int = 120   # ...only if they are short enough
    # --- fairness
    fair_window_hours: int = 24            # usage is measured over this window
    aging_minutes: int = 60                # +1 priority level per hour waited
    team_weights: dict = field(default_factory=dict)   # default weight 1.0
    # --- cloud-capacity retry
    capacity_backoff_seconds: int = 60     # first retry delay, doubles each time
    capacity_backoff_max_seconds: int = 600
    # --- misc
    start_time: int = parse_time("2025-03-03T00:00:00Z")   # initial sim clock
    db_path: str = None                    # None = keep everything in memory
    check_invariants: bool = False         # slow self-checks (tests/replay)
    provider: ProviderConfig = field(default_factory=ProviderConfig)


def _env_bool(value):
    return value.strip().lower() in ("1", "true", "yes", "on")


def config_from_env(env=None):
    """Build a BrokerConfig from BROKER_* environment variables."""
    env = os.environ if env is None else env
    cfg = BrokerConfig()
    if "BROKER_POLICY" in env:
        cfg.policy = env["BROKER_POLICY"]
    if "BROKER_IDLE_MINUTES" in env:
        cfg.idle_minutes = int(env["BROKER_IDLE_MINUTES"])
    if "BROKER_MAX_NODES" in env:
        cfg.max_nodes = int(env["BROKER_MAX_NODES"])
    if "BROKER_USE_SPOT" in env:
        cfg.use_spot = _env_bool(env["BROKER_USE_SPOT"])
    if "BROKER_SEED" in env:
        cfg.provider.seed = int(env["BROKER_SEED"])
    if "BROKER_START_TIME" in env:
        cfg.start_time = parse_time(env["BROKER_START_TIME"])
    if "BROKER_DB" in env:
        cfg.db_path = env["BROKER_DB"]
    return cfg
