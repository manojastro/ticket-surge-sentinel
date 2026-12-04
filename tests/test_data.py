import json
import re
from datetime import timedelta

from sentinel.datagen import generate
from sentinel.scenarios import SCENARIO_NAMES, load_scenario, materialise


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_same_seed_same_bytes(tmp_path, base_data):
    generate(tmp_path, seed=42)
    for name in ("tickets.jsonl", "calls.jsonl", "changes.json"):
        assert (tmp_path / name).read_bytes() == (base_data / name).read_bytes()


def test_no_real_looking_pii(base_data):
    for path in base_data.iterdir():
        text = path.read_text(encoding="utf-8")
        assert all(domain == "example.com" for domain in re.findall(r"@([\w.-]+\.\w+)", text))


def test_all_scenarios_load():
    assert len(SCENARIO_NAMES) == 8
    for name in SCENARIO_NAMES:
        assert load_scenario(name).t0.minute % 5 == 0


def test_materialise_injects_surge_and_resets_writes(tmp_path, base_data):
    scenario = load_scenario("vpn_outage")
    (tmp_path / "writes.json").write_text('{"stale": 1}')
    materialise(scenario, base_data, tmp_path)
    first = scenario.t0.isoformat()
    last = (scenario.t0 + timedelta(minutes=5)).isoformat()
    surge = [t for t in lines(tmp_path / "tickets.jsonl")
             if t["service"] == "vpn" and t["location"] == "chennai" and first <= t["opened_at"] < last]
    assert len(surge) >= 14
    assert not (tmp_path / "writes.json").exists()
    assert json.loads((tmp_path / "clock.json").read_text())["now"] == first


def test_no_stray_change_for_non_vpn_scenarios(tmp_path, base_data):
    for name in SCENARIO_NAMES:
        scenario = load_scenario(name)
        materialise(scenario, base_data, tmp_path)
        recent = [
            c for c in json.loads((tmp_path / "changes.json").read_text())
            if c["service"] == scenario.service
            and (scenario.t0 - timedelta(hours=24)).isoformat() <= c["at"]
        ]
        with_change = ("vpn_outage", "prompt_injection_ticket", "hr_portal_app_outage")
        assert bool(recent) == (name in with_change), name
