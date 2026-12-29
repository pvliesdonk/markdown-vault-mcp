"""Tests for DocumentManager in isolation (no Vault dependency)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

from markdown_vault_mcp.exceptions import (
    DocumentExistsError,
    DocumentNotFoundError,
    ReadOnlyError,
)
from markdown_vault_mcp.fts_index import FTSIndex
from markdown_vault_mcp.hashing import compute_etag
from markdown_vault_mcp.managers.document import DocumentManager
from markdown_vault_mcp.scanner import HeadingChunker, scan_directory
from tests.fixtures.document_manager import document_manager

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
    """A writable manager over ``doc_vault``, with an empty index."""
    return document_manager(doc_vault, {}, read_only=False)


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

    @pytest.mark.medium  # looks for the target on disk
    def test_rename_target_exists_raises(self, doc_mgr: DocumentManager) -> None:
        way_out = r"'beta\.md'\. .*new_path.*; list_documents shows"
        with pytest.raises(DocumentExistsError, match=way_out):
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

    def test_blind_attachment_overwrite_raises(self, doc_vault: Path) -> None:
        manager = document_manager(
            doc_vault, {}, read_only=False, write_protect_existing=True
        )
        before = (doc_vault / "image.png").read_bytes()
        with pytest.raises(DocumentExistsError, match=r"image\.png"):
            manager.write_attachment("image.png", b"replaced")
        assert (doc_vault / "image.png").read_bytes() == before

    def test_delete_attachment(self, doc_mgr: DocumentManager, doc_vault: Path) -> None:
        result = doc_mgr.delete("image.png")
        assert result.path == "image.png"
        assert not (doc_vault / "image.png").exists()

    def test_write_attachment_read_only(self, doc_vault: Path) -> None:
        with pytest.raises(ReadOnlyError):
            document_manager(doc_vault, {}).write_attachment("x.pdf", b"data")


# ---------------------------------------------------------------------------
# Callback wiring tests
# ---------------------------------------------------------------------------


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
