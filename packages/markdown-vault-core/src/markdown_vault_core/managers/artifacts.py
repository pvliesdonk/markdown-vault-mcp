"""Artifact (non-``.md`` attachment) storage (#1235).

A collaborator composed into
:class:`~markdown_vault_core.managers.document.DocumentManager`, following the
#893 precedent set by :class:`~markdown_vault_core.git.bootstrap.RepoBootstrap`
and :class:`~markdown_vault_core.git.push_scheduler.PushScheduler`: it shares
the manager's write lock and write notifier — **the same objects**, never
copies — and introduces no lock of its own. A private lock here would stop
artifact writes serialising against note writes, and would leave
:meth:`Vault.pause_writes` unable to hold artifacts still during a git pull.

Deliberately a plain class, not a Protocol. The seams in
:mod:`markdown_vault_core.interfaces` earned theirs because several consumers
wanted different subsets and a backend swap was a documented need; this has one
implementation and one consumer.

:meth:`unlink` and :meth:`move` return paths and fire nothing. In ``delete``
and ``rename`` the manager fires one callback after the branch closes, for
both notes and artifacts alike; owning that here would either double-fire or
move it outside the lock.
"""

from __future__ import annotations

import base64
import dataclasses
import logging
import mimetypes
from typing import TYPE_CHECKING

from markdown_vault_core._vault_files import DISK_FILES
from markdown_vault_core.exceptions import (
    DocumentExistsError,
    DocumentNotFoundError,
    InvalidRequestError,
    ReadOnlyError,
)
from markdown_vault_core.hashing import compute_etag
from markdown_vault_core.managers._write_kernel import check_if_match, check_target_free
from markdown_vault_core.source_probe import require_vault_root
from markdown_vault_core.types import AttachmentContent, WriteResult
from markdown_vault_core.utils import (
    artifact_suffix,
    effective_attachment_extensions,
    is_allowed_artifact_suffix,
    is_note,
    reject_nul,
    resolve_inside,
)

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from markdown_vault_core._vault_files import FileFacts, VaultFiles
    from markdown_vault_core.git.submodules import SubmoduleGuard
    from markdown_vault_core.managers._write_notifier import WriteNotifier

__all__ = ["ArtifactPolicy", "ArtifactStore"]

logger = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True, slots=True)
class ArtifactPolicy:
    """Construction-time artifact policy, mirroring the manager's own.

    All three are immutable for the manager's lifetime — ``pause_writes``
    suspends writing through the lock, not by flipping ``read_only`` — so the
    store may safely hold its own copies rather than reading back through the
    manager.

    Attributes:
        attachment_extensions: Configured allowlist, or ``None`` for the
            default set.
        read_only: When ``True`` every write is refused.
        write_protect_existing: When ``True`` a blind overwrite of an existing
            file is refused unless the caller proves a prior read.
    """

    attachment_extensions: Sequence[str] | None = None
    read_only: bool = True
    write_protect_existing: bool = False


