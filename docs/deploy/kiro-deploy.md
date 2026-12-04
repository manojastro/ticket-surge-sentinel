# Deploying with Kiro from the organisation laptop

Use only where your organisation's policy allows this repository, the AWS account and the tools.

## 1. Get the code on the organisation laptop

```powershell
git clone https://github.com/manojastro/ticket-surge-sentinel.git
```

If signing in to a personal GitHub account is not allowed there, ask IT for the approved way to move
the code. Do not disable certificate checks or work around network controls.

## 2. Prepare

- Needs Python 3.11 or later (built and tested on 3.12).
- Copy `.env.example` to `.env` on that laptop. The `.env` from the personal laptop is not in the
  repository, on purpose.
- Slack is optional. Leave the Slack values blank unless you have approval to use a workspace.
- Sign in to AWS the way your organisation requires.

## 3. Open the folder in Kiro and paste this prompt

```text
Deploy this project to AWS and connect it to Amazon Bedrock. Work in small steps and verify each one.

FIRST, READ: README.md, .env.example, docs/superpowers/specs/, sentinel/settings.py,
sentinel/assessment/llm.py, sentinel/api/app.py, scripts/run_demo.py, scripts/tasks.py.

PROJECT: Ticket Surge Sentinel, a hackathon proof of concept on synthetic data only.
Python 3.12, FastAPI, LangGraph with SQLite, MCP servers run as local subprocesses.
External systems are mocked. Optional: Slack (bot token) and Claude on Amazon Bedrock.

RULES (do not break these):
- Before creating, changing or deleting anything in AWS, or enabling model access: show me the
  account ID, region, exact resources, estimated cost and the commands, then WAIT for my "yes".
- Never print, commit or bake into an image any secret or token. Do not open or display .env.
  Slack token and APPROVAL_SECRET go in AWS Secrets Manager.
- Least-privilege IAM role for the app. No access keys in code or in the container.
- The app has NO login, and in its current mode anyone who reaches it can load scenarios and
  approve actions. It must NOT be public. Restrict it to my IP or put authentication in front.
- Do not weaken the approval gates, tool permissions, host check or audit log to make deploy work.
- Run exactly ONE instance: state is in local SQLite and files.
- Check current AWS and SDK documentation; do not guess APIs, model IDs or IAM actions.
- Follow my organisation's tagging, region and security rules; ask me if you do not know them.

STEP 1 - Local check
Run: python scripts/tasks.py setup, then python scripts/tasks.py test (about 7 minutes).
If packages cannot be downloaded, stop and ask me for the approved package index.

STEP 2 - Bedrock
- Find which Claude models my account can use in my region.
- Tell me what to set in .env: SENTINEL_LLM=bedrock, AWS_REGION, AWS_PROFILE, ANTHROPIC_MODEL.
- Run: python scripts/tasks.py bedrock-check. It must print source=bedrock.
- The code uses AnthropicBedrockMantle in build_client() and a fallback model FALLBACK_MODEL in
  sentinel/assessment/llm.py. If either is not supported in my account, propose the smallest
  change, add or update tests, and keep the rules fallback working.
- Then run: python scripts/tasks.py submission

STEP 3 - Container (there is no Dockerfile yet)
- Write Dockerfile and .dockerignore. Include sentinel/, scripts/, config/, data/scenarios/,
  docs/submission/. Exclude .env, .venv, data/mock, data/*.db, data/*.jsonl,
  data/approval.secret, outbox*.
- scripts/run_demo.py binds 127.0.0.1; the container must listen on 0.0.0.0.
- The app rejects unknown Host headers: allowed hosts are localhost, 127.0.0.1 and the host in
  BASE_URL. Set BASE_URL to the deployed URL and make health checks on /health pass without
  allowing all hosts.
- The app writes to data/ and outbox/, so those paths must be writable. Synthetic baseline data
  is generated on first start.
- Build and run it locally (or with AWS CodeBuild if Docker is not available); check /health and
  /incidents.

STEP 4 - Deploy (propose first, then wait for approval)
- Recommend the simplest private option (ECS Fargate or App Runner) with Amazon ECR, Secrets
  Manager and CloudWatch logs, and an IAM role limited to the Bedrock calls actually used.
- Environment: SENTINEL_MODE=mock, SENTINEL_LLM=bedrock, AWS_REGION, ANTHROPIC_MODEL, BASE_URL;
  SLACK_CHANNEL_ID and secret SLACK_BOT_TOKEN only if Slack is approved; secret APPROVAL_SECRET.

STEP 5 - Verify and report
- Open /incidents, load vpn_outage, advance 10 minutes, approve as im-01, check the war room and
  that the assessor shows bedrock.
- Tell me the URL, what was created, the monthly cost, and the exact commands to delete
  everything.
- Update README.md and reports/acceptance.md with only what you actually verified.

If anything is blocked by permissions or policy, stop and tell me. Do not work around it.
```

## 4. Afterwards

Delete the AWS resources when the evaluation is over, using the commands Kiro gives you.
