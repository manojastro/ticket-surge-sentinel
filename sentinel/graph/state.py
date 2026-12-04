"""Checkpointed state of one case. Plain JSON values only; ticket text is stored masked."""

from typing import Any, TypedDict


class SentinelState(TypedDict, total=False):
    case_id: str
    surge: dict[str, Any]
    titles: list[str]
    evidence: list[dict]
    assessment: dict | None
    tier: str
    proposed_tier: str | None
    escalation_level: int
    proposal: dict | None
    actions: list[str]
    approvals: list[dict]
    parent: str | None
    banner_set: bool
    status: str
    pending_gate: str | None
    gate_id: str  # new each time a gate opens; links carry it
    gate_opened_at: str | None
    reminded_at: str | None
    reminded: bool
    links: dict[str, str]
    event: dict
    healthy_streak: int
    recovery_checks: list[dict]
    postmortem_draft: str | None
    closed_at: str | None
    errors: list[str]
    war_room: list[dict]  # agent messages: at, agent, text (masked)
    skeptic: dict | None
    comms: dict | None
    incident_type: str
