from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from sentinel.api.app import create_app
from sentinel.notify.approval_links import LinkPayload, sign
from sentinel.settings import load_settings
from sentinel.transport import McpMemoryTransport


@pytest.fixture
def settings(tmp_path):
    return load_settings({
        "DATA_DIR": str(tmp_path / "runtime"), "DB_PATH": str(tmp_path / "sentinel.db"),
        "AUDIT_PATH": str(tmp_path / "audit.jsonl"), "OUTBOX_DIR": str(tmp_path / "outbox"),
    })


@pytest.fixture
def client(settings, base_data):
    app = create_app(settings, transport_factory=McpMemoryTransport, base_dir=base_data)
    with TestClient(app) as test_client:
        yield test_client


def start(client, name="vpn_outage", minutes=10):
    assert client.post("/dev/ingest-scenario", json={"name": name}).status_code == 200
    assert client.post("/dev/advance-time", json={"minutes": minutes}).status_code == 200
    [case] = client.get("/cases").json()["cases"]
    return client.get(f"/cases/{case['case_id']}").json()


def decide(client, url, approver="im-01"):
    return client.post(url, data={"approver_id": approver}, headers={"accept": "application/json"})


def test_get_changes_nothing(client):
    case = start(client)
    page = client.get(case["approval_links"]["approve"])
    assert page.status_code == 200 and "Human approval required" in page.text
    after = client.get(f"/cases/{case['case_id']}").json()
    assert after["status"] == "awaiting_approval" and after["approvals"] == []


def test_post_applies_once(client):
    case = start(client)
    url = case["approval_links"]["approve"]
    assert decide(client, url).status_code == 200
    assert client.get(f"/cases/{case['case_id']}").json()["status"] == "monitoring"
    assert decide(client, url).status_code == 409


def test_reject_after_approve_is_refused(client):
    case = start(client)
    assert decide(client, case["approval_links"]["approve"]).status_code == 200
    assert decide(client, case["approval_links"]["reject"], "sdl-01").status_code == 409


def test_tampered_and_expired_links(client, settings):
    case = start(client)
    url = case["approval_links"]["approve"]
    tampered = decide(client, url[:-3] + ("AAA" if not url.endswith("AAA") else "BBB"))
    assert (tampered.status_code, tampered.json()["reason"]) == (400, "tampered")
    old = sign(LinkPayload(case_id=case["case_id"], gate="propose", action="approve", level=0,
                           exp=0, nonce="old"), settings.approval_secret)
    expired = decide(client, f"/approvals/{old}")
    assert (expired.status_code, expired.json()["reason"]) == (410, "expired")
    assert client.get(f"/approvals/{old}").status_code == 410


def test_superseded_level_link_is_refused(client):
    first = start(client, "m365_mail_outage", 5)
    client.post("/dev/advance-time", json={"minutes": 5})
    refused = decide(client, first["approval_links"]["approve"])
    assert (refused.status_code, refused.json()["reason"]) == (409, "wrong_level")


def test_unlisted_approver_is_forbidden(client):
    case = start(client)
    assert decide(client, case["approval_links"]["approve"], "stranger").status_code == 403
    assert decide(client, case["approval_links"]["approve"]).status_code == 200


def test_link_from_a_previous_run_is_refused(client):
    old = start(client)["approval_links"]["approve"]
    case = start(client)
    refused = decide(client, old)
    assert (refused.status_code, refused.json()["reason"]) == (409, "superseded")
    assert client.get(f"/cases/{case['case_id']}").json()["approvals"] == []


@pytest.mark.parametrize("origin", ["http://evil.example.com", "null"])
def test_cross_site_post_is_refused(client, origin):
    case = start(client)
    url = case["approval_links"]["approve"]
    forged = client.post(url, data={"approver_id": "im-01"}, headers={"origin": origin})
    assert forged.status_code == 403
    assert client.get(f"/cases/{case['case_id']}").json()["approvals"] == []
    own = client.post(url, data={"approver_id": "im-01"}, headers={"origin": "http://testserver"})
    assert own.status_code == 200


def test_dev_routes_can_be_disabled(settings, base_data):
    app = create_app(replace(settings, mode="live"), transport_factory=McpMemoryTransport,
                     base_dir=base_data)
    with TestClient(app) as locked:
        assert locked.post("/dev/advance-time", json={"minutes": 5}).status_code == 404


def test_dev_routes_need_json(client):
    response = client.post("/dev/advance-time", content=b'{"minutes": 5}',
                           headers={"content-type": "text/plain"})
    assert response.status_code == 415


def test_foreign_host_is_rejected(client):
    assert client.get("/cases", headers={"host": "evil.example.com"}).status_code == 400


def test_hostile_ticket_text_is_escaped(client, settings):
    case = start(client, "prompt_injection_ticket")
    assert any("<script>" in title for title in case["titles"])
    page = client.get(case["approval_links"]["approve"]).text
    assert "&lt;script&gt;" in page and "<script>alert" not in page
    for message in settings.outbox_dir.glob("*.html"):
        assert "<script>alert" not in message.read_text(encoding="utf-8")


def test_dashboard_and_lead_time(client):
    start(client)
    assert "Ticket Surge Sentinel" in client.get("/incidents").text
    [row] = client.get("/metrics/leadtime").json()["current"]
    assert row["lead_time_min"] > 0 and "synthetic" in row["label"]


def test_reloading_a_scenario_keeps_the_old_audit_log(client, settings):
    start(client)
    start(client, "password_expiry_wave")
    assert len(list(settings.audit_path.parent.glob("audit-*.jsonl"))) == 1
