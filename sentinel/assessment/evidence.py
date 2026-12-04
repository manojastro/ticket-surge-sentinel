"""Evidence score (0-100) and tier decision. Code decides, never the LLM."""

from datetime import datetime, timedelta
from typing import Any

from sentinel.models import Evidence, SurgeSignal
from sentinel.policy import Policy

WEIGHT_NAMES = {
    "alerts": "active_alert",
    "probes": "failed_probe",
    "changes": "recent_change",
    "m365_health": "vendor_health",
    "app_health": "app_errors",
    "server_health": "server_health",
}


def _items(raw: dict[str, Any], key: str) -> list[dict] | None:
    value = raw.get(key)
    return value if isinstance(value, list) else None


def build_evidence(raw: dict[str, Any], surge: SurgeSignal, now: datetime) -> list[Evidence]:
    """Short structured findings. A missing or failed source never supports an outage."""
    found: list[Evidence] = []

    def add(source: str, supports: bool, detail: str) -> None:
        found.append(Evidence(source=source, supports_outage=supports, detail=detail, weight=0))

    def unavailable(source: str) -> None:
        add(source, False, "source unavailable")

    if (alerts := _items(raw, "alerts")) is None:
        unavailable("alerts")
    else:
        matching = [
            a for a in alerts
            if a.get("service") == surge.service and a.get("location") in (None, surge.location)
        ]
        ids = ", ".join(str(a.get("id")) for a in matching)
        add("alerts", bool(matching), f"active alerts: {ids}" if matching else "no active alert")

    if (probes := _items(raw, "probes")) is None:
        unavailable("probes")
    else:
        failed = [p["target_id"] for p in probes if p.get("status") == "fail"]
        detail = f"failed probes: {', '.join(failed)}" if failed else f"{len(probes)} probe(s) passed"
        add("probes", bool(failed), detail)

    if (changes := _items(raw, "changes")) is None:
        unavailable("changes")
    else:
        recent = [
            c for c in changes
            if c.get("service") == surge.service
            and now - timedelta(hours=24) <= datetime.fromisoformat(c["at"]) <= now
        ]
        ids = ", ".join(str(c.get("id")) for c in recent)
        add("changes", bool(recent), f"changes in last 24 h: {ids}" if recent else "no recent change")

    for key, word in (("app_health", "application"), ("server_health", "server")):
        if key not in raw:
            continue  # this investigator was not dispatched for the service
        if (issues := _items(raw, key)) is None:
            unavailable(key)
            continue
        matching = [i for i in issues if i.get("service") == surge.service]
        ids = ", ".join(str(i.get("id")) for i in matching)
        add(key, bool(matching), f"{word} issues: {ids}" if matching else f"no {word} issue")

    if "m365_health" not in raw:
        pass  # the Vendor investigator was not dispatched for this service
    elif (health := _items(raw, "m365_health")) is None:
        unavailable("m365_health")
    else:
        matching = [h for h in health if h.get("service") == surge.service]
        ids = ", ".join(str(h.get("id")) for h in matching)
        add("m365_health", bool(matching),
            f"vendor health incidents: {ids}" if matching else "no vendor incident")

    if (endpoints := _items(raw, "endpoint_health")) is None:
        unavailable("endpoint_health")
    else:
        here = [e for e in endpoints if e.get("location") == surge.location]
        add("endpoint_health", False,
            f"healthy endpoints: {here[0]['healthy_percent']}%" if here else "no endpoint data")
    return found


def apply_weights(evidence: list[Evidence], policy: Policy) -> list[Evidence]:
    weights = policy.evidence_weights
    return [
        item.model_copy(update={
            "weight": getattr(weights, WEIGHT_NAMES[item.source])
            if item.supports_outage and item.source in WEIGHT_NAMES else 0
        })
        for item in evidence
    ]


def surge_points(z: float, policy: Policy) -> int:
    top = policy.evidence_weights.surge_strength_max
    return max(0, min(top, round(top * z / policy.detector.z_critical)))


def score_evidence(surge: SurgeSignal, evidence: list[Evidence], policy: Policy) -> tuple[int, list[str]]:
    points = surge_points(surge.z_score, policy)
    fired = ["surge_strength"] if points else []
    if surge.corroborated:
        points += policy.evidence_weights.corroborated
        fired.append("corroborated")
    for item in apply_weights(evidence, policy):
        if item.weight:
            points += int(item.weight)
            fired.append(WEIGHT_NAMES[item.source])
    return max(0, min(100, points)), fired


def decide_tier(score: int, corroborated: bool, policy: Policy) -> str:
    tiers = policy.tiers
    if score >= tiers.major.min_score:
        return "major" if corroborated or not tiers.major_requires_corroboration else "assisted"
    return "assisted" if score >= tiers.assisted.min_score else "observe"
