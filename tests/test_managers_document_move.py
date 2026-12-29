"""``DocumentManager.move_folder``: what it refuses, over files alone."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.exceptions import (
    DocumentExistsError,
    DocumentNotFoundError,
    InvalidRequestError,
    ReadOnlyError,
)
from tests.fixtures.document_manager import document_manager
from tests.fixtures.paths import ABSENT_DIR

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.small
def test_a_read_only_vault_refuses_before_the_folder_is_looked_at() -> None:
    with pytest.raises(ReadOnlyError):
        document_manager(ABSENT_DIR, {}).move_folder("../out", "to")


@pytest.mark.small
@pytest.mark.parametrize(
    ("old_dir", "new_dir", "message"),
    [
        ("../out", "to", r"traversal detected: \.\./out"),
        ("from", "../out", r"traversal detected: \.\./out"),
        ("/", "to", "Invalid folder path"),
        ("from", ".", "Invalid folder path"),
        ("sub/..", "to", "is the vault root"),
    ],
)
def test_only_a_folder_below_the_root_is_an_end_of_a_move(
    old_dir: str, new_dir: str, message: str
) -> None:
    manager = document_manager(ABSENT_DIR, {}, read_only=False)
    with pytest.raises(InvalidRequestError, match=message):
        manager.move_folder(old_dir, new_dir)


@pytest.mark.medium
class TestFolders:
    @pytest.mark.parametrize(
        ("old_dir", "new_dir", "message"),
        [
            ("from", "from/", "the same folder"),
            ("from", "from/sub", "must not be nested"),
            ("from/sub", "from", "must not be nested"),
        ],
    )
    def test_a_folder_does_not_move_into_itself(
        self, tmp_path: Path, old_dir: str, new_dir: str, message: str
    ) -> None:
        notes = {"from/a.md": "a", "from/sub/b.md": "b"}
        manager = document_manager(tmp_path, notes, read_only=False)
        with pytest.raises(InvalidRequestError, match=message):
            manager.move_folder(old_dir, new_dir)

    @pytest.mark.parametrize(
        ("old_dir", "message"),
        [
            ("nowhere", "Folder not found: 'nowhere'"),
            ("a.md", "Folder not found: 'a.md'"),
            ("empty", "Folder is empty: 'empty'.*list_folders"),
        ],
    )
    def test_without_files_there_is_nothing_to_move(
        self, tmp_path: Path, old_dir: str, message: str
    ) -> None:
        manager = document_manager(tmp_path, {"a.md": "a"}, read_only=False)
        (tmp_path / "empty").mkdir()
        with pytest.raises(DocumentNotFoundError, match=message):
            manager.move_folder(old_dir, "to")

    def test_one_taken_path_stops_the_whole_move(self, tmp_path: Path) -> None:
        notes = {"from/a.md": "a", "from/b.md": "b", "to/b.md": "taken"}
        manager = document_manager(tmp_path, notes, read_only=False)
        with pytest.raises(DocumentExistsError, match=r"'to/b\.md'.*new_dir"):
            manager.move_folder("from", "to")
        found = {
            path.relative_to(tmp_path).as_posix(): path.read_text()
            for path in tmp_path.rglob("*.md")
        }
        assert found == notes
