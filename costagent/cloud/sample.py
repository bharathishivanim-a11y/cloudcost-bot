"""Realistic fake AWS account, so everything can be built and demoed with no
AWS account. It even remembers fixes (a stopped server stays stopped)."""
import random
from datetime import date, datetime, timedelta, timezone

from ..models import Address, Alarm, Change, CostLine, Instance, Snapshot, Volume


class SampleProvider:
    account_label = "Sample AWS account (demo data)"

    def __init__(self, today: date | None = None):
        self.today = today or date.today()
        self.instances = [
            Instance("i-0a1b2c3d4e5f60001", "api-server-1", "m5.xlarge", "running", 0.192, 41.0, 5200),
            Instance("i-0a1b2c3d4e5f60002", "api-server-2", "m5.xlarge", "running", 0.192, 38.5, 4900),
            Instance("i-0a1b2c3d4e5f60003", "old-staging-web", "t3.large", "running", 0.0832, 1.2, 3.1),
            Instance("i-0a1b2c3d4e5f60004", "ml-experiment-gpu", "g4dn.xlarge", "running", 0.526, 0.4, 0.8),
            Instance("i-0a1b2c3d4e5f60005", "jenkins-old", "m5.large", "running", 0.096, 2.8, 11.0),
            Instance("i-0a1b2c3d4e5f60006", "db-replica", "r5.large", "running", 0.126, 22.0, 880),
        ]
        self.volumes = [
            Volume("vol-0aa0000000000001", 500, "gp2", "available", 0.10, days_unattached=63),
            Volume("vol-0aa0000000000002", 100, "gp3", "available", 0.08, days_unattached=12),
            Volume("vol-0aa0000000000003", 200, "gp3", "in-use", 0.08),
            Volume("vol-0aa0000000000004", 1000, "io1", "available", 0.125, days_unattached=140),
        ]
        self.addresses = [
            Address("eipalloc-0001", "54.12.34.56", associated=True),
            Address("eipalloc-0002", "3.210.98.76", associated=False),
            Address("eipalloc-0003", "18.200.1.2", associated=False),
        ]
        self.snapshots = [
            Snapshot("snap-0bb0000000000001", "vol-old1", 800, 410),
            Snapshot("snap-0bb0000000000002", "vol-old2", 250, 220),
            Snapshot("snap-0bb0000000000003", "vol-0aa0000000000003", 200, 5),
            Snapshot("snap-0bb0000000000004", "vol-ami", 50, 300, used_by_image=True),
        ]
        self._backup_counter = 0

    # ---------- reading ----------
    def list_instances(self): return list(self.instances)
    def list_volumes(self): return list(self.volumes)
    def list_addresses(self): return list(self.addresses)
    def list_snapshots(self): return list(self.snapshots)

    def daily_costs(self, days: int = 30) -> list[CostLine]:
        """Steady spend, with a spike yesterday: EC2 jumped when auto scaling
        added 6 servers after a bad deploy (ties in with the incident below)."""
        rng = random.Random(42)
        base = {"EC2": 38.0, "EBS": 14.5, "RDS": 21.0, "S3": 4.2, "Data transfer": 6.3, "CloudWatch": 1.9}
        lines = []
        for i in range(days, 0, -1):
            day = self.today - timedelta(days=i)
            for svc, amt in base.items():
                value = amt * rng.uniform(0.94, 1.06)
                if i == 1 and svc == "EC2":
                    value += 27.6          # 6 extra m5.xlarge for ~24h
                if i == 1 and svc == "Data transfer":
                    value += 3.1
                lines.append(CostLine(day, svc, round(value, 2)))
        return lines

    def list_alarms(self):
        return [a for a in [self.get_alarm("api-high-cpu")] if a]

    def get_alarm(self, name: str):
        if name != "api-high-cpu":
            return None
        started = datetime.now(timezone.utc) - timedelta(hours=26)
        return Alarm(
            name="api-high-cpu",
            resource="asg/api-servers",
            metric="CPUUtilization (average)",
            threshold="> 80% for 10 minutes",
            value="94%",
            started_at=started.strftime("%Y-%m-%d %H:%M UTC"),
            description="API servers are running hot.",
        )

    def recent_logs(self, resource: str, minutes: int = 60) -> list[str]:
        return [
            "ERROR payments-client: timeout calling api.payments.example after 30s (attempt 1/∞)",
            "ERROR payments-client: timeout calling api.payments.example after 30s (attempt 2/∞)",
            "WARN  retry-policy: max_attempts not set, using unlimited retries",
            "ERROR payments-client: timeout calling api.payments.example after 30s (attempt 57/∞)",
            "INFO  autoscaling: scaling api-servers from 2 to 8 instances (CPU 94%)",
            "ERROR http: 503 Service Unavailable on POST /checkout (p99 latency 12.4s)",
        ]

    def recent_changes(self, hours: int = 48) -> list[Change]:
        now = datetime.now(timezone.utc)
        fmt = lambda h: (now - timedelta(hours=h)).strftime("%Y-%m-%d %H:%M UTC")
        return [
            Change(fmt(27), "deploy-bot", "Deployed api v2.3.1: 'new payments client with retries'"),
            Change(fmt(26), "aws-autoscaling", "api-servers desired capacity 2 → 8"),
            Change(fmt(40), "priya", "Changed RDS backup window"),
        ]

    def incident_cost_per_day(self, alarm, changes) -> float:
        """Extra servers added by auto scaling during the incident."""
        import re
        added = 0
        for c in changes:
            m = re.search(r"capacity (\d+) → (\d+)", c.what)
            if m:
                added += int(m.group(2)) - int(m.group(1))
        hourly = next((i.hourly_price for i in self.instances if i.name.startswith("api-server")), 0.0)
        return round(added * hourly * 24, 2)

    # ---------- backups ----------
    def _new_id(self, prefix):
        self._backup_counter += 1
        return f"{prefix}-backup{self._backup_counter:04d}"

    def backup_instance(self, instance_id): return self._new_id("ami")
    def backup_volume(self, volume_id): return self._new_id("snap")

    # ---------- fixes ----------
    def stop_instance(self, instance_id):
        for i in self.instances:
            if i.id == instance_id:
                i.state = "stopped"

    def delete_volume(self, volume_id):
        self.volumes = [v for v in self.volumes if v.id != volume_id]

    def release_address(self, allocation_id):
        self.addresses = [a for a in self.addresses if a.allocation_id != allocation_id]

    def archive_snapshot(self, snapshot_id):
        for s in self.snapshots:
            if s.id == snapshot_id:
                s.tier = "archive"
