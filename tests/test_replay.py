import os
import tempfile
import unittest

from jobbroker.config import BrokerConfig
from jobbroker.replay import load_trace, percentile, run_replay, summarize
from tests.helpers import make_config, provider_bill

HEADER = "submitted_at,team,gpus,estimated_minutes,actual_minutes,priority,outcome\n"
TRACE = os.path.join(os.path.dirname(__file__), "..", "data", "01a_trace.csv")


class LoadTraceTests(unittest.TestCase):
    def write(self, text):
        handle = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False)
        handle.write(HEADER + text)
        handle.close()
        self.addCleanup(os.remove, handle.name)
        return handle.name

    def test_cleaning(self):
        path = self.write(
            "2025-03-03T10:00:00Z,a,1,30,20,normal,succeeded\n"
            "2025-03-03T10:30:00+01:00,a,1,30,20,normal,succeeded\n"   # = 09:30 UTC, out of order
            "2025-03-03T10:00:00Z,a,1,30,20,normal,succeeded\n"        # exact duplicate
            "not-a-time,a,1,30,20,normal,succeeded\n"                  # unreadable
            "2025-03-03T11:00:00Z,a,1,30,xx,normal,succeeded\n")       # unreadable
        rows, issues = load_trace(path)
        self.assertEqual(len(rows), 3)
        self.assertEqual(issues["unreadable_rows"], 2)
        self.assertEqual(issues["non_utc_timestamps"], 1)
        self.assertEqual(issues["out_of_order"], 1)
        self.assertEqual(rows[0].submit_ts + 30 * 60, rows[1].submit_ts)   # sorted, UTC
        self.assertEqual(rows[1].key(), rows[2].key())                      # duplicates share a key

    def test_percentile(self):
        self.assertEqual(percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 50), 5)
        self.assertEqual(percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 90), 9)
        self.assertEqual(percentile([7], 95), 7)
        self.assertIsNone(percentile([], 50))


class FullTraceTests(unittest.TestCase):
    def test_week_replay(self):
        rows, _ = load_trace(TRACE)
        cfg = BrokerConfig()
        broker, counts, rejected = run_replay(rows, cfg)         # invariants checked at every step
        self.assertEqual(counts["rejected"], 2)                  # 3 and 16 GPUs
        self.assertEqual(counts["duplicates_collapsed"], 14)
        self.assertEqual(counts["submitted"] + counts["rejected"] + counts["duplicates_collapsed"], len(rows))
        self.assertTrue(all(j.status in ("succeeded", "failed", "cancelled") for j in broker.jobs.values()))
        self.assertEqual(len(broker.provider.alive_nodes()), 0)
        result = summarize(broker, counts)
        self.assertAlmostEqual(result["cost"]["totals"]["total_cost"], provider_bill(broker), 2)
        self.assertLessEqual(result["peak_nodes"], 10)

    def test_replay_is_deterministic(self):
        rows, _ = load_trace(TRACE)
        a = summarize(*run_replay(rows, BrokerConfig())[:2])
        b = summarize(*run_replay(rows, BrokerConfig())[:2])
        self.assertEqual(a["cost"], b["cost"])


if __name__ == "__main__":
    unittest.main()
