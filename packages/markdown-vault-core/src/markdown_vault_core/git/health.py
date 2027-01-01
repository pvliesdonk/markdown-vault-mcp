"""Whether a syncing clone is still reaching its remote (#1287).

A clone whose pushes are being rejected keeps accepting writes: the commit
lands, ``read`` serves it back, and every signal available to the caller says
the write succeeded.  The commits are real but they never leave the host, so
an agent whose only route to the repository is this server believes it saved
work it did not save.

:class:`SyncHealthTracker` is the one place that remembers whether the clone
is reaching its remote and whether startup found uncommitted files. The git
layer feeds it working-tree observations and the outcome of every push and
pull; the MCP write path reads :meth:`SyncHealthTracker.snapshot` and, while
the clone is unsynced, says so on the write's own result.  It also dates the
last exchange that left this copy holding all the other copies had published
(#3246), which a pull that cannot reach the remote leaves standing.

Two properties matter for how it is used:

* **Reads are lock-free.** The snapshot is one immutable object swapped
  atomically, never assembled by the reader.  The strategy-wide lock is held
  across a whole fetch + merge, so reading health under it would make every
  write response block behind a pull.
* **The log records transitions, not cycles.** Entering the unsynced state
  logs once at ERROR, with the cause git gave, and recovery once at INFO.
  Startup dirt logs separately at WARNING and its clearance at INFO.
  The repeating per-cycle warning is what let the incident in #1287 run for
  hours unnoticed.  Push attempts that a write, a flush, or startup caused
  are the exception (#1330): each is one attempt per cause, so its rejection
  line repeats once per burst of writes and is the evidence that retries are
  happening.  A pull that ``sync_now`` caused is treated the same way: when
  its merge is refused or fails, git's words log at WARNING (#1362).  The pull loop's
  timer-driven retry of a pending push stays at DEBUG for the same reason the
  loop's own pull-side lines do.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from markdown_vault_core._clock import SYSTEM_CLOCK
from markdown_vault_core.git._run import redact
from markdown_vault_core.git.types import (
    HEALTH_REASON_UNRECORDED_CHANGES,
    PULL_OUTCOME_BLOCKED_BY_UNRECORDED_CHANGES,
    PULL_OUTCOME_NOT_COMBINED,
    PULL_OUTCOME_UNRELATED_HISTORY,
    PUSH_OUTCOME_FAILED,
    PUSH_OUTCOME_REMOTE_HAS_NEWER,
    REMOTE_STATE_UNSYNCED,
    PushOutcome,
)

if TYPE_CHECKING:
    from datetime import datetime

    from markdown_vault_core._clock import Clock

logger = logging.getLogger(__name__)

#: Push outcomes that prove local commits are not reaching the remote, each
#: with the reason word the operator's log line carries for it.  The caller
#: is told the outcome word itself: the two vocabularies are kept apart here
#: and one is never derived from the other (#2502).
#: ``no_remote`` and ``not_previewable`` are deliberately absent: neither
#: is evidence of stranded commits — the first says no remote was configured
#: to strand them on, the second that no push was attempted.
_PUSH_CONDITIONS: dict[str, str] = {
    PUSH_OUTCOME_FAILED: "push_failed",
    PUSH_OUTCOME_REMOTE_HAS_NEWER: "non_fast_forward",
}

#: Pull outcomes that prove the clone cannot reconcile with its remote, and
#: so that pushes will keep being rejected, each with the reason word
#: the log carries for it.  ``remote_unreachable`` is absent: a
#: failed fetch is a network event, not evidence that anything is stranded.
_PULL_CONDITIONS: dict[str, str] = dict.fromkeys(
    (
        PULL_OUTCOME_BLOCKED_BY_UNRECORDED_CHANGES,
        PULL_OUTCOME_NOT_COMBINED,
        PULL_OUTCOME_UNRELATED_HISTORY,
    ),
    "conflict_resolution_failed",
)

#: The reason word the log carries for a folder holding unrecorded changes.
_WORKTREE_LOG_REASON = "uncommitted_changes"

_Kind = Literal["push", "pull", "worktree"]

#: Fragments git prints when a push is rejected because the remote holds
#: commits the clone has not seen.  Git's wording is stable: both appear in
#: the rejection line and the hint paragraph.
_NON_FAST_FORWARD_MARKERS = ("non-fast-forward", "fetch first")


def one_line(text: str) -> str:
    """Collapse *text* onto one line for a ``key=value`` log record.

    Git's stderr spans several lines and pads them with trailing spaces; a
    line-oriented log collector reads the unprefixed continuation lines as
    separate malformed entries, and a later ``key=`` field would land on the
    last of them (#1330).

    Args:
        text: Redacted git stderr, or any multi-line detail.

    Returns:
        The words of *text* joined by single spaces; empty when *text* has
        none.
    """
    return " ".join(text.split())


def log_git_stderr(text: str, token: str | None = None) -> str:
    """Redact and flatten Git output for a single log field.

    Args:
        text: Git output, possibly containing a credential and whitespace.
        token: Credential to redact, if configured.

    Returns:
        Redacted output collapsed onto one line.
    """
    return one_line(redact(text, token))


def push_failure_reason(stderr: str) -> PushOutcome:
    """Classify a failed ``git push`` from its stderr.

    Args:
        stderr: The push's stderr, already token-redacted.

    Returns:
        :data:`~markdown_vault_core.git.types.PUSH_OUTCOME_REMOTE_HAS_NEWER`
        when the remote rejected the push as behind, otherwise
        :data:`~markdown_vault_core.git.types.PUSH_OUTCOME_FAILED`.  Both
        strand the caller's commits; they differ in what an operator does
        next.
    """
    if any(marker in stderr for marker in _NON_FAST_FORWARD_MARKERS):
        return PUSH_OUTCOME_REMOTE_HAS_NEWER
    return PUSH_OUTCOME_FAILED


@dataclass(frozen=True, slots=True)
class SyncHealth:
    """A clone with observed uncommitted work or failed replication.

    There is no healthy variant of this type — a healthy clone is reported as
    ``None``, so a caller that sees an instance at all knows something is
    wrong without comparing against a state name.

    Attributes:
        state: Always :data:`~markdown_vault_core.git.types.REMOTE_STATE_UNSYNCED`.
            Present so a caller can branch on a field rather than on the key's
            existence.
        reason: The push outcome (``failed``, ``remote_has_newer``) or the
            pull outcome (``blocked_by_unrecorded_changes``,
            ``not_combined``, ``unrelated_history``) that opened the
            condition still in force.  A push failure outranks a pull
            failure. ``unrecorded_changes`` outranks both: those
            files are not safely recorded in the first place.
        since: When the first outstanding condition was observed, in UTC.
            Dates the outage: it does not move when a second condition
            opens, nor when one of two closes while the other still holds,
            and it restarts only after every condition has cleared.
    """

    state: str
    reason: str
    since: datetime

    def as_payload(self) -> dict[str, str]:
        """Project the snapshot into the dict a write tool returns.

        Returns:
            ``state`` / ``reason`` / ``since`` (ISO 8601) plus ``detail``, a
            self-contained sentence for a caller that reads prose rather than
            reason codes.
        """
        # Seconds resolution: the field dates an outage, and microseconds
        # would spend a caller's context on noise.
        since = self.since.isoformat(timespec="seconds")
        return {
            "state": self.state,
            "reason": self.reason,
            "since": since,
            "detail": (
                "This vault's folder holds changes the server did not "
                "record, and it neither records nor discards them. Tell the "
                "user so they can record or discard them where the vault is kept."
                if self.reason == HEALTH_REASON_UNRECORDED_CHANGES
                else f"This vault is not reaching its remote copy "
                f"({self.reason}). This has been so since {since}. Your "
                "content is recorded in this copy only and is not replicated "
                "— keep your own copy of anything written meanwhile."
            ),
        }


class SyncHealthTracker:
    """Remember uncommitted startup work and unsuccessful remote sync.

    Push and pull are tracked as independent conditions, because recovering
    one does not recover the other: a clone can pull cleanly while every push
    is still rejected, which is exactly the incident in #1287.  The clone is
    unsynced while either condition holds. Uncommitted startup work is a
    third condition, cleared only by observing a clean working tree.

    Every method is safe to call from any thread.  Writers serialise on a
    lock private to this object — never the strategy-wide lock — and readers
    take no lock at all.  That private lock is held only for a dict update
    and a log call — never across a git subprocess or another component's
    lock — so recording an outcome from inside the strategy lock (as the
    deferred push does) cannot deadlock.
    """

    def __init__(self, clock: Clock = SYSTEM_CLOCK) -> None:
        """Start out making no claim: nothing has been observed yet.

        Args:
            clock: What dates an outage and a synchronization.
        """
        self._clock = clock
        self._last_synchronized: datetime | None = None
        self._lock = threading.Lock()
        self._reasons: dict[_Kind, str] = {}
        self._outage_since: datetime | None = None
        self._snapshot: SyncHealth | None = None

    def snapshot(self) -> SyncHealth | None:
        """Return the current health, or ``None`` while the clone is fine.

        Returns:
            An immutable :class:`SyncHealth`, or ``None`` when the clone is
            free of startup dirt and known remote failures.
        """
        return self._snapshot

    @property
    def last_synchronized(self) -> datetime | None:
        """When this copy last held all the other copies had published, in UTC.

        ``None`` until an exchange has shown that since the server started.
        """
        return self._last_synchronized

    def worktree_dirty(self) -> bool:
        """Return whether the uncommitted-changes condition is open.

        Returns:
            ``True`` from a dirty observation until a clean one.
        """
        with self._lock:
            return "worktree" in self._reasons

    def worktree_observed(self, *, dirty: bool) -> None:
        """Record a startup-dirty tree, or a later observation that it is clean.

        A remote success cannot recover uncommitted files. Only a successful
        working-tree inspection clears this independent condition.

        Args:
            dirty: Whether the inspected index or working tree has changes.
        """
        if dirty:
            self._open(
                "worktree", HEALTH_REASON_UNRECORDED_CHANGES, _WORKTREE_LOG_REASON
            )
        else:
            self._close("worktree")

    def push_failed(self, outcome: str, detail: str | None = None) -> None:
        """Record a push that did not reach the remote.

        Args:
            outcome: A ``PUSH_OUTCOME_*`` value.  Outcomes that do not prove
                commits are stranded are ignored (see :data:`_PUSH_CONDITIONS`).
            detail: What git said, when the caller has it.  ``push_failed`` is
                the generic bucket every unrecognised stderr lands in, so
                without this the one transition line names a state and not a
                cause (#1330).
        """
        log_reason = _PUSH_CONDITIONS.get(outcome)
        if log_reason is not None:
            self._open("push", outcome, log_reason, detail=detail)

    def push_succeeded(self, *, exchanged: bool = True) -> None:
        """Record that local commits reached the remote.

        A remote takes only commits that build on all it holds, so a push it
        took also dates the last synchronization.

        Args:
            exchanged: ``False`` when there was nothing to publish and the
                remote was not asked.
        """
        if exchanged:
            self._last_synchronized = self._clock.now()
        self._close("push")

    def pull_failed(self, outcome: str, detail: str | None = None) -> None:
        """Record a pull that could not reconcile with the remote.

        Args:
            outcome: A ``PULL_OUTCOME_*`` value.  Outcomes that do not prove
                the clone has diverged unrecoverably are ignored (see
                :data:`_PULL_CONDITIONS`).
            detail: What was said, when the caller has it — the stderr of
                the merge that failed.  ``conflict_resolution_failed`` names
                a state, and the merge behind it can stop for a missing
                committer identity, a signing failure or a lock as readily
                as for a conflict (#1362).
        """
        log_reason = _PULL_CONDITIONS.get(outcome)
        if log_reason is not None:
            self._open("pull", outcome, log_reason, detail=detail)

    def pull_succeeded(self) -> None:
        """Record that the clone reconciled with the remote."""
        self._last_synchronized = self._clock.now()
        self._close("pull")

    def _open(
        self,
        kind: _Kind,
        reason: str,
        log_reason: str,
        *,
        detail: str | None = None,
    ) -> None:
        """Open the *kind* condition, logging the transition into it once.

        Args:
            kind: ``"push"``, ``"pull"`` or ``"worktree"``.
            reason: The word a caller is told.
            log_reason: The word the operator's log line carries.
            detail: Optional cause text carried onto the transition line.
        """
        with self._lock:
            if kind in self._reasons:
                logger.debug(
                    "git_remote_still_unsynced kind=%s reason=%s", kind, log_reason
                )
                return
            was_healthy = not self._reasons
            remote_was_healthy = not (self._reasons.keys() & {"push", "pull"})
            if was_healthy:
                # The outage starts here and is not restarted by a second
                # condition opening, nor by the first one closing while the
                # other still holds (PR #1300).
                self._outage_since = self._clock.now()
            self._reasons[kind] = reason
            self._recompute()
            if kind == "worktree":
                logger.warning(
                    "git_worktree_dirty reason=uncommitted_changes "
                    "action=inspect_git_status recovery=manual"
                )
            elif remote_was_healthy:
                # Placed last, where a cause that somehow kept a newline
                # could not split an earlier field.
                cause = one_line(detail) if detail else ""
                logger.error(
                    "git_remote_unsynced kind=%s reason=%s "
                    "detail=writes_not_reaching_remote cause=%s",
                    kind,
                    log_reason,
                    cause or "unavailable",
                )
            else:
                logger.debug(
                    "git_remote_unsynced_also kind=%s reason=%s", kind, log_reason
                )

    def _close(self, kind: _Kind) -> None:
        """Close *kind*, logging tree and last-remote recovery independently."""
        with self._lock:
            if self._reasons.pop(kind, None) is None:
                return
            started = self._outage_since
            if not self._reasons:
                self._outage_since = None
            self._recompute()
            if kind == "worktree":
                logger.info("git_worktree_clean")
            elif not (self._reasons.keys() & {"push", "pull"}):
                logger.info(
                    "git_remote_resynced kind=%s unsynced_since=%s",
                    kind,
                    started.isoformat() if started is not None else "unknown",
                )
            else:
                logger.debug("git_remote_partly_resynced kind=%s", kind)

    def _recompute(self) -> None:
        """Rebuild the published snapshot from the open conditions.

        Called under :attr:`_lock`.  Publishes one fully built immutable
        object so a concurrent reader never observes a half-updated state.
        """
        reason = (
            self._reasons.get("worktree")
            or self._reasons.get("push")
            or self._reasons.get("pull")
        )
        if reason is None or self._outage_since is None:
            self._snapshot = None
            return
        self._snapshot = SyncHealth(
            state=REMOTE_STATE_UNSYNCED,
            reason=reason,
            since=self._outage_since,
        )
