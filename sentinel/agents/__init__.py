"""The agent team. Each agent has a name, a job and its own tool permissions (config/policy.yaml)."""

AGENTS = {
    "detector": ("Detector", "Spots the surge with statistics"),
    "network": ("Network investigator", "Probes, alerts and endpoint health"),
    "change": ("Change investigator", "Recent changes on the service"),
    "vendor": ("Vendor investigator", "Microsoft 365 and vendor service health"),
    "skeptic": ("Skeptic", "Argues it is not an outage"),
    "commander": ("Commander", "Weighs the findings and proposes"),
    "comms": ("Comms", "Drafts the IVR banner and user update"),
    "executor": ("Executor", "Carries out approved actions"),
    "scribe": ("Scribe", "Drafts the postmortem"),
}


def label(agent: str) -> str:
    return AGENTS.get(agent, (agent.title(), ""))[0]
