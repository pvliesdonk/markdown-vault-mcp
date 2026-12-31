"""The shared in-memory double for the vault's file operations (#2859).

:class:`MemoryFiles` implements
:class:`~markdown_vault_core._vault_files.VaultFiles` over dicts, so a small
test hands it to a unit through the unit's seam instead of writing under
``tmp_path``. It passes ``tests/fixtures/vault_files_contract.py``, the suite
:class:`~markdown_vault_core._vault_files.DiskFiles` passes on a real
folder, so a unit sees the same answers and errors from both.

Paths are absolute, under a root that exists from the start. A test makes a
folder unreadable with :meth:`MemoryFiles.refuse`, as mode ``000`` does on
disk. ``after_read`` runs once after each successful read, so a test can
change the files between a read and the call that follows it, as another
writer would. Modification times come from a counter, not the clock: each
write is later than the last.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from markdown_vault_core._vault_files import FileFacts
from markdown_vault_core.hashing import compute_etag

if TYPE_CHECKING:
    from collections.abc import Callable


def _error(code: int, path: PurePosixPath) -> OSError:
    """Return the ``OSError`` subclass the operating system raises for *code*.

    Args:
        code: The ``errno`` value.
        path: The path the operation was given.

    Returns:
        The exception, carrying *code*, its message and *path*.
    """
    return OSError(code, os.strerror(code), str(path))


class MemoryFiles:
    """The vault's file operations, held in memory.

    Args:
        root: The folder that exists from the start, with its parents.
    """

    def __init__(self, root: Path = Path("/vault")) -> None:
        self.root = root
        self._files: dict[PurePosixPath, bytes] = {}
        self._times: dict[PurePosixPath, float] = {}
        self._folders: set[PurePosixPath] = {PurePosixPath("/")}
        self._refused: set[PurePosixPath] = set()
        self._clock = 0.0
        self.after_read: Callable[[Path], None] | None = None
        self.make_folders(root)

    # -- test controls -------------------------------------------------

    def refuse(self, folder: Path) -> None:
        """Make *folder* unreadable, as mode ``000`` does on disk.

        The folder itself can still be checked, but listing it, or any
        operation on a path below it, is refused.

        Args:
            folder: An existing folder.
        """
        self._refused.add(PurePosixPath(folder))

    def add(self, path: Path, data: bytes | str) -> None:
        """Put a file at *path*, creating its folders: test setup in one call.

        Args:
            path: Where the file goes.
            data: Its content; text is stored UTF-8.
        """
        self.make_folders(path.parent)
        self.write_atomic(path, data.encode() if isinstance(data, str) else data)

    # -- VaultFiles ----------------------------------------------------

    def read_bytes(self, path: Path) -> bytes:
        """Return the content of the file at *path*; see ``VaultFiles``."""
        key = self._checked(path)
        if key in self._folders:
            raise _error(errno.EISDIR, key)
        if key not in self._files:
            raise _error(errno.ENOENT, key)
        data = self._files[key]
        if self.after_read is not None:
            self.after_read(path)
        return data

    def content_hash(self, path: Path) -> str:
        """Return the etag of the file at *path*; see ``VaultFiles``."""
        return compute_etag(self.read_bytes(path))

    def facts(self, path: Path) -> FileFacts | None:
        """Return what is at *path*, or ``None``; see ``VaultFiles``."""
        key = self._checked(path)
        if key in self._folders:
            return FileFacts("folder", 0, self._times.get(key, 0.0))
        if key in self._files:
            return FileFacts("file", len(self._files[key]), self._times[key])
        return None

    def write_atomic(self, path: Path, data: bytes) -> None:
        """Replace the file at *path*; see ``VaultFiles``."""
        key = self._checked(path)
        self._require_folder(key.parent)
        if key in self._folders:
            raise _error(errno.EISDIR, key)
        self._files[key] = bytes(data)
        self._touch(key)

    def make_folders(self, path: Path) -> None:
        """Create the folder *path* and its parents; see ``VaultFiles``."""
        key = self._checked(path)
        for folder in [*reversed(key.parents), key]:
            if folder in self._files:
                raise _error(errno.EEXIST, folder)
            if folder not in self._folders:
                self._folders.add(folder)
                self._touch(folder)

    def remove_file(self, path: Path) -> None:
        """Remove the file at *path*; see ``VaultFiles``."""
        key = self._checked(path)
        if key in self._folders:
            raise _error(errno.EISDIR, key)
        if key not in self._files:
            raise _error(errno.ENOENT, key)
        del self._files[key]
        del self._times[key]

    def move(self, source: Path, target: Path) -> None:
        """Move *source* to *target*; see ``VaultFiles``."""
        src, dst = self._checked(source), self._checked(target)
        self._require_folder(dst.parent)
        if src in self._files:
            if dst in self._folders:
                raise _error(errno.EISDIR, dst)
            self._files[dst] = self._files.pop(src)
            self._times[dst] = self._times.pop(src)
            return
        if src not in self._folders:
            raise _error(errno.ENOENT, src)
        if dst != src and dst.is_relative_to(src):
            raise _error(errno.EINVAL, dst)
        if dst in self._files:
            raise _error(errno.ENOTDIR, dst)
        if dst in self._folders and self._children(dst):
            raise _error(errno.ENOTEMPTY, dst)
        self._move_folder(src, dst)

    def list_folder(self, path: Path) -> list[str]:
        """Return the sorted names in the folder *path*; see ``VaultFiles``."""
        key = self._checked(path)
        if key in self._files:
            raise _error(errno.ENOTDIR, key)
        if key not in self._folders:
            raise _error(errno.ENOENT, key)
        if key in self._refused:
            raise _error(errno.EACCES, key)
        return sorted(child.name for child in self._children(key))

    # -- internals -----------------------------------------------------

    def _checked(self, path: Path) -> PurePosixPath:
        """Return *path*'s key, refusing it when a folder above it is refused."""
        key = PurePosixPath(path)
        if not key.is_absolute():
            msg = f"MemoryFiles takes absolute paths, got {path!r}"
            raise ValueError(msg)
        if any(refused in key.parents for refused in self._refused):
            raise _error(errno.EACCES, key)
        return key

    def _require_folder(self, key: PurePosixPath) -> None:
        """Raise as the operating system does when *key* is not an existing folder."""
        if key in self._files:
            raise _error(errno.ENOTDIR, key)
        if key not in self._folders:
            raise _error(errno.ENOENT, key)

    def _children(self, folder: PurePosixPath) -> list[PurePosixPath]:
        """Return the files and folders directly in *folder*."""
        return [
            entry
            for entry in (*self._files, *self._folders)
            if entry != folder and entry.parent == folder
        ]

    def _move_folder(self, src: PurePosixPath, dst: PurePosixPath) -> None:
        """Move the folder *src*, and everything below it, to *dst*."""

        def moved(entry: PurePosixPath) -> PurePosixPath:
            return dst / entry.relative_to(src)

        below = [e for e in self._files if e.is_relative_to(src)]
        for entry in below:
            self._files[moved(entry)] = self._files.pop(entry)
            self._times[moved(entry)] = self._times.pop(entry)
        folders = [f for f in self._folders if f.is_relative_to(src)]
        for folder in folders:
            self._folders.discard(folder)
            self._folders.add(moved(folder))
            if folder in self._times:
                self._times[moved(folder)] = self._times.pop(folder)

    def _touch(self, key: PurePosixPath) -> None:
        """Give *key* a modification time later than every earlier one."""
        self._clock += 1.0
        self._times[key] = self._clock
