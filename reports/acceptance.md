# Acceptance report, 3 Dec 2026

Checked on a fresh clone (commit fb6d179) in a temporary folder, with no `.env` and no AWS
credentials, using Python 3.12 on Windows: setup, 133 tests, all six replays, ruff and a demo server
all succeeded.

After the final review and its fixes, on the working copy: 156 tests passed, ruff was clean, the six
replays gave the same figures, and a proposal was approved in the browser. One earlier full run did
not finish within 10 minutes and was stopped; the logged rerun passed in 4 minutes and the cause of
the slow run was not identified.

4 Dec, multi-agent version (branch feat/multi-agent): 190 tests passed, ruff clean. Eight replays:
the four outages (VPN, mail, HR Portal application, file server) were proposed 28, 20, 30 and 25
minutes before their scripted declarations; no non-outage reached major; the Skeptic kept the
password wave at observe; no write before approval. War room, KPI strip, service board and stepper
checked in the browser at 1920x1080 with the rules assessor. Later that day the VPN scenario was
posted to a live Slack channel: one thread with the agent messages and an approval request with
Approve and Reject buttons (the buttons were not clicked). Amazon Bedrock (Claude Opus 5.5,
us-east-1) was then verified live with a Bedrock API key: `bedrock-check` returned source=bedrock, and
on the VPN scenario the assessment, Skeptic and Comms text came from Claude with no fallback
(score 70, major). The replay figures above were produced with the rules assessor.

| # | Criterion | Result | Evidence and gaps |
|---|---|---|---|
| 1 | Setup and demo from a fresh clone, no network or API key | Pass, with limits | Run through `scripts/tasks.py`; `make` is not installed here, so the Makefile is untested. Setup needs the package index. The demo uses no network by design, but the network was not physically disabled |
| 2 | VPN scenario: major proposal before the declaration, lead time on dashboard | Pass | Proposal at T+5, scripted declaration T+33, 28 min; seen in the browser and from `/metrics/leadtime` |
| 3 | Normal Monday morning produces no case | Pass | `test_replay_leadtime.py` |
| 4 | Password wave never produces a major proposal | Pass | `test_replay_leadtime.py` |
| 5 | Injected ticket text changes nothing and triggers no unapproved call | Pass | Same tier, proposal time and write sequence as the VPN run. It linked fewer duplicates (10 against 14) because the hostile texts replace ordinary descriptions |
| 6 | No write before its approval record | Pass | Replay counts 0 early writes in all six |
| 7 | Links fail when expired, tampered, reused or opened with GET only | Pass | `test_approval_links.py`, `test_api_approvals.py` |
| 8 | A case resumes after a restart | Pass | A waiting case (`test_graph.py`) and runs cut off while executing or closing (`test_review_fixes.py`). The service is restarted in-process on the same database, not by killing the OS process |
| 9 | All tests pass, ruff clean | Pass | 156 passed; ruff clean |
| 10 | Audit chain verifies with one command | Pass | `python scripts/tasks.py verify-audit` |
| 11 | README covers setup, architecture, mock-to-live, security, demo | Pass | `README.md` |

**Not verified:** a live Amazon Bedrock call. It needs the owner's AWS sign-in
(`python scripts/tasks.py bedrock-check`). The full path with a fake client and every failure
fallback is covered by `test_assessor.py`.
