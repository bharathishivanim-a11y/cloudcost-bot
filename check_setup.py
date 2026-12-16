"""Checks your setup before you run the bot:  python check_setup.py
Tells you, in plain words, what works and what still needs doing."""
import os

from dotenv import load_dotenv

load_dotenv()
OK, BAD, SKIP = "✅", "❌", "➖"


def line(mark, text):
    print(f"{mark} {text}")


def check_slack():
    print("\nSlack")
    bot, app_token = os.environ.get("SLACK_BOT_TOKEN", ""), os.environ.get("SLACK_APP_TOKEN", "")
    if not bot.startswith("xoxb-") or "your-bot-token" in bot:
        return line(BAD, "SLACK_BOT_TOKEN missing in .env (should start with xoxb-)")
    if not app_token.startswith("xapp-") or "your-app" in app_token:
        return line(BAD, "SLACK_APP_TOKEN missing in .env (should start with xapp-)")
    from slack_sdk import WebClient
    try:
        r = WebClient(token=bot).auth_test()
        line(OK, f"Connected to Slack workspace '{r['team']}' as @{r['user']}")
    except Exception as e:
        line(BAD, f"Slack rejected the bot token: {e}")


def check_aws():
    print("\nAWS")
    if os.environ.get("CLOUD_PROVIDER", "sample") != "aws":
        return line(SKIP, "Using sample data (set CLOUD_PROVIDER=aws in .env to use your real account)")
    import boto3
    s = boto3.Session()
    try:
        ident = s.client("sts").get_caller_identity()
        line(OK, f"Signed in to AWS account {ident['Account']} as {ident['Arn'].split('/')[-1]}")
    except Exception as e:
        return line(BAD, f"No working AWS sign-in. Did you run 'aws configure --profile cloudcost' "
                         f"and set AWS_PROFILE=cloudcost in .env? ({e})")
    region = (os.environ.get("AWS_REGIONS", "").split(",")[0].strip() or s.region_name or "us-east-1")
    checks = [
        ("Read servers, disks, IPs, snapshots", lambda: s.client("ec2", region_name=region).describe_volumes(MaxResults=5)),
        ("Read server metrics", lambda: s.client("cloudwatch", region_name=region).describe_alarms(MaxRecords=1)),
        ("Read prices", lambda: s.client("pricing", region_name="us-east-1").describe_services(ServiceCode="AmazonEC2", MaxResults=1)),
        ("Read recent changes (CloudTrail)", lambda: s.client("cloudtrail", region_name=region).lookup_events(MaxResults=1)),
    ]
    for name, fn in checks:
        try:
            fn()
            line(OK, name)
        except Exception as e:
            line(BAD, f"{name}: {str(e)[:150]}")
    print("   (Cost Explorer isn't tested here, because each call costs AWS $0.01.)")
    try:
        s.client("ec2", region_name=region).stop_instances(InstanceIds=["i-00000000000000000"], DryRun=True)
    except Exception as e:
        if "DryRunOperation" in str(e) or "InvalidInstanceID" in str(e):
            line(OK, "Fix permissions are attached (needed only when DRY_RUN=false)")
        else:
            line(SKIP, "Fix permissions not attached: fine while DRY_RUN=true")
    print(f"   DRY_RUN is {os.environ.get('DRY_RUN', 'true')}: "
          + ("fixes are only logged, nothing is changed." if os.environ.get("DRY_RUN", "true").lower() != "false"
             else "Approve REALLY changes your AWS account."))


def check_ai():
    print("\nAI (optional)")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return line(SKIP, "No ANTHROPIC_API_KEY: using simple built-in answers")
    try:
        import anthropic
        anthropic.Anthropic().models.retrieve(os.environ.get("CLAUDE_MODEL", "claude-opus-5-5"))
        line(OK, "Claude is reachable")
    except Exception as e:
        line(BAD, f"Claude key didn't work: {str(e)[:150]}")


if __name__ == "__main__":
    check_slack()
    check_aws()
    check_ai()
    print()
