"""Build the submission PDFs. Figures come from reports/replay.json; nothing is typed by hand.

python scripts/tasks.py submission --registrant NAME --emp-id ID
"""

import argparse
import json
import sys
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pypdf import PdfWriter  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.pagesizes import A4, landscape  # noqa: E402
from reportlab.lib.styles import getSampleStyleSheet  # noqa: E402
from reportlab.lib.units import mm  # noqa: E402
from reportlab.pdfgen.canvas import Canvas  # noqa: E402
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle  # noqa: E402

from sentinel.settings import ROOT  # noqa: E402

STYLES = getSampleStyleSheet()
for name, size in (("Title", 17), ("Heading2", 12), ("BodyText", 9.5)):
    STYLES[name].fontSize = size
    STYLES[name].leading = size * 1.28


def bedrock_status(proof: Path) -> tuple[bool, str]:
    if proof.exists():
        data = json.loads(proof.read_text(encoding="utf-8"))
        if data.get("source") == "bedrock":
            return True, f"Used: live call verified on {data['date']} ({data['model']})"
    return False, "Integrated in code, not yet verified with a live call"


def replay_rows() -> list[dict]:
    return json.loads((ROOT / "reports" / "replay.json").read_text(encoding="utf-8"))


def _p(text: str, style: str = "BodyText") -> Paragraph:
    return Paragraph(escape(text), STYLES[style])


def _table(rows: list[list[str]], widths: list[float]) -> Table:
    table = Table([[_p(str(cell)) for cell in row] for row in rows],
                  colWidths=[w * mm for w in widths], repeatRows=1)
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8c2cc")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dde6ef")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return table


def _document(path: Path, story: list) -> Path:
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                      topMargin=13 * mm, bottomMargin=13 * mm, title=path.stem).build(story)
    return path


