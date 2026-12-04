import asyncio
import json

import pytest

from sentinel.audit import verify_chain
from sentinel.cases import DecisionRefused

WRITE_FILE = "writes.json"


def writes(env):
    path = env.data_dir / WRITE_FILE
    return json.loads(path.read_text()) if path.exists() else {"incidents": {}, "notes": []}


def banner(env):
    path = env.data_dir / "banner.json"
    return json.loads(path.read_text()) if path.exists() else {}


def outbox(env):
    return [json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(env.settings.outbox_dir.glob("msg-*.json"))]


def write_calls(env):
    return [e for e in env.service.audit.read() if e.action == "tool_call" and e.detail["write"]]


async def pending(env, minutes=10):
    await env.service.advance(minutes)
    [case] = await env.service.list()
    assert case["status"] == "awaiting_approval"
    return case


async def decide(env, case, gate="propose", decision="approved", approver="im-01"):
    current = await env.service.get(case["case_id"])
    await env.service.decide(case["case_id"], gate, decision, approver, current["escalation_level"])
    return await env.service.get(case["case_id"])


async def test_happy_path(make_env):
    env = await make_env("vpn_outage")
    case = await pending(env)
    assert case["tier"] == "major"
    assert write_calls(env) == [] and writes(env)["incidents"] == {}

    case = await decide(env, case)
    assert case["status"] == "monitoring"
    state = writes(env)
    [(parent, incident)] = state["incidents"].items()
    assert incident["priority"] == "P1" and len(state["links"][parent]) > 5
    assert len(state["notes"]) == 1 and banner(env)
    sent = outbox(env)
    assert any(m.get("to") == "netsec@example.com" for m in sent)
    assert any(m.get("channel") == "#netsec-incidents" for m in sent)

    await env.service.advance(65)
    case = await env.service.get(case["case_id"])
    assert case["status"] == "awaiting_recovery"
    case = await decide(env, case, "recovery")
    assert case["status"] == "awaiting_resolution" and banner(env) == {}
    assert parent in writes(env)["closed"] and len(writes(env)["notes"]) == 2
    assert case["postmortem_draft"].startswith("DRAFT")

    case = await decide(env, case, "resolve")
    assert case["status"] == "resolved"
    assert verify_chain(env.settings.audit_path) == (True, None)


async def test_rejection_executes_no_writes(make_env):
    env = await make_env("vpn_outage")
    case = await decide(env, await pending(env), decision="rejected")
    assert case["status"] == "rejected"
    await env.service.advance(10)
    assert len(await env.service.list()) == 1
    assert write_calls(env) == []


async def test_unanswered_gate_reminds_once_then_expires(make_env):
    env = await make_env("vpn_outage")
    case = await pending(env)
    await env.service.advance(45)
    case = await env.service.get(case["case_id"])
    assert case["status"] == "expired"
    subjects = [m.get("subject", "") for m in outbox(env)]
    assert any("Expired" in s for s in subjects)
    level = case["escalation_level"]
    assert sum("Reminder" in s for s in subjects) <= level + 1
    assert write_calls(env) == []


async def test_sending_back_the_postmortem_keeps_an_approve_link(make_env):
    env = await make_env("vpn_outage")
    case = await decide(env, await pending(env))
    await env.service.advance(65)
    case = await decide(env, case, "recovery")
    case = await decide(env, case, "resolve", "rejected")
    assert case["status"] == "awaiting_resolution" and "approve" in case["links"]
    assert (await decide(env, case, "resolve"))["status"] == "resolved"


async def test_unlisted_approver_is_refused(make_env):
    env = await make_env("vpn_outage")
    case = await pending(env)
    with pytest.raises(DecisionRefused):
        await decide(env, case, approver="stranger")


async def test_unhealthy_checks_keep_waiting(make_env):
    env = await make_env("vpn_outage")
    case = await decide(env, await pending(env))
    await env.service.advance(20)
    case = await env.service.get(case["case_id"])
    assert case["status"] == "monitoring" and case["healthy_streak"] == 0


async def test_not_recovered_resets_the_streak(make_env):
    env = await make_env("vpn_outage")
    case = await decide(env, await pending(env))
    await env.service.advance(65)
    case = await decide(env, case, "recovery", "rejected")
    assert case["status"] == "monitoring" and case["healthy_streak"] == 0


async def test_mail_outage_escalates_to_major(make_env):
    env = await make_env("m365_mail_outage")
    case = await pending(env, 5)
    assert (case["tier"], case["escalation_level"]) == ("assisted", 0)
    await env.service.advance(5)
    case = await env.service.get(case["case_id"])
    assert (case["tier"], case["escalation_level"]) == ("major", 1)
    with pytest.raises(DecisionRefused):
        await env.service.decide(case["case_id"], "propose", "approved", "im-01", 0)


async def test_assisted_approval_sets_no_banner(make_env):
    env = await make_env("localised_network_blip")  # the password wave is now stopped by the Skeptic
    case = await pending(env)
    assert case["tier"] == "assisted"
    await decide(env, case, approver="sdl-01")
    [incident] = writes(env)["incidents"].values()
    assert incident["priority"] == "P3" and banner(env) == {}


async def test_case_resumes_after_restart(make_env):
    env = await make_env("vpn_outage")
    case = await pending(env)
    env = await env.restart()
    case = await decide(env, case)
    assert case["status"] == "monitoring"
    await env.service.advance(65)
    assert (await env.service.get(case["case_id"]))["status"] == "awaiting_recovery"


async def test_replaying_execution_creates_nothing_twice(make_env):
    env = await make_env("vpn_outage")
    case = await decide(env, await pending(env))
    sent = len(outbox(env))
    state = await env.service.state(case["case_id"])
    await env.service.nodes.execute_actions(state)
    assert len(writes(env)["incidents"]) == 1 and len(writes(env)["notes"]) == 1
    assert len(outbox(env)) == sent


async def test_competing_decisions_first_one_wins(make_env):
    env = await make_env("vpn_outage")
    case = await pending(env)
    level = case["escalation_level"]
    results = await asyncio.gather(
        env.service.decide(case["case_id"], "propose", "approved", "im-01", level),
        env.service.decide(case["case_id"], "propose", "rejected", "sdl-01", level),
        return_exceptions=True)
    assert [isinstance(r, DecisionRefused) for r in results] == [False, True]
    assert len(writes(env)["incidents"]) == 1


async def test_failed_server_never_raises_the_score(make_env):
    env = await make_env("vpn_outage", fail=("observability.",))
    case = await pending(env)
    detail = await env.service.get(case["case_id"])
    assert detail["assessment"]["evidence_score"] == 60 and detail["tier"] == "assisted"
    assert any("observability" in error for error in detail["errors"])


async def test_failed_write_stops_and_notifies(make_env):
    env = await make_env("vpn_outage", fail=("servicenow.link_tickets",))
    case = await decide(env, await pending(env))
    assert case["status"] == "failed" and banner(env) == {}
    assert len(writes(env)["incidents"]) == 1
    assert any("Action failed" in m.get("subject", "") for m in outbox(env))
    await env.service.advance(10)
    assert len(writes(env)["incidents"]) == 1
