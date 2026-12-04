"""The Skeptic argues the surge is not an outage. Its cap on the tier is decided by code."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from sentinel.agents.cleaning import clean
from sentinel.assessment.llm import ask_or_none
from sentinel.models import Evidence, SurgeSignal

HARD_EVIDENCE = {"probes", "alerts", "m365_health", "app_health", "server_health"}

SYSTEM = """You are the Skeptic on an IT incident team. Your job is to argue that a surge of \
tickets and calls is NOT a real outage, using only the facts given. Be specific and short. \
If the facts leave no benign explanation, say so plainly. You have no tools. \
Return only a JSON object matching the schema."""
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"argument": {"type": "string",
                                "description": "At most 2 sentences, under 330 characters."}},
    "required": ["argument"],
}


class SkepticFinding(BaseModel):
    verdict: Literal["benign", "doubt", "concede"]
    reasons: list[str]
    argument: str = ""
    source: Literal["bedrock", "rules"] = "rules"


class _Argument(BaseModel):
    argument: str


def skeptic_verdict(surge: SurgeSignal, evidence: list[Evidence], planned: list[dict],
                    now: datetime) -> SkepticFinding:
    """benign: a planned event explains it and nothing hard says outage (cap: observe).
    doubt: nothing hard yet. concede: a probe, alert or vendor incident confirms trouble."""
    hard = [e for e in evidence if e.source in HARD_EVIDENCE and e.supports_outage]
    active = [
        p for p in planned
        if p.get("service") == surge.service
        and datetime.fromisoformat(p["starts_at"]) <= now < datetime.fromisoformat(p["ends_at"])
    ]
    plans = [f"Planned event {p['id']}: {p['summary']}" for p in active]
    if hard:
        return SkepticFinding(verdict="concede", reasons=[
            f"Hard evidence: {e.source.replace('_', ' ')}: {e.detail}" for e in hard] + plans)
    if active:
        return SkepticFinding(verdict="benign", reasons=[
            *plans, "No failed probe, active alert or vendor incident"])
    reasons = ["No failed probe, active alert or vendor incident yet"]
    if not surge.corroborated:
        reasons.append("Only one channel surged")
    if surge.low_history:
        reasons.append("Little history to compare against")
    return SkepticFinding(verdict="doubt", reasons=reasons)


def rules_argument(found: SkepticFinding) -> str:
    if found.verdict == "benign":
        return (f"This looks expected: {found.reasons[0]}. Nothing hard says outage, so I "
                "recommend observe only and no paging.")
    if found.verdict == "doubt":
        return ("I can't confirm an outage: " + "; ".join(found.reasons).lower()
                + ". Could be a busy period. Keep a human in the loop before acting.")
    return ("I looked for a benign cause and found none. " + found.reasons[0]
            + ". I can't explain this away.")


def argue(found: SkepticFinding, surge: SurgeSignal, policy, settings, audit, case_id: str,
          client=None) -> SkepticFinding:
    prompt = (f"Service {surge.service} at {surge.location}: {surge.observed} contacts in the last "
              f"5 minutes against {surge.expected_mean} expected (z={surge.z_score}), channels "
              f"{', '.join(surge.channels)}.\nFacts:\n- " + "\n- ".join(found.reasons))
    answer = ask_or_none(settings, client, SYSTEM, prompt, SCHEMA, _Argument, audit, case_id,
                         "skeptic", policy)
    if answer:
        return found.model_copy(update={"argument": clean(answer.argument, policy, 400),
                                        "source": "bedrock"})
    return found.model_copy(update={"argument": rules_argument(found), "source": "rules"})
