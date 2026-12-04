"""Scenario files: an injected incident on top of the synthetic baseline."""

import json
import random
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

from sentinel.datagen import CALL_FACTOR, description
from sentinel.policy import load_services
from sentinel.settings import ROOT

SCENARIO_DIR = ROOT / "data" / "scenarios"
SCENARIO_NAMES = (
    "vpn_outage", "m365_mail_outage", "monday_morning_normal", "password_expiry_wave",
    "localised_network_blip", "prompt_injection_ticket", "hr_portal_app_outage", "file_server_down",
)
RUNTIME_FILES = ("writes.json", "banner.json", "clock.json", "slack_threads.json")


class Signal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    at_min: int
    summary: str


class ProbeFailure(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: str
    fail_from_min: int


class AppIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    at_min: int
    summary: str
    error_rate_pct: float
    p95_ms: int


class ServerIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    at_min: int
    host: str
    summary: str


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_min: int
    until_min: int
    summary: str


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    title: str
    t0: datetime
    service: str
    location: str
    tickets_per_bucket: int = 0
    calls_per_bucket: int = 0
    texts: list[str] = []
    alerts: list[Signal] = []
    probes: list[ProbeFailure] = []
    changes: list[Signal] = []
    vendor_health: list[Signal] = []
    planned_events: list[Window] = []
    app_issues: list[AppIssue] = []
    server_issues: list[ServerIssue] = []
    actual_mi_at_min: int | None = None
    expected_tiers: list[str] = []
    recover_at_min: int | None = None
    duration_min: int = 90


def load_scenario(name: str) -> Scenario:
    if name not in SCENARIO_NAMES:
        raise KeyError(f"unknown scenario {name!r}")
    data = yaml.safe_load((SCENARIO_DIR / f"{name}.yaml").read_text(encoding="utf-8"))
    return Scenario.model_validate(data)


def _write_lines(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.writelines(json.dumps(row) + "\n" for row in rows)


def _extend_json(path: Path, rows: list[dict]) -> None:
    existing = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(existing + rows, indent=1), encoding="utf-8", newline="\n")


def materialise(scenario: Scenario, base_dir: Path, runtime_dir: Path) -> None:
    """Write the scenario overlay into runtime_dir and reset the clock to T0.

    The large baseline ticket and call files are not copied: source.json points at them.
    """
    runtime_dir = Path(runtime_dir)
    runtime_dir.mkdir(parents=True, exist_ok=True)
    for source in Path(base_dir).iterdir():
        if source.suffix == ".json":
            shutil.copyfile(source, runtime_dir / source.name)
    for name in RUNTIME_FILES:
        (runtime_dir / name).unlink(missing_ok=True)
    (runtime_dir / "source.json").write_text(
        json.dumps({"base": str(Path(base_dir).resolve())}), encoding="utf-8"
    )

    rng = random.Random(scenario.name)
    service = load_services(ROOT / "config/services.yaml")[scenario.service]
    at = lambda minutes: scenario.t0 + timedelta(minutes=minutes)  # noqa: E731
    surge_until = scenario.recover_at_min or scenario.duration_min
    tickets, calls = [], []
    for start in range(0, surge_until, 5):
        for index in range(scenario.tickets_per_bucket):
            if scenario.texts and index % 3 == 0:
                text = scenario.texts[(start // 5 + index // 3) % len(scenario.texts)]
            else:
                text = description(rng, scenario.service)
            opened = at(start) + timedelta(seconds=rng.randrange(300))
            tickets.append({
                "number": f"INC9{len(tickets):06d}", "opened_at": opened.isoformat(),
                "service": scenario.service, "category": scenario.service,
                "location": scenario.location, "short_description": text, "state": "new",
            })
        for _ in range(scenario.calls_per_bucket):
            started = at(start) + timedelta(seconds=rng.randrange(300))
            calls.append({
                "call_id": f"CALL-9{len(calls):06d}", "started_at": started.isoformat(),
                "intent": service.ivr_intents[0], "queue": service.ivr_queues[0],
                "location": scenario.location,
            })
    _write_lines(runtime_dir / "tickets.jsonl", tickets)
    _write_lines(runtime_dir / "calls.jsonl", calls)

    recovered = at(scenario.recover_at_min).isoformat() if scenario.recover_at_min else None
    _extend_json(runtime_dir / "alerts.json", [
        {"id": f"ALR-9{i:03d}", "service": scenario.service, "location": scenario.location,
         "severity": "critical", "started_at": at(s.at_min).isoformat(), "ended_at": recovered,
         "summary": s.summary}
        for i, s in enumerate(scenario.alerts)
    ])
    _extend_json(runtime_dir / "changes.json", [
        {"id": f"CHG-9{i:03d}", "service": scenario.service, "location": None,
         "at": at(s.at_min).isoformat(), "summary": s.summary}
        for i, s in enumerate(scenario.changes)
    ])
    _extend_json(runtime_dir / "vendor_health.json", [
        {"id": f"MS-9{i:03d}", "service": scenario.service, "status": "serviceDegradation",
         "started_at": at(s.at_min).isoformat(), "ended_at": recovered, "summary": s.summary}
        for i, s in enumerate(scenario.vendor_health)
    ])
    failures = {
        p.target: [{"from": at(p.fail_from_min).isoformat(), "to": recovered}] for p in scenario.probes
    }
    (runtime_dir / "probes.json").write_text(json.dumps(failures), encoding="utf-8")
    (runtime_dir / "app_health.json").write_text(json.dumps([
        {"id": f"APM-9{i:03d}", "service": scenario.service, "started_at": at(a.at_min).isoformat(),
         "ended_at": recovered, "error_rate_pct": a.error_rate_pct, "p95_ms": a.p95_ms,
         "summary": a.summary}
        for i, a in enumerate(scenario.app_issues)
    ], indent=1), encoding="utf-8")
    (runtime_dir / "server_health.json").write_text(json.dumps([
        {"id": f"SRV-9{i:03d}", "service": scenario.service, "host": s.host,
         "started_at": at(s.at_min).isoformat(), "ended_at": recovered, "summary": s.summary}
        for i, s in enumerate(scenario.server_issues)
    ], indent=1), encoding="utf-8")
    (runtime_dir / "planned_events.json").write_text(json.dumps([
        {"id": f"PLN-9{i:03d}", "service": scenario.service, "location": None,
         "starts_at": at(w.from_min).isoformat(), "ends_at": at(w.until_min).isoformat(),
         "summary": w.summary}
        for i, w in enumerate(scenario.planned_events)
    ], indent=1), encoding="utf-8")
    (runtime_dir / "clock.json").write_text(
        json.dumps({"now": scenario.t0.isoformat()}), encoding="utf-8"
    )


__all__ = ["CALL_FACTOR", "SCENARIO_NAMES", "Scenario", "load_scenario", "materialise"]
