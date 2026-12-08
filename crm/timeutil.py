"""Clock abstraction so that every time rule can be frozen in tests.

Production wiring uses SystemClock. Tests (and the evidence tool) inject
FrozenClock and move it explicitly, which is what the order asks for
("frozen time test", "创建后第 8 天修改返回 409").
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Protocol


def to_utc(moment: datetime) -> datetime:
    """Return an aware UTC datetime; naive values are rejected, never guessed."""
    if moment.tzinfo is None:
        raise ValueError("naive datetime reached timeutil.to_utc")
    return moment.astimezone(timezone.utc)


def shift_years(moment: datetime, years: int) -> datetime:
    """Move by whole calendar years; 29 February falls back to the 28th."""
    try:
        return moment.replace(year=moment.year + years)
    except ValueError:
        return moment.replace(year=moment.year + years, day=28)


class Clock(Protocol):
    def now(self) -> datetime:
        """Current instant, always timezone aware (UTC)."""


class SystemClock:
    """Wall clock used in production."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FrozenClock:
    """Mutable clock for tests: set the instant, advance it, keep it fixed."""

    def __init__(self, instant: datetime) -> None:
        self._instant = to_utc(instant)

    def now(self) -> datetime:
        return self._instant

    def freeze(self, instant: datetime) -> datetime:
        self._instant = to_utc(instant)
        return self._instant

    def advance(self, **delta: float) -> datetime:
        self._instant = self._instant + timedelta(**delta)
        return self._instant
