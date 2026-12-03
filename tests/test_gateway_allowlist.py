import asyncio
from datetime import datetime

import pytest

from sentinel.audit import AuditLog
from sentinel.clock import IST, MockClock
from sentinel.gateway import CaseContext, Gateway, ToolBlocked, ToolTimeout
from sentinel.models import ApprovalRecord
from sentinel.policy import PolicyEngine

NOW = datetime(2026, 12, 1, 10, 15, tzinfo=IST)


class FakeTransport:
    def __init__(self, delay=0.0):
        self.calls, self.delay = [], delay

    async def call(self, server, tool, args):
        self.calls.append((f"{server}.{tool}", args))
        await asyncio.sleep(self.delay)
        return {"ok": True}


@pytest.fixture
def audit(tmp_path):
    return AuditLog(tmp_path / "audit.jsonl", MockClock(tmp_path / "clock.json", NOW))


def make(policy, services, audit, transport):
    return Gateway(PolicyEngine(policy, services), audit, transport, timeout_s=0.05, backoff_s=0)


def approval(gate):
    return ApprovalRecord(gate=gate, decision="approved", approver="im-01", decided_at=NOW)


def context(*gates):
    return CaseContext(case_id="CASE-1", tier="major", service="vpn", ticket_numbers={"INC1", "INC2"},
                       approvals=[approval(g) for g in gates], parent="INC800")


async def blocked(gateway, server, tool, args, ctx):
    with pytest.raises(ToolBlocked):
        await gateway.call(server, tool, args, ctx)
    assert gateway.transport.calls == []


async def test_unlisted_tool_is_blocked(policy, services, audit):
    gateway = make(policy, services, audit, FakeTransport())
    await blocked(gateway, "servicenow", "delete_ticket", {"number": "INC1"}, context("propose"))
    assert audit.read()[-1].action == "tool_blocked"


async def test_write_without_approval_is_blocked(policy, services, audit):
    gateway = make(policy, services, audit, FakeTransport())
    await blocked(gateway, "servicenow", "link_tickets",
                  {"parent": "INC800", "children": ["INC1"]}, context())


async def test_propose_approval_does_not_allow_closing(policy, services, audit):
    gateway = make(policy, services, audit, FakeTransport())
    await blocked(gateway, "servicenow", "close_linked_tickets",
                  {"parent": "INC800", "resolution_note": "done"}, context("propose"))


async def test_linking_a_foreign_ticket_is_blocked(policy, services, audit):
    gateway = make(policy, services, audit, FakeTransport())
    await blocked(gateway, "servicenow", "link_tickets",
                  {"parent": "INC800", "children": ["INC1", "INC999"]}, context("propose"))


async def test_unknown_probe_target_is_blocked(policy, services, audit):
    gateway = make(policy, services, audit, FakeTransport())
    await blocked(gateway, "probes", "run_probe", {"target_id": "http://evil.example.com"}, context())


async def test_foreign_ivr_queue_is_blocked(policy, services, audit):
    gateway = make(policy, services, audit, FakeTransport())
    await blocked(gateway, "contact_center", "set_ivr_banner",
                  {"message": "x", "queues": ["identity"]}, context("propose"))


async def test_approved_write_gets_idempotency_key(policy, services, audit):
    transport = FakeTransport()
    gateway = make(policy, services, audit, transport)
    await gateway.call("servicenow", "link_tickets",
                       {"parent": "INC800", "children": ["INC1"]}, context("propose"))
    assert transport.calls[0][1]["idempotency_key"] == "CASE-1:servicenow.link_tickets"


async def test_read_retries_twice_then_times_out(policy, services, audit):
    transport = FakeTransport(delay=1)
    with pytest.raises(ToolTimeout):
        await make(policy, services, audit, transport).call(
            "observability", "get_active_alerts", {}, context())
    assert len(transport.calls) == 3


async def test_write_is_never_retried(policy, services, audit):
    transport = FakeTransport(delay=1)
    with pytest.raises(ToolTimeout):
        await make(policy, services, audit, transport).call(
            "servicenow", "add_work_note", {"number": "INC800", "note": "x"}, context("propose"))
    assert len(transport.calls) == 1


async def test_audit_arguments_are_masked(policy, services, audit):
    await make(policy, services, audit, FakeTransport()).call(
        "servicenow", "add_work_note",
        {"number": "INC800", "note": "mail john.doe@example.com"}, context("propose"))
    assert "john.doe" not in audit.path.read_text(encoding="utf-8")
