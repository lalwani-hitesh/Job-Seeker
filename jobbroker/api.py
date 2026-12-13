"""Small HTTP API on top of the Broker (standard library only).

Routes are documented in docs/API.md. All bodies are JSON.
"""
import json
import logging
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .broker import Broker
from .models import (
    Conflict, NotFound, ValidationError, parse_time, to_iso, ALIVE_NODE_STATES,
)

log = logging.getLogger("jobbroker.api")


# ------------------------------------------------------------ JSON shaping
def job_json(job):
    return {
        "job_id": job.job_id, "team": job.team, "gpus": job.gpus,
        "estimated_minutes": job.estimated_minutes, "priority": job.priority,
        "status": job.status, "idempotency_key": job.idempotency_key,
        "submitted_at": to_iso(job.submitted_at), "started_at": to_iso(job.started_at),
        "first_started_at": to_iso(job.first_started_at),
        "finished_at": to_iso(job.finished_at), "node_id": job.node_id,
        "attempts": job.attempts,
    }


def node_json(node, load):
    return {
        "node_id": node.node_id, "type": node.node_type, "gpus": node.gpus,
        "spot": node.spot, "state": node.state, "team": load.team,
        "gpus_used": load.used, "launched_at": to_iso(node.launched_at),
        "ready_at": to_iso(node.ready_at) if node.fail_at is None else None,
        "terminated_at": to_iso(node.terminated_at), "end_reason": node.end_reason,
    }


def metrics_text(broker):
    """Prometheus text format."""
    s = broker.summary()
    lines = []

    def add(name, help_text, value, labels=""):
        if not any(l.startswith("# HELP " + name + " ") for l in lines):
            lines.append("# HELP %s %s" % (name, help_text))
            lines.append("# TYPE %s gauge" % name)
        lines.append("%s%s %s" % (name, labels, value))

    for status in ("queued", "running", "succeeded", "failed", "cancelled"):
        add("broker_jobs", "Jobs by status", s["jobs_by_status"].get(status, 0),
            '{status="%s"}' % status)
    for state in ALIVE_NODE_STATES:
        add("broker_nodes", "Alive nodes by state", s["nodes_by_state"][state],
            '{state="%s"}' % state)
    add("broker_gpus_total", "GPUs on ready nodes", s["gpus_total"])
    add("broker_gpus_used", "GPUs in use", s["gpus_used"])
    add("broker_launch_failures_total", "Nodes that never became ready", s["launch_failures"])
    add("broker_capacity_errors_total", "CapacityUnavailable errors", s["capacity_errors"])
    add("broker_spot_interruptions_total", "Spot nodes taken back", s["interruptions"])
    add("broker_oldest_queued_seconds", "Age of the oldest queued job",
        max([broker.now - j.submitted_at for j in broker.jobs.values()
             if j.status == "queued"] or [0]))
    add("broker_sim_time_seconds", "Simulated clock", broker.now)
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------- handler
class Handler(BaseHTTPRequestHandler):
    server_version = "JobBroker/1.0"
    broker = None      # set by make_server
    lock = None

    def log_message(self, fmt, *args):          # use our logger, not stderr
        log.info("%s %s", self.address_string(), fmt % args)

    # -- plumbing
    def _send(self, code, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else (
            body.encode() if isinstance(body, str) else json.dumps(body).encode())
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length == 0:
            return {}
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError:
            raise ValidationError("body must be valid JSON")
        if not isinstance(body, dict):
            raise ValidationError("body must be a JSON object")
        return body

    def _dispatch(self, method):
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            with self.lock:
                code, payload = self._route(method, url.path, query)
            if isinstance(payload, tuple):           # (text, content_type)
                self._send(code, payload[0], payload[1])
            else:
                self._send(code, payload)
        except ValidationError as err:
            self._send(400, {"error": str(err)})
        except NotFound as err:
            self._send(404, {"error": "not found: %s" % err})
        except Conflict as err:
            self._send(409, {"error": str(err)})
        except Exception:                            # never leak a stack trace
            log.exception("unhandled error")
            self._send(500, {"error": "internal error"})

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    # -- routing
    def _route(self, method, path, query):
        b = self.broker
        if method == "GET" and path == "/healthz":
            return 200, {"status": "ok", "sim_time": to_iso(b.now)}
        if method == "GET" and path == "/metrics":
            return 200, (metrics_text(b), "text/plain; version=0.0.4")

        if method == "POST" and path == "/jobs":
            body = self._body()
            key = body.get("idempotency_key") or self.headers.get("Idempotency-Key")
            job, created = b.submit_job(
                team=body.get("team"), gpus=body.get("gpus"),
                estimated_minutes=body.get("estimated_minutes"),
                priority=body.get("priority", "normal"), idempotency_key=key,
                simulated_actual_minutes=body.get("simulated_actual_minutes"),
                simulated_outcome=body.get("simulated_outcome", "succeeded"))
            return (201 if created else 200), job_json(job)
        if method == "GET" and path == "/jobs":
            jobs = b.list_jobs(status=query.get("status"), team=query.get("team"))
            return 200, {"jobs": [job_json(j) for j in jobs]}

        match = re.fullmatch(r"/jobs/([\w-]+)(?:/(cancel|complete))?", path)
        if match:
            job_id, action = match.groups()
            if method == "GET" and action is None:
                return 200, job_json(b.get_job(job_id))
            if method == "POST" and action == "cancel":
                return 200, job_json(b.cancel_job(job_id))
            if method == "POST" and action == "complete":
                outcome = self._body().get("outcome", "succeeded")
                return 200, job_json(b.complete_job(job_id, outcome))

        if method == "GET" and path == "/queue":
            return 200, {"queue": [job_json(j) for j in b.queue()]}
        if method == "GET" and path == "/nodes":
            views = b.node_views()
            if query.get("all") != "true":
                views = [(n, l) for n, l in views if n.state in ALIVE_NODE_STATES]
            return 200, {"nodes": [node_json(n, l) for n, l in views]}

        if method == "GET" and path == "/cost":
            try:
                start = parse_time(query["start"]) if "start" in query else b.cfg.start_time
                end = parse_time(query["end"]) if "end" in query else b.now
            except ValueError:
                raise ValidationError("start/end must be ISO-8601 times, e.g. 2025-03-03T00:00:00Z")
            if end <= start:
                raise ValidationError("end must be after start")
            report = b.cost(start, end)
            report["window_start"], report["window_end"] = to_iso(start), to_iso(end)
            return 200, report

        if method == "GET" and path == "/clock":
            return 200, {"now": to_iso(b.now)}
        if method == "POST" and path == "/clock/advance":
            body = self._body()
            if "seconds" in body:
                if not isinstance(body["seconds"], int) or body["seconds"] < 0:
                    raise ValidationError("seconds must be a non-negative integer")
                target = b.now + body["seconds"]
            elif "to" in body:
                try:
                    target = parse_time(body["to"])
                except (ValueError, AttributeError):
                    raise ValidationError("'to' must be an ISO-8601 time")
            else:
                raise ValidationError("give either 'seconds' or 'to'")
            b.advance_to(target)
            return 200, {"now": to_iso(b.now)}

        raise NotFound(path)


def make_server(broker, host="127.0.0.1", port=8080):
    """Build (not start) a threaded HTTP server around the broker."""
    handler = type("BoundHandler", (Handler,), {"broker": broker, "lock": threading.Lock()})
    return ThreadingHTTPServer((host, port), handler)
