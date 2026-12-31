"""Background dispatcher for deferred write callbacks (issue #175).

Extracted from :class:`~markdown_vault_core.vault.Vault` (issue #599)
so the git-commit dispatch concern lives apart from the index-write machinery
in :mod:`markdown_vault_core.indexing`.

A single daemon worker thread drains a FIFO queue, invoking the configured
``on_write`` callback (typically a git commit) off the write path, so write
methods return as soon as the FTS update lands.

Writes fired inside a :class:`~markdown_vault_core._commit_scope.CommitScope`
are buffered by scope token and dispatched together when that scope closes
(#1264), so one group yields one commit rather than one per file.

Buffering happens **only** for a callback that opted into
:data:`~markdown_vault_core.types.ACCEPTS_BATCH_ATTR`. A store, meaning a
callback that is a :class:`~markdown_vault_core.git.interfaces.Versioner`,
declares that and the other opt-ins as members of the protocol, and they are
read from it as declared; any other callable opts in by setting the
attributes, and one without them is taken to have opted into nothing (#1308).
Without that opt-in there
is nothing to group into, so holding the writes back would cost the delay and
the retained state and buy nothing: such a callback is fired per write, as it
arrives, exactly as before. A write with no owning scope — a background or
startup write — takes the same immediate path.

One group normally yields one commit, with one documented exception: a
:class:`_DrainMarker` reached mid-group flushes what is buffered so far, so a
group straddling a pull can land as two accurate commits rather than one.
"""

from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, NamedTuple, cast

from markdown_vault_core._commit_scope import (
    bound_commit_scope,
    bound_folder_move,
    current_commit_scope,
    current_folder_move,
    is_auxiliary_commit_write,
)
from markdown_vault_core._identity import current_principal, same_author
from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.git.interfaces import Versioner
from markdown_vault_core.types import (
    ACCEPTS_BATCH_ATTR,
    ACCEPTS_OLD_PATH_ATTR,
    ACCEPTS_PRIMARY_PATHS_ATTR,
    ACCEPTS_PRINCIPAL_ATTR,
    ACCEPTS_WRITTEN_BYTES_ATTR,
)

if TYPE_CHECKING:
    from contextlib import AbstractContextManager
    from pathlib import Path
    from typing import Any

    from markdown_vault_core._commit_scope import CommitScope
    from markdown_vault_core._identity import Principal
    from markdown_vault_core.types import (
        PrimaryAwareBatchWriteCallback,
        PrincipalAwareWriteCallback,
        WriteBatchItem,
        WriteCallback,
        WriteOperation,
    )

logger = logging.getLogger(__name__)

#: The most written bytes the dispatcher holds for a callback that opted into
#: :data:`~markdown_vault_core.types.ACCEPTS_WRITTEN_BYTES_ATTR`, across every
#: write that is queued or buffered. A write that would pass it travels with
#: no bytes, so one group rewriting a whole vault, or a queue waiting on a
#: slow commit, cannot hold the vault's content in memory.
_HELD_BYTES_LIMIT = 64 * 1024 * 1024


class _QueuedWrite(NamedTuple):
    """One fired write, as it waits in the queue.

    Attributes:
        abs_path: Absolute path of the written file.
        content: The text the write reported.
        operation: The kind of write.
        old_path: For a rename, the absolute path the file moved from.
        principal: Who made the write, as bound when it was fired.
        scope: The group the write belongs to, or ``None``.
        folder_move: The roots of the folder move that fired it, or ``None``.
        auxiliary: Whether the write is secondary maintenance.
        written_bytes: The bytes the write stored, when they are held.
    """

    abs_path: Path
    content: str
    operation: WriteOperation
    old_path: Path | None
    principal: Principal | None
    scope: CommitScope | None
    folder_move: tuple[Path, Path] | None
    auxiliary: bool
    written_bytes: bytes | None


