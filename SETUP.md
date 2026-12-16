# Connect CloudCost Bot to your real Slack and AWS

About 25 minutes. Do part 1 first: you can use Slack with sample data before AWS is ready.

**Golden rule:** tokens and keys go only into the `.env` file or the AWS command on your own computer.
Never paste them into a chat, an email or GitHub.

---

## Part 1: Slack (10 minutes)

### 1.1 Install the code on your computer
You need Python 3.10 or newer (`python3 --version` to check).
```bash
cd slack-cost-agent
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
```

### 1.2 Create the Slack app
1. Go to https://api.slack.com/apps → **Create New App** → **From a manifest** → pick your workspace.
2. Open the **YAML** tab, replace everything with the contents of `manifest.yml` → **Next** → **Create**.
3. Click **Install to Workspace** → **Allow**.

### 1.3 Copy two tokens into `.env`
1. **OAuth & Permissions** → copy the **Bot User OAuth Token** (starts with `xoxb-`).
   Paste it after `SLACK_BOT_TOKEN=` in `.env`.
2. **Basic Information** → **App-Level Tokens** → **Generate Token and Scopes**.
   Name it `socket`, add the scope `connections:write`, click **Generate**.
   Copy the token (starts with `xapp-`) and paste it after `SLACK_APP_TOKEN=` in `.env`.

### 1.4 Check and start
```bash
python check_setup.py     # should show ✅ Connected to Slack workspace ...
python app.py             # should show ⚡️ Bolt app is running!
```
In Slack, DM **CloudCost Bot** with `digest`. You'll see the sample data. 🎉
Leave `CLOUD_PROVIDER=sample` until part 2 is done.

---

## Part 2: AWS (15 minutes, plus up to 24 hours for cost data)

The bot gets its **own AWS user with read-only access**. It can look but not change anything.
Permission to apply fixes is a separate, optional step (2.6).

### 2.1 Turn on Cost Explorer
AWS Console → search **Billing and Cost Management** → **Cost Explorer** → open it once.
If it's new, AWS may take up to 24 hours to fill in the data. Everything else works right away.

### 2.2 Create the read-only permission
1. AWS Console → **IAM** → **Policies** → **Create policy** → **JSON** tab.
2. Delete what's there and paste the contents of `aws/readonly-policy.json`.
3. **Next** → name it `CloudCostBotReadOnly` → **Create policy**.

### 2.3 Create a user for the bot
1. **IAM** → **Users** → **Create user** → name `cloudcost-bot`. Leave console access **off**. **Next**.
2. **Attach policies directly** → search and tick `CloudCostBotReadOnly` → **Next** → **Create user**.

### 2.4 Give the bot its key (on your computer only)
1. Open the `cloudcost-bot` user → **Security credentials** → **Create access key**.
2. Choose **Application running outside AWS** → **Next** → **Create access key**.
3. Install the AWS command line tool if you don't have it: https://aws.amazon.com/cli/
4. In your terminal run the command below, and paste the two keys when it asks. For region, type the one you use (e.g. `us-east-1`).
   ```bash
   aws configure --profile cloudcost
   ```
5. Click **Done** in the AWS page. The key now lives only in your computer's AWS settings.

### 2.5 Switch the bot to AWS
In `.env` set:
```
CLOUD_PROVIDER=aws
AWS_PROFILE=cloudcost
AWS_REGIONS=us-east-1          # every region you use, comma separated
DRY_RUN=true                   # keep this for now
```
Optional for incident summaries: `AWS_LOG_GROUPS=/aws/lambda/my-api,/ecs/web` (log groups to read).

Then:
```bash
python check_setup.py          # should show ✅ for each AWS line
python app.py
```
DM the bot `scan`, then `digest`. Findings now come from your real account.
In dry-run mode, **Approve** only logs what it would do.

### 2.6 (Later, optional) Let the bot apply fixes
Only after you trust the findings:
1. **IAM** → **Policies** → **Create policy** → JSON → paste `aws/fix-policy.json` → name `CloudCostBotFixes`.
2. **IAM** → **Users** → `cloudcost-bot` → **Add permissions** → attach `CloudCostBotFixes`.
3. In `.env`: `DRY_RUN=false`, and `APPROVER_IDS=` your Slack member ID
   (Slack → your profile → **⋮** → **Copy member ID**), so only you can approve.
4. Restart `python app.py`.

Every fix first makes a backup (a server image or disk snapshot, tagged `CreatedBy=CloudCostBot`),
then makes the change, then writes it to the log (`log` in Slack).

---

## What it costs to run
- **Cost Explorer:** AWS charges $0.01 per request. The bot makes about one a day (it caches).
- **Backups** made before fixes are stored in AWS and cost a little each month. Delete old ones when you're sure.
- **Claude (optional):** add `ANTHROPIC_API_KEY` to `.env` for AI answers. Each question is a small charge.

## Something not working?
Run `python check_setup.py`. It says what's missing in plain words.
