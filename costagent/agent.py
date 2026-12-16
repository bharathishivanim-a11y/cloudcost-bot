"""Glue: everything the Slack bot can do, with no Slack code in it,
so it can be tested and demoed offline."""
from .digest import digest_blocks, finding_blocks, incident_blocks
from .finder import find_waste
from .fixes import apply_fix
from .incidents import build_incident
from .spend import summarize_spend

SNOOZE_DAYS = 7

HELP = (
    "*Here's what I can do:*\n"
    "• *digest*: post today's cost digest\n"
    "• *scan*: list every saving I can find\n"
    "• *subscribe* / *unsubscribe*: get the digest here every day "
    "(in a channel for the team, or in a DM just for you)\n"
    "• *incident* or *incident <alarm name>*: summarize an active alert\n"
    "• *log*: show recent fixes and who approved them\n"
    "• Or ask anything, like *why did costs jump?*"
)


class CostAgent:
    def __init__(self, cloud, store, explainer, dry_run: bool = True, approvers: set[str] | None = None):
        self.cloud, self.store, self.explainer = cloud, store, explainer
        self.dry_run = dry_run
        self.approvers = approvers or set()   # empty = anyone can approve

    def open_findings(self):
        return [f for f in find_waste(self.cloud) if not self.store.is_hidden(f.id)]

    def _find(self, finding_id):
        return next((f for f in find_waste(self.cloud) if f.id == finding_id), None)

    def digest(self):
        spend = summarize_spend(self.cloud.daily_costs(30))
        findings = self.open_findings()
        intro = self.explainer.digest_intro(spend, findings)
        return digest_blocks(self.cloud.account_label, spend, findings, intro, self.dry_run)

    def scan(self):
        findings = self.open_findings()
        if not findings:
            return "No waste found.", [{"type": "section", "text": {"type": "mrkdwn", "text": "✅ No waste found."}}]
        blocks = []
        for f in findings:
            blocks += finding_blocks(f)
        return f"{len(findings)} savings found", blocks

    def handle_action(self, action: str, finding_id: str, user: str) -> tuple[str, str]:
        """Returns (label, message) to show on the Slack message."""
        d = self.store.decision(finding_id)
        if d and d["status"] in ("approved", "fixed"):
            return "Already handled", f"<@{d['by_user']}> already approved this one."
        f = self._find(finding_id)
        if f is None:
            return "Gone", "This resource no longer looks wasteful, so there's nothing to do."
        if action == "approve":
            if self.approvers and user not in self.approvers:
                self.store.log(user, "approve_denied", f.id, f.resource_id)
                return "Not allowed", "Only approved people can apply fixes. Ask an admin to add you."
            r = apply_fix(self.cloud, self.store, f, user, self.dry_run)
            return ("Approved" if r.ok else "Not applied"), r.message
        if action == "snooze":
            self.store.set_decision(f.id, "snoozed", user, snooze_days=SNOOZE_DAYS)
            self.store.log(user, "snoozed", f.id, f.resource_id, days=SNOOZE_DAYS)
            return "Snoozed", f"I'll bring it up again in {SNOOZE_DAYS} days."
        if action == "ignore":
            self.store.set_decision(f.id, "ignored", user)
            self.store.log(user, "ignored", f.id, f.resource_id)
            return "Ignored", "I won't mention it again."
        raise ValueError(action)

    def explain(self, finding_id: str) -> str:
        f = self._find(finding_id)
        return self.explainer.explain_finding(f) if f else "That resource is gone or no longer wasteful."

    def answer(self, question: str) -> str:
        spend = summarize_spend(self.cloud.daily_costs(30))
        return self.explainer.answer(question, spend, self.open_findings(), self.cloud.recent_changes(48))

    def incident(self, alarm_name: str | None = None):
        if not alarm_name:
            alarms = self.cloud.list_alarms()
            if not alarms:
                return "No active alerts. 🎉", None
            alarm_name = alarms[0].name
        inc = build_incident(self.cloud, self.explainer, alarm_name)
        if not inc:
            return f"I couldn't find an alert called `{alarm_name}`.", None
        return incident_blocks(inc)

    def audit_text(self, limit=10) -> str:
        rows = self.store.audit(limit)
        if not rows:
            return "No actions yet."
        return "*Recent actions:*\n" + "\n".join(
            f"• {r['at'][:16].replace('T', ' ')} <@{r['user']}> *{r['action']}* `{r['resource_id']}`" for r in rows)
