import os
import tempfile
import unittest

from jobbroker.broker import Broker
from jobbroker.store import Store
from tests.helpers import MIN, make_config, provider_bill


def scripted_run(broker, restart=None):
    """Submit a few jobs over time; `restart` is called half way (if given)."""
    for i in range(6):
        broker.submit_job("team%d" % (i % 3), [1, 2, 4][i % 3], 40,
                          priority=["low", "normal", "high"][i % 3], idempotency_key="k%d" % i)
        broker.advance_to(broker.now + 7 * MIN)
        if i == 2 and restart:
            broker = restart(broker)
    broker.drain()
    return broker


class RestartTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "broker.db")

    def tearDown(self):
        self.dir.cleanup()

    def test_state_survives_restart(self):
        store = Store(self.path)
        b = Broker(make_config(use_spot=True), store)
        job, _ = b.submit_job("a", 2, 60, idempotency_key="abc")
        b.advance_to(b.now + 10 * MIN)
        before = (b.now, dict(b.jobs), dict(b.provider.nodes), len(b.runs))
        store.close()

        b2 = Broker(make_config(use_spot=True), Store(self.path))
        self.assertEqual(b2.now, before[0])
        self.assertEqual(b2.jobs, before[1])                   # same jobs (dataclass equality)
        self.assertEqual(b2.provider.nodes, before[2])         # nodes still alive
        self.assertEqual(len(b2.runs), before[3])
        same, created = b2.submit_job("a", 2, 60, idempotency_key="abc")
        self.assertFalse(created)                              # idempotency survives too
        self.assertEqual(same.job_id, job.job_id)

    def test_restart_gives_the_same_result_as_no_restart(self):
        """Stopping in the middle must not change anything that happens later."""
        straight = scripted_run(Broker(make_config(use_spot=True)))

        def restart(old):
            old.store.close()
            return Broker(make_config(use_spot=True), Store(self.path))

        restarted = scripted_run(Broker(make_config(use_spot=True), Store(self.path)), restart)
        self.assertEqual(restarted.now, straight.now)
        self.assertEqual({k: v.to_dict() for k, v in restarted.jobs.items()},
                         {k: v.to_dict() for k, v in straight.jobs.items()})
        self.assertEqual(restarted.cost(restarted.cfg.start_time, restarted.now),
                         straight.cost(straight.cfg.start_time, straight.now))
        self.assertAlmostEqual(provider_bill(restarted), provider_bill(straight), 6)


if __name__ == "__main__":
    unittest.main()
