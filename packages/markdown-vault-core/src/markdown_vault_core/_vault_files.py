"""The file operations the vault's units make, behind one interface (#2859).

The file tree is the content store today (storage north star, "Content
stores"), and its units have read and written it through :mod:`pathlib`
directly. :class:`VaultFiles` names the operations they make, so a unit can
be handed another implementation through a seam: in tests, the in-memory
double in ``tests/fixtures/vault_files.py``, which passes the same contract
suite as :class:`DiskFiles`. This is the file store's own layer, below the
store model: a database store would not implement it.

Paths are absolute, as the units already compute them. Errors are the
``OSError`` subclasses the operating system raises, so a unit's handling
stays as it is. A refused check is an error, never "absent" (#1625).
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from markdown_vault_core.hashing import compute_file_hash
from markdown_vault_core.utils.fs import ABSENT_ERRNOS, is_directory, is_regular_file

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["DISK_FILES", "DiskFiles", "FileFacts", "VaultFiles"]


@dataclass(frozen=True)
class FileFacts:
    """What one stat of a path found.

    Attributes:
        kind: ``"file"`` for a regular file, ``"folder"`` for a directory,
            ``"other"`` for anything else.
        size: Size in bytes.
        modified_at: When the content last changed, as a Unix timestamp.
    """

    kind: Literal["file", "folder", "other"]
    size: int
    modified_at: float


class VaultFiles(Protocol):
    """The file operations a vault unit makes."""

    def read_bytes(self, path: Path) -> bytes:
        """Return the content of the file at *path*.

        Raises:
            FileNotFoundError: Nothing is at *path*.
            IsADirectoryError: *path* is a folder.
            PermissionError: The read was refused.
        """
        ...

    def content_hash(self, path: Path) -> str:
        """Return the etag of the file at *path*: the SHA-256 of its content.

        An implementation need not hold the whole content in memory, so a
        caller checks a large file with this instead of reading it.

        Raises:
            FileNotFoundError: Nothing is at *path*.
            IsADirectoryError: *path* is a folder.
            PermissionError: The read was refused.
        """
        ...

    def facts(self, path: Path) -> FileFacts | None:
        """Return what is at *path*, or ``None`` when nothing is.

        Raises:
            PermissionError: The check was refused.
        """
        ...

    def write_atomic(self, path: Path, data: bytes) -> None:
        """Replace the file at *path* with *data* in one step, creating it if absent.

        Raises:
            FileNotFoundError: *path*'s folder does not exist.
            IsADirectoryError: *path* is a folder.
            PermissionError: The write was refused.
        """
        ...

    def make_folders(self, path: Path) -> None:
        """Create the folder *path* and any missing parents; an existing one is kept.

        Raises:
            FileExistsError: A file is at *path* or at one of its parents.
            PermissionError: The creation was refused.
        """
        ...

    def remove_file(self, path: Path) -> None:
        """Remove the file at *path*.

        Raises:
            FileNotFoundError: Nothing is at *path*.
            IsADirectoryError: *path* is a folder.
            PermissionError: The removal was refused.
        """
        ...

    def move(self, source: Path, target: Path) -> None:
        """Move the file or folder *source* to *target*, replacing a file there.

        A file also moves to another filesystem, such as a folder mounted
        into the vault; a folder does not.

        Raises:
            FileNotFoundError: *source*, or *target*'s folder, does not exist.
            IsADirectoryError: *source* is a file and *target* a folder.
            OSError: *source* is a folder and *target* is inside it
                (``EINVAL``), or *target* is on another filesystem
                (``EXDEV``).
            PermissionError: The move was refused.
        """
        ...

    def list_folder(self, path: Path) -> list[str]:
        """Return the names in the folder *path*, sorted.

        Raises:
            FileNotFoundError: Nothing is at *path*.
            NotADirectoryError: *path* is a file.
            PermissionError: The listing was refused.
        """
        ...


class DiskFiles:
    """:class:`VaultFiles` on the real filesystem."""

    def read_bytes(self, path: Path) -> bytes:
        """Return the content of the file at *path*; see :class:`VaultFiles`."""
        return path.read_bytes()

    def content_hash(self, path: Path) -> str:
        """Return the file's etag, read in chunks; see :class:`VaultFiles`."""
        return compute_file_hash(path)

    def facts(self, path: Path) -> FileFacts | None:
        """Return what is at *path*, or ``None``; see :class:`VaultFiles`."""
        try:
            found = path.stat()
        except OSError as exc:
            if exc.errno in ABSENT_ERRNOS:
                return None
            raise
        kind: Literal["file", "folder", "other"] = "other"
        if stat.S_ISREG(found.st_mode):
            kind = "file"
        elif stat.S_ISDIR(found.st_mode):
            kind = "folder"
        return FileFacts(kind, found.st_size, found.st_mtime)

    def write_atomic(self, path: Path, data: bytes) -> None:
        """Replace the file at *path* in one step; see :class:`VaultFiles`."""
        # Imported here: the managers package imports the scanner, which
        # reads through this module.
        from markdown_vault_core.managers._write_kernel import atomic_write

        atomic_write(path, data)

    def make_folders(self, path: Path) -> None:
        """Create the folder *path* and its parents; see :class:`VaultFiles`."""
        path.mkdir(parents=True, exist_ok=True)

    def remove_file(self, path: Path) -> None:
        """Remove the file at *path*; see :class:`VaultFiles`."""
        path.unlink()

    def move(self, source: Path, target: Path) -> None:
        """Move *source* to *target*; see :class:`VaultFiles`."""
        try:
            source.replace(target)
        except OSError as exc:
            if exc.errno != errno.EXDEV or not is_regular_file(source):
                raise
            # shutil.move would put the file inside a folder at *target*.
            if is_directory(target):
                raise IsADirectoryError(
                    errno.EISDIR, os.strerror(errno.EISDIR), str(target)
                ) from exc
            shutil.move(source, target)

    def list_folder(self, path: Path) -> list[str]:
        """Return the sorted names in the folder *path*; see :class:`VaultFiles`."""
        return sorted(child.name for child in path.iterdir())


#: The one real implementation; units default to it.
DISK_FILES = DiskFiles()
