"""Tests for :class:`ArtifactStore` (#1235), over the in-memory file layer.

:meth:`~ArtifactStore.unlink` and :meth:`~ArtifactStore.move` report no write:
the manager reports one after its note or attachment branch closes, so a
report from the store would double it or move it outside the lock.
"""

from __future__ import annotations

import base64
import logging
import threading
from typing import TYPE_CHECKING, Any
from unittest.mock import DEFAULT, MagicMock, Mock

import pytest

from markdown_vault_core._vault_files import VaultFiles
from markdown_vault_core.exceptions import (
    ConcurrentModificationError,
    DocumentExistsError,
    DocumentNotFoundError,
    InvalidRequestError,
    ReadOnlyError,
)
from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.hashing import compute_etag
from markdown_vault_core.managers._write_notifier import WriteNotifier
from markdown_vault_core.managers.artifacts import ArtifactPolicy, ArtifactStore
from markdown_vault_core.managers.document import DocumentManager
from markdown_vault_core.scanner import HeadingChunker
from tests.fixtures.vault_files import MemoryFiles

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: A write as the store reports it: path, content and operation.
Report = tuple[Any, ...]


def _files(**attachments: bytes) -> MemoryFiles:
    """Return a vault holding *attachments*, each keyword naming a ``.png``."""
    files = MemoryFiles()
    for name, data in attachments.items():
        files.add(files.root / f"{name}.png", data)
    return files


def _store(
    files: MemoryFiles,
    *,
    through: VaultFiles | None = None,
    lock: Any = None,
    reports: list[Report] | None = None,
    **policy: Any,
) -> ArtifactStore:
    """Build a writable store over *files*.

    Args:
        files: The vault's files; its root is the vault folder.
        through: The file operations the store makes, when a test stubs or
            watches them; *files* itself otherwise.
        lock: The shared write lock; a new one otherwise.
        reports: Collects each write the store reports.
        policy: Fields of ``ArtifactPolicy``.

    Returns:
        The store.
    """
    seen: list[Report] = [] if reports is None else reports
    return ArtifactStore(
        files.root,
        write_lock=lock or threading.RLock(),
        notifier=WriteNotifier(lambda *write: seen.append(write)),
        policy=ArtifactPolicy(**{"read_only": False, **policy}),
        files=through or files,
    )


def _watched(files: MemoryFiles) -> Mock:
    """Return *files* behind a mock, to stub one operation or see its calls."""
    return Mock(spec=VaultFiles, wraps=files)


#: Every way to look at one attachment.
LOOKS = pytest.mark.parametrize(
    "look",
    [ArtifactStore.size, ArtifactStore.read, ArtifactStore.read_bytes],
    ids=["size", "read", "read_bytes"],
)


