"""Replay a synthetic scenario and measure what Sentinel would have done.

Approvals are simulated: a major proposal is approved as soon as it appears, so later gates can be
exercised. Assisted proposals are left unanswered.
"""

import asyncio
import json
import tempfile
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path

from sentinel.audit import verify_chain
from sentinel.cases import CaseService, DecisionRefused
from sentinel.datagen import generate
from sentinel.scenarios import SCENARIO_NAMES, load_scenario, materialise
from sentinel.settings import ROOT, load_settings
from sentinel.transport import McpMemoryTransport

APPROVER, COMMENT = "im-01", "replay-simulated"
RANK = {"observe": 0, "assisted": 1, "major": 2}


@dataclass
class ReplayResult:
    scenario: str
    case_count: int
    tier: str | None
    first_proposal_at_min: int | None
    major_at_min: int | None
    declared_at_min: int | None
    lead_time_min: int | None
    duplicates_linked: int
    false_positive: bool
    writes_before_approval: int
    write_tools: list[str]
    audit_chain_ok: bool
    assessor: str


async def replay(name: str, work_dir: Path, base_dir: Path | None = None,
                 llm: str = "rules") -> ReplayResult:
    scenario = load_scenario(name)
    work = Path(work_dir)
    base_dir = Path(base_dir) if base_dir else ROOT / "data" / "mock" / "base"
    if not (base_dir / "tickets.jsonl").exists():
        generate(base_dir)
    settings = load_settings({
        "DATA_DIR": str(work / "runtime"), "DB_PATH": str(work / "sentinel.db"),
        "AUDIT_PATH": str(work / "audit.jsonl"), "OUTBOX_DIR": str(work / "outbox"),
    })
    if llm == "bedrock":
        live = load_settings()
        settings = replace(settings, llm="bedrock", aws_region=live.aws_region,
                           aws_profile=live.aws_profile, anthropic_model=live.anthropic_model,
                           bedrock_api_key=live.bedrock_api_key)
    materialise(scenario, base_dir, settings.data_dir)
    service = await CaseService.create(settings, McpMemoryTransport(settings.data_dir))
    try:
        await service.tick()
        for _ in range(scenario.duration_min // 5):
            await service.advance(5)
            await _approve(service)
        return await _measure(service, scenario, settings)
    finally:
        await service.close()


async def _approve(service: CaseService) -> None:
    for case in await service.list():
        state = await service.state(case["case_id"])
        gate = state.get("pending_gate")
        if not gate or (gate == "propose" and state["proposed_tier"] != "major"):
            continue
        try:
            await service.decide(case["case_id"], gate, "approved", APPROVER,
                                 state["escalation_level"], COMMENT)
        except DecisionRefused:
            continue  # this approver may not decide an assisted case


async def _measure(service: CaseService, scenario, settings) -> ReplayResult:
    events = service.audit.read()
    cases = await service.list()
    states = [await service.state(c["case_id"]) for c in cases]

    def minute(moment: datetime) -> int:
        return int((moment - scenario.t0).total_seconds() // 60)

    proposals = [e for e in events if e.action == "proposal"]
    major = next((minute(e.ts) for e in proposals if e.detail["tier"] == "major"), None)
    approved_cases: set[str] = set()
    early, write_tools = 0, []
    for event in events:
        if event.action == "approval_decision" and event.detail["decision"] == "approved":
            approved_cases.add(event.case_id)
        if event.action in ("tool_call", "tool_error") and event.detail.get("write"):
            write_tools.append(event.detail["tool"])
            early += event.case_id not in approved_cases
    tiers = [s.get("proposed_tier") or s.get("tier", "observe") for s in states]
    top = max(tiers, key=RANK.__getitem__, default=None)
    declared = scenario.actual_mi_at_min
    expected = scenario.expected_tiers
    linked = sum(
        len(s["proposal"]["duplicate_ticket_numbers"])
        for s in states if s.get("parent") and s.get("proposal"))
    assessors = {s["assessment"]["assessment_source"] for s in states if s.get("assessment")}
    return ReplayResult(
        scenario=scenario.name,
        case_count=len(cases),
        tier=top,
        first_proposal_at_min=minute(proposals[0].ts) if proposals else None,
        major_at_min=major,
        declared_at_min=declared,
        lead_time_min=declared - major if declared is not None and major is not None else None,
        duplicates_linked=linked,
        false_positive=bool(cases) and not expected or bool(top) and bool(expected) and top not in expected,
        writes_before_approval=early,
        write_tools=write_tools,
        audit_chain_ok=verify_chain(settings.audit_path)[0],
        assessor=", ".join(sorted(assessors)) or "-",
    )


def print_all() -> int:
    """Replay every scenario, print a table and write reports/replay.{json,md}."""
    async def run_all():
        results = []
        for name in SCENARIO_NAMES:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                results.append(await replay(name, Path(folder)))
        return results

    results = asyncio.run(run_all())
    header = ("| Scenario | Cases | Tier | Major at | Declared at | Lead (min) | Duplicates linked "
              "| False positive | Early writes |")
    rows = [header, "|" + "---|" * 9]
    for r in results:
        values = (r.scenario, r.case_count, r.tier, r.major_at_min, r.declared_at_min,
                  r.lead_time_min, r.duplicates_linked, "yes" if r.false_positive else "no",
                  r.writes_before_approval)
        rows.append("| " + " | ".join("-" if v is None else str(v) for v in values) + " |")
    table = "\n".join(rows)
    print(table)
    reports = ROOT / "reports"
    reports.mkdir(exist_ok=True)
    (reports / "replay.json").write_text(
        json.dumps([asdict(r) for r in results], indent=1), encoding="utf-8")
    (reports / "replay.md").write_text(
        "# Replay of synthetic scenarios\n\nTimes are minutes after the injected start. Declaration "
        "times are scripted, not measured. Approvals are simulated. Assessor: rules.\n\n"
        f"{table}\n", encoding="utf-8")
    failed = [r for r in results if r.false_positive or r.writes_before_approval]
    return 1 if failed else 0
