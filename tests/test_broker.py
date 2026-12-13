import unittest

from jobbroker.models import Conflict, ValidationError, RUNNING, QUEUED, SUCCEEDED, CANCELLED
from jobbroker.policy import FairSharePolicy, FifoPolicy
from jobbroker.models import Job
from tests.helpers import MIN, make_broker, make_config, provider_bill


class SubmitTests(unittest.TestCase):
    def test_validation(self):
        b = make_broker()
        for bad in [dict(team="", gpus=1, estimated_minutes=10),
                    dict(team="a", gpus=3, estimated_minutes=10),
                    dict(team="a", gpus=16, estimated_minutes=10),
                    dict(team="a", gpus=1, estimated_minutes=0),
                    dict(team="a", gpus=1, estimated_minutes=10, priority="urgent")]:
            with self.assertRaises(ValidationError):
                b.submit_job(**bad)

    def test_idempotency_key(self):
        b = make_broker()
        j1, created1 = b.submit_job("a", 1, 10, idempotency_key="k1")
        j2, created2 = b.submit_job("a", 1, 10, idempotency_key="k1")
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(j1.job_id, j2.job_id)
        self.assertEqual(len(b.jobs), 1)
        with self.assertRaises(Conflict):          # same key, different job
            b.submit_job("a", 4, 10, idempotency_key="k1")


class SchedulingTests(unittest.TestCase):
    def test_job_lifecycle_and_reaper(self):
        b = make_broker(idle_minutes=5)
        job, _ = b.submit_job("a", 1, 30)
        self.assertEqual(job.status, QUEUED)                 # node still booting
        self.assertEqual(len(b.provider.alive_nodes()), 1)
        b.advance_to(b.now + 5 * MIN)
        self.assertEqual(job.status, RUNNING)
        b.advance_to(b.now + 30 * MIN)
        self.assertEqual(job.status, SUCCEEDED)
        self.assertEqual(len(b.provider.alive_nodes()), 1)   # idle < 5 min yet
        b.advance_to(b.now + 5 * MIN)
        self.assertEqual(len(b.provider.alive_nodes()), 0)   # reaped

    def test_same_team_shares_a_node(self):
        b = make_broker()
        b.submit_job("a", 2, 30)
        b.submit_job("a", 2, 30)
        self.assertEqual(len(b.provider.nodes), 1)           # two 2-GPU jobs fit gpu-m

    def test_teams_never_share_a_node(self):
        b = make_broker()
        b.submit_job("a", 1, 30)
        b.submit_job("b", 1, 30)
        nodes = {j.node_id for j in b.jobs.values()}
        self.assertEqual(len(nodes), 2)
        b.advance_to(b.now + 6 * MIN)
        b.submit_job("b", 1, 30)    # a's node is busy, must not be used by b
        for j in b.jobs.values():
            if j.team == "b":
                self.assertNotEqual(j.node_id, b.jobs["job-000001"].node_id)

    def test_empty_node_can_change_team(self):
        b = make_broker(idle_minutes=30)
        b.submit_job("a", 1, 10)
        b.advance_to(b.now + 20 * MIN)                       # a is done, node idle
        job_b, _ = b.submit_job("b", 1, 10)
        self.assertEqual(len(b.provider.nodes), 1)           # reused, not launched
        self.assertEqual(job_b.status, RUNNING)

    def test_cancel_queued_and_running(self):
        b = make_broker()
        queued, _ = b.submit_job("a", 1, 30)
        b.cancel_job(queued.job_id)
        self.assertEqual(queued.status, CANCELLED)
        running, _ = b.submit_job("a", 1, 30)
        b.advance_to(b.now + 6 * MIN)
        self.assertEqual(running.status, RUNNING)
        b.cancel_job(running.job_id)
        self.assertEqual(running.status, CANCELLED)
        with self.assertRaises(Conflict):
            b.cancel_job(running.job_id)

    def test_complete_by_call(self):
        b = make_broker()
        job, _ = b.submit_job("a", 1, 600)
        b.advance_to(b.now + 10 * MIN)
        b.complete_job(job.job_id, "failed")
        self.assertEqual(job.status, "failed")

    def test_node_limit_is_respected(self):
        b = make_broker(max_nodes=3, big_node_pressure=99)
        for team in "abcdef":
            b.submit_job(team, 8, 60)
        self.assertEqual(len(b.provider.alive_nodes()), 3)   # others wait
        b.advance_to(b.now + 3 * 60 * MIN)
        self.assertTrue(all(j.status == SUCCEEDED for j in b.jobs.values()))


