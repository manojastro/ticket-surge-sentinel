"""Surge detection over completed time buckets."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from sentinel.clock import IST
from sentinel.detector.baseline import Series, bucket_index
from sentinel.detector.duplicates import cluster_duplicates
from sentinel.models import CallEvent, SurgeSignal, TicketEvent
from sentinel.policy import Policy, Service


@dataclass(frozen=True)
class _Flag:
    start: int  # first bucket of the run
    observed: int
    mean: float
    z: float
    low_history: bool


def _judge(series: Series, bucket: int, policy: Policy) -> tuple[bool, float, float, bool]:
    """(elevated, z, mean, low_history) for one bucket."""
    config = policy.detector
    observed = series.counts.get(bucket, 0)
    stats = series.stats(bucket, config.baseline_weeks)
    if stats.history_weeks < config.min_history_weeks:
        return observed >= config.cold_start_min_count, config.z_threshold, stats.mean, True
    sigma = max(stats.std, config.sigma_floor, 0.25 * stats.mean)
    z = (observed - stats.mean) / sigma
    return observed >= config.min_count and z >= config.z_threshold, z, stats.mean, False


def _flag(series: Series, last: int, policy: Policy) -> _Flag | None:
    config = policy.detector
    elevated, z, mean, low_history = _judge(series, last, policy)
    if not elevated:
        return None
    start = last
    while _judge(series, start - 1, policy)[0] and last - start < 288:
        start -= 1
    critical = z >= config.z_critical
    if not (low_history or critical or last - start + 1 >= config.consecutive_buckets):
        return None
    return _Flag(start, series.counts[last], mean, z, low_history)


def detect(
    tickets: list[TicketEvent],
    calls: list[CallEvent],
    now: datetime,
    policy: Policy,
    services: dict[str, Service],
) -> list[SurgeSignal]:
    """Signals for surges visible in the last completed bucket. Inputs include history."""
    minutes = policy.detector.bucket_minutes
    current = bucket_index(now, minutes)
    last = current - 1
    intents = {intent: key for key, service in services.items() for intent in service.ivr_intents}
    series: dict[tuple[str, str, str | None], Series] = {}

    def add(channel: str, service: str, location: str | None, moment: datetime) -> None:
        if bucket_index(moment, minutes) < current:
            series.setdefault((channel, service, location), Series(minutes)).add(moment)

    events = [("tickets", t.service, t.location, t.opened_at) for t in tickets]
    events += [("ivr", intents[c.intent], c.location, c.started_at) for c in calls if c.intent in intents]

    # Only keys busy enough in the last completed bucket can be flagged; skip the rest early.
    lo = datetime.fromtimestamp(last * minutes * 60, IST)
    hi = datetime.fromtimestamp(current * minutes * 60, IST)
    recent = Counter((c, s, loc) for c, s, loc, moment in events if lo <= moment < hi)
    floor = min(policy.detector.min_count, policy.detector.cold_start_min_count)
    busy = {key for key, count in recent.items() if count >= floor}
    for channel, service, location, moment in events:
        if (channel, service, location) in busy:
            add(channel, service, location, moment)

    flagged: dict[tuple[str, str | None], dict[str, _Flag]] = {}
    for (channel, service, location), counts in series.items():
        if counts.counts.get(last, 0) and (flag := _flag(counts, last, policy)):
            flagged.setdefault((service, location), {})[channel] = flag

    def moment_of(bucket: int) -> datetime:
        return datetime.fromtimestamp(bucket * minutes * 60, IST)

    signals = []
    for (service, location), by_channel in flagged.items():
        channels = [name for name in ("tickets", "ivr") if name in by_channel]
        lead = max((by_channel[name] for name in channels), key=lambda flag: flag.z)
        start, end = moment_of(min(f.start for f in by_channel.values())), moment_of(current)
        window = [
            t for t in tickets
            if t.service == service and t.location == location and start <= t.opened_at < end
        ]
        clusters = cluster_duplicates(window, policy.detector.duplicate_similarity)
        signals.append(SurgeSignal(
            surge_id=f"SRG-{service}-{location}-{start:%Y%m%d%H%M}",
            service=service,
            location=location,
            window_start=start,
            window_end=end,
            observed=lead.observed,
            expected_mean=round(lead.mean, 2),
            z_score=round(lead.z, 2),
            channels=channels,
            corroborated=len(channels) == 2,
            candidate_ticket_numbers=sorted(n for group in clusters if len(group) > 1 for n in group),
            low_history=lead.low_history,
        ))
    return sorted(signals, key=lambda s: (-s.z_score, s.service, s.location or ""))


def is_elevated(
    tickets: list[TicketEvent],
    calls: list[CallEvent],
    now: datetime,
    policy: Policy,
    services: dict[str, Service],
    service: str,
    location: str | None,
) -> bool:
    """Is either channel still at or above the threshold in the last completed bucket?"""
    minutes = policy.detector.bucket_minutes
    current = bucket_index(now, minutes)
    intents = set(services[service].ivr_intents)
    channels = [
        [t.opened_at for t in tickets if (t.service, t.location) == (service, location)],
        [c.started_at for c in calls if c.intent in intents and c.location == location],
    ]
    for moments in channels:
        series = Series(minutes)
        for moment in moments:
            if bucket_index(moment, minutes) < current:
                series.add(moment)
        if _judge(series, current - 1, policy)[0]:
            return True
    return False


def should_open_case(signal: SurgeSignal, open_surges: list[SurgeSignal], policy: Policy) -> bool:
    """Cooldown: one open case per service and location unless the surge grows a lot."""
    same_key = [
        s for s in open_surges if (s.service, s.location) == (signal.service, signal.location)
    ]
    if not same_key:
        return True
    if any(s.surge_id == signal.surge_id for s in same_key):
        return False
    return signal.observed >= policy.detector.regrowth_multiple * max(s.observed for s in same_key)
