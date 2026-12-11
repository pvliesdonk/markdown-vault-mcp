"""Pytest plugin that marks the large tests by what they use (#2796).

A large test needs more than one machine (``docs/design/design.md``
§ Testing Strategy, "Test sizes"): today, the Docker PostgreSQL fixture or a
browser. This plugin adds the ``large`` mark to every test that requests the
``postgres_server`` fixture, directly or through ``postgres_schema``, and to
every test marked ``browser``, so no large test needs a mark of its own and a
new one cannot be left out. Pull requests leave large tests out
with ``-m "not quarantine and not large"`` (``scripts/test_selection.py``).

A test that is large by this rule and also marked ``small`` or ``medium``
fails collection: its marks contradict what it uses.
"""

from __future__ import annotations

import pytest

#: Fixtures that make a test large: requesting one starts, or connects to, a
#: PostgreSQL server outside the test's machine.
LARGE_FIXTURES = frozenset({"postgres_server"})


def is_large(item: pytest.Item) -> bool:
    """Return whether *item* is large by what it uses.

    Args:
        item: A collected test.

    Returns:
        ``True`` when the test requests a fixture in ``LARGE_FIXTURES`` or is
        marked ``browser``.
    """
    fixtures = getattr(item, "fixturenames", ())
    return bool(LARGE_FIXTURES.intersection(fixtures)) or (
        item.get_closest_marker("browser") is not None
    )


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark the large tests, and fail collection on a contradicting size.

    Runs first among the collection hooks, before ``-m`` deselects anything,
    so ``-m "not large"`` sees the marks this hook adds.

    Args:
        items: Every collected test.

    Raises:
        pytest.UsageError: When a large test is also marked ``small`` or
            ``medium``.
    """
    contradicting = []
    for item in items:
        if not is_large(item):
            continue
        if item.get_closest_marker("small") or item.get_closest_marker("medium"):
            contradicting.append(item.nodeid)
        item.add_marker(pytest.mark.large)
    if contradicting:
        raise pytest.UsageError(
            "these tests use the PostgreSQL fixture or a browser, which makes "
            "them large, but are marked small or medium: " + ", ".join(contradicting)
        )
