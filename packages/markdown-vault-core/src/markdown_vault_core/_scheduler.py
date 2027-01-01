"""Callbacks that run once, after a delay.

A unit that runs work after a delay takes a :class:`Scheduler` that defaults
to :data:`THREAD_SCHEDULER`, a daemon :class:`threading.Timer` per call. A
small test passes the fake in ``tests/fixtures/scheduler.py`` instead, which
runs due callbacks on the test's own thread when the test advances its clock
(#2890).
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable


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
