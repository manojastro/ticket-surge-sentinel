# Multi-agent war room: design note

Date: 4 Dec 2026. Owner asked to make Sentinel a visible multi-agent system with Slack as the
message channel, build first, Bedrock and deployment configuration last. Owner opted out of further
questions ("can you start"); choices below are the builder's calls.

## Agents (each a named role with its own tool permissions in config/policy.yaml)

| Agent | Tools | Job |
|---|---|---|
| Detector | list_recent_tickets, get_call_volume | Statistics only; opens a case |
| Network investigator | run_probe, get_active_alerts, get_endpoint_health | Is the service reachable? |
| Change investigator | get_recent_changes | Did something change? |
| Vendor investigator | get_m365_service_health | Is a SaaS vendor reporting trouble? |
| Skeptic | get_planned_events, get_top_intents | Argues it is NOT an outage |
| Commander | none | Writes the incident brief from all findings (Claude, else rules) |
| Comms | none | Drafts the IVR banner and user status message (Claude, else template) |
| Executor | write tools, only after human approval | Carries out approved actions |
| Scribe | none | Drafts the postmortem narrative (Claude, else template) |

- Investigators run concurrently. The LLM still never calls tools.
- The Skeptic's cap is code: a planned event that explains the surge, with no failed probe, alert or
  vendor incident, keeps the case at observe (no approval request, FYI only). Claude only writes
  the Skeptic's argument.
- Code still decides the tier from the evidence score.

## War room

- Every agent posts a short message per finding to the case's war room: state, audit, dashboard
  panel, mock outbox, and Slack when configured. A message is posted only when that agent's
  finding changes.
- Slack: bot token + channel (one thread per case, via chat.postMessage) or incoming webhook
  (flat). Best effort: Slack failure never stops the workflow. Approval requests go to Slack
  with link buttons to the dashboard confirmation page; decisions are still POST-confirmed there.
- War-room and approver posts need no approval (internal). Resolver and user-facing messages still do.

## Not changed

Approval gates, links, audit, idempotent writes, replay method. Interactive Slack buttons (Socket
Mode), and deployment, are out of scope until the end of the day.
