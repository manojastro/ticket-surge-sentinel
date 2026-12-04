"""Workflow nodes.

Gate nodes only interrupt and record the answer: a resumed node runs again from its start,
so side effects live in the nodes before and after the gates.
"""

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from langgraph.types import interrupt

from sentinel.agents import CATEGORY_LABEL, DISPATCH, classify, label
from sentinel.agents import comms as comms_agent
from sentinel.agents import scribe as scribe_agent
from sentinel.agents import skeptic as skeptic_agent
from sentinel.assessment.evidence import (
    apply_weights,
    build_evidence,
    decide_tier,
    score_evidence,
)
from sentinel.assessment.llm import assess
from sentinel.assessment.sanitize import mask, sanitise_titles
from sentinel.audit import AuditLog
from sentinel.gateway import CaseContext, Gateway, ToolBlocked, ToolError
from sentinel.graph.state import SentinelState
from sentinel.models import ApprovalRecord, Assessment, Evidence, ProposedIncident, SurgeSignal
from sentinel.notify.approval_links import LinkPayload, sign
from sentinel.notify.notifier import AI_LABEL, render_message
from sentinel.policy import Policy, Service
from sentinel.postmortem import draft_postmortem
from sentinel.settings import Settings

RANK = {"observe": 0, "assisted": 1, "major": 2}


@dataclass
class Deps:
    settings: Settings
    policy: Policy
    services: dict[str, Service]
    clock: object
    gateway: Gateway
    notifier: object
    audit: AuditLog
    titles_for: Callable[[list[str]], list[str]]
    elevated: Callable[[str, str | None], bool]
    llm_client: object = None


