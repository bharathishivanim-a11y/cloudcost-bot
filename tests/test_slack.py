"""Simulated Slack events against the real Bolt app (no network)."""
import json
import time
import urllib.parse

import pytest
from slack_bolt.request import BoltRequest
from slack_sdk import WebClient
from slack_sdk.web import SlackResponse

import app as slack_app
from costagent.agent import CostAgent
from costagent.ai import Explainer
from costagent.cloud import SampleProvider
from costagent.store import Store


@pytest.fixture
def env(tmp_path, monkeypatch):
    calls = []

    def fake_api_call(self, api_method, **kw):
        calls.append((api_method, kw.get("json") or kw.get("data") or kw.get("params") or {}))
        return SlackResponse(client=self, http_verb="POST", api_url=api_method, req_args={},
                             data={"ok": True, "ts": "1.1"}, headers={}, status_code=200)

    monkeypatch.setattr(WebClient, "api_call", fake_api_call)
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test")
    agent = CostAgent(SampleProvider(), Store(str(tmp_path / "s.db")), Explainer(enabled=False), dry_run=False)
    app = slack_app.build_app(agent, token_verification_enabled=False, request_verification_enabled=False,
                              process_before_response=True)
    return app, agent, calls


def event(e):
    return BoltRequest(body=json.dumps({"type": "event_callback", "team_id": "T1", "event": e}),
                       headers={"content-type": ["application/json"]})


def action(payload):
    return BoltRequest(body="payload=" + urllib.parse.quote(json.dumps(payload)),
                       headers={"content-type": ["application/x-www-form-urlencoded"]})


def posts(calls, method="chat.postMessage"):
    return [c[1] for c in calls if c[0] == method]


def test_mention_digest_in_thread(env):
    app, agent, calls = env
    assert app.dispatch(event({"type": "app_mention", "user": "U1", "channel": "C1", "ts": "9.9",
                               "text": "<@UBOT> digest"})).status == 200
    p = posts(calls)[-1]
    assert p["thread_ts"] == "9.9" and "Daily cost digest" in p["text"]


def test_subscribe_team_channel_and_dm(env):
    app, agent, calls = env
    app.dispatch(event({"type": "app_mention", "user": "U1", "channel": "C1", "ts": "1", "text": "<@UBOT> subscribe"}))
    app.dispatch(event({"type": "message", "channel_type": "im", "user": "U2", "channel": "D2", "ts": "2", "text": "subscribe"}))
    assert {(s["target"], s["kind"]) for s in agent.store.subscriptions()} == {("C1", "team"), ("D2", "individual")}


def test_dm_question_and_bot_messages_ignored(env):
    app, agent, calls = env
    app.dispatch(event({"type": "message", "channel_type": "im", "user": "U2", "channel": "D2", "ts": "2",
                        "text": "why did costs jump?"}))
    assert "EC2" in posts(calls)[-1]["text"]
    n = len(calls)
    app.dispatch(event({"type": "message", "channel_type": "im", "bot_id": "B1", "channel": "D2", "ts": "3", "text": "x"}))
    assert len(calls) == n


def test_approve_button_updates_message(env):
    app, agent, calls = env
    _, blocks = agent.digest()
    act = next(b for b in blocks if b["type"] == "actions")
    payload = {"type": "block_actions", "team": {"id": "T1"}, "user": {"id": "U1"},
               "actions": [{"action_id": "approve", "value": act["elements"][0]["value"],
                            "block_id": act["block_id"], "type": "button"}],
               "container": {"channel_id": "C1", "message_ts": "9.9"}, "channel": {"id": "C1"},
               "message": {"blocks": blocks}}
    assert app.dispatch(action(payload)).status == 200
    upd = posts(calls, "chat.update")[-1]
    new_blocks = json.loads(upd["blocks"]) if isinstance(upd["blocks"], str) else upd["blocks"]
    note = next(b for b in new_blocks if b["type"] == "context" and "Approved" in str(b))
    assert "U1" in str(note)
    assert len([b for b in new_blocks if b["type"] == "actions"]) == 4


def test_explain_button_replies_in_thread(env):
    app, agent, calls = env
    f = agent.open_findings()[0]
    payload = {"type": "block_actions", "team": {"id": "T1"}, "user": {"id": "U1"},
               "actions": [{"action_id": "explain", "value": f.id, "block_id": f"finding|{f.id}", "type": "button"}],
               "container": {"channel_id": "C1", "message_ts": "9.9"}, "channel": {"id": "C1"},
               "message": {"blocks": []}}
    app.dispatch(action(payload))
    p = posts(calls)[-1]
    assert p["thread_ts"] == "9.9" and "If you approve" in p["text"]
