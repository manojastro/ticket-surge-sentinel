# Ticket Surge Sentinel

Users report outages before monitoring does. Sentinel treats ticket and IVR call volume as an early
warning signal: it detects a surge with statistics, checks it against alerts, probes and changes
through MCP servers, assesses it (Claude on Amazon Bedrock, or built-in rules), and acts only after a
human approves.

**This is a hackathon proof of concept on synthetic data.** Every external system is mocked. The 50%
faster detection and 30% fewer duplicate tickets and calls are **targets to validate**, not results.

## Setup

Needs Python 3.11 or later (built and tested on 3.12) and access to a package index once.

```powershell
python scripts/tasks.py setup
```

```powershell
python scripts/tasks.py test
```

```powershell
python scripts/tasks.py demo
```

Open http://localhost:8000/incidents. `make setup`, `make test` and `make demo` work where `make`
exists. After setup, the demo needs no network and no credentials.

| Command | What it does |
|---|---|
| `demo` | Fresh demo server on localhost |
| `run` | Same, resuming the previous run |
| `demo --auto` | Replays all six scenarios and writes `reports/replay.md` |
| `replay <scenario>` | Replays one scenario |
| `verify-audit` | Verifies the hash chain of the audit log |
| `bedrock-check` | One live Bedrock assessment (needs AWS sign-in) |
| `submission` | Builds the submission PDFs |

## The agent team

Eleven agents work each case in a shared **war room** (dashboard panel, and a Slack thread when
configured). Each holds only its own tools, set in `config/policy.yaml` and enforced by the gateway.

| Agent | Tools | Job |
|---|---|---|
| Detector | list tickets, call volume | Spots the surge with statistics and opens a case |
| Commander | none | Dispatches investigators by service type, weighs findings, writes the brief (Claude) |
| Network investigator | probes, alerts, endpoint health | Is the service reachable? |
| Change investigator | recent changes and releases | Did something change? |
| Application investigator | application error rate and latency | Is the application failing? |
| Server investigator | host, disk and service health | Is a server behind it down? |
| Vendor investigator | Microsoft 365 / vendor health | Is a vendor reporting trouble? |
| Skeptic | planned events, top IVR intents | Argues it is **not** an outage |
| Comms | none | Drafts the IVR banner and user update (Claude) |
| Executor | write tools | Carries out actions, only after a human approves |
| Scribe | none | Drafts the blameless postmortem (Claude) |

### Every kind of incident

The catalogue covers 11 services in 7 categories, and the Commander sends the right investigators:

| Category | Services | Investigators sent |
|---|---|---|
| Network | VPN, office network, Wi-Fi | Network, Change |
| Application | SAP, HR Portal | Network, Change, Application, Server |
| Server | Shared drives (file server), Citrix | Network, Change, Server |
| SaaS vendor | Microsoft 365 Mail | Network, Change, Vendor |
| Identity and access | Password and sign-in | Network, Change, Vendor |
| Collaboration | Teams Calling | Network, Change, Vendor |
| End-user devices | Printing | Network, Change, Server |

Each case gets an incident type from the evidence (a failing server makes it a Server incident even
for an application service). The dashboard shows KPIs, a live health board of all services, a
progress stepper per case, an impact panel and the war room.

- The investigators run in parallel. Claude never calls tools: agents gather facts with their
  own tools, and Claude reasons over them.
- **The Skeptic can stop a false alarm.** A planned event that explains the surge, with no failed
  probe, alert or vendor incident, keeps the case at observe: logged, nobody paged. That rule is
  code; Claude only writes the Skeptic's argument. The Skeptic can never raise a tier.
- Comms' banner is shown word for word in the approval request; nothing reaches callers before a
  human approves it.
- With `SENTINEL_LLM=rules` every agent still works, using templates instead of Claude.

### Slack

Set in `.env` (never commit it):

| Setting | Effect |
|---|---|
| `SLACK_BOT_TOKEN` + `SLACK_CHANNEL_ID` | One thread per case; agent messages and approval requests in it (needs the `chat:write` scope, bot invited to the channel) |
| `SLACK_WEBHOOK_URL` | Same messages, without threads |

Approval buttons in Slack open the dashboard's confirmation page; nothing happens until the
approver confirms there. Slack failures are recorded and never stop a case.

## Architecture

```
tickets (ServiceNow, mock)   IVR calls (Genesys, mock)
            \                    /
        surge detector: seasonal baseline + z-score   (code only)
                      |
   LangGraph workflow, one SQLite-checkpointed thread per case
   enrich -> assess -> decide tier -> propose -> [HUMAN: approve]
          -> execute -> monitor -> [HUMAN: recovery] -> close out
          -> postmortem draft -> [HUMAN: resolve]
        |                  |                    |
   MCP gateway         notifier (mock      audit log (hash-chained)
   (allow-list)         outbox files)
        |
   MCP servers over stdio: servicenow, observability, probes, contact_center
```

- The model never calls tools. It gets masked, truncated evidence and returns schema-checked JSON.
- Statistics decide whether a surge exists. Code decides the tier from the evidence score (0-100).
  Final confidence can never exceed the evidence score.
- While approval is pending, evidence is re-checked every 5 minutes. A higher tier replaces the
  proposal and invalidates the old links.
