"""Delayed callbacks, and the debounce built on them.

A unit that runs work after a delay takes a :class:`Scheduler` that defaults
to :data:`THREAD_SCHEDULER`, a daemon :class:`threading.Timer` per call. A
small test passes the fake in ``tests/fixtures/scheduler.py`` instead, which
runs due callbacks on the test's own thread when the test advances its clock
(#2890). :class:`Debouncer` collapses a burst of pokes into one action after
a quiet period; the file watcher owns one.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)


class Scheduled(Protocol):
    """A callback waiting to run."""

    def cancel(self) -> None:
        """Stop the callback from running; harmless once it has run."""
        ...


class Scheduler(Protocol):
    """Runs a callback once, after a delay."""

    def call_later(self, delay_s: float, callback: Callable[[], None]) -> Scheduled:
        """Run *callback* once *delay_s* seconds from now.

        Args:
            delay_s: Seconds to wait before running *callback*.
            callback: What to run; it takes no arguments.

        Returns:
            A handle whose ``cancel()`` stops the callback from running.
        """
        ...


class ThreadScheduler:
    """The real scheduler: one daemon :class:`threading.Timer` per callback."""

    def call_later(self, delay_s: float, callback: Callable[[], None]) -> Scheduled:
        """Start a daemon timer running *callback*; see :class:`Scheduler`.

        Args:
            delay_s: Seconds to wait before running *callback*.
            callback: What to run, on the timer's own thread.

        Returns:
            The started timer, whose ``cancel()`` stops it.
        """
        timer = threading.Timer(delay_s, callback)
        timer.daemon = True
        timer.start()
        return timer


THREAD_SCHEDULER: Scheduler = ThreadScheduler()
"""The scheduler every unit uses unless a test passes another."""


class Debouncer:
    """Run an action once a burst of pokes has been quiet for a delay.

    Each :meth:`poke` restarts the wait. :meth:`stop` cancels a pending run
    and ignores later pokes until :meth:`resume`. An exception from the action
    is logged, not raised, so one failure does not stop later bursts.
    """

    def __init__(
        self,
        delay_s: float,
        action: Callable[[], None],
        *,
        scheduler: Scheduler = THREAD_SCHEDULER,
        name: str = "debounce",
    ) -> None:
        """Make a debouncer that is accepting pokes.

        Args:
            delay_s: The quiet period, in seconds, before the action runs.
            action: What to run once a burst ends.
            scheduler: Where the wait runs; the thread scheduler by default,
                the fake in a small test.
            name: Names this debouncer in its log events.
        """
        self._delay_s = delay_s
        self._action = action
        self._scheduler = scheduler
        self._name = name
        self._lock = threading.Lock()
        self._pending: Scheduled | None = None
        self._generation = 0
        self._stopped = False

    def poke(self) -> None:
        """Restart the wait; a no-op while stopped."""
        with self._lock:
            if self._stopped:
                return
            if self._pending is not None:
                self._pending.cancel()
            self._generation += 1
            generation = self._generation
            self._pending = self._scheduler.call_later(
                self._delay_s, lambda: self._run(generation)
            )

    def stop(self) -> None:
        """Cancel a pending run and ignore pokes until :meth:`resume`."""
        with self._lock:
            self._stopped = True
            self._generation += 1
            if self._pending is not None:
                self._pending.cancel()
                self._pending = None

    def resume(self) -> None:
        """Accept pokes again after :meth:`stop`."""
        with self._lock:
            self._stopped = False

    def _run(self, generation: int) -> None:
        """Run the action, unless a later poke or a stop superseded this wait."""
        with self._lock:
            # A timer can start running just as poke() or stop() cancels it;
            # only the latest wait may act.
            if self._stopped or generation != self._generation:
                return
            self._pending = None
        try:
            self._action()
        except Exception:
            logger.error("debounce_action_raised name=%s", self._name, exc_info=True)
