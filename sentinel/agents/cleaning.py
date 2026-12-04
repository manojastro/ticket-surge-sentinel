"""Clean model-written text before anyone sees it."""

import re

from sentinel.assessment.sanitize import mask

SENTENCE_END = re.compile(r"[.!?](?=\s|$)")
URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")


def clean(text: str, policy, limit: int) -> str:
    text = URL.sub("", text)
    text = " ".join(text.split())
    text = mask(text, policy.sanitise)
    if len(text) <= limit:
        return text
    ends = [m.end() for m in SENTENCE_END.finditer(text) if m.end() <= limit]
    if ends and ends[-1] >= limit // 3:
        return text[: ends[-1]]
    return text[: limit - 1].rsplit(" ", 1)[0] + "…"
