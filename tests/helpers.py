"""Shared helpers for tests."""
import logging

from jobbroker.broker import Broker
from jobbroker.config import BrokerConfig

logging.disable(logging.CRITICAL)      # keep test output quiet
MIN = 60


def make_config(**changes):
    """A deterministic config: nodes always ready after 5 min, nothing fails."""
    cfg = BrokerConfig(check_invariants=True)
    cfg.provider.ready_min_seconds = 5 * MIN
    cfg.provider.ready_max_seconds = 5 * MIN
    cfg.provider.launch_failure_rate = 0.0
    cfg.provider.burst_start_probability = 0.0
    cfg.provider.spot_interruptions_per_hour = 0.0001
    cfg.use_spot = False
    for name, value in changes.items():
        setattr(cfg, name, value)
    return cfg


def make_broker(store=None, **changes):
    return Broker(make_config(**changes), store)


def provider_bill(broker):
    """What the cloud provider would charge, computed independently of cost.py."""
    total = 0.0
    for node in broker.provider.nodes.values():
        seconds = node.billed_until(broker.now) - node.launched_at
        total += node.price_per_hour * seconds / 3600.0
    return total
