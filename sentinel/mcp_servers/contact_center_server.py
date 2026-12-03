"""Mock contact centre (IVR) MCP server."""

from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sentinel.mcp_servers.fixtures import MCPServer, MockStore, serve

BUCKET = 300


def build_server(data_dir: Path) -> MCPServer:
    store = MockStore(data_dir)
    server = MCPServer("contact_center", log_level="WARNING")

    def between(start: datetime) -> list[dict]:
        now = store.now()
        return [row for row in store.rows("calls.jsonl") if start <= row["_at"] <= now]

    @server.tool()
    def get_call_volume(since: str, intent: str | None = None,
                        queue: str | None = None) -> dict[str, Any]:
        """Call counts in 5-minute buckets."""
        counts: Counter = Counter()
        for row in between(datetime.fromisoformat(since)):
            if (intent is None or row["intent"] == intent) and (queue is None or row["queue"] == queue):
                start = datetime.fromtimestamp(
                    int(row["_at"].timestamp()) // BUCKET * BUCKET, row["_at"].tzinfo)
                counts[(start.isoformat(), row["intent"], row["queue"], row["location"])] += 1
        return {"items": [
            {"bucket_start": b, "intent": i, "queue": q, "location": loc, "count": n}
            for (b, i, q, loc), n in sorted(counts.items(), key=lambda kv: str(kv[0]))
        ]}

    @server.tool()
    def get_top_intents(window_minutes: int) -> dict[str, Any]:
        """Most frequent IVR intents in the recent window."""
        counts = Counter(r["intent"] for r in between(store.now() - timedelta(minutes=window_minutes)))
        return {"items": [{"intent": i, "count": n} for i, n in counts.most_common(10)]}

    @server.tool()
    def set_ivr_banner(message: str, queues: list[str], idempotency_key: str) -> dict[str, Any]:
        """Activate an outage message."""
        def apply(state):
            banners = store.json("banner.json", {})
            store.save("banner.json", {**banners, **{queue: message for queue in queues}})
            return {"queues": queues, "active": True}
        return store.write_once(idempotency_key, apply)

    @server.tool()
    def clear_ivr_banner(queues: list[str], idempotency_key: str) -> dict[str, Any]:
        """Remove the outage message."""
        def apply(state):
            banners = store.json("banner.json", {})
            store.save("banner.json", {q: m for q, m in banners.items() if q not in queues})
            return {"queues": queues, "active": False}
        return store.write_once(idempotency_key, apply)

    return server


if __name__ == "__main__":
    serve(build_server)
