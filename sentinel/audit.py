"""Append-only, hash-chained audit log (JSONL). `python -m sentinel.audit` verifies it."""

import hashlib
import json
import sys
import threading
from pathlib import Path
from typing import Any

from sentinel.models import AuditEvent

GENESIS = "0" * 64


def _digest(record: dict) -> str:
    body = {key: value for key, value in record.items() if key != "hash"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_chain(path: Path) -> tuple[bool, int | None]:
    """Return (True, None), or (False, first bad line number, 1-based)."""
    previous = GENESIS
    path = Path(path)
    if not path.exists():
        return True, None
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        try:
            record = json.loads(line)
            if record["prev_hash"] != previous or record["hash"] != _digest(record):
                return False, number
        except (ValueError, KeyError, TypeError):
            return False, number
        previous = record["hash"]
    return True, None


class AuditLog:
    def __init__(self, path: Path, clock):
        self.path = Path(path)
        self.clock = clock
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = self.path.read_text(encoding="utf-8").splitlines() if self.path.exists() else []
        self._last = json.loads(lines[-1])["hash"] if lines else GENESIS

    def append(self, case_id: str, actor: str, action: str, detail: dict[str, Any]) -> AuditEvent:
        with self._lock:
            record = {
                "ts": self.clock.now().isoformat(),
                "case_id": case_id,
                "actor": actor,
                "action": action,
                "detail": json.loads(json.dumps(detail, default=str)),
                "prev_hash": self._last,
            }
            record["hash"] = _digest(record)
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._last = record["hash"]
        return AuditEvent.model_validate(record)

    def read(self, case_id: str | None = None) -> list[AuditEvent]:
        if not self.path.exists():
            return []
        events = [
            AuditEvent.model_validate_json(line)
            for line in self.path.read_text(encoding="utf-8").splitlines()
        ]
        return [event for event in events if case_id is None or event.case_id == case_id]


def main() -> int:
    from sentinel.settings import load_settings

    path = Path(sys.argv[1]) if len(sys.argv) > 1 else load_settings().audit_path
    ok, bad_line = verify_chain(path)
    count = len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0
    print(f"OK: {count} events, chain intact ({path})" if ok else f"BROKEN at line {bad_line} ({path})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
