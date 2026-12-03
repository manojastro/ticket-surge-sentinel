"""Domain models."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

Tier = Literal["observe", "assisted", "major"]
Gate = Literal["propose", "recovery", "resolve"]
CaseStatus = Literal[
    "observed", "awaiting_approval", "rejected", "expired", "executing", "monitoring",
    "awaiting_recovery", "awaiting_resolution", "resolved", "failed",
]


class TicketEvent(BaseModel):
    number: str
    opened_at: datetime
    service: str
    category: str
    location: str | None = None
    short_description: str  # raw text, untrusted
    state: str = "new"


class CallEvent(BaseModel):
    call_id: str
    started_at: datetime
    intent: str
    queue: str
    location: str | None = None


class SurgeSignal(BaseModel):
    surge_id: str
    service: str
    location: str | None = None
    window_start: datetime
    window_end: datetime
    observed: int
    expected_mean: float
    z_score: float
    channels: list[str]
    corroborated: bool
    candidate_ticket_numbers: list[str] = Field(default_factory=list)
    low_history: bool = False


class Evidence(BaseModel):
    source: str
    supports_outage: bool
    detail: str
    weight: float


class LlmAssessment(BaseModel):
    hypothesis: str
    affected_service: str
    likely_scope: str
    llm_confidence: float = Field(ge=0, le=1)
    recommended_tier: Tier
    rationale: str


class Assessment(LlmAssessment):
    evidence_score: int
    final_confidence: float
    fired_signals: list[str]
    assessment_source: Literal["bedrock", "rules"]


class ProposedIncident(BaseModel):
    short_description: str
    description: str
    service: str
    priority: str
    resolver_group: str
    duplicate_ticket_numbers: list[str]
    ivr_banner_text: str
    queues: list[str]


class ApprovalRecord(BaseModel):
    gate: Gate
    decision: Literal["approved", "rejected"]
    approver: str
    decided_at: datetime
    comment: str | None = None
    escalation_level: int = 0


class AuditEvent(BaseModel):
    ts: datetime
    case_id: str
    actor: str
    action: str
    detail: dict[str, Any]
    prev_hash: str
    hash: str