def solution_summary(path: Path, status: str) -> Path:
    # The replay figures below always come from the rules assessor.
    rows = replay_rows()
    names = {"vpn_outage": "VPN outage", "m365_mail_outage": "Mail outage",
             "monday_morning_normal": "Normal Monday rush",
             "password_expiry_wave": "Password expiry wave",
             "localised_network_blip": "Short network blip",
             "prompt_injection_ticket": "VPN outage with hostile ticket text",
             "hr_portal_app_outage": "HR Portal application outage",
             "file_server_down": "File server down"}
    results = [["Replayed scenario", "Highest tier", "Major proposal", "Scripted declaration",
                "Lead (min)"]]
    for r in rows:
        results.append([
            names[r["scenario"]], r["tier"] or "no case",
            f"T+{r['major_at_min']}" if r["major_at_min"] is not None else "none",
            f"T+{r['declared_at_min']}" if r["declared_at_min"] is not None else "none",
            r["lead_time_min"] if r["lead_time_min"] is not None else "-"])
    non_outage = [r for r in rows if r["declared_at_min"] is None]
    assisted = sum(r["tier"] == "assisted" for r in non_outage)
    major = sum(r["tier"] == "major" for r in non_outage)
    early = sum(r["writes_before_approval"] for r in rows)
    story = [
        _p("Ticket Surge Sentinel: solution summary", "Title"),
        _p("KNOWEMBER 2026 CIS Agentic AI Hackathon. Theme: SRE Model, Full Stack IT Operations. "
           "Proof of concept on synthetic data."),
        _p("Problem", "Heading2"),
        _p("Users often report an outage before monitoring does. They raise tickets and call the IVR "
           "within minutes, and each contact is handled separately. The service desk and incident "
           "managers see the pattern late, work duplicate tickets and answer repeat calls. This MVP "
           "has not measured how often this happens in a real estate; that is the first step with "
           "real history."),
        _p("Solution", "Heading2"),
        _p("Sentinel treats ticket and call volume as an early warning signal and works each surge "
           "with a team of eleven agents in a shared war room, shown on the dashboard and posted to "
           "a Slack thread. It covers network, application, server, SaaS, identity, collaboration "
           "and end-user incidents. A Detector spots the surge with statistics. A Commander "
           "dispatches the right investigators for the service type: Network, Change, "
           "Application, Server or Vendor, in parallel through MCP tools, each allowed only its "
           "own tools. A "
           "Skeptic argues it is not an outage, so planned events do not page anyone. The Commander "
           "weighs the findings and labels the incident type, Comms drafts the IVR banner and "
           "user update, an Executor acts "
           "only after a human approves, and a Scribe drafts the blameless postmortem. Claude on "
           "Amazon Bedrock writes the Commander, Skeptic, Comms and Scribe text when enabled; "
           "built-in rules in this replay."),
        Spacer(1, 2 * mm),
        _table([
            ["User", "Inputs", "Outputs"],
            ["Service desk leads and incident managers",
             "Tickets, IVR calls, alerts, probes, changes, vendor health",
             "Proposal for approval, incident, links, notices, IVR banner, postmortem draft"],
        ], [48, 62, 68]),
        _p("What the agent decides, and what it does not", "Heading2"),
        _p("Code decides whether a surge exists and which tier applies (observe, assisted, major) "
           "from a 0-100 evidence score. The model explains: it gets masked evidence, has no tools, "
           "returns schema-checked JSON, and its confidence is capped by the evidence score. If it "
           "is unavailable, built-in rules take over and the screen says so."),
        _p("Governance", "Heading2"),
        _p("Allow-listed tools through one gateway, which also checks each agent's own tool list "
           "(only the Executor can write); the Skeptic can lower a tier but never raise one; "
           "writes need a recorded human approval for that "
           "step; signed, expiring, single-use approval links that apply only on confirmation; "
           "idempotent writes with no silent retry; masked ticket text; hash-chained audit log; "
           "policy file validated at startup. Entra ID sign-in for approvers is planned for "
           "production and not built."),
        _p("Results: replay of synthetic data", "Heading2"),
        _table(results, [64, 28, 28, 32, 22]),
        Spacer(1, 3 * mm),
        _p("Metric: detection lead time in minutes. Baseline: the declaration time scripted in each "
           f"scenario. After: the time of Sentinel's major proposal. Sample: {len(rows)} replayed "
           f"scenarios, of which {len(rows) - len(non_outage) - 1} are distinct outages (network, "
           "SaaS, application, server) and 1 is a copy of the VPN outage with hostile text. "
           "Method: python scripts/tasks.py demo --auto, rules assessor, 5-minute steps."),
        _p(f"Non-outage scenarios: {len(non_outage)}. Raised to major: {major}. Raised an assisted "
           f"proposal a human would have to review: {assisted}. Writes before approval across all "
           f"runs: {early}."),
        _p("Limitations", "Heading2"),
        _p("These are not production results. The scenario timelines were written by the team, so "
           "the lead time shows how the mechanism behaves, not what it will save. It is measured to "
           "the proposal and excludes human review time, because approvals were simulated. All "
           "ServiceNow, Genesys, monitoring, email and Teams integrations are simulated. A surge "
           "spread thinly across sites can be missed."),
        _p("Targets, not results: 50% faster detection and 30% fewer duplicate tickets and calls."),
        _p("Next steps", "Heading2"),
        _p("Replay real past outages to establish a true baseline and false-positive rate; add "
           "read-only ServiceNow and monitoring adapters; add Entra ID sign-in; host on AWS."),
        _p(f"Amazon Bedrock: {status}."),
    ]
    return _document(path, story)


