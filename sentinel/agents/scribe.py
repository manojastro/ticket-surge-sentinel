"""Scribe adds a short narrative to the template postmortem. Template only when Claude is off."""

from pydantic import BaseModel

from sentinel.agents.cleaning import clean
from sentinel.assessment.llm import ask_or_none

SYSTEM = """You are the Scribe on an IT incident team. Write a blameless postmortem narrative \
from the facts given: what users saw, how it was detected, what was done. Never blame people. \
Mark anything uncertain as "to confirm". You have no tools. Return only a JSON object."""
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"narrative": {"type": "string", "description": "At most 6 sentences."}},
    "required": ["narrative"],
}


class _Narrative(BaseModel):
    narrative: str


def narrative(template_draft: str, policy, settings, audit, case_id: str, client=None) -> str | None:
    answer = ask_or_none(settings, client, SYSTEM, f"Facts:\n{template_draft[:6000]}", SCHEMA,
                         _Narrative, audit, case_id, "scribe", policy)
    return clean(answer.narrative, policy, 1200) if answer else None
