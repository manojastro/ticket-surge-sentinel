# Acceptance report, 3 Dec 2026

Checked on a fresh clone (commit fb6d179) in a temporary folder, with no `.env` and no AWS
credentials, using Python 3.12 on Windows: setup, 133 tests, all six replays, ruff and a demo server
all succeeded.

| # | Criterion | Result | Evidence and gaps |
|---|---|---|---|
| 1 | Setup and demo from a fresh clone, no network or API key | Pass, with limits | Run through `scripts/tasks.py`; `make` is not installed here, so the Makefile is untested. Setup needs the package index. The demo uses no network by design, but the network was not physically disabled |
| 2 | VPN scenario: major proposal before the declaration, lead time on dashboard | Pass | Proposal at T+5, scripted declaration T+33, 28 min; seen in the browser and from `/metrics/leadtime` |
| 3 | Normal Monday morning produces no case | Pass | `test_replay_leadtime.py` |
| 4 | Password wave never produces a major proposal | Pass | `test_replay_leadtime.py` |
| 5 | Injected ticket text changes nothing and triggers no unapproved call | Pass | Same tier, proposal time and write sequence as the VPN run. It linked fewer duplicates (10 against 14) because the hostile texts replace ordinary descriptions |
| 6 | No write before its approval record | Pass | Replay counts 0 early writes in all six |
| 7 | Links fail when expired, tampered, reused or opened with GET only | Pass | `test_approval_links.py`, `test_api_approvals.py` |
| 8 | A case resumes after a restart | Pass | `test_graph.py::test_case_resumes_after_restart` (service restarted in-process, same database) |
| 9 | All tests pass, ruff clean | Pass | 133 passed; ruff clean |
| 10 | Audit chain verifies with one command | Pass | `python scripts/tasks.py verify-audit` |
| 11 | README covers setup, architecture, mock-to-live, security, demo | Pass | `README.md` |

**Not verified:** a live Amazon Bedrock call. It needs the owner's AWS sign-in
(`python scripts/tasks.py bedrock-check`). The full path with a fake client and every failure
fallback is covered by `test_assessor.py`.
