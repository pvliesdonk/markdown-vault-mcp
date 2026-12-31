"""The disk and in-memory file layers pass one contract (#2859)."""

from __future__ import annotations

import errno
import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core._vault_files import DISK_FILES
from tests.fixtures.vault_files import MemoryFiles
from tests.fixtures.vault_files_contract import FilesUnderTest, VaultFilesContract

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.mark.medium
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root bypasses folder permissions",
)
class TestDiskFiles(VaultFilesContract):
    """The real filesystem, under ``tmp_path``."""

    @pytest.fixture
    def subject(self, tmp_path: Path) -> Iterator[FilesUnderTest]:
        locked: list[Path] = []

        def refuse(folder: Path) -> None:
            folder.chmod(0)
            locked.append(folder)

        try:
            yield FilesUnderTest(DISK_FILES, tmp_path, refuse)
        finally:
            for folder in locked:
                folder.chmod(0o755)


@pytest.mark.small
class TestMemoryFiles(VaultFilesContract):
    """The shared in-memory double."""

    @pytest.fixture
    def subject(self) -> FilesUnderTest:
        files = MemoryFiles()
        return FilesUnderTest(files, files.root, files.refuse)


@pytest.mark.small
def test_the_double_takes_absolute_paths_only() -> None:
    with pytest.raises(ValueError, match="absolute"):
        MemoryFiles().read_bytes(Path("note.md"))


@pytest.mark.small
def test_add_creates_the_folders_a_file_needs() -> None:
    files = MemoryFiles()
    files.add(files.root / "a" / "b" / "n.md", "text")
    assert files.read_bytes(files.root / "a" / "b" / "n.md") == b"text"


@pytest.mark.medium
@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_disk_reports_a_pipe_as_other(tmp_path: Path) -> None:
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    facts = DISK_FILES.facts(pipe)
    assert facts is not None
    assert facts.kind == "other"


@pytest.mark.small
def test_after_read_runs_between_a_read_and_the_next_call() -> None:
    files = MemoryFiles()
    note = files.root / "n.md"
    files.add(note, "text")
    files.after_read = files.remove_file
    assert files.read_bytes(note) == b"text"
    assert files.facts(note) is None


@pytest.mark.medium
def test_disk_reports_a_link_loop_as_absent(tmp_path: Path) -> None:
    (tmp_path / "a.png").symlink_to(tmp_path / "b.png")
    (tmp_path / "b.png").symlink_to(tmp_path / "a.png")
    assert DISK_FILES.facts(tmp_path / "a.png") is None


@pytest.mark.medium
def test_disk_replaces_a_file_instead_of_writing_into_it(tmp_path: Path) -> None:
    """A second hard link keeps the old bytes only when a new file took the name."""
    target, old_file = tmp_path / "a.png", tmp_path / "old.png"
    target.write_bytes(b"old")
    old_file.hardlink_to(target)
    DISK_FILES.write_atomic(target, b"new")
    assert target.read_bytes() == b"new"
    assert old_file.read_bytes() == b"old"


@pytest.fixture
def other_filesystem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder that a rename into is refused, as on another filesystem.

    A test cannot count on a second filesystem, so ``Path.replace`` gives the
    answer the operating system would.
    """
    mounted = tmp_path / "mounted"
    mounted.mkdir()

    def refuse(self: Path, _target: Path) -> Path:
        raise OSError(errno.EXDEV, os.strerror(errno.EXDEV), str(self))

    monkeypatch.setattr(Path, "replace", refuse)
    return mounted


@pytest.mark.medium
def test_disk_moves_a_file_to_another_filesystem(
    tmp_path: Path, other_filesystem: Path
) -> None:
    source, target = tmp_path / "a.png", other_filesystem / "b.png"
    source.write_bytes(b"new")
    target.write_bytes(b"old")
    DISK_FILES.move(source, target)
    assert target.read_bytes() == b"new"
    assert not source.exists()


@pytest.mark.medium
def test_disk_moves_no_file_into_a_folder_on_another_filesystem(
    tmp_path: Path, other_filesystem: Path
) -> None:
    source, target = tmp_path / "a.png", other_filesystem / "b.png"
    source.write_bytes(b"x")
    target.mkdir()
    with pytest.raises(IsADirectoryError):
        DISK_FILES.move(source, target)
    assert source.read_bytes() == b"x"
    assert list(target.iterdir()) == []


@pytest.mark.medium
def test_disk_moves_no_folder_to_another_filesystem(
    tmp_path: Path, other_filesystem: Path
) -> None:
    source = tmp_path / "folder"
    source.mkdir()
    with pytest.raises(OSError) as raised:
        DISK_FILES.move(source, other_filesystem / "folder")
    assert raised.value.errno == errno.EXDEV
    assert source.is_dir()


@pytest.mark.medium
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root bypasses folder permissions",
)
def test_disk_leaves_no_copy_when_a_move_is_refused(tmp_path: Path) -> None:
    """Only a move between filesystems copies; the source could not be removed."""
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "a.png").write_bytes(b"x")
    locked.chmod(0o555)
    try:
        with pytest.raises(PermissionError):
            DISK_FILES.move(locked / "a.png", tmp_path / "b.png")
    finally:
        locked.chmod(0o755)
    assert not (tmp_path / "b.png").exists()