class Nodes:
    def __init__(self, deps: Deps):
        self.d = deps

    # ---- helpers

    def _surge(self, state) -> SurgeSignal:
        return SurgeSignal.model_validate(state["surge"])

    def _service(self, state) -> Service:
        return self.d.services[state["surge"]["service"]]

    def _context(self, state, tier: str | None = None, agent: str | None = None) -> CaseContext:
        proposal = state.get("proposal") or {}
        numbers = set(proposal.get("duplicate_ticket_numbers", []))
        return CaseContext(
            case_id=state["case_id"],
            tier=tier or state.get("proposed_tier") or "observe",
            service=state["surge"]["service"],
            ticket_numbers=numbers,
            approvals=[ApprovalRecord.model_validate(a) for a in state.get("approvals", [])],
            parent=state.get("parent"),
            agent=agent,
        )

    def _log(self, state, action: str, detail: dict, actor: str = "sentinel") -> None:
        self.d.audit.append(state["case_id"], actor, action, detail)

    def _title(self, state) -> str:
        return f"{self._service(state).name}, {(state['surge']['location'] or 'all sites').title()}"

    def _say(self, state, said: list[dict], agent: str, text: str) -> None:
        """Post an agent's finding to the war room, unless it repeats that agent's last one."""
        text = mask(text, self.d.policy.sanitise)[:900]
        room = [*state.get("war_room", []), *said]
        if next((m["text"] for m in reversed(room) if m["agent"] == agent), None) == text:
            return
        said.append({"at": self.d.clock.now().isoformat(), "agent": agent, "text": text})
        self._log(state, "war_room", {"agent": agent, "text": text}, actor=agent)
        if not self.d.gateway.engine.can("notify.war_room", "observe", "sentinel", False).allowed:
            return
        try:
            self.d.notifier.post_war_room(state["case_id"], self._title(state), agent, text)
        except OSError as error:  # the war room is informational; never stop the case for it
            self._log(state, "notification_failed", {"error": mask(str(error), self.d.policy.sanitise)})

    def _room(self, state, said: list[dict]) -> dict:
        return {"war_room": [*state.get("war_room", []), *said]} if said else {}

    def _view(self, state) -> dict:
        assessment = state.get("assessment") or {}
        gate = state.get("pending_gate") or "propose"
        return {
            "gate": gate,
            "case_id": state["case_id"],
            "service": self._service(state).name,
            "location": state["surge"]["location"],
            "tier": state.get("proposed_tier") or state.get("tier", "observe"),
            "confidence": assessment.get("final_confidence", 0.0),
            "hypothesis": assessment.get("hypothesis", ""),
            "evidence": [e["detail"] for e in state.get("evidence", [])],
            "actions": self.action_list(state, gate),
        }

    def action_list(self, state, gate: str = "propose") -> list[str]:
        """What approving at this gate will do."""
        proposal = state.get("proposal")
        if not proposal:
            return []
        linked = proposal["duplicate_ticket_numbers"]
        if gate == "resolve":
            return ["Mark the case resolved",
                    "Accept the postmortem draft, which can be edited on the approval page"]
        if gate == "recovery":
            steps = []
            if state.get("banner_set"):
                steps.append(f"Clear the IVR banner on queues: {', '.join(proposal['queues'])}")
            if linked:
                steps.append(f"Close {len(linked)} linked tickets")
            return [*steps, "Add a final work note"]
        line = f"Link {len(linked)} duplicate tickets (list as at {proposal['listed_at'][11:16]})"
        later = set(state["surge"]["candidate_ticket_numbers"]) - set(linked)
        if later:
            line += f"; {len(later)} later matches are not included"
        steps = [
            f"Create parent incident ({proposal['priority']}) for {proposal['resolver_group']}",
            line,
            "Add a work note",
            "Notify the resolver group by email and Teams",
        ]
        if state.get("proposed_tier") == "major":
            steps.append(f"Set the IVR banner on queues {', '.join(proposal['queues'])}: "
                         f"\"{proposal['ivr_banner_text']}\" (drafted by Comms)")
        return steps

    def _notify(self, state, kind: str, key: str, links: dict[str, str] | None = None,
                failure: dict | None = None) -> None:
        """Send once per key. Approver messages need no approval; resolver messages do."""
        if any(e.action == "notification" and e.detail["key"] == key
               for e in self.d.audit.read(state["case_id"])):
            return
        service = self._service(state)
        tier = state.get("proposed_tier") or "assisted"
        approved = self._context(state).approved("propose")
        if kind == "resolver":
            email_to, channel = service.email, service.teams_channel
            actions = ("notify.resolver_email", "notify.teams_channel")
        else:
            groups = self.d.policy.approval.approvers[tier]
            email_to = ", ".join(f"{group}@example.com" for group in groups)
            channel = "#sentinel-approvals"
            actions = (f"notify.{kind}", f"notify.{kind}")
        for action in actions:
            decision = self.d.gateway.engine.can(action, tier, "sentinel", approved)
            if not decision.allowed:
                self._log(state, "tool_blocked", {"tool": action, "reason": decision.reason})
                raise ToolBlocked(f"{action}: {decision.reason}")
        base = self.d.settings.base_url.rstrip("/")
        urls = {name: f"{base}/approvals/{token}" for name, token in (links or {}).items()}
        subject, body = render_message(kind, {**self._view(state), "failure": failure}, urls)
        self.d.notifier.send_email(email_to, subject, body)
        self.d.notifier.post_teams(channel, {"title": subject, "note": AI_LABEL, "links": urls})
        if kind in ("approval_request", "reminder", "failure"):
            view = self._view(state)
            lines = [view["hypothesis"], *[f"• {step}" for step in view["actions"]]]
            if failure:
                lines = [f"Failed step: {failure['step']}. {failure['error']}"]
            self.d.notifier.send_approval(state["case_id"], subject, mask(
                "\n".join(lines), self.d.policy.sanitise), urls, self._title(state))
        self._log(state, "notification", {"key": key, "kind": kind, "to": email_to,
                                          "channel": channel, "subject": subject})

    def _links(self, state, gate: str, level: int) -> dict[str, str]:
        expiry = self.d.clock.now() + timedelta(minutes=self.d.policy.approval.link_ttl_minutes)
        return {
            action: sign(LinkPayload(
                case_id=state["case_id"], gate=gate, action=action, level=level,
                opening=state["gate_id"], exp=int(expiry.timestamp()), nonce=uuid.uuid4().hex),
                self.d.settings.approval_secret)
            for action in ("approve", "reject")
        }

    def _open_gate(self, state, gate: str, status: str, extra: dict) -> dict:
        """Create links, notify approvers and mark the gate as waiting."""
        extra = {**extra, "gate_id": uuid.uuid4().hex}  # links from earlier openings die here
        merged = {**state, **extra, "pending_gate": gate}
        level = merged.get("escalation_level", 0)
        links = self._links(merged, gate, level)
        now = self.d.clock.now().isoformat()
        self._notify(merged, "approval_request", f"request:{gate}:{level}:{now}", links)
        self._log(merged, "gate_opened", {"gate": gate, "level": level})
        return {**extra, "links": links, "status": status, "pending_gate": gate,
                "gate_opened_at": now, "reminded_at": now, "reminded": False}

    def report_failure(self, state, step: str, message: str, key: str) -> None:
        """Tell the approvers what broke and what has already been done."""
        self._notify(state, "failure", key, failure={
            "step": step, "error": message, "parent": state.get("parent"),
            "done": state.get("actions", []),
            "banner": "set" if state.get("banner_set") else "not set"})

    def _fail(self, state, step: str, error: Exception) -> dict:
        message = mask(f"{step} failed: {error}", self.d.policy.sanitise)[:300]
        self._log(state, "execution_failed", {"step": step, "error": message})
        self.report_failure(state, step, message, f"failure:{step}")
        return {"status": "failed", "errors": [*state.get("errors", []), message],
                "pending_gate": None, "closed_at": self.d.clock.now().isoformat()}

    # ---- investigation

    async def enrich(self, state: SentinelState) -> dict:
        """The investigators work in parallel, each with only its own tools; then the Skeptic."""
        surge, service = self._surge(state), self._service(state)
        said: list[dict] = []
        if not state.get("war_room"):
            channels = " and ".join("IVR calls" if c == "ivr" else c for c in surge.channels)
            self._say(state, said, "detector", (
                f"Surge in {self._title(state)}: {surge.observed} contacts in 5 minutes against "
                f"{surge.expected_mean} expected (z = {surge.z_score}), on {channels}. "
                f"Opening a case and calling the team."))
        dispatched = DISPATCH[service.category]
        if not state.get("war_room") or not any(m["agent"] == "commander" for m in state["war_room"]):
            names = ", ".join(label(a) for a in dispatched)
            self._say(state, said, "commander", (
                f"{CATEGORY_LABEL[service.category]} service. Dispatching {names} in parallel, "
                f"and the Skeptic to look for a harmless explanation."))
        reads_for = {
            "network": [
                ("observability", "get_active_alerts", {"service": surge.service}),
                ("observability", "get_endpoint_health", {"location": surge.location}),
                *[("probes", "run_probe", {"target_id": t}) for t in service.probe_targets],
            ],
            "change": [("observability", "get_recent_changes", {"service": surge.service, "hours": 24})],
            "vendor": [("observability", "get_m365_service_health", {})],
            "application": [("observability", "get_app_health", {"service": surge.service})],
            "server": [("observability", "get_server_health", {"service": surge.service})],
            "skeptic": [("observability", "get_planned_events", {"service": surge.service})],
        }
        teams = {agent: reads_for[agent] for agent in [*dispatched, "skeptic"]}
        outcomes = await asyncio.gather(*(
            self.d.gateway.call_many(reads, self._context(state, agent=agent))
            for agent, reads in teams.items()))
        results = dict(zip(teams, outcomes, strict=True))
        errors = [f"{agent}: {server}.{tool}: {result}"[:300]
                  for agent, reads in teams.items()
                  for (server, tool, _), result in zip(reads, results[agent], strict=True)
                  if isinstance(result, Exception)]

        def items(result):
            return result if isinstance(result, Exception) else result["items"]

        network = results["network"]
        probes = [r for r in network[2:] if not isinstance(r, Exception)]
        raw = {
            "alerts": items(network[0]), "endpoint_health": items(network[1]),
            "probes": probes if probes else ToolError("no probe result"),
            "changes": items(results["change"][0]),
        }
        for agent, key in (("vendor", "m365_health"), ("application", "app_health"),
                           ("server", "server_health")):
            if agent in results:
                raw[key] = items(results[agent][0])
        now = self.d.clock.now()
        evidence = apply_weights(build_evidence(raw, surge, now), self.d.policy)
        self._report_investigators(state, said, raw)

        planned = items(results["skeptic"][0])
        found = skeptic_agent.skeptic_verdict(
            surge, evidence, [] if isinstance(planned, Exception) else planned, now)
        previous = state.get("skeptic") or {}
        if (previous.get("verdict"), previous.get("reasons")) == (found.verdict, found.reasons):
            found = skeptic_agent.SkepticFinding.model_validate(previous)  # nothing new to argue
        else:
            found = await asyncio.to_thread(
                skeptic_agent.argue, found, surge, self.d.policy, self.d.settings, self.d.audit,
                state["case_id"], self.d.llm_client)
        self._say(state, said, "skeptic", found.argument)
        evidence.append(Evidence(source="skeptic", supports_outage=False, weight=0, detail=(
            f"{found.verdict}: " + "; ".join(found.reasons))[:300]))

        titles = sanitise_titles(self.d.titles_for(surge.candidate_ticket_numbers), self.d.policy)
        return {"evidence": [e.model_dump() for e in evidence], "titles": titles,
                "skeptic": found.model_dump(), **self._room(state, said),
                "errors": sorted(set(state.get("errors", []) + errors))}

    def _report_investigators(self, state, said: list[dict], raw: dict) -> None:
        def unavailable(value) -> bool:
            return isinstance(value, Exception)

        if unavailable(raw["probes"]) and unavailable(raw["alerts"]):
            self._say(state, said, "network", "Could not reach probes or monitoring. Error recorded.")
        else:
            parts = []
            if not unavailable(raw["probes"]):
                parts += [f"Probe {p['target_id']} {'FAILED' if p['status'] == 'fail' else 'ok'} "
                          f"({p['latency_ms']} ms)" for p in raw["probes"]]
            if not unavailable(raw["alerts"]):
                alerts = [a for a in raw["alerts"] if a.get("service") == state["surge"]["service"]]
                parts.append("; ".join(f"Alert {a['id']}: {a['summary']}" for a in alerts)
                             or "No active alert")
            if not unavailable(raw["endpoint_health"]) and raw["endpoint_health"]:
                parts.append(f"Endpoints {raw['endpoint_health'][0]['healthy_percent']}% healthy")
            self._say(state, said, "network", ". ".join(parts) + ".")
        if unavailable(raw["changes"]):
            self._say(state, said, "change", "Could not read the change calendar. Error recorded.")
        else:
            changes = [f"{c['id']} at {c['at'][11:16]}: {c['summary']}" for c in raw["changes"]
                       if c.get("service") == state["surge"]["service"]]
            self._say(state, said, "change", ("Recent change found: " + "; ".join(changes)
                                              if changes else "No change on this service in 24 h."))
        service = state["surge"]["service"]
        if "m365_health" not in raw:
            pass
        elif unavailable(raw["m365_health"]):
            self._say(state, said, "vendor", "Could not read vendor health. Error recorded.")
        else:
            incidents = [f"{h['id']}: {h['summary']}" for h in raw["m365_health"]
                         if h.get("service") == service]
            self._say(state, said, "vendor", ("Vendor reports " + "; ".join(incidents)
                                              if incidents else "No vendor incident reported."))
        if "app_health" in raw:
            if unavailable(raw["app_health"]):
                self._say(state, said, "application", "Could not read application monitoring.")
            else:
                issues = [f"{a['id']}: error rate {a['error_rate_pct']:g}%, p95 latency "
                          f"{a['p95_ms']} ms. {a['summary']}"
                          for a in raw["app_health"] if a.get("service") == service]
                self._say(state, said, "application", ("; ".join(issues) if issues else
                          "Application error rate and latency are normal."))
        if "server_health" in raw:
            if unavailable(raw["server_health"]):
                self._say(state, said, "server", "Could not read server monitoring.")
            else:
                issues = [f"{s['id']} on host {s['host']}: {s['summary']}"
                          for s in raw["server_health"] if s.get("service") == service]
                self._say(state, said, "server", ("; ".join(issues) if issues else
                          "All hosts behind this service are up; CPU and disk normal."))

    async def assess(self, state: SentinelState) -> dict:
        surge = self._surge(state)
        evidence = [Evidence.model_validate(e) for e in state["evidence"]]
        score, fired = score_evidence(surge, evidence, self.d.policy)
        previous = state.get("assessment")
        if previous and (previous["evidence_score"], previous["fired_signals"]) == (score, fired):
            return {}  # nothing new: do not ask the model again
        result = await asyncio.to_thread(
            assess, surge, evidence, state["titles"], self._service(state), self.d.policy,
            self.d.settings, self.d.audit, state["case_id"], self.d.llm_client,
            state.get("skeptic"))
        return {"assessment": result.model_dump()}

    async def decide_tier(self, state: SentinelState) -> dict:
        """Commander: code sets the tier from the score; the Skeptic can only lower it."""
        assessment = Assessment.model_validate(state["assessment"])
        scored = decide_tier(
            assessment.evidence_score, state["surge"]["corroborated"], self.d.policy)
        skeptic = (state.get("skeptic") or {}).get("verdict")
        tier = "observe" if skeptic == "benign" and not state.get("proposed_tier") else scored
        if tier != state.get("tier"):
            self._log(state, "tier_decision", {"tier": tier, "score": assessment.evidence_score,
                                               "signals": assessment.fired_signals,
                                               "skeptic": skeptic, "capped": tier != scored})
        said: list[dict] = []
        kind = classify(self._service(state).category, assessment.fired_signals)
        verdict = {"concede": "the Skeptic concedes", "doubt": "the Skeptic has doubts",
                   "benign": "the Skeptic's explanation holds"}.get(skeptic, "")
        if tier == "observe" and scored != "observe":
            text = (f"Evidence score {assessment.evidence_score}/100 would be {scored}, but "
                    f"{verdict}. Decision: observe only. Logged, nobody paged.")
        else:
            text = (f"{kind} incident. Evidence score {assessment.evidence_score}/100 and {verdict}. "
                    f"Decision: {tier.upper()}. {assessment.hypothesis} "
                    f"(assessed by {assessment.assessment_source}).")
            if tier != "observe":
                text += " Proposing actions; a human must approve."
        self._say(state, said, "commander", text)
        return {"tier": tier, "incident_type": kind, **self._room(state, said)}

    def after_tier(self, state: SentinelState) -> str:
        proposed = state.get("proposed_tier")
        if proposed is None:
            return "log_only" if state["tier"] == "observe" else "propose"
        return "propose" if RANK[state["tier"]] > RANK[proposed] else "approval_gate"

    async def log_only(self, state: SentinelState) -> dict:
        self._log(state, "observed", {"reason": "below the assisted tier or explained by the Skeptic"})
        return {"status": "observed", "closed_at": self.d.clock.now().isoformat()}

    async def propose(self, state: SentinelState) -> dict:
        surge, service, tier = self._surge(state), self._service(state), state["tier"]
        superseding = state.get("proposed_tier") is not None
        level = state.get("escalation_level", 0) + (1 if superseding else 0)
        assessment = state["assessment"]
        where = (surge.location or "all sites").title()
        major = tier == "major"
        draft, source = await asyncio.to_thread(
            comms_agent.draft_comms, service, surge.location, assessment["hypothesis"],
            self.d.policy, self.d.settings, self.d.audit, state["case_id"], self.d.llm_client)
        said: list[dict] = []
        self._say(state, said, "comms", (
            f"Draft IVR banner: \"{draft.banner}\" Draft user update: \"{draft.status_update}\" "
            f"Nothing is sent until a human approves."))
        proposal = ProposedIncident(
            short_description=f"{service.name} disruption in {where}",
            description=(f"{AI_LABEL}\n{assessment['hypothesis']}\n"
                         f"Surge: {surge.observed} in the last window against "
                         f"{surge.expected_mean} expected (z={surge.z_score}).\n"
                         f"Confidence {assessment['final_confidence']:.0%}."),
            service=surge.service,
            priority=self.d.policy.priorities[tier],
            resolver_group=service.resolver_group,
            duplicate_ticket_numbers=surge.candidate_ticket_numbers,
            ivr_banner_text=draft.banner if major else "",
            queues=service.ivr_queues if major else [],
        ).model_dump()
        proposal["listed_at"] = self.d.clock.now().isoformat()
        extra = {"proposal": proposal, "proposed_tier": tier, "escalation_level": level,
                 "comms": {**draft.model_dump(), "source": source}, **self._room(state, said)}
        self._log({**state, **extra}, "proposal", {
            "tier": tier, "level": level, "priority": proposal["priority"],
            "duplicates": len(proposal["duplicate_ticket_numbers"])})
        return self._open_gate(state, "propose", "awaiting_approval", extra)

    # ---- gates

    def _gate(self, state: SentinelState, gate: str) -> dict:
        event = interrupt({"gate": gate, "case_id": state["case_id"]})
        if event["type"] == "reevaluate":
            update = {"event": event}
            if event.get("surge"):
                update["surge"] = event["surge"]
            return update
        if event["type"] not in ("approve", "reject"):
            return {"event": event}
        record = ApprovalRecord(
            gate=gate, decision="approved" if event["type"] == "approve" else "rejected",
            approver=event["approver"], decided_at=self.d.clock.now(),
            comment=event.get("comment"), escalation_level=state.get("escalation_level", 0))
        self._log(state, "approval_decision", record.model_dump(mode="json"), event["approver"])
        update = {"event": event, "pending_gate": None, "links": {},
                  "approvals": [*state.get("approvals", []), record.model_dump(mode="json")]}
        if gate == "propose" and event["type"] == "approve":
            update["status"] = "executing"
        if gate == "resolve" and event["type"] == "reject":
            update["pending_gate"] = "resolve"  # the draft is sent back; the gate stays open
            update["gate_id"] = uuid.uuid4().hex
            update["links"] = self._links(
                {**state, **update}, gate, state.get("escalation_level", 0))
        if gate == "resolve" and event.get("postmortem"):
            update["postmortem_draft"] = mask(event["postmortem"], self.d.policy.sanitise)
        return update

    async def approval_gate(self, state: SentinelState) -> dict:
        return self._gate(state, "propose")

    async def recovery_gate(self, state: SentinelState) -> dict:
        return self._gate(state, "recovery")

    async def resolve_gate(self, state: SentinelState) -> dict:
        return self._gate(state, "resolve")

    async def remind(self, state: SentinelState) -> dict:
        gate, level = state["pending_gate"], state.get("escalation_level", 0)
        links = self._links(state, gate, level)
        now = self.d.clock.now().isoformat()
        self._notify(state, "reminder", f"reminder:{gate}:{level}:{now}", links)
        return {"links": {**links}, "reminded": True, "reminded_at": now}

    async def expire(self, state: SentinelState) -> dict:
        self._notify(state, "expiry", f"expiry:{state.get('escalation_level', 0)}")
        self._log(state, "expired", {"gate": "propose"})
        return {"status": "expired", "pending_gate": None, "links": {},
                "closed_at": self.d.clock.now().isoformat()}

    async def record_rejection(self, state: SentinelState) -> dict:
        self._log(state, "rejected", {"writes": 0})
        return {"status": "rejected", "closed_at": self.d.clock.now().isoformat()}

    # ---- actions

    async def execute_actions(self, state: SentinelState) -> dict:
        update = await self._execute(state)
        said: list[dict] = []
        approver = state["approvals"][-1]["approver"]
        if update.get("status") == "failed":
            self._say(state, said, "executor", f"Stopped: {update['errors'][-1]}. A human has been told.")
        else:
            done = update["actions"][len(state.get("actions", [])):]
            self._say(state, said, "executor", f"Approved by {approver}. Done: {'; '.join(done)}.")
        return {**update, **self._room(state, said)}

    async def _execute(self, state: SentinelState) -> dict:
        proposal, ctx = state["proposal"], self._context(state, agent="executor")
        done: list[str] = []
        parent, banner_set, step = state.get("parent"), False, "create_major_incident"
        gateway = self.d.gateway
        try:
            created = await gateway.call("servicenow", step, {
                key: proposal[key] for key in
                ("short_description", "description", "service", "priority", "resolver_group")}, ctx)
            parent = ctx.parent = created["number"]
            done.append(f"Created parent incident {parent}")
            if proposal["duplicate_ticket_numbers"]:
                step = "link_tickets"
                linked = await gateway.call("servicenow", step, {
                    "parent": parent, "children": proposal["duplicate_ticket_numbers"]}, ctx)
                done.append(f"Linked {linked['linked']} duplicate tickets")
            step = "add_work_note"
            await gateway.call("servicenow", step, {
                "number": parent,
                "note": f"{AI_LABEL} Actions approved by {state['approvals'][-1]['approver']}."}, ctx)
            done.append("Added work note")
            step = "notify_resolver"
            self._notify({**state, "parent": parent}, "resolver", "resolver")
            done.append("Notified resolver group by email and Teams")
            if state["proposed_tier"] == "major":
                step = "set_ivr_banner"
                await gateway.call("contact_center", step, {
                    "message": proposal["ivr_banner_text"], "queues": proposal["queues"]}, ctx)
                banner_set = True
                done.append("Set IVR banner")
        except (ToolError, ToolBlocked, OSError) as error:
            actions = [*state.get("actions", []), *done]
            progress = {"parent": parent, "banner_set": banner_set, "actions": actions}
            return {**self._fail({**state, **progress}, step, error), **progress}
        return {"parent": parent, "banner_set": banner_set, "status": "monitoring",
                "healthy_streak": 0, "actions": [*state.get("actions", []), *done]}

    async def await_recovery(self, state: SentinelState) -> dict:
        return {"event": interrupt({"gate": "recovery_check", "case_id": state["case_id"]})}

    async def check_recovery(self, state: SentinelState) -> dict:
        service = self._service(state)
        reads = [("probes", "run_probe", {"target_id": t}) for t in service.probe_targets]
        results = await self.d.gateway.call_many(reads, self._context(state, agent="network"))
        probes_ok = all(not isinstance(r, Exception) and r["status"] == "ok" for r in results)
        elevated = self.d.elevated(state["surge"]["service"], state["surge"]["location"])
        healthy = probes_ok and not elevated
        streak = state.get("healthy_streak", 0) + 1 if healthy else 0
        check = {"at": self.d.clock.now().isoformat(), "healthy": healthy,
                 "probes_ok": probes_ok, "volume_elevated": elevated}
        self._log(state, "recovery_check", check)
        said: list[dict] = []
        needed = self.d.policy.recovery.healthy_checks_required
        self._say(state, said, "network", (
            f"Recovery check: probes {'ok' if probes_ok else 'failing'}, volume "
            f"{'still high' if elevated else 'back to normal'}. Healthy {streak}/{needed}."))
        return {"healthy_streak": streak, **self._room(state, said),
                "recovery_checks": [*state.get("recovery_checks", []), check]}

    def after_check(self, state: SentinelState) -> str:
        needed = self.d.policy.recovery.healthy_checks_required
        return "open_recovery_gate" if state["healthy_streak"] >= needed else "await_recovery"

    async def open_recovery_gate(self, state: SentinelState) -> dict:
        return self._open_gate(state, "recovery", "awaiting_recovery", {})

    async def resume_monitoring(self, state: SentinelState) -> dict:
        return {"status": "monitoring", "healthy_streak": 0}

    async def close_out(self, state: SentinelState) -> dict:
        update = await self._close(state)
        said: list[dict] = []
        done = update["actions"][len(state.get("actions", [])):]
        self._say(state, said, "executor", (
            f"Stopped: {update['errors'][-1]}" if update.get("status") == "failed"
            else f"Recovery confirmed by {state['approvals'][-1]['approver']}. Done: {'; '.join(done)}."))
        return {**update, **self._room(state, said)}

    async def _close(self, state: SentinelState) -> dict:
        proposal, gateway = state["proposal"], self.d.gateway
        ctx = self._context(state, agent="executor")
        done: list[str] = []
        step = "clear_ivr_banner"
        try:
            if state.get("banner_set"):
                await gateway.call("contact_center", step, {"queues": proposal["queues"]}, ctx)
                done.append("Cleared IVR banner")
            step = "close_linked_tickets"
            if proposal["duplicate_ticket_numbers"]:
                closed = await gateway.call("servicenow", step, {
                    "parent": state["parent"],
                    "resolution_note": f"Service recovered. {AI_LABEL}"}, ctx)
                done.append(f"Closed {closed['closed']} linked tickets")
            step = "add_work_note"
            await gateway.call("servicenow", step, {
                "number": state["parent"], "note": f"Recovery confirmed by a human. {AI_LABEL}"},
                ctx, key="final_note")
            done.append("Added final work note")
        except (ToolError, ToolBlocked) as error:
            progress = {"actions": [*state["actions"], *done],
                        "banner_set": state.get("banner_set") and "Cleared IVR banner" not in done}
            return {**self._fail({**state, **progress}, step, error), **progress}
        return {"banner_set": False, "actions": [*state["actions"], *done], "status": "executing"}

    async def postmortem(self, state: SentinelState) -> dict:
        draft = draft_postmortem(state, self.d.audit.read(state["case_id"]))
        story = await asyncio.to_thread(
            scribe_agent.narrative, draft, self.d.policy, self.d.settings, self.d.audit,
            state["case_id"], self.d.llm_client)
        if story:
            draft = draft.replace("\n## Impact", f"\n## Narrative (Scribe agent)\n{story}\n\n## Impact", 1)
        self._log(state, "postmortem_drafted", {"characters": len(draft)})
        said: list[dict] = []
        self._say(state, said, "scribe", "Blameless postmortem draft is ready for human review"
                  + (" (narrative by Claude)." if story else " (template)."))
        return {"postmortem_draft": draft, **self._room(state, said)}

    async def open_resolve_gate(self, state: SentinelState) -> dict:
        return self._open_gate(state, "resolve", "awaiting_resolution", {})

    async def resolve(self, state: SentinelState) -> dict:
        self._log(state, "resolved", {"parent": state["parent"]})
        return {"status": "resolved", "closed_at": self.d.clock.now().isoformat()}
