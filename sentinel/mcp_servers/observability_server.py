"""Mock monitoring and change MCP server (read only)."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sentinel.mcp_servers.fixtures import MCPServer, MockStore, serve


def build_server(data_dir: Path) -> MCPServer:
    store = MockStore(data_dir)
    server = MCPServer("observability", log_level="WARNING")

    @server.tool()
    def get_app_health(service: str) -> dict[str, Any]:
        """Application performance problems active now (error rate, latency)."""
        return {"items": store.active("app_health.json", service)}

    @server.tool()
    def get_server_health(service: str) -> dict[str, Any]:
        """Server and host problems active now for the hosts behind a service."""
        return {"items": store.active("server_health.json", service)}

    @server.tool()
    def get_planned_events(service: str | None = None) -> dict[str, Any]:
        """Planned work and known events (maintenance, password expiry batches) active now."""
        now = store.now()
        return {"items": [
            e for e in store.json("planned_events.json", [])
            if datetime.fromisoformat(e["starts_at"]) <= now < datetime.fromisoformat(e["ends_at"])
            and (service is None or e["service"] == service)
        ]}

    @server.tool()
    def get_active_alerts(service: str | None = None) -> dict[str, Any]:
        """Alerts active now."""
        return {"items": store.active("alerts.json", service)}

    @server.tool()
    def get_recent_changes(service: str | None = None, hours: int = 24) -> dict[str, Any]:
        """Changes made in the last `hours` hours."""
        now = store.now()
        return {"items": [
            c for c in store.json("changes.json", [])
            if now - timedelta(hours=hours) <= datetime.fromisoformat(c["at"]) <= now
            and (service is None or c["service"] == service)
        ]}

    @server.tool()
    def get_m365_service_health() -> dict[str, Any]:
        """Vendor service health incidents active now."""
        return {"items": store.active("vendor_health.json")}

    @server.tool()
    def get_endpoint_health(location: str | None = None) -> dict[str, Any]:
        """Aggregate endpoint health."""
        return {"items": [
            e for e in store.json("endpoint_health.json", [])
            if location is None or e["location"] == location
        ]}

    return server


if __name__ == "__main__":
    serve(build_server)
