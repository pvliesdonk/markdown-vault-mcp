"""Git write strategy for auto-commit and push on write operations.

Provides :class:`GitWriteStrategy`, a stateful callback that commits
per-write and defers pushes to a background timer, and
:class:`GitWriteSettings`, the configuration it is built from.

Two collaborators are composed in (#893): repository discovery, managed
cloning, and startup validation live in
:class:`~markdown_vault_core.git.bootstrap.RepoBootstrap`; the deferred-push
timer, pending-flag, and push execution live in
:class:`~markdown_vault_core.git.push_scheduler.PushScheduler`.  Both share
the strategy-wide lock — the SAME object — so the lock-ordering contract
documented on :meth:`GitWriteStrategy._quiesce_writes` is unchanged.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import logging
import re
import subprocess
import threading
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, NamedTuple, get_args

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from pathlib import Path

    from markdown_vault_core._clock import Clock
    from markdown_vault_core._identity import Principal
    from markdown_vault_core.exceptions import InvalidRequestError
    from markdown_vault_core.git._engine import (
        Accepted,
        Engine,
        ExchangePort,
        Integration,
        ReadingPort,
        RecordingPort,
    )
    from markdown_vault_core.git._engines import EngineBuilder
    from markdown_vault_core.git.types import RevisionQuery
    from markdown_vault_core.types import (
        HistoryEntry,
        RevisionContent,
        RevisionDiff,
        WriteBatchItem,
        WriteOperation,
    )

from markdown_vault_core._clock import SYSTEM_CLOCK
from markdown_vault_core._commit_scope import current_folder_move
from markdown_vault_core.exceptions import ConfigurationError, NoHistoryError
from markdown_vault_core.git import conflict, query
from markdown_vault_core.git._engine import (
    EngineCommandError,
    EngineError,
    EngineRefusal,
    PendingChange,
    Signatory,
    UnrelatedHistory,
)
from markdown_vault_core.git._engines import GIT_COMMAND_LINE, engine_builder
from markdown_vault_core.git._run import (
    cleanup_git_env,
    git_env,
    redact,
)
from markdown_vault_core.git.bootstrap import RepoBootstrap
from markdown_vault_core.git.health import (
    SyncHealth,
    SyncHealthTracker,
    log_git_stderr,
    push_failure_reason,
)
from markdown_vault_core.git.push_scheduler import PushScheduler
from markdown_vault_core.git.submodules import SubmoduleGuard, history_through
from markdown_vault_core.git.types import (
    PULL_OUTCOME_ADVANCED,
    PULL_OUTCOME_BLOCKED_BY_UNRECORDED_CHANGES,
    PULL_OUTCOME_CONFLICTS_KEPT,
    PULL_OUTCOME_MERGED,
    PULL_OUTCOME_NO_HISTORY,
    PULL_OUTCOME_NO_REMOTE,
    PULL_OUTCOME_NOT_COMBINED,
    PULL_OUTCOME_PULL_DISABLED,
    PULL_OUTCOME_REMOTE_UNREACHABLE,
    PULL_OUTCOME_UNRELATED_HISTORY,
    PULL_OUTCOME_UP_TO_DATE,
    PULL_OUTCOME_WOULD_ADVANCE,
    PULL_OUTCOME_WOULD_MERGE,
    PUSH_OUTCOME_FAILED,
    PUSH_OUTCOME_NO_HISTORY,
    PUSH_OUTCOME_NO_REMOTE,
    PUSH_OUTCOME_NOT_PREVIEWABLE,
    PUSH_OUTCOME_NOTHING_TO_PUBLISH,
    PUSH_OUTCOME_PUBLISHED,
    PUSH_OUTCOME_REMOTE_HAS_NEWER,
    PullOutcome,
    PullResult,
    PushResult,
    VersionControl,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _PullEntry:
    """Which entry point is running the pull, for the lines it logs.

    ``log_prefix`` names the entry point in every message.  ``timer_driven``
    decides the level of the line that quotes a failed integration: the pull
    loop's tick repeats for as long as a divergence stands, so its line stays
    at DEBUG (the per-cycle warning #1287 removed), while a pull that
    ``sync_now`` or startup caused is one attempt per cause and warns (#1362)
    — the rule ``PushScheduler.do_push_safe(retry=...)`` applies to pushes.
    """

    log_prefix: str
    timer_driven: bool = False


_INTERACTIVE_PULL = _PullEntry("Git force_pull")
_STARTUP_PULL = _PullEntry("Git pull")
_LOOP_PULL = _PullEntry("Git pull", timer_driven=True)

#: What a forced pull answers a vault that keeps no history: there is no
#: other copy to receive from, so nothing was applied and no revision moved.
_NOTHING_TO_PULL = PullResult(
    applied=False,
    revisions_received=0,
    revision_before="",
    revision_after="",
    outcome=PULL_OUTCOME_NO_HISTORY,
)

#: What a forced push answers that vault: there is no revision to publish.
_NOTHING_TO_PUSH = PushResult(
    applied=False,
    revisions_published=0,
    remote_revision_before="",
    remote_revision_after="",
    outcome=PUSH_OUTCOME_NO_HISTORY,
    hint="This vault keeps no history, so there is nothing to publish.",
)

# What a push that published nothing tells its caller to do next.  The server
# writes these; what git said about a failed push goes to the log and to
# sync health, never into a result.
_HINT_NO_REMOTE = (
    "No remote copy of this vault's history was found to publish to, so "
    "nothing was published. Tell the user."
)
_HINT_NOT_PREVIEWABLE = (
    "A push cannot be previewed: only a real attempt shows whether the "
    "remote accepts it. Nothing was published. Call sync_now with dry_run "
    "false to publish."
)
_HINT_REMOTE_HAS_NEWER = (
    "The remote holds revisions this vault has not received, so nothing was "
    "published. Call sync_now with direction 'both' to bring them in and "
    "then publish."
)
_HINT_FAILED = (
    "The remote did not accept the push, so this vault's new revisions are "
    "recorded here only. The request was fine: call sync_now again later, "
    "and tell the user if it keeps failing."
)

#: The cause sync health logs for a push the remote rejected as behind.  It
#: is the operator's line, in the engine's terms, and names nothing an
#: operator cannot do from a log; the caller gets
#: :data:`_HINT_REMOTE_HAS_NEWER`.
_REJECTED_CAUSE = (
    "The remote has commits this clone has not received, so it rejected "
    "the push. The periodic pull merges them in and then retries a push that "
    "a write left pending, and so does a webhook delivery; with neither, "
    "they arrive when a client calls the sync_now tool, and with pulling "
    "disabled only by a merge made in this clone by hand."
)


class _Divergence(NamedTuple):
    """Two lines that have both moved on, as the pull found them.

    Attributes:
        here: The revision this copy is at.
        there: The revision the other copy is at.
        received: How many revisions the other copy has that this one lacks.
    """

    here: str
    there: str
    received: int


def _merge_message(received: int) -> str:
    """Return what the revision that joins two lines says about itself."""
    noun = "revision" if received == 1 else "revisions"
    return f"merge: {received} {noun} from the other copy"


def _now() -> datetime.datetime:
    """Return the time a pull names its conflict siblings after."""
    return datetime.datetime.now(tz=datetime.UTC)


#: Bound on the working-tree inspection that reports uncommitted work (#1678).
#: It runs under the strategy lock, so a hung status must not hold writes.
_WORKTREE_STATUS_TIMEOUT_S = 10
#: Wait before inspecting again after a failed inspection.
_WORKTREE_RETRY_S = 60.0


def _with_vault_relative_conflicts(result: PullResult, prefix: str) -> PullResult:
    """Return *result* with its conflict files named relative to the vault.

    The pull pipeline names them relative to the repository root.  A sibling
    written outside the vault has no vault-relative name, so it is logged and
    left out of the result.

    Args:
        result: The pipeline's result.
        prefix: The vault's path below the repository root, ending in ``/``,
            or ``""`` when the vault is the root.
    """
    if not prefix or not result.conflict_files:
        return result
    inside = tuple(
        path[len(prefix) :] for path in result.conflict_files if path.startswith(prefix)
    )
    outside = len(result.conflict_files) - len(inside)
    if outside:
        logger.warning("git_conflict_siblings_outside_vault files=%d", outside)
    return replace(result, conflict_files=inside)


@dataclass(frozen=True, kw_only=True)
class GitWriteSettings:
    """The configuration a :class:`GitWriteStrategy` is built from.

    It is the only way to configure the strategy: the constructor takes one
    instance and the repository path (#1569).  Every field has a default, so
    ``GitWriteSettings()`` is the strategy's default configuration.  The
    instance is frozen and its ``repr`` omits ``token``, ``engines`` and
    ``clock``.

    Attributes:
        version_control: What keeps the vault's history.  ``"git"`` is the
            repository the vault's folder is in, if there is one.
            ``"none"`` keeps no history and runs no git command, even for a
            folder inside a repository.
        token: PAT for HTTPS push via ``GIT_ASKPASS``.  ``None`` uses SSH or
            pre-configured credentials.
        username: Username used with token auth (GitHub-compatible default).
        repo_url: Remote URL expected in managed mode.
        managed: When ``True``, the strategy clones into an empty
            ``repo_path`` or validates ``origin`` on an existing repository.
        enable_pull: Enable fetch + ff-only sync methods.
        enable_push: Enable deferred push behavior.
        push_delay_s: Seconds of idle before pushing.  ``0`` disables the
            timer (push only on close).
        commit_name: Git committer name; ``None`` or empty falls back to
            :attr:`GitWriteStrategy.DEFAULT_COMMIT_NAME`.
        commit_email: Git committer email; ``None`` or empty falls back to
            :attr:`GitWriteStrategy.DEFAULT_COMMIT_EMAIL`.
        git_lfs: Run ``git lfs pull`` during lazy initialisation, so LFS
            pointers are resolved before the first write is committed.
            Requires ``git-lfs`` on ``PATH``; a failure is logged at ERROR
            and never propagated.
        engines: An engine builder to use instead of the one
            ``version_control`` names.
        clock: The clock the wait before another look at the working tree is
            measured on.

    Raises:
        ConfigurationError: If ``version_control`` is not one of its values.
    """

    version_control: VersionControl = "git"
    token: str | None = field(default=None, repr=False)
    username: str = "x-access-token"
    repo_url: str | None = None
    managed: bool = False
    enable_pull: bool = True
    enable_push: bool = True
    push_delay_s: float = 30.0
    commit_name: str | None = None
    commit_email: str | None = None
    git_lfs: bool = True
    engines: EngineBuilder | None = field(default=None, repr=False)
    clock: Clock = field(default=SYSTEM_CLOCK, repr=False)

    def __post_init__(self) -> None:
        """Refuse a version control that does not exist."""
        allowed = get_args(VersionControl)
        if self.version_control not in allowed:
            raise ConfigurationError(
                f"version_control must be one of {', '.join(allowed)}; "
                f"got {self.version_control!r}."
            )


class GitWriteStrategy:
    """Stateful git strategy: commit per group of writes, deferred push.

    On each callback invocation:

    1. Hands the change, with the bytes the write stored, to the engine.
    2. Records it with an auto-generated message (``"operation: path"``).
    3. Resets the push timer — push fires after ``push_delay_s`` of idle.

    The writes of one group (#1264) arrive together at
    :meth:`on_write_batch`, which hands over every path the
    same scoped way and records them once as ``"<label>: N files"``. A group
    touching a single file ordinarily names that file instead; folder moves
    name their roots even for one file. A write
    in no group takes the per-write path above.

    Push is deferred to an idle timer on a background thread that resets on
    each write.  When the timer fires (no writes for ``push_delay_s``),
    all accumulated local commits are pushed in a single ``git push``.

    On startup, any unpushed local commits (from a previous crash) are
    pushed immediately.

    Args:
        settings: The strategy's configuration; ``None`` means
            ``GitWriteSettings()``.  It may be passed positionally or by
            keyword.  :class:`GitWriteSettings` documents each field.
        repo_path: Optional repository path used for startup validation and
            reporting uncommitted files without modifying them. When set
            together with a ``token`` in ``settings``, startup raises
            :class:`~markdown_vault_core.exceptions.ConfigurationError`
            if ``origin`` uses SSH transport instead of HTTPS.

    Configuration arrives only through ``settings`` (#1569): the constructor
    has no parameter per setting, so a keyword such as ``token=`` raises
    :exc:`TypeError`.  A new setting is a new :class:`GitWriteSettings`
    field.

    Author identity arrives per write as a resolved ``principal``. OIDC
    claims are read by whoever makes that principal, not here (#1236).

    Whoever builds the strategy owns it: retain a reference and call
    :meth:`close` after ``Vault.close()``, so the final push flushes behind
    the drained commits. ``Vault.close()`` stops the pull loop it started
    but never closes the strategy (#1765).

    Example::

        strategy = GitWriteStrategy(
            GitWriteSettings(token="ghp_...", push_delay_s=30)
        )
        vault = Vault(on_write=strategy, ...)
        # ... writes happen, push deferred ...
        vault.close()
        strategy.close()  # final flush
    """

    #: Fallback committer name when commit_name is empty or omitted.
    DEFAULT_COMMIT_NAME = "markdown-vault-mcp"
    #: Fallback committer email when commit_email is empty or omitted.
    DEFAULT_COMMIT_EMAIL = "noreply@markdown-vault-mcp"

    def __init__(
        self,
        settings: GitWriteSettings | None = None,
        *,
        repo_path: Path | None = None,
    ) -> None:
        resolved = settings if settings is not None else GitWriteSettings()
        # Token is retained for GIT_ASKPASS credential forwarding in subprocesses.
        # This pattern is intentionally accepted and suppressed in CodeQL config.
        self._token = resolved.token
        self._username = resolved.username
        self._repo_url = resolved.repo_url
        self._managed = resolved.managed
        self._enable_pull = resolved.enable_pull
        self._enable_push = resolved.enable_push
        self._push_delay_s = resolved.push_delay_s
        self._commit_name = resolved.commit_name or self.DEFAULT_COMMIT_NAME
        self._commit_email = resolved.commit_email or self.DEFAULT_COMMIT_EMAIL
        self._git_lfs = resolved.git_lfs
        self._clock = resolved.clock
        # Retain the configured repo_path so methods invoked after construction
        # (e.g. force_pull / force_push) can reach the working tree without
        # the caller re-passing it.  Distinct from ``_pull_repo_path`` which
        # is only set when the periodic pull loop is started via ``start()``.
        self._repo_path: Path | None = repo_path
        self._write_init_done = False
        # Uncommitted-work reporting (#1678), all guarded by ``_lock``:
        # wanted once startup asked for it, checked once a status succeeded,
        # and a monotonic retry time while inspections keep failing.
        self._worktree_wanted = False
        self._worktree_checked = False
        self._worktree_retry_at: float | None = None
        # ONE strategy-wide lock, shared with both collaborators below.
        self._lock = threading.Lock()
        self._bootstrap = RepoBootstrap(
            lock=self._lock,
            token=resolved.token,
            username=resolved.username,
            repo_url=resolved.repo_url,
            engines=(
                engine_builder(resolved.version_control)
                if resolved.engines is None
                else resolved.engines
            ),
        )
        # Sync health is tracked outside the strategy-wide lock (#1287): the
        # lock is held across a whole fetch + merge, and the MCP write path
        # reads health on every write.
        self._health = SyncHealthTracker(self._clock)
        self._push_scheduler = PushScheduler(
            lock=self._lock,
            bootstrap=self._bootstrap,
            health=self._health,
            enable_push=resolved.enable_push,
            push_delay_s=resolved.push_delay_s,
        )
        self._closed = False
        self._pull_stop = threading.Event()
        self._pull_thread: threading.Thread | None = None
        self._pull_interval_s: int = 0
        self._pull_repo_path: Path | None = None
        self._pause_writes: (
            Callable[[], contextlib.AbstractContextManager[None]] | None
        ) = None
        self._drain_writes: Callable[[], bool] | None = None
        self._on_pull: Callable[[], object] | None = None
        self._on_tick: Callable[[], object] | None = None
        self._commit_observer: Callable[[str, str], None] | None = None
        if repo_path is not None:
            if self._managed:
                self._bootstrap.ensure_managed_repo(repo_path)
            self.validate_startup(repo_path)

    def _git_env(self) -> dict[str, str] | None:
        """Build environment for git subprocess calls.

        When a token is set, reuse the existing GIT_ASKPASS mechanism to avoid
        prompting interactively. This mirrors the push path and keeps the token
        out of command-line arguments.

        The configured commit identity always rides along as
        ``GIT_AUTHOR_*`` / ``GIT_COMMITTER_*`` so that a git command that
        commits works in a checkout with no ``user.name`` / ``user.email``
        of its own — the same identity the per-write commit passes with
        ``-c``.  See :func:`~markdown_vault_core.git._run.git_env`.
        """
        return git_env(
            self._token,
            self._username,
            identity=(self._commit_name, self._commit_email),
        )

    def _cleanup_git_env(self, env: dict[str, str] | None) -> None:
        cleanup_git_env(env)

    def _redact(self, text: str) -> str:
        """Replace the configured PAT with ``***`` so it never reaches logs/responses.

        Args:
            text: Raw stderr / message text that may contain ``self._token``.

        Returns:
            The same text with every occurrence of ``self._token`` replaced by
            ``"***"``.  Returns ``text`` unchanged when no token is configured
            or the text doesn't contain it (cheap no-op for the common case).
        """
        return redact(text, self._token)

    @property
    def _git_root(self) -> Path | None:
        """The memoised working-tree root, owned by :class:`RepoBootstrap`."""
        return self._bootstrap.git_root

    @_git_root.setter
    def _git_root(self, value: Path | None) -> None:
        self._bootstrap.git_root = value

    @property
    def _engines(self) -> EngineBuilder:
        """What builds this vault's engine, owned by :class:`RepoBootstrap`.

        There is one copy, as there is of the root: the scheduler reads it too, so
        assigning here changes the engine every collaborator gets.
        """
        return self._bootstrap.engines

    @_engines.setter
    def _engines(self, value: EngineBuilder) -> None:
        self._bootstrap.engines = value

    @property
    def _push_pending(self) -> bool:
        """The pending-push flag, owned by :class:`PushScheduler`."""
        return self._push_scheduler._push_pending

    @_push_pending.setter
    def _push_pending(self, value: bool) -> None:
        self._push_scheduler._push_pending = value

    def submodule_guard(self, source_dir: Path) -> SubmoduleGuard:
        """Return the guard for writes into histories nested in this vault's.

        It asks the builder this store asks, so a vault that keeps no
        history guards nothing.

        Args:
            source_dir: The vault root.
        """
        engines = self._engines
        return SubmoduleGuard(
            source_dir,
            history_through(engines),
            inactive_reason=engines.no_history_reason,
        )

    def _ensure_git_root(self, repo_path: Path) -> Path | None:
        """Discover and memoise the git root via :class:`RepoBootstrap`."""
        return self._bootstrap.ensure_git_root(repo_path)

    def _history(self, path: Path) -> Engine:
        """Return the engine of the history *path* lies in, found once.

        The builder decides which engine that is: a vault whose folder is in
        no repository gets the one that keeps no history, and a caller with
        an answer of its own for that vault asks the engine, not the root.

        Args:
            path: Any path inside the vault.
        """
        return self._engines.engine(self._ensure_git_root(path), None)

    def validate_startup(self, repo_path: Path) -> None:
        """Validate git settings and report uncommitted startup work."""
        self._bootstrap.validate_startup(repo_path)
        engine = self._history(repo_path)
        if engine.keeps_history():
            with self._lock:
                self._worktree_wanted = True
                self._observe_worktree(engine.root)

    def _observe_worktree(self, git_root: Path) -> None:
        """Inspect startup dirt, then follow it until clean, with the lock held.

        Never infer who owns a change or recover it automatically. Once a
        clean tree is observed, stop probing: new dirt may be a normal write
        awaiting its asynchronous callback, not leftover startup work. A
        failed inspection leaves the condition as it was and is retried at
        the first commit or sync after a back-off, so a status that always
        times out stalls the lock once per back-off, not once per commit.
        """
        if self._worktree_checked and not self._health.worktree_dirty():
            return
        retry_at = self._worktree_retry_at
        if retry_at is not None and self._clock.monotonic() < retry_at:
            return
        try:
            dirty = self._recording(git_root).has_unrecorded_changes(
                _WORKTREE_STATUS_TIMEOUT_S
            )
        except (OSError, subprocess.SubprocessError, EngineError) as exc:
            self._record_worktree_check_failure(exc)
            return
        self._worktree_retry_at = None
        self._worktree_checked = True
        self._health.worktree_observed(dirty=dirty)

    def _record_worktree_check_failure(self, exc: BaseException) -> None:
        """Back off after a failed inspection, warning once per failing run.

        Args:
            exc: The failure; only its type is logged, never git's stderr.
        """
        error = type(exc).__name__
        if self._worktree_retry_at is None:
            logger.warning(
                "git_worktree_check_failed action=inspect_git_status error=%s",
                error,
            )
        else:
            logger.debug("git_worktree_check_still_failing error=%s", error)
        self._worktree_retry_at = self._clock.monotonic() + _WORKTREE_RETRY_S

    def _ensure_write_init(self, git_root: Path) -> None:
        """One-time initialisation for the write path (remote/push/LFS).

        Args:
            git_root: The root of the history the write is recorded in.
        """
        if self._write_init_done:
            return
        with self._lock:
            if self._write_init_done:
                return
            self._bootstrap.check_remote_protocol(git_root)
            if self._enable_push:
                self._push_scheduler.push_if_unpushed()
            # LFS pull runs under the git lock to avoid overlapping git ops.
            # Forward auth credentials so token-protected LFS backends
            # authenticate with the same GIT_ASKPASS mechanism used for push.
            if self._enable_pull or self._enable_push:
                env = self._git_env()
                try:
                    self._lfs_pull(env=env)
                finally:
                    self._cleanup_git_env(env)
            self._write_init_done = True

    #: Opt into the dispatcher's ``old_path=`` keyword on renames (#894), so
    #: the rename commit stages exactly the two paths the rename touched.
    #: See :data:`~markdown_vault_core.types.ACCEPTS_OLD_PATH_ATTR`.
    accepts_old_path: bool = True

    #: Opt into the dispatcher's ``principal=`` keyword (#1160), so the commit
    #: author reflects the identity resolved at the MCP tool edge instead of a
    #: request-context read that is always empty on the dispatcher thread
    #: (#1218). See :data:`~markdown_vault_core.types.ACCEPTS_PRINCIPAL_ATTR`.
    accepts_principal: bool = True

    #: Opt into the dispatcher's batched dispatch (#1264), so every write from
    #: one group lands in a single commit instead of one commit per file.
    #: Ordinary single-file calls keep their path subject; folder moves name
    #: their roots (see :func:`_record_batch`). See
    #: :data:`~markdown_vault_core.types.ACCEPTS_BATCH_ATTR`.
    accepts_batch: bool = True
    #: Preserve the note subject when secondary writes (OKF maintenance, a
    #: rename's backlink rewrites) share its batch.
    accepts_primary_paths: bool = True

    @property
    def accepts_written_bytes(self) -> bool:
        """Whether this strategy takes the bytes each write stored (#2726).

        The opt-in of :data:`~markdown_vault_core.types.ACCEPTS_WRITTEN_BYTES_ATTR`,
        so the bytes reach the recording port with the change. A subclass
        that overrides :meth:`on_write_batch` or :meth:`__call__` may not
        take the ``written_bytes`` keyword, so it is not opted in by
        inheritance: it sets ``accepts_written_bytes = True`` itself once
        both of its methods accept the keyword.
        """
        own, mine = GitWriteStrategy, type(self)
        return (
            mine.on_write_batch is own.on_write_batch and mine.__call__ is own.__call__
        )

    def on_write_batch(
        self,
        items: Sequence[WriteBatchItem],
        tool_name: str,
        *,
        primary_paths: frozenset[Path] | None = None,
        written_bytes: Sequence[bytes | None] | None = None,
    ) -> None:
        """Commit every write of one group as a single commit.

        Mirrors :meth:`__call__`'s guards and push scheduling; only the commit
        boundary differs; an ordinary single-file call keeps its file subject,
        while a folder move names its roots — see :func:`_record_batch`.
        The author identity is taken from the first item's principal: the
        dispatcher starts a new batch when the author changes, so the items
        agree.

        Args:
            items: The group's writes, in the order they were fired.
            tool_name: The group's label.
            primary_paths: Paths written outside secondary maintenance, or
                ``None`` to retain the ordinary batch subject.
            written_bytes: The bytes each write stored, one entry per item
                in the items' order, or ``None`` when none were supplied.
                They travel to the engine with each change.

        Raises:
            ValueError: If *written_bytes* is not as long as *items*.
        """
        if self._closed or not items:
            return
        writes = _with_written_bytes(items, written_bytes)

        first_path = items[0][0]
        engine = self._history(first_path)
        if not engine.keeps_history():
            logger.debug("git_repo_not_found path=%s", first_path)
            return
        git_root = engine.root
        self._ensure_write_init(git_root)

        principal = items[0][3]
        principal_name = principal.display_name if principal is not None else None
        principal_email = principal.email if principal is not None else None
        effective_name = principal_name or self._commit_name
        effective_email = principal_email or self._commit_email

        try:
            with self._lock, self._observed_commit(git_root):
                _record_batch(
                    self._recording(git_root),
                    writes,
                    tool_name,
                    _CommitIdentity(
                        self._commit_name,
                        self._commit_email,
                        effective_name if effective_name != self._commit_name else None,
                        effective_email
                        if effective_email != self._commit_email
                        else None,
                    ),
                    primary_paths,
                )
            if self._enable_push:
                self._push_scheduler.schedule_push()
        except (subprocess.CalledProcessError, EngineCommandError) as exc:
            logger.error(
                "git_batch_failed tool=%s files=%s error=%s",
                tool_name,
                len(items),
                log_git_stderr(exc.stderr or "", self._token),
            )

    def __call__(  # noqa: PLR0913, RUF100 -- one keyword per write-callback opt-in
        self,
        path: Path,
        content: str,  # noqa: ARG002
        operation: WriteOperation,
        *,
        old_path: Path | None = None,
        principal: Principal | None = None,
        written_bytes: bytes | None = None,
    ) -> None:
        """WriteCallback interface: record the write, then schedule push.

        Args:
            path: Absolute path of the file the operation landed on. For a
                rename this is the *new* path.
            content: File content at write time; unused here, since the
                engine records *written_bytes*.
            operation: The kind of write that occurred.
            old_path: For a rename, the absolute path the file moved from,
                so staging can be scoped to it and *path* (#894).
            principal: The identity performing the write, resolved at the MCP
                tool edge and snapshotted through the dispatcher queue
                (#1160). Its display name / email become the commit's
                ``--author``; ``None`` fields (or no principal) fall back to
                the static committer identity.
            written_bytes: The bytes the write stored, which travel to the
                engine with the change; ``None`` when it carries none.
        """
        if self._closed:
            return

        engine = self._history(path)
        if not engine.keeps_history():
            logger.debug("git_repo_not_found path=%s", path)
            return
        git_root = engine.root
        self._ensure_write_init(git_root)

        try:
            principal_name = principal.display_name if principal is not None else None
            principal_email = principal.email if principal is not None else None
            effective_name = principal_name or self._commit_name
            effective_email = principal_email or self._commit_email
            logger.debug(
                "git_identity_resolved name=%s email=%s name_from_principal=%s email_from_principal=%s",
                effective_name,
                effective_email,
                principal_name is not None,
                principal_email is not None,
            )
            with self._lock, self._observed_commit(git_root):
                _stage_and_commit(
                    git_root,
                    path,
                    operation,
                    old_path=old_path,
                    commit_name=self._commit_name,
                    commit_email=self._commit_email,
                    author_name=effective_name
                    if effective_name != self._commit_name
                    else None,
                    author_email=effective_email
                    if effective_email != self._commit_email
                    else None,
                    written_bytes=written_bytes,
                    engine=self._recording(git_root),
                )
            if self._enable_push:
                self._push_scheduler.schedule_push()
        except (subprocess.CalledProcessError, EngineCommandError) as exc:
            sanitized_stderr = self._redact(exc.stderr or "")
            logger.error(
                "git_operation_failed path=%s operation=%s command=%s "
                "returncode=%d error=%s",
                path,
                operation,
                exc.cmd,
                exc.returncode,
                log_git_stderr(sanitized_stderr),
            )
        except Exception:
            logger.error(
                "git_operation_failed path=%s operation=%s",
                path,
                operation,
                exc_info=True,
            )

    def _lfs_pull(self, env: dict[str, str] | None = None) -> None:
        """Fetch the content LFS holds for the vault's files, if LFS is enabled.

        Called during lazy init and after successful ff-only pull ticks
        (:meth:`sync_once`) so LFS pointer files are resolved before reads,
        indexing, and git commits.
        Failures are logged at ERROR and never propagated to the caller.
        """
        history = self._engines.engine(self._git_root)
        if not self._git_lfs or not history.keeps_history():
            return
        try:
            output = self._exchange(history.root, env).receive_content()
            logger.info("git_lfs_pull_succeeded")
            if output.strip():
                logger.debug("git_lfs_pull_output output=%s", output.strip())
        except EngineCommandError as exc:
            logger.error(
                "git_lfs_pull_failed command=%s returncode=%d error=%s",
                exc.cmd,
                exc.returncode,
                log_git_stderr(exc.stderr or "", self._token),
            )
        except FileNotFoundError:
            logger.error("git_lfs_pull_failed reason=git_not_found_on_path")

    # ------------------------------------------------------------------
    # Synchronous force-trigger helpers (used by the ``sync_now`` MCP tool)
    # ------------------------------------------------------------------

    @property
    def is_managed(self) -> bool:
        """Whether this strategy owns a managed clone of a remote repository.

        Part of the :class:`~markdown_vault_core.git.interfaces.Syncer` seam
        (#1229): the ``sync_now`` tool gates on it, and did so by reading the
        private attribute before the promotion.
        """
        return self._managed

    def resolve_force_repo(self) -> Path:
        """Return the working tree path used by ``force_*`` methods.

        Returns:
            The configured working tree.

        Raises:
            RuntimeError: When no ``repo_path`` was configured at
                construction time.  The ``force_*`` methods require an
                explicit working tree because they cannot infer one from
                a per-write callback path.
        """
        if self._repo_path is None:
            raise RuntimeError(
                "GitWriteStrategy.force_* requires repo_path to be set at "
                "construction time."
            )
        return self._repo_path

    def current_revision(self, git_root: Path) -> str:
        """Return the revision the vault at *git_root* is at.

        Args:
            git_root: The working tree to read.

        Returns:
            The full revision identifier, or an empty string while the
            history holds no revision yet (#2771).

        Raises:
            NoHistoryError: When the vault keeps no history: it is at no
                revision, and no command is run to find that out.
            subprocess.CalledProcessError: When the engine cannot read it,
                which is what this method's callers are written against.
        """
        self._require_history(git_root, "it is at no revision")
        return self._current_revision(git_root)

    def _current_revision(self, git_root: Path) -> str:
        """Return the revision the history at *git_root* is at.

        What :meth:`current_revision` answers once the vault is known to keep a
        history; the pull and push pipelines, which run only then, ask here.
        A history with no revision yet answers an empty string, which is how
        a result names no revision.

        Raises:
            subprocess.CalledProcessError: When the engine cannot read it.
        """
        try:
            return self._exchange(git_root).current_revision() or ""
        except EngineCommandError as exc:
            raise _as_process_error(exc) from None

    def _require_history(self, path: Path, consequence: str) -> None:
        """Raise when the vault *path* lies in keeps no history.

        Args:
            path: Any path inside the vault.
            consequence: What follows from having no history, for the
                message.

        Raises:
            NoHistoryError: When the vault's engine says it keeps none.
        """
        if not self._history(path).keeps_history():
            raise NoHistoryError(f"This vault keeps no history, so {consequence}.")

    def _recording(self, git_root: Path) -> RecordingPort:
        """Return the engine this vault records its changes through.

        Args:
            git_root: Working-tree root.
        """
        return self._engines.engine(git_root)

    def _exchange(
        self, git_root: Path, env: dict[str, str] | None = None
    ) -> ExchangePort:
        """Return the engine this vault exchanges history through.

        Args:
            git_root: Working-tree root.
            env: The environment the engine's commands run in, typically
                ``self._git_env()`` for the ones that need credentials;
                ``None`` is the server's own.
        """
        return self._engines.engine(git_root, env)

    def _reading(
        self, git_root: Path, env: dict[str, str] | None = None
    ) -> ReadingPort:
        """Return the engine a pull reads the two sides of a conflict through.

        Args:
            git_root: Working-tree root.
            env: The environment the engine's commands run in.
        """
        return self._engines.engine(git_root, env)

    def _is_ancestor(
        self,
        git_root: Path,
        ancestor: str,
        descendant: str,
        *,
        env: dict[str, str] | None = None,
    ) -> bool:
        """Report whether *ancestor* is reachable from *descendant*.

        That is the fast-forward test the pull pipeline needs — the vault
        can advance to the remote tip exactly when HEAD is an ancestor of
        it — so a dry run can classify the divergence without attempting
        the merge (#1292).

        Args:
            git_root: Working-tree root used for git ``-C``.
            ancestor: Commit-ish that may be reachable from *descendant*.
            descendant: Commit-ish to search back from.
            env: Optional GIT_ASKPASS environment.  Both commits are local
                objects here, so no network access is involved.

        Returns:
            ``True`` when *ancestor* is reachable from *descendant* (a SHA
            is its own ancestor).  ``False`` when it is not, and also when
            the engine cannot tell — an unusable answer must not read as
            "a fast-forward is available".
        """
        try:
            return self._exchange(git_root, env).descends(descendant, ancestor)
        except EngineCommandError as exc:
            logger.warning(
                "git_merge_base_failed ancestor=%s descendant=%s exit=%d stderr=%s",
                ancestor,
                descendant,
                exc.returncode,
                log_git_stderr(exc.stderr or "", self._token),
            )
            return False

    def _count_commits_behind(
        self,
        git_root: Path,
        from_sha: str,
        remote_sha: str,
        *,
        env: dict[str, str] | None = None,
        log_prefix: str = "Git force_pull",
    ) -> int:
        """Count the commits *remote_sha* carries that *from_sha* does not.

        On a clone that is purely behind, this is the number of commits
        ``merge --ff-only`` would apply; on a diverged clone it is the
        remote-only half of the divergence.

        Args:
            git_root: Working-tree root used for git ``-C``.
            from_sha: Local HEAD SHA; empty while there is none, and then
                every commit of *remote_sha* counts.
            remote_sha: Remote-tracking tip SHA.
            env: Optional GIT_ASKPASS environment.
            log_prefix: Message prefix identifying the calling entry point.

        Returns:
            The commit count, or ``0`` when git answered with something no
            ``int`` can hold — which is logged as a warning rather than
            raised, so an unusable count does not fail an otherwise fine
            pull.
        """
        try:
            engine = self._exchange(git_root, env)
            return engine.revisions_beyond(remote_sha, from_sha or None)
        except EngineCommandError as exc:
            raise _as_process_error(exc) from None
        except EngineError as exc:
            # The engine counted and answered with no number: it is broken
            # in a way we should surface rather than silently report 0
            # commits.  Fall back to 0 but log loudly.
            logger.warning(
                "git_rev_list_count_parse_failed strategy=%s raw_count=%r "
                "from_sha=%s to_sha=%s",
                log_prefix,
                str(exc),
                from_sha,
                remote_sha,
            )
            return 0

    def _tracking_ref(
        self, git_root: Path, env: dict[str, str] | None = None
    ) -> str | None:
        """Return the engine's name for the remote's line of this history.

        Thin instance wrapper over the exchange port's ``counterpart``.  On
        the git command line that is the verified ref name (e.g.
        ``"origin/main"``), falling back to ``origin/HEAD`` for detached /
        non-tracking checkouts, or ``None`` when neither resolves, so sync
        does not depend on branch tracking being configured.
        """
        return self._exchange(git_root, env).counterpart()

    def force_pull(self, *, dry_run: bool = False) -> PullResult:
        """Pull from ``origin`` synchronously and return a structured result.

        The remote-tracking branch is resolved as ``origin/<current-branch>``
        (see :meth:`_tracking_ref`) so this method works even when branch
        tracking (``@{upstream}``) was never configured on the local clone —
        falling back to ``origin/HEAD`` for a detached checkout.

        Acquires :attr:`_lock` for the duration so the periodic pull loop
        and the per-write commit path cannot race against the fetch /
        merge pipeline.  This blocks writes for the network
        round-trip; that is acceptable for the interactive ``sync_now``
        tool and mirrors what :meth:`sync_once` already does.

        Before the merge it self-quiesces via :meth:`_quiesce_writes`: new
        writes are paused and the deferred-commit queue is drained (best-effort,
        time-bounded) so a write that landed just before the pull is committed
        first and the merge runs on a clean tree (#571). Skipped under
        ``dry_run`` (which only fetches and never touches the working tree).

        Divergent history is detected before the merge (``git merge-base
        --is-ancestor``, #1292) and is integrated away from the served
        files (:meth:`_integrate_diverged`): with no conflict the pull
        records one merge revision, moves the vault to it in one step and
        reports ``"merged"``.  Where the two conflict, the same merge
        revision holds the remote's version at each conflicted path and the
        local version beside it as a ``.conflict-mcp-*`` sibling
        (:func:`~markdown_vault_core.git.conflict.resolve_conflicts`), and
        the pull reports ``"conflicts_kept"`` with
        :attr:`PullResult.applied` ``True``.  A working tree that refuses an
        otherwise available fast-forward fails the pull with nothing moved,
        as ``"blocked_by_unrecorded_changes"`` (#2502), and so does a copy
        on a detached ``HEAD`` or inside an unfinished rebase or merge, as
        ``"not_combined"``, which it is for a divergence too (#2744).

        After a successful HEAD advance — fast-forward, merge or sibling
        resolution — :meth:`_lfs_pull` runs so any LFS pointers in the
        new commits are materialised before the caller sees the working
        tree.

        A strategy built without remote sync — unmanaged / commit-only
        mode, where ``enable_pull`` is ``False`` — has no remote to pull
        from, so this returns ``applied=False`` with outcome
        ``"pull_disabled"`` **before running any git command** (#1128).
        Without that gate the pipeline ran ``git fetch origin`` on a
        remoteless checkout (answering a failed fetch, which reads as
        retryable) and raised ``CalledProcessError`` out of ``current_revision``
        on a vault that is not a git repository at all. ``enable_pull``
        gated only the periodic loop before; it now gates every pull.

        A copy with no revision yet, cloned from a remote that was empty,
        pulls like any other (#2771): ``"up_to_date"`` while the remote
        holds none either, and ``"advanced"`` from an empty
        ``revision_before`` once it does.

        A vault that keeps no history has no other copy to receive from
        (#2748): the pull returns ``applied=False`` with outcome
        ``"no_history"`` and empty revisions.  It runs no command, takes no
        lock, records nothing with the sync-health tracker and logs nothing.

        Args:
            dry_run: When ``True``, runs ``git fetch`` and computes the
                would-be pull without modifying HEAD.  A projection that
                predicts work returns ``applied=False`` with
                ``revisions_received`` set to the count that *would* have been
                pulled; one that finds nothing to pull returns the same
                ``applied=True`` the real call would.

        Returns:
            :class:`PullResult` describing the operation.  See the
            ``outcome`` field for the full enumeration of outcomes.

        Raises:
            RuntimeError: When the strategy was constructed without
                ``repo_path``.
        """
        if not self._enable_pull:
            logger.info(
                "git_pull_disabled strategy=force_pull reason=no_managed_remote"
            )
            return PullResult(
                applied=False,
                revisions_received=0,
                revision_before="",
                revision_after="",
                outcome=PULL_OUTCOME_PULL_DISABLED,
            )
        repo_path = self.resolve_force_repo()
        engine = self._history(repo_path)
        if not engine.keeps_history():
            return _NOTHING_TO_PULL
        # The pipeline works in repository-relative paths, so it runs from the
        # repository root even when the vault sits below it (#2224).
        git_root = engine.root
        result = self._pull_pipeline(git_root, dry_run=dry_run)
        return _with_vault_relative_conflicts(
            result, query._vault_prefix(git_root, repo_path)
        )

    def _pull_pipeline(
        self,
        git_root: Path,
        *,
        dry_run: bool = False,
        entry: _PullEntry = _INTERACTIVE_PULL,
    ) -> PullResult:
        """Run the pull pipeline and record what it says about the remote.

        The one place both pull entry points meet, and so the one place a
        pull that applied reaches the sync-health tracker (#1287); one that
        could not reconcile is reported where it fails, inside this call
        (:meth:`_integration_failed`).  A dry run records
        nothing: it predicts a pull rather than observing one.

        Owns the pull's write quiescing, the strategy-wide lock and the git
        environment, so :meth:`_pull_locked` runs and its outcome is recorded
        without the lock being released in between (PR #1300) — two pulls
        publish in the order they ran.

        Args:
            git_root: Resolved working-tree root.
            dry_run: Fetch and compute the would-be pull without touching
                HEAD.
            entry: The calling entry point: its message prefix, and whether
                it fired on a timer (see :class:`_PullEntry`).

        Returns:
            The :class:`PullResult` the pipeline produced, unchanged.
        """
        env = self._git_env()
        try:
            with self._quiesce_writes(skip=dry_run), self._lock:
                result = self._pull_locked(git_root, env, dry_run=dry_run, entry=entry)
                if not dry_run:
                    self._record_pull(result)
                    self._observe_worktree(git_root)
                return result
        finally:
            self._cleanup_git_env(env)

    def _pull_locked(
        self,
        git_root: Path,
        env: dict[str, str] | None,
        *,
        dry_run: bool = False,
        entry: _PullEntry = _INTERACTIVE_PULL,
    ) -> PullResult:
        """Run the shared fetch → classify → ff-only → merge → sibling pipeline.

        The single implementation behind :meth:`force_pull` (interactive
        ``sync_now`` tool) and :meth:`sync_once` (periodic pull loop) —
        #879: the loop previously carried a diverging re-implementation
        whose post-abort upstream restore had no failure handling.

        **The caller holds :attr:`_lock`** and has quiesced writes —
        :meth:`_pull_pipeline` takes both across this call and the recording
        of the outcome (PR #1300), so two pulls cannot publish their outcomes
        out of order.

        Args:
            git_root: Resolved working-tree root.
            env: The caller's git environment, cleaned up by the caller.
            dry_run: Fetch and project the would-be pull from the same
                classification the real pull acts on, without touching HEAD.
            entry: The calling entry point (``"Git force_pull"`` /
                ``"Git pull"``), and whether it fired on a timer.

        Returns:
            :class:`PullResult`; see :meth:`force_pull` for the outcome
            enumeration.
        """
        log_prefix = entry.log_prefix
        engine = self._exchange(git_root, env)
        from_sha = self._current_revision(git_root)

        # Always fetch first — both dry-run and real-pull need the
        # remote-tracking ref refreshed before comparing SHAs.
        try:
            engine.receive()
        except EngineCommandError as exc:
            # Sanitise the token before logging — fetch is the
            # network-touching subprocess in this method, and git
            # error messages can echo the URL with credentials
            # back at the user.  Mirrors the redaction pattern
            # already used in ``PushScheduler.do_push_safe`` and
            # ``force_push``.
            stderr = self._redact((exc.stderr or "").strip())
            logger.warning(
                "git_fetch_failed strategy=%s error=%s",
                log_prefix,
                log_git_stderr(stderr),
            )
            return PullResult.head_unchanged_failure(
                from_sha, PULL_OUTCOME_REMOTE_UNREACHABLE
            )

        # Resolve the remote-tracking ref (``origin/<branch>``,
        # falling back to ``origin/HEAD`` for a non-tracking or
        # detached checkout) and read its SHA.  An unresolvable ref is no
        # usable remote.
        ref = self._tracking_ref(git_root, env)
        if ref is None:
            return PullResult.head_unchanged_failure(from_sha, PULL_OUTCOME_NO_REMOTE)
        remote_sha = engine.received_revision(ref)

        # Nothing to bring in: the remote holds no revision yet (#2771), its
        # tip *is* HEAD, or it is an ancestor of HEAD because the clone
        # carries unpushed local commits.
        # ``merge --ff-only`` is a no-op success on both, so report HEAD as
        # the SHA it stayed at — naming ``remote_sha`` there made a pull that
        # moved nothing read as a pull that moved HEAD backwards, and made
        # ``sync_now`` reindex for it (#1292).  The SHA equality short-circuit
        # keeps the common case free of a subprocess.
        # A copy with no revision yet has no ancestor to ask about (#2771).
        if (
            remote_sha is None
            or remote_sha == from_sha
            or (from_sha and self._is_ancestor(git_root, remote_sha, from_sha, env=env))
        ):
            return PullResult(
                applied=True,
                revisions_received=0,
                revision_before=from_sha,
                revision_after=from_sha,
                outcome=PULL_OUTCOME_UP_TO_DATE,
            )

        commits_pulled = self._count_commits_behind(
            git_root, from_sha, remote_sha, env=env, log_prefix=log_prefix
        )

        # Classify before predicting or merging: HEAD being an ancestor of the
        # remote tip is exactly the condition ``merge --ff-only`` requires.
        # A dry run that assumed fast-forward reported one for divergences the
        # real pull then refused, which read as benign while writes stranded
        # locally (#1292).
        # Every revision descends from none, so a copy with no revision yet
        # can always advance (#2771).
        can_fast_forward = not from_sha or self._is_ancestor(
            git_root, from_sha, remote_sha, env=env
        )

        if dry_run:
            return PullResult(
                applied=False,
                revisions_received=commits_pulled,
                revision_before=from_sha,
                revision_after=remote_sha,
                outcome=PULL_OUTCOME_WOULD_ADVANCE
                if can_fast_forward
                else PULL_OUTCOME_WOULD_MERGE,
            )

        if not can_fast_forward:
            # Both lines moved on: nothing can simply advance, so the two
            # are integrated.
            return self._integrate_diverged(
                git_root,
                env,
                _Divergence(from_sha, remote_sha, commits_pulled),
                entry,
            )

        # Fast-forward is available on the history; the advance can still be
        # refused: by a copy inside another process's unfinished operation
        # (#2744), or by a working tree the new revisions would overwrite.
        # Nothing was being combined in the second case, which is every
        # failure of the advance itself, so it has a word of its own (#2502).
        try:
            engine.advance(remote_sha)
        except EngineRefusal as refused:
            return self._integration_failed(entry, from_sha, refused)
        except EngineCommandError as ff_exc:
            return self._integration_failed(
                entry, from_sha, ff_exc, PULL_OUTCOME_BLOCKED_BY_UNRECORDED_CHANGES
            )

        # Fast-forward succeeded.  ``remote_sha`` is the new HEAD —
        # no need to re-read it via ``current_revision``.
        self._lfs_pull(env=env)
        return PullResult(
            applied=True,
            revisions_received=commits_pulled,
            revision_before=from_sha,
            revision_after=remote_sha,
            outcome=PULL_OUTCOME_ADVANCED,
        )

    def _integrate_diverged(
        self,
        git_root: Path,
        env: dict[str, str] | None,
        diverged: _Divergence,
        entry: _PullEntry,
    ) -> PullResult:
        """Integrate two lines that both moved on, and move the vault once.

        The engine integrates the two revisions away from the served files.
        Where they conflict, :meth:`_resolve` decides what stands at each
        conflicted path.  The result is recorded as one revision that keeps
        both lines, and the vault advances to it in one step: no recorded
        revision changes, and nothing reaches the served files before that
        step, which writes them as a fast-forward does.

        Nothing moves when the engine refuses or fails, or the policy does
        not decide a conflict: a copy inside another process's unfinished
        operation, an engine that cannot integrate, a conflict that is
        neither two differing files nor a file one side removed, or a
        served file with unrecorded changes the advance would overwrite.
        The revision recorded just before a refused advance stays in the
        store, unreferenced.

        Must be called with :attr:`_lock` already held.

        Args:
            git_root: Working-tree root.
            env: The caller's git environment.
            diverged: The two revisions and what the pull knows of them.
            entry: The calling entry point, which decides the level of the
                line quoting a failure.

        Returns:
            ``"merged"``, or ``"conflicts_kept"`` with the
            siblings as ``conflict_files``, each with ``applied=True`` and
            the number of revisions received; or ``"not_combined"`` or
            ``"unrelated_history"`` with HEAD unchanged.
        """
        engine = self._exchange(git_root, env)
        try:
            integration = engine.integrate(diverged.here, diverged.there)
            resolution = self._resolve(git_root, env, integration, diverged)
            siblings = resolution.siblings
            merged = engine.record_integration(
                integration,
                conflict.conflict_message(siblings)
                if siblings
                else _merge_message(diverged.received),
                Signatory(self._commit_name, self._commit_email),
                resolved=resolution.standing,
            )
            engine.advance(merged)
        except (EngineError, conflict.ConflictNotResolved) as exc:
            return self._integration_failed(entry, diverged.here, exc)
        for sibling in siblings:
            logger.warning(
                "git_conflict_resolved strategy=%s sibling_path=%s",
                entry.log_prefix,
                sibling,
            )
        if siblings:
            logger.info(
                "git_pull_conflicts_resolved strategy=%s revision=%s received=%d "
                "conflict_files=%d",
                entry.log_prefix,
                merged,
                diverged.received,
                len(siblings),
            )
        else:
            logger.info(
                "git_pull_merged strategy=%s revision=%s received=%d",
                entry.log_prefix,
                merged,
                diverged.received,
            )
        self._lfs_pull(env=env)
        return PullResult(
            applied=True,
            revisions_received=diverged.received,
            revision_before=diverged.here,
            revision_after=merged,
            outcome=PULL_OUTCOME_CONFLICTS_KEPT if siblings else PULL_OUTCOME_MERGED,
            conflict_files=siblings,
        )

    def _resolve(
        self,
        git_root: Path,
        env: dict[str, str] | None,
        integration: Integration,
        diverged: _Divergence,
    ) -> conflict.Resolution:
        """Return what the policy decides for *integration*'s conflicts.

        A sibling's name counts as taken when either of the two revisions
        holds a file there.

        Raises:
            conflict.ConflictNotResolved: When the policy does not decide one.
            EngineError: When a side of a conflict cannot be read.
        """
        if not integration.conflicts:
            return conflict.Resolution((), ())
        reading = self._reading(git_root, env)

        def taken(path: str) -> bool:
            return any(
                reading.entry_at(revision, path) is not None
                for revision in (diverged.here, diverged.there)
            )

        return conflict.resolve_conflicts(
            integration.conflicts, reading.read_object, taken, _now()
        )

    def _integration_failed(
        self,
        entry: _PullEntry,
        here: str,
        exc: ValueError,
        outcome: PullOutcome | None = None,
    ) -> PullResult:
        """Log why two lines were not integrated, and report nothing moved.

        The level follows what caused the pull: a loop tick repeats while the
        divergence stands and stays at DEBUG; the words reach the one-time
        sync-health line as its cause either way, and no further: the result
        carries the outcome alone.

        Args:
            entry: The calling entry point.
            here: The revision the vault is at, and stays at.
            exc: The engine's failure or refusal, or the policy's.
            outcome: What the pull reports, where the caller knows better
                than ``"unrelated_history"`` for that refusal and
                ``"not_combined"`` for every other.
        """
        stderr = exc.stderr if isinstance(exc, EngineCommandError) else str(exc)
        detail = self._redact((stderr or "").strip())
        logger.log(
            logging.DEBUG if entry.timer_driven else logging.WARNING,
            "git_integration_failed strategy=%s error=%s",
            entry.log_prefix,
            log_git_stderr(detail) or "(no stderr)",
        )
        if outcome is None:
            outcome = (
                PULL_OUTCOME_UNRELATED_HISTORY
                if isinstance(exc, UnrelatedHistory)
                else PULL_OUTCOME_NOT_COMBINED
            )
        self._health.pull_failed(outcome, detail or None)
        return PullResult.head_unchanged_failure(here, outcome)

    def force_push(self, *, dry_run: bool = False) -> PushResult:
        """Push local commits to ``origin``, recording what the remote said.

        Holds the strategy-wide lock across both the push (:meth:`_push_locked`)
        and the recording of its outcome, so the interactive push feeds the
        same sync-health tracker as the deferred one (#1287) and cannot
        publish out of order against it (PR #1300).  The two observe the same
        remote, so a caller warned about stranded writes stops being warned as
        soon as either of them lands.

        A vault that keeps no history has no revision to publish (#2748):
        the push returns ``applied=False`` with outcome ``"no_history"`` and a
        hint that says so, without running a command, taking the lock or
        recording anything.

        Args:
            dry_run: See :meth:`_push_locked`.

        Returns:
            The :class:`PushResult` the push produced, unchanged.

        Raises:
            RuntimeError: When the strategy was constructed without
                ``repo_path``.
        """
        git_root = self.resolve_force_repo()
        if not self._history(git_root).keeps_history():
            return _NOTHING_TO_PUSH
        with self._lock:
            result = self._push_locked(git_root, dry_run=dry_run)
            self._record_push(result)
            if not dry_run:
                self._observe_worktree(git_root)
        return result

    def _record_push(self, result: PushResult) -> None:
        """Report a push outcome to the sync-health tracker.

        Called with the strategy-wide lock held, so two pushes publish in the
        order they ran (PR #1300).  A push the remote did not take was
        reported where it failed (:meth:`_push_locked`), with its cause; no
        other outcome that is not applied says anything about the remote.
        """
        if result.applied:
            self._health.push_succeeded(
                exchanged=result.outcome == PUSH_OUTCOME_PUBLISHED
            )

    def _record_pull(self, result: PullResult) -> None:
        """Report a pull outcome to the sync-health tracker.

        Called with the strategy-wide lock held, for the reason given on
        :meth:`_record_push`.  A pull that could not reconcile was reported
        where it failed (:meth:`_integration_failed`), with the engine's
        words; no other failure says anything about the remote.
        """
        if result.applied:
            self._health.pull_succeeded()

    def sync_health(self) -> SyncHealth | None:
        """Report uncommitted startup work or known replication failure.

        Read without taking the strategy-wide lock, so a write response never
        blocks behind an in-flight pull.

        Returns:
            A :class:`~markdown_vault_core.git.health.SyncHealth` while the
            clone has uncommitted startup work or a remote failure, otherwise
            ``None``. Startup dirt is rechecked after commits and during
            sync, not by this lock-free read; external repairs become visible
            at the next such operation or restart. Commit-only vaults can
            report startup dirt even though they never try a remote.
        """
        return self._health.snapshot()

    @property
    def synchronizes(self) -> bool:
        """Whether this store pulls from or pushes to a remote at all."""
        return self._enable_pull or self._enable_push

    @property
    def last_synchronized(self) -> datetime.datetime | None:
        """When this copy last held all the other copies had published, in UTC.

        A pull that brought in what there was dates it, and so does a push
        the remote took.  Read without the strategy-wide lock, like
        :meth:`sync_health`.
        """
        return self._health.last_synchronized

    def _push_locked(self, git_root: Path, *, dry_run: bool = False) -> PushResult:
        """Push local commits to ``origin`` synchronously.

        Never force-pushes — the underlying ``git push origin`` is a plain
        fast-forward push.  When the remote has commits the local clone
        has not seen, the push is rejected and the returned
        :class:`PushResult` carries ``outcome="remote_has_newer"`` plus a
        hint pointing at ``sync_now`` in both directions.  The caller is
        expected to reconcile via the pull path and then retry.

        A push the remote did not take is reported to the sync-health tracker
        here, where it is logged (#1330): a failed push with git's own
        redacted stderr, since ``push_failed`` is the bucket for every
        message matching no known marker and alone told an operator the vault
        was stranded but not why; a rejected one with the recovery
        instruction, which already names the problem.  Neither text reaches
        the result, whose ``hint`` the server writes.

        **The caller holds :attr:`_lock`** — :meth:`force_push` takes it
        across this call and the recording of the outcome (PR #1300), so the
        periodic pull loop and the per-write commit + deferred-push pipeline
        cannot race against the synchronous push, and two pushes cannot
        publish their outcomes out of order.  This blocks writes for the
        network round-trip; that is acceptable for the interactive
        ``sync_now`` tool and mirrors :meth:`force_pull`.

        A remote that holds no revision yet takes the first ones like any
        others, with an empty ``remote_revision_before`` (#2771); a copy
        with none to send has nothing to publish.

        ``dry_run`` is a no-op.  Git has no safe local probe for "would
        this push be accepted by the remote": the only authoritative
        check is to actually attempt the push.  Rather than silently
        substitute a misleading approximation, we surface this with
        ``outcome="not_previewable"`` so callers can document the
        limitation.

        Args:
            git_root: The working tree to push from, resolved by the caller.
            dry_run: When ``True``, returns immediately without contacting
                the remote.  See above for the rationale.

        Returns:
            :class:`PushResult` describing the operation.  See the
            ``outcome`` field for the full enumeration of outcomes.
        """
        engine = self._exchange(git_root)
        local_head = self._current_revision(git_root)

        # Resolve the remote-tracking SHA before the push.  Mirrors
        # :meth:`force_pull` — derive ``origin/<branch>`` from the current
        # branch (see :meth:`_tracking_ref`), falling back to
        # ``origin/HEAD`` for a detached checkout, so the lookup does not
        # depend on ``@{upstream}`` tracking being configured.
        ref = self._tracking_ref(git_root)
        if ref is None:
            return PushResult(
                applied=False,
                revisions_published=0,
                remote_revision_before="",
                remote_revision_after="",
                outcome=PUSH_OUTCOME_NO_REMOTE,
                hint=_HINT_NO_REMOTE,
            )
        # Empty for a remote that holds no revision yet (#2771).
        remote_sha_before = engine.received_revision(ref) or ""

        if dry_run:
            # Document the limitation rather than fake a result.
            return PushResult(
                applied=False,
                revisions_published=0,
                remote_revision_before=remote_sha_before,
                remote_revision_after=remote_sha_before,
                outcome=PUSH_OUTCOME_NOT_PREVIEWABLE,
                hint=_HINT_NOT_PREVIEWABLE,
            )

        # No-op: local already matches the remote-tracking SHA, or holds no
        # revision to send (#2771).  We could let `git push` short-circuit
        # on its own, but returning early avoids a subprocess + reads more
        # clearly in logs.
        if not local_head or remote_sha_before == local_head:
            return PushResult(
                applied=True,
                revisions_published=0,
                remote_revision_before=remote_sha_before,
                remote_revision_after=remote_sha_before,
                outcome=PUSH_OUTCOME_NOTHING_TO_PUBLISH,
            )

        # Count commits between remote and local.  When the local
        # branch is strictly ahead this is the count `git push` will
        # send; when histories diverge `git push` would reject the
        # push as non-fast-forward and the count is best-effort.
        try:
            commits_pushed = engine.revisions_beyond(
                local_head, remote_sha_before or None
            )
        except EngineCommandError as exc:
            raise _as_process_error(exc) from None
        except EngineError as exc:
            logger.warning(
                "git_rev_list_count_parse_failed strategy=force_push "
                "raw_count=%r from_sha=%s to_sha=%s",
                str(exc),
                remote_sha_before,
                local_head,
            )
            commits_pushed = 0

        # Use the strategy's git env so token-based HTTPS auth works
        # through the same GIT_ASKPASS mechanism the deferred-push
        # path uses.  Cleaned up in the finally block below.
        env = self._git_env()
        try:
            try:
                self._exchange(git_root, env).publish()
            except EngineCommandError as exc:
                # Redact token if it leaked into stderr.  Mirrors the
                # sanitisation in :meth:`_do_push_safe`.
                stderr = self._redact((exc.stderr or "").strip())

                # Detect the specific non-fast-forward case so the
                # caller can route to sync_now(direction='pull').  The
                # classification lives in one place (#1287) so the
                # deferred push reads the same stderr the same way.
                if push_failure_reason(stderr) == PUSH_OUTCOME_REMOTE_HAS_NEWER:
                    logger.warning(
                        "git_push_rejected_non_fast_forward strategy=force_push "
                        "local_sha=%s remote_sha=%s",
                        local_head,
                        remote_sha_before,
                    )
                    self._health.push_failed(
                        PUSH_OUTCOME_REMOTE_HAS_NEWER, _REJECTED_CAUSE
                    )
                    return PushResult(
                        applied=False,
                        revisions_published=0,
                        remote_revision_before=remote_sha_before,
                        remote_revision_after=remote_sha_before,
                        outcome=PUSH_OUTCOME_REMOTE_HAS_NEWER,
                        hint=_HINT_REMOTE_HAS_NEWER,
                    )

                logger.error(
                    "git_push_failed strategy=force_push error=%s",
                    log_git_stderr(stderr),
                )
                self._health.push_failed(
                    PUSH_OUTCOME_FAILED, stderr[:200] or "git push exited non-zero"
                )
                return PushResult(
                    applied=False,
                    revisions_published=0,
                    remote_revision_before=remote_sha_before,
                    remote_revision_after=remote_sha_before,
                    outcome=PUSH_OUTCOME_FAILED,
                    hint=_HINT_FAILED,
                )
        finally:
            self._cleanup_git_env(env)

        # Push succeeded — remote now matches local HEAD.
        return PushResult(
            applied=True,
            revisions_published=commits_pushed,
            remote_revision_before=remote_sha_before,
            remote_revision_after=local_head,
            outcome=PUSH_OUTCOME_PUBLISHED,
        )

    def sync_once(self, repo_path: Path, *, timer_driven: bool = False) -> bool:
        """Fetch and update once, returning True if HEAD advanced.

        Thin adapter over :meth:`_pull_pipeline` (#879) — the periodic
        pull loop and the interactive ``sync_now`` tool now share one
        fetch → classify → ff-only → merge → sibling implementation, so the loop
        gets the pipeline's conflict handling: both sides integrated away
        from the served files, and nothing moved when that fails.

        The pipeline self-quiesces before the merge via
        :meth:`_quiesce_writes` (pause new writes + drain the
        deferred-commit queue, best-effort/time-bounded) so a write
        racing the periodic pull is committed first and the merge runs
        on a clean tree (#571). The pause is held for the whole fetch +
        merge — including the network round-trip — so MCP writes block
        for the pull's duration; acceptable for a periodic background
        pull (default every 600 s) and a fast fetch.

        Args:
            repo_path: The vault directory; its git root is resolved once.
            timer_driven: ``True`` from the pull loop, whose tick repeats
                while a divergence stands, so the line quoting a failed
                integration logs at DEBUG rather than WARNING (#1362).  The
                startup sync leaves it ``False``: one attempt, caused.
        """
        if self._closed or not self._enable_pull:
            return False

        engine = self._history(repo_path)
        if not engine.keeps_history():
            return False
        git_root = engine.root

        with self._lock:
            self._observe_worktree(git_root)
        try:
            # Pre-check the remote-tracking ref (local ref inspection, no
            # network) so a remoteless checkout skips at INFO level rather
            # than surfacing the pipeline's fetch-failed WARNING on every
            # loop tick.
            if self._tracking_ref(git_root, None) is None:
                logger.info(
                    "git_tracking_ref_unresolved context=sync_once action=skip_fetch"
                )
                return False
            result = self._pull_pipeline(
                git_root, entry=_LOOP_PULL if timer_driven else _STARTUP_PULL
            )
        except FileNotFoundError:
            logger.info(
                "git_binary_missing context=sync_once action=pull_loop_disabled"
            )
            return False
        except subprocess.CalledProcessError as exc:
            logger.warning(
                "git_command_failed context=sync_once error=%s",
                log_git_stderr(exc.stderr or "", self._token),
            )
            return False

        return result.applied and result.revision_after != result.revision_before

    def set_commit_observer(self, observer: Callable[[str, str], None]) -> None:
        """Wire a callable told about every commit of the server's own writes.

        Called with ``(parent, new_head)`` from inside :attr:`_lock`, after a
        write or batch commit moved HEAD, so no pull can land between the two
        reads.  The owner uses it to know that the index already holds what
        the commit records (#1532).  The observer must not call back into
        this strategy: the lock is held.

        Args:
            observer: Receives the HEAD before and after the commit.
        """
        self._commit_observer = observer

    @contextlib.contextmanager
    def _observed_commit(self, git_root: Path) -> Iterator[None]:
        """Report the HEAD move of the commit run inside this block.

        The caller holds :attr:`_lock`.  A HEAD that cannot be read on either
        side skips the report: the observer then treats the new HEAD as
        unexplained, which costs a reindex rather than hiding a change.
        A completed commit also rechecks outstanding startup dirt.
        A block that raises is not reported, even if HEAD moved: the move
        cannot be attributed to it, so the next reconciliation reindexes.
        """
        observer = self._commit_observer
        parent = self._try_head_sha(git_root) if observer is not None else None
        yield  # NOSONAR(S9152) Failed blocks must skip observation.
        if self._worktree_wanted:
            self._observe_worktree(git_root)
        if observer is None or parent is None:
            return
        new_head = self._try_head_sha(git_root)
        if new_head is not None and new_head != parent:
            observer(parent, new_head)

    def _try_head_sha(self, git_root: Path) -> str | None:
        """Return HEAD, or ``None`` when git cannot read it (e.g. no commit)."""
        try:
            return self._current_revision(git_root) or None
        except (subprocess.CalledProcessError, OSError):
            return None

    def set_write_quiescer(
        self,
        pause_writes: Callable[[], contextlib.AbstractContextManager[None]],
        drain_writes: Callable[[], bool],
    ) -> None:
        """Wire the write-quiescing callables used before a pull (#571).

        Called once by the owner (``Vault``) after the write-callback
        dispatcher exists, so both the interactive ``force_pull`` and the
        periodic ``sync_once`` can pause new writes and drain pending commits
        before the merge — independent of whether the periodic pull loop is
        started.

        Args:
            pause_writes: Context manager that blocks new file mutations while
                held (acquires the shared file-write lock).
            drain_writes: Blocks until all already-queued write callbacks have
                been committed; returns ``True`` when the queue drained (or
                there was nothing to drain), ``False`` if it did not finish or
                the dispatcher worker has died.
        """
        self._pause_writes = pause_writes
        self._drain_writes = drain_writes

    @contextlib.contextmanager
    def _quiesce_writes(self, *, skip: bool = False) -> Iterator[None]:
        """Pause new writes and drain pending commits for the duration.

        Enters ``pause_writes`` (blocking new writes + their callback enqueues),
        drains the queued commits, then yields so the caller's merge runs on a
        clean working tree. If the drain does not complete, logs a WARNING and
        proceeds anyway — a stalled drain must never block the pull; the worst
        case is the pre-fix dirty-tree churn for the still-pending commit. No-op
        when ``skip`` is set (e.g. a dry-run pull) or when no quiescer was wired
        (standalone / tests).

        DEADLOCK INVARIANT: the drain runs *before* the caller acquires
        ``self._lock`` (callers use ``with self._quiesce_writes(...), self._lock:``,
        which enters this context manager first). The drain blocks on the
        dispatcher worker, whose commit path acquires ``self._lock`` — so the
        caller must NOT already hold ``self._lock`` here, and the write callback
        must NEVER acquire the file-write lock that ``pause_writes`` holds.
        Reverse either and a pull with a pending commit deadlocks.
        """
        if skip or self._pause_writes is None or self._drain_writes is None:
            yield
            return
        with self._pause_writes():
            if not self._drain_writes():
                logger.warning("git_write_queue_drain_incomplete action=proceed_anyway")
            yield

    def start(
        self,
        *,
        repo_path: Path,
        pull_interval_s: int,
        on_pull: Callable[[], object] | None = None,
        on_tick: Callable[[], object] | None = None,
    ) -> None:
        """Inspect startup changes and start a periodic fetch + ff-only loop.

        Uncommitted startup work is reported even when pulling or the loop
        is disabled. A closed strategy performs neither operation.

        Args:
            repo_path: The vault directory; its git root is resolved once.
            pull_interval_s: Seconds between ticks; non-positive disables the
                loop.
            on_pull: Called, with writes paused, after a tick whose pull
                advanced HEAD.
            on_tick: Called after every tick, whether or not HEAD moved and
                without pausing writes, so the owner can retry work a failed
                ``on_pull`` left undone (#1532).
        """
        if self._closed:
            return
        self.validate_startup(repo_path)
        if not self._enable_pull or pull_interval_s <= 0:
            return

        engine = self._history(repo_path)
        if not engine.keeps_history():
            return
        git_root = engine.root

        # Guard: do not start the loop if no remote-tracking ref resolves.
        # This check is intentionally independent of the sync_once() call in
        # sync_from_remote_before_index() — start() may be called even when
        # the startup sync was skipped (pull_interval_s changed at runtime,
        # or Vault.start() called directly by library users).  The double
        # check is harmless (costs one git subprocess) and avoids noisy
        # "no remote ref" logs on every tick.
        env = None
        try:
            env = self._git_env()
            if self._tracking_ref(git_root, env) is None:
                logger.info(
                    "git_tracking_ref_unresolved context=start action=pull_loop_disabled"
                )
                return
        except FileNotFoundError:
            logger.info("git_binary_missing context=start action=pull_loop_disabled")
            return
        finally:
            self._cleanup_git_env(env)

        with self._lock:
            if self._pull_thread is not None and self._pull_thread.is_alive():
                return
            self._pull_repo_path = repo_path
            self._pull_interval_s = pull_interval_s
            self._on_pull = on_pull
            self._on_tick = on_tick
            self._pull_stop.clear()
            self._pull_thread = threading.Thread(
                target=self._pull_loop, name="GitPullLoop", daemon=True
            )
            self._pull_thread.start()

    def _pull_loop(self) -> None:
        repo_path = self._pull_repo_path
        if repo_path is None:
            return

        while not self._pull_stop.is_set():
            try:
                did_advance = self.sync_once(repo_path, timer_driven=True)
                if did_advance and self._on_pull is not None:
                    pause = self._pause_writes
                    if pause is None:
                        self._on_pull()
                    else:
                        with pause():
                            self._on_pull()
                if self._on_tick is not None:
                    self._on_tick()
                self.retry_pending_push()
            except Exception:
                logger.exception("git_pull_loop_tick_failed")
            # Wait until the next interval, or stop early.
            if self._pull_stop.wait(timeout=self._pull_interval_s):
                break

    def retry_pending_push(self) -> None:
        """Push what a write left pending, after a pull has run.

        The pull loop calls this at the end of every tick (#957) and a
        webhook delivery calls it after its pull (#2506): a pull that merged
        the remote's commits is what lets a push the remote rejected as
        behind go through.  :meth:`PushScheduler.do_push` does nothing when
        no push is pending or the vault keeps no history, and this does
        nothing when pushing is off.  The attempt is marked as a retry, so
        one that keeps failing logs at DEBUG and not once per pull (#1330);
        sync health records either outcome.  It never raises for a push the
        remote refuses.
        """
        if self._enable_push:
            self._push_scheduler.do_push_safe(retry=True)

    def stop(self) -> None:
        """Stop the pull loop thread if it is running."""
        with self._lock:
            thread = self._pull_thread
            if thread is None:
                return
            self._pull_stop.set()
        # Do not block indefinitely on shutdown.
        thread.join(timeout=5.0)
        with self._lock:
            if self._pull_thread is thread:
                self._pull_thread = None

    def flush(self) -> None:
        """Block until any pending push completes.

        Cancels the idle timer and pushes immediately if there are
        pending local commits.  Thin delegation to
        :meth:`PushScheduler.flush`, which owns the timer/pending-flag
        mechanics (#893).
        """
        self._push_scheduler.flush()

    def close(self) -> None:
        """Cancel timer, flush pending push, mark strategy as closed.

        Sequencing: mark closed first (new writes become no-ops), stop the
        periodic pull thread, then flush the push scheduler so the final
        push happens with no pull tick racing it.
        """
        self._closed = True
        self.stop()
        self.flush()

    # ------------------------------------------------------------------
    # Read-only git history query methods
    # ------------------------------------------------------------------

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
        """Return commits that touched *path* (or the whole vault).

        Args:
            repo_path: Path inside the git repository (used to locate the root).
            path: Absolute path of the file (or directory, when *is_dir*) to
                filter on, or ``None`` for the entire vault.
            is_dir: When ``True``, scope history to *path*'s subtree instead of
                treating it as a single file (see :func:`query.get_file_history`).
            since: Passed as ``--since`` to ``git log`` (ISO 8601 or git date
                expression such as ``"1 week ago"``).  ``None`` disables the
                filter.
            limit: Maximum number of commits to return (capped at 100).
            until: Passed as ``--until`` to ``git log`` (same format as
                *since*).  ``None`` disables the filter.  When both *since*
                and *until* are given the window is bounded on both sides,
                inclusive at both endpoints (git's ``--since`` / ``--until``
                semantics: a commit whose committer date equals either
                boundary is included).

        Returns:
            List of :class:`HistoryEntry` ordered from newest to oldest.

        Raises:
            ValueError: If ``git log`` exits non-zero; git accepts any
                ``since`` / ``until`` text without complaint, so a bad date
                never causes it.
        """
        return query.get_file_history(
            self._ensure_git_root(repo_path),
            repo_path,
            path,
            since,
            limit,
            until,
            token=self._token,
            username=self._username,
            is_dir=is_dir,
            engines=self._engines,
        )

    @staticmethod
    def _resolve_path_at_ref(
        git_root: Path,
        ref: str,
        cur_rel: str,
        env: dict[str, str] | None,
    ) -> str | None:
        """Return the path *cur_rel* had at *ref* via rename detection, else None."""
        return query.resolve_path_at_ref(git_root, ref, cur_rel, env)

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
        """Return a unified diff of *path* from *ref* to HEAD.

        Exactly one of *ref* or *since_timestamp* must be supplied.  When
        *since_timestamp* is given, it is resolved via
        ``git rev-list --before=<ts> -1 HEAD`` to the most recent commit at
        or before that instant.  Boundary is **inclusive**: a commit whose
        committer date equals *since_timestamp* IS the resolved ref.

        Args:
            repo_path: Path inside the git repository.
            path: Absolute path of the file to diff.
            ref: The git ref (SHA or expression) to diff from.  Mutually
                exclusive with *since_timestamp*.
            per_revision: When ``False``, return a single unified diff string.
                When ``True``, return one :class:`RevisionDiff` per intervening
                commit.
            since_timestamp: ISO 8601 datetime string resolved to a commit SHA
                via ``git rev-list --before``.  Mutually exclusive with *ref*.
            limit: When *per_revision* is ``True``, cap the number of commits
                walked to the *limit* most recent ones (clamped to
                ``[1, 100]``).  Ignored when *per_revision* is ``False``.
                ``None`` means unbounded (still capped by the underlying
                ``ref..HEAD`` range).
            summarize_binary: When True and the file is binary, return a
                ``--stat`` summary instead of a patch (#342).

        Returns:
            A unified diff string when *per_revision* is ``False``, or a list of
            :class:`RevisionDiff` when *per_revision* is ``True``.

        Raises:
            InvalidRequestError: If *ref* names no commit in this repository.
            ValueError: If a git subprocess exits non-zero for any other
                reason.
        """
        return query.get_file_diff(
            self._ensure_git_root(repo_path),
            path,
            ref,
            per_revision,
            since_timestamp,
            limit,
            token=self._token,
            username=self._username,
            summarize_binary=summarize_binary,
            engines=self._engines,
        )

    def get_file_at_ref(self, query_: RevisionQuery) -> RevisionContent:
        """Return a note's content as it stood at a revision (#1137).

        Resolution is by note identity, walked out of git's own add and rename
        records; where those records do not reach the revision asked for, this
        raises rather than returning another note's content.

        Args:
            query_: The note, revision, and read cap being asked for.

        Returns:
            The content and the path the note carried at that revision.

        Raises:
            InvalidRequestError: If the vault is not git-backed, the revision
                is not a commit or not an ancestor of HEAD, the note's identity
                cannot be traced to it, or the content is over the read cap.
            DocumentUnreadableError: If the content there is not valid UTF-8,
                or is a Git LFS pointer.
            ValueError: If git itself fails.
        """
        return query.get_file_at_ref(
            self._ensure_git_root(query_.repo_path),
            query_,
            token=self._token,
            username=self._username,
            engines=self._engines,
        )

    def absent_at_ref(
        self, repo_path: Path, path: str, ref: str
    ) -> InvalidRequestError:
        """Return the refusal :meth:`get_file_at_ref` gives a path git never recorded.

        Git is asked about *ref* only, never about *path* (#2686).

        Args:
            repo_path: The vault root.
            path: Vault-relative path, never resolved.
            ref: The revision asked for.

        Returns:
            The "not present at revision" refusal for *path*.

        Raises:
            InvalidRequestError: If the vault is not git-backed, or *ref* is
                not a commit or not an ancestor of HEAD.
            ValueError: If git itself fails.
        """
        return query.absent_at_ref(
            self._ensure_git_root(repo_path),
            repo_path,
            path,
            ref,
            token=self._token,
            username=self._username,
            engines=self._engines,
        )

    def require_diff_base(self, repo_path: Path, ref: str) -> None:
        """Refuse a diff base as :meth:`get_file_diff` does, naming no path (#2686).

        Args:
            repo_path: Path inside the git repository.
            ref: The caller's diff base.

        Raises:
            InvalidRequestError: If *ref* names no commit in this repository.
            ValueError: If git fails for another reason.
        """
        query.require_diff_base(
            self._ensure_git_root(repo_path),
            ref,
            token=self._token,
            username=self._username,
            engines=self._engines,
        )

    def committed_revision(self, repo_path: Path, path: Path) -> str | None:
        """Return the commit whose stored content for *path* is what is on disk.

        Args:
            repo_path: Path inside the git repository.
            path: Absolute path of the note.

        Returns:
            The commit SHA, or ``None`` when the note has no commit yet, the
            working copy has moved on from its newest one, or git cannot be
            consulted.
        """
        return query.committed_revision(
            self._ensure_git_root(repo_path),
            path,
            token=self._token,
            username=self._username,
            engines=self._engines,
        )


_GIT_IDENTITY_UNSAFE = re.compile(r"[\r\n<>]")


def _as_process_error(exc: EngineCommandError) -> subprocess.CalledProcessError:
    """Return *exc* as the error the sync entry points have always let out.

    The callers of ``current_revision``, ``force_pull`` and ``force_push`` outside
    this package catch :class:`subprocess.CalledProcessError`.  A vault
    that keeps no history never gets here: those entry points answer it
    before any engine command is asked for.
    """
    # The port types the command as whatever the engine ran.
    cmd: Any = exc.cmd
    return subprocess.CalledProcessError(exc.returncode, cmd, stderr=exc.stderr)


def _sanitize_git_identity(value: str) -> str:
    """Strip characters that break git commit-object header parsing.

    Git commit objects use line-based headers; a newline or carriage return in
    an author/committer field can inject additional header lines.  Angle
    brackets break the ``Name <email>`` format git expects.  OIDC claim values
    are user-influenceable at the IdP, so sanitization is required before
    interpolating them into the ``--author`` string.
    """
    return _GIT_IDENTITY_UNSAFE.sub("", value)


def _stage_and_commit(  # noqa: PLR0913, RUF100 -- flat keywords its callers pass
    git_root: Path,
    path: Path,
    operation: WriteOperation,
    *,
    old_path: Path | None = None,
    commit_name: str = GitWriteStrategy.DEFAULT_COMMIT_NAME,
    commit_email: str = GitWriteStrategy.DEFAULT_COMMIT_EMAIL,
    author_name: str | None = None,
    author_email: str | None = None,
    written_bytes: bytes | None = None,
    engine: RecordingPort | None = None,
) -> None:
    """Record a single file change as a commit of its own (no push).

    Args:
        git_root: Git repository root.
        path: Absolute path to the changed file.  For a rename, the *new*
            path.
        operation: The write operation type.
        old_path: For a rename, the absolute path the file moved from.
            The commit is then scoped to exactly *old_path* and *path* (#894).
            ``None`` falls back to a repository-wide ``git add -u``, which
            sweeps unrelated tracked modifications into the commit.
        commit_name: Git committer name (overrides git config).
        commit_email: Git committer email (overrides git config).
        author_name: Git author name override.  Falls back to *commit_name*
            when ``None``.  Evaluated independently of *author_email*: when
            only one field is provided, the other is taken from the committer
            identity, producing a mixed ``--author`` string.
        author_email: Git author e-mail override.  Falls back to *commit_email*
            when ``None``.  Both values are sanitized (``\\r``, ``\\n``,
            ``<``, ``>`` stripped) before being interpolated into the
            ``--author`` string to prevent commit-object header injection.
        written_bytes: The bytes the write stored, which are what the commit
            holds; ``None`` has the engine read the file as it is now.
        engine: The engine to record through; ``None`` asks the package's
            default builder for the one at *git_root*.
    """
    _record_write(
        GIT_COMMAND_LINE.engine(git_root) if engine is None else engine,
        (path, operation, old_path),
        _CommitIdentity(commit_name, commit_email, author_name, author_email),
        written_bytes,
    )


class _WrittenItem(NamedTuple):
    """A batch item together with the bytes its write stored.

    The first four fields are a
    :data:`~markdown_vault_core.types.WriteBatchItem`'s, in its order.
    """

    path: Path
    operation: WriteOperation
    old_path: Path | None
    principal: Principal | None
    written_bytes: bytes | None


def _with_written_bytes(
    items: Sequence[WriteBatchItem], written_bytes: Sequence[bytes | None] | None
) -> Sequence[WriteBatchItem | _WrittenItem]:
    """Pair each batch item with the bytes its write stored.

    Args:
        items: The group's writes.
        written_bytes: One entry per item, or ``None`` when none were
            supplied; the items are then returned as they are.

    Returns:
        The items, each carrying its bytes where they were supplied.

    Raises:
        ValueError: If *written_bytes* is not as long as *items*.
    """
    if written_bytes is None:
        return items
    return [
        _WrittenItem(*item, data)
        for item, data in zip(items, written_bytes, strict=True)
    ]


def _accept(
    engine: RecordingPort,
    write: tuple[Path, WriteOperation, Path | None],
    written_bytes: bytes | None = None,
) -> Accepted | None:
    """Hand one write to *engine* as a change, and say when a rename had nothing.

    Args:
        engine: The engine that records the change.
        write: The absolute path the write landed on (the *new* path on a
            rename), its operation and, for a rename, the absolute path the
            file moved from.
        written_bytes: The bytes the write stored, or ``None``. They travel
            on a put and on a move; a remove has none.

    Returns:
        The engine's receipt, or ``None`` when it had nothing to record.

    Raises:
        EngineError: When the engine cannot take the change on.
    """
    path, operation, old_path = write
    if operation == "delete":
        change = PendingChange("remove", path)
    elif operation == "rename":
        change = PendingChange("move", path, old_path, written_bytes)
    else:
        change = PendingChange("put", path, content=written_bytes)
    accepted = engine.accept(change)
    if accepted is None and operation == "rename":
        logger.debug("git_stage_rename_noop path=%s", path)
    return accepted


def _record_write(
    engine: RecordingPort,
    write: tuple[Path, WriteOperation, Path | None],
    identity: _CommitIdentity,
    written_bytes: bytes | None = None,
) -> None:
    """Record one write as a revision of its own, named after its path.

    No revision is recorded for a write the engine has nothing to record
    for, or for one that changes nothing already recorded.

    Args:
        engine: The engine that records the revision.
        write: The absolute path the write landed on, its operation and, for
            a rename, the absolute path the file moved from.
        identity: Committer and author identity for the revision.
        written_bytes: The bytes the write stored, or ``None``.

    Raises:
        EngineError: When the engine cannot take the write on or record it.
    """
    path, operation, old_path = write
    git_root = engine.root
    accepted = _accept(engine, write, written_bytes)
    if accepted is None:
        return

    try:
        rel_path = path.relative_to(git_root)
    except ValueError:
        rel_path = path

    # Record nothing when the write changes nothing recorded (identical content).
    if not engine.differs([accepted]):
        logger.debug("git_nothing_staged path=%s operation=%s", rel_path, operation)
        return

    _record_accepted(
        engine,
        [accepted],
        _write_subject(git_root, path, operation, old_path),
        identity,
    )

    logger.info("git_committed path=%s operation=%s", rel_path, operation)


def _write_subject(
    git_root: Path, path: Path, operation: WriteOperation, old_path: Path | None = None
) -> str:
    """Format a note's operation and paths, including a known rename source."""
    with contextlib.suppress(ValueError):
        path = path.relative_to(git_root)
    if operation == "rename" and old_path is not None:
        with contextlib.suppress(ValueError):
            old_path = old_path.relative_to(git_root)
        return f"rename: {old_path} -> {path}"
    return f"{operation}: {path}"


def _folder_subject_path(path: Path, root: Path | None = None) -> str:
    """Render a root repo-relative (absolute outside *root*), one line, quoted if odd."""
    name = str(path.relative_to(root) if root and path.is_relative_to(root) else path)
    if (
        name != name.strip()
        or " -> " in name
        or not name.isprintable()
        or any(c in '\\"' for c in name)
    ):
        return json.dumps(name, ensure_ascii=not name.isprintable())
    return name


@dataclass(frozen=True, slots=True)
class _CommitIdentity:
    """Committer and author identity for one commit.

    Grouped into an object because the four fields travel together through
    every commit path, and passing them individually puts both helpers past
    the five-parameter ceiling.

    Attributes:
        commit_name: Git committer name (overrides git config).
        commit_email: Git committer email (overrides git config).
        author_name: Git author name override, or ``None`` for the committer.
        author_email: Git author email override, or ``None`` for the committer.
    """

    commit_name: str
    commit_email: str
    author_name: str | None = None
    author_email: str | None = None


def _record_batch(
    engine: RecordingPort,
    items: Sequence[WriteBatchItem | _WrittenItem],
    tool_name: str,
    identity: _CommitIdentity,
    primary_paths: frozenset[Path] | None = None,
) -> None:
    """Record every write of one group as one revision.

    Each item is handed to the engine on its own, as a single write is, so a
    batch never widens what one write records.  An item the engine fails on
    is logged and left out; the rest are still recorded.  Only the revision
    is shared, along with the no-change check that guards it (#1249, #1273).

    A one-item batch without folder provenance delegates to
    :func:`_record_write`, so the commit subject stays that file's own
    path rather than becoming the pathless ``"write: 1 file"``; *tool_name*
    is unused on that branch.

    Args:
        engine: The engine that records the revision.
        items: The group's writes, in the order they were fired, each
            with the bytes it stored where they were supplied.
        tool_name: The group's label, used as the commit subject
            when the batch holds more than one write without a single primary.
        identity: Committer and author identity for the commit.
        primary_paths: Optional primary-write provenance. A sole primary path
            with one staged item names the subject; all items enter the commit.

    Raises:
        EngineError: When the engine cannot record the revision.
    """
    folder_move = current_folder_move()
    if len(items) == 1 and folder_move is None:
        # A single-file call is the overwhelmingly common one, and #1264 is
        # explicit that per-file granularity is right for it. Delegating keeps
        # its commit subject the path ("write: notes/one.md") rather than the
        # pathless "write: 1 file", and keeps one copy of that subject format.
        _record_write(engine, items[0][:3], identity, _written_bytes(items[0]))
        return

    git_root = engine.root
    staged = 0
    primary: list[tuple[Path, WriteOperation, Path | None]] = []
    accepted: list[Accepted] = []
    for item in items:
        path, operation, old_path = item[:3]
        try:
            receipt = _accept(engine, item[:3], _written_bytes(item))
        except EngineError:
            # One unstageable path must not cost the rest of the batch its
            # commit — the files are already written to disk either way.
            logger.error(
                "git_stage_failed path=%s op=%s", path, operation, exc_info=True
            )
            continue
        if receipt is None:
            continue
        staged += 1
        accepted.append(receipt)
        # A path fired twice (a renamed note rewriting its own self-link) is
        # still one primary write; its first item, the rename, names it.
        if (
            primary_paths is not None
            and path in primary_paths
            and all(seen != path for seen, _op, _old in primary)
        ):
            primary.append((path, operation, old_path))
    if staged == 0:
        logger.debug("git_batch_nothing_staged tool=%s count=%s", tool_name, len(items))
        return

    # Record nothing when the batch changes nothing recorded (identical bytes).
    if not engine.differs(accepted):
        logger.debug("git_batch_no_diff tool=%s", tool_name)
        return

    noun = "file" if staged == 1 else "files"
    subject = f"{tool_name}: {staged} {noun}"
    if folder_move is not None:
        old_dir, new_dir = folder_move
        old_name = _folder_subject_path(old_dir, git_root)
        new_name = _folder_subject_path(new_dir, git_root)
        subject = f"{tool_name}: {old_name} -> {new_name}"
    elif primary_paths is not None and len(primary_paths) == len(primary) == 1:
        path, operation, old_path = primary[0]
        subject = _write_subject(git_root, path, operation, old_path)
    _record_accepted(engine, accepted, subject, identity)
    logger.info("git_batch_committed tool=%s files=%s", tool_name, staged)


def _written_bytes(item: WriteBatchItem | _WrittenItem) -> bytes | None:
    """Return the bytes a batch item's write stored, when it carries them."""
    return item.written_bytes if isinstance(item, _WrittenItem) else None


def _record_accepted(
    engine: RecordingPort,
    accepted: Sequence[Accepted],
    subject: str,
    identity: _CommitIdentity,
) -> None:
    """Record the accepted changes as one revision, under the resolved identity.

    Extracted so the single-write and batched commit paths share one copy of
    the identity resolution; the sanitisation below is a commit-object header
    injection guard, and two copies could drift apart silently.

    Args:
        engine: The engine that records the revision.
        accepted: The engine's receipts for the changes the revision holds.
        subject: The revision's message.
        identity: Committer and author identity for the revision.

    Raises:
        EngineError: When the engine cannot record the revision.
    """
    commit_name = identity.commit_name
    commit_email = identity.commit_email
    author_name = identity.author_name
    author_email = identity.author_email
    # Build author string when per-request identity differs from committer.
    # Sanitize both sides of the comparison so a commit_name that itself
    # contains stripped chars (e.g. angle brackets) doesn't trigger a
    # spurious --author when no OIDC author is configured, and so a claim
    # that sanitizes to the same value as the committer is treated as equal.
    eff_author_name = _sanitize_git_identity(
        author_name if author_name is not None else commit_name
    )
    eff_author_email = _sanitize_git_identity(
        author_email if author_email is not None else commit_email
    )
    san_commit_name = _sanitize_git_identity(commit_name)
    san_commit_email = _sanitize_git_identity(commit_email)
    if author_name is not None and eff_author_name != author_name:
        logger.debug(
            "git_identity_sanitized field=author_name original=%s sanitized=%s",
            author_name,
            eff_author_name,
        )
    if author_email is not None and eff_author_email != author_email:
        logger.debug(
            "git_identity_sanitized field=author_email original=%s sanitized=%s",
            author_email,
            eff_author_email,
        )
    author: Signatory | None = None
    if eff_author_name != san_commit_name or eff_author_email != san_commit_email:
        author = Signatory(eff_author_name, eff_author_email)
    engine.record(accepted, subject, Signatory(commit_name, commit_email), author)
