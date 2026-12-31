"""The contract every :class:`markdown_vault_core._scheduler.Scheduler` passes.

A test module subclasses :class:`SchedulerContract` and provides a ``subject``
fixture. ``wait_for`` lets time pass until an event is set or a bound runs
out: the real scheduler waits on the event, the fake advances its clock.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from markdown_vault_core._scheduler import Scheduler


@dataclass(frozen=True)
class SchedulerUnderTest:
    """A scheduler and how to let time pass for it."""

    scheduler: Scheduler
    wait_for: Callable[[threading.Event, float], bool]


class SchedulerContract:
    """Cases for a ``subject`` fixture."""

    def test_a_callback_runs_once_its_delay_is_due(
        self, subject: SchedulerUnderTest
    ) -> None:
        ran = threading.Event()
        subject.scheduler.call_later(0.02, ran.set)
        assert subject.wait_for(ran, 0.02)

    def test_a_callback_does_not_run_before_its_delay(
        self, subject: SchedulerUnderTest
    ) -> None:
        ran = threading.Event()
        handle = subject.scheduler.call_later(10.0, ran.set)
        assert not ran.is_set()
        handle.cancel()

    def test_a_cancelled_callback_never_runs(self, subject: SchedulerUnderTest) -> None:
        cancelled, later = threading.Event(), threading.Event()
        subject.scheduler.call_later(0.01, cancelled.set).cancel()
        subject.scheduler.call_later(0.05, later.set)
        assert subject.wait_for(later, 0.05)
        assert not cancelled.is_set()

    def test_callbacks_run_in_due_order(self, subject: SchedulerUnderTest) -> None:
        order: list[str] = []
        done = threading.Event()

        def last() -> None:
            order.append("late")
            done.set()

        subject.scheduler.call_later(0.2, last)
        subject.scheduler.call_later(0.01, lambda: order.append("early"))
        assert subject.wait_for(done, 0.2)
        assert order == ["early", "late"]

    def test_cancelling_after_the_run_is_harmless(
        self, subject: SchedulerUnderTest
    ) -> None:
        ran = threading.Event()
        handle = subject.scheduler.call_later(0.01, ran.set)
        assert subject.wait_for(ran, 0.01)
        handle.cancel()
