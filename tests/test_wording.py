from datetime import timedelta

from sentinel.assessment.evidence import build_evidence
from sentinel.assessment.llm import assess
from sentinel.audit import AuditLog
from sentinel.clock import MockClock
from sentinel.postmortem import draft_postmortem
from sentinel.settings import load_settings
from tests.test_evidence import NOW, raw, surge


def test_rules_hypothesis_capitalises_the_site(tmp_path, policy, services):
    audit = AuditLog(tmp_path / "a.jsonl", MockClock(tmp_path / "c.json", NOW))
    signal = surge()
    result = assess(signal, build_evidence(raw(probe_failed=True), signal, NOW), [],
                    services["vpn"], policy, load_settings({}), audit, "CASE-1")
    assert "Chennai" in result.hypothesis and "Chennai" in result.likely_scope


def test_repeated_recovery_checks_are_one_timeline_line(tmp_path):
    clock = MockClock(tmp_path / "c.json", NOW)
    audit = AuditLog(tmp_path / "a.jsonl", clock)
    for healthy in (False, False, False, True, True):
        audit.append("CASE-1", "sentinel", "recovery_check", {"healthy": healthy})
        clock.set(clock.now() + timedelta(minutes=5))
    state = {
        "surge": {"window_start": NOW.isoformat()}, "evidence": [], "parent": "INC800",
        "assessment": {"hypothesis": "h", "likely_scope": "s"},
        "proposal": {"duplicate_ticket_numbers": []},
    }
    lines = [x for x in draft_postmortem(state, audit.read()).splitlines() if "recovery check" in x]
    assert lines == [
        "- 01 Dec 10:15 recovery checks: unhealthy x3 (until 10:25)",
        "- 01 Dec 10:30 recovery checks: healthy x2 (until 10:35)",
    ]
