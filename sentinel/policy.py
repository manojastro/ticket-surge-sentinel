"""Policy file models and the only place that answers authorization questions."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from sentinel.settings import PolicyError

__all__ = ["Policy", "PolicyEngine", "PolicyError", "Service", "load_policy", "load_services"]

TIERS = ("observe", "assisted", "major")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DetectorPolicy(Strict):
    bucket_minutes: int
    baseline_weeks: int
    min_history_weeks: int
    z_threshold: float
    z_critical: float
    consecutive_buckets: int
    min_count: int
    sigma_floor: float
    duplicate_similarity: float
    cooldown_minutes: int
    cold_start_min_count: int
    regrowth_multiple: float


class EvidenceWeights(Strict):
    surge_strength_max: int
    corroborated: int
    active_alert: int
    failed_probe: int
    recent_change: int
    vendor_health: int
    app_errors: int
    server_health: int


class TierRange(Strict):
    min_score: int
    max_score: int


class Tiers(Strict):
    observe: TierRange
    assisted: TierRange
    major: TierRange
    major_requires_corroboration: bool


class Approval(Strict):
    link_ttl_minutes: int
    single_use: bool
    timeout_minutes: int
    reminder_after_minutes: int
    approvers: dict[str, list[str]]


class Recovery(Strict):
    check_interval_minutes: int
    healthy_checks_required: int


class Sanitise(Strict):
    id_patterns: list[str]
    keep_phrases: list[str]


class AllowList(Strict):
    read: list[str]
    write_requires_approval: list[str]
    notify_without_approval: list[str]


class Policy(Strict):
    detector: DetectorPolicy
    evidence_weights: EvidenceWeights
    tiers: Tiers
    priorities: dict[str, str]
    tier_actions: dict[str, list[str]]
    approval: Approval
    approver_members: dict[str, list[str]]
    recovery: Recovery
    sanitise: Sanitise
    allow_list: AllowList
    agents: dict[str, list[str]]
    never: list[str]

    @model_validator(mode="after")
    def check(self):
        ranges = [self.tiers.observe, self.tiers.assisted, self.tiers.major]
        expected = 0
        for tier in ranges:
            if tier.min_score != expected or tier.max_score < tier.min_score:
                raise ValueError("tier ranges must cover 0-100 without gaps or overlaps")
            expected = tier.max_score + 1
        if expected != 101:
            raise ValueError("tier ranges must end at 100")
        writes = set(self.allow_list.write_requires_approval)
        for tier, actions in self.tier_actions.items():
            if tier not in ("assisted", "major") or not set(actions) <= writes:
                raise ValueError(f"tier_actions for {tier!r} must use known write actions")
        for tier in ("assisted", "major"):
            if tier not in self.priorities or tier not in self.approval.approvers:
                raise ValueError(f"priority and approvers are required for {tier}")
            if not set(self.approval.approvers[tier]) <= set(self.approver_members):
                raise ValueError(f"unknown approver group for {tier}")
        if not self.approval.single_use:
            raise ValueError("approval links must be single use")
        listed = set(self.allow_list.read) | writes
        for agent, tools in self.agents.items():
            if not set(tools) <= listed:
                raise ValueError(f"agent {agent!r} names a tool that is not on the allow-list")
            if agent != "executor" and set(tools) & writes:
                raise ValueError(f"only the executor may hold write tools, not {agent!r}")
        return self


class Service(Strict):
    key: str
    name: str
    category: Literal["network", "application", "server", "saas", "identity", "collaboration",
                      "end_user"]
    resolver_group: str
    email: str
    teams_channel: str
    probe_targets: list[str]
    ivr_intents: list[str]
    ivr_queues: list[str]
    banner_template: str


def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise PolicyError(f"cannot read {path}: {error}") from error
    if not isinstance(data, dict):
        raise PolicyError(f"{path} is not a mapping")
    return data


def load_policy(path: Path) -> Policy:
    try:
        return Policy.model_validate(_read_yaml(path))
    except ValidationError as error:
        raise PolicyError(f"invalid policy {path}: {error}") from error


def load_services(path: Path) -> dict[str, Service]:
    try:
        services = [Service.model_validate(item) for item in _read_yaml(path)["services"]]
    except (KeyError, TypeError, ValidationError) as error:
        raise PolicyError(f"invalid services file {path}: {error}") from error
    return {service.key: service for service in services}


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str


class PolicyEngine:
    def __init__(self, policy: Policy, services: dict[str, Service]):
        self.policy = policy
        self.services = services

    def can(self, action: str, tier: str, actor: str, approval_present: bool) -> Decision:
        if actor != "sentinel":
            return Decision(False, f"actor {actor!r} may not call tools")
        if tier not in TIERS:
            return Decision(False, f"unknown tier {tier!r}")
        allow = self.policy.allow_list
        if action in allow.read:
            return Decision(True, "read")
        if action in allow.notify_without_approval:
            return Decision(True, "approver notification")
        if action not in allow.write_requires_approval:
            return Decision(False, f"{action} is not on the allow-list")
        if action not in self.policy.tier_actions.get(tier, []):
            return Decision(False, f"{action} is not permitted at tier {tier}")
        if not approval_present:
            return Decision(False, f"{action} needs a recorded human approval")
        return Decision(True, "approved write")

    def agent_can(self, agent: str, action: str) -> Decision:
        if agent not in self.policy.agents:
            return Decision(False, f"agent {agent} is unknown")
        if action not in self.policy.agents[agent]:
            return Decision(False, f"agent {agent} may not call {action}")
        return Decision(True, "agent permission")

    def approver_allowed(self, tier: str, approver_id: str) -> bool:
        groups = self.policy.approval.approvers.get(tier, [])
        return any(approver_id in self.policy.approver_members[group] for group in groups)

    def approvers_for(self, tier: str) -> list[str]:
        groups = self.policy.approval.approvers.get(tier, [])
        return [member for group in groups for member in self.policy.approver_members[group]]
