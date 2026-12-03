"""Group near-identical ticket descriptions with token Jaccard similarity."""

import re

from sentinel.models import TicketEvent

STOP_WORDS = frozenset(
    "a an the since on my please help today again urgent morning to from is in of and at for me i".split()
)


def tokens(text: str) -> frozenset[str]:
    words = re.sub(r"[^a-z\s]", " ", text.lower()).split()
    return frozenset(word for word in words if word not in STOP_WORDS)


def similarity(left: frozenset[str], right: frozenset[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def cluster_duplicates(tickets: list[TicketEvent], threshold: float) -> list[list[str]]:
    clusters: list[tuple[frozenset[str], list[str]]] = []
    for ticket in sorted(tickets, key=lambda item: (item.opened_at, item.number)):
        words = tokens(ticket.short_description)
        for representative, members in clusters:
            if similarity(words, representative) > threshold:
                members.append(ticket.number)
                break
        else:
            clusters.append((words, [ticket.number]))
    return [members for _, members in clusters]
