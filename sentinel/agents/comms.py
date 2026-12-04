"""Comms drafts the IVR banner and a user status update. A human approves before use."""

from pydantic import BaseModel

from sentinel.agents.cleaning import clean
from sentinel.assessment.llm import ask_or_none
from sentinel.policy import Service

SYSTEM = """You are the Comms agent on an IT incident team. Write for employees who are calling \
the service desk. Plain, calm English. No blame, no guesses about cause, no promises of a fix \
time, no links, no names. You have no tools. Return only a JSON object matching the schema."""
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "banner": {"type": "string",
                   "description": "IVR message, one or two sentences, under 180 characters."},
        "status_update": {"type": "string",
                          "description": "Chat update, at most 3 sentences, under 330 characters."},
    },
    "required": ["banner", "status_update"],
}
BANNER_LIMIT, UPDATE_LIMIT = 200, 400


class CommsDraft(BaseModel):
    banner: str
    status_update: str


def draft_comms(service: Service, location: str | None, hypothesis: str, policy, settings, audit,
                case_id: str, client=None) -> tuple[CommsDraft, str]:
    where = (location or "all sites").title()
    prompt = (f"Service: {service.name}. Location: {where}. Team assessment: {hypothesis}.\n"
              "Write the IVR banner callers hear and a short status update for the company chat.")
    answer = ask_or_none(settings, client, SYSTEM, prompt, SCHEMA, CommsDraft, audit, case_id,
                         "comms", policy)
    if answer:
        return CommsDraft(banner=clean(answer.banner, policy, BANNER_LIMIT),
                          status_update=clean(answer.status_update, policy, UPDATE_LIMIT)), "bedrock"
    return CommsDraft(
        banner=service.banner_template.format(location=where),
        status_update=(f"We are investigating problems with {service.name} in {where}. "
                       "You do not need to raise a new ticket. We will post an update here."),
    ), "rules"
