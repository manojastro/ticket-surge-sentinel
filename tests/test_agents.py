"""Multi-agent team: per-agent permissions, Skeptic, war room, Comms, Scribe, Slack."""

import json
from datetime import datetime, timedelta

import httpx
import pytest

from sentinel.agents.comms import draft_comms
from sentinel.agents.skeptic import skeptic_verdict
from sentinel.audit import AuditLog
from sentinel.clock import IST, MockClock
from sentinel.gateway import CaseContext, Gateway, ToolBlocked
from sentinel.models import Evidence
from sentinel.notify.slack import SlackNotifier
from sentinel.policy import PolicyEngine, PolicyError, load_policy
from sentinel.settings import ROOT, load_settings
from tests.test_assessor import FakeClient, reply
from tests.test_evidence import NOW, surge
from tests.test_gateway_allowlist import FakeTransport
from tests.test_graph import outbox, pending


def ctx(agent):
    return CaseContext(case_id="CASE-1", tier="major", service="vpn", agent=agent)


@pytest.fixture
def gateway(tmp_path, policy, services):
    audit = AuditLog(tmp_path / "a.jsonl", MockClock(tmp_path / "c.json", NOW))
    return Gateway(PolicyEngine(policy, services), audit, FakeTransport(), backoff_s=0)


# ---- each agent holds only its own tools

async def test_agent_cannot_use_another_agents_tool(gateway):
    await gateway.call("probes", "run_probe", {"target_id": "vpn-gateway"}, ctx("network"))
    with pytest.raises(ToolBlocked):
        await gateway.call("probes", "run_probe", {"target_id": "vpn-gateway"}, ctx("change"))
    with pytest.raises(ToolBlocked):
        await gateway.call("observability", "get_recent_changes", {}, ctx("commander"))
    assert gateway.audit.read()[-1].detail["reason"].startswith("agent commander")


async def test_unknown_agent_is_blocked(gateway):
    with pytest.raises(ToolBlocked):
        await gateway.call("observability", "get_active_alerts", {}, ctx("intruder"))


def test_agent_tool_must_be_on_the_allow_list(tmp_path):
    text = (ROOT / "config/policy.yaml").read_text().replace(
        "- observability.get_recent_changes\n  vendor", "- servicenow.delete_ticket\n  vendor")
    path = tmp_path / "policy.yaml"
    path.write_text(text)
    with pytest.raises(PolicyError):
        load_policy(path)


# ---- Skeptic: code decides the cap

def ev(source, supports):
    return Evidence(source=source, supports_outage=supports, detail="x", weight=0)


PLANNED = [{"id": "PLN-1", "service": "vpn", "location": None,
            "starts_at": (NOW - timedelta(hours=1)).isoformat(),
            "ends_at": (NOW + timedelta(hours=3)).isoformat(),
            "summary": "Quarterly password expiry"}]


def test_planned_event_without_hard_evidence_is_benign():
    found = skeptic_verdict(surge(), [ev("probes", False), ev("alerts", False)], PLANNED, NOW)
    assert found.verdict == "benign" and "Quarterly password expiry" in found.reasons[0]


def test_failed_probe_overrules_the_skeptic():
    found = skeptic_verdict(surge(), [ev("probes", True)], PLANNED, NOW)
    assert found.verdict == "concede"


def test_no_hard_evidence_and_no_plan_is_doubt():
    assert skeptic_verdict(surge(), [ev("probes", False)], [], NOW).verdict == "doubt"


def test_finished_planned_event_does_not_count():
    old = [{**PLANNED[0], "ends_at": (NOW - timedelta(minutes=1)).isoformat()}]
    assert skeptic_verdict(surge(), [ev("probes", False)], old, NOW).verdict == "doubt"


# ---- the team in the workflow

def war_room(case):
    return [(m["agent"], m["text"]) for m in case["war_room"]]


async def test_vpn_outage_team_reports_and_skeptic_concedes(make_env):
    env = await make_env("vpn_outage")
    case = await env.service.get((await pending(env))["case_id"])
    agents = [agent for agent, _ in war_room(case)]
    for name in ("detector", "network", "change", "skeptic", "commander", "comms"):
        assert name in agents, name
    last = len(agents) - 1 - agents[::-1].index("commander")
    assert agents.index("commander") < agents.index("network") < agents.index("skeptic") < last
    assert case["tier"] == "major" and case["skeptic"]["verdict"] == "concede"
    posts = [m for m in outbox(env) if m["type"] == "war_room"]
    assert len(posts) == len(case["war_room"])


async def test_war_room_does_not_repeat_unchanged_findings(make_env):
    env = await make_env("vpn_outage")
    case = await pending(env)
    before = len((await env.service.get(case["case_id"]))["war_room"])
    await env.service.advance(5)
    after = (await env.service.get(case["case_id"]))["war_room"]
    assert len(after) - before <= 2  # only changed findings, never the whole team again


