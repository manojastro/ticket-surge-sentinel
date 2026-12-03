"""Regressions for the findings of the final review."""

import json
import sqlite3

import pytest

from sentinel.audit import AuditLog, verify_chain
from sentinel.cases import DecisionRefused
from sentinel.clock import MockClock
from sentinel.notify.approval_links import LinkError
from sentinel.settings import load_settings
from sentinel.transport import McpMemoryTransport
from tests.conftest import FailingTransport
from tests.test_evidence import NOW
from tests.test_graph import banner, decide, outbox, pending, writes


class Crash(BaseException):
    """Stands in for the process dying."""


class CrashOn:
    def __init__(self, inner, tool):
        self.inner, self.tool = inner, tool

    async def call(self, server, tool, args):
        if tool == self.tool:
            raise Crash
        return await self.inner.call(server, tool, args)

    async def close(self):
        await self.inner.close()


def once(function, error):
    """Raise on the first call only."""
    seen = []

    def wrapper(*args, **kwargs):
        if not seen:
            seen.append(True)
            raise error
        return function(*args, **kwargs)
    return wrapper


async def to_recovery_gate(env):
    case = await decide(env, await pending(env))
    await env.service.advance(65)
    return await env.service.get(case["case_id"])


def token(case, action):
    return case["links"][action]


# ---- a run that dies or errors must not strand the case or lose a decision

async def test_crash_while_executing_is_finished_after_restart(make_env):
    env = await make_env("vpn_outage")
    case = await pending(env)
    env.service.gateway.transport = CrashOn(env.service.gateway.transport, "link_tickets")
    with pytest.raises(Crash):
        await decide(env, case)
    env = await env.restart()
    case = await env.service.get(case["case_id"])
    assert case["status"] == "monitoring" and banner(env)
    [(parent, _)] = writes(env)["incidents"].items()
    assert writes(env)["links"][parent] and len(writes(env)["notes"]) == 1


async def test_crash_while_closing_is_finished_after_restart(make_env):
    env = await make_env("vpn_outage")
    case = await to_recovery_gate(env)
    env.service.gateway.transport = CrashOn(env.service.gateway.transport, "close_linked_tickets")
    with pytest.raises(Crash):
        await decide(env, case, "recovery")
    env = await env.restart()
    case = await env.service.get(case["case_id"])
    assert case["status"] == "awaiting_resolution" and writes(env)["closed"]


async def test_decision_after_a_failed_reevaluation_is_recorded(make_env):
    env = await make_env("vpn_outage")
    case = await pending(env)
    deps = env.service.nodes.d
    deps.titles_for = once(deps.titles_for, RuntimeError("transient"))
    await env.service.advance(5)
    case = await decide(env, case)
    assert case["status"] == "monitoring" and len(case["approvals"]) == 1
    assert len(writes(env)["incidents"]) == 1


async def test_error_while_opening_a_gate_heals_on_the_next_tick(make_env):
    env = await make_env("vpn_outage")
    case = await to_recovery_gate(env)
    outbox_ = env.service.notifier
    outbox_.send_email = once(outbox_.send_email, OSError("disk busy"))
    await decide(env, case, "recovery")
    await env.service.advance(5)
    case = await env.service.get(case["case_id"])
    assert case["status"] == "awaiting_resolution" and case["links"]


async def test_case_row_without_a_checkpoint_is_harmless(make_env):
    env = await make_env("vpn_outage")
    with sqlite3.connect(env.settings.db_path) as db:
        db.execute("INSERT INTO cases VALUES ('CASE-orphan', '2026-12-01')")
    db.close()
    assert await env.service.list() == []
    await env.service.advance(10)
    assert [c["status"] for c in await env.service.list()] == ["awaiting_approval"]


async def test_decision_that_cannot_be_recorded_keeps_the_link(make_env):
    env = await make_env("vpn_outage")
    case = await pending(env)
    link = token(case := await env.service.get(case["case_id"]), "approve")
    real = env.service.graph.ainvoke

    async def broken(*args, **kwargs):
        env.service.graph.ainvoke = real
        raise RuntimeError("database locked")

    env.service.graph.ainvoke = broken
    with pytest.raises(DecisionRefused):
        await env.service.decide_by_token(link, "im-01")
    await env.service.decide_by_token(link, "im-01")
    assert (await env.service.get(case["case_id"]))["status"] == "monitoring"


# ---- approvers must be told what they are approving, and failures must say what failed

async def test_recovery_request_lists_the_recovery_actions(make_env):
    env = await make_env("vpn_outage")
    case = await to_recovery_gate(env)
    message = [m for m in outbox(env) if m["type"] == "email"][-1]
    assert "Confirm recovery" in message["subject"]
    assert "linked tickets" in message["body_html"] and "Clear the IVR banner" in message["body_html"]
    assert "Create parent incident" not in message["body_html"]
    assert any("Close" in step for step in case["action_plan"])


