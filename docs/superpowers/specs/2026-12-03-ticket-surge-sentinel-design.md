# Ticket Surge Sentinel: design for the hackathon MVP

Date: 3 Dec 2026. Submission deadline in the (draft) guide: **4 Dec 2026, 5:00 PM IST**.
Status: awaiting owner approval.

This design records the changes to the owner's "Ticket Surge Sentinel: Complete Build
Specification" (the base spec). Where the two differ, this document wins. Everything not
mentioned here follows the base spec. The first build step is to save the base spec as
`docs/base-spec.md`.

## 1. Intent

A working, demo-ready MVP for the KNOWEMBER 2026 submission. It detects a surge in tickets
and IVR calls with statistics, verifies it through MCP servers, has Claude on Amazon Bedrock
assess it, and acts only after a human approves.

**Goals**
- One complete case (VPN outage) running end to end, suitable for a 2:30 live demo.
- Claude on Amazon Bedrock in that demo, with a rules fallback.
- The other five scenarios, security controls and acceptance tests.
- The submission pack (section 8).

**Non-goals**
- Hosting on AWS, live ServiceNow, Genesys, monitoring, email or Teams adapters.
- Everything in base spec section 1.4.

**Anti-goals (failure even if it runs)**
- A write action without a recorded approval.
- A synthetic or replayed number presented as a measured production result.
- Claiming an AWS service that the demo does not use.

## 2. Approaches considered

| Option | Gain | Cost |
|---|---|---|
| **A. Local app, Claude on Amazon Bedrock (chosen by owner)** | A real AWS service in the demo | The rest is not hosted on AWS |
| B. A plus AWS hosting | Stronger architecture story | Permissions risk and less time for video and documents |
| C. Base spec unchanged | Least work | AWS only as a future design |

## 3. Constraints and current state

- No Sentinel code found in the folders checked. New project in `D:\rough\ticket-surge-sentinel`.
- Python 3.12 (installed through uv). `make` is not installed, so `scripts/tasks.py`
  provides `setup`, `test`, `demo` and `run`; a Makefile wraps it.
- The package index answered on 3 Dec for all main dependencies. Pin after install, and
  read installed-version docs before using LangGraph, MCP, Anthropic SDK or APScheduler.
- AWS CLI is installed. No AWS config file, credentials file or `AWS_*` variables were found.
- Corporate network rules in base spec section 20 apply.

## 4. Amazon Bedrock

- Two independent settings: `SENTINEL_MODE=mock|live` selects data sources;
  `SENTINEL_LLM=rules|bedrock` selects the assessor. Default is `mock` + `rules`, so
  `demo` still runs with no network and no credentials.
- Client: `AnthropicBedrockMantle(aws_region=...)` from the Anthropic SDK
  (`anthropic[bedrock]`). Verify against the installed version.
- Model: `ANTHROPIC_MODEL`, default `anthropic.claude-opus-5-5`. Availability in the
  hackathon account is unverified.
- Credentials: the standard AWS credential chain. The owner signs in; nothing is written to
  the repository, logs or screen recording.
- Request: sanitised evidence only, no tools, JSON schema output. The model returns
  hypothesis, affected service, likely scope, confidence, recommended tier and rationale.
  Code computes the evidence score, final confidence and tier.
- If the model declines, the SDK's refusal fallback tries `anthropic.claude-opus-4-8`.
  Invalid output is retried once. Any remaining failure (including no access, timeout or
  truncated output) uses rules. `assessment_source` (`bedrock` or `rules`) is stored,
  audited and shown on the dashboard.
- The `ANTHROPIC_API_KEY` first-party path in the base spec is dropped.

## 5. Corrections to the base spec

| Gap | Decision |
|---|---|
| Surge points scaling is undefined | `min(25, round(25 * z / z_critical))` |
| VPN scenario reaches only 60 before the alert at T+25, so lead is at most 8 min | Add a VPN change record in the 24 h before T0 (+10). Major at T+5 to T+10 |
| Mail scenario reaches only 35, expected major | Add an IVR surge and a failed mail probe from T+5 (60), vendor incident at T+10 (70). Declared MI at T+30 |
| A pending case cannot move up a tier | Re-evaluate evidence each check interval while gate 1 is open. A higher tier supersedes the proposal: new escalation level, old links invalid, new approval request. Tiers never drop automatically |
| "Send notification" needs approval, yet approval requests precede it | Requests, reminders and expiry notices to approvers need no approval. Resolver and channel notices do. Both are policy entries (`notify.*`) |
| Score of 70+ without corroboration | Tier is `assisted` |
| Actions for `assisted` are undefined | Parent incident at P3 (`major` is P1), link duplicates, notify resolver. No IVR banner |
| Approval timer after a superseded proposal | The reminder and expiry timers restart |
| Expiring gate 2 or 3 would leave the IVR banner and tickets open | Only gate 1 expires. Gates 2 and 3 send reminders and wait (added during planning) |
| "Healthy check" is undefined | All service probes pass and no channel is at or above `z_threshold` |
| Several approver groups per tier | One approval from any listed group |
| Example lead time (10:09 vs 10:42) | Dashboard shows computed values only |

Each scenario must assert its tier, so these numbers are tested. The injection scenario is a
copy of the VPN scenario with hostile ticket text and must give the same tier and writes.

## 6. Parts (as base spec)

Detector and duplicate clustering; four MCP servers over stdio; gateway with allow-list;
evidence scoring, sanitiser and assessor; LangGraph workflow with SQLite checkpointer and
three human gates; mock outbox and signed approval links; hash-chained audit log; FastAPI
and one dashboard page (no build step, no CDN); synthetic data and six scenarios; tests and
acceptance criteria in base spec sections 16 and 17.

## 7. Build order and time

1. VPN case end to end in rules mode (target: tonight, 3 Dec).
2. Bedrock assessor, once the owner has access. It does not block step 1.
3. Remaining scenarios, security and restart tests, README (target: tonight).
4. Submission pack (target: morning of 4 Dec).
5. Owner records the video and uploads (target: by 3:00 PM IST on 4 Dec).

If time runs short, cut in this order: dashboard polish; APScheduler (use an asyncio task);
scenarios not shown in the video. Approval gates, allow-list, sanitiser and audit are never
cut. Anything cut is listed as not built.

## 8. Submission pack

- Video script and shot list for the six sections, aimed at 6:30.
- Architecture, one page (PDF or PNG). Bedrock marked as used; other AWS services marked
  planned; external systems marked simulated.
- Solution summary, PDF, at most 2 pages.
- AWS services summary, one page.
- Team and contact page (owner supplies details).

**Results method:** metric is detection lead time in minutes on replayed synthetic
scenarios. Baseline is the scripted MI declaration time; "after" is the Sentinel major
proposal time. Also report false positives on non-outage scenarios and duplicates linked.
State sample size, label it simulated, and keep 50% and 30% as targets.

## 9. Needed from the owner

- AWS sign-in for the hackathon account, a region, and access to a Claude model in Bedrock.
- From the organisers: file packaging, time limit, team size.
- Registrant name and employee ID for file names; team details.

## 10. Left to the builder

Module internals, dashboard layout, synthetic data shapes, test structure, message wording.
