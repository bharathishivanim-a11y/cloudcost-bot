"""Yesterday's spend and spike detection."""
from collections import defaultdict
from dataclasses import dataclass

SPIKE_PERCENT = 25.0
SPIKE_MIN_DOLLARS = 5.0


@dataclass
class SpendSummary:
    yesterday: str
    yesterday_total: float
    baseline_avg: float          # average of the 7 days before yesterday
    change_percent: float
    is_spike: bool
    top_service: str             # service that grew the most
    top_service_delta: float
    by_service: dict             # yesterday's cost per service


def summarize_spend(lines) -> SpendSummary:
    per_day = defaultdict(float)
    per_day_service = defaultdict(lambda: defaultdict(float))
    for l in lines:
        per_day[l.day] += l.amount
        per_day_service[l.day][l.service] += l.amount
    days = sorted(per_day)
    yesterday = days[-1]
    prior = days[-8:-1]
    baseline = sum(per_day[d] for d in prior) / len(prior)
    total = per_day[yesterday]
    change = (total - baseline) / baseline * 100 if baseline else 0.0

    deltas = {}
    for svc, amt in per_day_service[yesterday].items():
        base = sum(per_day_service[d][svc] for d in prior) / len(prior)
        deltas[svc] = amt - base
    top = max(deltas, key=deltas.get)

    return SpendSummary(
        yesterday=yesterday.isoformat(),
        yesterday_total=round(total, 2),
        baseline_avg=round(baseline, 2),
        change_percent=round(change, 1),
        is_spike=change >= SPIKE_PERCENT and (total - baseline) >= SPIKE_MIN_DOLLARS,
        top_service=top,
        top_service_delta=round(deltas[top], 2),
        by_service={k: round(v, 2) for k, v in sorted(per_day_service[yesterday].items(), key=lambda kv: -kv[1])},
    )
