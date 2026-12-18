from types import SimpleNamespace

import pytest

from costagent.agent import CostAgent
from costagent.ai import Explainer
from costagent.cloud import SampleProvider, get_provider
from costagent.finder import find_waste
from costagent.spend import summarize_spend
from costagent.store import Store


@pytest.fixture
def agent(tmp_path):
    return CostAgent(SampleProvider(), Store(str(tmp_path / "t.db")), Explainer(enabled=False), dry_run=False)


def test_finder_finds_each_kind_of_waste():
    kinds = {}
    for f in find_waste(SampleProvider()):
        kinds[f.kind] = kinds.get(f.kind, 0) + 1
    assert kinds == {"idle_instance": 3, "unattached_volume": 3, "unused_ip": 2, "old_snapshot": 2}


def test_finder_skips_busy_servers_and_in_use_things():
    ids = {f.resource_id for f in find_waste(SampleProvider())}
    assert "i-0a1b2c3d4e5f60001" not in ids          # busy api server
    assert "vol-0aa0000000000003" not in ids         # attached disk
    assert "snap-0bb0000000000004" not in ids        # snapshot used by an image
    assert "snap-0bb0000000000003" not in ids        # recent snapshot


def test_findings_sorted_by_saving():
    s = [f.monthly_saving for f in find_waste(SampleProvider())]
    assert s == sorted(s, reverse=True)


def test_spike_detected_and_blamed_on_ec2():
    spend = summarize_spend(SampleProvider().daily_costs(30))
    assert spend.is_spike and spend.top_service == "EC2" and spend.change_percent > 25


def test_approve_takes_backup_then_fixes_and_logs(agent):
    f = next(f for f in agent.open_findings() if f.kind == "idle_instance")
    label, msg = agent.handle_action("approve", f.id, "U1")
    assert label == "Approved" and "ami-backup" in msg
    actions = [r["action"] for r in reversed(agent.store.audit())]
    assert actions == ["approved", "backup", "fixed"]
    assert next(i for i in agent.cloud.instances if i.id == f.resource_id).state == "stopped"
    assert f.id not in {x.id for x in agent.open_findings()}


def test_dry_run_changes_nothing(tmp_path):
    a = CostAgent(SampleProvider(), Store(str(tmp_path / "d.db")), Explainer(enabled=False), dry_run=True)
    f = next(f for f in a.open_findings() if f.kind == "unattached_volume")
    label, msg = a.handle_action("approve", f.id, "U1")
    assert "Dry run" in msg
    assert any(v.id == f.resource_id for v in a.cloud.volumes)


def test_second_approve_is_refused(agent):
    f = agent.open_findings()[0]
    agent.handle_action("approve", f.id, "U1")
    label, msg = agent.handle_action("approve", f.id, "U2")
    assert label == "Already handled" and "U1" in msg


def test_only_approvers_can_fix(tmp_path):
    a = CostAgent(SampleProvider(), Store(str(tmp_path / "a.db")), Explainer(enabled=False),
                  dry_run=False, approvers={"U_BOSS"})
    f = a.open_findings()[0]
    assert a.handle_action("approve", f.id, "U_INTERN")[0] == "Not allowed"
    assert a.handle_action("approve", f.id, "U_BOSS")[0] == "Approved"


def test_failed_fix_is_logged(agent):
    f = next(f for f in agent.open_findings() if f.kind == "idle_instance")
    agent.cloud.stop_instance = lambda _id: (_ for _ in ()).throw(RuntimeError("AccessDenied"))
    label, msg = agent.handle_action("approve", f.id, "U1")
    assert label == "Not applied" and "AccessDenied" in msg
    assert agent.store.decision(f.id)["status"] == "failed"


def test_snooze_and_ignore_hide_findings(agent):
    a, b = agent.open_findings()[:2]
    agent.handle_action("snooze", a.id, "U1")
    agent.handle_action("ignore", b.id, "U1")
    open_ids = {f.id for f in agent.open_findings()}
    assert a.id not in open_ids and b.id not in open_ids


def test_digest_has_buttons_and_spike(agent):
    text, blocks = agent.digest()
    assert "Daily cost digest" in text
    actions = [b for b in blocks if b["type"] == "actions"]
    assert len(actions) == 5
    assert [e["action_id"] for e in actions[0]["elements"]] == ["approve", "snooze", "ignore", "explain"]
    assert "confirm" in actions[0]["elements"][0]
    assert any("Spike" in b.get("text", {}).get("text", "") for b in blocks)


def test_question_without_ai_mentions_deploy(agent):
    ans = agent.answer("why did costs jump?")
    assert "EC2" in ans and "v2.3.1" in ans


def test_incident_summary_has_cause_and_cost(agent):
    text, blocks = agent.incident()
    body = str(blocks)
    assert "api-high-cpu" in text and "v2.3.1" in body and "27.65" in body


def test_unknown_incident(agent):
    text, blocks = agent.incident("nope")
    assert blocks is None and "couldn't find" in text


def test_subscriptions_team_and_individual(tmp_path):
    s = Store(str(tmp_path / "s.db"))
    s.subscribe("C123", "team", "U1")
    s.subscribe("D456", "individual", "U2")
    assert {(x["target"], x["kind"]) for x in s.subscriptions()} == {("C123", "team"), ("D456", "individual")}
    s.unsubscribe("C123")
    assert [x["target"] for x in s.subscriptions()] == ["D456"]


class FakeClaude:
    def __init__(self, reply="AI says hi", stop_reason="end_turn", fail=False):
        self.calls = []
        self.reply, self.stop_reason, self.fail = reply, stop_reason, fail
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise RuntimeError("network down")
        return SimpleNamespace(stop_reason=self.stop_reason,
                               content=[SimpleNamespace(type="text", text=self.reply)])


def test_ai_used_when_enabled(tmp_path):
    fake = FakeClaude("EC2 jumped because of the v2.3.1 deploy.")
    a = CostAgent(SampleProvider(), Store(str(tmp_path / "x.db")), Explainer(client=fake, enabled=True))
    assert a.answer("why did costs jump?") == "EC2 jumped because of the v2.3.1 deploy."
    call = fake.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["fallbacks"] == "default"
    assert "v2.3.1" in call["messages"][0]["content"]       # real data is passed in


@pytest.mark.parametrize("fake", [FakeClaude(fail=True), FakeClaude(stop_reason="refusal")])
def test_ai_failure_falls_back_to_builtin(tmp_path, fake):
    a = CostAgent(SampleProvider(), Store(str(tmp_path / "y.db")), Explainer(client=fake, enabled=True))
    assert "EC2" in a.answer("why did costs jump?")


def test_each_finding_links_to_its_exact_resource(agent):
    _, blocks = agent.digest()
    text = str(blocks)
    f = agent.open_findings()[0]
    assert f.console_url == (f"https://us-east-1.console.aws.amazon.com/ec2/home?region=us-east-1"
                             f"#InstanceDetails:instanceId={f.resource_id}")
    assert f"<{f.console_url}|Open in AWS console>" in text
    kinds = {x.kind: x.console_url for x in agent.open_findings()}
    assert "#VolumeDetails:volumeId=vol-" in kinds["unattached_volume"]
    assert "#SnapshotDetails:snapshotId=snap-" in kinds["old_snapshot"]
    assert "#ElasticIpDetails:AllocationId=eipalloc-" in kinds["unused_ip"]