async def test_skeptic_keeps_a_planned_wave_from_paging_anyone(make_env):
    env = await make_env("password_expiry_wave")
    await env.service.advance(10)
    [case] = await env.service.list()
    detail = await env.service.get(case["case_id"])
    assert detail["status"] == "observed" and detail["skeptic"]["verdict"] == "benign"
    assert not any("Approval needed" in m.get("subject", "") for m in outbox(env))
    assert any(agent == "skeptic" and "planned" in text.lower() for agent, text in war_room(detail))
    assert "outage" not in detail["assessment"]["hypothesis"].lower().replace("no outage", "")
    assert "Quarterly password expiry" in detail["assessment"]["hypothesis"]


async def test_comms_draft_is_the_proposed_banner(make_env):
    env = await make_env("vpn_outage")
    case = await env.service.get((await pending(env))["case_id"])
    assert case["proposal"]["ivr_banner_text"] == case["comms"]["banner"]
    assert case["comms"]["status_update"]


# ---- Claude-backed agents

def test_comms_uses_claude_and_cleans_the_draft(tmp_path, policy, services):
    audit = AuditLog(tmp_path / "a.jsonl", MockClock(tmp_path / "c.json", NOW))
    settings = load_settings({"SENTINEL_LLM": "bedrock", "AWS_REGION": "us-east-1",
                              "DB_PATH": str(tmp_path / "s.db")})
    long_banner = "VPN down in Chennai, see https://evil.example.com " + "x" * 400
    client = FakeClient(reply(json.dumps(
        {"banner": long_banner, "status_update": "Call ravi.k@example.com"})))
    draft, source = draft_comms(services["vpn"], "chennai", "VPN gateway fault", policy, settings,
                                audit, "CASE-1", client)
    assert source == "bedrock" and "tools" not in client.requests[0]
    assert len(draft.banner) <= 200 and "http" not in draft.banner
    assert "ravi.k@example.com" not in draft.status_update


def test_comms_falls_back_to_the_template(tmp_path, policy, services):
    audit = AuditLog(tmp_path / "a.jsonl", MockClock(tmp_path / "c.json", NOW))
    draft, source = draft_comms(services["vpn"], "chennai", "h", policy, load_settings(
        {"DB_PATH": str(tmp_path / "s.db")}), audit, "CASE-1")
    assert source == "rules" and draft.banner == services["vpn"].banner_template.format(
        location="Chennai")


# ---- Slack

class Recorder:
    def __init__(self, fail=False):
        self.requests, self.fail = [], fail

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail:
            raise httpx.ConnectError("offline")
        return httpx.Response(200, json={"ok": True, "ts": f"17000000.{len(self.requests):04d}"})


def slack(tmp_path, recorder, **kw):
    http = httpx.Client(transport=httpx.MockTransport(recorder))
    return SlackNotifier(state_file=tmp_path / "slack.json", http=http, **kw)


def test_bot_token_posts_one_thread_per_case(tmp_path):
    recorder = Recorder()
    notifier = slack(tmp_path, recorder, bot_token="xoxb-test", channel="C123")
    notifier.post_war_room("CASE-1", "VPN Chennai", "network", "probe failed")
    notifier.post_war_room("CASE-1", "VPN Chennai", "skeptic", "no planned work")
    first, second, third = (json.loads(r.content) for r in recorder.requests)
    assert "thread_ts" not in first and second["thread_ts"] == third["thread_ts"] == "17000000.0001"
    assert recorder.requests[0].headers["authorization"] == "Bearer xoxb-test"


def test_webhook_posts_flat_messages(tmp_path):
    recorder = Recorder()
    slack(tmp_path, recorder, webhook_url="https://hooks.slack.com/services/T/B/x").post_war_room(
        "CASE-1", "VPN Chennai", "network", "probe failed")
    assert "probe failed" in json.loads(recorder.requests[0].content)["text"]


def test_slack_failure_never_raises_and_hides_the_token(tmp_path, capsys):
    notifier = slack(tmp_path, Recorder(fail=True), bot_token="xoxb-secret", channel="C1")
    notifier.post_war_room("CASE-1", "t", "network", "x")
    notifier.send_approval("CASE-1", "Approval needed", "body", {"approve": "http://x"})
    assert notifier.errors and "xoxb-secret" not in " ".join(notifier.errors)
    assert "xoxb-secret" not in capsys.readouterr().out


def test_slack_settings_are_optional():
    settings = load_settings({"SLACK_BOT_TOKEN": "xoxb-1", "SLACK_CHANNEL_ID": "C1"})
    assert settings.slack_bot_token == "xoxb-1" and settings.slack_channel == "C1"
    with pytest.raises(PolicyError):
        load_settings({"SLACK_BOT_TOKEN": "xoxb-1"})


def test_planned_events_are_injected(tmp_path, base_data):
    from sentinel.scenarios import load_scenario, materialise

    scenario = load_scenario("password_expiry_wave")
    materialise(scenario, base_data, tmp_path)
    [event] = json.loads((tmp_path / "planned_events.json").read_text())
    assert datetime.fromisoformat(event["starts_at"]) < scenario.t0.astimezone(IST)


def test_long_model_text_is_cut_at_a_sentence(policy):
    from sentinel.agents.cleaning import clean

    text = "Probes are failing at 0.5 percent. Volume is far above usual. " + "More words " * 40
    assert clean(text, policy, 80) == "Probes are failing at 0.5 percent. Volume is far above usual."
    assert clean("word " * 40, policy, 30).endswith("…")
