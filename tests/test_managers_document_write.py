"""Writing, editing, appending to and deleting a note through ``DocumentManager``.

What an edit replaces is tested in ``test_utils_text_edit.py``, how a file is
replaced and its permissions in ``test_write_kernel.py``, the bytes handed to
the write callback in ``test_write_written_bytes.py`` and attachments in
``test_managers_artifacts.py``.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.exceptions import (
    ConcurrentModificationError,
    DocumentExistsError,
    DocumentNotFoundError,
    EditConflictError,
    InvalidRequestError,
    ReadOnlyError,
)
from markdown_vault_core.hashing import compute_etag
from markdown_vault_core.types import (
    DeleteResult,
    EditResult,
    RenameResult,
    WriteResult,
)
from tests.fixtures.document_manager import document_manager
from tests.fixtures.paths import ABSENT_DIR

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from markdown_vault_core.managers.document import DocumentManager

    Change = Callable[[DocumentManager, str, str], object]

OLD = "old\n"
OLD_ETAG = compute_etag(OLD.encode())

#: Every operation that changes a note, as ``change(manager, path, etag)``.
CHANGES: dict[str, Change] = {
    "write": lambda mgr, path, etag: mgr.write(path, "new\n", if_match=etag),
    "append": lambda mgr, path, etag: mgr.append(path, "new\n", etag),
    "edit": lambda mgr, path, etag: mgr.edit(path, "old", "new", etag),
    "rewrite": lambda mgr, path, etag: mgr.rewrite(path, "new\n", if_match=etag),
    "delete": lambda mgr, path, etag: mgr.delete(path, etag),
    "rename": lambda mgr, path, etag: mgr.rename(path, "to/b.md", etag),
}


def _writable(
    root: Path, notes: Mapping[str, str | bytes], **options: Any
) -> DocumentManager:
    return document_manager(root, notes, read_only=False, **options)


def _files(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes().decode()
        for path in root.rglob("*")
        if path.is_file()
    }


@pytest.mark.small
@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_read_only_vault_refuses_every_change(change: Change) -> None:
    """Read-only is the default, and refuses before the path is looked at."""
    with pytest.raises(ReadOnlyError):
        change(document_manager(ABSENT_DIR, {}), "../out.md", "any")


@pytest.mark.small
@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_path_outside_the_vault_is_refused(change: Change) -> None:
    with pytest.raises(InvalidRequestError, match=r"traversal detected: \.\./out\.md"):
        change(_writable(ABSENT_DIR, {}), "../out.md", "any")


@pytest.mark.small
@pytest.mark.parametrize("name", ["write", "append", "edit", "rewrite"])
def test_text_goes_only_into_a_note(name: str) -> None:
    with pytest.raises(InvalidRequestError, match=r"must end with '\.md': notes\.yaml"):
        CHANGES[name](_writable(ABSENT_DIR, {}), "notes.yaml", "any")


@pytest.mark.small
@pytest.mark.parametrize("name", ["append", "edit", "rewrite", "delete", "rename"])
def test_a_missing_note_is_not_found_whatever_the_etag(name: str) -> None:
    with pytest.raises(DocumentNotFoundError, match=r"gone\.md"):
        CHANGES[name](_writable(ABSENT_DIR, {}), "gone.md", "any")


@pytest.mark.small
@pytest.mark.parametrize(
    "create",
    [
        lambda mgr: mgr.write("gone.md", "new\n", if_match="any"),
        lambda mgr: mgr.append("gone.md", "new\n", "any", create_if_missing=True),
    ],
    ids=["write", "append"],
)
def test_an_etag_refuses_to_create_a_note(
    create: Callable[[DocumentManager], object],
) -> None:
    with pytest.raises(ConcurrentModificationError) as raised:
        create(_writable(ABSENT_DIR, {}))
    assert raised.value.actual == "(file does not exist)"


@pytest.mark.medium
@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_stale_etag_refuses_every_change(tmp_path: Path, change: Change) -> None:
    marked: list[str] = []
    reports: list[tuple[object, ...]] = []
    manager = _writable(
        tmp_path,
        {"a.md": OLD},
        mark_paths_dirty=marked.extend,
        on_write_callback=lambda *call: reports.append(call),
    )
    with pytest.raises(ConcurrentModificationError) as raised:
        change(manager, "a.md", "stale")
    error = raised.value
    assert (error.path, error.expected, error.actual) == ("a.md", "stale", OLD_ETAG)
    assert _files(tmp_path) == {"a.md": OLD}
    assert (marked, reports) == ([], [])


@pytest.mark.medium
@pytest.mark.parametrize(
    ("name", "result", "files", "report"),
    [
        (
            "write",
            WriteResult(path="a.md", created=False),
            {"a.md": "new\n"},
            ("a.md", "new\n", "write"),
        ),
        (
            "append",
            WriteResult(path="a.md", created=False),
            {"a.md": "old\nnew\n"},
            ("a.md", "old\nnew\n", "edit"),
        ),
        (
            "edit",
            EditResult(path="a.md", replacements=1),
            {"a.md": "new\n"},
            ("a.md", "new\n", "edit"),
        ),
        ("rewrite", None, {"a.md": "new\n"}, ("a.md", "new\n", "edit")),
        ("delete", DeleteResult(path="a.md"), {}, ("a.md", "", "delete")),
        (
            "rename",
            RenameResult(old_path="a.md", new_path="to/b.md"),
            {"to/b.md": OLD},
            ("to/b.md", OLD, "rename"),
        ),
    ],
    ids=CHANGES,
)
def test_with_the_notes_etag_a_change_lands_and_is_reported_once(
    tmp_path: Path,
    name: str,
    result: object,
    files: dict[str, str],
    report: tuple[str, str, str],
) -> None:
    marked: list[str] = []
    reports: list[tuple[object, ...]] = []
    manager = _writable(
        tmp_path,
        {"a.md": OLD},
        mark_paths_dirty=marked.extend,
        on_write_callback=lambda *call: reports.append(call),
    )
    assert CHANGES[name](manager, "a.md", OLD_ETAG) == result
    assert _files(tmp_path) == files
    path, content, operation = report
    assert marked == sorted({"a.md", path})
    assert reports == [(tmp_path / path, content, operation)]


@pytest.mark.medium
def test_a_write_to_an_excluded_path_is_marked_too(tmp_path: Path) -> None:
    """The index leaves the path out itself, and removes what it still holds."""
    marked: list[str] = []
    manager = _writable(
        tmp_path, {}, exclude_patterns=["drafts/*"], mark_paths_dirty=marked.extend
    )
    manager.write("drafts/a.md", "new\n")
    assert marked == ["drafts/a.md"]


@pytest.mark.small
def test_exclude_patterns_decide_what_is_excluded() -> None:
    manager = document_manager(ABSENT_DIR, {}, exclude_patterns=["*.tmp", "drafts/*"])
    paths = ["notes.tmp", "drafts/a.md", "a.md"]
    assert [manager.is_excluded(path) for path in paths] == [True, True, False]


@pytest.mark.medium
class TestWrite:
    def test_a_new_note_is_created_with_its_folders(self, tmp_path: Path) -> None:
        result = _writable(tmp_path, {}).write("deep/er/a.md", "café\n")
        assert result == WriteResult(path="deep/er/a.md", created=True)
        assert _files(tmp_path) == {"deep/er/a.md": "café\n"}

    def test_without_an_etag_an_existing_note_is_replaced(self, tmp_path: Path) -> None:
        manager = _writable(tmp_path, {"a.md": OLD})
        assert manager.write("a.md", "new\n").created is False
        assert _files(tmp_path) == {"a.md": "new\n"}

    def test_frontmatter_keeps_its_order_and_its_values(self, tmp_path: Path) -> None:
        fields = {
            "zeta": "",
            "title": "观察/ETF",
            "tags": ["测试"],
            "draft": False,
            "day": "2026-11-05",
            "nested": {"zeta": 1, "alpha": 2},
            "records": [{"zeta": "末", "alpha": "首"}],
        }
        given = json.dumps(fields)
        manager = _writable(tmp_path, {})
        manager.write("a.md", "# A\n\nbody", fields)
        assert _files(tmp_path)["a.md"] == (
            "---\n"
            "zeta: ''\n"
            "title: 观察/ETF\n"
            "tags:\n- 测试\n"
            "draft: false\n"
            "day: '2026-11-05'\n"
            "nested:\n  zeta: 1\n  alpha: 2\n"
            "records:\n- zeta: 末\n  alpha: 首\n"
            "---\n\n# A\n\nbody"
        )
        note = manager.read("a.md")
        assert note is not None
        # As JSON text, because comparing two dicts ignores their order.
        assert json.dumps(note.frontmatter) == given
        assert json.dumps(fields) == given

    def test_any_property_name_is_written(self, tmp_path: Path) -> None:
        """#2951: ``handler`` was dropped and ``content`` raised."""
        mgr = _writable(tmp_path, {})
        mgr.write("a.md", "Body", frontmatter={"handler": "x", "content": "y"})
        assert _files(tmp_path) == {"a.md": "---\nhandler: x\ncontent: y\n---\n\nBody"}

    def test_a_note_can_be_frontmatter_alone(self, tmp_path: Path) -> None:
        manager = _writable(tmp_path, {})
        manager.write("a.md", "", {"title": "Empty"})
        note = manager.read("a.md")
        assert note is not None
        assert note.frontmatter == {"title": "Empty"}

    def test_a_note_is_replaced_not_written_in_place(self, tmp_path: Path) -> None:
        """Else a reader could see half a note, and a failure could leave one."""
        manager = _writable(tmp_path, {"a.md": OLD})
        (tmp_path / "same-file").hardlink_to(tmp_path / "a.md")
        manager.write("a.md", "new\n")
        assert _files(tmp_path) == {"a.md": "new\n", "same-file": OLD}


