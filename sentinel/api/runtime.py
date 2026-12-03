"""The running case service and the loaded demo scenario."""

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path

from sentinel.cases import CaseService
from sentinel.datagen import generate
from sentinel.scenarios import load_scenario, materialise
from sentinel.settings import Settings

LABEL = "Replay of a synthetic outage. The declaration time is scripted, not measured."


class Runtime:
    def __init__(self, settings: Settings, transport_factory, base_dir: Path | None = None):
        self.settings = settings
        self.transport_factory = transport_factory
        self.base_dir = Path(base_dir) if base_dir else settings.data_dir.parent / "base"
        self.service: CaseService | None = None
        self.scenario = None
        self.lock = asyncio.Lock()

    @property
    def _marker(self) -> Path:
        return self.settings.data_dir / "scenario.json"

    async def start(self) -> None:
        if not (self.base_dir / "tickets.jsonl").exists():
            await asyncio.to_thread(generate, self.base_dir)
        if self._marker.exists():
            name = json.loads(self._marker.read_text(encoding="utf-8"))["name"]
            self.scenario = load_scenario(name)
            await self._open()

    async def stop(self) -> None:
        if self.service:
            await self.service.close()
            self.service = None

    async def load(self, name: str) -> None:
        """Start a scenario from scratch. Earlier audit, cases and messages are kept aside."""
        scenario = load_scenario(name)
        await self.stop()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        for path in (self.settings.audit_path, self.settings.db_path, self.settings.outbox_dir):
            if path.exists():
                path.rename(path.with_name(f"{path.stem}-{stamp}{path.suffix}"))
        materialise(scenario, self.base_dir, self.settings.data_dir)
        self._marker.write_text(json.dumps({"name": name}), encoding="utf-8")
        self.scenario = scenario
        await self._open()
        self.service.audit.append("SYSTEM", "sentinel", "scenario_loaded",
                                  {"name": name, "data": "synthetic"})
        await self.service.tick()

    async def _open(self) -> None:
        self.service = await CaseService.create(
            self.settings, self.transport_factory(self.settings.data_dir))

    async def lead_time(self) -> list[dict]:
        scenario, service = self.scenario, self.service
        if not service or not scenario or scenario.actual_mi_at_min is None:
            return []
        declared = scenario.t0 + timedelta(minutes=scenario.actual_mi_at_min)
        proposals = [
            e.ts for e in service.audit.read()
            if e.action == "proposal" and e.detail["tier"] == "major"
        ]
        proposed = min(proposals) if proposals else None
        return [{
            "scenario": scenario.name,
            "declared_at": declared.isoformat(),
            "proposed_at": proposed.isoformat() if proposed else None,
            "lead_time_min": int((declared - proposed).total_seconds() // 60) if proposed else None,
            "label": LABEL,
        }]
