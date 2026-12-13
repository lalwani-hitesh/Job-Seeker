"""Queue ordering policies. Lower sort_key = scheduled first.

fair  (default): priority level first (with ageing), then the team that has
                 used the fewest GPU-seconds recently, then first come first served.
fifo  (baseline): priority level first, then first come first served.
"""
from .models import PRIORITY_LEVEL


class FairSharePolicy:
    name = "fair"

    def __init__(self, config):
        self.aging_seconds = config.aging_minutes * 60
        self.weights = config.team_weights

    def level(self, job, now):
        """low=0, normal=1, high=2, plus 1 per aging period waited (max 2).

        Ageing means a low job that waits 2 hours ranks like a high job, so
        nothing starves. Capped at 2 so it never beats a fresh high job
        by more than a tie on level.
        """
        waited = max(0, now - job.submitted_at)
        return min(2, PRIORITY_LEVEL[job.priority] + waited // self.aging_seconds)

    def sort_key(self, job, now, usage):
        weight = self.weights.get(job.team, 1.0)
        return (-self.level(job, now), usage.get(job.team, 0) / weight,
                job.submitted_at, job.job_id)


class FifoPolicy:
    name = "fifo"

    def __init__(self, config):
        pass

    def sort_key(self, job, now, usage):
        return (-PRIORITY_LEVEL[job.priority], job.submitted_at, job.job_id)


def make_policy(config):
    policies = {"fair": FairSharePolicy, "fifo": FifoPolicy}
    if config.policy not in policies:
        raise ValueError("unknown policy %r (use fair or fifo)" % config.policy)
    return policies[config.policy](config)
