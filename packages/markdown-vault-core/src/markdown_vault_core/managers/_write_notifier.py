"""Single owner of write-callback dispatch shape (#1235).

``DocumentManager`` and :class:`~markdown_vault_core.managers.artifacts.ArtifactStore`
both report completed writes to the same callback, and both must dispatch it
identically — including the ``old_path`` opt-in probe (#894), which is easy to
get subtly wrong twice. This holds that logic once; the two share one instance
by reference, never a copy.

A mutator also hands over the bytes it stored (#2726), so whatever records
the write need not read the file again. They are the bytes the mutator wrote,
not a reading of the file, and reach only a callback that asked for them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, cast

from markdown_vault_core.types import (
    ACCEPTS_OLD_PATH_ATTR,
    ACCEPTS_WRITTEN_BYTES_ATTR,
)

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_core.types import WriteCallback, WriteOperation

__all__ = ["OnWriteCallback", "WriteNotifier"]


class OnWriteCallback(Protocol):
    """The write-callback shape the managers dispatch to.

    Widens :data:`~markdown_vault_core.types.WriteCallback` with the optional
    ``old_path`` keyword the rename sites pass (#894) and the optional
    ``written_bytes`` keyword carrying what a write stored (#2726).  The
    dispatcher this is wired to — :meth:`WriteCallbackDispatcher.fire` —
    accepts both unconditionally and forwards each only to callbacks that
    opted in, so a three-argument ``on_write`` remains valid at the ``Vault``
    boundary.
    """

    def __call__(
        self,
        path: Path,
        content: str,
        operation: WriteOperation,
        /,
        old_path: Path | None = None,
        written_bytes: bytes | None = None,
    ) -> None:
        """Record one completed write."""
        ...


class WriteNotifier:
    """Dispatches completed writes to the configured callback.

    Args:
        on_write: The vault's write callback, or ``None`` for a vault with no
            versioning backend (dispatch then becomes a no-op).
    """

    def __init__(self, on_write: OnWriteCallback | WriteCallback | None) -> None:
        self._callback: OnWriteCallback | WriteCallback = on_write or (
            lambda *_a, **_kw: None
        )
        #: Probed once at construction: whether the callback opted into
        #: ``old_path`` (#894).  A callback that did not keeps the historical
        #: three-argument call.
        self._takes_old_path = bool(getattr(on_write, ACCEPTS_OLD_PATH_ATTR, False))
        #: Probed the same way: whether the callback takes the bytes a write
        #: stored (#2726).
        self._takes_written_bytes = bool(
            getattr(on_write, ACCEPTS_WRITTEN_BYTES_ATTR, False)
        )

    def fire(
        self,
        abs_path: Path,
        content: str,
        operation: WriteOperation,
        written_bytes: bytes | None = None,
    ) -> None:
        """Report one completed write.

        Args:
            abs_path: Absolute path that was written.
            content: The content written (``""`` where the callback does not
                need it, as for artifacts and deletes).
            operation: Which kind of write completed.
            written_bytes: The bytes the write stored, exactly; ``None`` for
                a write that stored none, as a delete.
        """
        self._dispatch((abs_path, content, operation), None, written_bytes)

    def fire_rename(
        self,
        new_abs: Path,
        content: str,
        old_abs: Path,
        written_bytes: bytes | None = None,
    ) -> None:
        """Report a rename, passing both sides when the callback accepts them.

        Args:
            new_abs: Absolute path the file now lives at.
            content: File content at the new path (``""`` for artifacts).
            old_abs: Absolute path the file moved from, so a callback that
                opted in can scope its git staging to the two paths the rename
                touched instead of staging the whole repository (#894).
            written_bytes: The bytes the file holds now, when the move also
                rewrote it. A move that left its bytes as they were passes
                ``None``, which says no more than that none are carried.
        """
        self._dispatch((new_abs, content, "rename"), old_abs, written_bytes)

    def _dispatch(
        self,
        write: tuple[Path, str, WriteOperation],
        old_path: Path | None,
        written_bytes: bytes | None,
    ) -> None:
        """Call the callback with the keywords it opted into.

        A callback that opted into none keeps the historical three-argument
        call.
        """
        extra: dict[str, Any] = {}
        if old_path is not None and self._takes_old_path:
            extra["old_path"] = old_path
        if written_bytes is not None and self._takes_written_bytes:
            extra["written_bytes"] = written_bytes
        if extra:
            cast("OnWriteCallback", self._callback)(*write, **extra)
        else:
            self._callback(*write)
