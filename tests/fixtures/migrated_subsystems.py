"""Pytest plugin that requires a size marker on a migrated subsystem's tests (#2858).

``tests/migrated_subsystems.toml`` lists the subsystems whose tests are
migrated to sizes (#2797). Every test collected from one of their test files
must carry ``small``, ``medium`` or ``large`` (``docs/design/design.md``
§ Testing Strategy). A test that is large by what it uses gets ``large`` from
``tests/fixtures/large_tests.py``, so it counts as sized here too, whichever
of the two hooks runs first. Tests in other files are not checked until
their subsystem is listed.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from scripts.migrated_subsystems import REGISTRY, is_migrated_test, parse

from tests.fixtures.large_tests import is_large

if TYPE_CHECKING:
    from collections.abc import Iterable

    from scripts.migrated_subsystems import Subsystem

#: The size markers; a test carries exactly one of them.
SIZES = ("small", "medium", "large")


def unsized(
    tests: Iterable[tuple[str, str, frozenset[str]]], subsystems: list[Subsystem]
) -> list[str]:
    """Return the tests of migrated subsystems that carry no size.

    Args:
        tests: For each collected test, its node id, its file as a
            repository-relative POSIX path, and the names of its markers.
        subsystems: The migrated subsystems.

    Returns:
        The node ids of the tests in a migrated subsystem's test file with
        none of ``SIZES`` among their markers.
    """
    return [
        nodeid
        for nodeid, path, markers in tests
        if is_migrated_test(path, subsystems) and markers.isdisjoint(SIZES)
    ]


def _relative(item: pytest.Item, root: Path) -> str:
    """Return *item*'s file relative to *root*, as a POSIX path.

    Args:
        item: A collected test.
        root: The repository root.

    Returns:
        The relative path, or the absolute one when the file lies outside
        *root*.
    """
    path = Path(item.path)
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Fail collection when a migrated subsystem's test carries no size.

    Runs first among the collection hooks, before ``-m`` deselects anything,
    so the check sees every collected test.

    Args:
        config: The pytest configuration; its root is the repository root.
        items: Every collected test.

    Raises:
        pytest.UsageError: When the list cannot be read, or a test of a
            migrated subsystem carries no size marker.
    """
    root = Path(config.rootpath)
    registry = root / REGISTRY
    if not registry.is_file():
        return
    try:
        subsystems = parse(registry.read_text(encoding="utf-8"))
    except ValueError as exc:
        msg = f"{REGISTRY}: {exc}"
        raise pytest.UsageError(msg) from exc
    if not subsystems:
        return
    tests = (
        (
            item.nodeid,
            _relative(item, root),
            frozenset(m.name for m in item.iter_markers())
            | ({"large"} if is_large(item) else frozenset()),
        )
        for item in items
    )
    missing = unsized(tests, subsystems)
    if missing:
        msg = (
            f"these tests belong to a subsystem listed in {REGISTRY} but carry "
            "no size marker (small, medium or large; see the writing-tests "
            "skill): " + ", ".join(missing)
        )
        raise pytest.UsageError(msg)
