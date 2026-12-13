"""Tests are large by what they use: the PostgreSQL fixture or a browser (#2796)."""

from __future__ import annotations

import pytest

# pytest-playwright keeps a process-global assertion scope that an in-process
# inner run would nest, and the inner runs need no event loop or random order.
# looptime's plugin goes with asyncio: it looks pytest-asyncio up and fails
# without it.
_PLUGIN = (
    "-p",
    "tests.fixtures.large_tests",
    "-p",
    "no:playwright",
    "-p",
    "no:asyncio",
    "-p",
    "no:looptime_plugin",
    "-p",
    "no:randomly",
)
_MARKERS = (
    "-o",
    "markers=small\nmedium\nlarge\nbrowser",
    "--strict-markers",
)
_CONFTEST = """import pytest

@pytest.fixture(scope="session")
def postgres_server():
    return "server"

@pytest.fixture
def postgres_schema(postgres_server):
    return "schema"
"""


@pytest.mark.medium
def test_tests_using_postgres_or_a_browser_are_large(pytester: pytest.Pytester) -> None:
    pytester.makeconftest(_CONFTEST)
    pytester.makepyfile(
        """import pytest

def test_server(postgres_server):
    pass

def test_schema(postgres_schema):
    pass

@pytest.mark.browser
def test_browser():
    pass

def test_plain():
    pass
"""
    )

    large = pytester.runpytest(*_PLUGIN, *_MARKERS, "-m", "large", "-v")
    rest = pytester.runpytest(*_PLUGIN, *_MARKERS, "-m", "not large", "-v")

    large.assert_outcomes(passed=3)
    large.stdout.fnmatch_lines_random(
        ["*test_server PASSED*", "*test_schema PASSED*", "*test_browser PASSED*"]
    )
    rest.assert_outcomes(passed=1)
    rest.stdout.fnmatch_lines(["*test_plain PASSED*"])


@pytest.mark.medium
@pytest.mark.parametrize("size", ["small", "medium"])
def test_a_large_test_marked_smaller_fails_collection(
    pytester: pytest.Pytester, size: str
) -> None:
    pytester.makeconftest(_CONFTEST)
    pytester.makepyfile(
        f"import pytest\n\n@pytest.mark.{size}\ndef test_it(postgres_schema):\n"
        "    pass\n"
    )

    result = pytester.runpytest(*_PLUGIN, *_MARKERS)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*marked small or medium*test_it*"])