@pytest.mark.medium
class TestProtectedNotes:
    """``write_protect_existing``: replacing a note takes proof of having read it."""

    def test_a_blind_overwrite_is_refused(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        manager = _writable(tmp_path, {"a.md": OLD}, write_protect_existing=True)
        with (
            caplog.at_level(logging.INFO),
            pytest.raises(DocumentExistsError, match=r"^a\.md exists") as raised,
        ):
            manager.write("a.md", "new\n")
        assert _files(tmp_path) == {"a.md": OLD}
        for way_out in ("'read'", "if_match", "'edit'", "'append'"):
            assert way_out in str(raised.value)
        assert "Do not delete and recreate" in str(raised.value)
        # The setting is for the operator, not for the model.
        setting = "MARKDOWN_VAULT_MCP_WRITE_PROTECT_EXISTING"
        assert setting in caplog.text
        assert setting not in str(raised.value)

    def test_a_stale_etag_is_a_conflict(self, tmp_path: Path) -> None:
        manager = _writable(tmp_path, {"a.md": OLD}, write_protect_existing=True)
        with pytest.raises(ConcurrentModificationError):
            manager.write("a.md", "new\n", if_match="stale")

    @pytest.mark.parametrize(
        "change",
        [
            lambda mgr: mgr.write("a.md", "new\n", if_match=OLD_ETAG),
            lambda mgr: mgr.write("a.md", "new\n", allow_overwrite=True),
            lambda mgr: mgr.write("b.md", "new\n"),
            lambda mgr: mgr.edit("a.md", "old", "new"),
            lambda mgr: mgr.append("a.md", "new\n"),
        ],
        ids=["etag", "allowed", "new note", "edit", "append"],
    )
    def test_other_changes_go_through(
        self, tmp_path: Path, change: Callable[[DocumentManager], object]
    ) -> None:
        change(_writable(tmp_path, {"a.md": OLD}, write_protect_existing=True))
        assert "new\n" in "".join(_files(tmp_path).values())


class TestAppend:
    @pytest.mark.medium
    @pytest.mark.parametrize(
        ("before", "after"),
        [
            ("---\nz: 1\na: 2\n---\n# A\n", "---\nz: 1\na: 2\n---\n# A\nmore"),
            ("# A\n\ntail", "# A\n\ntail\nmore"),
            ("", "more"),
        ],
        ids=["line end", "no line end", "empty note"],
    )
    def test_the_text_starts_on_its_own_line(
        self, tmp_path: Path, before: str, after: str
    ) -> None:
        _writable(tmp_path, {"a.md": before}).append("a.md", "more")
        assert _files(tmp_path) == {"a.md": after}

    @pytest.mark.medium
    def test_a_missing_note_is_created_on_request(self, tmp_path: Path) -> None:
        manager = _writable(tmp_path, {})
        result = manager.append("new/a.md", "first\n", create_if_missing=True)
        assert result == WriteResult(path="new/a.md", created=True)
        assert _files(tmp_path) == {"new/a.md": "first\n"}

    @pytest.mark.small
    def test_nothing_to_append_is_refused(self) -> None:
        with pytest.raises(InvalidRequestError, match="content must not be empty"):
            _writable(ABSENT_DIR, {}).append("a.md", "")


class TestEdit:
    @pytest.mark.medium
    def test_the_text_is_replaced_and_the_rest_stays(self, tmp_path: Path) -> None:
        header = "---\nzeta: 1\nalpha: 2\n---\n"
        manager = _writable(tmp_path, {"a.md": header + "one\u2014two\none-two\n"})
        result = manager.edit("a.md", "one-two", "new", line_start=5, line_end=5)
        assert result == EditResult(
            path="a.md", replacements=1, match_type="normalized"
        )
        assert _files(tmp_path) == {"a.md": header + "new\none-two\n"}

    @pytest.mark.medium
    def test_text_that_is_not_there_is_a_conflict(self, tmp_path: Path) -> None:
        manager = _writable(tmp_path, {"a.md": OLD})
        with pytest.raises(EditConflictError, match=r"not found in a\.md$"):
            manager.edit("a.md", "NOPE NOPE NOPE", "new")
        assert _files(tmp_path) == {"a.md": OLD}

    @pytest.mark.small
    def test_wrong_arguments_are_refused_before_the_note_is_looked_for(self) -> None:
        with pytest.raises(InvalidRequestError, match="Must provide old_text"):
            _writable(ABSENT_DIR, {}).edit("gone.md")

    @pytest.mark.medium
    def test_a_byte_order_mark_is_dropped(self, tmp_path: Path) -> None:
        manager = _writable(tmp_path, {"a.md": b"\xef\xbb\xbf# Title\n\nold\n"})
        manager.edit("a.md", "old", "new")
        assert _files(tmp_path) == {"a.md": "# Title\n\nnew\n"}
