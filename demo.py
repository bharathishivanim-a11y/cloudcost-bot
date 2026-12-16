"""Try the whole agent offline: no Slack, no AWS. Run:  python demo.py
Prints what the bot would post in Slack, and simulates button clicks."""
import os
import tempfile

from costagent.agent import CostAgent
from costagent.ai import Explainer
from costagent.cloud import SampleProvider
from costagent.store import Store


def show(title, text, blocks=None):
    print(f"\n{'=' * 70}\n{title}\n{'-' * 70}")
    if not blocks:
        print(text)
        return
    for b in blocks:
        t = b.get("type")
        if t == "header":
            print(f"## {b['text']['text']}")
        elif t == "section" and "fields" in b:
            print("   ".join(f["text"].replace("\n", ": ") for f in b["fields"]))
        elif t == "section":
            print(b["text"]["text"])
        elif t == "context":
            print("  (" + " ".join(e["text"] for e in b["elements"]) + ")")
        elif t == "actions":
            print("  [" + "]  [".join(e["text"]["text"] for e in b["elements"]) + "]")
        elif t == "divider":
            print("-" * 40)


def main():
    db = os.path.join(tempfile.mkdtemp(), "demo.db")
    dry_run = os.environ.get("DRY_RUN", "false").lower() != "false"  # demo applies fixes to the fake account
    agent = CostAgent(SampleProvider(), Store(db), Explainer(), dry_run=dry_run)
    print(f"AI layer: {'ON (Claude)' if agent.explainer.enabled else 'off (built-in wording; set ANTHROPIC_API_KEY to turn on)'}")

    show("Daily digest", *agent.digest())

    findings = agent.open_findings()
    top, second, third = findings[0], findings[1], findings[2]
    show(f"Alex clicks [Explain] on: {top.title}", agent.explain(top.id))
    show(f"Alex clicks [Approve] on: {top.title}", " · ".join(agent.handle_action("approve", top.id, "U_ALEX")))
    show(f"Sam clicks [Approve] on the same one", " · ".join(agent.handle_action("approve", top.id, "U_SAM")))
    show(f"Sam clicks [Snooze] on: {second.title}", " · ".join(agent.handle_action("snooze", second.id, "U_SAM")))
    show(f"Sam clicks [Ignore] on: {third.title}", " · ".join(agent.handle_action("ignore", third.id, "U_SAM")))
    show("Someone asks: why did costs jump?", agent.answer("why did costs jump?"))
    show("An AWS alarm fires", *agent.incident())
    show("Audit log", agent.audit_text())
    show("Next day's digest (fixed, snoozed and ignored items are gone)", *agent.digest())


if __name__ == "__main__":
    main()
