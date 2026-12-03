"""One live Bedrock assessment on synthetic data. Needs AWS sign-in; billed to that account."""

import json
import sys
import tempfile
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sentinel.assessment.evidence import build_evidence  # noqa: E402
from sentinel.assessment.llm import assess  # noqa: E402
from sentinel.audit import AuditLog  # noqa: E402
from sentinel.clock import IST, MockClock  # noqa: E402
from sentinel.models import SurgeSignal  # noqa: E402
from sentinel.policy import load_policy, load_services  # noqa: E402
from sentinel.settings import ROOT, load_settings  # noqa: E402


def main() -> int:
    settings = load_settings()
    if settings.llm != "bedrock":
        print("Set SENTINEL_LLM=bedrock and AWS_REGION in .env first.")
        return 2
    policy = load_policy(ROOT / "config/policy.yaml")
    service = load_services(ROOT / "config/services.yaml")["vpn"]
    now = datetime(2026, 12, 1, 10, 15, tzinfo=IST)
    surge = SurgeSignal(
        surge_id="CHECK", service="vpn", location="chennai", window_start=now - timedelta(minutes=10),
        window_end=now, observed=14, expected_mean=0.2, z_score=13.8,
        channels=["tickets", "ivr"], corroborated=True)
    evidence = build_evidence(
        {"probes": [{"target_id": "vpn-gateway", "status": "fail"}], "alerts": [], "changes": [],
         "m365_health": [], "endpoint_health": []}, surge, now)
    with tempfile.TemporaryDirectory() as folder:
        audit = AuditLog(Path(folder) / "audit.jsonl", MockClock(Path(folder) / "clock.json", now))
        result = assess(surge, evidence, ["VPN not connecting"], service, policy,
                        replace(settings), audit, "CHECK")
        failures = [e.detail["reason"] for e in audit.read() if e.action == "llm_fallback"]
    print(f"source={result.assessment_source} model={settings.anthropic_model}")
    print(f"confidence={result.final_confidence} hypothesis={result.hypothesis}")
    for reason in failures:
        print(f"Bedrock failed: {reason}")
    if result.assessment_source == "bedrock":
        # The submission PDFs claim a live Bedrock call only when this file exists.
        proof = ROOT / "reports" / "bedrock.json"
        proof.write_text(json.dumps({"source": "bedrock", "model": settings.anthropic_model,
                                     "date": datetime.now().strftime("%d %b %Y")}), encoding="utf-8")
    return 0 if result.assessment_source == "bedrock" else 1


if __name__ == "__main__":
    sys.exit(main())
