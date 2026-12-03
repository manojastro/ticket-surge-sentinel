import json
from datetime import datetime

from sentinel.audit import AuditLog, verify_chain
from sentinel.clock import IST, MockClock

START = datetime(2026, 12, 1, 10, 0, tzinfo=IST)


def make_log(tmp_path, count=3):
    clock = MockClock(tmp_path / "clock.json", START)
    log = AuditLog(tmp_path / "audit.jsonl", clock)
    for index in range(count):
        log.append("CASE-1", "sentinel", f"step-{index}", {"n": index})
    return log


def test_chain_verifies(tmp_path):
    log = make_log(tmp_path)
    assert verify_chain(log.path) == (True, None)
    assert [event.action for event in log.read("CASE-1")] == ["step-0", "step-1", "step-2"]


def test_tamper_detected(tmp_path):
    log = make_log(tmp_path)
    lines = log.path.read_text(encoding="utf-8").splitlines()
    event = json.loads(lines[1])
    event["detail"] = {"n": 99}
    lines[1] = json.dumps(event)
    log.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verify_chain(log.path) == (False, 2)


def test_deleted_line_detected(tmp_path):
    log = make_log(tmp_path)
    lines = log.path.read_text(encoding="utf-8").splitlines()
    log.path.write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")
    assert verify_chain(log.path) == (False, 2)


def test_chain_continues_after_reopen(tmp_path):
    first = make_log(tmp_path)
    second = AuditLog(first.path, MockClock(tmp_path / "clock.json"))
    second.append("CASE-2", "im-01", "decision", {})
    assert verify_chain(first.path) == (True, None)


def test_clock_survives_reopen(tmp_path):
    MockClock(tmp_path / "clock.json", START).advance(7)
    assert MockClock(tmp_path / "clock.json").now() == datetime(2026, 12, 1, 10, 7, tzinfo=IST)
