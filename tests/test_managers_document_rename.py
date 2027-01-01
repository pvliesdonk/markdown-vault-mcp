"""``DocumentManager.rename``: the file, the links to it, and stale etags.

What it shares with the other changes (read-only, paths, etags, the report to
the write callback) is in ``test_managers_document_write.py``. How one link is
rewritten is in ``test_utils_links.py``, links resolved vault-wide in
``test_links_markdown_vault_fallback.py``, submodules in
``test_submodule_writes.py``, and the record of rewrites on its own in
``test_managers_rewrite_ledger.py``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from unittest.mock import Mock, create_autospec

import pytest

from markdown_vault_core.exceptions import (
    ConcurrentModificationError,
    DocumentExistsError,
)
from markdown_vault_core.git.submodules import SubmoduleGuard
from markdown_vault_core.hashing import compute_file_hash
from tests.fixtures.document_manager import document_manager, indexed_document_manager
from tests.fixtures.logging import own_logs_at

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_core.managers.document import DocumentManager

# A rename moves a file on disk.
pytestmark = pytest.mark.medium


def _files(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in root.rglob("*")
        if path.is_file()
    }


class TestTheFile:
    @pytest.mark.parametrize("target", ["taken.md", "a.md"])
    def test_a_note_does_not_move_onto_a_note(
        self, tmp_path: Path, target: str
    ) -> None:
        notes = {"a.md": "a", "taken.md": "taken"}
        manager = document_manager(tmp_path, notes, read_only=False)
        way_out = rf"'{target}'\. .*new_path.*; list_documents shows"
        with pytest.raises(DocumentExistsError, match=way_out):
            manager.rename("a.md", target)
        assert _files(tmp_path) == notes

    @pytest.mark.parametrize(
        ("path", "target"), [("a.md", "taken.md"), ("a.png", "taken.png")]
    )
    def test_nothing_moves_onto_a_folder(
        self, tmp_path: Path, path: str, target: str
    ) -> None:
        manager = document_manager(tmp_path, {path: "a"}, read_only=False)
        (tmp_path / target).mkdir()
        with pytest.raises(DocumentExistsError, match=f"'{target}' is a folder"):
            manager.rename(path, target)
        assert _files(tmp_path) == {path: "a"}

    @pytest.mark.parametrize("update_links", [False, True])
    def test_an_attachment_moves_and_its_embeds_do_not_follow(
        self, tmp_path: Path, update_links: bool
    ) -> None:
        """An embed is no tracked link, and who asked for a rewrite is told (#1338)."""
        notes = {"a.png": "pixels", "n.md": "![[a.png]]\n"}
        manager = indexed_document_manager(tmp_path, notes)
        result = manager.rename("a.png", "to/b.png", update_links=update_links)
        assert (result.old_path, result.new_path) == ("a.png", "to/b.png")
        assert _files(tmp_path) == {"to/b.png": "pixels", "n.md": "![[a.png]]\n"}
        assert result.updated_links == 0
        hint = result.hint or ""
        assert ("update_links does not apply to attachments" in hint) is update_links


class TestTheLinks:
    def test_every_link_to_the_note_follows_it(self, tmp_path: Path) -> None:
        marked: list[str] = []
        reports: list[tuple[str, str]] = []
        notes = {
            "a.md": "[me](a.md)\n",
            "all.md": (
                "[A](a.md) [A](a.md#part) [A](/a.md) [A][ref]\n"
                "[[a]] [[a|alias]] [[a#part]]\n\n[ref]: a.md\n"
            ),
            "other.md": "[all](all.md)\n",
            "sub/up.md": "[A](../a.md)\n",
        }
        manager = indexed_document_manager(
            tmp_path,
            notes,
            mark_paths_dirty=marked.extend,
            on_write_callback=lambda path, _text, operation: reports.append(
                (path.relative_to(tmp_path).as_posix(), operation)
            ),
        )
        result = manager.rename("a.md", "b.md", update_links=True)
        assert _files(tmp_path) == {
            "b.md": "[me](b.md)\n",
            "all.md": (
                "[A](b.md) [A](b.md#part) [A](/b.md) [A][ref]\n"
                "[[b]] [[b|alias]] [[b#part]]\n\n[ref]: b.md\n"
            ),
            "other.md": "[all](all.md)\n",
            "sub/up.md": "[A](../b.md)\n",
        }
        assert (result.updated_links, result.hint) == (3, None)
        assert set(marked) == {"a.md", "b.md", "all.md", "sub/up.md"}
        assert reports[0] == ("b.md", "rename")
        assert sorted(reports[1:]) == [("all.md", "edit"), ("sub/up.md", "edit")]

    def test_a_bracket_in_a_name_is_part_of_the_link(self, tmp_path: Path) -> None:
        """A single ``]`` does not close a wikilink (#1384)."""
        notes = {"Sq]uare.md": "# Part\n", "n.md": "[[Sq]uare#Part|Square]]\n"}
        manager = indexed_document_manager(tmp_path, notes)
        result = manager.rename("Sq]uare.md", "New]name.md", update_links=True)
        assert result.updated_links == 1
        assert (tmp_path / "n.md").read_text() == "[[New]name#Part|Square]]\n"

    def test_unasked_no_link_changes_and_no_index_is_waited_for(
        self, tmp_path: Path
    ) -> None:
        sync_index = Mock()
        notes = {"a.md": "a", "n.md": "[A](a.md)\n"}
        manager = indexed_document_manager(tmp_path, notes, sync_index=sync_index)
        result = manager.rename("a.md", "b.md")
        assert _files(tmp_path) == {"b.md": "a", "n.md": "[A](a.md)\n"}
        assert result.updated_links == 0
        sync_index.assert_not_called()

    @pytest.mark.parametrize(
        ("change", "target"),
        [
            (lambda mgr: mgr.rename("sub/a.md", "b.md", update_links=True), "b"),
            (lambda mgr: mgr.move_folder("sub", "moved"), "moved/a"),
        ],
        ids=["rename", "move-folder"],
    )
    def test_a_link_not_yet_indexed_follows_too(
        self, tmp_path: Path, change: Callable[[DocumentManager], object], target: str
    ) -> None:
        """The link is in a write that the index has not taken in yet (#1464)."""
        manager = indexed_document_manager(tmp_path, {"sub/a.md": "a"})
        (tmp_path / "late.md").write_text("See [[a]].\n", encoding="utf-8")
        change(manager)
        assert (tmp_path / "late.md").read_text() == f"See [[{target}]].\n"

    @pytest.mark.parametrize(
        ("meanwhile", "event"),
        [
            (lambda note: note.unlink(), "link_rewrite_source_skipped"),
            (lambda note: note.write_bytes(b"\xff"), "link_rewrite_source_failed"),
        ],
        ids=["gone", "no text"],
    )
    def test_a_note_that_cannot_be_rewritten_stops_nothing(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        meanwhile: Callable[[Path], object],
        event: str,
    ) -> None:
        """The notes changed on disk after the index last read them."""
        notes = {"a.md": "a", "bad.md": "[A](a.md)\n", "good.md": "[A](a.md)\n"}
        manager = indexed_document_manager(tmp_path, notes, sync_index=lambda: None)
        meanwhile(tmp_path / "bad.md")
        with own_logs_at(caplog, logging.WARNING):
            result = manager.rename("a.md", "b.md", update_links=True)
        assert (tmp_path / "b.md").read_text() == "a"
        assert (tmp_path / "good.md").read_text() == "[A](b.md)\n"
        assert result.updated_links == 1
        logged = [record.getMessage() for record in caplog.records]
        assert [line.split()[0] for line in logged] == [event]
        assert "path=bad.md" in logged[0]

    def test_the_hint_names_every_kind_of_link_left_behind(
        self, tmp_path: Path
    ) -> None:
        guard = create_autospec(SubmoduleGuard, instance=True)
        guard.submodule_of.side_effect = lambda path, **_options: (
            ("lib", True) if path.parent.name == "lib" else None
        )
        notes = {"a.md": "[me](a.md)\n", "lib/n.md": "[A](../a.md)\n"}
        manager = indexed_document_manager(
            tmp_path, notes, submodule_guard=guard, sync_index=lambda: None
        )
        (tmp_path / "a.md").write_text("no link now\n", encoding="utf-8")
        hint = manager.rename("a.md", "b.md", update_links=True).hint
        assert hint is not None
        assert "'lib/n.md' still name the old path" in hint
        assert "Note 'b.md' moved but its links could not be rewritten" in hint


#: ``b.md`` links to ``a.md``, so renaming ``a.md`` makes an etag of it stale.
LINKED = {"a.md": "a", "b.md": "# B\n\n[A](a.md)\n", "c.md": "[[a]] [B](b.md)\n"}


def _rename_a(manager: DocumentManager, _note: Path) -> None:
    manager.rename("a.md", "a2.md", update_links=True)


class TestAnEtagTheServersOwnRewriteMadeStale:
    """Two renames sent together, the second with an etag from before both (#1492)."""

    @pytest.mark.parametrize("spelling", ["b.md", "./b.md"])
    def test_overlapping_renames_both_land(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, spelling: str
    ) -> None:
        manager = indexed_document_manager(tmp_path, LINKED)
        etag = compute_file_hash(tmp_path / "b.md")
        manager.rename("a.md", "x/a.md", update_links=True)
        with own_logs_at(caplog, logging.INFO):
            result = manager.rename(
                spelling, "b2.md", if_match=etag, tolerate_link_rewrites=True
            )
        assert result.link_rewrites_since_etag == 1
        assert (tmp_path / "b2.md").read_text() == "# B\n\n[A](x/a.md)\n"
        assert "rename_etag_crossed_link_rewrites" in caplog.text

    def test_each_rewrite_since_the_etag_is_counted(self, tmp_path: Path) -> None:
        manager = indexed_document_manager(tmp_path, LINKED)
        etag = compute_file_hash(tmp_path / "b.md")
        manager.rename("a.md", "a2.md", update_links=True)
        manager.rename("a2.md", "a3.md", update_links=True)
        result = manager.rename(
            "b.md", "b2.md", if_match=etag, tolerate_link_rewrites=True
        )
        assert result.link_rewrites_since_etag == 2

    def test_the_etag_is_of_the_bytes_on_disk(self, tmp_path: Path) -> None:
        """A rewrite reads CRLF as LF, but the client's etag is of the CRLF."""
        notes = {"a.md": "a", "b.md": b"# B\r\n\r\n[A](a.md)\r\n"}
        manager = indexed_document_manager(tmp_path, notes)
        etag = compute_file_hash(tmp_path / "b.md")
        manager.rename("a.md", "a2.md", update_links=True)
        result = manager.rename(
            "b.md", "b2.md", if_match=etag, tolerate_link_rewrites=True
        )
        assert result.link_rewrites_since_etag == 1

    def test_an_etag_that_still_matches_crossed_nothing(self, tmp_path: Path) -> None:
        manager = indexed_document_manager(tmp_path, LINKED)
        etag = compute_file_hash(tmp_path / "b.md")
        result = manager.rename(
            "b.md", "b2.md", if_match=etag, tolerate_link_rewrites=True
        )
        assert result.link_rewrites_since_etag is None

    @pytest.mark.parametrize("linking", ["b.md", "old/b.md"])
    def test_a_folder_move_rewrites_links_too(
        self, tmp_path: Path, linking: str
    ) -> None:
        """A note that moved with the folder is known by its new path."""
        notes = {"old/a.md": "a", linking: "[A](/old/a.md)\n"}
        manager = indexed_document_manager(tmp_path, notes)
        etag = compute_file_hash(tmp_path / linking)
        manager.move_folder("old", "new")
        result = manager.rename(
            linking.replace("old/", "new/"),
            "b2.md",
            if_match=etag,
            tolerate_link_rewrites=True,
        )
        assert result.link_rewrites_since_etag == 1

    def test_a_note_that_links_to_itself_is_known_by_its_new_path(
        self, tmp_path: Path
    ) -> None:
        manager = indexed_document_manager(tmp_path, {"b.md": "[me](b.md)\n"})
        etag = compute_file_hash(tmp_path / "b.md")
        manager.rename("b.md", "b2.md", update_links=True)
        result = manager.rename(
            "b2.md", "b3.md", if_match=etag, tolerate_link_rewrites=True
        )
        assert result.link_rewrites_since_etag == 1

    def test_unasked_a_stale_etag_refuses(self, tmp_path: Path) -> None:
        manager = indexed_document_manager(tmp_path, LINKED)
        etag = compute_file_hash(tmp_path / "b.md")
        manager.rename("a.md", "a2.md", update_links=True)
        with pytest.raises(ConcurrentModificationError):
            manager.rename("b.md", "b2.md", if_match=etag)
        assert (tmp_path / "b.md").is_file()

    @pytest.mark.parametrize(
        "changes",
        [
            (lambda _mgr, note: note.write_text("Edited. [A](a.md)\n"), _rename_a),
            (_rename_a, lambda mgr, _note: mgr.append("b.md", "More.\n")),
            (_rename_a, lambda _mgr, note: note.write_text("another note\n")),
        ],
        ids=["edited before", "appended to after", "replaced after"],
    )
    def test_any_other_change_refuses(
        self,
        tmp_path: Path,
        changes: tuple[Callable[[DocumentManager, Path], object], ...],
    ) -> None:
        manager = indexed_document_manager(tmp_path, LINKED)
        note = tmp_path / "b.md"
        etag = compute_file_hash(note)
        for change in changes:
            change(manager, note)
        with pytest.raises(ConcurrentModificationError):
            manager.rename("b.md", "b2.md", if_match=etag, tolerate_link_rewrites=True)
        assert note.is_file()
