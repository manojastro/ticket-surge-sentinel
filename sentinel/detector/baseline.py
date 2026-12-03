"""Seasonal baseline: the same hour-of-week slot (and its neighbours) in earlier weeks."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from statistics import fmean, pstdev


def bucket_index(moment: datetime, minutes: int) -> int:
    return int(moment.timestamp()) // (minutes * 60)


@dataclass(frozen=True)
class BaselineStats:
    mean: float
    std: float
    history_weeks: float


class Series:
    """Event counts per bucket for one (channel, service, location)."""

    def __init__(self, bucket_minutes: int):
        self.bucket_minutes = bucket_minutes
        self.counts: Counter[int] = Counter()
        self.first: int | None = None

    def add(self, moment: datetime) -> None:
        bucket = bucket_index(moment, self.bucket_minutes)
        self.counts[bucket] += 1
        self.first = bucket if self.first is None else min(self.first, bucket)

    def stats(self, bucket: int, baseline_weeks: int) -> BaselineStats:
        week = 7 * 24 * 60 // self.bucket_minutes
        samples = [
            self.counts.get(bucket - back * week + offset, 0)
            for back in range(1, baseline_weeks + 1)
            for offset in (-1, 0, 1)
            if self.first is not None and bucket - back * week + offset >= self.first
        ]
        age = (bucket - self.first) / week if self.first is not None else 0.0
        if not samples:
            return BaselineStats(0.0, 0.0, age)
        return BaselineStats(fmean(samples), pstdev(samples), age)
