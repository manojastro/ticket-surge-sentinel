from datetime import datetime, timedelta

from sentinel.clock import IST
from sentinel.detector.surge import detect, should_open_case
from sentinel.models import CallEvent, TicketEvent

NOW = datetime(2026, 12, 1, 10, 10, tzinfo=IST)  # the two latest buckets start 10:00 and 10:05


def tickets_at(start, count, service="vpn", location="chennai", text="VPN not connecting"):
    return [
        TicketEvent(number=f"INC-{start:%m%d%H%M}-{service}-{i}", opened_at=start + timedelta(seconds=i),
                    service=service, category=service, location=location, short_description=text)
        for i in range(count)
    ]


def calls_at(start, count, location="chennai"):
    return [
        CallEvent(call_id=f"C-{start:%m%d%H%M}-{i}", started_at=start + timedelta(seconds=i),
                  intent="vpn_issue", queue="remote-access", location=location)
        for i in range(count)
    ]


def history(make, per_bucket, weeks=4):
    """The same count in the matching and adjacent slots of earlier weeks."""
    events = []
    for week in range(1, weeks + 1):
        for offset in range(-20, 10, 5):
            events += make(NOW - timedelta(weeks=week) + timedelta(minutes=offset), per_bucket)
    return events


def run(policy, services, tickets, calls=()):
    return detect(list(tickets), list(calls), NOW, policy, services)


def test_spike_flags_within_two_buckets(policy, services):
    current = tickets_at(NOW - timedelta(minutes=5), 20)
    signals = run(policy, services, history(tickets_at, 2) + current)
    assert [s.service for s in signals] == ["vpn"]
    assert signals[0].observed == 20 and signals[0].z_score >= 5


def test_single_bucket_needs_z_critical(policy, services):
    # mean 4, sigma 1: 8 tickets is z=4, above threshold but below critical
    current = tickets_at(NOW - timedelta(minutes=5), 8)
    assert run(policy, services, history(tickets_at, 4) + current) == []


def test_two_buckets_at_z_threshold(policy, services):
    current = tickets_at(NOW - timedelta(minutes=10), 8) + tickets_at(NOW - timedelta(minutes=5), 8)
    signals = run(policy, services, history(tickets_at, 4) + current)
    assert len(signals) == 1
    assert signals[0].window_start == NOW - timedelta(minutes=10)


def test_below_min_count_never_flags(policy, services):
    current = tickets_at(NOW - timedelta(minutes=5), 7)
    assert run(policy, services, history(tickets_at, 0) + tickets_at(NOW - timedelta(weeks=4), 1) + current) == []


def test_incomplete_bucket_is_ignored(policy, services):
    assert run(policy, services, history(tickets_at, 1) + tickets_at(NOW, 30)) == []


def test_seasonal_monday_peak_not_flagged(policy, services):
    current = tickets_at(NOW - timedelta(minutes=10), 31) + tickets_at(NOW - timedelta(minutes=5), 33)
    assert run(policy, services, history(tickets_at, 30) + current) == []


def test_quiet_slot_with_zero_variance(policy, services):
    old = tickets_at(NOW - timedelta(weeks=5), 1)
    signals = run(policy, services, old + tickets_at(NOW - timedelta(minutes=5), 9))
    assert len(signals) == 1 and signals[0].expected_mean == 0


def test_cold_start_marks_low_history(policy, services):
    signals = run(policy, services, tickets_at(NOW - timedelta(minutes=5), 15))
    assert signals[0].low_history and signals[0].z_score == policy.detector.z_threshold
    assert run(policy, services, tickets_at(NOW - timedelta(minutes=5), 14)) == []


def test_corroboration_merges_channels(policy, services):
    current = tickets_at(NOW - timedelta(minutes=5), 20)
    calls = history(calls_at, 1) + calls_at(NOW - timedelta(minutes=5), 15)
    signals = run(policy, services, history(tickets_at, 1) + current, calls)
    assert len(signals) == 1 and signals[0].corroborated
    assert signals[0].channels == ["tickets", "ivr"]
    assert len(signals[0].candidate_ticket_numbers) == 20


def test_cooldown_blocks_until_regrowth(policy, services):
    current = tickets_at(NOW - timedelta(minutes=5), 20)
    signal = run(policy, services, history(tickets_at, 1) + current)[0]
    assert should_open_case(signal, [], policy)
    assert not should_open_case(signal, [signal], policy)
    bigger = signal.model_copy(update={"observed": 40, "surge_id": "SRG-other"})
    assert should_open_case(bigger, [signal], policy)


def test_detect_is_reproducible(policy, services):
    events = history(tickets_at, 1) + tickets_at(NOW - timedelta(minutes=5), 20)
    assert run(policy, services, events) == run(policy, services, list(reversed(events)))
