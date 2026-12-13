"""Replay a trace CSV through the broker on the simulated clock.

Usage:
    python -m jobbroker.replay data/01a_trace.csv            # one run
    python -m jobbroker.replay data/01a_trace.csv --compare  # policy comparison
"""
import argparse
import csv
import hashlib
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from .broker import Broker
from .config import BrokerConfig
from .models import ValidationError, to_iso

REQUIRED = ["submitted_at", "team", "gpus", "estimated_minutes", "actual_minutes",
            "priority", "outcome"]


@dataclass
class TraceRow:
    line: int
    submit_ts: int
    team: str
    gpus: int
    estimated_minutes: int
    actual_minutes: int
    priority: str
    outcome: str

    def key(self):
        """Idempotency key: identical rows are the same submission sent twice."""
        text = "|".join(str(v) for v in (self.submit_ts, self.team, self.gpus,
                                         self.estimated_minutes, self.actual_minutes,
                                         self.priority, self.outcome))
        return hashlib.sha1(text.encode()).hexdigest()[:16]


# ----------------------------------------------------------------- loading
def parse_timestamp(text):
    """ISO time -> UTC epoch seconds. Rows with an offset (+01:00) are converted;
    a time with no offset is assumed to be UTC."""
    text = text.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def load_trace(path):
    """Read and clean the CSV. Returns (rows sorted by time, issues dict).

    Cleaning decisions (all counted in `issues`):
      * timestamps with a UTC offset are converted to UTC
      * rows are sorted by time (the file is slightly out of order)
      * unreadable rows (bad time/number/priority/outcome) are skipped
      * rows with gpus not in 1/2/4/8 are NOT dropped here - they are sent to
        the broker, which rejects them with the same validation as the API
      * exact duplicate rows are kept: they go through the broker with the same
        idempotency key and therefore collapse into one job
    """
    issues = {"rows_read": 0, "non_utc_timestamps": 0, "out_of_order": 0,
              "unreadable_rows": 0, "unreadable_examples": []}
    rows = []
    with open(path, newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError("trace is missing columns: %s" % missing)
        for line, raw in enumerate(reader, start=2):
            issues["rows_read"] += 1
            try:
                stamp = raw["submitted_at"].strip()
                row = TraceRow(
                    line=line, submit_ts=parse_timestamp(stamp),
                    team=raw["team"].strip().lower(), gpus=int(raw["gpus"]),
                    estimated_minutes=int(raw["estimated_minutes"]),
                    actual_minutes=int(raw["actual_minutes"]),
                    priority=raw["priority"].strip().lower(),
                    outcome=raw["outcome"].strip().lower())
                if row.actual_minutes <= 0 or row.outcome not in ("succeeded", "failed", "cancelled"):
                    raise ValueError("bad actual_minutes/outcome")
                if not stamp.endswith("Z"):
                    issues["non_utc_timestamps"] += 1
            except (ValueError, TypeError, AttributeError) as err:
                issues["unreadable_rows"] += 1
                issues["unreadable_examples"].append("line %d: %s" % (line, err))
                continue
            if rows and row.submit_ts < rows[-1].submit_ts:
                issues["out_of_order"] += 1
            rows.append(row)
    rows.sort(key=lambda r: (r.submit_ts, r.line))     # stable, keeps file order
    return rows, issues


# ------------------------------------------------------------------ replay
def run_replay(rows, config):
    """Feed rows to a fresh broker in time order, then run until all is done."""
    config = replace(config, check_invariants=True, db_path=None)
    broker = Broker(config)
    config.start_time = min(r.submit_ts for r in rows)
    broker.now = config.start_time
    counts = {"submitted": 0, "duplicates_collapsed": 0, "rejected": 0}
    rejected = []
    for row in rows:
        broker.advance_to(max(broker.now, row.submit_ts))
        try:
            _, created = broker.submit_job(
                team=row.team, gpus=row.gpus, estimated_minutes=row.estimated_minutes,
                priority=row.priority, idempotency_key=row.key(),
                simulated_actual_minutes=row.actual_minutes, simulated_outcome=row.outcome)
        except ValidationError as err:
            counts["rejected"] += 1
            rejected.append("line %d (%s, %d GPUs): %s" % (row.line, row.team, row.gpus, err))
            continue
        counts["submitted" if created else "duplicates_collapsed"] += 1
    broker.drain()
    return broker, counts, rejected


# ------------------------------------------------------------------ report
def percentile(values, pct):
    """Nearest-rank percentile (always returns a value that really occurred)."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * pct // 100))     # ceil(n * pct / 100)
    return ordered[int(rank) - 1]


def wait_stats(broker):
    """Per team: wait = first start - submit, in minutes."""
    waits = {}
    for job in broker.jobs.values():
        if job.first_started_at is not None:
            waits.setdefault(job.team, []).append((job.first_started_at - job.submitted_at) / 60.0)
    waits["ALL"] = [w for team_waits in list(waits.values()) for w in team_waits]
    table = []
    for team in sorted(waits, key=lambda t: (t == "ALL", t)):
        w = waits[team]
        table.append({
            "team": team, "jobs": len(w),
            "p50": percentile(w, 50), "p90": percentile(w, 90),
            "p95": percentile(w, 95), "max": max(w),
            "within_10min": 100.0 * sum(1 for x in w if x <= 10) / len(w),
        })
    return table


def summarize(broker, counts):
    start = min(j.submitted_at for j in broker.jobs.values())
    cost = broker.cost(start, broker.now)
    peak = _peak_nodes(broker)
    return {
        "waits": wait_stats(broker), "cost": cost, "peak_nodes": peak,
        "end": broker.now, "counts": counts,
        "stats": broker.stats,
        "restarted_jobs": sum(1 for j in broker.jobs.values() if j.attempts > 1),
        "never_started": sum(1 for j in broker.jobs.values() if j.first_started_at is None),
        "nodes_launched": len(broker.provider.nodes),
    }


def _peak_nodes(broker):
    events = []
    for node in broker.provider.nodes.values():
        events.append((node.launched_at, 1))
        events.append((node.terminated_at if node.terminated_at is not None else broker.now, -1))
    peak = current = 0
    for _, delta in sorted(events, key=lambda e: (e[0], e[1])):   # ends before starts
        current += delta
        peak = max(peak, current)
    return peak


def format_report(title, result):
    lines = ["### %s" % title, ""]
    lines.append("| team | jobs | wait p50 (min) | p90 | p95 | max | started <=10 min |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for w in result["waits"]:
        lines.append("| %s | %d | %.1f | %.1f | %.1f | %.1f | %.0f%% |" % (
            w["team"], w["jobs"], w["p50"], w["p90"], w["p95"], w["max"], w["within_10min"]))
    lines += ["", "| team | GPU-hours | busy $ | idle (held) $ | overhead share $ | total $ |",
              "|---|---:|---:|---:|---:|---:|"]
    for t in result["cost"]["teams"]:
        lines.append("| %s | %.1f | %.2f | %.2f | %.2f | %.2f |" % (
            t["team"], t["gpu_hours"], t["busy_cost"], t["idle_cost"],
            t["overhead_share"], t["total_cost"]))
    tot = result["cost"]["totals"]
    lines.append("| **all** | %.1f | %.2f | %.2f | %.2f | **%.2f** |" % (
        tot["gpu_hours"], tot["busy_cost"], tot["idle_cost"], tot["overhead_cost"], tot["total_cost"]))
    s = result["stats"]
    lines += ["", "wasted share of bill (idle + overhead): **%.0f%%** · nodes launched: %d · "
              "peak nodes: %d · launch failures: %d · capacity errors: %d · spot interruptions: %d "
              "· jobs restarted: %d · ends at %s" % (
                  100 * tot["wasted_share"], result["nodes_launched"], result["peak_nodes"],
                  s["launch_failures"], s["capacity_errors"], s["interruptions"],
                  result["restarted_jobs"], to_iso(result["end"])), ""]
    return "\n".join(lines)


def format_comparison(results):
    """One compact table: scenario -> headline numbers."""
    lines = ["| scenario | total $ | wasted % | p50 wait | p95 wait | max wait | <=10 min | restarts |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for name, result in results:
        allw = [w for w in result["waits"] if w["team"] == "ALL"][0]
        tot = result["cost"]["totals"]
        lines.append("| %s | %.2f | %.0f%% | %.1f | %.1f | %.1f | %.0f%% | %d |" % (
            name, tot["total_cost"], 100 * tot["wasted_share"], allw["p50"], allw["p95"],
            allw["max"], allw["within_10min"], result["restarted_jobs"]))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Replay a job trace through the broker")
    parser.add_argument("trace")
    parser.add_argument("--compare", action="store_true",
                        help="run the policy comparison and the idle-timeout sweep")
    parser.add_argument("--policy", default="fair", choices=["fair", "fifo"])
    parser.add_argument("--idle-minutes", type=int, default=5)
    parser.add_argument("--no-spot", action="store_true")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    rows, issues = load_trace(args.trace)
    print("## Data quality\n")
    print("- rows read: %d, unreadable: %d" % (issues["rows_read"], issues["unreadable_rows"]))
    print("- timestamps with a non-UTC offset (converted): %d" % issues["non_utc_timestamps"])
    print("- rows out of time order (sorted): %d\n" % issues["out_of_order"])

    def make_config(**changes):
        cfg = BrokerConfig(policy=args.policy, idle_minutes=args.idle_minutes,
                           use_spot=not args.no_spot)
        cfg.provider.seed = args.seed
        for name, value in changes.items():
            setattr(cfg, name, value)
        return cfg

    if not args.compare:
        broker, counts, rejected = run_replay(rows, make_config())
        print("submitted %(submitted)d, duplicates collapsed %(duplicates_collapsed)d, "
              "rejected %(rejected)d" % counts)
        for item in rejected:
            print("  rejected:", item)
        print()
        print(format_report("policy=%s idle=%dmin spot=%s" % (
            args.policy, args.idle_minutes, not args.no_spot), summarize(broker, counts)))
        return

    scenarios = [
        ("A  fair-share + spot (default)", {}),
        ("B  FIFO + priority + spot", {"policy": "fifo"}),
        ("C  fair-share, no spot", {"use_spot": False}),
        ("D  FIFO, no spot", {"policy": "fifo", "use_spot": False}),
    ]
    for pressure in (99, 3):
        label = "never (smallest node that fits)" if pressure == 99 else "from %d nodes" % pressure
        scenarios.append(("F  fair-share + spot, big nodes " + label, {"big_node_pressure": pressure}))
    for minutes in (0, 2, 10, 20):
        scenarios.append(("E  fair-share + spot, idle=%d min" % minutes, {"idle_minutes": minutes}))
    results = []
    for name, changes in scenarios:
        broker, counts, rejected = run_replay(rows, make_config(**changes))
        results.append((name, summarize(broker, counts)))
        if name.startswith("A"):
            first_counts, first_rejected = counts, rejected
    print("submitted %(submitted)d, duplicates collapsed %(duplicates_collapsed)d, "
          "rejected %(rejected)d" % first_counts)
    for item in first_rejected:
        print("  rejected:", item)
    print("\n## Comparison\n")
    print(format_comparison(results))
    print("\n## Detail\n")
    for name, result in results[:4]:
        print(format_report(name, result))


if __name__ == "__main__":
    main()
