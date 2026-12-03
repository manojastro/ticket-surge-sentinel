"""Mask personal data and treat user text as untrusted data."""

import re

from sentinel.policy import Sanitise

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
PHONE = re.compile(r"(?<![\w-])(?:\+\d{1,3}[ -]?)?(?:\d[ -]?){9}\d(?![\w-])")
NAME = re.compile(r"\b([A-Z][a-z]+) ([A-Z][a-z]+)\b")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏‪-‮]")
MAX_TITLES, MAX_CHARS, MAX_TOKEN = 20, 200, 40
OPEN, CLOSE = "<untrusted_ticket_text>", "</untrusted_ticket_text>"


def mask(text: str, config: Sanitise) -> str:
    keep = set(config.keep_phrases)

    def name(match: re.Match) -> str:
        return match[0] if match[1] in keep or match[2] in keep else "[name]"

    text = EMAIL.sub("[email]", text)
    text = IP.sub("[ip]", text)
    text = PHONE.sub("[phone]", text)
    for pattern in config.id_patterns:
        text = re.sub(pattern, "[id]", text)
    return NAME.sub(name, text)


def sanitise_titles(texts: list[str], policy) -> list[str]:
    titles = []
    for raw in texts[:MAX_TITLES]:
        words = CONTROL.sub(" ", raw).split()
        clean = " ".join(word for word in words if len(word) <= MAX_TOKEN)
        titles.append(mask(clean, policy.sanitise)[:MAX_CHARS])
    return titles


def wrap_untrusted(titles: list[str]) -> str:
    """Delimit ticket text; angle brackets inside it cannot open or close tags."""
    body = "\n".join("- " + title.replace("<", "‹").replace(">", "›") for title in titles)
    return f"{OPEN}\n{body}\n{CLOSE}"
