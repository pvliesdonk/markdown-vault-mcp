"""Tests for DocumentManager in isolation (no Vault dependency)."""

from __future__ import annotations

import threading
from copy import deepcopy
from typing import TYPE_CHECKING

import frontmatter as fm
import pytest

from markdown_vault_mcp.vault import VaultSettings
from tests.fixtures.hypothesis_budget import examples

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

from markdown_vault_mcp.exceptions import (
    ConcurrentModificationError,
    DocumentExistsError,
    DocumentNotFoundError,
    EditConflictError,
    ReadOnlyError,
)
from markdown_vault_mcp.fts_index import FTSIndex
from markdown_vault_mcp.hashing import compute_etag
from markdown_vault_mcp.managers.document import DocumentManager
from markdown_vault_mcp.scanner import HeadingChunker, scan_directory

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def doc_vault(tmp_path: Path) -> Path:
    """Create a small vault with a few notes and an attachment."""
    alpha = tmp_path / "alpha.md"
    alpha.write_text(
        "---\ntitle: Alpha\n---\n# Alpha\n\nHello world.\n",
        encoding="utf-8",
    )
    beta = tmp_path / "beta.md"
    beta.write_text(
        "---\ntitle: Beta\n---\n# Beta\n\nLink to [alpha](alpha.md).\n",
        encoding="utf-8",
    )
    sub = tmp_path / "sub"
    sub.mkdir()
    gamma = sub / "gamma.md"
    gamma.write_text(
        "---\ntitle: Gamma\n---\n# Gamma\n\n## Section One\n\nContent.\n",
        encoding="utf-8",
    )
    # Attachment
    img = tmp_path / "image.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100)
    return tmp_path


@pytest.fixture()
def doc_mgr(doc_vault: Path) -> DocumentManager:
    """Build a DocumentManager with an indexed FTS and writable vault.

    The ``mark_paths_dirty`` callback in this fixture synchronously
    updates FTS so the isolation tests can continue to assert FTS state
    after ``write`` / ``edit`` / ``delete`` / ``rename``.  In production
    (#559) the callback routes through the :class:`IndexWriter`; the
    test substitutes a synchronous shim that mirrors the behavior of
    :meth:`IndexManager.process_dirty_paths`.
    """
    from markdown_vault_mcp.scanner import parse_note as _parse_note

    # short_doc_lines=0 disables the short-doc bypass; max_chunk_words=1 forces
    # heading-boundary splitting so all heading levels appear in sections.
    _chunker = HeadingChunker(short_doc_lines=0, max_chunk_words=1)
    fts = FTSIndex(db_path=":memory:")
    for note in scan_directory(doc_vault, chunk_strategy=_chunker):
        fts.upsert_note(note)
    fts.resolve_vault_wikilinks()

    def _sync_mark_dirty(paths: object) -> None:
        for p in paths:  # type: ignore[attr-defined]
            abs_p = doc_vault / p
            try:
                if abs_p.is_file() and p.endswith(".md"):
                    note = _parse_note(abs_p, doc_vault, HeadingChunker())
                    fts.upsert_note(note)
                else:
                    fts.delete_by_path(p)
            except (OSError, UnicodeDecodeError):
                continue
        fts.resolve_vault_wikilinks()

    return DocumentManager(
        fts=fts,
        source_dir=doc_vault,
        write_lock=threading.RLock(),
        chunk_strategy=HeadingChunker(),
        read_only=False,
        mark_paths_dirty=_sync_mark_dirty,
    )


@pytest.fixture()
def protected_doc_mgr(doc_vault: Path) -> DocumentManager:
    """Build a writable DocumentManager with overwrite protection enabled."""
    fts = FTSIndex(db_path=":memory:")
    for note in scan_directory(doc_vault):
        fts.upsert_note(note)
    return DocumentManager(
        fts=fts,
        source_dir=doc_vault,
        write_lock=threading.RLock(),
        chunk_strategy=HeadingChunker(),
        read_only=False,
        write_protect_existing=True,
    )


