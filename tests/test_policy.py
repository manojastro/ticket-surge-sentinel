import pytest

from sentinel.policy import PolicyEngine, PolicyError, load_policy, load_services
from sentinel.settings import ROOT, load_settings


@pytest.fixture
def engine():
    services = load_services(ROOT / "config/services.yaml")
    return PolicyEngine(load_policy(ROOT / "config/policy.yaml"), services)


def test_unlisted_tool_is_blocked(engine):
    assert not engine.can("servicenow.delete_ticket", "major", "sentinel", True).allowed


def test_write_needs_approval(engine):
    assert not engine.can("servicenow.create_major_incident", "major", "sentinel", False).allowed
    assert engine.can("servicenow.create_major_incident", "major", "sentinel", True).allowed


def test_llm_actor_can_do_nothing(engine):
    assert not engine.can("servicenow.list_recent_tickets", "major", "llm", True).allowed


def test_assisted_cannot_set_banner(engine):
    assert not engine.can("contact_center.set_ivr_banner", "assisted", "sentinel", True).allowed


def test_observe_tier_cannot_write(engine):
    assert not engine.can("servicenow.link_tickets", "observe", "sentinel", True).allowed


def test_observe_tier_can_read(engine):
    assert engine.can("probes.run_probe", "observe", "sentinel", False).allowed


def test_approval_request_needs_no_approval(engine):
    assert engine.can("notify.approval_request", "assisted", "sentinel", False).allowed
    assert not engine.can("notify.resolver_email", "assisted", "sentinel", False).allowed


def test_approver_by_tier(engine):
    assert engine.approver_allowed("major", "im-01")
    assert engine.approver_allowed("major", "sdl-01")
    assert not engine.approver_allowed("assisted", "im-01")
    assert not engine.approver_allowed("major", "stranger")


def test_invalid_policy_fails_closed(tmp_path):
    path = tmp_path / "policy.yaml"
    path.write_text("tiers: {}")
    with pytest.raises(PolicyError):
        load_policy(path)


def test_gap_in_tier_ranges_is_rejected(tmp_path):
    text = (ROOT / "config/policy.yaml").read_text().replace("min_score: 40", "min_score: 45")
    path = tmp_path / "policy.yaml"
    path.write_text(text)
    with pytest.raises(PolicyError):
        load_policy(path)


def test_live_mode_refused():
    with pytest.raises(PolicyError):
        load_settings({"SENTINEL_MODE": "live"})


def test_defaults_are_offline():
    settings = load_settings({})
    assert (settings.mode, settings.llm) == ("mock", "rules")
    assert settings.anthropic_model == "anthropic.claude-opus-5-5"


def test_bedrock_needs_region():
    with pytest.raises(PolicyError):
        load_settings({"SENTINEL_LLM": "bedrock"})
