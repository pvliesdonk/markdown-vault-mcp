"""Pytest plugin that fails a test which leaves a timer running (#2752).

A ``threading.Timer`` that outlives its test fires during a later one, on the
same worker. A push timer did that: it logged its failure into the captured
log of a test that asserts on that log, and the wrong test failed (#2969).

When a test has been torn down, this plugin looks for timers started since its
setup. One that does not end within a moment is cancelled, and the test that
left it gets an error naming the timer's callback. The moment is for a timer
that was just cancelled, or whose callback is just returning: the test can end
before the timer's thread has.

A timer that a fixture wider than one test starts while it is set up belongs
to that fixture, and no test is failed for it.

Only timers are looked for. Other threads a test leaves behind, such as the
index writer of a ``Vault`` that was not closed, are not reported.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import Generator

_GRACE_S = 1.0
_BEFORE = pytest.StashKey[frozenset[threading.Timer]]()
_SHARED = pytest.StashKey[frozenset[threading.Timer]]()


def _timers() -> frozenset[threading.Timer]:
    """Return every timer whose thread has not ended."""
    return frozenset(
        thread
        for thread in threading.enumerate()
        if isinstance(thread, threading.Timer)
    )


def _stop_timers_left_by(item: pytest.Item) -> list[str]:
    """Cancel each timer *item* left running, and describe it.

    Args:
        item: The test that was torn down.

    Returns:
        One description per timer, or an empty list when the test left none.
    """
    not_its_own = item.stash.get(_BEFORE, frozenset()) | item.config.stash.get(
        _SHARED, frozenset()
    )
    left = []
    deadline = time.monotonic() + _GRACE_S  # one grace period for all of them
    for timer in _timers() - not_its_own:
        timer.join(max(0.0, deadline - time.monotonic()))
        if timer.finished.is_set():
            continue
        timer.cancel()
        callback = getattr(timer.function, "__qualname__", repr(timer.function))
        left.append(f"{callback} (after {timer.interval:g} s)")
    return sorted(left)


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(
    fixturedef: pytest.FixtureDef[Any], request: pytest.FixtureRequest
) -> Generator[None, Any, Any]:
    """Note the timers a fixture wider than one test starts.

    Args:
        fixturedef: The fixture being set up.
        request: The request it is set up for.

    Yields:
        Control to the fixture's setup.
    """
    if fixturedef.scope == "function":
        return (yield)
    before = _timers()
    try:
        return (yield)
    finally:
        stash = request.config.stash
        stash[_SHARED] = stash.get(_SHARED, frozenset()) | (_timers() - before)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> Generator[None, None, None]:
    """Note the timers that ran before *item*, which are not its own.

    Args:
        item: The test about to be set up.

    Yields:
        Control to the remaining setup hooks.
    """
    item.stash[_BEFORE] = _timers()
    return (yield)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item: pytest.Item) -> Generator[None, None, None]:
    """Fail *item* when a timer it started still runs after its teardown.

    A teardown that fails keeps its own error; its timers are cancelled.

    Args:
        item: The test being torn down.

    Yields:
        Control to the remaining teardown hooks.
    """
    try:
        yield
    except BaseException:
        _stop_timers_left_by(item)
        raise
    left = _stop_timers_left_by(item)
    if left:
        pytest.fail(
            f"the test left a timer running: {', '.join(left)}. Close what "
            "started it, or pass it tests/fixtures/scheduler.py's FakeScheduler",
            pytrace=False,
        )