async def test_failure_notice_says_what_failed(make_env):
    env = await make_env("vpn_outage", fail=("contact_center.set_ivr_banner",))
    await decide(env, await pending(env))
    body = [m for m in outbox(env) if "Action failed" in m.get("subject", "")][0]["body_html"]
    assert "set_ivr_banner" in body and "INC8000001" in body
    assert "Linked" in body and "IVR banner: not set" in body


async def test_later_duplicates_are_declared(make_env):
    env = await make_env("vpn_outage")
    case = await pending(env)
    await env.service.advance(15)
    case = await env.service.get(case["case_id"])
    [line] = [step for step in case["action_plan"] if step.startswith("Link ")]
    assert "as at 10:1" in line and "not included" in line


# ---- links

async def test_link_from_an_earlier_opening_of_a_gate_is_refused(make_env):
    env = await make_env("vpn_outage")
    case = await to_recovery_gate(env)
    old = token(case, "approve")
    await env.service.decide_by_token(token(case, "reject"), "im-01")
    await env.service.advance(10)
    with pytest.raises(LinkError) as caught:
        await env.service.decide_by_token(old, "im-01")
    assert caught.value.reason == "superseded" and banner(env)


async def test_sending_back_the_postmortem_voids_the_old_approve_link(make_env):
    env = await make_env("vpn_outage")
    case = await decide(env, await to_recovery_gate(env), "recovery")
    old = token(case, "approve")
    await env.service.decide_by_token(token(case, "reject"), "im-01")
    with pytest.raises(LinkError):
        await env.service.decide_by_token(old, "im-01")


def test_default_secret_is_replaced_and_kept(tmp_path):
    env = {"DB_PATH": str(tmp_path / "s.db"), "APPROVAL_SECRET": "change-me"}
    first = load_settings(env).approval_secret
    assert first != "change-me" and len(first) >= 32
    assert load_settings({"DB_PATH": env["DB_PATH"]}).approval_secret == first
    assert load_settings({**env, "APPROVAL_SECRET": "x" * 40}).approval_secret == "x" * 40


# ---- tool failures

async def test_a_broken_connection_is_replaced(tmp_path, base_data):
    from sentinel.gateway import ToolError
    from sentinel.scenarios import load_scenario, materialise

    materialise(load_scenario("vpn_outage"), base_data, tmp_path)
    transport = McpMemoryTransport(tmp_path)
    try:
        await transport.call("probes", "list_probe_targets", {})
        client = await transport._connections["probes"].client()

        async def dead(*args, **kwargs):
            raise ConnectionError("pipe closed")

        client.call_tool = dead
        with pytest.raises(ToolError):
            await transport.call("probes", "list_probe_targets", {})
        assert (await transport.call("probes", "list_probe_targets", {}))["items"]
    finally:
        await transport.close()


async def test_timers_run_when_detection_data_is_unavailable(make_env):
    env = await make_env("vpn_outage")
    case = await pending(env)
    gateway = env.service.gateway
    gateway.transport = FailingTransport(gateway.transport, ("contact_center.get_call_volume",))
    gateway.backoff_s = 0
    await env.service.advance(45)
    assert (await env.service.get(case["case_id"]))["status"] == "expired"
    assert env.service.data_error
    assert sum("data unavailable" in m.get("subject", "") for m in outbox(env)) == 1


async def test_recovery_is_not_judged_on_stale_data(make_env):
    env = await make_env("vpn_outage")
    case = await decide(env, await pending(env))
    gateway = env.service.gateway
    gateway.transport = FailingTransport(gateway.transport, ("contact_center.get_call_volume",))
    gateway.backoff_s = 0
    await env.service.advance(70)
    case = await env.service.get(case["case_id"])
    assert case["status"] == "monitoring" and case["healthy_streak"] == 0


async def test_recovery_decision_needs_no_fresh_read(make_env):
    env = await make_env("vpn_outage")
    case = await to_recovery_gate(env)
    gateway = env.service.gateway
    gateway.transport = FailingTransport(gateway.transport, ("contact_center.get_call_volume",))
    await env.service.decide_by_token(token(case, "approve"), "im-01")
    assert (await env.service.get(case["case_id"]))["status"] == "awaiting_resolution"


# ---- audit

def test_unusual_separators_do_not_break_the_audit_log(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl", MockClock(tmp_path / "c.json", NOW))
    comment = "a b c\x85d"
    log.append("CASE-1", "im-01", "approval_decision", {"comment": comment})
    log.append("CASE-1", "sentinel", "next", {})
    assert log.read()[0].detail["comment"] == comment
    assert verify_chain(log.path) == (True, None)
    reopened = AuditLog(log.path, MockClock(tmp_path / "c.json"))
    reopened.append("CASE-1", "sentinel", "after", {})
    assert verify_chain(log.path) == (True, None) and json.dumps(comment)
