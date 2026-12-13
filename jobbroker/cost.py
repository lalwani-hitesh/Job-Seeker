"""Cost report: GPU-hours and money per team for a time window.

Attribution rules (the node bill is split second by second):

 * busy cost   - the share of the node used by a team's running jobs
                 (gpus_used / node_gpus * node price). Charged to that team.
 * idle cost   - the unused GPUs of a node *while a team's job is running on
                 it*. Charged to that team, because the isolation rule means
                 nobody else could use those GPUs.
 * overhead    - node time with no job at all: boot time, waiting to be
                 reaped, the 10-minute minimum, failed launches. This is the
                 platform's cost (it depends on scheduler/reaper settings, not
                 on any team). It is shown on its own line and also spread
                 over the teams in proportion to busy cost, so that the team
                 charges add up to the real provider bill.
"""
from .models import MIN_BILLED_SECONDS  # noqa: F401  (documented rule)

HOUR = 3600.0


def cost_report(nodes, runs, window_start, window_end, now):
    """nodes: iterable of Node, runs: iterable of Run. Times are epoch seconds."""
    busy = {}          # team -> money
    idle = {}          # team -> money
    gpu_seconds = {}   # team -> GPU-seconds
    overhead = 0.0

    runs_by_node = {}
    for run in runs:
        runs_by_node.setdefault(run.node_id, []).append(run)

    for node in nodes:
        lo = max(node.launched_at, window_start)
        hi = min(node.billed_until(now), window_end)
        if hi <= lo:
            continue
        node_runs = runs_by_node.get(node.node_id, [])
        spans = [(r, r.start, r.end if r.end is not None else now) for r in node_runs]

        # Split the billed time at every point where something changes.
        cuts = {lo, hi}
        for _, start, end in spans:
            for t in (start, end):
                if lo < t < hi:
                    cuts.add(t)
        cuts = sorted(cuts)

        for a, b in zip(cuts, cuts[1:]):
            money = node.price_per_hour * (b - a) / HOUR
            active = [r for r, start, end in spans if start <= a and end >= b]
            if not active:
                overhead += money
                continue
            per_gpu = money / node.gpus
            used = 0
            for r in active:
                busy[r.team] = busy.get(r.team, 0.0) + per_gpu * r.gpus
                gpu_seconds[r.team] = gpu_seconds.get(r.team, 0) + r.gpus * (b - a)
                used += r.gpus
            unused = node.gpus - used
            if unused > 0:
                # Isolation => all active runs belong to one team; if that is
                # ever violated, split the unused part evenly instead of failing.
                owners = sorted({r.team for r in active})
                for team in owners:
                    idle[team] = idle.get(team, 0.0) + per_gpu * unused / len(owners)

    teams = sorted(set(busy) | set(idle))
    total_busy = sum(busy.values())
    rows = []
    for team in teams:
        share = (busy.get(team, 0.0) / total_busy) if total_busy else 0.0
        overhead_share = overhead * share
        rows.append({
            "team": team,
            "gpu_hours": round(gpu_seconds.get(team, 0) / HOUR, 4),
            "busy_cost": round(busy.get(team, 0.0), 4),
            "idle_cost": round(idle.get(team, 0.0), 4),
            "overhead_share": round(overhead_share, 4),
            "total_cost": round(busy.get(team, 0.0) + idle.get(team, 0.0) + overhead_share, 4),
        })

    total_idle = sum(idle.values())
    total = total_busy + total_idle + overhead
    return {
        "window_start": window_start,
        "window_end": window_end,
        "teams": rows,
        "totals": {
            "gpu_hours": round(sum(gpu_seconds.values()) / HOUR, 4),
            "busy_cost": round(total_busy, 4),
            "idle_cost": round(total_idle, 4),
            "overhead_cost": round(overhead, 4),
            "total_cost": round(total, 4),
            # Finance's question: what share of the bill was not real work?
            "wasted_share": round((total_idle + overhead) / total, 4) if total else 0.0,
        },
    }