def aws_summary(path: Path, status: str, live: bool) -> Path:
    story = [
        _p("Ticket Surge Sentinel: AWS services summary", "Title"),
        _p("Used by the proof of concept" if live else "Integrated, not yet used live", "Heading2"),
        _table([
            ["AWS service", "Role", "Status"],
            ["Amazon Bedrock (Claude Opus 5.5, fallback Claude Opus 4.8)",
             "Writes the hypothesis, likely scope, confidence and rationale from masked evidence. "
             "No tools. Output checked against a schema.", status],
            ["AWS IAM (standard credential chain)",
             "Signs Bedrock requests. No keys in the repository. Tool server processes are not "
             "passed AWS environment variables.",
             "Used whenever Bedrock is called" if live else "Needed for Bedrock, not yet exercised"],
        ], [50, 88, 40]),
        _p("Data sent to Bedrock", "Heading2"),
        _p("Surge numbers, evidence summaries, the service catalogue entry and at most 20 ticket "
           "titles, each masked and cut to 200 characters. Only synthetic data is used. A case "
           "calls the model again only when its evidence changes."),
        _p("Failure behaviour", "Heading2"),
        _p("A declined request is retried on the fallback model. Invalid output is retried once. "
           "Credential errors, timeouts (45 s) and truncated output fall back to rules."),
        _p("Planned for production, not built", "Heading2"),
        _table([
            ["AWS service", "Intended role", "Status"],
            ["Amazon ECS on AWS Fargate", "Host the API, workflow and tool servers", "Planned"],
            ["Amazon RDS or DynamoDB", "Case state, checkpoints, used approval nonces", "Planned"],
            ["Amazon S3 with Object Lock", "Tamper-resistant audit retention", "Planned"],
            ["AWS Secrets Manager", "Integration tokens and the approval signing key", "Planned"],
            ["Amazon EventBridge Scheduler", "Wall-clock detection and recovery checks", "Planned"],
            ["Amazon CloudWatch", "Logs, metrics and alarms for the agent", "Planned"],
        ], [50, 88, 40]),
        _p("Everything else in the proof of concept runs locally. ServiceNow, Genesys, monitoring, "
           "email and Teams are simulated."),
    ]
    return _document(path, story)


def architecture(path: Path, live: bool) -> Path:
    width, height = landscape(A4)
    canvas = Canvas(str(path), pagesize=(width, height))
    canvas.setTitle("architecture")
    fills = {"local": "#e8eef5", "sim": "#f2f2f2", "aws": "#ffe8c2", "human": "#d9f0df",
             "planned": "#ffffff"}

    def box(x, y, w, h, kind, title, *lines):
        canvas.setFillColor(colors.HexColor(fills[kind]))
        canvas.setStrokeColor(colors.HexColor("#33475b"))
        canvas.setDash(*((4, 3) if kind in ("sim", "planned") else (1, 0)))
        canvas.roundRect(x * mm, y * mm, w * mm, h * mm, 2 * mm, fill=1)
        canvas.setDash()
        canvas.setFillColor(colors.black)
        canvas.setFont("Helvetica-Bold", 9.5)
        canvas.drawCentredString((x + w / 2) * mm, (y + h - 5.5) * mm, title)
        canvas.setFont("Helvetica", 8)
        for index, line in enumerate(lines):
            canvas.drawCentredString((x + w / 2) * mm, (y + h - 10.5 - index * 4) * mm, line)

    def arrow(x1, y1, x2, y2, label=""):
        canvas.setStrokeColor(colors.HexColor("#33475b"))
        canvas.setFillColor(colors.HexColor("#33475b"))
        canvas.line(x1 * mm, y1 * mm, x2 * mm, y2 * mm)
        canvas.circle(x2 * mm, y2 * mm, 0.9 * mm, fill=1)
        if label:
            canvas.setFont("Helvetica-Oblique", 7.5)
            if abs(x2 - x1) < 1:  # vertical flow: label beside the line
                canvas.drawString((x1 + 2) * mm, ((y1 + y2) / 2) * mm, label)
            else:  # sideways flow: label centred above the line
                canvas.drawCentredString(((x1 + x2) / 2) * mm, (max(y1, y2) + 1.5) * mm, label)

    canvas.setFont("Helvetica-Bold", 16)
    canvas.drawString(12 * mm, 197 * mm, "Ticket Surge Sentinel: architecture and data flow")
    canvas.setFont("Helvetica", 9)
    canvas.drawString(12 * mm, 191 * mm, "Dot marks the destination of each flow. Dashed boxes are "
                                         "simulated or planned. All data is synthetic.")

    box(12, 163, 62, 20, "sim", "ServiceNow tickets", "simulated")
    box(12, 138, 62, 20, "sim", "Genesys IVR calls", "simulated")
    box(92, 148, 66, 30, "local", "Surge detector", "seasonal baseline + z-score",
        "duplicate clustering", "code only")
    arrow(74, 173, 92, 168)
    arrow(74, 148, 92, 158)

    box(92, 82, 100, 50, "local", "Agent team on LangGraph (checkpointed)",
        "Commander dispatches by service type:",
        "Network | Change | App | Server | Vendor (parallel)", "Skeptic > Commander > Comms",
        "HUMAN GATE 1: approve > Executor acts", "monitor recovery > HUMAN GATE 2",
        "Executor closes > Scribe drafts postmortem", "HUMAN GATE 3: resolve",
        "war room: dashboard + Slack thread")
    arrow(125, 148, 125, 132, "surge signal")

    label = "AWS: live call verified" if live else "AWS: integrated, live call not yet verified"
    box(218, 112, 66, 32, "aws", "Amazon Bedrock", "Claude: hypothesis and confidence",
        "no tools, schema-checked JSON", label)
    arrow(192, 118, 218, 125, "masked evidence")
    box(218, 82, 66, 22, "human", "Approvers", "dashboard + signed approval links")
    arrow(192, 94, 218, 94, "approval request")

    box(92, 48, 100, 20, "local", "MCP gateway", "allow-list, approval check, timeouts, audit")
    arrow(142, 82, 142, 68, "tool calls")
    for index, (title, line) in enumerate((
            ("servicenow", "tickets, incidents"), ("observability", "alerts, changes, health"),
            ("probes", "fixed targets"), ("contact_center", "call volume, IVR banner"))):
        x = 12 + index * 55
        box(x, 18, 50, 18, "sim", f"MCP: {title}", line, "mock data")
        arrow(142, 48, x + 25, 36)

    box(12, 100, 62, 22, "local", "Audit log", "append-only, hash chained")
    arrow(92, 108, 74, 111)
    box(12, 70, 62, 22, "local", "Slack war room", "agent thread + approval links",
        "(email and Teams: mock outbox)")
    arrow(92, 90, 74, 82)

    box(236, 18, 49, 52, "planned", "Planned on AWS", "not built:", "ECS on Fargate",
        "RDS or DynamoDB", "S3 Object Lock", "Secrets Manager", "EventBridge", "CloudWatch")
    canvas.showPage()
    canvas.save()
    return path