@pytest.fixture()
def ro_doc_mgr(doc_vault: Path) -> DocumentManager:
    """Build a read-only DocumentManager."""
    fts = FTSIndex(db_path=":memory:")
    for note in scan_directory(doc_vault):
        fts.upsert_note(note)
    return DocumentManager(
        fts=fts,
        source_dir=doc_vault,
        write_lock=threading.RLock(),
        chunk_strategy=HeadingChunker(),
        read_only=True,
    )


# ---------------------------------------------------------------------------
# Write tests
# ---------------------------------------------------------------------------


class TestWrite:
    """Tests for DocumentManager.write()."""

    @pytest.mark.parametrize("case", ["issue", "permutations"])
    def test_write_with_frontmatter(
        self, doc_mgr: DocumentManager, doc_vault: Path, case: str
    ) -> None:
        metadata = {
            "up_date": "2026-11-05",
            "verdict_date": "",
            "verdict": "观察",
            "tags": ["测试"],
            "t0": False,
            "reference_url": "",
            "doc_type": "测试/验证",
            "doc_stage": "初步",
            "doc_domain": ["投资增值/ETF投资"],
            "create_date": "2026-11-05",
            "code": "000000",
            "asset_type": "etf",
            "nested": {"zeta": 1, "alpha": 2},
            "records": [{"zeta": "末", "alpha": "首"}],
        }

        def check_order(keys: list[str]) -> None:
            supplied = {key: metadata[key] for key in keys}
            original = deepcopy(supplied)
            etag = None
            for body in ("# Created\n\nBody.", "# Replaced\n\nReplacement."):
                doc_mgr.write("ordered.md", body, supplied, if_match=etag)
                note = doc_mgr.read("ordered.md")
                assert note is not None
                post = fm.loads((doc_vault / "ordered.md").read_text(encoding="utf-8"))
                for actual in (post.metadata, note.frontmatter):
                    assert list(actual) == keys
                    assert list(actual["nested"]) == ["zeta", "alpha"]
                    assert list(actual["records"][0]) == ["zeta", "alpha"]
                    assert actual == original
                assert post.content == body
                assert body in note.content
                assert supplied == original
                assert list(supplied) == keys
                etag = note.etag

        if case == "issue":
            check_order(list(metadata))
        else:
            hypothesis = pytest.importorskip("hypothesis")
            from hypothesis import strategies as st

            hypothesis.settings(max_examples=examples(30), deadline=None)(
                hypothesis.given(st.permutations(tuple(metadata)))(check_order)
            )()

    def test_write_creates_file(self, doc_mgr: DocumentManager) -> None:
        result = doc_mgr.write("new.md", "# New\n\nContent.\n")
        assert result.created is True
        assert result.path == "new.md"

        note = doc_mgr.read("new.md")
        assert note is not None
        assert "Content." in note.content

    def test_write_creates_intermediate_dirs(self, doc_mgr: DocumentManager) -> None:
        result = doc_mgr.write("deep/nested/note.md", "# Deep\n")
        assert result.created is True

        note = doc_mgr.read("deep/nested/note.md")
        assert note is not None

    def test_write_overwrites_existing(self, doc_mgr: DocumentManager) -> None:
        result = doc_mgr.write("alpha.md", "# Replaced\n")
        assert result.created is False
        note = doc_mgr.read("alpha.md")
        assert note is not None
        assert "Replaced" in note.content

    def test_write_read_only_raises(self, ro_doc_mgr: DocumentManager) -> None:
        with pytest.raises(ReadOnlyError):
            ro_doc_mgr.write("new.md", "# New\n")

    def test_write_path_traversal_raises(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(ValueError, match="Path traversal"):
            doc_mgr.write("../../escape.md", "bad")


class TestWriteProtectExisting:
    """Tests for the write_protect_existing overwrite guard."""

    def test_new_document_is_written(
        self, protected_doc_mgr: DocumentManager, doc_vault: Path
    ) -> None:
        result = protected_doc_mgr.write("fresh.md", "# Fresh\n")
        assert result.created is True
        assert (doc_vault / "fresh.md").read_text(encoding="utf-8") == "# Fresh\n"

    def test_blind_overwrite_raises(
        self, protected_doc_mgr: DocumentManager, doc_vault: Path
    ) -> None:
        before = (doc_vault / "alpha.md").read_text(encoding="utf-8")
        with pytest.raises(DocumentExistsError, match=r"alpha\.md"):
            protected_doc_mgr.write("alpha.md", "# Replaced\n")
        assert (doc_vault / "alpha.md").read_text(encoding="utf-8") == before

    def test_refusal_steers_to_read_then_if_match_not_delete(
        self, protected_doc_mgr: DocumentManager
    ) -> None:
        """The message must point the agent at the sanctioned recovery path.

        Delete-then-recreate destroys the note first and proves nothing about
        having read it, so the refusal must not read as an invitation to it.
        """
        with pytest.raises(DocumentExistsError) as excinfo:
            protected_doc_mgr.write("alpha.md", "# Replaced\n")
        message = str(excinfo.value)
        assert "if_match" in message
        assert "'read'" in message
        assert "'edit'" in message
        assert "Do not delete and recreate" in message

    def test_overwrite_with_valid_if_match_succeeds(
        self, protected_doc_mgr: DocumentManager, doc_vault: Path
    ) -> None:
        note = protected_doc_mgr.read("alpha.md")
        assert note is not None
        result = protected_doc_mgr.write("alpha.md", "# Replaced\n", if_match=note.etag)
        assert result.created is False
        assert (doc_vault / "alpha.md").read_text(encoding="utf-8") == "# Replaced\n"

    def test_stale_if_match_still_reports_the_conflict(
        self, protected_doc_mgr: DocumentManager
    ) -> None:
        with pytest.raises(ConcurrentModificationError):
            protected_doc_mgr.write("alpha.md", "# Replaced\n", if_match="deadbeef")

    def test_allow_overwrite_bypasses_the_guard(
        self, protected_doc_mgr: DocumentManager, doc_vault: Path
    ) -> None:
        result = protected_doc_mgr.write(
            "alpha.md", "# Replaced\n", allow_overwrite=True
        )
        assert result.created is False
        assert (doc_vault / "alpha.md").read_text(encoding="utf-8") == "# Replaced\n"

    def test_edit_is_unaffected(self, protected_doc_mgr: DocumentManager) -> None:
        result = protected_doc_mgr.edit("alpha.md", "Hello world.", "Goodbye world.")
        assert result.path == "alpha.md"

    def test_append_is_unaffected(self, protected_doc_mgr: DocumentManager) -> None:
        result = protected_doc_mgr.append("alpha.md", "More text.\n")
        assert result.created is False

    @pytest.mark.medium
    def test_blind_attachment_overwrite_raises(
        self, protected_doc_mgr: DocumentManager, doc_vault: Path
    ) -> None:
        before = (doc_vault / "image.png").read_bytes()
        with pytest.raises(DocumentExistsError, match=r"image\.png"):
            protected_doc_mgr.write_attachment("image.png", b"replaced")
        assert (doc_vault / "image.png").read_bytes() == before

    def test_disabled_by_default(
        self, doc_mgr: DocumentManager, doc_vault: Path
    ) -> None:
        result = doc_mgr.write("alpha.md", "# Replaced\n")
        assert result.created is False
        assert (doc_vault / "alpha.md").read_text(encoding="utf-8") == "# Replaced\n"


# ---------------------------------------------------------------------------
# Edit tests
# ---------------------------------------------------------------------------


class TestEdit:
    """Tests for DocumentManager.edit()."""

    def test_edit_exact_match(self, doc_mgr: DocumentManager, doc_vault: Path) -> None:
        header = "---\nzeta: 1\nalpha: 2\n---\n"
        (doc_vault / "alpha.md").write_text(header + "Hello world.", encoding="utf-8")
        result = doc_mgr.edit("alpha.md", old_text="Hello world.", new_text="Goodbye.")
        assert result.replacements == 1
        assert result.match_type == "exact"
        assert (doc_vault / "alpha.md").read_text(
            encoding="utf-8"
        ) == header + "Goodbye."

        note = doc_mgr.read("alpha.md")
        assert note is not None
        assert "Goodbye." in note.content
        assert "Hello world." not in note.content

    def test_edit_returns_edit_result(self, doc_mgr: DocumentManager) -> None:
        result = doc_mgr.edit("alpha.md", old_text="Hello world.", new_text="X")
        assert result.path == "alpha.md"

    def test_edit_etag_validation(self, doc_mgr: DocumentManager) -> None:
        note = doc_mgr.read("alpha.md")
        assert note is not None
        # Valid etag should succeed.
        doc_mgr.edit(
            "alpha.md",
            old_text="Hello world.",
            new_text="Changed.",
            if_match=note.etag,
        )
        # Now the etag is stale.
        with pytest.raises(ConcurrentModificationError):
            doc_mgr.edit(
                "alpha.md",
                old_text="Changed.",
                new_text="Oops.",
                if_match=note.etag,
            )

    def test_edit_nonexistent_raises(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(DocumentNotFoundError):
            doc_mgr.edit("missing.md", old_text="x", new_text="y")

    @pytest.mark.medium
    def test_edit_not_found_raises_conflict(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(EditConflictError, match=r"not found in alpha\.md$"):
            doc_mgr.edit("alpha.md", old_text="NOPE NOPE NOPE", new_text="x")

    def test_edit_read_only_raises(self, ro_doc_mgr: DocumentManager) -> None:
        with pytest.raises(ReadOnlyError):
            ro_doc_mgr.edit("alpha.md", old_text="Hello", new_text="Bye")

    def test_edit_line_range(self, doc_mgr: DocumentManager) -> None:
        # alpha.md has: ---\ntitle: Alpha\n---\n# Alpha\n\nHello world.\n
        # Lines: 1=---, 2=title: Alpha, 3=---, 4=# Alpha, 5=(empty), 6=Hello world.
        result = doc_mgr.edit(
            "alpha.md", new_text="Replaced line.", line_start=6, line_end=6
        )
        assert result.match_type == "exact"
        note = doc_mgr.read("alpha.md")
        assert note is not None
        assert "Replaced line." in note.content

    def test_edit_line_range_empty_new_text_removes_lines(
        self, doc_mgr: DocumentManager
    ) -> None:
        doc_mgr.edit("alpha.md", line_start=5, line_end=6)
        note = doc_mgr.read("alpha.md")
        assert note is not None
        assert note.content == "---\ntitle: Alpha\n---\n# Alpha\n"

    def test_edit_line_range_empty_new_text_removes_middle_line(
        self, doc_mgr: DocumentManager
    ) -> None:
        doc_mgr.edit("alpha.md", new_text="", line_start=5, line_end=5)
        note = doc_mgr.read("alpha.md")
        assert note is not None
        assert note.content == "---\ntitle: Alpha\n---\n# Alpha\nHello world.\n"

    def test_edit_empty_old_text_raises(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(ValueError, match="old_text must not be empty"):
            doc_mgr.edit("alpha.md", old_text="", new_text="x")

    def test_edit_no_params_raises(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(ValueError, match="Must provide"):
            doc_mgr.edit("alpha.md")

    @pytest.mark.medium
    def test_an_edit_drops_a_byte_order_mark(
        self, doc_mgr: DocumentManager, doc_vault: Path
    ) -> None:
        (doc_vault / "bom.md").write_bytes(b"\xef\xbb\xbf# Title\n\nold\n")
        doc_mgr.edit("bom.md", old_text="old", new_text="new")
        assert (doc_vault / "bom.md").read_bytes() == b"# Title\n\nnew\n"


# ---------------------------------------------------------------------------
# Append tests (#980)
# ---------------------------------------------------------------------------


class TestAppend:
    """Tests for DocumentManager.append()."""

    def test_append_to_existing(self, doc_mgr: DocumentManager) -> None:
        result = doc_mgr.append("alpha.md", "Appended line.\n")
        assert result.path == "alpha.md"
        assert result.created is False

        note = doc_mgr.read("alpha.md")
        assert note is not None
        assert note.content.endswith("Hello world.\nAppended line.\n")

    def test_append_inserts_newline_when_missing(
        self, doc_mgr: DocumentManager, doc_vault: Path
    ) -> None:
        (doc_vault / "no_newline.md").write_text("# Note\n\nTail", encoding="utf-8")
        doc_mgr.append("no_newline.md", "Appended.")
        text = (doc_vault / "no_newline.md").read_text(encoding="utf-8")
        assert text == "# Note\n\nTail\nAppended."

    def test_append_verbatim_after_trailing_newline(
        self, doc_mgr: DocumentManager, doc_vault: Path
    ) -> None:
        header = "---\nzeta: 1\nalpha: 2\n---\n"
        (doc_vault / "newline.md").write_text(header + "# Note\n", encoding="utf-8")
        doc_mgr.append("newline.md", "- item\n")
        text = (doc_vault / "newline.md").read_text(encoding="utf-8")
        assert text == header + "# Note\n- item\n"

    def test_append_updates_fts(self, doc_mgr: DocumentManager) -> None:
        doc_mgr.append("alpha.md", "\nZanzibar content marker.\n")
        results = doc_mgr._fts.search("Zanzibar")
        assert any(r.path == "alpha.md" for r in results)

    def test_append_nonexistent_raises(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(DocumentNotFoundError):
            doc_mgr.append("missing.md", "content\n")

    def test_append_create_if_missing(
        self, doc_mgr: DocumentManager, doc_vault: Path
    ) -> None:
        result = doc_mgr.append(
            "new/journal.md", "# Journal\n\nFirst entry.\n", create_if_missing=True
        )
        assert result.created is True
        text = (doc_vault / "new" / "journal.md").read_text(encoding="utf-8")
        assert text == "# Journal\n\nFirst entry.\n"

    def test_append_empty_content_raises(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(ValueError, match="content must not be empty"):
            doc_mgr.append("alpha.md", "")

    def test_append_read_only_raises(self, ro_doc_mgr: DocumentManager) -> None:
        with pytest.raises(ReadOnlyError):
            ro_doc_mgr.append("alpha.md", "x\n")

    def test_append_etag_validation(self, doc_mgr: DocumentManager) -> None:
        note = doc_mgr.read("alpha.md")
        assert note is not None
        doc_mgr.append("alpha.md", "First append.\n", if_match=note.etag)
        with pytest.raises(ConcurrentModificationError):
            doc_mgr.append("alpha.md", "Second append.\n", if_match=note.etag)

    def test_append_if_match_on_missing_file_raises(
        self, doc_mgr: DocumentManager
    ) -> None:
        with pytest.raises(ConcurrentModificationError):
            doc_mgr.append(
                "missing.md", "x\n", if_match="deadbeef", create_if_missing=True
            )

    def test_append_path_traversal_raises(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(ValueError):
            doc_mgr.append("../outside.md", "x\n")


# ---------------------------------------------------------------------------
# Delete tests
# ---------------------------------------------------------------------------


class TestDelete:
    """Tests for DocumentManager.delete()."""

    def test_delete_md(self, doc_mgr: DocumentManager) -> None:
        result = doc_mgr.delete("alpha.md")
        assert result.path == "alpha.md"
        assert doc_mgr.read("alpha.md") is None

    def test_delete_nonexistent_raises(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(DocumentNotFoundError):
            doc_mgr.delete("missing.md")

    def test_delete_read_only_raises(self, ro_doc_mgr: DocumentManager) -> None:
        with pytest.raises(ReadOnlyError):
            ro_doc_mgr.delete("alpha.md")

    @pytest.mark.medium
    def test_delete_attachment(self, doc_mgr: DocumentManager, doc_vault: Path) -> None:
        result = doc_mgr.delete("image.png")
        assert result.path == "image.png"
        assert not (doc_vault / "image.png").exists()


# ---------------------------------------------------------------------------
# Rename tests
# ---------------------------------------------------------------------------


class TestRename:
    """Tests for DocumentManager.rename()."""

    def test_rename_md(self, doc_mgr: DocumentManager) -> None:
        result = doc_mgr.rename("alpha.md", "alpha_renamed.md")
        assert result.old_path == "alpha.md"
        assert result.new_path == "alpha_renamed.md"
        assert doc_mgr.read("alpha.md") is None
        assert doc_mgr.read("alpha_renamed.md") is not None

    def test_rename_nonexistent_raises(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(DocumentNotFoundError):
            doc_mgr.rename("missing.md", "other.md")

    def test_rename_target_exists_raises(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(DocumentExistsError):
            doc_mgr.rename("alpha.md", "beta.md")

    @pytest.mark.medium  # moves files on disk
    @pytest.mark.parametrize(
        ("path", "target"), [("alpha.md", "taken.md"), ("image.png", "taken.png")]
    )
    def test_rename_onto_a_folder_moves_nothing(
        self, doc_mgr: DocumentManager, doc_vault: Path, path: str, target: str
    ) -> None:
        (doc_vault / target).mkdir()
        with pytest.raises(DocumentExistsError, match=f"'{target}' is a folder"):
            doc_mgr.rename(path, target)
        assert (doc_vault / path).is_file()
        assert list((doc_vault / target).iterdir()) == []

    def test_rename_read_only_raises(self, ro_doc_mgr: DocumentManager) -> None:
        with pytest.raises(ReadOnlyError):
            ro_doc_mgr.rename("alpha.md", "other.md")

    @pytest.mark.medium
    def test_rename_attachment(self, doc_mgr: DocumentManager, doc_vault: Path) -> None:
        result = doc_mgr.rename("image.png", "photo.png")
        assert result.old_path == "image.png"
        assert result.new_path == "photo.png"
        assert not (doc_vault / "image.png").exists()
        assert (doc_vault / "photo.png").exists()


@pytest.mark.medium
@pytest.mark.parametrize(
    ("change", "target"),
    [
        (
            lambda mgr: mgr.rename("sub/gamma.md", "new.md", update_links=True),
            "[[new]]",
        ),
        (lambda mgr: mgr.move_folder("sub", "moved"), "[[moved/gamma]]"),
    ],
    ids=["rename", "move-folder"],
)
def test_links_are_rewritten_from_the_refreshed_index(
    doc_vault: Path, change: Callable[[DocumentManager], object], target: str
) -> None:
    # The link is in a write that the index has not taken in yet (#1464).
    (doc_vault / "late.md").write_text("See [[gamma]].\n", encoding="utf-8")
    fts = FTSIndex(db_path=":memory:")

    def refresh() -> None:
        for note in scan_directory(doc_vault):
            fts.upsert_note(note)
        fts.resolve_vault_wikilinks()

    mgr = DocumentManager(
        fts=fts,
        source_dir=doc_vault,
        write_lock=threading.RLock(),
        chunk_strategy=HeadingChunker(),
        read_only=False,
        sync_index=refresh,
    )
    change(mgr)
    assert (doc_vault / "late.md").read_text(encoding="utf-8") == f"See {target}.\n"


# ---------------------------------------------------------------------------
# Attachment tests
# ---------------------------------------------------------------------------


@pytest.mark.medium
class TestAttachments:
    """Tests for read_attachment and write_attachment."""

    def test_read_attachment(self, doc_mgr: DocumentManager) -> None:
        result = doc_mgr.read_attachment("image.png")
        assert result.path == "image.png"
        assert result.size_bytes > 0
        assert result.content_base64  # non-empty
        assert result.etag  # non-empty

    def test_write_attachment(self, doc_mgr: DocumentManager, doc_vault: Path) -> None:
        data = b"fake PDF content"
        result = doc_mgr.write_attachment("doc.pdf", data)
        assert result.created is True
        assert (doc_vault / "doc.pdf").read_bytes() == data

    def test_write_attachment_read_only(self, ro_doc_mgr: DocumentManager) -> None:
        with pytest.raises(ReadOnlyError):
            ro_doc_mgr.write_attachment("x.pdf", b"data")


# ---------------------------------------------------------------------------
# Validation tests
# ---------------------------------------------------------------------------


class TestValidation:
    """Tests for path validation helpers."""

    def test_validate_path_rejects_traversal(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(ValueError, match="Path traversal"):
            doc_mgr._validate_path("../../etc/passwd.md")

    def test_validate_path_rejects_non_md(self, doc_mgr: DocumentManager) -> None:
        with pytest.raises(ValueError, match=r"must end with '\.md'"):
            doc_mgr._validate_path("file.txt")

    def test_validate_path_valid(
        self, doc_mgr: DocumentManager, doc_vault: Path
    ) -> None:
        result = doc_mgr._validate_path("alpha.md")
        assert result == (doc_vault / "alpha.md").resolve()

    def test_check_writable_raises_when_read_only(
        self, ro_doc_mgr: DocumentManager
    ) -> None:
        with pytest.raises(ReadOnlyError):
            ro_doc_mgr._check_writable()

    def test_check_writable_ok_when_writable(self, doc_mgr: DocumentManager) -> None:
        doc_mgr._check_writable()  # should not raise

    def test_is_path_excluded(self, doc_vault: Path) -> None:
        fts = FTSIndex(db_path=":memory:")
        mgr = DocumentManager(
            fts=fts,
            source_dir=doc_vault,
            write_lock=threading.RLock(),
            chunk_strategy=HeadingChunker(),
            exclude_patterns=["*.tmp", "drafts/*"],
        )
        assert mgr._is_path_excluded("notes.tmp") is True
        assert mgr._is_path_excluded("drafts/foo.md") is True
        assert mgr._is_path_excluded("alpha.md") is False

    def test_write_to_excluded_path_still_marks_dirty(self, doc_vault: Path) -> None:
        """Excluded paths ARE dirty-marked; the index layer purges them.

        Exclusion is enforced at the IndexManager choke points
        (process_dirty_paths / flush_dirty_embeddings), not here — an
        unconditional mark keeps the purge-on-delete safety net for stale
        excluded entries. See tests/test_managers_index.py for the
        choke-point behavior.
        """
        fts = FTSIndex(db_path=":memory:")
        marked: list[str] = []
        mgr = DocumentManager(
            fts=fts,
            source_dir=doc_vault,
            write_lock=threading.RLock(),
            chunk_strategy=HeadingChunker(),
            read_only=False,
            exclude_patterns=["_conventions.md", "**/_conventions.md"],
            mark_paths_dirty=lambda paths: marked.extend(paths),
        )
        mgr.write("sub/_conventions.md", "Folder rules.")
        assert marked == ["sub/_conventions.md"]


# ---------------------------------------------------------------------------
# Callback wiring tests
# ---------------------------------------------------------------------------


class TestCallbacks:
    """Tests that callbacks are invoked during write operations."""

    def test_write_fires_callbacks(self, doc_vault: Path) -> None:
        """write() fires on_write_callback and routes the path through
        mark_paths_dirty so the IndexWriter can re-index it (#559)."""
        fts = FTSIndex(db_path=":memory:")
        for note in scan_directory(doc_vault):
            fts.upsert_note(note)

        write_calls: list[tuple] = []
        dirty_paths: list[str] = []

        mgr = DocumentManager(
            fts=fts,
            source_dir=doc_vault,
            write_lock=threading.RLock(),
            chunk_strategy=HeadingChunker(),
            read_only=False,
            on_write_callback=lambda p, _c, op: write_calls.append((p, op)),
            mark_paths_dirty=lambda paths: dirty_paths.extend(paths),
        )
        mgr.write("cb_test.md", "# Callback test\n")
        assert len(write_calls) == 1
        assert write_calls[0][1] == "write"
        assert "cb_test.md" in dirty_paths

    def test_delete_fires_dirty_callback(self, doc_vault: Path) -> None:
        """delete() routes the removed path through mark_paths_dirty so the
        IndexWriter can purge it (#559)."""
        fts = FTSIndex(db_path=":memory:")
        for note in scan_directory(doc_vault):
            fts.upsert_note(note)

        dirty_paths: list[str] = []
        write_calls: list[str] = []

        mgr = DocumentManager(
            fts=fts,
            source_dir=doc_vault,
            write_lock=threading.RLock(),
            chunk_strategy=HeadingChunker(),
            read_only=False,
            on_write_callback=lambda _p, _c, op: write_calls.append(op),
            mark_paths_dirty=lambda paths: dirty_paths.extend(paths),
        )
        mgr.delete("alpha.md")
        assert "alpha.md" in dirty_paths
        assert "delete" in write_calls


#: The etag of ``alpha.md`` in ``doc_vault``.
ALPHA_ETAG = compute_etag(b"---\ntitle: Alpha\n---\n# Alpha\n\nHello world.\n")


@pytest.mark.medium  # looks at the lock from a second thread
@pytest.mark.parametrize(
    "change",
    [
        lambda mgr: mgr.write("new.md", "text"),
        lambda mgr: mgr.write_attachment("new.png", b"x"),
        lambda mgr: mgr.edit("alpha.md", "Hello", "Bye"),
        lambda mgr: mgr.append("alpha.md", "more"),
        lambda mgr: mgr.rewrite("alpha.md", "new", if_match=ALPHA_ETAG),
        lambda mgr: mgr.rename("alpha.md", "new.md"),
        lambda mgr: mgr.delete("alpha.md"),
    ],
    ids=["write", "write_attachment", "edit", "append", "rewrite", "rename", "delete"],
)
def test_each_change_is_reported_while_the_lock_is_held(
    doc_vault: Path, change: Callable[[DocumentManager], object]
) -> None:
    """Else a git pull could start between a write and its commit (#571)."""
    lock = threading.RLock()
    was_free: list[bool] = []

    def look() -> None:
        free = lock.acquire(blocking=False)
        if free:
            lock.release()
        was_free.append(free)

    def on_write(*_args: object) -> None:
        other = threading.Thread(target=look)
        other.start()
        other.join()

    change(
        DocumentManager(
            fts=FTSIndex(db_path=":memory:"),
            source_dir=doc_vault,
            write_lock=lock,
            chunk_strategy=HeadingChunker(),
            read_only=False,
            on_write_callback=on_write,
        )
    )
    assert was_free == [False]


# ---------------------------------------------------------------------------
# attachment_size tests
# ---------------------------------------------------------------------------


class TestAttachmentSize:
    """DocumentManager.attachment_size returns the on-disk byte size."""

    def _mgr(self, source_dir: Path) -> DocumentManager:
        return DocumentManager(
            fts=FTSIndex(db_path=":memory:"),
            source_dir=source_dir,
            write_lock=threading.RLock(),
            chunk_strategy=HeadingChunker(),
            attachment_extensions=["bin", "png"],
        )

    @pytest.mark.medium  # reads the disk
    def test_returns_correct_size(self, doc_vault: Path) -> None:
        """attachment_size() returns the byte count matching the written file."""
        content = b"x" * 12345
        (doc_vault / "sized.bin").write_bytes(content)
        mgr = self._mgr(doc_vault)
        assert mgr.attachment_size("sized.bin") == 12345


# ---------------------------------------------------------------------------
# Vault-level tests for the new mark_paths_dirty boundary (#559)
# ---------------------------------------------------------------------------


def test_write_marks_path_dirty_via_vault(tmp_path: Path) -> None:
    """Through Vault: write() routes FTS update via writer mark_dirty."""
    from markdown_vault_mcp.vault import Vault

    col = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
    try:
        col.index.build_index()
        # Freeze the writer so we can observe the dirty-mark pre-drain.
        col._coordinator.writer.close(timeout=5)
        col.writer.write(path="new.md", content="# new\n\nhello")
        assert (tmp_path / "new.md").exists()
        assert "new.md" in col._coordinator.writer.snapshot_dirty_paths()
    finally:
        col.close()
