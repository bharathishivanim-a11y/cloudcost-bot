"""CloudCost Bot: the Slack side. Works for teams (in channels) and for
individuals (in DMs). Runs in Socket Mode, so no public web server is needed."""
import logging
import os
import re
import threading
import time
from datetime import datetime

from dotenv import load_dotenv
from slack_bolt import App

from costagent.agent import HELP, CostAgent
from costagent.ai import Explainer
from costagent.cloud import get_provider
from costagent.digest import resolved_note
from costagent.store import Store

log = logging.getLogger("cloudcost")


def make_agent() -> CostAgent:
    approvers = {u.strip() for u in os.environ.get("APPROVER_IDS", "").split(",") if u.strip()}
    return CostAgent(
        cloud=get_provider(os.environ.get("CLOUD_PROVIDER", "sample")),
        store=Store(os.environ.get("DB_PATH", "costagent.db")),
        explainer=Explainer(),
        dry_run=os.environ.get("DRY_RUN", "true").lower() != "false",
        approvers=approvers,
    )


def build_app(agent: CostAgent, **app_kwargs) -> App:
    app = App(token=os.environ.get("SLACK_BOT_TOKEN"), **app_kwargs)

    def handle_text(text: str, user: str, channel: str, is_dm: bool, say, thread_ts=None):
        cmd = re.sub(r"<@[A-Z0-9]+>", "", text or "").strip()
        low = cmd.lower()
        post = lambda t, blocks=None: say(text=t, blocks=blocks, thread_ts=thread_ts)

        if low in ("", "help", "hi", "hello", "hey"):
            post(f"Hi <@{user}>! " + HELP)
        elif low == "digest":
            post(*agent.digest())
        elif low == "scan":
            post(*agent.scan())
        elif low == "subscribe":
            kind = "individual" if is_dm else "team"
            agent.store.subscribe(channel, kind, user)
            where = "here, just for you" if is_dm else "in this channel for the team"
            post(f"Done. I'll post the daily digest {where} at {os.environ.get('DIGEST_TIME', '09:00')}.")
        elif low == "unsubscribe":
            agent.store.unsubscribe(channel)
            post("Okay, no more daily digests here.")
        elif low.startswith("incident"):
            name = cmd[len("incident"):].strip() or None
            text_, blocks = agent.incident(name)
            post(text_, blocks)
        elif low in ("log", "audit"):
            post(agent.audit_text())
        else:
            post(agent.answer(cmd))

    # Team use: someone @mentions the bot in a channel. Reply in a thread.
    @app.event("app_mention")
    def on_mention(event, say):
        handle_text(event.get("text"), event["user"], event["channel"], False, say,
                    thread_ts=event.get("thread_ts") or event["ts"])

    # Individual use: someone messages the bot directly.
    @app.event("message")
    def on_dm(event, say):
        if event.get("channel_type") != "im" or event.get("bot_id") or event.get("subtype"):
            return
        handle_text(event.get("text"), event["user"], event["channel"], True, say)

    # Buttons on each finding.
    @app.action(re.compile(r"^(approve|snooze|ignore)$"))
    def on_decision(ack, body, client):
        ack()
        action = body["actions"][0]
        user = body["user"]["id"]
        label, message = agent.handle_action(action["action_id"], action["value"], user)
        # Swap that finding's buttons for a note saying who did what.
        blocks = [resolved_note(label, user, message) if b.get("block_id") == action["block_id"] else b
                  for b in body["message"]["blocks"]]
        client.chat_update(channel=body["container"]["channel_id"], ts=body["container"]["message_ts"],
                           blocks=blocks, text=f"{label} by <@{user}>")

    @app.action("explain")
    def on_explain(ack, body, client):
        ack()
        client.chat_postMessage(channel=body["container"]["channel_id"],
                                thread_ts=body["container"]["message_ts"],
                                text=agent.explain(body["actions"][0]["value"]))

    return app


def start_background_jobs(app: App, agent: CostAgent):
    """Daily digest to every subscriber, and incident checks every few minutes."""
    digest_time = os.environ.get("DIGEST_TIME", "09:00")
    check_every = int(os.environ.get("INCIDENT_CHECK_MINUTES", "5")) * 60
    state = {"last_digest_day": None, "seen_alarms": set(), "last_check": 0.0}

    def loop():
        while True:
            try:
                now = datetime.now()
                if now.strftime("%H:%M") >= digest_time and state["last_digest_day"] != now.date():
                    state["last_digest_day"] = now.date()
                    subs = agent.store.subscriptions()
                    if subs:
                        text, blocks = agent.digest()
                        for s in subs:
                            app.client.chat_postMessage(channel=s["target"], text=text, blocks=blocks)
                if time.time() - state["last_check"] >= check_every:
                    state["last_check"] = time.time()
                    for alarm in agent.cloud.list_alarms():
                        if alarm.name in state["seen_alarms"]:
                            continue
                        state["seen_alarms"].add(alarm.name)
                        text, blocks = agent.incident(alarm.name)
                        for s in agent.store.subscriptions():
                            if s["kind"] == "team":
                                app.client.chat_postMessage(channel=s["target"], text=text, blocks=blocks)
            except Exception:
                log.exception("Background job failed; will retry")
            time.sleep(30)

    threading.Thread(target=loop, daemon=True, name="cloudcost-jobs").start()


if __name__ == "__main__":
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    load_dotenv()
    logging.basicConfig(level=logging.INFO)
    agent = make_agent()
    app = build_app(agent)
    start_background_jobs(app, agent)
    channel = os.environ.get("SLACK_STARTUP_CHANNEL")
    if channel:
        app.client.chat_postMessage(channel=channel, text="CloudCost Bot is online. Mention me with *help* to see what I can do.")
    SocketModeHandler(app, os.environ["SLACK_APP_TOKEN"]).start()
