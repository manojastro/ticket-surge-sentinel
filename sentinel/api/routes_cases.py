"""Read endpoints, metrics and mock-only development controls."""

import json

from fastapi import APIRouter, HTTPException, Request

from sentinel.agents import AGENTS
from sentinel.policy import load_policy
from sentinel.scenarios import SCENARIO_NAMES
from sentinel.settings import ROOT

router = APIRouter()


def _runtime(request: Request):
    return request.app.state.runtime


@router.get("/health")
async def health(request: Request):
    runtime = _runtime(request)
    return {"status": "ok", "mode": runtime.settings.mode, "llm": runtime.settings.llm,
            "scenario": runtime.scenario.name if runtime.scenario else None}


@router.get("/cases")
async def cases(request: Request):
    runtime = _runtime(request)
    async with runtime.lock:
        service, scenario = runtime.service, runtime.scenario
        permissions = load_policy(ROOT / "config/policy.yaml").agents
        body = {"scenarios": list(SCENARIO_NAMES), "llm": runtime.settings.llm, "cases": [],
                "scenario": None, "now": None, "watch": [], "banner": {}, "leadtime": None,
                "dev": runtime.settings.mode == "mock",
                "slack": bool(runtime.settings.slack_bot_token or runtime.settings.slack_webhook_url),
                "agents": {key: [name, job, permissions.get(key, [])]
                           for key, (name, job) in AGENTS.items()}}
        if not service:
            return body
        banner = runtime.settings.data_dir / "banner.json"
        now = service.clock.now()
        body.update(
            cases=await service.list(),
            now=now.isoformat(),
            scenario={"name": scenario.name, "title": scenario.title,
                      "service": scenario.service, "location": scenario.location},
            watch=service.series({"service": scenario.service, "location": scenario.location,
                                  "window_start": now.isoformat()}),
            banner=json.loads(banner.read_text()) if banner.exists() else {},
            warning=service.data_error,
            leadtime=next(iter(await runtime.lead_time()), None),
        )
        return body


@router.get("/cases/{case_id}")
async def case_detail(case_id: str, request: Request):
    runtime = _runtime(request)
    async with runtime.lock:
        service = runtime.service
        try:
            case = await service.get(case_id) if service else None
        except KeyError:
            case = None
        if not case:
            raise HTTPException(404, "unknown case")
        links = case.pop("links", None) or {}
        case["approval_links"] = (
            {name: f"/approvals/{token}" for name, token in links.items()}
            if runtime.settings.mode == "mock" else {})
        case["approvers"] = service.policy_approvers(case.get("proposed_tier"))
        case["series"] = service.series(case["surge"])
        case["service_name"] = service.services[case["surge"]["service"]].name
        return case


@router.get("/metrics/leadtime")
async def lead_time(request: Request):
    runtime = _runtime(request)
    report = ROOT / "reports" / "replay.json"
    async with runtime.lock:
        return {"current": await runtime.lead_time(),
                "replay": json.loads(report.read_text()) if report.exists() else []}


async def _dev_body(request: Request) -> dict:
    if request.app.state.runtime.settings.mode != "mock":
        raise HTTPException(404)
    # JSON only: a page on another site cannot send it without a preflight, which fails.
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, "send application/json")
    return await request.json()


@router.post("/dev/ingest-scenario")
async def ingest(request: Request):
    body = await _dev_body(request)
    if body.get("name") not in SCENARIO_NAMES:
        raise HTTPException(422, "unknown scenario")
    runtime = _runtime(request)
    async with runtime.lock:
        await runtime.load(body["name"])
    return {"loaded": body["name"]}


@router.post("/dev/advance-time")
async def advance(request: Request):
    body = await _dev_body(request)
    minutes = body.get("minutes")
    if not isinstance(minutes, int) or not 0 < minutes <= 180:
        raise HTTPException(422, "minutes must be between 1 and 180")
    runtime = _runtime(request)
    async with runtime.lock:
        if not runtime.service:
            raise HTTPException(409, "load a scenario first")
        await runtime.service.advance(minutes)
        return {"now": runtime.service.clock.now().isoformat()}
