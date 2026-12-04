"""The agent team. Each agent has a name, a job and its own tool permissions (config/policy.yaml)."""

AGENTS = {
    "detector": ("Detector", "Spots the surge with statistics"),
    "commander": ("Commander", "Dispatches investigators, weighs findings, proposes"),
    "network": ("Network investigator", "Probes, alerts and endpoint health"),
    "change": ("Change investigator", "Recent changes and releases"),
    "application": ("Application investigator", "Error rate and latency of the application"),
    "server": ("Server investigator", "Hosts, disks and services behind it"),
    "vendor": ("Vendor investigator", "Microsoft 365 and vendor service health"),
    "skeptic": ("Skeptic", "Argues it is not an outage"),
    "comms": ("Comms", "Drafts the IVR banner and user update"),
    "executor": ("Executor", "Carries out approved actions"),
    "scribe": ("Scribe", "Drafts the postmortem"),
}

CATEGORY_LABEL = {
    "network": "Network", "application": "Application", "server": "Server",
    "saas": "SaaS vendor", "identity": "Identity and access", "collaboration": "Collaboration",
    "end_user": "End-user devices",
}

# Which investigators the Commander sends, by service category.
DISPATCH = {
    "network": ["network", "change"],
    "application": ["network", "change", "application", "server"],
    "server": ["network", "change", "server"],
    "saas": ["network", "change", "vendor"],
    "identity": ["network", "change", "vendor"],
    "collaboration": ["network", "change", "vendor"],
    "end_user": ["network", "change", "server"],
}


def label(agent: str) -> str:
    return AGENTS.get(agent, (agent.title(), ""))[0]


def classify(category: str, fired: list[str]) -> str:
    """Incident type: what the evidence points at, else the service's own category."""
    if "server_health" in fired:
        return "Server"
    if "app_errors" in fired:
        return "Application"
    if "vendor_health" in fired:
        return "SaaS vendor"
    return CATEGORY_LABEL[category]