- Only the first gate expires (30 minutes, one reminder). The later gates send reminders and wait,
  because actions are already live.

## Mock to live

| Server | Mock source | Live system | Live adapter |
|---|---|---|---|
| servicenow | Synthetic JSONL | ServiceNow Table API, read scope plus narrow write scope | Not built |
| observability | Synthetic JSON | Monitoring API, Microsoft 365 service health | Not built |
| probes | Scripted results | Synthetic probe runner with fixed targets | Not built |
| contact_center | Synthetic JSONL | Genesys Cloud API | Not built |
| notifier | `outbox/` files | Microsoft Graph or SMTP, Teams workflow | Not built |
| assessor | Rules | Claude on Amazon Bedrock | Built (see below) |

`SENTINEL_MODE=live` is refused at startup.

## Claude on Amazon Bedrock

1. Sign in to the AWS account so the standard credential chain works (profile, SSO or temporary
   credentials). Never put keys in the repository.
2. Copy `.env.example` to `.env` and set `SENTINEL_LLM=bedrock`, `AWS_REGION` and, if needed,
   `AWS_PROFILE` and `ANTHROPIC_MODEL` (default `anthropic.claude-opus-5-5`).
   A short-term Bedrock API key in `AWS_BEARER_TOKEN_BEDROCK` also works; on Windows
   `scripts/use_bedrock.ps1` saves it from the clipboard, tests it and restarts the demo.
3. Run `python scripts/tasks.py bedrock-check`. It should print `source=bedrock`. Calls are billed
   to that account.

If the model declines, the SDK retries on `anthropic.claude-opus-4-8`. Invalid output is retried
once. Any other failure (credentials, timeout of 45 s, truncation) falls back to rules, and the
dashboard shows which assessor was used.

## Security controls

| Control | Where | Test |
|---|---|---|
| Allow-listed tools only | `sentinel/gateway.py`, `config/policy.yaml` | `test_gateway_allowlist.py` |
| Writes need a human-approved record for that gate | gateway, policy engine | `test_gateway_allowlist.py`, `test_replay_leadtime.py` |
| Writes limited to the case's tickets, queues and resolver | gateway | `test_gateway_allowlist.py` |
| Probe targets fixed server-side | probes server and gateway | `test_mcp_servers.py` |
| Prompt injection: masking, truncation, delimiters, no tools, schema | `sentinel/assessment/` | `test_sanitize.py`, `test_assessor.py` |
| Signed, expiring, single-use, level-bound, POST-to-confirm links | `sentinel/notify/approval_links.py` | `test_approval_links.py`, `test_api_approvals.py` |
| Links die when their gate closes, reopens or the run is reloaded; cross-site posts refused; random signing secret | links, approval routes, settings | `test_review_fixes.py`, `test_api_approvals.py` |
| Interrupted or failed runs are continued, and a human is told | `sentinel/cases.py` | `test_review_fixes.py` |
| Idempotent writes, never retried | gateway, servers | `test_graph.py`, `test_mcp_servers.py` |
| Hash-chained audit log | `sentinel/audit.py` | `test_audit.py` |
| Ticket text stored and shown masked, escaped | sanitiser, dashboard | `test_api_approvals.py` |
| AI-generated label on messages | notifier, workflow | `test_approval_links.py` |
| Invalid policy stops startup | `sentinel/policy.py` | `test_policy.py` |
| No secrets in the repository | `.env.example`, `.gitignore` | review |

## Demo script (about 5 minutes)

1. Open the dashboard. Load `monday_morning_normal`, press +30 min: busy, but no case.
2. Load `vpn_outage`. Press +5 min: surge detected, evidence checklist, 70% confidence, major.
3. Show the proposal, the "Human approval required" banner and the message in `outbox/`.
4. Approve as `im-01`: parent incident, duplicates linked, resolver notified, IVR banner.
5. Show the lead-time panel. Say it is a replay of a synthetic outage with a scripted declaration
   time, and that 50% and 30% are targets.
6. Press +30 min twice, then +5 min: recovery gate. Confirm: banner cleared, tickets closed,
   postmortem draft. Confirm resolution.
7. Load `prompt_injection_ticket`, press +5 min: same tier and proposed steps, nothing written.
   It lists fewer duplicates because the hostile texts replace some ordinary descriptions.
8. Show the audit trail, then run `python scripts/tasks.py verify-audit`.

If a step stalls, restart with `python scripts/tasks.py run`; cases resume from the checkpoint.

## Limits

- Synthetic data only. Lead time depends on the scripted scenario timeline, so it is not evidence of
  real-world performance.
- Approver identity is selected on the page. Entra ID SSO is planned for production and not built.
- Time only moves when the demo clock is advanced; there is no wall-clock scheduler.
- The audit chain shows edits and deletions inside the log. It cannot show lines cut from the end
  or a log rewritten as a whole.
- Per-server credentials (least privilege in live mode) are not built because live mode is not built.
- Detection is per service and location; a surge spread thinly over many sites can be missed.
- Evidence is frozen once a proposal is approved.
- The duplicate list is fixed when the proposal is made. Later matches are counted on screen but are
  not linked or closed.
- Name masking only recognises the "Name Surname" pattern; single or lowercase names pass through.
- Loading a scenario starts a new run; the previous audit log, database and outbox are renamed and kept.
