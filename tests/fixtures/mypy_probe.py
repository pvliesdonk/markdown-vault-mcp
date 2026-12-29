"""Type-check pieces of source with mypy, for the tests of a typed contract."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


def type_check(folder: Path, sources: Mapping[str, str]) -> dict[str, list[str]]:
    """Return what ``mypy --strict`` says about each of *sources*.

    All of them are checked in one run, because each run checks the package
    they import from scratch: it reads and writes no cache. In a cache that
    other checks share, mypy keeps the messages of a module with the path it
    had then, and repeats that path for the same source in another folder
    (#3041).

    Args:
        folder: Where the modules are written.
        sources: The source of each module, by the module's name.

    Returns:
        The messages about each module, empty where mypy has none. Messages
        about a module they import are left out.

    Raises:
        AssertionError: If mypy did not finish the check.
    """
    mypy_api = pytest.importorskip("mypy.api")
    paths = {name: folder / f"{name}.py" for name in sources}
    for name, path in paths.items():
        path.write_text(sources[name], encoding="utf-8")
    stdout, stderr, status = mypy_api.run(
        [
            "--strict",
            "--no-incremental",
            "--no-error-summary",
            "--hide-error-context",
            # Else a folder below the working directory is named relative to it.
            "--show-absolute-path",
            *map(str, paths.values()),
        ]
    )
    # 0: nothing wrong; 1: errors found; anything else: the check broke off.
    assert status in (0, 1), f"mypy ended with {status}\n{stdout}{stderr}"
    lines = stdout.splitlines()
    return {
        name: [line for line in lines if line.startswith(f"{path}:")]
        for name, path in paths.items()
    }
