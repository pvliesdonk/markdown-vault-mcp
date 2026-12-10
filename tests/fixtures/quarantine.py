"""Pytest plugin that requires every quarantined test to name its tracking issue (#2793).

A test found flaky is marked ``@pytest.mark.quarantine(issue=<number>)``.
``pyproject.toml`` leaves quarantined tests out of every run that names no
``-m`` of its own, and CI's weekly scheduled run selects them with
``-m quarantine``. A quarantine mark without a positive integer ``issue`` fails
collection, so no test is quarantined without someone tracking it.
"""

from __future__ import annotations

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Fail collection when a quarantine mark names no tracking issue.

    Runs first among the collection hooks, before ``-m`` deselects anything,
    so a bare mark is caught even in the runs that leave quarantined tests
    out.

    Args:
        items: Every collected test.

    Raises:
        pytest.UsageError: When a quarantine mark has no positive integer
            ``issue`` keyword.
    """
    untracked = [
        item.nodeid
        for item in items
        for mark in item.iter_markers(name="quarantine")
        if not _names_an_issue(mark)
    ]
    if untracked:
        raise pytest.UsageError(
            "quarantine marks must name their tracking issue, as "
            "@pytest.mark.quarantine(issue=<number>): " + ", ".join(untracked)
        )


def _names_an_issue(mark: pytest.Mark) -> bool:
    issue = mark.kwargs.get("issue")
    return isinstance(issue, int) and not isinstance(issue, bool) and issue > 0
