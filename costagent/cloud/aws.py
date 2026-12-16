"""Real AWS backend (boto3). It uses whatever AWS credentials are set up on
the computer running the bot (for example `aws configure --profile cloudcost`
plus AWS_PROFILE=cloudcost in .env). Reading needs only the read-only policy in
aws/readonly-policy.json; fixes also need aws/fix-policy.json."""
import json
import logging
import os
from datetime import date, datetime, timedelta, timezone

import boto3

from ..models import HOURS_PER_MONTH, Address, Alarm, Change, CostLine, Instance, Snapshot, Volume

log = logging.getLogger(__name__)

# us-east-1 list prices, $ per GB-month. Close enough for most regions.
VOLUME_PRICE_PER_GB = {"gp2": 0.10, "gp3": 0.08, "io1": 0.125, "io2": 0.125,
                       "st1": 0.045, "sc1": 0.015, "standard": 0.05}
EIP_MONTHLY = 0.005 * HOURS_PER_MONTH

REGION_NAMES = {  # for the AWS Pricing API
    "us-east-1": "US East (N. Virginia)", "us-east-2": "US East (Ohio)",
    "us-west-1": "US West (N. California)", "us-west-2": "US West (Oregon)",
    "ca-central-1": "Canada (Central)", "eu-west-1": "EU (Ireland)", "eu-west-2": "EU (London)",
    "eu-west-3": "EU (Paris)", "eu-central-1": "EU (Frankfurt)", "eu-north-1": "EU (Stockholm)",
    "ap-south-1": "Asia Pacific (Mumbai)", "ap-southeast-1": "Asia Pacific (Singapore)",
    "ap-southeast-2": "Asia Pacific (Sydney)", "ap-northeast-1": "Asia Pacific (Tokyo)",
    "ap-northeast-2": "Asia Pacific (Seoul)", "sa-east-1": "South America (Sao Paulo)",
}


def _utcnow():
    return datetime.now(timezone.utc)


