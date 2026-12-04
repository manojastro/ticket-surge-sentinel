import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from sentinel.assessment import llm
from sentinel.assessment.evidence import build_evidence
from sentinel.audit import AuditLog
from sentinel.clock import MockClock
from sentinel.settings import load_settings
from tests.test_evidence import NOW, raw, surge

GOOD = {"hypothesis": "VPN gateway fault", "affected_service": "vpn", "likely_scope": "Chennai",
        "llm_confidence": 0.99, "recommended_tier": "major", "rationale": "Probe failed."}


def reply(text, stop_reason="end_turn"):
    return SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)])


class FakeClient:
    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.requests.append(kwargs)
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def bedrock():
    return load_settings({"SENTINEL_LLM": "bedrock", "AWS_REGION": "us-east-1"})


@pytest.fixture
def run(tmp_path, policy, services):
    audit = AuditLog(tmp_path / "audit.jsonl", MockClock(tmp_path / "clock.json", NOW))

    def _run(settings, client=None, data=None, titles=("Ravi Kumar john@example.com vpn down",)):
        signal = surge()
        evidence = build_evidence(data or raw(probe_failed=True), signal, NOW)
        return llm.assess(signal, evidence, list(titles), services["vpn"], policy, settings, audit,
                          "CASE-1", client=client)
    return _run


def test_request_has_no_tools_and_masked_titles(run, bedrock):
    client = FakeClient(reply(json.dumps(GOOD)))
    run(bedrock, client)
    request = client.requests[0]
    assert "tools" not in request
    assert request["output_config"]["format"]["type"] == "json_schema"
    assert "john@example.com" not in json.dumps(request["messages"])
    assert "never" in request["system"].lower()


def test_confidence_is_capped_by_evidence(run, bedrock):
    result = run(bedrock, FakeClient(reply(json.dumps(GOOD))))
    assert (result.evidence_score, result.llm_confidence, result.final_confidence) == (60, 0.99, 0.6)
    assert result.assessment_source == "bedrock"


def test_invalid_output_is_retried_once(run, bedrock):
    client = FakeClient(reply("not json"), reply(json.dumps(GOOD)))
    assert run(bedrock, client).assessment_source == "bedrock"
    assert len(client.requests) == 2


def test_twice_invalid_uses_rules(run, bedrock):
    client = FakeClient(reply("no"), reply('{"llm_confidence": 7}'))
    assert run(bedrock, client).assessment_source == "rules"
    assert len(client.requests) == 2


@pytest.mark.parametrize("failure", [
    reply("", "refusal"), reply("{", "max_tokens"),
    RuntimeError("Unable to locate credentials"), TimeoutError("slow"),
])
def test_failures_fall_back_to_rules(run, bedrock, failure):
    client = FakeClient(failure)
    result = run(bedrock, client)
    assert result.assessment_source == "rules" and result.final_confidence == 0.6
    assert len(client.requests) == 1


def test_client_construction_failure_uses_rules(run, bedrock, monkeypatch):
    def broken(settings):
        raise RuntimeError("no credentials")
    monkeypatch.setattr(llm, "build_client", broken)
    assert run(bedrock).assessment_source == "rules"


def test_default_settings_never_build_a_client(run, monkeypatch):
    monkeypatch.setattr(llm, "build_client", lambda s: pytest.fail("client built in rules mode"))
    assert run(load_settings({})).assessment_source == "rules"


def test_model_cannot_redirect_the_service(run, bedrock):
    result = run(bedrock, FakeClient(reply(json.dumps({**GOOD, "affected_service": "sap"}))))
    assert result.affected_service == "vpn"


def test_client_has_timeout_and_no_silent_retries(bedrock):
    client = llm.build_client(replace(bedrock, aws_profile=None))
    assert client.max_retries == 0 and client.timeout == llm.TIMEOUT_S


def test_bedrock_api_key_is_used_and_never_shown():
    settings = load_settings({"SENTINEL_LLM": "bedrock", "AWS_REGION": "us-east-1",
                              "AWS_PROFILE": "ignored-when-a-key-is-set",
                              "AWS_BEARER_TOKEN_BEDROCK": "test-key-123"})
    assert "test-key-123" not in repr(settings)
    assert llm.build_client(settings).api_key == "test-key-123"
