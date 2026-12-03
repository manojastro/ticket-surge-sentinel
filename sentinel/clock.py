"""Clock for mock mode. The time is kept in a file so MCP server processes and restarts share it."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class MockClock:
    def __init__(self, state_file: Path, start: datetime | None = None):
        self.state_file = Path(state_file)
        if start is not None:
            self.set(start)
        elif not self.state_file.exists():
            self.set(datetime.now(IST))

    def now(self) -> datetime:
        raw = json.loads(self.state_file.read_text(encoding="utf-8"))["now"]
        return datetime.fromisoformat(raw).astimezone(IST)

    def set(self, moment: datetime) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps({"now": moment.isoformat()}), encoding="utf-8")

    def advance(self, minutes: int) -> None:
        self.set(self.now() + timedelta(minutes=minutes))
