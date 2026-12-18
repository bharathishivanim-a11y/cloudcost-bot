"""Step 4: Slack message layouts (Block Kit) for the daily digest and incidents."""

MAX_FINDINGS_IN_DIGEST = 5


def _money(x):
    return f"${x:,.2f}"


def finding_blocks(f) -> list:
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text":
            f"*{f.title}*\n{f.resource_type} `{f.resource_id}` · {f.region} · <{f.console_url}|Open in AWS console>\n{f.detail}\nCosts *{_money(f.monthly_cost)}/mo* · Fix saves *{_money(f.monthly_saving)}/mo*\n"
            f"_Approve will: {f.backup} {f.fix}_"}},
        {"type": "actions", "block_id": f"finding|{f.id}", "elements": [
            {"type": "button", "action_id": "approve", "style": "primary", "value": f.id,
             "text": {"type": "plain_text", "text": "Approve"},
             "confirm": {"title": {"type": "plain_text", "text": "Apply this fix?"},
                         "text": {"type": "mrkdwn", "text": f"{f.backup} Then: {f.fix}"},
                         "confirm": {"type": "plain_text", "text": "Yes, fix it"},
                         "deny": {"type": "plain_text", "text": "Cancel"}}},
            {"type": "button", "action_id": "snooze", "value": f.id, "text": {"type": "plain_text", "text": "Snooze 7 days"}},
            {"type": "button", "action_id": "ignore", "value": f.id, "text": {"type": "plain_text", "text": "Ignore"}},
            {"type": "button", "action_id": "explain", "value": f.id, "text": {"type": "plain_text", "text": "Explain"}},
        ]},
    ]


def digest_blocks(account_label, spend, findings, intro, dry_run) -> tuple[str, list]:
    arrow = "🔺" if spend.is_spike else "•"
    header = f"Daily cost digest · {spend.yesterday}"
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": header}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": account_label + (" · dry-run mode" if dry_run else "")}]},
        {"type": "section", "fields": [
            {"type": "mrkdwn", "text": f"*Yesterday*\n{_money(spend.yesterday_total)}"},
            {"type": "mrkdwn", "text": f"*Vs. 7-day average*\n{arrow} {spend.change_percent:+}% (avg {_money(spend.baseline_avg)})"},
        ]},
    ]
    if spend.is_spike:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text":
            f"⚠️ *Spike:* {spend.top_service} rose {_money(spend.top_service_delta)} above normal. Ask me *why did costs jump?*"}})
    blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": intro}})
    if findings:
        total = sum(f.monthly_saving for f in findings)
        blocks.append({"type": "divider"})
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text":
            f"*Top savings* (all {len(findings)} together: {_money(total)}/month)"}})
        for f in findings[:MAX_FINDINGS_IN_DIGEST]:
            blocks += finding_blocks(f)
        if len(findings) > MAX_FINDINGS_IN_DIGEST:
            blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text":
                f"+{len(findings) - MAX_FINDINGS_IN_DIGEST} more. Mention me with *scan* to see all."}]})
    else:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "✅ No waste found. Nice!"}})
    return f"{header}: {_money(spend.yesterday_total)} yesterday", blocks


def incident_blocks(incident) -> tuple[str, list]:
    a = incident["alarm"]
    text = f"🚨 Incident: {a.name}"
    return text, [
        {"type": "header", "text": {"type": "plain_text", "text": text}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text":
            f"{a.resource} · {a.metric} {a.value} (alarm at {a.threshold}) · since {a.started_at}"}]},
        {"type": "section", "text": {"type": "mrkdwn", "text": incident["summary"]}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text":
            f"Costing about ${incident['cost_per_day']:,.2f}/day extra (≈ ${incident['monthly_if_unfixed']:,.2f}/month if it continues)."}]},
    ]


def resolved_note(label, user, message) -> dict:
    return {"type": "context", "elements": [{"type": "mrkdwn", "text": f"{label} by <@{user}>. {message}"}]}
