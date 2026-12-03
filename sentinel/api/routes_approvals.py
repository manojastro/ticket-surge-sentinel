"""Approval links: GET only shows a confirmation page; the decision is applied on POST."""

from html import escape
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from sentinel.cases import DecisionRefused
from sentinel.notify.approval_links import LinkError, read, verify
from sentinel.notify.notifier import AI_LABEL, GATE_BUTTONS

router = APIRouter()
TEMPLATE = Path(__file__).parent / "templates" / "approve.html"
STATUS = {"tampered": 400, "expired": 410, "wrong_level": 409, "superseded": 409, "used": 409,
          "not_pending": 409, "forbidden": 403}


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    html = TEMPLATE.read_text(encoding="utf-8")
    return HTMLResponse(html.replace("{{title}}", escape(title)).replace("{{body}}", body), status)


def _refused(request: Request, reason: str, message: str):
    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse({"reason": reason, "message": message}, STATUS[reason])
    return _page("Link refused", f"<p>{escape(message)}</p>", STATUS[reason])


def _list(values) -> str:
    return "<ul>" + "".join(f"<li>{escape(str(v))}</li>" for v in values) + "</ul>"


@router.get("/approvals/{token}")
async def confirm(token: str, request: Request):
    runtime = request.app.state.runtime
    async with runtime.lock:
        service = runtime.service
        try:
            payload = read(token, runtime.settings.approval_secret)
            case = await service.get(payload.case_id)
            verify(token, runtime.settings.approval_secret, service.clock.now(),
                   case["escalation_level"], service.nonces, case.get("gate_id", ""))
        except LinkError as error:
            return _refused(request, error.reason, f"This link is {error.reason.replace('_', ' ')}.")
        except (KeyError, AttributeError):
            return _refused(request, "not_pending", "This case is not available.")
        if case.get("pending_gate") != payload.gate:
            return _refused(request, "not_pending", "No decision is pending for this link.")
        return _page(f"Confirm: {payload.gate} gate", _confirmation(service, case, payload.gate))


def _confirmation(service, case: dict, gate: str) -> str:
    assessment = case["assessment"]
    approvers = "".join(
        f"<option>{escape(a)}</option>" for a in service.policy_approvers(case["proposed_tier"]))
    draft = ""
    if gate == "resolve":
        draft = ("<label>Postmortem draft (edit if needed)<textarea name='postmortem' rows='14'>"
                 f"{escape(case['postmortem_draft'])}</textarea></label>")
    forms = ""
    for action, label in GATE_BUTTONS[gate].items():
        if action in case.get("links", {}):
            forms += (
                f"<form method='post' action='/approvals/{escape(case['links'][action])}'>"
                f"<label>Your approver ID<select name='approver_id'>{approvers}</select></label>"
                "<label>Comment<input name='comment' maxlength='200'></label>"
                f"{draft if action == 'approve' else ''}"
                f"<button class='{action}'>{label}</button></form>")
    return "".join([
        f"<p class='gate'>Human approval required. {escape(AI_LABEL)}</p>",
        f"<p><b>{escape(case['service_name'] if 'service_name' in case else case['surge']['service'])}"
        f"</b>, {escape(str(case['surge']['location']))}. Tier <b>{escape(case['tier'])}</b>, "
        f"confidence {assessment['final_confidence']:.0%} "
        f"(assessed by {escape(assessment['assessment_source'])}).</p>",
        f"<p>{escape(assessment['hypothesis'])}</p>",
        "<h2>Evidence</h2>", _list(e["detail"] for e in case["evidence"]),
        "<h2>What approving will do</h2>", _list(case["action_plan"]),
        "<h2>Sample ticket titles (untrusted user text, masked)</h2>",
        _list(dict.fromkeys(case["titles"])),
        forms,
    ])


@router.post("/approvals/{token}")
async def apply(token: str, request: Request):
    origin = request.headers.get("origin")
    if origin is not None and urlparse(origin).netloc != request.headers.get("host"):
        return _refused(request, "forbidden", "Cross-site request refused.")
    raw = await request.body()
    if request.headers.get("content-type", "").startswith("application/json"):
        data = await request.json()
    else:
        data = {key: values[0] for key, values in parse_qs(raw.decode("utf-8")).items()}
    runtime = request.app.state.runtime
    async with runtime.lock:
        if not runtime.service:
            return _refused(request, "not_pending", "No case is loaded.")
        try:
            case_id = await runtime.service.decide_by_token(
                token, str(data.get("approver_id", "")), data.get("comment"), data.get("postmortem"))
        except LinkError as error:
            return _refused(request, error.reason, f"This link is {error.reason.replace('_', ' ')}.")
        except DecisionRefused as error:
            reason = "forbidden" if "may not approve" in str(error) else "not_pending"
            return _refused(request, reason, str(error))
        status = (await runtime.service.state(case_id))["status"]
    if "application/json" in request.headers.get("accept", ""):
        return {"case_id": case_id, "status": status}
    return _page("Decision recorded", f"<p>Case {escape(case_id)} is now <b>{escape(status)}</b>.</p>"
                                      "<p><a href='/incidents'>Back to the dashboard</a></p>")
