"""Unit tests for :class:`ReadinessState`, the build-readiness state machine."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.exceptions import IndexUnavailableError
from markdown_vault_core.indexing.readiness import ReadinessState, _Verdict

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.small

OLD = RuntimeError("old failure")
NEW = RuntimeError("new failure")


def _built_with_an_error() -> ReadinessState:
    state = ReadinessState()
    state.mark_built()
    state.record_error(OLD)
    return state


def _facts(state: ReadinessState) -> tuple[bool, BaseException | None, bool]:
    """Whether it is built, its error, and whether a waiter goes through."""
    return state.is_built, state.error, state.wait(timeout=0)


def test_a_fresh_state_is_not_built_and_blocks_no_waiter() -> None:
    state = ReadinessState()
    assert _facts(state) == (False, None, True)
    assert state.is_queryable() is False


@pytest.mark.parametrize(
    ("transition", "facts"),
    [
        # A new build supersedes the old failure, and readers wait for it (#587).
        (ReadinessState.begin_sync_build, (False, None, False)),
        (ReadinessState.begin_async_build, (False, None, False)),
        # The legacy background build leaves the index it replaces queryable.
        (ReadinessState.begin_background_build, (True, None, False)),
        (ReadinessState.mark_built, (True, None, True)),
        (lambda state: state.fail_build(NEW), (True, NEW, True)),
    ],
    ids=["sync", "async", "background", "built", "failed"],
)
def test_a_transition_from_a_built_state(
    transition: Callable[[ReadinessState], None],
    facts: tuple[bool, BaseException | None, bool],
) -> None:
    state = _built_with_an_error()
    transition(state)
    assert _facts(state) == facts


@pytest.mark.parametrize(
    ("transition", "facts"),
    [
        (ReadinessState.mark_built, (True, None, True)),
        (lambda state: state.fail_build(NEW), (False, NEW, True)),
        (lambda state: state.record_error(NEW), (False, NEW, False)),
        (ReadinessState.mark_done, (False, None, True)),
    ],
    ids=["built", "failed", "error", "done"],
)
def test_a_transition_from_a_running_build(
    transition: Callable[[ReadinessState], None],
    facts: tuple[bool, BaseException | None, bool],
) -> None:
    state = ReadinessState()
    state.begin_async_build()
    transition(state)
    assert _facts(state) == facts


def test_an_error_after_the_build_does_not_gate_queries() -> None:
    state = _built_with_an_error()
    assert state.is_queryable() is True
    state.require_built()
    assert state.status_fields() == {"status": "queryable", "error": "old failure"}


def test_a_running_build_is_building() -> None:
    state = _built_with_an_error()
    state.begin_background_build()
    assert state.is_queryable() is False
    assert state.status_fields() == {"status": "building", "error": None}


def test_a_failed_build_is_told_from_one_never_scheduled() -> None:
    state = ReadinessState()
    assert state.status_fields() == {"status": "building", "error": None}
    with pytest.raises(IndexUnavailableError) as never:
        state.require_built()
    assert never.value.reason == "never_built"
    state.fail_build(NEW)
    assert state.status_fields() == {"status": "failed", "error": "new failure"}
    with pytest.raises(IndexUnavailableError, match="new failure") as failed:
        state.require_built()
    assert failed.value.reason == "build_failed"


class TestOneReadOfTheVerdict:
    """A build that ends during a read cannot mix its facts with older ones (#598).

    No public call can place that end between two reads, so these replace the
    private read itself.
    """

    def _racing(
        self, monkeypatch: pytest.MonkeyPatch, seen: _Verdict, then: _Verdict
    ) -> ReadinessState:
        """A state whose verdict changes to *then* as soon as *seen* is read."""
        state = ReadinessState()

        def snapshot() -> _Verdict:
            monkeypatch.setattr(state, "_verdict", then)
            return seen

        monkeypatch.setattr(state, "_snapshot", snapshot)
        return state

    def test_a_failure_after_the_read_does_not_refuse(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._racing(
            monkeypatch, _Verdict(True, None), _Verdict(False, NEW)
        ).require_built()

    def test_a_success_after_the_read_does_not_hide_the_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        state = self._racing(monkeypatch, _Verdict(False, NEW), _Verdict(True, None))
        assert state.status_fields() == {"status": "failed", "error": "new failure"}
        with pytest.raises(IndexUnavailableError, match="new failure") as refused:
            state.require_built()
        assert refused.value.reason == "build_failed"

    def test_the_done_event_is_read_before_the_verdict(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A failure publishes its verdict first, so a reader that sees the
        # event set also sees the failure (#706).
        state = ReadinessState()
        state.begin_async_build()
        is_set = state._done.is_set

        def failing_meanwhile() -> bool:
            state.fail_build(NEW)
            return is_set()

        monkeypatch.setattr(state._done, "is_set", failing_meanwhile)
        assert state.status_fields() == {"status": "failed", "error": "new failure"}
