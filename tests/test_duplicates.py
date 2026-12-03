from datetime import datetime

from sentinel.clock import IST
from sentinel.detector.duplicates import cluster_duplicates
from sentinel.models import TicketEvent


def ticket(number, text):
    return TicketEvent(number=number, opened_at=datetime(2026, 12, 1, 10, tzinfo=IST), service="vpn",
                       category="vpn", short_description=text)


def test_groups_similar_and_separates_distinct():
    tickets = [
        ticket("INC1", "VPN not connecting since 9"),
        ticket("INC2", "vpn not connecting since morning"),
        ticket("INC3", "Printer out of toner"),
    ]
    assert cluster_duplicates(tickets, 0.6) == [["INC1", "INC2"], ["INC3"]]


def test_empty_description_stays_alone():
    tickets = [ticket("INC1", "!!! 123"), ticket("INC2", "??? 456")]
    assert cluster_duplicates(tickets, 0.6) == [["INC1"], ["INC2"]]