def team_page(path: Path) -> Path:
    lines = (ROOT / "docs" / "submission" / "team.md").read_text(encoding="utf-8").splitlines()
    rows = [["Field", "Value"]] + [list(map(str.strip, x.split(":", 1))) for x in lines if ":" in x]
    return _document(path, [_p("Ticket Surge Sentinel: team and contact details", "Title"),
                            _table(rows, [55, 123])])


def build(out_dir: Path, registrant: str | None, emp_id: str | None,
          bedrock_proof: Path | None = None) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    live, status = bedrock_status(bedrock_proof or ROOT / "reports" / "bedrock.json")
    built = [
        solution_summary(out / "solution-summary.pdf", status),
        architecture(out / "architecture.pdf", live),
        aws_summary(out / "aws-services-summary.pdf", status, live),
        team_page(out / "team.pdf"),
    ]
    if registrant and emp_id:
        merged = out / f"{registrant}_{emp_id}_artifact.pdf"
        writer = PdfWriter()
        for part in built:
            writer.append(str(part))
        with merged.open("wb") as handle:
            writer.write(handle)
        built.append(merged)
    return built


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registrant")
    parser.add_argument("--emp-id")
    args = parser.parse_args()
    for path in build(ROOT / "docs" / "submission" / "out", args.registrant, args.emp_id):
        print(path)
    if "[fill in]" in (ROOT / "docs" / "submission" / "team.md").read_text(encoding="utf-8"):
        print("WARNING: docs/submission/team.md still has [fill in] fields.")
    if not (args.registrant and args.emp_id):
        print("Add --registrant and --emp-id to also build the merged artifact PDF.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
