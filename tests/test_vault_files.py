"""The disk and in-memory file layers pass one contract (#2859)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp._vault_files import DISK_FILES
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
