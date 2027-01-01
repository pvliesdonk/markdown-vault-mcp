"""Narrow protocols for the versioned-filestore seam (#1229).

``GitWriteStrategy`` carries several concerns that its consumers want in
different combinations: **history** (log/diff), **revision reads** (a note's
content at a commit), **syncing** (pull/push), and **versioning** (the
per-write commit).  ``GitQueryManager`` reads history and
nothing else; the webhook pulls and nothing else; the write path commits and
syncs.  These protocols make that split explicit so each consumer depends on
the surface it actually uses.

Deliberately **one implementation object, several interfaces** — not several
objects.  ``GitWriteStrategy`` composes ``RepoBootstrap`` and ``PushScheduler``
over a single shared :class:`threading.Lock`, and a commit must not run while
a pull holds it.  Splitting the object would break that; splitting the *type*
costs nothing.

The module imports nothing at runtime beyond ``typing``, which keeps the
``git`` package free of a ``fastmcp`` dependency (asserted by a guard test) and
lets any consumer depend on the seam without pulling in the implementation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    import contextlib
    from collections.abc import Callable, Sequence
    from datetime import datetime
    from pathlib import Path

    from markdown_vault_core._identity import Principal
    from markdown_vault_core.exceptions import InvalidRequestError
    from markdown_vault_core.git.health import SyncHealth
    from markdown_vault_core.git.types import PullResult, PushResult, RevisionQuery
    from markdown_vault_core.types import (
        HistoryEntry,
        RevisionContent,
        RevisionDiff,
        WriteBatchItem,
        WriteOperation,
    )

__all__ = [
    "HistorySource",
    "RevisionReader",
    "SyncHealthReporter",
    "SyncTimeReporter",
    "Syncer",
    "UnrecordedPathAnswers",
    "VersionedStore",
    "Versioner",
]


@runtime_checkable
class HistorySource(Protocol):
    """Read-only access to a document's revision history.

    The narrowest versioning facet: a backend that can answer "what changed,
    and when" is enough to serve the history and diff tools on its own.  It
    deliberately says nothing about reading a note's *content* at a commit —
    that is :class:`RevisionReader`, which ``GitQueryManager`` gates
    separately.
    """

    def get_file_history(
        self,
        repo_path: Path,
        path: Path | None,
        since: str | None,
        limit: int,
        until: str | None = None,
        *,
        is_dir: bool = False,
    ) -> list[HistoryEntry]:
        """Return commits touching *path*, newest first.

        Args:
            repo_path: The working tree to query.
            path: The file or directory to filter by, or ``None`` for the
                whole tree.
            since: Lower bound on commit time, in any form the backend
                accepts, or ``None`` for unbounded.
            limit: Maximum number of entries to return.
            until: Upper bound on commit time, or ``None`` for unbounded.
            is_dir: Whether *path* names a directory rather than a file.

        Returns:
            The matching history entries, newest first.
        """
        ...

    def get_file_diff(
        self,
        repo_path: Path,
        path: Path,
        ref: str | None,
        per_revision: bool,
        since_timestamp: str | None = None,
        limit: int | None = None,
        *,
        summarize_binary: bool = False,
    ) -> str | list[RevisionDiff]:
        """Return the changes to *path* since *ref* or *since_timestamp*.

        Args:
            repo_path: The working tree to query.
            path: The file to diff.
            ref: The revision to diff against, or ``None`` when
                *since_timestamp* is supplied instead.
            per_revision: Whether to return one diff per revision rather than a
                single aggregate diff.
            since_timestamp: Lower bound on commit time, used in place of
                *ref*.
            limit: Maximum number of commits to include, or ``None``.
            summarize_binary: Whether to replace binary diffs with a summary
                line.

        Returns:
            A unified diff when *per_revision* is false, else one entry per
            commit.
        """
        ...


@runtime_checkable
class RevisionReader(Protocol):
    """Reads a note's content at a revision, and names the revision it has.

    Separate from :class:`HistorySource` rather than folded into it, for the
    reason that split exists at all (#1229): a backend able to answer "what
    changed, and when" need not be able to hand back the bytes a note held at
    a given commit, and widening the history facet would make the narrower
    capability inexpressible.  Consumers gate on this protocol.
    """

    def get_file_at_ref(self, query: RevisionQuery) -> RevisionContent:
        """Return a note's content at a revision, resolved by note identity.

        Args:
            query: The note, revision, and read cap being asked for.

        Returns:
            The content and the path the note carried at that revision.

        Raises:
            InvalidRequestError: When the store cannot establish that the note
                the caller named existed at that revision, or the request is
                otherwise one the caller must change (#1608).
            DocumentUnreadableError: When the note's content there exists but
                cannot be returned as text.
            ValueError: When the store itself fails.
        """
        ...

    def committed_revision(self, repo_path: Path, path: Path) -> str | None:
        """Return the revision whose stored content is what is on disk now.

        Args:
            repo_path: The working tree the note lives in.
            path: Absolute path of the note.

        Returns:
            The revision identifier, or ``None`` when the note has none or the
            working copy has moved on from it.
        """
        ...


@runtime_checkable
class UnrecordedPathAnswers(Protocol):
    """What the store answers for a path it never recorded, asked only about a revision.

    A path the server does not serve is one version control never recorded
    (#2686), so the history tools answer it as such without the store being
    asked about the path itself. The store supplies the part of that answer
    that depends on the revision. Separate from :class:`HistorySource` and
    :class:`RevisionReader` so neither widens: a store without it gets the
    answer the server can give without it.
    """

    def absent_at_ref(
        self, repo_path: Path, path: str, ref: str
    ) -> InvalidRequestError:
        """Return the refusal a revision read of *path* gets when nothing is recorded.

        Args:
            repo_path: The vault root.
            path: Vault-relative path, never resolved or looked up.
            ref: The revision asked for.

        Returns:
            The refusal, naming *path* as a read at *ref* names it.

        Raises:
            InvalidRequestError: When *ref* is a revision a read refuses.
            ValueError: When the store itself fails.
        """
        ...

    def require_diff_base(self, repo_path: Path, ref: str) -> None:
        """Refuse *ref* as a diff base, as a diff of any path refuses it.

        Args:
            repo_path: The vault root.
            ref: The caller's diff base.

        Raises:
            InvalidRequestError: When *ref* names no revision.
            ValueError: When the store itself fails.
        """
        ...


@runtime_checkable
class SyncHealthReporter(Protocol):
    """Whether a store reports uncommitted work or unsuccessful remote sync.

    Deliberately separate from :class:`Syncer` (#1287): the write path needs
    to *ask* about replication without being able to drive it, and a store
    that syncs by some other mechanism can answer this without implementing
    pull, push, and the loop lifecycle.
    """

    def sync_health(self) -> SyncHealth | None:
        """Report observed uncommitted work or a known remote failure.

        Returns:
            The condition while it holds, or ``None`` when the store
            has no known local or remote problem. A store without a remote
            can still report uncommitted work.
            Callers surface the difference between "something is wrong" and
            "nothing to report", never a healthy state object.
        """
        ...


@runtime_checkable
class SyncTimeReporter(Protocol):
    """Whether a store synchronizes, and when it last did (#3246).

    Kept out of :class:`SyncHealthReporter`, which is exported and
    ``runtime_checkable``: widening it would turn a store that implements it
    today into one that reports no health.
    """

    @property
    def synchronizes(self) -> bool:
        """Whether the store exchanges revisions with other copies at all."""
        ...

    @property
    def last_synchronized(self) -> datetime | None:
        """When this copy last held all the other copies had published, in UTC.

        ``None`` until an exchange has shown that. An attempt that did not
        contact the other copy leaves it standing.
        """
        ...


@runtime_checkable
class Syncer(Protocol):
    """Replication against a remote, plus the lifecycle that drives it.

    Carries the pull/push surface *and* the loop lifecycle, because the two
    consumers of this facet — :class:`Vault` and the ``sync_now`` tool — use
    them together; a backend that syncs is also the thing that has to be
    started, flushed, and closed.
    """

    @property
    def is_managed(self) -> bool:
        """Whether this store owns a managed clone of a remote repository.

        The ``sync_now`` tool is only meaningful for a managed deployment, and
        gates on this.
        """
        ...

    def force_pull(self, *, dry_run: bool = False) -> PullResult:
        """Pull from the remote synchronously.

        Args:
            dry_run: Report what a pull would do without changing the tree.

        Returns:
            The structured result, whose ``outcome`` names what the pull did.
        """
        ...

    def force_push(self, *, dry_run: bool = False) -> PushResult:
        """Push local commits to the remote synchronously.

        Args:
            dry_run: Report what a push would do without contacting the
                remote.

        Returns:
            The structured result, whose ``outcome`` names what the push did.
        """
        ...

    def sync_once(self, repo_path: Path) -> bool:
        """Fetch and fast-forward once.

        Args:
            repo_path: The working tree to update.

        Returns:
            ``True`` when the local head advanced.
        """
        ...

    def start(
        self,
        *,
        repo_path: Path,
        pull_interval_s: int,
        on_pull: Callable[[], object] | None = None,
        on_tick: Callable[[], object] | None = None,
    ) -> None:
        """Start the periodic background pull loop.

        Args:
            repo_path: The working tree to keep in sync.
            pull_interval_s: Seconds between pulls; non-positive disables the
                loop.
            on_pull: Called after a pull that advanced the head, so the owner
                can reindex.
            on_tick: Called after every loop tick, whether or not the head
                moved, so the owner can retry work a lost ``on_pull`` left
                undone.
        """
        ...

    def retry_pending_push(self) -> None:
        """Push what a write left pending, after a pull outside the loop.

        The owner calls it once a pull it asked for on a webhook delivery
        has run, as the store's own loop does after each of its pulls: a
        push the remote rejected as behind can go through once the pull has
        merged the remote's revisions.  It does nothing when no push is
        pending, when the store does not push, or when it keeps no history.
        A push the remote refuses again is reported through sync health and
        the log, never raised.
        """
        ...

    def stop(self) -> None:
        """Stop the background pull loop, leaving the store usable."""
        ...

    def flush(self) -> None:
        """Block until any deferred push has completed."""
        ...

    def close(self) -> None:
        """Flush pending work and release resources permanently."""
        ...

    def set_write_quiescer(
        self,
        pause_writes: Callable[[], contextlib.AbstractContextManager[None]],
        drain_writes: Callable[[], bool],
    ) -> None:
        """Wire the callables that hold writes still during a pull.

        Args:
            pause_writes: Context manager suspending new writes for its
                duration.
            drain_writes: Blocks until in-flight writes finish, returning
                whether the queue drained.
        """
        ...

    def set_commit_observer(self, observer: Callable[[str, str], None]) -> None:
        """Wire a callable told about each commit of the owner's own writes.

        Args:
            observer: Receives the head before and after the commit.
        """
        ...

    def resolve_force_repo(self) -> Path:
        """Return the working tree the ``force_*`` methods operate on.

        Raises:
            RuntimeError: When the store was constructed without one.
        """
        ...

    def current_revision(self, git_root: Path) -> str:
        """Return the revision the vault at *git_root* is at.

        Args:
            git_root: The working tree to read.

        Returns:
            The full revision identifier, or an empty string while the
            history holds no revision yet.

        Raises:
            NoHistoryError: When the vault keeps no history, and so is at
                no revision.
        """
        ...


@runtime_checkable
class Versioner(Protocol):
    """Records the vault's writes: one at a time, or one group at a time.

    The whole of what the write-callback dispatcher asks of a store, declared
    here so a store written to this protocol gets exactly the dispatch it
    declares (#1308).  When to group writes is the dispatcher's decision; a
    store says what it can take.  Every member is required: a store takes a
    position on each ``accepts_*`` flag, and provides both entry points
    whatever it answers.  The dispatcher reads the flags once, when it is
    built, and passes a keyword only where the matching flag is true.

    The flags are declared as read-only properties so that a plain class
    attribute (``accepts_batch = True``) and a computed property both satisfy
    them.

    A plain function passed as ``on_write`` is not a ``Versioner`` and needs
    none of this: for it the same names are optional attributes, described in
    :mod:`markdown_vault_core.types`.
    """

    @property
    def accepts_old_path(self) -> bool:
        """Whether a rename's per-write call is given ``old_path=``.

        A store that answers false is told of a rename by its new path only.
        Batch items carry the old path whatever this says.
        """
        ...

    @property
    def accepts_principal(self) -> bool:
        """Whether a per-write call is given ``principal=``.

        The dispatcher runs the store on its own thread, where no request
        identity is bound; a store that answers false is not told who wrote.
        Batch items carry the principal whatever this says.
        """
        ...

    @property
    def accepts_batch(self) -> bool:
        """Whether the writes of one group are recorded together.

        True: the dispatcher holds the writes a group fires and hands
        them to :meth:`on_write_batch` once, when the group ends or a pull
        needs them recorded first.  False: nothing is held, and every write
        reaches :meth:`__call__` as it arrives.
        """
        ...

    @property
    def accepts_primary_paths(self) -> bool:
        """Whether :meth:`on_write_batch` is given ``primary_paths=``."""
        ...

    @property
    def accepts_written_bytes(self) -> bool:
        """Whether both entry points are given the bytes each write stored.

        True: the dispatcher keeps those bytes in memory, up to its limit,
        until the store returns.  False: none are kept or passed.
        """
        ...

    def __call__(  # noqa: PLR0913, RUF100 -- one keyword per flag above
        self,
        path: Path,
        content: str,
        operation: WriteOperation,
        *,
        old_path: Path | None = None,
        principal: Principal | None = None,
        written_bytes: bytes | None = None,
    ) -> None:
        """Record one write.

        Called for every write when :attr:`accepts_batch` is false, and for
        a write outside any group when it is true.

        Args:
            path: The file that changed.
            content: Its new text; ignored by a store that reads the file or
                takes *written_bytes*.
            operation: Which kind of write occurred.
            old_path: The previous path, for a rename.  Passed only when
                :attr:`accepts_old_path` is true.
            principal: Who performed the write, for attribution.  Passed
                only when :attr:`accepts_principal` is true.
            written_bytes: The bytes the write stored, or ``None`` when it
                carries none.  Passed only when
                :attr:`accepts_written_bytes` is true.
        """
        ...

    def on_write_batch(
        self,
        items: Sequence[WriteBatchItem],
        tool_name: str,
        *,
        primary_paths: frozenset[Path] | None = None,
        written_bytes: Sequence[bytes | None] | None = None,
    ) -> None:
        """Record every write of one group, as one change.

        Never called on a store whose :attr:`accepts_batch` is false; such a
        store still defines it, and may leave the body empty.

        Args:
            items: The writes, in the order they were fired; never empty,
                and all by the same author.
            tool_name: The group's label.
            primary_paths: The paths written outside secondary maintenance.
                Passed only when :attr:`accepts_primary_paths` is true.
            written_bytes: One entry per item, in the items' order: the
                bytes that write stored, or ``None`` where it carries none.
                Passed only when :attr:`accepts_written_bytes` is true.
        """
        ...


@runtime_checkable
class VersionedStore(HistorySource, RevisionReader, Syncer, Versioner, Protocol):
    """Every facet on one object: what :class:`Vault` holds as its store.

    The same object usually reaches the vault twice: as ``git_strategy`` for
    history and syncing, and as ``on_write`` to record writes.  A store the
    vault was handed stays its owner's to close, after the vault.
    Consumers should depend on the single facet they use; this composition
    exists for the owner that holds all of them.
    """
