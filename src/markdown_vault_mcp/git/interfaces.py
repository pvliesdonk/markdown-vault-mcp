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
over a single shared :class:`threading.Lock`, and :meth:`Vault.close` tells the
commit callback from the store by object identity (``on_write is
git_strategy``).  Splitting the object would break both; splitting the *type*
costs nothing.

The module imports nothing at runtime beyond ``typing``, which keeps the
``git`` package free of a ``fastmcp`` dependency (asserted by a guard test) and
lets any consumer depend on the seam without pulling in the implementation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    import contextlib
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_mcp._identity import Principal
    from markdown_vault_mcp.exceptions import InvalidRequestError
    from markdown_vault_mcp.git.health import SyncHealth
    from markdown_vault_mcp.git.types import PullResult, PushResult, RevisionQuery
    from markdown_vault_mcp.types import (
        CommitDiff,
        HistoryEntry,
        RevisionContent,
        WriteOperation,
    )

__all__ = [
    "HistorySource",
    "RevisionReader",
    "SyncHealthReporter",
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
        per_commit: bool,
        since_timestamp: str | None = None,
        limit: int | None = None,
        *,
        summarize_binary: bool = False,
    ) -> str | list[CommitDiff]:
        """Return the changes to *path* since *ref* or *since_timestamp*.

        Args:
            repo_path: The working tree to query.
            path: The file to diff.
            ref: The revision to diff against, or ``None`` when
                *since_timestamp* is supplied instead.
            per_commit: Whether to return one diff per commit rather than a
                single aggregate diff.
            since_timestamp: Lower bound on commit time, used in place of
                *ref*.
            limit: Maximum number of commits to include, or ``None``.
            summarize_binary: Whether to replace binary diffs with a summary
                line.

        Returns:
            A unified diff when *per_commit* is false, else one entry per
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
class Syncer(Protocol):
    """Replication against a remote, plus the lifecycle that drives it.

    Carries the pull/push surface *and* the loop lifecycle, because the two
    consumers of this facet — :class:`Vault` and the ``git_sync`` tool — use
    them together; a backend that syncs is also the thing that has to be
    started, flushed, and closed.
    """

    @property
    def is_managed(self) -> bool:
        """Whether this store owns a managed clone of a remote repository.

        The ``git_sync`` tool is only meaningful for a managed deployment, and
        gates on this.
        """
        ...

    def force_pull(self, *, dry_run: bool = False) -> PullResult:
        """Pull from the remote synchronously.

        Args:
            dry_run: Report what a pull would do without changing the tree.

        Returns:
            The structured outcome, including a reason code when no pull ran.
        """
        ...

    def force_push(self, *, dry_run: bool = False) -> PushResult:
        """Push local commits to the remote synchronously.

        Args:
            dry_run: Report what a push would do without contacting the
                remote.

        Returns:
            The structured outcome, including a reason code when no push ran.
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

    def head_sha(self, git_root: Path) -> str:
        """Return the current head revision of *git_root*.

        Args:
            git_root: The working tree to read.

        Returns:
            The full revision identifier.

        Raises:
            NoHistoryError: When the vault keeps no history, and so is at
                no revision.
        """
        ...

    def branch_name(self, git_root: Path) -> str:
        """Return the checked-out branch name of *git_root*.

        Args:
            git_root: The working tree to read.

        Returns:
            The branch name; a detached head yields ``"HEAD"``.

        Raises:
            NoHistoryError: When the vault keeps no history, and so is on
                no line of history.
        """
        ...


@runtime_checkable
class Versioner(Protocol):
    """Commits a single write, attributed to the acting principal.

    Structurally identical to
    :class:`~markdown_vault_mcp.types.PrincipalAwareWriteCallback`, which the
    write-callback dispatcher already types against — the two are
    interchangeable, since protocols match by shape.  Restated here rather
    than subclassed so this module needs no runtime import, keeping the seam
    depending on nothing but ``typing``. To opt into batching, implement
    :class:`~markdown_vault_mcp.types.BatchAwareWriteCallback` and set
    ``accepts_batch`` true. Per-write dispatch remains required.
    """

    accepts_principal: bool

    def __call__(
        self,
        path: Path,
        content: str,
        operation: WriteOperation,
        *,
        old_path: Path | None = None,
        principal: Principal | None = None,
    ) -> None:
        """Commit one write, optionally told who performed it.

        Args:
            path: The file that changed.
            content: Its new content; ignored by backends that read the file.
            operation: Which kind of write occurred.
            old_path: The previous path, for a rename.
            principal: Who performed the write, for attribution.
        """
        ...


@runtime_checkable
class VersionedStore(HistorySource, RevisionReader, Syncer, Versioner, Protocol):
    """Every facet on one object — what :class:`Vault` actually holds.

    The vault receives the same object twice: as ``git_strategy`` for history
    and syncing, and as ``on_write`` for the commit.  That is deliberate, and
    :meth:`Vault.close` relies on it — it compares the two by identity to
    avoid closing one object twice.  Consumers should depend on the single
    facet they use; this composition exists for the owner that holds all of
    them.
    """
