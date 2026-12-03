"""Mock ServiceNow MCP server."""

from datetime import datetime
from pathlib import Path
from typing import Any

from sentinel.mcp_servers.fixtures import MCPServer, MockStore, public, serve


def build_server(data_dir: Path) -> MCPServer:
    store = MockStore(data_dir)
    server = MCPServer("servicenow", log_level="WARNING")

    @server.tool()
    def list_recent_tickets(since: str, service: str | None = None) -> dict[str, Any]:
        """Tickets opened between `since` and now."""
        start, now = datetime.fromisoformat(since), store.now()
        return {"items": [
            public(row) for row in store.rows("tickets.jsonl")
            if start <= row["_at"] <= now and (service is None or row["service"] == service)
        ]}

    @server.tool()
    def get_ticket(number: str) -> dict[str, Any]:
        """One ticket by number."""
        for row in store.rows("tickets.jsonl"):
            if row["number"] == number and row["_at"] <= store.now():
                return public(row)
        raise ValueError(f"unknown ticket {number}")

    @server.tool()
    def create_major_incident(short_description: str, description: str, service: str, priority: str,
                              resolver_group: str, idempotency_key: str) -> dict[str, Any]:
        """Create the parent incident (needs human approval at the gateway)."""
        def apply(state):
            number = f"INC8{len(state['incidents']) + 1:06d}"
            state["incidents"][number] = {
                "short_description": short_description, "description": description,
                "service": service, "priority": priority, "resolver_group": resolver_group,
                "opened_at": store.now().isoformat(),
            }
            return {"number": number}
        return store.write_once(idempotency_key, apply)

    @server.tool()
    def link_tickets(parent: str, children: list[str], idempotency_key: str) -> dict[str, Any]:
        """Link duplicate tickets to the parent."""
        def apply(state):
            state["links"][parent] = children
            return {"parent": parent, "linked": len(children)}
        return store.write_once(idempotency_key, apply)

    @server.tool()
    def add_work_note(number: str, note: str, idempotency_key: str) -> dict[str, Any]:
        """Add a work note."""
        def apply(state):
            state["notes"].append({"number": number, "note": note})
            return {"number": number, "added": True}
        return store.write_once(idempotency_key, apply)

    @server.tool()
    def close_linked_tickets(parent: str, resolution_note: str, idempotency_key: str) -> dict[str, Any]:
        """Close the tickets linked to the parent."""
        def apply(state):
            children = state["links"].get(parent, [])
            state["closed"][parent] = {"children": children, "note": resolution_note}
            return {"parent": parent, "closed": len(children)}
        return store.write_once(idempotency_key, apply)

    return server


if __name__ == "__main__":
    serve(build_server)
