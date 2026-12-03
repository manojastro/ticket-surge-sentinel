from datetime import timedelta

from sentinel.detector.surge import detect
from sentinel.loader import load_events
from sentinel.scenarios import load_scenario, materialise


def signals_over(name, tmp_path, base_data, policy, services):
    scenario = load_scenario(name)
    materialise(scenario, base_data, tmp_path)
    tickets, calls = load_events(tmp_path)
    for minute in range(0, scenario.duration_min + 1, 5):
        now = scenario.t0 + timedelta(minutes=minute)
        yield minute, detect(tickets, calls, now, policy, services)


def test_vpn_outage_detected_by_t10(tmp_path, base_data, policy, services):
    found = dict(signals_over("vpn_outage", tmp_path, base_data, policy, services))
    assert found[0] == []
    [signal] = found[10]
    assert (signal.service, signal.location, signal.corroborated) == ("vpn", "chennai", True)
    assert signal.z_score >= 5


def test_monday_morning_has_no_signal(tmp_path, base_data, policy, services):
    found = signals_over("monday_morning_normal", tmp_path, base_data, policy, services)
    assert [(m, s) for m, s in found if s] == []
