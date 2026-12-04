"""Case service: owns time (detection ticks, reminders, expiry, recovery) and decisions."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from sentinel.assessment.sanitize import mask
from sentinel.audit import AuditLog
from sentinel.clock import IST, MockClock
from sentinel.detector.baseline import Series, bucket_index
from sentinel.detector.surge import detect, is_elevated, should_open_case
from sentinel.gateway import CaseContext, Gateway
from sentinel.graph.build import build_graph
from sentinel.graph.nodes import Deps, Nodes
from sentinel.models import CallEvent, SurgeSignal, TicketEvent
from sentinel.notify.approval_links import LinkError, NonceStore, read, verify
from sentinel.notify.mock_outbox import MockOutbox
from sentinel.notify.notifier import AI_LABEL
from sentinel.notify.slack import Notifiers, SlackNotifier
from sentinel.policy import PolicyEngine, load_policy, load_services
from sentinel.settings import ROOT, Settings

CLOSED = {"observed", "rejected", "expired", "resolved", "failed"}
READ_TIMEOUT_S = 90.0


class DecisionRefused(Exception):
    pass


class CaseService:
    def __init__(self, settings, policy, services, clock, gateway, notifier, audit,
                 llm_client=None):
        self.settings, self.policy, self.services = settings, policy, services
        self.clock, self.gateway, self.notifier, self.audit = clock, gateway, notifier, audit
        self.nonces = NonceStore(settings.db_path)
        self.nodes = Nodes(Deps(
            settings, policy, services, clock, gateway, notifier, audit,
            self._titles_for, self._elevated, llm_client))
        self._tickets: dict[str, TicketEvent] = {}
        self._volume: dict[tuple, int] = {}
        self._fetched_to: datetime | None = None
        self.data_error: str | None = None
        self._lock = asyncio.Lock()
        self._saver_context = None
        self.graph = None
        self.slack = None
        self._board: tuple | None = None
        with closing(sqlite3.connect(settings.db_path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS cases (case_id TEXT PRIMARY KEY, opened TEXT)")

    @classmethod
    async def create(cls, settings: Settings, transport, llm_client=None) -> CaseService:
        policy = load_policy(ROOT / "config/policy.yaml")
        services = load_services(ROOT / "config/services.yaml")
        settings.db_path.parent.mkdir(parents=True, exist_ok=True)
        clock = MockClock(settings.data_dir / "clock.json")
        audit = AuditLog(settings.audit_path, clock)
        gateway = Gateway(PolicyEngine(policy, services), audit, transport)
        slack = SlackNotifier(settings.data_dir / "slack_threads.json", settings.slack_bot_token,
                              settings.slack_channel, settings.slack_webhook_url)
        notifier = Notifiers(MockOutbox(settings.outbox_dir, clock), slack)
        service = cls(settings, policy, services, clock, gateway, notifier, audit, llm_client)
        service.slack = slack
        service._saver_context = AsyncSqliteSaver.from_conn_string(str(settings.db_path))
        saver = await service._saver_context.__aenter__()
        service.graph = build_graph(service.nodes, saver)
        await service._try_refresh()
        for case_id in service._case_ids():
            await service._recover_safely(case_id)  # finish runs cut short by a restart
        return service

    async def close(self) -> None:
        await self.gateway.transport.close()
        if self._saver_context:
            await self._saver_context.__aexit__(None, None, None)
            self._saver_context = None

    # ---- data

    async def _refresh(self) -> None:
        """Pull new tickets and call counts through the gateway."""
        size = self.policy.detector.bucket_minutes
        now = self.clock.now()
        floor = datetime.fromtimestamp(bucket_index(now, size) * size * 60, IST)
        since = (self._fetched_to - timedelta(minutes=2 * size) if self._fetched_to
                 else floor - timedelta(weeks=self.policy.detector.baseline_weeks + 1))
        ctx = CaseContext(case_id="DETECT", tier="observe", service="", agent="detector")
        tickets, calls = await asyncio.gather(
            self.gateway.call("servicenow", "list_recent_tickets", {"since": since.isoformat()},
                              ctx, timeout_s=READ_TIMEOUT_S),
            self.gateway.call("contact_center", "get_call_volume", {"since": since.isoformat()},
                              ctx, timeout_s=READ_TIMEOUT_S),
        )
        for item in tickets["items"]:
            self._tickets[item["number"]] = TicketEvent.model_validate(item)
        for row in calls["items"]:
            key = (row["bucket_start"], row["intent"], row["queue"], row["location"])
            self._volume[key] = row["count"]
        self._fetched_to = floor

    async def _try_refresh(self) -> bool:
        """Refresh, telling a human once if detection data cannot be read."""
        try:
            await self._refresh()
        except Exception as error:
            if self.data_error is None:
                self.data_error = self._safe(f"Detection data unavailable: {error}")
                self.audit.append("SYSTEM", "sentinel", "detection_failed",
                                  {"error": self.data_error})
                self._notify_outage()
            return False
        if self.data_error is not None:
            self.audit.append("SYSTEM", "sentinel", "detection_restored", {})
            self.data_error = None
        return True

    def _safe(self, text: str) -> str:
        return mask(text, self.policy.sanitise)[:300]

    def _notify_outage(self) -> None:
        if not self.gateway.engine.can("notify.failure", "major", "sentinel", False).allowed:
            return
        to = ", ".join(f"{g}@example.com" for g in self.policy.approval.approvers["major"])
        subject = "[Sentinel] Detection data unavailable, human attention needed"
        try:
            self.notifier.send_email(to, subject, f"<p><strong>{AI_LABEL}</strong></p>"
                                     "<p>Surge detection and recovery checks are paused.</p>")
        except OSError as error:
            self.audit.append("SYSTEM", "sentinel", "notification_failed",
                              {"error": self._safe(str(error))})

    def _events(self) -> tuple[list[TicketEvent], list[CallEvent]]:
        calls = []
        for (start, intent, queue, location), count in self._volume.items():
            moment = datetime.fromisoformat(start)
            calls += [CallEvent.model_construct(
                call_id=f"{start}-{queue}-{location}-{i}", started_at=moment, intent=intent,
                queue=queue, location=location) for i in range(count)]
        return list(self._tickets.values()), calls

    def _titles_for(self, numbers: list[str]) -> list[str]:
        return [self._tickets[n].short_description for n in numbers if n in self._tickets]

    def _elevated(self, service: str, location: str | None) -> bool:
        tickets, calls = self._events()
        return is_elevated(tickets, calls, self.clock.now(), self.policy, self.services,
                           service, location)

    # ---- time

    async def advance(self, minutes: int) -> None:
        step = self.policy.recovery.check_interval_minutes
        for _ in range(minutes // step):
            self.clock.advance(step)
            await self.tick()

    async def tick(self) -> list[str]:
        """Run detection and time-based case handling. Returns newly opened case IDs."""
        async with self._lock:
            fresh = await self._try_refresh()
            now = self.clock.now()
            signals = detect(*self._events(), now, self.policy, self.services) if fresh else []
            states = {}
            for case_id in self._case_ids():
                try:  # one broken case must not stop the others
                    await self._recover(case_id)
                    if state := await self.state(case_id):
                        states[case_id] = state
                        await self._handle(state, signals, fresh)
                except Exception as error:
                    self._stuck(case_id, await self.state(case_id), error)
            return await self._open_new(signals, states, now) if fresh else []

    async def _recover(self, case_id: str) -> None:
        """Continue a run that stopped between nodes (crash, cancellation or error)."""
        snapshot = await self.graph.aget_state(self._config(case_id))
        if snapshot.next and not any(task.interrupts for task in snapshot.tasks):
            self.audit.append(case_id, "sentinel", "run_resumed", {"at": list(snapshot.next)})
            await self.graph.ainvoke(None, self._config(case_id))

    async def _recover_safely(self, case_id: str) -> None:
        try:
            await self._recover(case_id)
        except Exception as error:
            self._stuck(case_id, await self.state(case_id), error)

    def _stuck(self, case_id: str, state: dict, error: Exception) -> None:
        """Record the error and tell a human once. The next tick tries to continue the run."""
        message = self._safe(f"{type(error).__name__}: {error}")
        self.audit.append(case_id, "sentinel", "case_error", {"error": message})
        if not state.get("surge"):
            return
        try:
            self.nodes.report_failure(state, "workflow", message, "failure:stuck")
        except Exception as notify_error:
            self.audit.append(case_id, "sentinel", "notification_failed",
                              {"error": self._safe(str(notify_error))})

    async def _handle(self, state: dict, signals: list[SurgeSignal], fresh: bool) -> None:
        case_id, status = state["case_id"], state.get("status")
        approval = self.policy.approval
        if status == "monitoring":
            if fresh:  # never judge recovery on stale data
                await self._resume(case_id, {"type": "check"})
            return
        gate = state.get("pending_gate")
        if status in CLOSED or not gate:
            return
        now = self.clock.now()
        if gate == "propose":
            if fresh:
                await self._resume(
                    case_id, {"type": "reevaluate", "surge": self._updated(state, signals)})
            state = await self.state(case_id)
            if state.get("pending_gate") != "propose":
                return
            waited = now - datetime.fromisoformat(state["gate_opened_at"])
            if waited >= timedelta(minutes=approval.timeout_minutes):
                await self._resume(case_id, {"type": "expire"})
            elif not state["reminded"] and waited >= timedelta(minutes=approval.reminder_after_minutes):
                await self._resume(case_id, {"type": "remind"})
        elif now - datetime.fromisoformat(state["reminded_at"]) >= timedelta(
                minutes=approval.reminder_after_minutes):
            await self._resume(case_id, {"type": "remind"})

    def _updated(self, state: dict, signals: list[SurgeSignal]) -> dict:
        """The stored surge with newer duplicates; strength and corroboration never weaken."""
        old = SurgeSignal.model_validate(state["surge"])
        for new in signals:
            if (new.service, new.location) != (old.service, old.location):
                continue
            stronger = new if new.z_score > old.z_score else old
            numbers = set(old.candidate_ticket_numbers) | set(new.candidate_ticket_numbers)
            return stronger.model_copy(update={
                "surge_id": old.surge_id, "window_start": old.window_start,
                "window_end": new.window_end,
                "corroborated": old.corroborated or new.corroborated,
                "channels": sorted(set(old.channels) | set(new.channels), reverse=True),
                "candidate_ticket_numbers": sorted(numbers),
            }).model_dump(mode="json")
        return old.model_dump(mode="json")

    async def _open_new(self, signals, states: dict, now: datetime) -> list[str]:
        cooldown = timedelta(minutes=self.policy.detector.cooldown_minutes)
        busy = [
            SurgeSignal.model_validate(s["surge"]) for s in states.values()
            if s.get("status") != "observed" and (
                s.get("status") not in CLOSED
                or now - datetime.fromisoformat(s["closed_at"]) < cooldown)
        ]
        opened = []
        for signal in signals:
            case_id = f"CASE-{signal.surge_id}"
            previous = states.get(case_id)
            if previous and previous.get("status") != "observed":
                continue
            if not should_open_case(signal, busy, self.policy):
                continue
            if not previous:
                with closing(sqlite3.connect(self.settings.db_path)) as db, db:
                    db.execute("INSERT OR IGNORE INTO cases VALUES (?, ?)", (case_id, now.isoformat()))
                self.audit.append(case_id, "sentinel", "detection", signal.model_dump(
                    mode="json", exclude={"candidate_ticket_numbers"}))
                opened.append(case_id)
            try:
                await self.graph.ainvoke({
                    "case_id": case_id, "surge": signal.model_dump(mode="json"), "approvals": [],
                    "actions": [], "errors": [], "escalation_level": 0, "proposed_tier": None,
                    "assessment": previous.get("assessment") if previous else None,
                    "status": "observed",
                }, self._config(case_id))
            except Exception as error:
                self._stuck(case_id, await self.state(case_id), error)
            busy.append(signal)
        return opened

    # ---- decisions

    async def decide(self, case_id: str, gate: str, decision: str, approver_id: str, level: int,
                     comment: str | None = None, postmortem: str | None = None) -> None:
        async with self._lock:
            await self._recover_safely(case_id)
            state = await self._checked(case_id, gate, approver_id, level)
            await self._apply(state, decision, approver_id, comment, postmortem)

    async def decide_by_token(self, token: str, approver_id: str, comment: str | None = None,
                              postmortem: str | None = None) -> str:
        async with self._lock:
            payload = read(token, self.settings.approval_secret)
            await self._recover_safely(payload.case_id)
            state = await self.state(payload.case_id)
            if not state:
                raise DecisionRefused("unknown case")
            verify(token, self.settings.approval_secret, self.clock.now(),
                   state.get("escalation_level", 0), self.nonces, state.get("gate_id", ""))
            state = await self._checked(payload.case_id, payload.gate, approver_id, payload.level)
            before = len(state.get("approvals", []))
            decision = "approved" if payload.action == "approve" else "rejected"
            try:
                await self._apply(state, decision, approver_id, comment, postmortem)
            finally:  # a link is spent only once its decision is on record
                if await self._recorded(payload.case_id, before):
                    if not self.nonces.consume(payload.nonce):
                        raise LinkError("used")
            return payload.case_id

    async def _recorded(self, case_id: str, before: int) -> bool:
        return len((await self.state(case_id)).get("approvals", [])) > before

    async def _checked(self, case_id: str, gate: str, approver_id: str, level: int) -> dict:
        state = await self.state(case_id)
        if not state:
            raise DecisionRefused("unknown case")
        if state.get("pending_gate") != gate:
            raise DecisionRefused("no decision is pending at this gate")
        if state.get("escalation_level", 0) != level:
            raise DecisionRefused("this proposal has been superseded")
        if not self.nodes.d.gateway.engine.approver_allowed(state["proposed_tier"], approver_id):
            raise DecisionRefused(f"{approver_id} may not approve a {state['proposed_tier']} case")
        return state

    async def _apply(self, state, decision, approver_id, comment, postmortem) -> None:
        if decision not in ("approved", "rejected"):
            raise DecisionRefused("decision must be approved or rejected")
        case_id, before = state["case_id"], len(state.get("approvals", []))
        failure = None
        try:
            await self._resume(case_id, {
                "type": "approve" if decision == "approved" else "reject",
                "approver": approver_id, "comment": comment, "postmortem": postmortem,
            })
        except Exception as error:
            failure = error
        if not await self._recorded(case_id, before):
            raise DecisionRefused("The decision was not recorded. Please try again.") from failure
        if failure:  # recorded, but a later step broke: the next tick continues the run
            self._stuck(case_id, await self.state(case_id), failure)

    # ---- reading

    def policy_approvers(self, tier: str | None) -> list[str]:
        return self.gateway.engine.approvers_for(tier or "")

    def _config(self, case_id: str) -> dict:
        return {"configurable": {"thread_id": case_id}, "recursion_limit": 50}

    async def _resume(self, case_id: str, event: dict) -> None:
        await self.graph.ainvoke(Command(resume=event), self._config(case_id))

    def _case_ids(self) -> list[str]:
        with closing(sqlite3.connect(self.settings.db_path)) as db:
            return [row[0] for row in db.execute("SELECT case_id FROM cases ORDER BY opened, case_id")]

    async def state(self, case_id: str) -> dict:
        return dict((await self.graph.aget_state(self._config(case_id))).values)

    async def get(self, case_id: str) -> dict:
        state = await self.state(case_id)
        if not state:
            raise KeyError(case_id)
        state.pop("event", None)
        state["healthy_streak"] = state.get("healthy_streak", 0)
        state["tier"] = state.get("proposed_tier") or state.get("tier", "observe")
        state["action_plan"] = self.nodes.action_list(state, state.get("pending_gate") or "propose")
        state["audit"] = [e.model_dump(mode="json") for e in self.audit.read(case_id)]
        return state

    async def list(self) -> list[dict]:
        summaries = []
        for case_id in self._case_ids():
            state = await self.state(case_id)
            if not state.get("surge"):
                continue  # opened but never run
            assessment = state.get("assessment") or {}
            summaries.append({
                "case_id": case_id,
                "service": state["surge"]["service"],
                "location": state["surge"]["location"],
                "status": state.get("status"),
                "tier": state.get("proposed_tier") or state.get("tier", "observe"),
                "incident_type": state.get("incident_type", ""),
                "pending_gate": state.get("pending_gate"),
                "skeptic": (state.get("skeptic") or {}).get("verdict"),
                "linked": len((state.get("proposal") or {}).get("duplicate_ticket_numbers", []))
                if state.get("parent") else 0,
                "confidence": assessment.get("final_confidence"),
                "escalation_level": state.get("escalation_level", 0),
            })
        return summaries

    def board(self) -> list[dict]:
        """Every service: tickets plus calls in the last 5 minutes against its usual level."""
        now = self.clock.now()
        if self._board and self._board[0] == now:
            return self._board[1]
        size = self.policy.detector.bucket_minutes
        last = bucket_index(now, size) - 1
        intents = {i: key for key, s in self.services.items() for i in s.ivr_intents}
        series = {key: Series(size) for key in self.services}
        tickets, calls = self._events()
        for ticket in tickets:
            if ticket.service in series:
                series[ticket.service].add(ticket.opened_at)
        for call in calls:
            if call.intent in intents:
                series[intents[call.intent]].add(call.started_at)
        rows = [{
            "service": key, "name": service.name, "category": service.category,
            "observed": series[key].counts.get(last, 0),
            "expected": round(series[key].stats(last, self.policy.detector.baseline_weeks).mean, 1),
        } for key, service in self.services.items()]
        self._board = (now, rows)
        return rows

    def series(self, surge: dict) -> list[dict]:
        """Observed and expected ticket plus call counts for the surge chart."""
        size = self.policy.detector.bucket_minutes
        intents = set(self.services[surge["service"]].ivr_intents)
        counts = Series(size)
        tickets, calls = self._events()
        for ticket in tickets:
            if (ticket.service, ticket.location) == (surge["service"], surge["location"]):
                counts.add(ticket.opened_at)
        for call in calls:
            if call.intent in intents and call.location == surge["location"]:
                counts.add(call.started_at)
        start = bucket_index(datetime.fromisoformat(surge["window_start"]), size) - 12
        end = bucket_index(self.clock.now(), size)
        return [{
            "at": datetime.fromtimestamp(b * size * 60, IST).isoformat(),
            "observed": counts.counts.get(b, 0),
            "expected": round(counts.stats(b, self.policy.detector.baseline_weeks).mean, 2),
        } for b in range(start, end)]