@pytest.mark.small
class TestValidatePath:
    def test_an_allowed_path_resolves_under_the_vault(self) -> None:
        files = _files()
        store, path = _store(files), files.root / "assets" / "a.png"
        assert store.validate_path("assets/a.png") == path
        # What a symbolic link points at: tests/test_reader_path_checks.py.
        assert store.validate_link_target("assets/a.png") == path

    @pytest.mark.parametrize(
        ("path", "message"),
        [
            ("note.md", "use the note read/write methods"),
            ("../outside.png", "traversal"),
            ("/etc/passwd.pdf", "traversal"),
            ("a\x00.png", "NUL"),
        ],
    )
    def test_a_path_it_does_not_serve_is_refused(self, path: str, message: str) -> None:
        with pytest.raises(InvalidRequestError, match=message):
            _store(_files()).validate_path(path)

    @pytest.mark.parametrize("path", ["note.md", "a.xyz", "a\x00.png"])
    def test_the_spelling_alone_can_refuse_a_path(self, path: str) -> None:
        with pytest.raises(InvalidRequestError):
            _store(_files()).check_path(path)

    def test_a_refused_extension_names_the_setting_in_the_log_only(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The model's text says what is allowed; the operator reads the log (#1639)."""
        setting = "MARKDOWN_VAULT_MCP_ATTACHMENT_EXTENSIONS"
        store = _store(_files(), attachment_extensions=["png"])
        with (
            caplog.at_level(logging.INFO),
            pytest.raises(
                InvalidRequestError, match=r"allowlist.*Allowed: \.png\."
            ) as e,
        ):
            store.validate_path("a.xyz")
        assert setting not in str(e.value)
        assert setting in caplog.text

    @pytest.mark.parametrize("configured", ["pdf", "PDF", ".pdf"])
    def test_the_spelling_of_an_allowed_extension_does_not_matter(
        self, configured: str
    ) -> None:
        """``ATTACHMENT_EXTENSIONS=PDF`` once matched nothing (#1239)."""
        files = _files()
        store = _store(files, attachment_extensions=[configured])
        assert store.validate_path("report.pdf") == files.root / "report.pdf"

    def test_the_wildcard_allows_everything_but_a_note(self) -> None:
        files = _files()
        store = _store(files, attachment_extensions=["*"])
        assert store.validate_path("a.whatever") == files.root / "a.whatever"
        with pytest.raises(InvalidRequestError, match="use the note read/write"):
            store.validate_path("a.md")


@pytest.mark.small
class TestRead:
    def test_the_size_needs_no_read(self) -> None:
        files = _files(a=b"12345")
        watched = _watched(files)
        assert _store(files, through=watched).size("a.png") == 5
        watched.read_bytes.assert_not_called()

    def test_the_raw_bytes(self) -> None:
        store = _store(_files(a=b"\x00\xffraw"))
        assert store.read_bytes("a.png") == b"\x00\xffraw"

    def test_the_content_with_its_metadata(self) -> None:
        raw = b"\x89PNG fake"
        files = _files(a=raw)
        facts = files.facts(files.root / "a.png")
        assert facts is not None
        got = _store(files).read("a.png")
        assert (got.path, got.mime_type, got.size_bytes) == ("a.png", "image/png", 9)
        assert base64.b64decode(got.content_base64) == raw
        assert got.modified_at == facts.modified_at
        assert got.etag == compute_etag(raw)

    @LOOKS
    @pytest.mark.parametrize("path", ["gone.png", "album.png"])
    def test_nothing_or_a_folder_there_is_not_found(
        self, look: Callable[..., object], path: str
    ) -> None:
        files = _files()
        files.make_folders(files.root / "album.png")
        with pytest.raises(DocumentNotFoundError, match="Attachment not found"):
            look(_store(files), path)

    @LOOKS
    def test_a_refused_check_is_a_fault_not_absence(
        self, look: Callable[..., object]
    ) -> None:
        files = _files()
        files.add(files.root / "locked" / "a.png", b"x")
        files.refuse(files.root / "locked")
        with pytest.raises(ValueError, match="exists but cannot be read") as raised:
            look(_store(files), "locked/a.png")
        assert not isinstance(raised.value, InvalidRequestError)

    @pytest.mark.parametrize("read", [ArtifactStore.read, ArtifactStore.read_bytes])
    def test_a_refused_read_is_a_fault_not_absence(
        self, read: Callable[..., object]
    ) -> None:
        files = _files(a=b"x")
        stubbed = _watched(files)
        stubbed.read_bytes.side_effect = PermissionError("read failed")
        with pytest.raises(ValueError, match="cannot be read: read failed") as raised:
            read(_store(files, through=stubbed), "a.png")
        assert not isinstance(raised.value, InvalidRequestError)

    @pytest.mark.parametrize("read", [ArtifactStore.read, ArtifactStore.read_bytes])
    def test_a_file_removed_before_its_read_is_not_found(
        self, read: Callable[..., object]
    ) -> None:
        files = _files(a=b"x")
        stubbed = _watched(files)
        stubbed.read_bytes.side_effect = FileNotFoundError("vanished")
        with pytest.raises(DocumentNotFoundError, match="Attachment not found"):
            read(_store(files, through=stubbed), "a.png")


@pytest.mark.small
class TestWrite:
    def test_a_new_file_is_created_with_its_folders_and_reported(self) -> None:
        files, reports = _files(), []
        result = _store(files, reports=reports).write("deep/er/a.png", b"bytes")
        target = files.root / "deep" / "er" / "a.png"
        assert (result.path, result.created) == ("deep/er/a.png", True)
        assert files.read_bytes(target) == b"bytes"
        assert reports == [(target, "", "write")]

    def test_an_overwrite_is_not_a_creation(self) -> None:
        files = _files(a=b"old")
        assert _store(files).write("a.png", b"new").created is False
        assert files.read_bytes(files.root / "a.png") == b"new"

    def test_a_protected_file_needs_proof_of_read(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        setting = "MARKDOWN_VAULT_MCP_WRITE_PROTECT_EXISTING"
        files = _files(a=b"old")
        store = _store(files, write_protect_existing=True)
        with (
            caplog.at_level(logging.INFO),
            pytest.raises(DocumentExistsError, match="proof of read") as raised,
        ):
            store.write("a.png", b"new")
        assert files.read_bytes(files.root / "a.png") == b"old"
        assert setting not in str(raised.value)
        assert setting in caplog.text
        assert "if_match" in str(raised.value)
        for note_tool in ("'edit'", "'append'"):
            assert note_tool not in str(raised.value)
        assert store.write("a.png", b"new", compute_etag(b"old")).created is False
        assert store.write("b.png", b"first").created is True

    @pytest.mark.parametrize(
        ("path", "found"),
        [
            ("a.png", compute_etag(b"old")),
            ("missing.png", "(file does not exist)"),
            ("album.png", "(file does not exist)"),
        ],
    )
    def test_an_etag_that_is_not_the_files_refuses(self, path: str, found: str) -> None:
        files, reports = _files(a=b"old"), []
        files.make_folders(files.root / "album.png")
        with pytest.raises(ConcurrentModificationError) as raised:
            _store(files, reports=reports).write(path, b"new", "stale")
        error = raised.value
        assert (error.path, error.expected, error.actual) == (path, "stale", found)
        assert files.read_bytes(files.root / "a.png") == b"old"
        assert files.list_folder(files.root) == ["a.png", "album.png"]
        assert reports == []


@pytest.mark.small
class TestUnlink:
    def test_the_file_is_gone_and_nothing_is_reported(self) -> None:
        files, reports = _files(a=b"x"), []
        removed = _store(files, reports=reports).unlink("a.png", None)
        assert removed == files.root / "a.png"
        assert files.list_folder(files.root) == []
        assert reports == []

    @pytest.mark.parametrize("path", ["gone.png", "album.png"])
    def test_nothing_or_a_folder_there_is_not_found(self, path: str) -> None:
        files = _files()
        files.make_folders(files.root / "album.png")
        with pytest.raises(DocumentNotFoundError, match="Attachment not found"):
            _store(files).unlink(path, None)

    def test_only_the_files_own_etag_removes_it(self) -> None:
        files = _files(a=b"x")
        with pytest.raises(ConcurrentModificationError):
            _store(files).unlink("a.png", compute_etag(b"other"))
        assert files.list_folder(files.root) == ["a.png"]
        _store(files).unlink("a.png", compute_etag(b"x"))
        assert files.list_folder(files.root) == []

    def test_an_etag_is_checked_without_reading_the_file_whole(self) -> None:
        files = _files(a=b"x")
        watched = _watched(files)
        _store(files, through=watched).unlink("a.png", compute_etag(b"x"))
        watched.read_bytes.assert_not_called()


@pytest.mark.small
class TestMove:
    def test_the_file_moves_into_new_folders_and_nothing_is_reported(self) -> None:
        files, reports = _files(a=b"x"), []
        moved = _store(files, reports=reports).move("a.png", "sub/deep/b.png", None)
        target = files.root / "sub" / "deep" / "b.png"
        assert moved == (files.root / "a.png", target)
        assert files.read_bytes(target) == b"x"
        assert files.list_folder(files.root) == ["sub"]
        assert reports == []

    @pytest.mark.parametrize("path", ["gone.png", "album.png"])
    def test_nothing_or_a_folder_there_is_not_found(self, path: str) -> None:
        files = _files()
        files.make_folders(files.root / "album.png")
        with pytest.raises(DocumentNotFoundError, match="Attachment not found"):
            _store(files).move(path, "b.png", None)

    @pytest.mark.parametrize(
        ("target", "message"),
        [
            (
                "b.png",
                r"'b\.png'\. .*new_path.*list_documents\(include_attachments=True\)",
            ),
            ("album.png", r"exists: 'album\.png' is a folder"),
        ],
    )
    def test_a_taken_target_is_refused(self, target: str, message: str) -> None:
        files = _files(a=b"x", b=b"y")
        files.make_folders(files.root / "album.png")
        with pytest.raises(DocumentExistsError, match=message):
            _store(files).move("a.png", target, None)
        assert files.read_bytes(files.root / "a.png") == b"x"
        assert files.read_bytes(files.root / "b.png") == b"y"
        assert files.list_folder(files.root / "album.png") == []

    def test_only_the_files_own_etag_moves_it(self) -> None:
        files = _files(a=b"x")
        with pytest.raises(ConcurrentModificationError):
            _store(files).move("a.png", "b.png", compute_etag(b"other"))
        assert files.list_folder(files.root) == ["a.png"]
        _store(files).move("a.png", "b.png", compute_etag(b"x"))
        assert files.list_folder(files.root) == ["b.png"]


#: Every change the store makes, with the file operation that makes it.
CHANGES = pytest.mark.parametrize(
    ("change", "operation"),
    [
        (lambda store: store.write("b.png", b"new"), "write_atomic"),
        (lambda store: store.unlink("a.png", None), "remove_file"),
        (lambda store: store.move("a.png", "b.png", None), "move"),
    ],
    ids=["write", "unlink", "move"],
)


@pytest.mark.small
class TestEveryChange:
    @CHANGES
    def test_a_read_only_store_refuses(
        self, change: Callable[[ArtifactStore], object], operation: str
    ) -> None:
        """The store refuses by itself, not only behind the manager's own check."""
        files = _files(a=b"x")
        watched = _watched(files)
        with pytest.raises(ReadOnlyError):
            change(_store(files, through=watched, read_only=True))
        getattr(watched, operation).assert_not_called()

    @CHANGES
    def test_the_shared_lock_is_held_while_files_change(
        self, change: Callable[[ArtifactStore], object], operation: str
    ) -> None:
        """Else a change could land in the middle of a git pull."""
        files = _files(a=b"x")
        watched, lock = _watched(files), MagicMock()
        during: list[tuple[int, int]] = []

        def note(*_args: object) -> object:
            during.append((lock.__enter__.call_count, lock.__exit__.call_count))
            return DEFAULT

        getattr(watched, operation).side_effect = note
        change(_store(files, through=watched, lock=lock))
        assert during == [(1, 0)]


@pytest.mark.small
@pytest.mark.parametrize(
    "call",
    [
        lambda store: store.size("../out.png"),
        lambda store: store.read("../out.png"),
        lambda store: store.read_bytes("../out.png"),
        lambda store: store.write("../out.png", b"new"),
        lambda store: store.unlink("../out.png", None),
        lambda store: store.move("../out.png", "in.png", None),
        lambda store: store.move("a.png", "../new.png", None),
    ],
    ids=["size", "read", "read_bytes", "write", "unlink", "move from", "move to"],
)
def test_no_call_reaches_a_file_outside_the_vault(
    call: Callable[[ArtifactStore], object],
) -> None:
    files = _files(a=b"x")
    outside = files.root.parent
    files.add(outside / "out.png", b"secret")
    with pytest.raises(InvalidRequestError, match="traversal"):
        call(_store(files))
    assert files.read_bytes(outside / "out.png") == b"secret"
    assert files.list_folder(outside) == ["out.png", files.root.name]
    assert files.list_folder(files.root) == ["a.png"]


@pytest.mark.small
def test_the_store_and_the_manager_refuse_a_read_only_vault_alike() -> None:
    files = _files()
    fts = FTSIndex(db_path=":memory:")
    try:
        manager = DocumentManager(
            fts,
            files.root,
            write_lock=threading.RLock(),
            chunk_strategy=HeadingChunker(),
            read_only=True,
        )
        with pytest.raises(ReadOnlyError, match="Vault is read-only") as from_store:
            _store(files, read_only=True).write("a.png", b"x")
        with pytest.raises(ReadOnlyError) as from_manager:
            manager.write("a.md", "x")
    finally:
        fts.close()
    assert str(from_store.value) == str(from_manager.value)


@pytest.mark.medium  # the manager writes to the disk
def test_the_manager_shares_its_lock_and_its_callback(tmp_path: Path) -> None:
    """A lock of the store's own would let a write land during a git pull."""
    lock, reports = MagicMock(), []
    fts = FTSIndex(db_path=":memory:")
    try:
        manager = DocumentManager(
            fts,
            tmp_path,
            write_lock=lock,
            chunk_strategy=HeadingChunker(),
            read_only=False,
            on_write_callback=lambda *write: reports.append(write),
        )
        manager.write_attachment("a.png", b"x")
    finally:
        fts.close()
    lock.__enter__.assert_called_once()
    assert reports == [(tmp_path / "a.png", "", "write")]
