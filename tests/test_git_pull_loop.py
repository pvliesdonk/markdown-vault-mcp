"""The timer that pulls: what one tick does, and what keeps the loop going.

The loop is a thread, so every test here is medium; each waits on an event the
loop sets.  What a pull decides is tested at ``sync_once``.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

import pytest

from tests.fixtures.exchange import FakeExchange, exchanging_store, record_quiescing

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from markdown_vault_core.git import GitWriteStrategy

pytestmark = pytest.mark.medium

_LINE: dict[str, tuple[str, ...]] = {"a": (), "b": ("a",), "x": ("a",)}

#: Longer than any test runs, so that only the first tick happens.
_ONE_TICK_S = 3600


@pytest.fixture
def engine() -> FakeExchange:
    """An engine one revision behind the other copy."""
    return FakeExchange(_LINE, here="a", there="b")


@pytest.fixture
def store(engine: FakeExchange) -> Iterator[GitWriteStrategy]:
    """The store whose loop runs, stopped afterwards."""
    made = exchanging_store(engine)
    yield made
    made.close()


def _tick(
    store: GitWriteStrategy,
    engine: FakeExchange,
    on_pull: Callable[[], object] | None = None,
) -> None:
    """Start the loop, let its first tick end, and stop it."""
    ticked = threading.Event()
    store.start(
        repo_path=engine.root,
        pull_interval_s=_ONE_TICK_S,
        on_pull=on_pull,
        on_tick=ticked.set,
    )
    assert ticked.wait(timeout=10)
    store.stop()


def test_a_tick_tells_of_a_pull_with_writes_held_back(
    store: GitWriteStrategy, engine: FakeExchange
) -> None:
    """The pull itself holds them back first, and lets go before it is told of."""
    record_quiescing(store, engine.calls)

    _tick(store, engine, on_pull=lambda: engine.calls.append("told"))

    assert engine.calls == [
        "pause",
        "drain",
        "receive",
        "advance b",
        "resume",
        "pause",
        "told",
        "resume",
    ]


def test_a_tick_that_brings_nothing_in_tells_nobody(
    store: GitWriteStrategy, engine: FakeExchange
) -> None:
    engine.there = "a"
    told: list[str] = []

    _tick(store, engine, on_pull=lambda: told.append("told"))

    assert engine.calls == ["receive"]
    assert told == []


def test_a_tick_repeats_a_failed_merge_quietly(
    store: GitWriteStrategy, engine: FakeExchange, caplog: pytest.LogCaptureFixture
) -> None:
    """A divergence stands until somebody acts, and every tick meets it (#1362)."""
    engine.here = "x"
    engine.unrecorded_change = True

    with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.git"):
        _tick(store, engine)

    (line,) = [r for r in caplog.records if r.msg.startswith("git_integration_failed")]
    assert line.levelno == logging.DEBUG


def test_a_tick_that_fails_is_logged_and_the_next_one_runs(
    store: GitWriteStrategy, engine: FakeExchange, caplog: pytest.LogCaptureFixture
) -> None:
    ticked = threading.Event()

    def fail() -> None:
        raise RuntimeError("boom")

    with caplog.at_level(logging.ERROR, logger="markdown_vault_core.git"):
        # One second is the shortest interval the loop takes. The first tick
        # fails before it gets to on_tick, so on_tick is the second one's.
        store.start(
            repo_path=engine.root, pull_interval_s=1, on_pull=fail, on_tick=ticked.set
        )
        assert ticked.wait(timeout=10)
        store.stop()

    assert caplog.messages == ["git_pull_loop_tick_failed"]
