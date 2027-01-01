"""Delayed callbacks (#2890)."""

from __future__ import annotations

import threading

import pytest

from markdown_vault_core._scheduler import THREAD_SCHEDULER
from tests.fixtures.scheduler import FakeScheduler
from tests.fixtures.scheduler_contract import SchedulerContract, SchedulerUnderTest

# Headroom for a real timer thread to be scheduled once its delay is due.
_SLACK_S = 2.0


@pytest.mark.medium  # starts timer threads
class TestThreadScheduler(SchedulerContract):
    @pytest.fixture
    def subject(self) -> SchedulerUnderTest:
        return SchedulerUnderTest(
            THREAD_SCHEDULER, lambda event, due: event.wait(due + _SLACK_S)
        )

    def test_a_waiting_callback_does_not_keep_the_process_alive(self) -> None:
        handle = THREAD_SCHEDULER.call_later(3600.0, lambda: None)
        assert isinstance(handle, threading.Timer)
        assert handle.daemon
        handle.cancel()


@pytest.mark.small
class TestFakeScheduler(SchedulerContract):
    @pytest.fixture
    def subject(self) -> SchedulerUnderTest:
        scheduler = FakeScheduler()

        def wait_for(event: threading.Event, due: float) -> bool:
            scheduler.advance(due)
            return event.is_set()

        return SchedulerUnderTest(scheduler, wait_for)


@pytest.mark.small
def test_the_fake_runs_what_a_callback_schedules_inside_the_window() -> None:
    scheduler = FakeScheduler()
    times: list[float] = []

    def first() -> None:
        times.append(scheduler.clock.monotonic())
        scheduler.call_later(1.0, lambda: times.append(scheduler.clock.monotonic()))

    scheduler.call_later(1.0, first)
    scheduler.advance(5.0)
    assert times == [1.0, 2.0]
    assert scheduler.clock.monotonic() == 5.0
    assert scheduler.pending == 0
