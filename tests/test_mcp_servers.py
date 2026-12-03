from datetime import timedelta

import pytest

from sentinel.gateway import ToolError
from sentinel.scenarios import load_scenario, materialise
from sentinel.transport import McpMemoryTransport, McpStdioTransport

KEY = {"short_description": "x", "description": "y", "service": "vpn", "priority": "P1",
       "resolver_group": "network-security", "idempotency_key": "CASE-1:create"}


@pytest.fixture
def runtime(tmp_path, base_data):
    scenario = load_scenario("vpn_outage")
    materialise(scenario, base_data, tmp_path)
    return tmp_path, scenario


async def test_stdio_servers_answer_and_writes_are_idempotent(runtime):
    data_dir, _ = runtime
    transport = McpStdioTransport(data_dir)
    try:
        targets = await transport.call("probes", "list_probe_targets", {})
        assert {"target_id": "vpn-gateway", "service": "vpn"} in targets["items"]
        probe = await transport.call("probes", "run_probe", {"target_id": "vpn-gateway"})
        assert probe["status"] == "ok"
        first = await transport.call("servicenow", "create_major_incident", KEY)
        second = await transport.call("servicenow", "create_major_incident", KEY)
        assert first["number"] == second["number"]
    finally:
        await transport.close()


async def test_servers_hide_the_future(runtime):
    data_dir, scenario = runtime
    transport = McpMemoryTransport(data_dir)
    try:
        since = (scenario.t0 - timedelta(minutes=10)).isoformat()
        tickets = await transport.call("servicenow", "list_recent_tickets", {"since": since})
        assert all(t["opened_at"] <= scenario.t0.isoformat() for t in tickets["items"])
        alerts = await transport.call("observability", "get_active_alerts", {"service": "vpn"})
        assert alerts["items"] == []
        volume = await transport.call("contact_center", "get_call_volume", {"since": since})
        assert all(row["count"] >= 1 for row in volume["items"])
    finally:
        await transport.close()


async def test_probe_target_outside_catalogue_is_rejected(runtime):
    transport = McpMemoryTransport(runtime[0])
    try:
        with pytest.raises(ToolError):
            await transport.call("probes", "run_probe", {"target_id": "evil.example.com"})
    finally:
        await transport.close()
