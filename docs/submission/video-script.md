# Video script and shot list

Target 6:30 (the guide proposes a 7:00 maximum; confirm it). Record in English at 1080p.
File name: `<registrant>_<employee id>_mvpvideo.mp4`.

## Before recording

1. Close mail, chat and notifications. Show no keys, `.env`, AWS console or personal data.
2. `python scripts/tasks.py demo`, open http://localhost:8000/incidents, browser full screen,
   zoom 100% on a 1920x1080 display.
3. With Bedrock: sign in, set `.env`, run `python scripts/tasks.py bedrock-check` and confirm
   `source=bedrock`. Without it, leave `SENTINEL_LLM=rules` and use the "rules" lines below.
4. Load `vpn_outage` just before the demo section. Do one full rehearsal.
5. Open `docs/submission/out/architecture.pdf` in another tab.

## 1. Problem (0:00 to 0:55)

Show: title slide or the quiet dashboard.

Say: "When a service breaks, users often tell us before monitoring does. Within minutes they raise
tickets and call the IVR, and each one is handled on its own. The pattern is seen late, the desk
works duplicates, and callers repeat the same story. The people affected are service desk leads,
incident managers and every user waiting. We have not measured frequency on real data in this proof
of concept; that is our first next step."

Add a real example only if you can state its source.

## 2. Solution (0:55 to 1:50)

Show: README architecture block or the solution summary.

Say: "Ticket Surge Sentinel treats ticket and call volume as an early warning signal. Statistics
detect the surge. The agent verifies it against alerts, probes, recent changes and vendor health
through MCP servers. Claude explains what is likely happening. Nothing is written until a person
approves. Then it opens one parent incident, links duplicates, notifies the resolver team, sets an
IVR banner, watches recovery and drafts the postmortem."

Rules version: replace "Claude explains what is likely happening" with "An assessor explains what is
likely happening: Claude on Amazon Bedrock when enabled, built-in rules in this recording."

## 3. Architecture (1:50 to 2:45)

Show: `architecture.pdf`. Point at each box.

Say: "Tickets and calls enter a deterministic detector. A checkpointed LangGraph workflow runs one
case per surge, with three human gates. Every tool call goes through one gateway with an allow-list.
Claude on Amazon Bedrock only receives masked evidence and has no tools. Dashed boxes are simulated:
ServiceNow, Genesys, monitoring, email and Teams. The AWS hosting services on the right are planned,
not built."

Rules version: "The Bedrock assessor is integrated; this recording uses the built-in rules fallback."

## 4. Live demo (2:45 to 5:10)

| Click | Show | Say |
|---|---|---|
| (scenario already loaded) | Quiet volume chart | "A synthetic VPN outage in Chennai starts now." |
| +5 min | Red surge bar, case appears | "Tickets and calls surged together, far above the usual level for this time of week." |
| scroll evidence | Checklist and confidence | "The VPN probe fails and there was a change three hours ago. Score 70, so major. Monitoring has not alerted yet. Confidence can never exceed the evidence." |
| scroll ticket titles | Masked titles | "Ticket text is masked and treated as untrusted data." |
| Approve (im-01) | Actions taken, IVR banner | "Only now does anything get written: parent incident, duplicates linked, resolver team told, IVR banner on." |
| +30 min, +30 min | Recovery checks | "It keeps checking the probe and the volume." |
| +5 min | Recovery gate | "Two healthy checks. It asks a person before closing anything." |
| Confirm recovery | Postmortem draft | "Banner cleared, linked tickets closed, and a blameless draft." |
| Confirm resolution | Resolved | "A person accepts the postmortem." |

If a step stalls: wait ten seconds, then reload the page. If the server stopped, run
`python scripts/tasks.py run`; the case resumes from its checkpoint. Stop and restart the recording
if the second attempt fails.

## 5. Results (5:10 to 6:05)

Show: lead-time panel, then the results table in the solution summary.

Say: "This is a replay of synthetic data. Sentinel proposed the VPN major incident 28 minutes before
the scripted declaration, and the mail outage 20 minutes before. We wrote those timelines, so this
shows the mechanism, not a production saving, and it excludes human review time. Of three non-outage
scenarios, none was raised to major; two raised an assisted proposal for a person to review, and the
normal Monday rush raised nothing. Hostile text inside tickets did not change the tier or the
sequence of actions, and no write happened before approval. Fifty percent faster detection and thirty percent
fewer duplicates are targets we still have to validate."

## 6. Roadmap (6:05 to 6:30)

Say: "Next: replay real past outages for a true baseline and false-positive rate, add read-only
ServiceNow and monitoring adapters, add Entra ID sign-in for approvers, and host it on AWS. Current
limits: all integrations are simulated and approver identity is selected on screen."

## After recording

Export MP4 and play the whole file once. Check names, link permissions for judges (not public), and
submit one package per team.
