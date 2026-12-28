"""Tests for the plugin that fails a test which leaves a timer running (#2752)."""

from __future__ import annotations

import pytest

# Each case starts timer threads in an inner pytest run.
pytestmark = pytest.mark.medium

_HEADER = """
import threading
import pytest

fired = []

def push():
    fired.append(1)

def start(delay):
    timer = threading.Timer(delay, push)
    timer.daemon = True
    timer.start()
    return timer
"""


def _run(pytester: pytest.Pytester, tests: str) -> pytest.RunResult:
    """Run *tests* in an inner pytest with the guard, in the order given."""
    # pytest-asyncio warns when its loop scope is left open.
    pytester.makeini("[pytest]\nasyncio_default_fixture_loop_scope = function\n")
    pytester.makepyfile(_HEADER + tests)
    return pytester.runpytest(
        "-p", "tests.fixtures.timer_guard", "-p", "no:playwright", "-p", "no:randomly"
    )


def test_this_suite_runs_with_the_guard(request: pytest.FixtureRequest) -> None:
    assert request.config.pluginmanager.has_plugin("tests.fixtures.timer_guard")


def test_the_test_that_leaves_a_timer_gets_the_error(
    pytester: pytest.Pytester,
) -> None:
    """It is named with its callback, and the timer is gone for the next test."""
    result = _run(
        pytester,
        """
def test_leaves_one():
    start(3600)

def test_next():
    live = [t for t in threading.enumerate() if isinstance(t, threading.Timer)]
    assert all(t.finished.is_set() for t in live)
""",
    )
    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(
        [
            "*ERROR at teardown of test_leaves_one*",
            "*left a timer running: push (after 3600 s)*",
        ]
    )


def test_a_cancelled_timer_is_no_error(pytester: pytest.Pytester) -> None:
    result = _run(pytester, "\ndef test_it():\n    start(3600).cancel()\n")
    result.assert_outcomes(passed=1)


def test_a_timer_that_is_just_ending_is_no_error(pytester: pytest.Pytester) -> None:
    """Its callback still runs when the test ends, and returns once joined."""
    result = _run(
        pytester,
        """
running, joined = threading.Event(), threading.Event()

def callback():
    running.set()
    joined.wait(10)

class Ending(threading.Timer):
    def join(self, timeout=None):
        joined.set()
        super().join(timeout)

def test_it():
    Ending(0, callback).start()
    assert running.wait(10)
""",
    )
    result.assert_outcomes(passed=1)


def test_a_timer_its_fixture_stops_is_no_error(pytester: pytest.Pytester) -> None:
    result = _run(
        pytester,
        """
@pytest.fixture
def timer():
    timer = start(3600)
    yield timer
    timer.cancel()

def test_it(timer):
    assert timer.is_alive()
""",
    )
    result.assert_outcomes(passed=1)


def test_a_timer_a_function_fixture_leaves_is_an_error(
    pytester: pytest.Pytester,
) -> None:
    result = _run(
        pytester,
        """
@pytest.fixture
def leaves_one():
    start(3600)

def test_it(leaves_one):
    pass
""",
    )
    result.assert_outcomes(passed=1, errors=1)


def test_a_timer_of_a_wider_fixture_outlives_a_test(
    pytester: pytest.Pytester,
) -> None:
    """The next test that uses the fixture still finds it waiting."""
    result = _run(
        pytester,
        """
@pytest.fixture(scope="module")
def timer():
    timer = start(3600)
    yield timer
    timer.cancel()

def test_first(timer):
    assert not timer.finished.is_set()

def test_second(timer):
    assert not timer.finished.is_set()
""",
    )
    result.assert_outcomes(passed=2)


def test_a_timer_from_before_the_test_is_not_its_own(
    pytester: pytest.Pytester,
) -> None:
    result = _run(
        pytester,
        """
earlier = start(3600)

def test_it():
    assert earlier.is_alive()

def test_last():
    assert earlier.is_alive()

def teardown_module():
    earlier.cancel()
""",
    )
    result.assert_outcomes(passed=2)


def test_a_failing_teardown_keeps_its_error_and_its_timer_is_cancelled(
    pytester: pytest.Pytester,
) -> None:
    result = _run(
        pytester,
        """
timers = []

@pytest.fixture
def broken():
    timers.append(start(3600))
    yield
    raise RuntimeError("teardown broke")

def test_it(broken):
    pass

def test_next():
    assert timers[0].finished.is_set()
""",
    )
    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(["*RuntimeError: teardown broke*"])
    result.stdout.no_fnmatch_line("*left a timer running*")
