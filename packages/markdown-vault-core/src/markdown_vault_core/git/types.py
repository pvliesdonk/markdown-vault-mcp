"""Result types, reason constants, and query inputs for the git layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Literal, get_args

if TYPE_CHECKING:
    from pathlib import Path

#: Which engine keeps a vault's history: the values
#: :attr:`GitWriteSettings.version_control` takes, default first.
VersionControl = Literal["git", "none"]

#: What a pull did: the closed set :attr:`PullResult.outcome` takes.
PullOutcome = Literal[
    "up_to_date",
    "advanced",
    "merged",
    "conflicts_kept",
    "blocked_by_unrecorded_changes",
    "not_combined",
    "unrelated_history",
    "remote_unreachable",
    "no_remote",
    "no_history",
    "pull_disabled",
    "would_advance",
    "would_merge",
]

#: What a push did: the closed set :attr:`PushResult.outcome` takes.
PushOutcome = Literal[
    "published",
    "nothing_to_publish",
    "remote_has_newer",
    "failed",
    "no_remote",
    "no_history",
    "not_previewable",
]

# The values of :attr:`PullResult.outcome` and of
# :attr:`PushResult.outcome`.  Defined as module-level constants so callers
# (and tests) can refer to them by name rather than re-typing string literals.
PULL_OUTCOME_UP_TO_DATE: Final = "up_to_date"
PULL_OUTCOME_ADVANCED: Final = "advanced"
PULL_OUTCOME_MERGED: Final = "merged"
PULL_OUTCOME_CONFLICTS_KEPT: Final = "conflicts_kept"
PULL_OUTCOME_BLOCKED_BY_UNRECORDED_CHANGES: Final = "blocked_by_unrecorded_changes"
PULL_OUTCOME_NOT_COMBINED: Final = "not_combined"
PULL_OUTCOME_UNRELATED_HISTORY: Final = "unrelated_history"
PULL_OUTCOME_REMOTE_UNREACHABLE: Final = "remote_unreachable"
PULL_OUTCOME_NO_REMOTE: Final = "no_remote"
PULL_OUTCOME_NO_HISTORY: Final = "no_history"
PULL_OUTCOME_PULL_DISABLED: Final = "pull_disabled"
PULL_OUTCOME_WOULD_ADVANCE: Final = "would_advance"
PULL_OUTCOME_WOULD_MERGE: Final = "would_merge"

PUSH_OUTCOME_PUBLISHED: Final = "published"
PUSH_OUTCOME_NOTHING_TO_PUBLISH: Final = "nothing_to_publish"
PUSH_OUTCOME_REMOTE_HAS_NEWER: Final = "remote_has_newer"
PUSH_OUTCOME_FAILED: Final = "failed"
PUSH_OUTCOME_NO_REMOTE: Final = "no_remote"
PUSH_OUTCOME_NO_HISTORY: Final = "no_history"
PUSH_OUTCOME_NOT_PREVIEWABLE: Final = "not_previewable"

# Reason a write tool reports while the vault's folder holds changes the
# server has not recorded (#1678).  Outranks every remote reason.
HEALTH_REASON_UNRECORDED_CHANGES = "unrecorded_changes"

# Value of the ``state`` field a write tool reports while the clone cannot
# reach its remote (#1287).  There is deliberately no ``"ok"`` counterpart:
# a healthy clone reports nothing at all.
REMOTE_STATE_UNSYNCED = "unsynced"


@dataclass(frozen=True)
class PullResult:
    """Result of a :meth:`GitWriteStrategy.force_pull` invocation.

    Attributes:
        applied: ``True`` when the pull was actually executed and HEAD was
            moved, and when there was nothing to bring in — an up-to-date
            clone, or one carrying only unpushed local commits — so no work
            was required.  Also ``True`` when divergent history was
            integrated by a merge revision, including one that resolved
            conflicts: the remote's version stands at each conflicted path
            and the local version is kept beside it as a
            ``.conflict-mcp-*`` sibling (see ``conflict_files``).
            ``False`` for failures that left HEAD unchanged, and for a
            ``dry_run`` predicting work: a dry run with nothing to pull
            reports ``True``, since that answer is the same either way.
        revisions_received: Count of revisions brought in: on
            ``"advanced"`` the revisions HEAD advanced over, and on
            ``"merged"`` and ``"conflicts_kept"`` the number of revisions
            the merge brought in from the remote.  In ``dry_run`` mode this
            is the count of remote-only revisions the pull would reconcile
            against, which is what the real pull then reports.
        revision_before: The vault's revision before the pull.
        revision_after: The vault's revision after the pull.  In ``dry_run``
            mode this is the revision it would have moved to — on the
            ``"would_merge"`` prediction, the remote tip the pull would
            reconcile against rather than the one HEAD ends at, since the
            real pull records a revision of its own.  When the pull failed
            and HEAD did not move this equals ``revision_before``, as it
            does when there is nothing to pull.
        outcome: What the pull did, always present.  One of:

            * ``"up_to_date"`` — there was nothing to bring in; a dry run
              that finds nothing reports it too.
            * ``"advanced"`` — the remote's revisions were brought in and
              this copy had none of its own (a clean fast-forward).
            * ``"would_advance"`` — **dry-run only**: the real call would
              fast-forward.  A ``dry_run`` classifies the divergence before
              predicting, so it never reports this for a pull the real
              call could not fast-forward (#1292).
            * ``"remote_unreachable"`` — ``git fetch origin`` exited non-zero
              (network error, auth failure, etc.); HEAD did not move.
            * ``"pull_disabled"`` — the strategy was built without remote
              sync (unmanaged / commit-only mode), so no git command was
              run at all. Terminal: a caller that retries will get the
              same answer until the deployment is reconfigured (#1128).
            * ``"no_history"`` — the vault keeps no history, so there
              is nothing to receive; nothing ran.
            * ``"no_remote"`` — no remote-tracking ref
              (``origin/<branch>``, or ``origin/HEAD`` for a detached
              checkout) could be resolved on the local clone.
            * ``"merged"`` — local and remote histories diverged and did
              not conflict: one merge revision with both as parents was
              recorded, and HEAD advanced to it.  The local revisions keep
              their identifiers.  ``applied`` is ``True``;
              ``conflict_files`` is empty.
            * ``"conflicts_kept"`` — local and remote
              histories diverged and changed the same files.  One merge
              revision with both as parents was recorded: at each
              conflicted path it holds the remote's version, and beside it
              the local version as a ``.conflict-mcp-*`` sibling (see
              #232).  HEAD advanced; ``applied`` is ``True`` and
              ``conflict_files`` is populated.
            * ``"blocked_by_unrecorded_changes"`` — the pull only had to
              fast-forward, this copy having no revision of its own to
              integrate, and the engine did not: a file with unrecorded
              changes, or one that is not recorded at all, is where the
              new revisions would write.  HEAD did not move.
            * ``"not_combined"`` — the two histories could
              not be integrated: the merge was refused or failed, a
              conflict was of a kind the pull does not resolve (a rename
              on both sides, a file against a directory), or a served
              file holds unrecorded changes the merge revision would
              overwrite.
              A pull that only had to fast-forward reports it too, for
              a detached ``HEAD`` or another process's
              unfinished rebase or merge (#2744).
              HEAD did not move (``revision_before == revision_after``).
            * ``"unrelated_history"`` — the remote's history shares no
              revision with this copy's, so the two are not integrated;
              HEAD did not move.
            * ``"would_merge"`` — **dry-run only**: local and remote
              histories have both moved on, so the pull being predicted
              cannot fast-forward.  The real call would merge, which
              may end in ``"merged"``,
              ``"conflicts_kept"`` or a failure — a dry
              run does not attempt the merge, so it reports the divergence
              rather than guessing which (#1292).

            See module-level ``PULL_OUTCOME_*`` constants for the
            string values, and :data:`PullOutcome` for the closed set.
        conflict_files: Vault-relative paths of the ``.conflict-mcp-*``
            siblings the pull's merge revision holds (see #232 and the
            ``"conflicts_kept"`` outcome above).
            Empty for clean fast-forwards, dry-runs, and failure paths.

    Raises:
        ValueError: When ``outcome`` is not one of :data:`PullOutcome`.
    """

    applied: bool
    revisions_received: int
    revision_before: str
    revision_after: str
    outcome: PullOutcome
    conflict_files: tuple[str, ...] = field(default=())

    def __post_init__(self) -> None:
        """Refuse an outcome outside the closed set."""
        if self.outcome not in get_args(PullOutcome):
            raise ValueError(f"not a pull outcome: {self.outcome!r}")

    @classmethod
    def head_unchanged_failure(
        cls, revision_before: str, outcome: PullOutcome
    ) -> PullResult:
        """Construct a ``PullResult`` for a failure path where HEAD did not move.

        The failure paths in :meth:`GitWriteStrategy.force_pull` and its
        helpers that use this factory (``no_remote``, ``remote_unreachable``,
        ``blocked_by_unrecorded_changes``, ``not_combined`` and
        ``unrelated_history``) all share the
        same shape: ``applied=False``, ``revisions_received=0``, and
        ``revision_after == revision_before`` (HEAD unchanged).
        This factory reduces the repetition.

        Args:
            revision_before: The revision before the failed operation.
                Used for both ``revision_before`` and ``revision_after``
                since HEAD did not move.
            outcome: One of the ``PULL_OUTCOME_*`` constants.

        Returns:
            A ``PullResult`` with the failure-shape fields set and the
            provided ``outcome``.
        """
        return cls(
            applied=False,
            revisions_received=0,
            revision_before=revision_before,
            revision_after=revision_before,
            outcome=outcome,
        )


@dataclass(frozen=True)
class PushResult:
    """Result of a :meth:`GitWriteStrategy.force_push` invocation.

    Attributes:
        applied: ``True`` when the push succeeded (or was a no-op because
            the remote already had every local commit).  ``False`` for
            ``dry_run`` calls and for push attempts that were rejected or
            failed.
        revisions_published: Count of revisions sent to the remote.  ``0``
            when there was nothing to push.
        remote_revision_before: The remote's revision before the push.
            Equals ``remote_revision_after`` on no-op and on failure.
        remote_revision_after: The remote's revision after the push.  Equals
            the local HEAD on success and ``remote_revision_before`` on
            failure.
        outcome: What the push did, always present.  One of:

            * ``"published"`` — the remote took this copy's revisions.
            * ``"nothing_to_publish"`` — the remote already had every
              local revision; ``applied`` is ``True``.
            * ``"not_previewable"`` — the caller passed
              ``dry_run=True``; git has no safe local probe for "would
              this push be accepted by the remote", so the call is a
              no-op that reports this.  HEAD and the remote are not
              touched.
            * ``"no_remote"`` — no remote-tracking ref could be resolved
              (no ``origin/<branch>`` and no ``origin/HEAD``); the push
              was not attempted.
            * ``"no_history"`` — the vault keeps no history, so it has no
              revision to publish (#2748); nothing was attempted.
            * ``"remote_has_newer"`` — the remote rejected the push
              because the local branch is not a strict descendant of
              the remote tip.  ``hint`` points the caller at a sync in
              both directions, which pulls first.
            * ``"failed"`` — ``git push origin`` exited non-zero
              for any other reason (network error, auth failure, hook
              rejection).  What git said goes to the log, never here.

            See module-level ``PUSH_OUTCOME_*`` constants for the
            string values, and :data:`PushOutcome` for the closed set.
        hint: What the caller can do next when ``applied=False``: a
            sentence the server wrote, never an engine's output.
            Surfaced verbatim in the MCP tool response.

    Raises:
        ValueError: When ``outcome`` is not one of :data:`PushOutcome`.
    """

    applied: bool
    revisions_published: int
    remote_revision_before: str
    remote_revision_after: str
    outcome: PushOutcome
    hint: str | None = None

    def __post_init__(self) -> None:
        """Refuse an outcome outside the closed set."""
        if self.outcome not in get_args(PushOutcome):
            raise ValueError(f"not a push outcome: {self.outcome!r}")


@dataclass(frozen=True)
class RevisionQuery:
    """What :func:`~markdown_vault_core.git.query.get_file_at_ref` is being asked for.

    Bundled rather than passed as four parameters because the git-layer entry
    point also needs credentials, and the combination crosses the argument
    ceiling in ``AGENTS.md``.

    Attributes:
        repo_path: Absolute path of the vault root, used to report the
            historical path back in vault-relative form.
        path: Absolute path of the note as it is named today.
        ref: The commit to read at.
        max_bytes: Read cap in bytes; ``0`` disables it.
    """

    repo_path: Path
    path: Path
    ref: str
    max_bytes: int
