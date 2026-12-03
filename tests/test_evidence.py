from datetime import datetime, timedelta

from sentinel.assessment.evidence import build_evidence, decide_tier, score_evidence, surge_points
from sentinel.clock import IST
from sentinel.models import SurgeSignal

NOW = datetime(2026, 12, 1, 10, 15, tzinfo=IST)


def surge(z=6.0, corroborated=True, service="vpn"):
    return SurgeSignal(
        surge_id="S", service=service, location="chennai", window_start=NOW - timedelta(minutes=5),
        window_end=NOW, observed=14, expected_mean=0.2, z_score=z,
        channels=["tickets", "ivr"] if corroborated else ["tickets"], corroborated=corroborated,
    )


def raw(probe_failed=False, change_hours=None, alert=None, vendor=False):
    return {
        "alerts": [{"service": alert, "location": None, "severity": "critical", "id": "A1"}] if alert else [],
        "probes": [{"target_id": "vpn-gateway", "status": "fail" if probe_failed else "ok"}],
        "changes": [] if change_hours is None else
            [{"id": "C1", "service": "vpn", "at": (NOW - timedelta(hours=change_hours)).isoformat()}],
        "m365_health": [{"id": "M1", "service": "vpn", "status": "serviceDegradation"}] if vendor else [],
        "endpoint_health": [{"location": "chennai", "healthy_percent": 40}],
    }


def score(policy, signal, data):
    return score_evidence(signal, build_evidence(data, signal, NOW), policy)[0]


def test_vpn_at_t5_is_major_with_change(policy):
    value = score(policy, surge(), raw(probe_failed=True, change_hours=3))
    assert (value, decide_tier(value, True, policy)) == (70, "major")


def test_vpn_without_change_is_assisted(policy):
    value = score(policy, surge(), raw(probe_failed=True))
    assert (value, decide_tier(value, True, policy)) == (60, "assisted")


def test_vendor_incident_lifts_mail_to_major(policy):
    assert score(policy, surge(), raw(probe_failed=True, vendor=True)) == 70


def test_surge_only_is_assisted(policy):
    value = score(policy, surge(), raw())
    assert (value, decide_tier(value, True, policy)) == (40, "assisted")


def test_alert_adds_twenty(policy):
    assert score(policy, surge(), raw(alert="vpn")) == 60


def test_alert_for_other_service_scores_nothing(policy):
    assert score(policy, surge(), raw(alert="sap")) == 40


def test_old_change_scores_nothing(policy):
    assert score(policy, surge(), raw(change_hours=25)) == 40


def test_uncorroborated_cannot_be_major(policy):
    assert decide_tier(75, False, policy) == "assisted"


def test_tier_boundaries(policy):
    assert (decide_tier(39, True, policy), decide_tier(40, True, policy)) == ("observe", "assisted")
    assert (decide_tier(69, True, policy), decide_tier(70, True, policy)) == ("assisted", "major")


def test_surge_points_scale_and_cap(policy):
    assert surge_points(2.5, policy) == 12
    assert surge_points(50, policy) == 25
    assert surge_points(-1, policy) == 0


def test_total_clamps_at_100(policy):
    heavy = policy.model_copy(update={
        "evidence_weights": policy.evidence_weights.model_copy(update={"active_alert": 90})
    })
    assert score(heavy, surge(), raw(probe_failed=True, change_hours=1, alert="vpn", vendor=True)) == 100


def test_missing_sources_add_nothing(policy):
    assert score(policy, surge(), {"probes": RuntimeError("down")}) == 40


def test_endpoint_health_is_informational(policy):
    items = build_evidence(raw(), surge(), NOW)
    assert [e.weight for e in items if e.source == "endpoint_health"] == [0]
