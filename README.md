# CloudCost Bot

A Slack bot that watches cloud costs, for a **team** (in a channel) or an **individual** (in a DM).

It can run on **built-in sample data** (no AWS account needed) or on **your real AWS account**.
To connect your real Slack and AWS, follow **[SETUP.md](SETUP.md)**.

## What it does

| Plan step | What you see in Slack |
|---|---|
| 3. Waste finder | Finds idle servers, unattached disks, unused IP addresses and old snapshots, each with its monthly cost. |
| 4. Daily digest | Each morning: yesterday's spend, any spike, and the top 5 savings, each with **Approve**, **Snooze 7 days**, **Ignore** and **Explain** buttons. |
| 5. Safe fixes | **Approve** asks "are you sure?", takes a backup, then applies the fix and logs who approved it. Only one person can approve each fix. You can limit who may approve. Starts in **dry-run mode**: it only logs what it *would* do. |
| 6. AI layer | Ask *why did costs jump?* or *what can I save?*. Claude explains using your real numbers. Without Claude set up, it gives simpler built-in answers. |
| 7. Incident summaries | When an alert fires, it gathers logs and recent changes and posts the likely cause, the impact and what it's costing per day. |

### Talking to the bot
Mention it in a channel (`@CloudCost Bot digest`) or DM it (`digest`):

- `digest`: today's digest now
- `scan`: every saving it can find
- `subscribe` / `unsubscribe`: daily digest in this channel (team) or this DM (just you)
- `incident`: summarize the active alert
- `log`: recent actions and who approved them
- anything else is answered as a question, e.g. `why did costs jump?`

## Try it without Slack (1 minute)
```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python demo.py                   # prints what the bot would post, and simulates button clicks
pip install pytest && pytest     # runs the 31 tests
```

## Connect your real Slack and AWS
See **[SETUP.md](SETUP.md)**: about 25 minutes, step by step.

## How the code is laid out
```
app.py                  Slack side: mentions, DMs, buttons, daily schedule
demo.py                 Offline demo
costagent/
  cloud/base.py         The contract every cloud backend follows
  cloud/sample.py       Fake AWS account (used now)
  cloud/aws.py          Real AWS (boto3)
  finder.py             Waste rules and monthly costs
  spend.py              Yesterday's spend and spike detection
  digest.py             Slack message layouts
  fixes.py              Backup → fix → log
  ai.py                 Claude explanations, with plain fallbacks
  incidents.py          Alert summaries and cost impact
  store.py              SQLite: subscribers, decisions, audit log
aws/                    Permission policies to paste into AWS
check_setup.py          Checks your Slack, AWS and AI setup
tests/                  31 tests: simulated Slack events and a simulated AWS account
```

Never paste your tokens into chat or commit `.env` to GitHub (it's in `.gitignore`).
