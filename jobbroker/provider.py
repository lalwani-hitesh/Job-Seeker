"""A fake cloud provider.

It owns the *physical* facts about nodes: when they were launched, when they
become ready, whether they fail, when a spot node is taken back, and when they
were terminated. The broker only talks to it through launch_node(),
terminate_node() and due_events().

Determinism: every random draw uses its own Random(seed:counter), so a run is
repeatable and the provider needs no hidden state to save besides a counter.
"""
import random

from .models import (
    DRAINING, LAUNCHING, LAUNCH_FAILED, READY, TERMINATED, ALIVE_NODE_STATES,
    NODE_TYPE_BY_NAME, SPOT_NOTICE_SECONDS, SPOT_PRICE_FACTOR, Node,
)


class CapacityUnavailable(Exception):
    """The provider has no machines of this kind to give right now."""


class FakeProvider:
    def __init__(self, config, nodes=None, launch_attempts=0, node_counter=0,
                 burst_until=None):
        self.cfg = config
        self.nodes = nodes if nodes is not None else {}    # node_id -> Node
        self.launch_attempts = launch_attempts             # for random draws
        self.node_counter = node_counter
        self.burst_until = burst_until if burst_until is not None else {}

    # ---------------------------------------------------------- persistence
    def state_dict(self):
        """Small counters that must survive a restart (nodes are saved apart)."""
        return {
            "launch_attempts": self.launch_attempts,
            "node_counter": self.node_counter,
            "burst_until": self.burst_until,
        }

    # -------------------------------------------------------------- launching
    def launch_node(self, type_name, now, spot=False):
        """Start a node. Returns the Node, or raises CapacityUnavailable."""
        node_type = NODE_TYPE_BY_NAME[type_name]
        self.launch_attempts += 1
        rng = random.Random("%s:launch:%d" % (self.cfg.seed, self.launch_attempts))

        # Capacity bursts: one burst per (type, spot) pool.
        pool = "%s:%s" % (type_name, "spot" if spot else "od")
        if now < self.burst_until.get(pool, 0):
            raise CapacityUnavailable(pool)
        if rng.random() < self.cfg.burst_start_probability:
            length = rng.randint(self.cfg.burst_min_seconds, self.cfg.burst_max_seconds)
            self.burst_until[pool] = now + length
            raise CapacityUnavailable(pool)

        self.node_counter += 1
        price = node_type.price_per_hour * (SPOT_PRICE_FACTOR if spot else 1.0)
        node = Node(
            node_id="node-%04d" % self.node_counter,
            node_type=type_name,
            gpus=node_type.gpus,
            spot=spot,
            price_per_hour=price,
            launched_at=now,
        )
        delay = rng.randint(self.cfg.ready_min_seconds, self.cfg.ready_max_seconds)
        node.ready_at = now + delay
        if rng.random() < self.cfg.launch_failure_rate:
            node.fail_at = now + self.cfg.launch_failure_report_seconds
        elif spot:
            # Exponential time to interruption, counted from when it is ready.
            rate_per_second = self.cfg.spot_interruptions_per_hour / 3600.0
            node.notice_at = node.ready_at + int(rng.expovariate(rate_per_second))
            node.reclaim_at = node.notice_at + SPOT_NOTICE_SECONDS
        self.nodes[node.node_id] = node
        return node

    def terminate_node(self, node_id, now, reason="reaped"):
        node = self.nodes[node_id]
        if node.state in ALIVE_NODE_STATES:
            node.state = TERMINATED
            node.terminated_at = now
            node.end_reason = reason

    # ----------------------------------------------------------------- events
    def alive_nodes(self):
        return [n for n in self.nodes.values() if n.state in ALIVE_NODE_STATES]

    def _pending_event(self, node):
        """The next thing that will happen to this node: (time, kind) or None."""
        if node.state == LAUNCHING:
            if node.fail_at is not None:
                return node.fail_at, "launch_failed"
            return node.ready_at, "ready"
        if node.state == READY and node.notice_at is not None:
            return node.notice_at, "spot_notice"
        if node.state == DRAINING:
            return node.reclaim_at, "spot_reclaimed"
        return None

    def next_event_time(self):
        times = [e[0] for e in map(self._pending_event, self.nodes.values()) if e]
        return min(times) if times else None

    def due_events(self, now):
        """Apply and return every provider event with time <= now, in order.

        Returns a list of (time, kind, node) where kind is one of:
        ready, launch_failed, spot_notice, spot_reclaimed.
        """
        events = []
        while True:
            best = None
            for node in self.nodes.values():
                pending = self._pending_event(node)
                if pending and pending[0] <= now:
                    if best is None or (pending[0], node.node_id) < (best[0], best[2].node_id):
                        best = (pending[0], pending[1], node)
            if best is None:
                return events
            when, kind, node = best
            if kind == "ready":
                node.state = READY
            elif kind == "launch_failed":
                node.state = LAUNCH_FAILED
                node.terminated_at = when
                node.end_reason = "launch_failed"
            elif kind == "spot_notice":
                node.state = DRAINING
            elif kind == "spot_reclaimed":
                node.state = TERMINATED
                node.terminated_at = when
                node.end_reason = "interrupted"
            events.append(best)
