"""Mock synthetic probe MCP server. Targets are fixed in config/services.yaml."""

from datetime import datetime
from pathlib import Path
from typing import Any

from sentinel.mcp_servers.fixtures import MCPServer, MockStore, serve
from sentinel.policy import load_services
from sentinel.settings import ROOT


def build_server(data_dir: Path) -> MCPServer:
    store = MockStore(data_dir)
    server = MCPServer("probes", log_level="WARNING")
    targets = {
        target: key
        for key, service in load_services(ROOT / "config/services.yaml").items()
        for target in service.probe_targets
    }

    @server.tool()
    def list_probe_targets() -> dict[str, Any]:
        """Probe target IDs."""
        return {"items": [{"target_id": t, "service": s} for t, s in targets.items()]}

    @server.tool()
    def run_probe(target_id: str) -> dict[str, Any]:
        """Run the scripted probe for a catalogued target."""
        if target_id not in targets:
            raise ValueError("unknown probe target")
        now = store.now()
        failing = any(
            datetime.fromisoformat(w["from"]) <= now
            and (not w["to"] or now < datetime.fromisoformat(w["to"]))
            for w in store.json("probes.json", {}).get(target_id, [])
        )
        return {"target_id": target_id, "status": "fail" if failing else "ok",
                "latency_ms": 5000 if failing else 42, "timestamp": now.isoformat()}

    return server


if __name__ == "__main__":
    serve(build_server)
