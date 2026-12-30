"""``DocumentManager.move_folder``: what it refuses, moves, rewrites and reports.

How one link is rewritten is in ``test_utils_links.py``, links resolved
vault-wide in ``test_links_markdown_vault_fallback.py``, and submodules in
``test_submodule_writes.py``. An etag that a move made stale is in
``test_managers_document_rename.py``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from markdown_vault_mcp.exceptions import (
    DocumentExistsError,
    DocumentNotFoundError,
    FolderMoveInterruptedError,
    InvalidRequestError,
    ReadOnlyError,
)
from markdown_vault_mcp.managers import document
from markdown_vault_mcp.types import MoveFolderResult
from tests.fixtures.document_manager import document_manager, indexed_document_manager
from tests.fixtures.paths import ABSENT_DIR

if TYPE_CHECKING:
    from pathlib import Path


def _files(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in root.rglob("*")
        if path.is_file()
    }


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
        assert _files(tmp_path) == notes

    def test_nothing_moves_while_the_index_is_behind(self, tmp_path: Path) -> None:
        notes = {"from/a.md": "a", "from/b.md": "b"}
        late = Mock(side_effect=TimeoutError("writes are still queued"))
        manager = indexed_document_manager(tmp_path, notes, sync_index=late)
        with pytest.raises(TimeoutError, match="still queued"):
            manager.move_folder("from", "to")
        assert _files(tmp_path) == notes


@pytest.mark.medium
class TestTheMove:
    def test_every_file_moves_and_is_reported(self, tmp_path: Path) -> None:
        """Git commits only what a report names, so none may be missing (#1238)."""
        reports: list[tuple[str, str]] = []
        notes = {
            "from/a.md": "a",
            "from/sub/deep.md": "deep",
            "from/pic.png": "allowed",
            "from/.DS_Store": "not allowed",
            "to/here.md": "here before",
        }
        manager = document_manager(
            tmp_path,
            notes,
            read_only=False,
            attachment_extensions=["png"],
            on_write_callback=lambda path, _text, operation: reports.append(
                (path.relative_to(tmp_path).as_posix(), operation)
            ),
        )
        result = manager.move_folder("from", "to")
        assert _files(tmp_path) == {
            "to/a.md": "a",
            "to/sub/deep.md": "deep",
            "to/pic.png": "allowed",
            "to/.DS_Store": "not allowed",
            "to/here.md": "here before",
        }
        assert not (tmp_path / "from").exists()
        assert result == MoveFolderResult(
            old_dir="from", new_dir="to", files_moved=4, updated_links=0
        )
        assert sorted(reports) == [
            ("to/.DS_Store", "rename"),
            ("to/a.md", "rename"),
            ("to/pic.png", "rename"),
            ("to/sub/deep.md", "rename"),
        ]

    def test_links_follow_and_each_note_is_reported_once(self, tmp_path: Path) -> None:
        """A root-relative link stays one (#1105)."""
        marked: list[str] = []
        reports: list[tuple[str, str]] = []
        notes = {
            "from/a.md": "[B](./b.md) [B](/from/b.md) [[b]] [out](../out.md)\n",
            "from/b.md": "b",
            "other.md": "[out](out.md)\n",
            "out.md": "[A](from/a.md) [A](/from/a.md)\n",
        }
        manager = indexed_document_manager(
            tmp_path,
            notes,
            mark_paths_dirty=marked.extend,
            on_write_callback=lambda path, _text, operation: reports.append(
                (path.relative_to(tmp_path).as_posix(), operation)
            ),
        )
        result = manager.move_folder("from", "to")
        assert _files(tmp_path) == {
            "to/a.md": "[B](b.md) [B](/to/b.md) [[to/b]] [out](../out.md)\n",
            "to/b.md": "b",
            "other.md": "[out](out.md)\n",
            "out.md": "[A](to/a.md) [A](/to/a.md)\n",
        }
        assert (result.updated_links, result.failed_links) == (2, [])
        assert set(marked) == {"from/a.md", "from/b.md", "to/a.md", "to/b.md", "out.md"}
        assert sorted(reports) == [
            ("out.md", "edit"),
            ("to/a.md", "rename"),
            ("to/b.md", "rename"),
        ]

    @pytest.mark.parametrize(
        ("error", "event"),
        [
            (OSError("disk full"), "link_rewrite_source_failed"),
            (RuntimeError("a defect"), "link_rewrite_source_unexpected_error"),
        ],
        ids=["expected", "unexpected"],
    )
    def test_a_note_that_cannot_be_rewritten_is_named(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        error: Exception,
        event: str,
    ) -> None:
        notes = {"from/a.md": "a", "bad.md": "[A](from/a.md)\n"}
        notes["good.md"] = notes["bad.md"]
        manager = indexed_document_manager(tmp_path, notes)
        write = document.atomic_write

        def fail_on_bad(path: Path, content: bytes) -> None:
            if path.name == "bad.md":
                raise error
            write(path, content)

        # The manager writes files itself, so there is no seam for this (#3090).
        monkeypatch.setattr(document, "atomic_write", fail_on_bad)
        with caplog.at_level(logging.WARNING, logger="markdown_vault_mcp"):
            result = manager.move_folder("from", "to")
        assert (result.updated_links, result.failed_links) == (1, ["bad.md"])
        assert _files(tmp_path) == {
            "to/a.md": "a",
            "bad.md": "[A](from/a.md)\n",
            "good.md": "[A](to/a.md)\n",
        }
        assert event in caplog.text

    def test_a_linking_note_that_is_gone_is_named(self, tmp_path: Path) -> None:
        """It was deleted on disk after the index last read it."""
        notes = {"from/a.md": "a", "gone.md": "[A](from/a.md)\n"}
        manager = indexed_document_manager(tmp_path, notes, sync_index=lambda: None)
        (tmp_path / "gone.md").unlink()
        result = manager.move_folder("from", "to")
        assert (result.updated_links, result.failed_links) == (0, ["gone.md"])
        assert _files(tmp_path) == {"to/a.md": "a"}

    def test_an_interrupted_move_reports_nothing(self, tmp_path: Path) -> None:
        """What moved stays moved, and the index is not told."""
        marked: list[str] = []
        reports: list[object] = []
        # A file stands where the move needs a folder.
        notes = {"from/a.md": "a", "from/sub/b.md": "b", "to/sub": "a file"}
        manager = document_manager(
            tmp_path,
            notes,
            read_only=False,
            mark_paths_dirty=marked.extend,
            on_write_callback=lambda *call: reports.append(call),
        )
        with pytest.raises(FolderMoveInterruptedError) as raised:
            manager.move_folder("from", "to")
        # Callers from before the type existed catch an OSError (#1599).
        assert isinstance(raised.value, OSError)
        assert isinstance(raised.value.__cause__, OSError)
        assert _files(tmp_path) == {
            "to/a.md": "a",
            "from/sub/b.md": "b",
            "to/sub": "a file",
        }
        assert (marked, reports) == ([], [])

    def test_an_old_folder_that_stays_does_not_fail_the_move(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        manager = document_manager(tmp_path, {"from/a.md": "a"}, read_only=False)
        # The manager removes the folder itself, so there is no seam (#3090).
        remove = Mock(side_effect=PermissionError("refused"))
        monkeypatch.setattr(document.shutil, "rmtree", remove)
        with caplog.at_level(logging.WARNING, logger="markdown_vault_mcp"):
            result = manager.move_folder("from", "to")
        assert result.files_moved == 1
        assert _files(tmp_path) == {"to/a.md": "a"}
        assert "move_folder_remove_source_tree_failed path=from" in caplog.text
