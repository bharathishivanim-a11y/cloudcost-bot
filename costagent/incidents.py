"""Step 7: incident summaries. When an alarm fires, gather logs and recent
changes, estimate what it's costing, and post a short summary."""
from .models import HOURS_PER_MONTH


def build_incident(cloud, explainer, alarm_name: str):
    alarm = cloud.get_alarm(alarm_name)
    if not alarm:
        return None
    logs = cloud.recent_logs(alarm.resource, 60)
    changes = cloud.recent_changes(48)
    cost = cloud.incident_cost_per_day(alarm, changes)
    summary = explainer.incident_summary(alarm, logs, changes, cost)
    return {"alarm": alarm, "summary": summary, "cost_per_day": cost,
            "monthly_if_unfixed": round(cost / 24 * HOURS_PER_MONTH, 2)}
