"""A fake clock for small tests: time moves only when the test or the unit moves it.

:class:`FakeClock` implements :class:`markdown_vault_core._clock.Clock`.
``sleep`` returns at once, after moving virtual time on and recording how long
it was asked to wait, so a test asserts on the waits a unit made rather than
on elapsed wall-clock time. ``advance`` moves time on from the test.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

_START = datetime(2026, 1, 1, tzinfo=UTC)


class FakeClock:
    """Virtual time, starting at :data:`_START` and monotonic second ``0.0``."""

    def __init__(self, start: datetime = _START) -> None:
        if start.tzinfo is None:
            raise ValueError("FakeClock needs an aware start time")
        self._start = start
        self._elapsed = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        """Return the virtual seconds elapsed since the clock was made."""
        return self._elapsed

    def now(self) -> datetime:
        """Return the start time moved on by the virtual seconds elapsed."""
        return (self._start + timedelta(seconds=self._elapsed)).astimezone(UTC)

    def sleep(self, seconds: float) -> None:
        """Record *seconds* and move virtual time on by it, without waiting."""
        self.sleeps.append(seconds)
        self.advance(max(0.0, seconds))

    def advance(self, seconds: float) -> None:
        """Move virtual time on by *seconds*, as time passing outside the unit."""
        if seconds < 0:
            raise ValueError("time does not go back")
        self._elapsed += seconds
