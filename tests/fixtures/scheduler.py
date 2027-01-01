"""A fake scheduler for small tests: callbacks run when the test advances time.

:class:`FakeScheduler` implements :class:`markdown_vault_core._scheduler.Scheduler`
on a :class:`~tests.fixtures.clock.FakeClock`. Nothing runs on its own and no
thread starts: :meth:`FakeScheduler.advance` moves the clock on and runs every
callback that falls due, in due order, on the caller's thread.
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from tests.fixtures.clock import FakeClock

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(order=True)
class _Entry:
    due: float
    order: int
    callback: Callable[[], None] = field(compare=False)
    cancelled: bool = field(default=False, compare=False)
    cancellable: bool = field(default=True, compare=False)

    def cancel(self) -> None:
        self.cancelled = self.cancellable


class FakeScheduler:
    """Delayed callbacks in virtual time.

    With *late_cancels*, every cancel comes too late and the callback still
    runs, as when a real timer has just fired.
    """

    def __init__(
        self, clock: FakeClock | None = None, *, late_cancels: bool = False
    ) -> None:
        self.clock = clock or FakeClock()
        self._late_cancels = late_cancels
        self._queue: list[_Entry] = []
        self._order = itertools.count()

    def call_later(self, delay_s: float, callback: Callable[[], None]) -> _Entry:
        """Queue *callback* to run *delay_s* virtual seconds from now."""
        entry = _Entry(
            self.clock.monotonic() + max(0.0, delay_s),
            next(self._order),
            callback,
            cancellable=not self._late_cancels,
        )
        heapq.heappush(self._queue, entry)
        return entry

    @property
    def pending(self) -> int:
        """How many callbacks are queued and not cancelled."""
        return sum(not entry.cancelled for entry in self._queue)

    def advance(self, seconds: float) -> None:
        """Move time on by *seconds*, running each callback as it falls due.

        A callback that schedules another inside the window runs that one too,
        at its own due time.
        """
        end = self.clock.monotonic() + seconds
        while self._queue and self._queue[0].due <= end:
            entry = heapq.heappop(self._queue)
            if entry.cancelled:
                continue
            # The test may have moved the clock past *due* itself.
            self.clock.advance(max(0.0, entry.due - self.clock.monotonic()))
            entry.callback()
        self.clock.advance(max(0.0, end - self.clock.monotonic()))
