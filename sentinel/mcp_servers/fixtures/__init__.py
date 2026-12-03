"""Mock data access shared by the servers. Nothing later than the mock clock is visible."""

import json
import os
from datetime import datetime
from pathlib import Path

from mcp.server import MCPServer

from sentinel.loader import data_files


class MockStore:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self._cache: dict[Path, tuple[int, list[dict]]] = {}

    def now(self) -> datetime:
        return datetime.fromisoformat(self.json("clock.json")["now"])

    def json(self, name: str, default=None):
        path = self.data_dir / name
        if not path.exists():
            if default is None:
                raise FileNotFoundError(f"mock data missing: {name}")
            return default
        return json.loads(path.read_text(encoding="utf-8"))

    def save(self, name: str, value) -> None:
        (self.data_dir / name).write_text(json.dumps(value, indent=1), encoding="utf-8")

    def rows(self, name: str) -> list[dict]:
        """Rows of a JSONL file (baseline plus overlay), each with a parsed '_at' time."""
        merged: list[dict] = []
        for path in data_files(self.data_dir, name):
            stamp = path.stat().st_mtime_ns
            if self._cache.get(path, (None,))[0] != stamp:
                with path.open(encoding="utf-8") as handle:
                    parsed = [json.loads(line) for line in handle if line.strip()]
                for row in parsed:
                    row["_at"] = datetime.fromisoformat(row.get("opened_at") or row["started_at"])
                self._cache[path] = (stamp, parsed)
            merged += self._cache[path][1]
        return merged

    def active(self, name: str, service: str | None = None) -> list[dict]:
        now = self.now()
        return [
            item for item in self.json(name, [])
            if datetime.fromisoformat(item["started_at"]) <= now
            and (not item.get("ended_at") or datetime.fromisoformat(item["ended_at"]) > now)
            and (service is None or item.get("service") == service)
        ]

    def write_once(self, key: str, action) -> dict:
        """Apply a write only the first time its idempotency key is seen."""
        state = self.json("writes.json", {"keys": {}, "incidents": {}, "links": {},
                                          "notes": [], "closed": {}})
        if key not in state["keys"]:
            state["keys"][key] = action(state)
            self.save("writes.json", state)
        return state["keys"][key]


def public(row: dict) -> dict:
    return {key: value for key, value in row.items() if not key.startswith("_")}


def serve(build_server) -> None:
    build_server(Path(os.environ["SENTINEL_DATA_DIR"])).run("stdio")


__all__ = ["MCPServer", "MockStore", "public", "serve"]
