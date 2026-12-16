"""The real AWS code, run against moto (a simulated AWS account)."""
import os
from datetime import date, timedelta
from unittest.mock import patch

import boto3
import pytest
from moto import mock_aws

from costagent.cloud.aws import AwsProvider
from costagent.finder import find_waste
from costagent.fixes import apply_fix
from costagent.store import Store

REGION = "us-east-1"


@pytest.fixture
def aws(monkeypatch):
    for k, v in {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing",
                 "AWS_DEFAULT_REGION": REGION}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        ec2 = boto3.client("ec2", region_name=REGION)
        vol_free = ec2.create_volume(AvailabilityZone="us-east-1a", Size=500, VolumeType="gp2")["VolumeId"]
        ip_free = ec2.allocate_address(Domain="vpc")["AllocationId"]
        snap = ec2.create_snapshot(VolumeId=vol_free)["SnapshotId"]
        provider = AwsProvider(session=boto3.Session(region_name=REGION), regions=[REGION])
        provider.instance_hourly_price = lambda t, r: 0.0832
        yield provider, ec2, {"vol": vol_free, "ip": ip_free, "snap": snap}


def test_reads_unattached_volume_and_unused_ip(aws):
    p, ec2, ids = aws
    vols = p.list_volumes()
    assert [v.id for v in vols] == [ids["vol"]] and vols[0].price_per_gb == 0.10
    addrs = p.list_addresses()
    assert addrs[0].allocation_id == ids["ip"] and not addrs[0].associated
    kinds = {f.kind for f in find_waste(p)}
    assert {"unattached_volume", "unused_ip"} <= kinds


def test_old_snapshot_found(aws):
    p, ec2, ids = aws
    from costagent.models import Snapshot
    snaps = p.list_snapshots()
    assert ids["snap"] in {s.id for s in snaps}
    assert snaps[0].age_days == 0  # brand new, so not flagged
    assert not [f for f in find_waste(p) if f.kind == "old_snapshot"]


def test_fix_volume_backs_up_then_deletes(aws, tmp_path):
    p, ec2, ids = aws
    f = next(f for f in find_waste(p) if f.kind == "unattached_volume")
    r = apply_fix(p, Store(str(tmp_path / "a.db")), f, "U1", dry_run=False)
    assert r.ok and r.backup_id.startswith("snap-")
    assert ec2.describe_volumes(Filters=[{"Name": "volume-id", "Values": [ids["vol"]]}])["Volumes"] == []
    backup = ec2.describe_snapshots(SnapshotIds=[r.backup_id])["Snapshots"][0]
    assert backup["VolumeId"] == ids["vol"]


def test_fix_ip_releases_it(aws, tmp_path):
    p, ec2, ids = aws
    f = next(f for f in find_waste(p) if f.kind == "unused_ip")
    assert apply_fix(p, Store(str(tmp_path / "b.db")), f, "U1", dry_run=False).ok
    assert ec2.describe_addresses()["Addresses"] == []


def test_idle_instance_found_and_stopped_with_image_backup(aws, tmp_path):
    p, ec2, ids = aws
    ami = ec2.describe_images()["Images"][0]["ImageId"]
    iid = ec2.run_instances(ImageId=ami, MinCount=1, MaxCount=1, InstanceType="t3.large")["Instances"][0]["InstanceId"]
    # moto has no real metrics or 14-day-old servers, so feed those in:
    with patch.object(AwsProvider, "_daily_avg", side_effect=lambda cw, m, i, s, days=14: 1.0 if m == "CPUUtilization" else 1e6), \
         patch("costagent.cloud.aws._utcnow", return_value=__import__("datetime").datetime.now(
             __import__("datetime").timezone.utc) + timedelta(days=30)):
        f = next(f for f in find_waste(p) if f.kind == "idle_instance")
        assert f.resource_id == iid and f.monthly_cost == round(0.0832 * 730, 2)
        r = apply_fix(p, Store(str(tmp_path / "c.db")), f, "U1", dry_run=False)
    assert r.ok and r.backup_id.startswith("ami-")
    state = ec2.describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]["State"]["Name"]
    assert state in ("stopping", "stopped")


def test_daily_costs_from_cost_explorer(aws):
    p, _, _ = aws
    today = date.today()
    fake = {"ResultsByTime": [
        {"TimePeriod": {"Start": (today - timedelta(days=2)).isoformat()},
         "Groups": [{"Keys": ["Amazon EC2"], "Metrics": {"UnblendedCost": {"Amount": "12.5"}}}]},
        {"TimePeriod": {"Start": (today - timedelta(days=1)).isoformat()},
         "Groups": [{"Keys": ["Amazon EC2"], "Metrics": {"UnblendedCost": {"Amount": "30.0"}}}]}]}
    with patch("botocore.client.BaseClient._make_api_call", return_value=fake) as call:
        lines = p.daily_costs(2)
        p.daily_costs(2)  # cached: no second paid call
    assert [l.amount for l in lines] == [12.5, 30.0] and call.call_count == 1


def test_alarms_and_changes(aws):
    p, _, _ = aws
    cw = boto3.client("cloudwatch", region_name=REGION)
    cw.put_metric_alarm(AlarmName="api-high-cpu", MetricName="CPUUtilization", Namespace="AWS/EC2",
                        Statistic="Average", Period=60, EvaluationPeriods=1, Threshold=80,
                        ComparisonOperator="GreaterThanThreshold")
    cw.set_alarm_state(AlarmName="api-high-cpu", StateValue="ALARM", StateReason="CPU 94%")
    assert [a.name for a in p.list_alarms()] == ["api-high-cpu"]
    assert p.get_alarm("api-high-cpu").value == "CPU 94%"
    assert p.get_alarm("nope") is None


def test_recent_changes_from_cloudtrail(aws):
    p, _, _ = aws
    from datetime import datetime, timezone
    fake = {"Events": [{"EventTime": datetime(2026, 12, 15, 15, 39, tzinfo=timezone.utc), "Username": "deploy-bot",
                        "EventName": "UpdateService", "Resources": [{"ResourceName": "api"}]}]}
    with patch("botocore.client.BaseClient._make_api_call", return_value=fake):
        changes = p.recent_changes(48)
    assert changes[0].who == "deploy-bot" and changes[0].what == "UpdateService api"
