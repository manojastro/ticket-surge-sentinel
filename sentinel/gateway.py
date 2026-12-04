"""The only code that calls MCP tools. Allow-list, approval checks, timeouts and audit."""

import asyncio
from dataclasses import dataclass, field
from typing import Any

from sentinel.assessment.sanitize import mask
from sentinel.audit import AuditLog
from sentinel.models import ApprovalRecord
from sentinel.policy import PolicyEngine

RECOVERY_GATED = {"servicenow.close_linked_tickets", "contact_center.clear_ivr_banner"}


class ToolBlocked(Exception):
    pass


class ToolError(Exception):
    pass


class ToolTimeout(ToolError):
    pass


@dataclass
class CaseContext:
    case_id: str
    tier: str
    service: str
    ticket_numbers: set[str] = field(default_factory=set)
    approvals: list[ApprovalRecord] = field(default_factory=list)
    parent: str | None = None
    agent: str | None = None  # the calling agent; its own tool list applies

    def approved(self, gate: str) -> bool:
        return any(a.gate == gate and a.decision == "approved" for a in self.approvals)


class Gateway:
    def __init__(self, engine: PolicyEngine, audit: AuditLog, transport,
                 timeout_s: float = 5.0, retries: int = 2, backoff_s: float = 0.2):
        self.engine = engine
        self.audit = audit
        self.transport = transport
        self.timeout_s = timeout_s
        self.retries = retries
        self.backoff_s = backoff_s

    async def call(self, server: str, tool: str, args: dict[str, Any], ctx: CaseContext,
                   key: str | None = None, timeout_s: float | None = None) -> dict:
        action = f"{server}.{tool}"
        write = action in self.engine.policy.allow_list.write_requires_approval
        gate = "recovery" if action in RECOVERY_GATED else "propose"
        decision = self.engine.can(action, ctx.tier, "sentinel", ctx.approved(gate))
        reason = None if decision.allowed else decision.reason
        if not reason and ctx.agent is not None:
            permission = self.engine.agent_can(ctx.agent, action)
            reason = None if permission.allowed else permission.reason
        reason = reason or self._scope_violation(action, args, ctx)
        if reason:
            self._log(ctx, "tool_blocked",
                      {"tool": action, "agent": ctx.agent, "args": args, "reason": reason})
            raise ToolBlocked(f"{action}: {reason}")
        if write:
            args = {**args, "idempotency_key": f"{ctx.case_id}:{key or action}"}
        attempts = 1 if write else 1 + self.retries
        for attempt in range(1, attempts + 1):
            try:
                result = await asyncio.wait_for(
                    self.transport.call(server, tool, args), timeout_s or self.timeout_s)
            except Exception as error:
                timed_out = isinstance(error, TimeoutError)
                if attempt < attempts:
                    await asyncio.sleep(self.backoff_s * attempt)
                    continue
                message = "timed out" if timed_out else str(error)
                self._log(ctx, "tool_error", {"tool": action, "agent": ctx.agent, "args": args,
                                              "write": write, "attempts": attempt, "error": message})
                kind = ToolTimeout if timed_out else ToolError
                raise kind(f"{action}: {message}") from error
            summary = {"count": len(result["items"])} if "items" in result else result
            self._log(ctx, "tool_call", {"tool": action, "agent": ctx.agent, "args": args,
                                         "write": write, "result": summary})
            return result
        raise AssertionError("unreachable")

    async def call_many(self, calls: list[tuple[str, str, dict]], ctx: CaseContext) -> list:
        """Run reads in parallel; failures are returned in place, not raised."""
        return await asyncio.gather(
            *(self.call(server, tool, args, ctx) for server, tool, args in calls),
            return_exceptions=True,
        )

    def _scope_violation(self, action: str, args: dict, ctx: CaseContext) -> str | None:
        """Policy 'never' rules that depend on arguments."""
        services = self.engine.services
        own = services.get(ctx.service)
        if action == "probes.run_probe":
            known = {target for service in services.values() for target in service.probe_targets}
            if args.get("target_id") not in known:
                return "probe target is not in the service catalogue"
        if action in ("servicenow.link_tickets", "servicenow.close_linked_tickets"):
            if not ctx.parent or args.get("parent") != ctx.parent:
                return "parent is not this case's incident"
            if not set(args.get("children", [])) <= ctx.ticket_numbers:
                return "ticket is not linked to this case"
        if action == "servicenow.add_work_note":
            if args.get("number") not in ctx.ticket_numbers | {ctx.parent}:
                return "ticket is not linked to this case"
        if action == "servicenow.create_major_incident":
            if not own or args.get("service") != ctx.service \
                    or args.get("resolver_group") != own.resolver_group:
                return "service or resolver group does not match the case"
        if action in ("contact_center.set_ivr_banner", "contact_center.clear_ivr_banner"):
            if not own or not set(args.get("queues", [])) <= set(own.ivr_queues):
                return "queue is not one of the service's queues"
        return None

    def _log(self, ctx: CaseContext, action: str, detail: dict) -> None:
        self.audit.append(ctx.case_id, "sentinel", action, self._masked(detail))

    def _masked(self, value):
        if isinstance(value, str):
            return mask(value, self.engine.policy.sanitise)
        if isinstance(value, dict):
            return {key: self._masked(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._masked(item) for item in value]
        return value