class FailureTests(unittest.TestCase):
    def test_capacity_burst_then_recovery(self):
        b = make_broker()
        for pool in ("gpu-s:od", "gpu-m:od", "gpu-l:od"):
            b.provider.burst_until[pool] = b.now + 10 * MIN
        job, _ = b.submit_job("a", 1, 10)
        self.assertEqual(len(b.provider.nodes), 0)           # nothing launched, no crash
        self.assertEqual(job.status, QUEUED)
        b.advance_to(b.now + 40 * MIN)                       # burst over, retry works
        self.assertEqual(job.status, SUCCEEDED)

    def test_falls_back_to_bigger_node(self):
        b = make_broker()
        b.provider.burst_until["gpu-s:od"] = b.now + 60 * MIN
        job, _ = b.submit_job("a", 1, 10)
        self.assertEqual(b.provider.nodes[job.node_id].node_type, "gpu-m")

    def test_launch_failure_requeues_job(self):
        b = make_broker()
        b.provider.cfg.launch_failure_rate = 1.0             # first launch will fail
        job, _ = b.submit_job("a", 1, 10)
        b.provider.cfg.launch_failure_rate = 0.0
        b.advance_to(b.now + 16 * MIN)
        self.assertEqual(b.stats["launch_failures"], 1)
        b.advance_to(b.now + 60 * MIN)
        self.assertEqual(job.status, SUCCEEDED)              # a second node was launched
        self.assertEqual(len(b.provider.nodes), 2)

    def test_spot_interruption_requeues_job_on_demand(self):
        b = make_broker(use_spot=True)
        b.provider.cfg.spot_interruptions_per_hour = 3600.0  # taken back ~1s after ready
        job, _ = b.submit_job("a", 1, 60, priority="low")
        self.assertTrue(b.provider.nodes[job.node_id].spot)
        b.advance_to(b.now + 5 * MIN + 10)                   # ready, then noticed
        b.advance_to(b.now + 3 * MIN)                        # reclaimed
        self.assertEqual(b.stats["interruptions"], 1)
        self.assertTrue(job.no_spot)
        b.advance_to(b.now + 4 * 60 * MIN)
        self.assertEqual(job.status, SUCCEEDED)
        self.assertEqual(job.attempts, 2)
        self.assertFalse(b.provider.nodes[job.node_id].spot)


class PolicyTests(unittest.TestCase):
    def _job(self, team, priority, submitted=0, job_id="j"):
        return Job(job_id=job_id, team=team, gpus=1, estimated_minutes=10,
                   priority=priority, submitted_at=submitted)

    def test_priority_then_fair_share_then_fifo(self):
        policy = FairSharePolicy(make_config())
        usage = {"heavy": 1000, "light": 10}
        jobs = [self._job("heavy", "normal", 0, "a"), self._job("light", "normal", 5, "b"),
                self._job("heavy", "high", 9, "c"), self._job("light", "low", 0, "d")]
        order = [j.job_id for j in sorted(jobs, key=lambda j: policy.sort_key(j, 10, usage))]
        self.assertEqual(order, ["c", "b", "a", "d"])

    def test_ageing_stops_starvation(self):
        policy = FairSharePolicy(make_config(aging_minutes=60))
        old_low = self._job("x", "low", 0, "old")
        fresh_normal = self._job("y", "normal", 119 * MIN, "new")
        now = 120 * MIN                       # old_low waited 2 h => level 2
        self.assertLess(policy.sort_key(old_low, now, {}), policy.sort_key(fresh_normal, now, {}))

    def test_fifo_ignores_usage(self):
        policy = FifoPolicy(make_config())
        a, b = self._job("heavy", "normal", 0, "a"), self._job("light", "normal", 5, "b")
        usage = {"heavy": 10 ** 6}
        self.assertLess(policy.sort_key(a, 10, usage), policy.sort_key(b, 10, usage))

    def test_fair_share_in_practice(self):
        """Node cap 1: when the node frees up, the team with less usage goes next."""
        b = make_broker(max_nodes=1, big_node_pressure=99)
        b.submit_job("hog", 8, 60, idempotency_key="1")      # runs first, builds usage
        b.advance_to(b.now + 6 * MIN)
        b.submit_job("hog", 8, 60, idempotency_key="2")
        b.submit_job("small", 8, 60, idempotency_key="3")
        b.advance_to(b.now + 200 * MIN)
        started = {j.team: j.first_started_at for j in b.jobs.values() if j.job_id != "job-000001"}
        self.assertLess(started["small"], started["hog"])


class CostTests(unittest.TestCase):
    def test_exact_attribution(self):
        # 2-GPU job => gpu-m (4.50/h). Ready after 5 min, runs 60 min, then 5 min idle.
        b = make_broker(idle_minutes=5)
        b.submit_job("a", 2, 60)
        b.drain()
        t = b.cost(b.cfg.start_time, b.now)["totals"]
        self.assertAlmostEqual(t["busy_cost"], 4.5 * 0.5, 4)         # half the node, 1 h
        self.assertAlmostEqual(t["idle_cost"], 4.5 * 0.5, 4)         # other half, 1 h
        self.assertAlmostEqual(t["overhead_cost"], 4.5 * 600 / 3600, 4)   # boot + idle tail
        self.assertAlmostEqual(t["total_cost"], 5.25, 4)

    def test_minimum_billing_and_reconciliation(self):
        b = make_broker(idle_minutes=0)
        b.submit_job("a", 1, 1)                                      # 1-minute job
        b.drain()
        node = list(b.provider.nodes.values())[0]
        self.assertEqual(node.billed_until(b.now) - node.launched_at, 600)   # 10-min minimum
        report = b.cost(b.cfg.start_time, b.now)
        self.assertAlmostEqual(report["totals"]["total_cost"], provider_bill(b), 4)
        self.assertAlmostEqual(sum(t["total_cost"] for t in report["teams"]),
                               report["totals"]["total_cost"], 3)

    def test_window_splits_cost(self):
        b = make_broker()
        b.submit_job("a", 1, 120)
        b.advance_to(b.now + 60 * MIN)
        mid = b.now
        b.drain()
        first = b.cost(b.cfg.start_time, mid)["totals"]["total_cost"]
        second = b.cost(mid, b.now)["totals"]["total_cost"]
        whole = b.cost(b.cfg.start_time, b.now)["totals"]["total_cost"]
        self.assertAlmostEqual(first + second, whole, 4)

    def test_spot_is_cheaper(self):
        b = make_broker(use_spot=True)
        b.submit_job("a", 1, 60, priority="low")
        b.drain()
        node = list(b.provider.nodes.values())[0]
        self.assertTrue(node.spot)
        self.assertAlmostEqual(node.price_per_hour, 0.35)


if __name__ == "__main__":
    unittest.main()
