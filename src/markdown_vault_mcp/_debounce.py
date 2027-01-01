"""One action for a burst of events, once the burst has been quiet for a while.

The file watcher owns a :class:`Debouncer`. In a small test the wait runs on
``tests/fixtures/scheduler.py``'s fake scheduler instead of a thread.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Protocol, TypeAlias

logger = logging.getLogger(__name__)


class Timer(Protocol):
    """A wait that can be called off."""

    def cancel(self) -> None:
        """Stop the callback from running; harmless once it has run."""
        ...


StartTimer: TypeAlias = Callable[[float, Callable[[], None]], Timer]
"""Runs a callback once, a number of seconds from now."""


def _start_daemon_timer(delay_s: float, callback: Callable[[], None]) -> Timer:
    """Run *callback* after *delay_s* seconds, on a daemon thread of its own."""
    timer = threading.Timer(delay_s, callback)
    timer.daemon = True
    timer.start()
    return timer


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
        start_timer: StartTimer = _start_daemon_timer,
        name: str = "debounce",
    ) -> None:
        """Make a debouncer that is accepting pokes.

        Args:
            delay_s: The quiet period, in seconds, before the action runs.
            action: What to run once a burst ends.
            start_timer: Starts the wait: a daemon thread by default, the fake
                scheduler's ``call_later`` in a small test.
            name: Names this debouncer in its log events.
        """
        self._delay_s = delay_s
        self._action = action
        self._start_timer = start_timer
        self._name = name
        self._lock = threading.Lock()
        self._pending: Timer | None = None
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
            self._pending = self._start_timer(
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