@dataclass(slots=True)
class _Group:
    """The writes buffered for one open scope.

    Attributes:
        label: What the caller called the group.
        items: The writes, in the order they were fired.
        written: Each item's written bytes, in the items' order.
        primary_paths: The paths written outside secondary maintenance.
        folder_moves: The folder move behind each write made outside secondary
            maintenance, with ``None`` standing for a write of its own.
    """

    label: str
    items: list[WriteBatchItem] = field(default_factory=list)
    written: list[bytes | None] = field(default_factory=list)
    primary_paths: set[Path] = field(default_factory=set)
    folder_moves: set[tuple[Path, Path] | None] = field(default_factory=set)

    def add(self, write: _QueuedWrite) -> None:
        """Buffer one write.

        The text is deliberately dropped: nothing on the batch path reads it,
        so retaining it would hold every written file's text for as long as
        the group is open. The bytes the write stored are kept beside the
        items, for a callback that asked.
        """
        self.items.append(
            (write.abs_path, write.operation, write.old_path, write.principal)
        )
        self.written.append(write.written_bytes)
        if not write.auxiliary:
            self.primary_paths.add(write.abs_path)
            self.folder_moves.add(write.folder_move)

    def sole_folder_move(self) -> tuple[Path, Path] | None:
        """Return the folder move that is all this group did, if it is one."""
        return next(iter(self.folder_moves)) if len(self.folder_moves) == 1 else None


class _DrainMarker:
    """Queue sentinel meaning 'all items enqueued before me are processed'.

    Unlike the ``None`` close-sentinel, the worker does NOT exit on this: it
    sets ``event`` and continues. FIFO ordering guarantees every real item
    enqueued before the marker has been processed when the worker reaches it.

    Reaching this marker also flushes every still-open commit scope. A scope
    normally closes when its block ends, but ``drain`` runs before a git
    pull specifically so queued commits land before the merge touches the
    working tree — leaving a buffered group uncommitted would let the pull
    merge over writes that are on disk but not yet in a commit.
    """

    __slots__ = ("event",)

    def __init__(self) -> None:
        self.event = threading.Event()


class _ScopeEnd:
    """Queue sentinel closing one commit scope, flushing its buffered writes.

    Enqueued when the block of :meth:`WriteCallbackDispatcher.group` ends. FIFO
    ordering guarantees every write that block fired precedes this marker, so
    no wait or handshake is needed.
    """

    __slots__ = ("token",)

    def __init__(self, token: int) -> None:
        self.token = token


