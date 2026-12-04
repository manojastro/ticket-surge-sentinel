"""Clean model-written text before anyone sees it."""

import re

from sentinel.assessment.sanitize import mask

URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")


def clean(text: str, policy, limit: int) -> str:
    text = URL.sub("", text)
    text = " ".join(text.split())
    text = mask(text, policy.sanitise)
    if len(text) > limit:
        text = text[: limit - 1].rsplit(" ", 1)[0] + "…"
    return text
