"""The templates a vault lists, read from the disk itself (#2608)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core import InvalidRequestError, Vault, VaultSettings
from markdown_vault_core._templates import list_templates

if TYPE_CHECKING:
    from pathlib import Path


def _write(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Template\n", encoding="utf-8")


@pytest.mark.medium
def test_the_templates_are_the_notes_that_show(tmp_path: Path) -> None:
    """A dot in the folder's own name hides none."""
    vault = tmp_path / "vault"
    folder = vault / ".templates"
    for name in (
        "people/contact.md",
        "meeting.md",
        "daily.md",
        ".draft.md",
        ".old/weekly.md",
        "notes.txt",
    ):
        _write(folder / name)
    _write(tmp_path / "outside" / "secret.md")
    (folder / "same.md").symlink_to(folder / "daily.md")
    (folder / "linked.md").symlink_to(tmp_path / "outside" / "secret.md")
    (folder / "linked").symlink_to(tmp_path / "outside", target_is_directory=True)
    (folder / "again").symlink_to(folder / "people", target_is_directory=True)
    (folder / "loop.md").symlink_to(folder / "loop.md")
    assert list_templates(vault, ".templates") == [
        ".templates/daily.md",
        ".templates/meeting.md",
        ".templates/same.md",
        ".templates/people/contact.md",
    ]


@pytest.mark.medium
def test_no_folder_is_not_an_empty_one(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    assert list_templates(tmp_path, "empty") == []
    assert list_templates(tmp_path, "missing") is None
    assert list_templates(tmp_path, None) is None


@pytest.mark.medium
def test_a_folder_outside_the_vault_is_refused(tmp_path: Path) -> None:
    _write(tmp_path / "elsewhere" / "meeting.md")
    with pytest.raises(InvalidRequestError):
        list_templates(tmp_path / "vault", "../elsewhere")


@pytest.mark.medium
@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads anything"
)
def test_an_unreadable_folder_is_not_an_empty_one(tmp_path: Path) -> None:
    inner = tmp_path / "locked" / "inner"
    _write(inner / "meeting.md")
    inner.chmod(0)
    try:
        with pytest.raises(PermissionError):
            list_templates(tmp_path, "locked")
    finally:
        inner.chmod(0o755)


@pytest.mark.medium
def test_a_folder_that_links_to_itself_is_no_folder(tmp_path: Path) -> None:
    (tmp_path / "loop").symlink_to(tmp_path / "loop")
    assert list_templates(tmp_path, "loop") is None


@pytest.mark.medium
def test_a_vault_lists_the_folder_of_its_settings(tmp_path: Path) -> None:
    """Before the index is built, and whatever the patterns leave out of it."""
    _write(tmp_path / "_t" / "meeting.md")
    settings = VaultSettings(templates_folder="_t", exclude_patterns=["_t/**"])
    vault = Vault(source_dir=tmp_path, settings=settings)
    try:
        assert vault.list_templates() == ["_t/meeting.md"]
    finally:
        vault.close()