class WriteCallbackDispatcher:
    """Run write callbacks on a single background thread, in FIFO order.

    The worker starts lazily on the first :meth:`fire` (only when a callback
    is configured) and is joined by :meth:`close`. A ``None`` callback makes
    :meth:`fire` a no-op. A callback that raises is logged and skipped; the
    worker keeps processing subsequent items.
    """

    def __init__(self, on_write: WriteCallback | None) -> None:
        """Store the callback; the worker is started lazily by :meth:`fire`.

        Args:
            on_write: Invoked as ``on_write(abs_path, content, operation)`` for
                each fired write, or ``None`` to disable dispatch entirely.
                A callback that sets the
                :data:`~markdown_vault_core.types.ACCEPTS_OLD_PATH_ATTR`
                attribute to ``True`` also receives ``old_path=`` on
                ``rename`` dispatches (#894).
        """
        self._on_write = on_write
        # A store declares its opt-ins and its batch entry point on the
        # protocol (#1308); kept apart so both are used as declared.
        self._store: Versioner | None = (
            on_write if isinstance(on_write, Versioner) else None
        )
        # Read the opt-ins once, here, rather than per dispatch: the callback
        # is fixed for the dispatcher's lifetime, and the worker loop is on
        # the write path.
        store = self._store
        if store is not None:
            self._accepts_old_path = bool(store.accepts_old_path)
            self._accepts_principal = bool(store.accepts_principal)
            self._accepts_batch = bool(store.accepts_batch)
            self._accepts_primary_paths = bool(store.accepts_primary_paths)
            self._accepts_written_bytes = bool(store.accepts_written_bytes)
        else:
            self._probe_opt_ins(on_write)
        # Written bytes now queued or buffered; guarded by ``_worker_lock``.
        self._held_bytes = 0
        self._queue: queue.Queue[_QueuedWrite | _DrainMarker | _ScopeEnd | None] = (
            queue.Queue()
        )
        # Buffered writes per open scope token, drained by _ScopeEnd (or by a
        # _DrainMarker, which must not report success over uncommitted work).
        self._open_scopes: dict[int, _Group] = {}
        self._worker: threading.Thread | None = None
        # Guards every read/write of ``_worker`` and ``_closed`` AND the
        # ``_queue.put`` of a real item, so ``fire`` is atomic with respect to
        # ``close``: an item is enqueued only while not closed, and never after
        # ``close`` has queued the sentinel.
        self._worker_lock = threading.Lock()
        self._closed = False

    def _probe_opt_ins(self, on_write: WriteCallback | None) -> None:
        """Read the opt-ins of a callback that is not a store.

        Each is an attribute the callable may set; one it does not set is an
        opt-in it did not take.

        Args:
            on_write: The plain callback, or ``None``.
        """
        self._accepts_old_path = bool(getattr(on_write, ACCEPTS_OLD_PATH_ATTR, False))
        self._accepts_principal = bool(getattr(on_write, ACCEPTS_PRINCIPAL_ATTR, False))
        # A callback that cannot take a batch still gets every write, one call
        # at a time — grouping is an optimisation the callback opts into, never
        # a contract change third-party callbacks must absorb.
        self._accepts_batch = bool(getattr(on_write, ACCEPTS_BATCH_ATTR, False))
        self._accepts_primary_paths = bool(
            getattr(on_write, ACCEPTS_PRIMARY_PATHS_ATTR, False)
        )
        # Bytes are kept only for a callback that asked for them (#2726).
        self._accepts_written_bytes = bool(
            getattr(on_write, ACCEPTS_WRITTEN_BYTES_ATTR, False)
        )

    def fire(
        self,
        abs_path: Path,
        content: str,
        operation: WriteOperation,
        old_path: Path | None = None,
        written_bytes: bytes | None = None,
    ) -> None:
        """Queue a callback invocation, starting the worker if needed.

        No-op when no callback is configured. After :meth:`close`, this is a
        logged no-op — it does not resurrect a worker or enqueue an item that
        would never be drained.

        Args:
            abs_path: Absolute path of the written file.
            content: File content at write time (empty for deletes).
            operation: The kind of write that occurred.
            old_path: For ``rename``, the absolute path the file moved *from*,
                so the callback can scope its staging to the two paths the
                rename actually touched (#894). Forwarded only to a callback
                that opted in via
                :data:`~markdown_vault_core.types.ACCEPTS_OLD_PATH_ATTR`;
                ignored otherwise, and unused for every other operation.
            written_bytes: The bytes the write stored, or ``None`` when it
                carries none. Kept, and forwarded, only for a callback that
                opted in via
                :data:`~markdown_vault_core.types.ACCEPTS_WRITTEN_BYTES_ATTR`,
                and only while the dispatcher holds less than its limit.

        The currently bound :class:`~markdown_vault_core._identity.Principal`
        is snapshotted **here**, not on the worker: ``fire`` runs on the
        request's ``to_thread`` worker (whose copied context carries the
        contextvar), while the dispatcher's own thread has no request context
        at all — reading identity there is exactly the silent-fallback bug of
        #1218. The snapshot is forwarded only to a callback that opted in via
        :data:`~markdown_vault_core.types.ACCEPTS_PRINCIPAL_ATTR`. Secondary-write
        provenance is snapshotted here for the same reason; it changes only
        the subject hint sent to a callback that opts into primary paths.
        """
        if self._on_write is None:
            return
        principal = current_principal()
        with self._worker_lock:
            if self._closed:
                logger.warning(
                    "write_callback_fired_after_close path=%s operation=%s",
                    abs_path,
                    operation,
                )
                return
            # Snapshotted here for the same reason as the principal above:
            # ``fire`` runs on the thread that writes, whose context carries the
            # variable, while the dispatcher's own thread has none of it.
            # Reading the scope on the worker would always see None and silently
            # reinstate per-file commits. Under the lock, so that a scope read
            # as open has its end marker queued behind this write.
            #
            # Gated on the opt-in: a callback that cannot consume a batch must
            # not pay for one. Attaching the scope unconditionally would buffer
            # its writes for the length of the group and then replay them one
            # by one — the delay and the retained state of grouping, with none
            # of it.
            scope = current_commit_scope(self) if self._accepts_batch else None
            self._ensure_worker_locked()
            # Enqueue under the lock so close() cannot slip the sentinel in
            # ahead of this item (which would leave it permanently undrained).
            self._queue.put(
                _QueuedWrite(
                    abs_path,
                    content,
                    operation,
                    old_path,
                    principal,
                    scope,
                    current_folder_move(),
                    is_auxiliary_commit_write(),
                    self._hold_locked(abs_path, written_bytes),
                )
            )

    def _hold_locked(self, abs_path: Path, written_bytes: bytes | None) -> bytes | None:
        """Return the bytes to keep for one write, counting them as held.

        Caller MUST hold ``_worker_lock``.

        Args:
            abs_path: Absolute path of the written file, for the log line.
            written_bytes: The bytes the write stored, or ``None``.

        Returns:
            *written_bytes*, or ``None`` when the write carries none, the
            callback did not ask for them, or keeping them would pass
            :data:`_HELD_BYTES_LIMIT`.
        """
        if written_bytes is None or not self._accepts_written_bytes:
            return None
        size = len(written_bytes)
        if self._held_bytes + size > _HELD_BYTES_LIMIT:
            logger.debug(
                "write_callback_bytes_not_held path=%s size=%d held=%d",
                abs_path,
                size,
                self._held_bytes,
            )
            return None
        self._held_bytes += size
        return written_bytes

    def _release(self, written: list[bytes | None]) -> None:
        """Stop counting *written* as held, once its callback has returned."""
        size = sum(len(data) for data in written if data is not None)
        if size:
            with self._worker_lock:
                self._held_bytes -= size

    def group(self, label: str) -> AbstractContextManager[None]:
        """Return a context manager that groups the writes fired inside it.

        See :meth:`~markdown_vault_core.vault.Vault.group_writes` for the
        contract. The label is checked here rather than on entry, so a refused
        one never leaves a half-entered block.

        Args:
            label: What the caller calls the group.

        Raises:
            InvalidRequestError: If *label* is blank or longer than one line.
        """
        if label.splitlines() != [label] or not label.strip():
            raise InvalidRequestError(
                f"label {label!r} must be one line that is not blank."
            )
        return bound_commit_scope(label, owner=self, close=self._end_scope)

    def _end_scope(self, scope: CommitScope) -> None:
        """Close *scope*, committing everything fired under it as one group.

        A no-op when no callback is configured, when the callback did not opt
        into :data:`~markdown_vault_core.types.ACCEPTS_BATCH_ATTR`, after
        :meth:`close`, or when the worker was never started — in each case
        nothing was buffered under this scope, so there is nothing to flush.
        Never blocks: the marker is enqueued and the worker flushes it in FIFO
        order, behind every write the scope fired.

        Args:
            scope: The scope to close.
        """
        if self._on_write is None or not self._accepts_batch:
            return
        with self._worker_lock:
            scope.closed = True
            if self._closed or self._worker is None:
                return
            self._queue.put(_ScopeEnd(scope.token))

    def _flush_scope(self, token: int) -> None:
        """Dispatch one buffered scope's writes, then forget it.

        Silent when the token has no buffer: a group that wrote nothing still
        closes its scope, and a drain may already have flushed it.
        """
        group = self._open_scopes.pop(token, None)
        on_write = self._on_write
        if group is None or on_write is None:
            return
        # Each opt-in adds its own keyword; a callback with neither gets the
        # two-argument call.
        extra: dict[str, Any] = {}
        if self._accepts_primary_paths:
            extra["primary_paths"] = frozenset(group.primary_paths)
        if self._accepts_written_bytes:
            extra["written_bytes"] = tuple(group.written)
        try:
            # Only a callback that opted in is ever buffered (see ``fire``),
            # so reaching here means ``on_write_batch`` exists.
            with bound_folder_move(group.sole_folder_move()):
                store = self._store
                if store is not None:
                    store.on_write_batch(group.items, group.label, **extra)
                else:
                    batch = cast("PrimaryAwareBatchWriteCallback", on_write)
                    batch.on_write_batch(group.items, group.label, **extra)
        except Exception:
            logger.error(
                "write_callback_batch_failed label=%s count=%s",
                group.label,
                len(group.items),
                exc_info=True,
            )
        finally:
            self._release(group.written)

    def _buffer(self, scope: CommitScope, write: _QueuedWrite) -> None:
        """Keep one write until its scope ends.

        A recorded change has one author, so a write by another author than
        the one before it first flushes what the scope holds. A callback can
        therefore take the author of a batch from any of its items.

        Args:
            scope: The open scope the write belongs to.
            write: The write to keep.
        """
        group = self._open_scopes.get(scope.token)
        if group is not None and not same_author(group.items[-1][3], write.principal):
            self._flush_scope(scope.token)
        self._open_scopes.setdefault(scope.token, _Group(scope.label)).add(write)

    def _flush_all_scopes(self) -> None:
        """Flush every open scope, newest last.

        Called when a drain marker is reached: ``drain`` is what a git pull
        waits on before merging, so returning with writes still buffered would
        let the merge run over changes no commit contains.
        """
        for token in list(self._open_scopes):
            self._flush_scope(token)

    def _dispatch_one(self, write: _QueuedWrite) -> None:
        """Invoke the callback for a single write with its opted-in keywords."""
        on_write = self._on_write
        if on_write is None:
            return
        abs_path, content, operation, old_path, principal = write[:5]
        try:
            # Build the opted-in keywords flat so every combination of them
            # stays one call site.
            extra: dict[str, Any] = {}
            if old_path is not None and self._accepts_old_path:
                extra["old_path"] = old_path
            if principal is not None and self._accepts_principal:
                extra["principal"] = principal
            if write.written_bytes is not None:
                # Held only for a callback that opted in (see ``fire``).
                extra["written_bytes"] = write.written_bytes
            store = self._store
            if extra and store is not None:
                store(abs_path, content, operation, **extra)
            elif extra:
                aware = cast("PrincipalAwareWriteCallback", on_write)
                aware(abs_path, content, operation, **extra)
            else:
                on_write(abs_path, content, operation)
        except Exception:
            logger.error(
                "write_callback_failed path=%s operation=%s",
                abs_path,
                operation,
                exc_info=True,
            )
        finally:
            self._release([write.written_bytes])

    def _ensure_worker_locked(self) -> None:
        """Start the background worker if it is not running.

        Caller MUST hold ``_worker_lock``.
        """
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(
            target=self._run, daemon=True, name="write-callback"
        )
        self._worker.start()

    def _run(self) -> None:
        """Worker loop: drain the queue until the sentinel is dequeued."""
        # The worker is started only by ``fire`` (via ``_ensure_worker_locked``),
        # and ``fire`` runs only when ``_on_write`` is not None. ``_on_write`` is
        # set once in ``__init__`` and never reassigned, so it is non-None here.
        on_write = self._on_write
        assert on_write is not None
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    # Closing: flush what is buffered rather than discarding
                    # writes that are already on disk.
                    self._flush_all_scopes()
                    break
                if isinstance(item, _DrainMarker):
                    self._flush_all_scopes()
                    item.event.set()
                    continue
                if isinstance(item, _ScopeEnd):
                    self._flush_scope(item.token)
                    continue
                scope = item.scope
                if scope is None:
                    # In no group — a background or startup write.
                    # Commits on its own, exactly as before.
                    self._dispatch_one(item)
                    continue
                self._buffer(scope, item)
        except BaseException:
            # A BaseException (SystemExit/KeyboardInterrupt/MemoryError) kills the
            # worker thread. Log it so drain()/close() are not the only signal —
            # otherwise the death is silent and a later drain() can only report a
            # generic timeout (or, worse, return success against a dead worker).
            logger.error("write_callback_worker_died", exc_info=True)
            raise

    def drain(self, timeout: float = 30.0, *, purpose: str = "pull") -> bool:
        """Block until all currently-queued callbacks have been processed.

        Unlike :meth:`close`, the dispatcher stays open: the worker keeps
        running and :meth:`fire` continues to work afterward. Used before a git
        pull so every already-queued commit lands before the merge touches the
        working tree, and before a history read so it sees the revisions of
        writes that already returned (#2824).

        Returns:
            ``True`` when there was nothing to drain (no callback configured,
            already closed, or the worker was never started) or the queue
            drained within ``timeout``. ``False`` when the drain did not finish
            in time, or the worker thread has died — the caller should treat a
            ``False`` as "pending commits may not have landed" and decide
            accordingly (e.g. warn and proceed). Never blocks beyond ``timeout``.

        Args:
            timeout: Seconds to wait for the queued items to drain.
            purpose: What the drain clears the way for, named in the timeout
                warning's ``before`` field: ``"pull"`` before a git pull, or
                ``"history_read"`` before a history read (#2824).
        """
        if self._on_write is None:
            return True
        with self._worker_lock:
            if self._closed:
                return True
            worker = self._worker
            if worker is None:
                return True  # never started -> nothing was ever queued
            if not worker.is_alive():
                # Worker exits only via the None sentinel (close, which sets
                # _closed -- handled above) or a BaseException death (logged in
                # _run). Reaching here means it died; do NOT report success.
                # It typically died on an in-flight commit that was already
                # dequeued (so NOT counted by qsize()), so the stranded backlog
                # is the queued items plus that one: qsize() + 1. (If it instead
                # died while idle this over-reports by one -- acceptable for an
                # alert; do NOT "simplify" it back to qsize(), which undercounts
                # the common case.)
                logger.error(
                    "write_callback_drain_dead_worker "
                    "pending_approx=%d outcome=will_not_commit",
                    self._queue.qsize() + 1,
                )
                return False
            marker = _DrainMarker()
            # Enqueue under the lock, mirroring fire(), so close() cannot slip
            # its sentinel ahead of this marker.
            self._queue.put(marker)
        if marker.event.wait(timeout):
            return True
        # On timeout the worker is blocked on an in-flight item (else it would
        # have reached the marker), so qsize() counts the queued real items plus
        # our still-queued marker but NOT that in-flight commit. The marker (+1)
        # and the uncounted in-flight commit (-1) cancel, so qsize() equals the
        # number of commits genuinely at risk -- same accounting as close().
        # Do NOT "correct" this to qsize()-1.
        logger.warning(
            "write_callback_drain_timeout "
            "timeout_s=%s pending=%d outcome=not_committed before=%s",
            timeout,
            self._queue.qsize(),
            purpose,
        )
        return False

    def close(self, timeout: float = 30.0) -> None:
        """Drain pending callbacks and join the worker (bounded by ``timeout``).

        Safe to call when the worker was never started, and idempotent: a second
        call returns immediately. After ``close`` returns, :meth:`fire` is a
        logged no-op. Logs a warning (with the number of still-queued commits) if
        the worker does not finish in time.

        Args:
            timeout: Seconds to wait for the worker to drain and exit.
        """
        with self._worker_lock:
            if self._closed:
                return
            self._closed = True
            worker = self._worker
        if worker is not None and worker.is_alive():
            self._queue.put(None)  # sentinel
            worker.join(timeout=timeout)
            if worker.is_alive():
                # qsize() counts the still-queued real items plus the sentinel,
                # but excludes the one item the hung worker already dequeued and
                # is blocked on. Those two offsets cancel, so qsize() equals the
                # number of commits genuinely at risk. Do NOT "fix" this to
                # qsize()-1 — that would undercount by one.
                logger.warning(
                    "write_callback_close_timeout "
                    "timeout_s=%s pending=%d outcome=may_be_lost",
                    timeout,
                    self._queue.qsize(),
                )


# ``fire`` takes ``old_path`` itself, so the probe works one seam further in:
# DocumentManager is handed this bound method and asks the same question of it
# that this dispatcher asks of the callback underneath (#894).  Set on the
# function rather than the instance because a bound method proxies attribute
# lookup to its underlying function.
setattr(WriteCallbackDispatcher.fire, ACCEPTS_OLD_PATH_ATTR, True)
# The same probe, for the bytes a write stored (#2726).
setattr(WriteCallbackDispatcher.fire, ACCEPTS_WRITTEN_BYTES_ATTR, True)
