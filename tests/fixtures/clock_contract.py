"""The contract every :class:`markdown_vault_core._clock.Clock` passes.

A test module subclasses :class:`ClockContract` and provides a ``clock``
fixture; the real clock and the fake run the same cases, so the fake cannot
promise what the real clock does not do.
"""

from __future__ import annotations

from datetime import UTC, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from markdown_vault_core._clock import Clock

# Long enough to see on the real clock, short enough to keep its run cheap.
_WAIT_S = 0.02


class ClockContract:
    """Cases for a ``clock`` fixture."""

    def test_monotonic_never_goes_back(self, clock: Clock) -> None:
        first = clock.monotonic()
        assert clock.monotonic() >= first

    def test_now_is_aware_utc(self, clock: Clock) -> None:
        assert clock.now().utcoffset() == timedelta(0)
        assert clock.now().tzinfo is UTC

    def test_sleep_moves_monotonic_on_by_at_least_the_wait(self, clock: Clock) -> None:
        before = clock.monotonic()
        clock.sleep(_WAIT_S)
        assert clock.monotonic() - before >= _WAIT_S

    def test_sleep_moves_now_on_too(self, clock: Clock) -> None:
        before = clock.now()
        clock.sleep(_WAIT_S)
        assert clock.now() - before >= timedelta(seconds=_WAIT_S)

    def test_a_negative_sleep_returns_without_going_back(self, clock: Clock) -> None:
        before = clock.monotonic()
        clock.sleep(-1.0)
        assert clock.monotonic() >= before
