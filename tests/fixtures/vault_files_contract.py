"""What ``VaultFiles`` promises its callers, as a conformance suite (#2859).

Subclass :class:`VaultFilesContract` and provide ``subject``: a
:class:`FilesUnderTest` holding the implementation, an existing empty root
folder, and a hook that makes a folder unreadable. ``tests/test_vault_files.py``
runs it against :class:`~markdown_vault_core._vault_files.DiskFiles` on a real
folder and against the in-memory double in ``tests/fixtures/vault_files.py``,
so a unit handed the double sees the answers and errors the disk gives.
"""

from __future__ import annotations

import errno
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.hashing import compute_etag

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_core._vault_files import VaultFiles


@dataclass(frozen=True)
class FilesUnderTest:
    """One implementation, ready for the contract.

    Attributes:
        files: The implementation.
        root: An existing, empty folder it can write under.
        refuse: Makes an existing folder unreadable, as mode ``000`` does.
    """

    files: VaultFiles
    root: Path
    refuse: Callable[[Path], None]


class VaultFilesContract:
    """The behaviour behind ``VaultFiles``."""

    # -- reading ---------------------------------------------------------

    def test_a_written_file_reads_back(self, subject: FilesUnderTest) -> None:
        path = subject.root / "note.md"
        subject.files.write_atomic(path, b"# Note\n")
        assert subject.files.read_bytes(path) == b"# Note\n"

    def test_reading_nothing_or_a_folder_fails(self, subject: FilesUnderTest) -> None:
        with pytest.raises(FileNotFoundError):
            subject.files.read_bytes(subject.root / "missing.md")
        with pytest.raises(IsADirectoryError):
            subject.files.read_bytes(subject.root)

    def test_the_content_hash_is_the_etag_of_the_bytes(
        self, subject: FilesUnderTest
    ) -> None:
        path = subject.root / "image.png"
        # Longer than one chunk of a chunked read.
        data = bytes(range(256)) * 100
        subject.files.write_atomic(path, data)
        assert subject.files.content_hash(path) == compute_etag(data)

    def test_hashing_nothing_or_a_folder_fails(self, subject: FilesUnderTest) -> None:
        with pytest.raises(FileNotFoundError):
            subject.files.content_hash(subject.root / "missing.png")
        with pytest.raises(IsADirectoryError):
            subject.files.content_hash(subject.root)

    # -- facts -----------------------------------------------------------

    def test_facts_tell_a_file_from_a_folder(self, subject: FilesUnderTest) -> None:
        path = subject.root / "note.md"
        subject.files.write_atomic(path, b"12345")
        file_facts = subject.files.facts(path)
        assert file_facts is not None
        assert (file_facts.kind, file_facts.size) == ("file", 5)
        folder_facts = subject.files.facts(subject.root)
        assert folder_facts is not None
        assert folder_facts.kind == "folder"

    def test_nothing_there_has_no_facts(self, subject: FilesUnderTest) -> None:
        assert subject.files.facts(subject.root / "missing.md") is None
        subject.files.write_atomic(subject.root / "note.md", b"x")
        # Below a file is not there either: pathlib's ENOTDIR (#1625).
        assert subject.files.facts(subject.root / "note.md" / "below.md") is None

    def test_a_rewrite_is_never_older(self, subject: FilesUnderTest) -> None:
        path = subject.root / "note.md"
        subject.files.write_atomic(path, b"one")
        first = subject.files.facts(path)
        subject.files.write_atomic(path, b"two!")
        second = subject.files.facts(path)
        assert first is not None and second is not None
        assert second.modified_at >= first.modified_at
        assert second.size == 4

    # -- writing ---------------------------------------------------------

    def test_a_write_replaces_the_whole_file(self, subject: FilesUnderTest) -> None:
        path = subject.root / "note.md"
        subject.files.write_atomic(path, b"a longer first version")
        subject.files.write_atomic(path, b"short")
        assert subject.files.read_bytes(path) == b"short"

    def test_a_write_needs_its_folder_and_no_folder_in_the_way(
        self, subject: FilesUnderTest
    ) -> None:
        with pytest.raises(FileNotFoundError):
            subject.files.write_atomic(subject.root / "missing" / "note.md", b"x")
        subject.files.make_folders(subject.root / "taken")
        with pytest.raises(IsADirectoryError):
            subject.files.write_atomic(subject.root / "taken", b"x")

    def test_folders_are_made_with_their_parents_once(
        self, subject: FilesUnderTest
    ) -> None:
        deep = subject.root / "a" / "b"
        subject.files.make_folders(deep)
        subject.files.make_folders(deep)
        assert subject.files.list_folder(subject.root / "a") == ["b"]

    def test_a_file_in_the_way_of_a_folder_fails(self, subject: FilesUnderTest) -> None:
        subject.files.write_atomic(subject.root / "note.md", b"x")
        with pytest.raises(FileExistsError):
            subject.files.make_folders(subject.root / "note.md")

    # -- removing and moving ---------------------------------------------

    def test_a_removed_file_is_gone(self, subject: FilesUnderTest) -> None:
        path = subject.root / "note.md"
        subject.files.write_atomic(path, b"x")
        subject.files.remove_file(path)
        assert subject.files.facts(path) is None
        with pytest.raises(FileNotFoundError):
            subject.files.remove_file(path)

    def test_removing_a_folder_as_a_file_fails(self, subject: FilesUnderTest) -> None:
        subject.files.make_folders(subject.root / "folder")
        with pytest.raises(IsADirectoryError):
            subject.files.remove_file(subject.root / "folder")
        assert subject.files.list_folder(subject.root) == ["folder"]

    def test_a_move_replaces_the_target_file(self, subject: FilesUnderTest) -> None:
        source, target = subject.root / "a.md", subject.root / "b.md"
        subject.files.write_atomic(source, b"new")
        subject.files.write_atomic(target, b"old")
        subject.files.move(source, target)
        assert subject.files.facts(source) is None
        assert subject.files.read_bytes(target) == b"new"

    def test_a_folder_moves_with_its_contents(self, subject: FilesUnderTest) -> None:
        subject.files.make_folders(subject.root / "old" / "inner")
        subject.files.write_atomic(subject.root / "old" / "inner" / "n.md", b"x")
        subject.files.move(subject.root / "old", subject.root / "new")
        assert subject.files.facts(subject.root / "old") is None
        assert subject.files.read_bytes(subject.root / "new" / "inner" / "n.md") == b"x"

    def test_a_move_needs_its_source_and_target_folder(
        self, subject: FilesUnderTest
    ) -> None:
        with pytest.raises(FileNotFoundError):
            subject.files.move(subject.root / "missing.md", subject.root / "b.md")
        subject.files.write_atomic(subject.root / "a.md", b"x")
        with pytest.raises(FileNotFoundError):
            subject.files.move(subject.root / "a.md", subject.root / "no" / "b.md")
        subject.files.make_folders(subject.root / "taken")
        with pytest.raises(IsADirectoryError):
            subject.files.move(subject.root / "a.md", subject.root / "taken")

    def test_a_folder_cannot_move_inside_itself(self, subject: FilesUnderTest) -> None:
        subject.files.make_folders(subject.root / "a")
        with pytest.raises(OSError) as raised:
            subject.files.move(subject.root / "a", subject.root / "a" / "b")
        assert raised.value.errno == errno.EINVAL
        assert subject.files.list_folder(subject.root / "a") == []

    # -- listing ---------------------------------------------------------

    def test_a_listing_names_files_and_folders_sorted(
        self, subject: FilesUnderTest
    ) -> None:
        subject.files.write_atomic(subject.root / "b.md", b"x")
        subject.files.make_folders(subject.root / "a")
        subject.files.write_atomic(subject.root / "a" / "deep.md", b"x")
        assert subject.files.list_folder(subject.root) == ["a", "b.md"]

    def test_listing_nothing_or_a_file_fails(self, subject: FilesUnderTest) -> None:
        with pytest.raises(FileNotFoundError):
            subject.files.list_folder(subject.root / "missing")
        subject.files.write_atomic(subject.root / "note.md", b"x")
        with pytest.raises(NotADirectoryError):
            subject.files.list_folder(subject.root / "note.md")

    # -- refusals: unavailable, never absent (#1625) ---------------------

    def test_an_unreadable_folder_is_refused_not_empty(
        self, subject: FilesUnderTest
    ) -> None:
        folder = subject.root / "locked"
        subject.files.make_folders(folder)
        subject.files.write_atomic(folder / "note.md", b"x")
        subject.refuse(folder)
        assert subject.files.facts(folder) is not None
        with pytest.raises(PermissionError):
            subject.files.list_folder(folder)
        with pytest.raises(PermissionError):
            subject.files.facts(folder / "note.md")
        with pytest.raises(PermissionError):
            subject.files.read_bytes(folder / "note.md")
        with pytest.raises(PermissionError):
            subject.files.content_hash(folder / "note.md")
        with pytest.raises(PermissionError):
            subject.files.write_atomic(folder / "other.md", b"x")
