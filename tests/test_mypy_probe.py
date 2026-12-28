"""The type check the typed-contract tests share answers for the source it got."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.fixtures.mypy_probe import type_check

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.medium  # mypy reads its files from the disk.

_WRONG = 'number: int = "one"\n'


def test_the_same_source_in_another_folder_is_checked_there(tmp_path: Path) -> None:
    """A shared cache answered with the first folder's path (#3041)."""
    for name in ("first", "second"):
        folder = tmp_path / name
        folder.mkdir()
        (message,) = type_check(folder, {"probe": _WRONG})["probe"]
        assert message.startswith(f"{folder / 'probe.py'}:1: error: Incompatible types")


def test_each_module_gets_its_own_messages(tmp_path: Path) -> None:
    found = type_check(tmp_path, {"right": "number: int = 1\n", "wrong": _WRONG})
    assert found["right"] == []
    assert len(found["wrong"]) == 1


def test_a_folder_below_the_working_directory_gets_its_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "below"
    folder.mkdir()
    assert len(type_check(folder, {"probe": _WRONG})["probe"]) == 1


def test_a_check_that_breaks_off_is_not_a_clean_one(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="mypy ended with 2"):
        type_check(tmp_path, {"probe": "def broken(:\n"})
