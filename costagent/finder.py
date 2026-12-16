"""Step 3: the waste finder. Pure rules, no AI, so the numbers are always exact."""
from .models import HOURS_PER_MONTH, Finding

IDLE_CPU_PERCENT = 5.0
IDLE_NETWORK_MB = 50.0
OLD_SNAPSHOT_DAYS = 90
SNAPSHOT_STANDARD_PER_GB = 0.05
SNAPSHOT_ARCHIVE_PER_GB = 0.0125


def find_waste(cloud) -> list[Finding]:
    findings: list[Finding] = []

    for i in cloud.list_instances():
        if i.state == "running" and i.avg_cpu_14d < IDLE_CPU_PERCENT and i.avg_network_mb_14d < IDLE_NETWORK_MB:
            cost = round(i.hourly_price * HOURS_PER_MONTH, 2)
            findings.append(Finding(
                id=f"idle_instance:{i.id}", kind="idle_instance", resource_id=i.id,
                title=f"Idle server `{i.name}` ({i.type})",
                detail=f"Average CPU {i.avg_cpu_14d}% and {i.avg_network_mb_14d} MB/day of traffic over 14 days.",
                monthly_cost=cost, monthly_saving=cost,
                fix="Stop the server. It can be started again any time.",
                backup="Save a full image of the server first.",
                region=i.region, extra={"name": i.name, "type": i.type},
            ))

    for v in cloud.list_volumes():
        if v.state == "available":
            cost = round(v.size_gb * v.price_per_gb, 2)
            findings.append(Finding(
                id=f"unattached_volume:{v.id}", kind="unattached_volume", resource_id=v.id,
                title=f"Unattached disk `{v.id}` ({v.size_gb} GB {v.type})",
                detail=(f"Not connected to any server for {v.days_unattached} days." if v.days_unattached >= 0
                        else "Not connected to any server."),
                monthly_cost=cost,
                monthly_saving=round(cost - v.size_gb * SNAPSHOT_STANDARD_PER_GB, 2),
                fix="Delete the disk.",
                backup="Take a snapshot first, so the data can be restored.",
                region=v.region, extra={"size_gb": v.size_gb},
            ))

    for a in cloud.list_addresses():
        if not a.associated:
            findings.append(Finding(
                id=f"unused_ip:{a.allocation_id}", kind="unused_ip", resource_id=a.allocation_id,
                title=f"Unused IP address {a.public_ip}",
                detail="Reserved but not attached to anything.",
                monthly_cost=a.monthly_price, monthly_saving=a.monthly_price,
                fix="Release the IP address.",
                backup="Record the address in the log. Note: AWS may not give the same IP back.",
                region=a.region, extra={"public_ip": a.public_ip},
            ))

    for s in cloud.list_snapshots():
        if s.tier == "standard" and s.age_days > OLD_SNAPSHOT_DAYS and not s.used_by_image:
            cost = round(s.size_gb * SNAPSHOT_STANDARD_PER_GB, 2)
            findings.append(Finding(
                id=f"old_snapshot:{s.id}", kind="old_snapshot", resource_id=s.id,
                title=f"Old snapshot `{s.id}` ({s.size_gb} GB, {s.age_days} days old)",
                detail="Not used by any server image.",
                monthly_cost=cost,
                monthly_saving=round(cost - s.size_gb * SNAPSHOT_ARCHIVE_PER_GB, 2),
                fix="Move it to the archive tier (75% cheaper). Nothing is deleted.",
                backup="No backup needed: the snapshot is kept.",
                region=s.region,
            ))

    findings.sort(key=lambda f: f.monthly_saving, reverse=True)
    return findings
