"""Assessment by Claude on Amazon Bedrock, with a rules fallback. The model has no tools."""

from pydantic import ValidationError

from sentinel.assessment.evidence import decide_tier, score_evidence
from sentinel.assessment.prompts import SCHEMA, SYSTEM, build_prompt
from sentinel.assessment.sanitize import mask, sanitise_titles
from sentinel.audit import AuditLog
from sentinel.models import Assessment, Evidence, LlmAssessment, SurgeSignal
from sentinel.policy import Policy, Service
from sentinel.settings import Settings

FALLBACK_MODEL = "anthropic.claude-opus-4-8"
TIMEOUT_S = 45.0
MAX_TOKENS = 16000


def build_client(settings: Settings):
    """Bedrock client: a Bedrock API key if set, else the standard AWS credential chain."""
    from anthropic import AnthropicBedrockMantle
    from anthropic.lib.middleware import BetaRefusalFallbackMiddleware

    return AnthropicBedrockMantle(
        aws_region=settings.aws_region,
        api_key=settings.bedrock_api_key,
        aws_profile=None if settings.bedrock_api_key else settings.aws_profile,
        timeout=TIMEOUT_S,
        max_retries=0,
        middleware=[BetaRefusalFallbackMiddleware([{"model": FALLBACK_MODEL}])],
    )


def ask_json(client, model: str, system: str, prompt: str, schema: dict, model_cls):
    """One tool-less request with a JSON schema, retried once if the output does not validate."""
    for attempt in (1, 2):
        response = client.beta.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "low",  # short drafts; keeps the live demo responsive
                           "format": {"type": "json_schema", "schema": schema}},
        )
        if response.stop_reason in ("refusal", "max_tokens"):
            raise RuntimeError(f"model stopped: {response.stop_reason}")
        text = "".join(block.text for block in response.content if block.type == "text")
        try:
            return model_cls.model_validate_json(text)
        except ValidationError:
            if attempt == 2:
                raise
    raise AssertionError("unreachable")


def ask_or_none(settings: Settings, client, system: str, prompt: str, schema: dict, model_cls,
                audit: AuditLog, case_id: str, agent: str, policy: Policy):
    """Ask Claude for an agent; on any failure log it and return None so rules take over."""
    if settings.llm != "bedrock":
        return None
    audit.append(case_id, agent, "llm_request", {"model": settings.anthropic_model})
    try:
        return ask_json(client or build_client(settings), settings.anthropic_model, system,
                        prompt, schema, model_cls)
    except Exception as error:  # the case must keep running on rules
        reason = mask(f"{type(error).__name__}: {error}", policy.sanitise)[:300]
        audit.append(case_id, agent, "llm_fallback", {"reason": reason})
        return None


def _ask(client, model: str, prompt: str) -> LlmAssessment:
    return ask_json(client, model, SYSTEM, prompt, SCHEMA, LlmAssessment)


def _rules(surge: SurgeSignal, service: Service, score: int, fired: list[str],
           policy: Policy, skeptic: dict | None = None) -> LlmAssessment:
    tier = decide_tier(score, surge.corroborated, policy)
    where = (surge.location or "all sites").title()
    hypothesis = (f"Probable {service.name} outage affecting {where}" if tier != "observe"
                  else f"Elevated {service.name} volume in {where}, outage not supported")
    if skeptic and skeptic.get("verdict") == "benign":
        tier = "observe"
        hypothesis = (f"Expected {service.name} volume in {where}: {skeptic['reasons'][0]}. "
                      "No outage evidence")
    return LlmAssessment(
        hypothesis=hypothesis,
        affected_service=service.key,
        likely_scope=f"{where} users of {service.name}",
        llm_confidence=score / 100,
        recommended_tier=tier,
        rationale="Rule-based assessment. Signals fired: " + (", ".join(fired) or "none") + ".",
    )


def assess(surge: SurgeSignal, evidence: list[Evidence], titles: list[str], service: Service,
           policy: Policy, settings: Settings, audit: AuditLog, case_id: str,
           client=None, skeptic: dict | None = None) -> Assessment:
    score, fired = score_evidence(surge, evidence, policy)
    result, source = None, "rules"
    if settings.llm == "bedrock":
        safe = sanitise_titles(titles, policy)
        audit.append(case_id, "sentinel", "llm_request",
                     {"model": settings.anthropic_model, "titles": len(safe), "evidence_score": score})
        try:
            client = client or build_client(settings)
            result = _ask(client, settings.anthropic_model,
                          build_prompt(surge, evidence, safe, service, score))
            source = "bedrock"
        except Exception as error:  # any failure must leave the case running on rules
            reason = mask(f"{type(error).__name__}: {error}", policy.sanitise)[:300]
            audit.append(case_id, "sentinel", "llm_fallback", {"reason": reason})
    result = result or _rules(surge, service, score, fired, policy, skeptic)
    assessment = Assessment(
        **{**result.model_dump(), "affected_service": service.key},
        evidence_score=score,
        final_confidence=min(result.llm_confidence, score / 100),
        fired_signals=fired,
        assessment_source=source,
    )
    audit.append(case_id, "llm" if source == "bedrock" else "sentinel", "assessment", {
        "source": source, "evidence_score": score, "final_confidence": assessment.final_confidence,
        "recommended_tier": assessment.recommended_tier,
        "hypothesis": mask(assessment.hypothesis, policy.sanitise)[:300],
    })
    return assessment
