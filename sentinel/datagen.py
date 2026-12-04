"""Synthetic ticket, call and monitoring history with weekly seasonality. No real data."""

import json
import math
import random
from datetime import datetime, timedelta
from pathlib import Path

from sentinel.clock import IST
from sentinel.policy import load_services
from sentinel.settings import ROOT

HISTORY_START = datetime(2026, 10, 19, tzinfo=IST)
HISTORY_END = datetime(2026, 12, 4, tzinfo=IST)
LOCATIONS = {"chennai": 1.0, "bengaluru": 0.6, "pune": 0.4, "hyderabad": 0.4}
# expected tickets per 5-minute bucket for the largest site in business hours
RATES = {"vpn": 0.2, "m365_mail": 0.15, "password_reset": 1.5, "network": 0.12,
         "teams_voice": 0.1, "sap": 0.12, "wifi": 0.1, "printing": 0.08,
         "hr_portal": 0.1, "file_server": 0.1, "citrix": 0.12}
CALL_FACTOR = 0.7
MONDAY_MORNING = {"password_reset": 4.0, "vpn": 2.0}

DESCRIPTIONS = {
    "vpn": ["VPN not connecting", "VPN keeps disconnecting", "Cannot connect to VPN from home",
            "VPN client stuck on connecting", "VPN authentication failed"],
    "m365_mail": ["Outlook not receiving email", "Cannot send email", "Outlook keeps asking for password",
                  "Shared mailbox not opening", "Email delayed"],
    "password_reset": ["Password expired", "Need password reset", "Account locked after wrong password",
                       "Unable to sign in after password change"],
    "network": ["Network very slow", "No network at desk", "LAN port not working"],
    "teams_voice": ["Teams call dropping", "No audio in Teams meeting", "Cannot make Teams call"],
    "sap": ["SAP logon error", "SAP transaction very slow", "SAP session keeps closing"],
    "wifi": ["Wi-Fi not connecting", "Wi-Fi keeps dropping in meeting room", "Cannot join office Wi-Fi"],
    "printing": ["Printer out of toner", "Print job stuck in queue", "Printer not found"],
    "hr_portal": ["HR Portal login error", "HR Portal shows error 500", "Cannot apply leave in HR Portal",
                  "HR Portal page not loading"],
    "file_server": ["Shared drive not accessible", "Cannot open files on S drive",
                    "Mapped drive disconnected", "Access denied on shared folder"],
    "citrix": ["Citrix desktop not launching", "Citrix session freezing", "Cannot log in to Citrix"],
}
SUFFIXES = ["", " since morning", " today", " please help", " again", " on my laptop", " urgent"]


def season(moment: datetime, service: str) -> float:
    """Traffic multiplier for a point in time."""
    hour = moment.hour + moment.minute / 60
    if moment.weekday() >= 5:
        factor = 0.15
    elif 9 <= hour < 18:
        factor = 1.0
    elif 8 <= hour < 9 or 18 <= hour < 20:
        factor = 0.5
    else:
        factor = 0.05
    if moment.weekday() == 0 and 8 <= hour < 11:
        factor *= MONDAY_MORNING.get(service, 1.5)
    if moment.day >= 28:
        factor *= 1.2
    return factor


def poisson(rng: random.Random, mean: float) -> int:
    limit, count, product = math.exp(-mean), 0, 1.0
    while True:
        product *= rng.random()
        if product <= limit:
            return count
        count += 1


def description(rng: random.Random, service: str) -> str:
    return rng.choice(DESCRIPTIONS[service]) + rng.choice(SUFFIXES)


def _write_lines(path: Path, rows: list[dict]) -> None:
    text = "".join(json.dumps(row) + "\n" for row in rows)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=1), encoding="utf-8", newline="\n")


def generate(out_dir: Path, seed: int = 42) -> None:
    rng = random.Random(seed)
    services = load_services(ROOT / "config/services.yaml")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tickets, calls = [], []
    moment = HISTORY_START
    while moment < HISTORY_END:
        for key, rate in RATES.items():
            factor = season(moment, key)
            service = services[key]
            for location, weight in LOCATIONS.items():
                for _ in range(poisson(rng, rate * weight * factor)):
                    opened = moment + timedelta(seconds=rng.randrange(300))
                    tickets.append({
                        "number": f"INC{len(tickets) + 1:07d}", "opened_at": opened.isoformat(),
                        "service": key, "category": key, "location": location,
                        "short_description": description(rng, key), "state": "new",
                    })
                for _ in range(poisson(rng, rate * weight * factor * CALL_FACTOR)):
                    started = moment + timedelta(seconds=rng.randrange(300))
                    calls.append({
                        "call_id": f"CALL-{len(calls) + 1:07d}", "started_at": started.isoformat(),
                        "intent": service.ivr_intents[0], "queue": service.ivr_queues[0],
                        "location": location,
                    })
        moment += timedelta(minutes=5)
    _write_lines(out_dir / "tickets.jsonl", tickets)
    _write_lines(out_dir / "calls.jsonl", calls)

    old = HISTORY_START + timedelta(days=10)
    _write_json(out_dir / "alerts.json", [{
        "id": "ALR-0001", "service": "network", "location": "pune", "severity": "warning",
        "started_at": old.isoformat(), "ended_at": (old + timedelta(hours=1)).isoformat(),
        "summary": "Switch interface errors",
    }])
    _write_json(out_dir / "changes.json", [
        {"id": f"CHG-{index:04d}", "service": key, "location": None,
         "at": (HISTORY_START + timedelta(days=3 + index * 3, hours=22)).isoformat(),  # all before 25 Nov
         "summary": "Routine maintenance"}
        for index, key in enumerate(RATES, start=1)
    ])
    _write_json(out_dir / "vendor_health.json", [])
    _write_json(out_dir / "endpoint_health.json",
                [{"location": name, "healthy_percent": 98} for name in LOCATIONS])
    _write_json(out_dir / "probes.json", {})
