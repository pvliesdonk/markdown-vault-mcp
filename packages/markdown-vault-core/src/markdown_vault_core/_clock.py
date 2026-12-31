"""The clock a vault unit reads and waits on.

A unit that sets a deadline, retries with a backoff or stamps a time takes a
:class:`Clock` through a seam that defaults to :data:`SYSTEM_CLOCK`, so a
small test hands it the fake in ``tests/fixtures/clock.py`` instead and runs
the unit's timing conditions without waiting (#2860). Asyncio deadlines and
thread timers need more than a clock and are not covered here (#2889,
#2890).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """The time operations a vault unit makes."""

    def monotonic(self) -> float:
        """Return seconds on a clock that never goes back, for deadlines."""
        ...

    def now(self) -> datetime:
        """Return the current time as an aware UTC datetime, for stamps."""
        ...

    def sleep(self, seconds: float) -> None:
        """Wait *seconds* on this clock; ``monotonic()`` has moved on by then."""
        ...


class SystemClock:
    """The real clock: :func:`time.monotonic`, the system time and a real sleep."""

    def monotonic(self) -> float:
        """Return :func:`time.monotonic`.

        Returns:
            Seconds since an arbitrary fixed point.
        """
        return time.monotonic()

    def now(self) -> datetime:
        """Return the system time in UTC.

        Returns:
            An aware datetime in UTC.
        """
        return datetime.now(UTC)

    def sleep(self, seconds: float) -> None:
        """Block the calling thread for *seconds*.

        Args:
            seconds: How long to wait; zero or less returns at once.
        """
        time.sleep(max(0.0, seconds))


SYSTEM_CLOCK: Clock = SystemClock()
"""The clock every unit uses unless a test passes another."""