class ArtifactStore:
    """Validate, read, write, unlink and move non-``.md`` artifacts.

    Args:
        source_dir: Absolute path to the vault root directory.
        write_lock: The manager's shared re-entrant write lock — the same
            object, so artifact and note writes serialise against each other.
        notifier: The manager's shared write notifier.
        policy: Construction-time artifact policy.
        indexed: Whether the keyword index holds notes; with it, a write into
            an empty vault folder is refused (#1791). ``None`` skips the check.
        submodule_guard: Refuses a write into a git submodule or nested
            repository, which would never be committed (#1564, #1949). ``None`` refuses nothing.
        files: The file operations every read and write is made with.
    """

    def __init__(
        self,
        source_dir: Path,
        *,
        write_lock: threading.RLock,
        notifier: WriteNotifier,
        policy: ArtifactPolicy,
        indexed: Callable[[], bool] | None = None,
        submodule_guard: SubmoduleGuard | None = None,
        files: VaultFiles = DISK_FILES,
    ) -> None:
        self._source_dir = source_dir
        self._files = files
        self._submodule_guard = submodule_guard
        self._indexed = indexed
        self._file_write_lock = write_lock
        self._notifier = notifier
        self._policy = policy

    def extensions(self) -> frozenset[str]:
        """Return the effective allowlist of artifact extensions."""
        return effective_attachment_extensions(self._policy.attachment_extensions)

    def _check_writable(self) -> None:
        """Raise when the vault is read-only, or its folder is empty while indexed.

        Raises:
            ReadOnlyError: If the vault was constructed read-only.
            VaultUnavailableError: If the vault folder holds nothing while the
                index holds notes, as when its volume is not mounted (#1791).
        """
        if self._policy.read_only:
            raise ReadOnlyError(
                "Vault is read-only; write operations are not permitted."
            )
        if self._indexed is not None:
            require_vault_root(self._source_dir, indexed=self._indexed())

    def _refuse_submodule(self, abs_path: Path, argument: str, path: str) -> None:
        """Refuse a write into a git submodule or nested repository."""
        if self._submodule_guard is not None:
            self._submodule_guard.refuse(abs_path, argument, path)

    def _check_no_clobber(
        self, abs_path: Path, path: str, if_match: str | None
    ) -> None:
        """Reject a blind overwrite when write protection is enabled.

        Args:
            abs_path: Absolute path of the target file.
            path: Vault-relative path, used in the error.
            if_match: Etag supplied by the caller, or ``None``.

        Raises:
            DocumentExistsError: If write protection is enabled, *if_match* is
                ``None``, and *abs_path* already exists.
        """
        if not self._policy.write_protect_existing or if_match is not None:
            return
        if self._is_file(abs_path):
            # The operator's setting goes in the log, not the model's text (#1639).
            logger.info(
                "write_refused_protected path=%s setting=%s",
                path,
                "MARKDOWN_VAULT_MCP_WRITE_PROTECT_EXISTING",
            )
            raise DocumentExistsError(
                f"{path} exists; overwriting requires proof of read: call "
                "'read', then retry with if_match=<etag>. Do not delete and "
                "recreate: that destroys the file first and proves nothing. "
                "(This vault protects existing files from blind overwrites.)"
            )

    def validate_path(self, path: str) -> Path:
        """Resolve and validate a non-``.md`` artifact path.

        The extension is taken from the caller's spelling, before the
        traversal guard resolves it — a symlink is judged by its name here.

        Args:
            path: Relative artifact path.

        Returns:
            The resolved absolute path.

        Raises:
            InvalidRequestError: If the path escapes the source directory, ends
                with ``.md``, or has an extension not in the allowlist.
        """
        self.check_path(path)
        return resolve_inside(path, self._source_dir)

    def validate_link_target(self, path: str) -> Path:
        """Validate a path as :meth:`validate_path` does, and what it points at.

        For the checks made before a read or a write. A symbolic link is
        judged by its own name and by its target's, so ``link.pdf`` to
        ``target.bin`` is refused where only ``pdf`` is allowed. The reads and
        writes themselves judge the name alone (#1240).

        Args:
            path: Relative artifact path.

        Returns:
            The resolved absolute path.

        Raises:
            InvalidRequestError: If :meth:`validate_path` refuses *path*, or
                it resolves to a file whose extension is not in the allowlist.
        """
        abs_path = self.validate_path(path)
        self._check_extension(path, artifact_suffix(abs_path))
        return abs_path

    def check_path(self, path: str) -> None:
        """Refuse what :meth:`validate_path` refuses from *path*'s spelling alone.

        Args:
            path: Relative artifact path.

        Raises:
            InvalidRequestError: If the path ends with ``.md``, has an
                extension not in the allowlist, or holds a NUL byte.
        """
        if is_note(path):
            raise InvalidRequestError(
                f"Path ends with '.md' — use the note read/write methods "
                f"instead: {path}"
            )
        self._check_extension(path, artifact_suffix(path))
        reject_nul(path)  # refused by validate_path's traversal guard (#1636)

    def _check_extension(self, path: str, suffix: str) -> None:
        """Refuse *path* when *suffix* is not in the allowlist."""
        exts = self.extensions()
        if not is_allowed_artifact_suffix(suffix, exts):
            allowed_str = ", ".join(f".{e}" for e in sorted(exts))
            logger.info(
                "attachment_refused_extension path=%s extension=%s setting=%s",
                path,
                suffix,
                "MARKDOWN_VAULT_MCP_ATTACHMENT_EXTENSIONS",
            )
            raise InvalidRequestError(
                f"Extension '.{suffix}' is not in the attachment allowlist, so "
                f"this server does not serve it. Allowed: {allowed_str}."
            )

    def size(self, path: str) -> int:
        """Return the on-disk byte size of an artifact without reading it.

        Kept separate from :meth:`read` so the MCP layer can enforce its size
        cap by ``stat`` before any bytes are loaded into memory.

        Args:
            path: Relative artifact path.

        Returns:
            The file size in bytes.

        Raises:
            InvalidRequestError: If the path is invalid.
            DocumentNotFoundError: If no regular file is at the path.
            ValueError: If the file system refuses the ``stat`` (#1608).
        """
        return self._facts(path, self.validate_path(path)).size

    def _is_file(self, abs_path: Path) -> bool:
        """Whether a regular file is at *abs_path*.

        Raises:
            OSError: If the file system refuses the check (#1625).
        """
        facts = self._files.facts(abs_path)
        return facts is not None and facts.kind == "file"

    def _facts(self, path: str, abs_path: Path) -> FileFacts:
        """Stat an attachment, telling absence apart from a refused stat (#1625).

        Raises:
            DocumentNotFoundError: If nothing, or no regular file, is there.
            ValueError: If the file system refuses the ``stat``.
        """
        try:
            facts = self._files.facts(abs_path)
        except OSError as exc:
            raise ValueError(
                f"Attachment {path} exists but cannot be read: {exc}"
            ) from exc
        if facts is None or facts.kind != "file":
            raise DocumentNotFoundError.attachment(path)
        return facts

    def read(self, path: str) -> AttachmentContent:
        """Read an artifact's bytes, base64-encoded, with its metadata.

        Args:
            path: Relative artifact path.

        Returns:
            The artifact content and metadata.

        Raises:
            InvalidRequestError: If the path is invalid.
            DocumentNotFoundError: If no regular file is at the path.
            ValueError: If the file system refuses the ``stat`` or the read
                (#1608).
        """
        abs_path = self.validate_path(path)
        facts = self._facts(path, abs_path)
        mime_type, _ = mimetypes.guess_type(path)
        raw = self._read_bytes(path, abs_path)
        return AttachmentContent(
            path=path,
            mime_type=mime_type,
            size_bytes=facts.size,
            content_base64=base64.b64encode(raw).decode("ascii"),
            modified_at=facts.modified_at,
            etag=compute_etag(raw),
        )

    def read_bytes(self, path: str) -> bytes:
        """Read a validated artifact as raw bytes.

        Unlike :meth:`read`, this neither base64-encodes the bytes nor
        computes an etag, for callers that write the bytes out unchanged.

        Args:
            path: Relative artifact path.

        Returns:
            The artifact's bytes.

        Raises:
            InvalidRequestError: If the path is invalid.
            DocumentNotFoundError: If no regular file is at the path.
            ValueError: If the file system refuses the stat or read.
        """
        abs_path = self.validate_path(path)
        self._facts(path, abs_path)
        return self._read_bytes(path, abs_path)

    def _read_bytes(self, path: str, abs_path: Path) -> bytes:
        """Read a validated file, distinguishing disappearance from refusal."""
        try:
            return self._files.read_bytes(abs_path)
        except (FileNotFoundError, NotADirectoryError) as exc:
            # Removed between the stat and the read: absent, as in
            # DocumentManager.read (#745).
            raise DocumentNotFoundError.attachment(path) from exc
        except OSError as exc:
            raise ValueError(
                f"Attachment {path} exists but cannot be read: {exc}"
            ) from exc

    def write(
        self, path: str, content: bytes, if_match: str | None = None
    ) -> WriteResult:
        """Write raw bytes to an artifact path, creating parents as needed.

        Args:
            path: Relative artifact path.
            content: Raw bytes to write.
            if_match: Etag from a previous read, enforced as a precondition.

        Returns:
            The write result, recording whether the file was created.

        Raises:
            SubmodulePathError: If *path* lies inside a git submodule or
                nested repository (#1564, #1949).
            ReadOnlyError: If the vault is read-only.
            ConcurrentModificationError: If *if_match* does not match.
            DocumentExistsError: If write protection refuses a blind overwrite.
            InvalidRequestError: If the path is invalid.
        """
        self._check_writable()
        with self._file_write_lock:
            abs_path = self.validate_path(path)
            self._refuse_submodule(abs_path, "path", path)
            self._check_no_clobber(abs_path, path, if_match)
            check_if_match(abs_path, path, if_match, files=self._files)
            created = not self._is_file(abs_path)
            self._files.make_folders(abs_path.parent)
            self._files.write_atomic(abs_path, content)
            result = WriteResult(path=path, created=created)
            self._notifier.fire(abs_path, "", "write", content)
        return result

    def unlink(self, path: str, if_match: str | None) -> Path:
        """Delete an artifact, returning the path it occupied.

        Fires no callback: the caller reports the delete once, after its own
        note/artifact branch closes.

        Guards read-only and takes the shared lock itself rather than relying
        on the caller to have done so, so the store's policy holds however it
        is reached. The lock is re-entrant, so the nested acquisition when
        ``DocumentManager.delete`` already holds it is free.

        Args:
            path: Relative artifact path.
            if_match: Etag from a previous read, enforced as a precondition.

        Returns:
            The absolute path that was removed.

        Raises:
            SubmodulePathError: If *path* lies inside a git submodule or
                nested repository (#1564, #1949).
            ReadOnlyError: If the vault is read-only.
            DocumentNotFoundError: If the artifact does not exist.
            ConcurrentModificationError: If *if_match* does not match.
            InvalidRequestError: If the path is invalid.
        """
        self._check_writable()
        with self._file_write_lock:
            abs_path = self.validate_path(path)
            self._refuse_submodule(abs_path, "path", path)
            if not self._is_file(abs_path):
                raise DocumentNotFoundError.attachment(path)
            check_if_match(abs_path, path, if_match, files=self._files)
            self._files.remove_file(abs_path)
        return abs_path

    def move(
        self, old_path: str, new_path: str, if_match: str | None
    ) -> tuple[Path, Path]:
        """Move an artifact, returning the old and new absolute paths.

        Fires no callback, and guards read-only and the shared lock, for the
        same reasons as :meth:`unlink`.

        Args:
            old_path: Current relative artifact path.
            new_path: Destination relative artifact path.
            if_match: Etag from a previous read of *old_path*.

        Returns:
            ``(old_abs, new_abs)``.

        Raises:
            SubmodulePathError: If either path lies inside a git submodule
                or nested repository (#1564, #1949).
            ReadOnlyError: If the vault is read-only.
            DocumentNotFoundError: If *old_path* does not exist.
            DocumentExistsError: If *new_path* already exists.
            ConcurrentModificationError: If *if_match* does not match.
            InvalidRequestError: If either path is invalid.
        """
        self._check_writable()
        with self._file_write_lock:
            old_abs = self.validate_path(old_path)
            new_abs = self.validate_path(new_path)
            self._refuse_submodule(old_abs, "old_path", old_path)
            self._refuse_submodule(new_abs, "new_path", new_path)
            if not self._is_file(old_abs):
                raise DocumentNotFoundError.attachment(old_path)
            check_target_free(
                new_abs,
                new_path,
                listing="list_documents(include_attachments=True)",
                files=self._files,
            )
            check_if_match(old_abs, old_path, if_match, files=self._files)
            self._files.make_folders(new_abs.parent)
            self._files.move(old_abs, new_abs)
        return old_abs, new_abs
