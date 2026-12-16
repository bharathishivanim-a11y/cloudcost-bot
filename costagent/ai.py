"""Step 6: the AI layer. Claude turns numbers into plain words and answers
questions like "why did costs jump?". The numbers always come from our own
code; Claude only explains them. With no Claude access set up, simple
built-in wording is used instead, so the bot still works."""
import logging
import os

log = logging.getLogger(__name__)

MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")

SYSTEM = (
    "You are CloudCost Bot, a helpful cloud cost assistant inside Slack. "
    "Write for busy people who may not be cloud experts: short, plain words, no jargon "
    "without a quick explanation. Use only the facts and numbers you are given; never "
    "invent resources, costs or causes. If the data doesn't answer the question, say so. "
    "Format for Slack: *bold* with single asterisks, short bullet lists with '•', no headings, "
    "no tables. Keep answers under 120 words unless asked for more."
)


class Explainer:
    def __init__(self, client=None, enabled: bool | None = None):
        if enabled is None:
            enabled = bool(os.environ.get("ANTHROPIC_API_KEY")) or os.environ.get("AI_ENABLED", "").lower() == "true"
        self.enabled = enabled
        self.client = client
        if enabled and client is None:
            import anthropic
            self.client = anthropic.Anthropic()

    def _ask(self, prompt: str) -> str | None:
        if not self.enabled:
            return None
        try:
            response = self.client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": "low"},
                system=SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as e:  # network, auth, rate limit: fall back to plain wording
            log.warning("Claude call failed, using built-in wording: %s", e)
            return None
        if response.stop_reason == "refusal":
            return None
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        return text or None

    # ----- digest intro -----
    def digest_intro(self, spend, findings) -> str:
        facts = _spend_facts(spend) + "\n" + _findings_facts(findings[:5])
        ai = self._ask("Write a 2-3 sentence intro for today's cost digest. Mention the spike if there is one "
                       "and the single biggest saving.\n\nFacts:\n" + facts)
        if ai:
            return ai
        total_saving = sum(f.monthly_saving for f in findings)
        spike = (f"Spend jumped *{spend.change_percent}%* above normal, mostly from *{spend.top_service}* "
                 f"(+${spend.top_service_delta:,.2f}). " if spend.is_spike else "")
        return f"{spike}I found *{len(findings)}* ways to save about *${total_saving:,.2f}/month*."

    # ----- plain-words explanation of one finding -----
    def explain_finding(self, f) -> str:
        ai = self._ask("Explain this finding to a non-expert in 2-3 sentences: what it is, why it costs money, "
                       "and what the fix does.\n\n" + _findings_facts([f]) + f"\nBackup: {f.backup}")
        return ai or f"{f.detail} It costs about ${f.monthly_cost:,.2f}/month. If you approve, I will: {f.backup} {f.fix}"

    # ----- free-form question -----
    def answer(self, question: str, spend, findings, changes) -> str:
        context = (_spend_facts(spend) + "\n" + _findings_facts(findings)
                   + "\nRecent changes:\n" + "\n".join(f"- {c.at} {c.who}: {c.what}" for c in changes))
        ai = self._ask(f"Question from a Slack user: {question}\n\nAccount data:\n{context}")
        if ai:
            return ai
        q = question.lower()
        if any(w in q for w in ("jump", "spike", "why", "increase", "went up")):
            if spend.is_spike:
                lines = [f"Yesterday cost *${spend.yesterday_total:,.2f}*, {spend.change_percent}% above the usual "
                         f"${spend.baseline_avg:,.2f}. Most of the rise was *{spend.top_service}* (+${spend.top_service_delta:,.2f})."]
                if changes:
                    lines.append("Changes around then:\n" + "\n".join(f"• {c.at}: {c.what}" for c in sorted(changes, key=lambda c: c.at)[-3:]))
                return "\n".join(lines)
            return f"No spike: yesterday cost ${spend.yesterday_total:,.2f}, close to the usual ${spend.baseline_avg:,.2f}."
        if any(w in q for w in ("save", "waste", "cut", "cheaper")):
            top = "\n".join(f"• {f.title}: ${f.monthly_saving:,.2f}/month" for f in findings[:3])
            return f"Top savings right now:\n{top}" if findings else "I didn't find any waste right now."
        return ("I can answer questions about your spend and savings, like *why did costs jump?* or "
                "*what can I save?*. Turn on the AI layer (see the README) for free-form answers.")

    # ----- incident summary -----
    def incident_summary(self, alarm, logs, changes, cost_per_day) -> str:
        facts = (f"Alarm: {alarm.name} on {alarm.resource}. {alarm.metric} {alarm.value} (threshold {alarm.threshold}), "
                 f"since {alarm.started_at}.\nExtra cost while this lasts: about ${cost_per_day:,.2f}/day.\n"
                 "Recent logs:\n" + "\n".join(logs) + "\nRecent changes:\n"
                 + "\n".join(f"- {c.at} {c.who}: {c.what}" for c in changes))
        ai = self._ask("Summarize this incident for the team in Slack: *Likely cause*, *Impact* (including cost), "
                       "*Suggested next step*. Say how confident you are. Be brief.\n\n" + facts)
        if ai:
            return ai
        deploys = [c for c in changes if "deploy" in (c.who + c.what).lower()]
        first = deploys[-1] if deploys else (changes[-1] if changes else None)
        cause = f"started right after: _{first.what}_ ({first.at})." if first else "no recent change found."
        errors = [l for l in logs if "error" in l.lower() or "exception" in l.lower()]
        return (f"*Likely cause:* {cause}\n"
                f"*Signs:* {len(errors)} errors in recent logs, e.g. `{errors[0] if errors else 'none'}`\n"
                f"*Impact:* {alarm.metric} at {alarm.value}. Extra cost about *${cost_per_day:,.2f}/day*.\n"
                f"*Suggested next step:* check or roll back the change above.")


def _spend_facts(s) -> str:
    return (f"Yesterday ({s.yesterday}) spend: ${s.yesterday_total:,.2f}. 7-day average before that: "
            f"${s.baseline_avg:,.2f} ({s.change_percent:+}%). Spike: {'yes' if s.is_spike else 'no'}. "
            f"Biggest increase: {s.top_service} (+${s.top_service_delta:,.2f}). By service: "
            + ", ".join(f"{k} ${v:,.2f}" for k, v in s.by_service.items()))


def _findings_facts(findings) -> str:
    return "\n".join(f"- {f.title.replace('`', '')}: {f.detail} Costs ${f.monthly_cost:,.2f}/month; "
                     f"fix ({f.fix}) saves ${f.monthly_saving:,.2f}/month." for f in findings) or "No waste found."
