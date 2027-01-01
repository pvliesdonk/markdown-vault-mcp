"""The debouncer: one action for a burst of events (#2890)."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp._debounce import Debouncer
from tests.fixtures.scheduler import FakeScheduler

if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.mark.medium  # starts a timer thread
def test_the_action_runs_on_a_daemon_thread() -> None:
    daemon: list[bool] = []
    ran = threading.Event()

    def action() -> None:
        daemon.append(threading.current_thread().daemon)
        ran.set()

    Debouncer(0.01, action).poke()
    assert ran.wait(5.0)
    assert daemon == [True]


@pytest.mark.small
class TestDebouncer:
    """The debounce conditions, on the fake scheduler."""

    @staticmethod
    def _debouncer(
        action: list[int], scheduler: FakeScheduler | None = None
    ) -> tuple[Debouncer, FakeScheduler]:
        scheduler = scheduler or FakeScheduler()
        debouncer = Debouncer(
            1.0, lambda: action.append(1), start_timer=scheduler.call_later, name="test"
        )
        return debouncer, scheduler

    def test_a_burst_runs_the_action_once_after_the_quiet_period(self) -> None:
        runs: list[int] = []
        debouncer, scheduler = self._debouncer(runs)
        for _ in range(5):
            debouncer.poke()
            scheduler.advance(0.5)
        assert runs == []
        scheduler.advance(0.5)
        assert runs == [1]
        scheduler.advance(10.0)
        assert runs == [1]

    def test_stop_cancels_the_pending_run_and_ignores_pokes(self) -> None:
        runs: list[int] = []
        debouncer, scheduler = self._debouncer(runs)
        debouncer.poke()
        debouncer.stop()
        debouncer.poke()
        scheduler.advance(10.0)
        assert runs == []
        assert scheduler.pending == 0

    def test_resume_accepts_pokes_again(self) -> None:
        runs: list[int] = []
        debouncer, scheduler = self._debouncer(runs)
        debouncer.stop()
        debouncer.resume()
        debouncer.poke()
        scheduler.advance(1.0)
        assert runs == [1]

    def test_a_raising_action_is_logged_and_later_bursts_still_run(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        calls: list[int] = []

        def action() -> None:
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")

        scheduler = FakeScheduler()
        debouncer = Debouncer(
            1.0, action, start_timer=scheduler.call_later, name="test"
        )
        with caplog.at_level(logging.ERROR, logger="markdown_vault_mcp._debounce"):
            debouncer.poke()
            scheduler.advance(1.0)
        assert [r.getMessage() for r in caplog.records] == [
            "debounce_action_raised name=test"
        ]
        debouncer.poke()
        scheduler.advance(1.0)
        assert calls == [1, 1]

    def test_a_wait_cancelled_too_late_does_not_act(self) -> None:
        # A real timer can start running just as poke() cancels it; this
        # scheduler ignores cancel() to play that race out.
        class Ignored:
            def cancel(self) -> None:
                pass

        class LateCancels(FakeScheduler):
            def call_later(  # type: ignore[override]
                self, delay_s: float, callback: Callable[[], None]
            ) -> Ignored:
                super().call_later(delay_s, callback)
                return Ignored()

        runs: list[int] = []
        debouncer, scheduler = self._debouncer(runs, LateCancels())
        debouncer.poke()
        scheduler.advance(0.5)
        debouncer.poke()
        scheduler.advance(0.6)
        assert runs == []
        scheduler.advance(0.4)
        assert runs == [1]
        debouncer.poke()
        debouncer.stop()
        scheduler.advance(5.0)
        assert runs == [1]
