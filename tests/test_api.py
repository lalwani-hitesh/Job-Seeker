import json
import threading
import unittest
import urllib.error
import urllib.request

from jobbroker.api import make_server
from tests.helpers import make_broker


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.broker = make_broker()
        cls.server = make_server(cls.broker, "127.0.0.1", 0)       # port 0 = any free port
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode())
        except urllib.error.HTTPError as err:
            body = json.loads(err.read())
            err.close()
            return err.code, body

    def test_full_flow(self):
        code, job = self.call("POST", "/jobs", {"team": "vision", "gpus": 1, "estimated_minutes": 20,
                                                "priority": "high", "idempotency_key": "flow-1"})
        self.assertEqual(code, 201)
        code, again = self.call("POST", "/jobs", {"team": "vision", "gpus": 1, "estimated_minutes": 20,
                                                  "priority": "high", "idempotency_key": "flow-1"})
        self.assertEqual((code, again["job_id"]), (200, job["job_id"]))
        self.assertEqual(self.call("GET", "/jobs/" + job["job_id"])[1]["status"], "queued")
        self.assertEqual(self.call("GET", "/queue")[1]["queue"][0]["job_id"], job["job_id"])
        self.assertEqual(len(self.call("GET", "/nodes")[1]["nodes"]), 1)

        self.call("POST", "/clock/advance", {"seconds": 6 * 60})
        self.assertEqual(self.call("GET", "/jobs/" + job["job_id"])[1]["status"], "running")
        self.call("POST", "/clock/advance", {"seconds": 30 * 60})
        self.assertEqual(self.call("GET", "/jobs/" + job["job_id"])[1]["status"], "succeeded")

        code, report = self.call("GET", "/cost")
        self.assertEqual(code, 200)
        self.assertEqual(report["teams"][0]["team"], "vision")
        self.assertGreater(report["totals"]["total_cost"], 0)

    def test_cancel_and_errors(self):
        code, job = self.call("POST", "/jobs", {"team": "nlp", "gpus": 2, "estimated_minutes": 5})
        self.assertEqual(self.call("POST", "/jobs/%s/cancel" % job["job_id"])[1]["status"], "cancelled")
        self.assertEqual(self.call("POST", "/jobs/%s/cancel" % job["job_id"])[0], 409)
        self.assertEqual(self.call("POST", "/jobs", {"team": "nlp", "gpus": 3, "estimated_minutes": 5})[0], 400)
        self.assertEqual(self.call("POST", "/jobs", {"team": "nlp"})[0], 400)
        self.assertEqual(self.call("GET", "/jobs/job-999999")[0], 404)
        self.assertEqual(self.call("GET", "/nope")[0], 404)
        self.assertEqual(self.call("GET", "/cost?start=garbage")[0], 400)

    def test_health_and_metrics(self):
        self.assertEqual(self.call("GET", "/healthz")[1]["status"], "ok")
        code, text = self.call("GET", "/metrics")
        self.assertEqual(code, 200)
        self.assertIn("broker_jobs{status=\"queued\"}", text)


if __name__ == "__main__":
    unittest.main()