class AwsProvider:
    def __init__(self, session=None, regions=None):
        self.session = session or boto3.Session()
        env_regions = [r.strip() for r in os.environ.get("AWS_REGIONS", "").split(",") if r.strip()]
        self.regions = regions or env_regions or [self.session.region_name or "us-east-1"]
        self.log_groups = [g.strip() for g in os.environ.get("AWS_LOG_GROUPS", "").split(",") if g.strip()]
        self._price_cache: dict[tuple, float] = {}
        self._cost_cache: tuple | None = None
        try:
            account = self.session.client("sts").get_caller_identity()["Account"]
        except Exception:
            account = "unknown"
        self.account_label = f"AWS account {account} · {', '.join(self.regions)}"

    def _c(self, service, region=None):
        return self.session.client(service, region_name=region or self.regions[0])

    # ---------- prices ----------
    def instance_hourly_price(self, instance_type: str, region: str) -> float:
        key = (instance_type, region)
        if key in self._price_cache:
            return self._price_cache[key]
        price = 0.0
        try:
            resp = self.session.client("pricing", region_name="us-east-1").get_products(
                ServiceCode="AmazonEC2", MaxResults=1, Filters=[
                    {"Type": "TERM_MATCH", "Field": f, "Value": v} for f, v in [
                        ("instanceType", instance_type), ("location", REGION_NAMES.get(region, region)),
                        ("operatingSystem", "Linux"), ("tenancy", "Shared"),
                        ("preInstalledSw", "NA"), ("capacitystatus", "Used")]])
            product = json.loads(resp["PriceList"][0])
            term = next(iter(product["terms"]["OnDemand"].values()))
            price = float(next(iter(term["priceDimensions"].values()))["pricePerUnit"]["USD"])
        except Exception as e:
            log.warning("No price found for %s in %s: %s", instance_type, region, e)
        self._price_cache[key] = price
        return price

    # ---------- reading ----------
    def _daily_avg(self, cw, metric, instance_id, stat, days=14):
        end = _utcnow()
        pts = cw.get_metric_statistics(
            Namespace="AWS/EC2", MetricName=metric, StartTime=end - timedelta(days=days), EndTime=end,
            Period=86400, Statistics=[stat], Dimensions=[{"Name": "InstanceId", "Value": instance_id}],
        )["Datapoints"]
        return sum(p[stat] for p in pts) / len(pts) if pts else None

    def list_instances(self):
        out = []
        for region in self.regions:
            ec2, cw = self._c("ec2", region), self._c("cloudwatch", region)
            for page in ec2.get_paginator("describe_instances").paginate(
                    Filters=[{"Name": "instance-state-name", "Values": ["running"]}]):
                for r in page["Reservations"]:
                    for i in r["Instances"]:
                        launched = i.get("LaunchTime")
                        if launched and (_utcnow() - launched).days < 14:
                            continue  # too new to judge as idle
                        cpu = self._daily_avg(cw, "CPUUtilization", i["InstanceId"], "Average")
                        net_in = self._daily_avg(cw, "NetworkIn", i["InstanceId"], "Sum") or 0
                        net_out = self._daily_avg(cw, "NetworkOut", i["InstanceId"], "Sum") or 0
                        if cpu is None:
                            continue  # no metrics, don't guess
                        name = next((t["Value"] for t in i.get("Tags", []) if t["Key"] == "Name"), i["InstanceId"])
                        out.append(Instance(i["InstanceId"], name, i["InstanceType"], "running",
                                            self.instance_hourly_price(i["InstanceType"], region),
                                            round(cpu, 1), round((net_in + net_out) / 1e6, 1), region))
        return out

    def list_volumes(self):
        out = []
        for region in self.regions:
            for page in self._c("ec2", region).get_paginator("describe_volumes").paginate(
                    Filters=[{"Name": "status", "Values": ["available"]}]):
                for v in page["Volumes"]:
                    out.append(Volume(v["VolumeId"], v["Size"], v["VolumeType"], "available",
                                      VOLUME_PRICE_PER_GB.get(v["VolumeType"], 0.10), days_unattached=-1, region=region))
        return out

    def list_addresses(self):
        out = []
        for region in self.regions:
            for a in self._c("ec2", region).describe_addresses()["Addresses"]:
                if "AllocationId" in a:
                    out.append(Address(a["AllocationId"], a.get("PublicIp", ""), "AssociationId" in a, EIP_MONTHLY, region))
        return out

    def list_snapshots(self):
        out = []
        for region in self.regions:
            ec2 = self._c("ec2", region)
            in_images = {bdm["Ebs"]["SnapshotId"]
                         for img in ec2.describe_images(Owners=["self"])["Images"]
                         for bdm in img.get("BlockDeviceMappings", []) if bdm.get("Ebs", {}).get("SnapshotId")}
            for page in ec2.get_paginator("describe_snapshots").paginate(OwnerIds=["self"]):
                for s in page["Snapshots"]:
                    out.append(Snapshot(s["SnapshotId"], s.get("VolumeId", ""), s["VolumeSize"],
                                        (_utcnow() - s["StartTime"]).days, s.get("StorageTier", "standard"),
                                        s["SnapshotId"] in in_images, region))
        return out

    def daily_costs(self, days: int = 30):
        """Cost Explorer. Each call costs AWS $0.01, so it's cached for the day."""
        today = date.today()
        if self._cost_cache and self._cost_cache[0] == (today, days):
            return self._cost_cache[1]
        ce = self.session.client("ce", region_name="us-east-1")
        lines, token = [], None
        while True:
            kw = dict(TimePeriod={"Start": (today - timedelta(days=days)).isoformat(), "End": today.isoformat()},
                      Granularity="DAILY", Metrics=["UnblendedCost"], GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}])
            if token:
                kw["NextPageToken"] = token
            resp = ce.get_cost_and_usage(**kw)
            for day in resp["ResultsByTime"]:
                d = date.fromisoformat(day["TimePeriod"]["Start"])
                for g in day["Groups"]:
                    lines.append(CostLine(d, g["Keys"][0], float(g["Metrics"]["UnblendedCost"]["Amount"])))
            token = resp.get("NextPageToken")
            if not token:
                break
        self._cost_cache = ((today, days), lines)
        return lines

    def _to_alarm(self, a) -> Alarm:
        dims = ", ".join(f"{d['Name']}={d['Value']}" for d in a.get("Dimensions", []))
        return Alarm(name=a["AlarmName"], resource=dims or a.get("Namespace", ""),
                     metric=a.get("MetricName", ""), threshold=f"{a.get('ComparisonOperator', '')} {a.get('Threshold', '')}",
                     value=a.get("StateReason", "")[:120],
                     started_at=a["StateUpdatedTimestamp"].strftime("%Y-%m-%d %H:%M UTC"),
                     description=a.get("AlarmDescription", ""))

    def list_alarms(self):
        out = []
        for region in self.regions:
            for page in self._c("cloudwatch", region).get_paginator("describe_alarms").paginate(StateValue="ALARM"):
                out += [self._to_alarm(a) for a in page["MetricAlarms"]]
        return out

    def get_alarm(self, name):
        for region in self.regions:
            resp = self._c("cloudwatch", region).describe_alarms(AlarmNames=[name])
            if resp["MetricAlarms"]:
                return self._to_alarm(resp["MetricAlarms"][0])
        return None

    def recent_logs(self, resource, minutes=60):
        """Errors and warnings from the log groups listed in AWS_LOG_GROUPS."""
        out = []
        start = int((_utcnow() - timedelta(minutes=minutes)).timestamp() * 1000)
        for group in self.log_groups:
            try:
                resp = self._c("logs").filter_log_events(logGroupName=group, startTime=start,
                                                         filterPattern="?ERROR ?Error ?WARN ?Exception", limit=20)
                out += [e["message"].strip()[:300] for e in resp["events"]]
            except Exception as e:
                log.warning("Couldn't read logs from %s: %s", group, e)
        return out[-20:]

    def recent_changes(self, hours=48):
        """Write actions from CloudTrail (deploys, config changes, scaling)."""
        out = []
        start = _utcnow() - timedelta(hours=hours)
        for region in self.regions:
            try:
                resp = self._c("cloudtrail", region).lookup_events(
                    LookupAttributes=[{"AttributeKey": "ReadOnly", "AttributeValue": "false"}],
                    StartTime=start, EndTime=_utcnow(), MaxResults=50)
            except Exception as e:
                log.warning("Couldn't read CloudTrail in %s: %s", region, e)
                continue
            for e in resp["Events"]:
                res = ", ".join(r.get("ResourceName", "") for r in e.get("Resources", [])[:2])
                out.append(Change(e["EventTime"].strftime("%Y-%m-%d %H:%M UTC"), e.get("Username", "unknown"),
                                  f"{e['EventName']} {res}".strip()))
        return sorted(out, key=lambda c: c.at)

    def incident_cost_per_day(self, alarm, changes) -> float:
        """For an Auto Scaling group: cost of servers above its normal minimum.
        For a single server: what that server costs per day."""
        region = self.regions[0]
        try:
            if "AutoScalingGroupName=" in alarm.resource:
                name = alarm.resource.split("AutoScalingGroupName=")[1].split(",")[0]
                g = self._c("autoscaling", region).describe_auto_scaling_groups(
                    AutoScalingGroupNames=[name])["AutoScalingGroups"][0]
                extra = max(0, len(g["Instances"]) - g["MinSize"])
                itype = g["Instances"][0]["InstanceType"] if g["Instances"] else None
                return round(extra * self.instance_hourly_price(itype, region) * 24, 2) if itype else 0.0
            if "InstanceId=" in alarm.resource:
                iid = alarm.resource.split("InstanceId=")[1].split(",")[0]
                i = self._c("ec2", region).describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]
                return round(self.instance_hourly_price(i["InstanceType"], region) * 24, 2)
        except Exception as e:
            log.warning("Couldn't estimate incident cost: %s", e)
        return 0.0

    # ---------- backups ----------
    def _region_of(self, finder):
        for region in self.regions:
            if finder(self._c("ec2", region)):
                return region
        return self.regions[0]

    def backup_instance(self, instance_id):
        region = self._region_of(lambda ec2: ec2.describe_instances(
            Filters=[{"Name": "instance-id", "Values": [instance_id]}])["Reservations"])
        stamp = _utcnow().strftime("%Y%m%d-%H%M%S")
        return self._c("ec2", region).create_image(
            InstanceId=instance_id, Name=f"cloudcost-backup-{instance_id}-{stamp}", NoReboot=True,
            TagSpecifications=[{"ResourceType": "image", "Tags": [{"Key": "CreatedBy", "Value": "CloudCostBot"}]}],
        )["ImageId"]

    def backup_volume(self, volume_id):
        region = self._region_of(lambda ec2: ec2.describe_volumes(
            Filters=[{"Name": "volume-id", "Values": [volume_id]}])["Volumes"])
        ec2 = self._c("ec2", region)
        snap = ec2.create_snapshot(
            VolumeId=volume_id, Description=f"CloudCost Bot backup before deleting {volume_id}",
            TagSpecifications=[{"ResourceType": "snapshot", "Tags": [{"Key": "CreatedBy", "Value": "CloudCostBot"}]}],
        )["SnapshotId"]
        # Never delete the disk until its backup is finished.
        ec2.get_waiter("snapshot_completed").wait(SnapshotIds=[snap], WaiterConfig={"Delay": 15, "MaxAttempts": 240})
        return snap

    # ---------- fixes ----------
    def stop_instance(self, instance_id):
        region = self._region_of(lambda ec2: ec2.describe_instances(
            Filters=[{"Name": "instance-id", "Values": [instance_id]}])["Reservations"])
        self._c("ec2", region).stop_instances(InstanceIds=[instance_id])

    def delete_volume(self, volume_id):
        region = self._region_of(lambda ec2: ec2.describe_volumes(
            Filters=[{"Name": "volume-id", "Values": [volume_id]}])["Volumes"])
        self._c("ec2", region).delete_volume(VolumeId=volume_id)

    def release_address(self, allocation_id):
        region = self._region_of(lambda ec2: ec2.describe_addresses(
            Filters=[{"Name": "allocation-id", "Values": [allocation_id]}])["Addresses"])
        self._c("ec2", region).release_address(AllocationId=allocation_id)

    def archive_snapshot(self, snapshot_id):
        region = self._region_of(lambda ec2: ec2.describe_snapshots(
            Filters=[{"Name": "snapshot-id", "Values": [snapshot_id]}], OwnerIds=["self"])["Snapshots"])
        self._c("ec2", region).modify_snapshot_tier(SnapshotId=snapshot_id, StorageTier="archive")
