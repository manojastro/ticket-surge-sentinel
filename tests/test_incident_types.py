"""Application and server incidents, Commander dispatch, incident types and the service board."""

import pytest

from sentinel.agents import classify
from sentinel.gateway import ToolBlocked
from tests.test_agents import ctx, gateway, war_room  # noqa: F401  (fixture)
from tests.test_api_approvals import client, settings, start  # noqa: F401  (fixtures)
from tests.test_graph import pending


def test_every_service_has_a_category(services):
    assert {s.category for s in services.values()} >= {"network", "application", "server", "saas",
                                                        "identity", "collaboration", "end_user"}
    assert services["hr_portal"].category == "application"
    assert services["file_server"].category == "server"


async def test_application_agent_cannot_read_server_health(gateway):  # noqa: F811
    await gateway.call("observability", "get_app_health", {"service": "hr_portal"}, ctx("application"))
    with pytest.raises(ToolBlocked):
        await gateway.call("observability", "get_server_health", {"service": "hr_portal"},
                           ctx("application"))


@pytest.mark.parametrize("category, fired, expected", [
    ("application", ["surge_strength", "app_errors"], "Application"),
    ("application", ["surge_strength", "server_health", "app_errors"], "Server"),
    ("saas", ["vendor_health"], "SaaS vendor"),
    ("network", ["failed_probe"], "Network"),
    ("identity", [], "Identity and access"),
])
def test_classify(category, fired, expected):
    assert classify(category, fired) == expected


async def test_application_outage_is_typed_and_investigated(make_env):
    env = await make_env("hr_portal_app_outage")
    case = await env.service.get((await pending(env))["case_id"])
    agents = [agent for agent, _ in war_room(case)]
    assert {"application", "server", "change", "network"} <= set(agents)
    assert "vendor" not in agents
    assert case["incident_type"] == "Application" and case["tier"] == "major"
    dispatch = next(text for agent, text in war_room(case) if agent == "commander")
    assert "Application" in dispatch and "Server" in dispatch
    assert any("38%" in text for agent, text in war_room(case) if agent == "application")


async def test_server_outage_is_typed(make_env):
    env = await make_env("file_server_down")
    case = await env.service.get((await pending(env))["case_id"])
    assert case["incident_type"] == "Server" and case["tier"] == "major"
    assert any("FS-HYD-02" in text for agent, text in war_room(case) if agent == "server")


async def test_vpn_is_not_sent_to_the_vendor_or_app_agents(make_env):
    env = await make_env("vpn_outage")
    case = await env.service.get((await pending(env))["case_id"])
    agents = {agent for agent, _ in war_room(case)}
    assert not agents & {"vendor", "application", "server"}
    assert case["incident_type"] == "Network"


def test_service_board_and_kpis(client):  # noqa: F811
    start(client, "file_server_down")
    data = client.get("/cases").json()
    board = {row["service"]: row for row in data["board"]}
    assert len(board) == 11 and board["file_server"]["status"] == "incident"
    assert board["file_server"]["category"] == "server" and board["printing"]["status"] == "ok"
    assert data["kpis"]["open_cases"] == 1 and data["kpis"]["awaiting_human"] == 1
    assert data["cases"][0]["incident_type"] == "Server"
