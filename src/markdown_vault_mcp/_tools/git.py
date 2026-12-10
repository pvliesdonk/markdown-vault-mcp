from __future__ import annotations

import asyncio
import logging
import subprocess
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, Literal

from fastmcp import FastMCP
from fastmcp.dependencies import Depends

from markdown_vault_mcp._tool_boundary import tool_boundary
from markdown_vault_mcp._tools._outcomes import library_outcomes
from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.git import PullResult, PushResult, Syncer
from markdown_vault_mcp.vault import Vault

from .._icons import _TOOL_ICONS
from ..domain import get_vault

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# git_sync helpers
# ---------------------------------------------------------------------------


def _resolve_managed_strategy(vault: Vault) -> Syncer:
    """Resolve and validate the managed-mode git syncer from a Vault.

    Gates on the :class:`~markdown_vault_mcp.git.Syncer` seam rather than the
    concrete strategy class (#1229), so the check is about what the store can
    do, not which class implements it.

    Returns:
        The Vault's syncer if it is in managed mode.

    Raises:
        InvalidRequestError: If the deployment isn't wired with a managed git
            strategy (no ``MARKDOWN_VAULT_MCP_GIT_REPO_URL`` env var): an
            opt-in left off, so a change of request, not a fault (#1608).
    """
    # The MCP layer is a trusted consumer of Vault internals — adding
    # a public accessor for this single tool would be scope creep.
    strategy = vault._git_strategy
    if not isinstance(strategy, Syncer) or not strategy.is_managed:
        raise InvalidRequestError(
            "This vault is not synced with a remote, so git_sync has nothing to do."
        )
    return strategy


async def _get_branch_name(strategy: Syncer, git_root: Path) -> str:
    """Return the current branch name, falling back to ``"HEAD"`` on failure.

    Used by :func:`git_sync` to populate the ``branch`` field of the
    response.  Detached-HEAD checkouts produce a clean ``"HEAD"`` from
    git itself; this helper's fallback covers the rarer cases where
    git invocation fails entirely (binary missing, transient FS error).
    """
    try:
        return await asyncio.to_thread(strategy.branch_name, git_root)
    except (subprocess.CalledProcessError, FileNotFoundError):
        # Narrow the catch per CLAUDE.md's logging standard so a real bug
        # (e.g. AttributeError) still propagates.
        logger.warning(
            "git_sync_branch_read_failed fallback=HEAD",
            exc_info=True,
        )
        return "HEAD"


def _format_pull_dict(result: PullResult, dry_run: bool) -> dict[str, Any]:
    """Project a :class:`PullResult` into the response dict shape.

    Pure transformation — no side effects.  Adds optional
    ``conflict_files``, and (in dry-run) ``would_change`` fields when
    relevant.
    """
    pull_dict: dict[str, Any] = {
        "applied": result.applied,
        "outcome": result.outcome,
        "revisions_received": result.revisions_received,
        "revision_before": result.revision_before,
        "revision_after": result.revision_after,
    }
    if result.conflict_files:
        pull_dict["conflict_files"] = list(result.conflict_files)
    if dry_run:
        # Revision comparison: handles the pull pipeline's nothing-to-pull
        # return (up-to-date, or a clone that is only ahead) cleanly — both
        # report the revision unchanged.  On a ``would_merge`` projection this
        # is ``True`` because the real pull would do work, though the work
        # records a revision of its own rather than moving to ``revision_after``.
        pull_dict["would_change"] = result.revision_before != result.revision_after
    return pull_dict


def _format_push_dict(result: PushResult) -> dict[str, Any]:
    """Project a :class:`PushResult` into the response dict shape.

    Pure transformation — no side effects.  Adds the optional
    ``hint`` field when present.
    """
    push_dict: dict[str, Any] = {
        "applied": result.applied,
        "outcome": result.outcome,
        "revisions_published": result.revisions_published,
        "remote_revision_before": result.remote_revision_before,
        "remote_revision_after": result.remote_revision_after,
    }
    if result.hint is not None:
        push_dict["hint"] = result.hint
    return push_dict


async def _reconcile_after_pull(vault: Vault, pull_dict: dict[str, Any]) -> None:
    """Reindex when the index does not yet reflect the pulled HEAD (#1532).

    ``force_pull`` only mutates the working tree; without this call,
    ``search`` / ``list_documents`` / ``get_context`` would serve stale
    data.  Level-triggered through
    :meth:`~markdown_vault_mcp.vault.Vault.reconcile_index_with_head`, the
    same step the store's periodic pull loop runs on every tick: it compares
    HEAD with the head the index last reflected, so it also retries a
    reindex an earlier pull lost, and runs after a pull reported as not
    applied that still moved HEAD.

    When the index could not be brought up to date the pull side-effect has
    still happened, so failing the whole tool would hide it from the caller.
    Surfaces ``reindex_failed=True`` + ``reindex_hint`` on the pull payload
    instead so the agent knows the index is stale.

    Mutates ``pull_dict`` in place on failure.
    """
    try:
        outcome = await asyncio.to_thread(
            vault.reconcile_index_with_head, source="git_sync"
        )
    except Exception:
        logger.exception("reindex_after_pull_failed source=git_sync")
        outcome = "failed"
    # ``deferred`` means the index is still building: that build (and the
    # boot reindex behind it) covers the pulled tree, so it is not stale.
    if outcome == "failed":
        pull_dict["reindex_failed"] = True
        pull_dict["reindex_hint"] = (
            "The FTS index could not be refreshed after the pull.  "
            "search / list_documents / get_context will serve stale data "
            "until the next reconcile (the periodic pull, a webhook "
            "delivery, another git_sync) or a call to the reindex tool."
        )


async def _run_pull_leg(
    strategy: Syncer,
    vault: Vault,
    *,
    dry_run: bool,
) -> dict[str, Any]:
    """Run the pull leg of ``git_sync`` and return its response dict.

    Calls :meth:`~markdown_vault_mcp.git.Syncer.force_pull`, projects the result,
    and reconciles the index with HEAD (skipped on dry-run).  The
    reconcile's own failure is surfaced on the returned dict, not raised.

    Args:
        strategy: Resolved managed-mode strategy.
        vault: Vault whose index is reconciled after the pull.
        dry_run: Forwarded to ``force_pull`` and to
            :func:`_format_pull_dict`.

    Returns:
        The pull-leg payload dict (caller assigns to
        ``result["pull"]``).
    """
    pull_result = await asyncio.to_thread(strategy.force_pull, dry_run=dry_run)
    pull_dict = _format_pull_dict(pull_result, dry_run)
    if not dry_run:
        await _reconcile_after_pull(vault, pull_dict)
    return pull_dict


async def _run_push_leg(strategy: Syncer, *, dry_run: bool) -> dict[str, Any]:
    """Run the push leg of ``git_sync`` and return its response dict."""
    push_result = await asyncio.to_thread(strategy.force_push, dry_run=dry_run)
    return _format_push_dict(push_result)


def register(mcp: FastMCP) -> None:
    """Register git history/sync tools on *mcp*."""

    @mcp.tool(
        icons=_TOOL_ICONS["get_history"],
        annotations={
            "title": "Note History",
            "read_only_hint": True,
            "destructive_hint": False,
            "idempotent_hint": True,
        },
    )
    @tool_boundary
    @library_outcomes
    async def get_history(
        path: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 20,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """List the revisions that changed a note, an attachment, a folder or the whole
        vault, newest first.

        A vault that keeps no history returns no revisions.

        Args:
            path: A note or attachment path, such as `"notes/alpha.md"`, or a folder, such as
                `"guides"`; omit for the whole vault. Give a note's current name:
                history from before a rename is included.
            since: Earliest revision date, inclusive: an ISO date or date-time within
                1970-2099, such as `"2026-04-01T00:00:00Z"`; `"now"`, `"today"` or
                `"yesterday"`; or whole numbers of seconds, minutes, hours, days,
                weeks, months or years followed by `"ago"`, such as `"1 week ago"` or
                `"2 days 3 hours ago"`. Omit for all history.
            until: Latest revision date, inclusive, in the same forms as since; omit for
                no upper bound.
            limit: Maximum revisions to return (default 20, at most 100).

        Returns:
            Envelope dict with the following fields:

            - revisions (list[dict]): One entry per revision, newest-first.
              Each entry contains:
                - revision (str): The revision's identifier. Pass it as given
                  to `read(revision=...)` or `get_diff(since_revision=...)`.
                - timestamp (str): ISO 8601 timestamp of the revision.
                - author (str): Who recorded it, such as `"Name <email>"`.
                - message (str): First line of the revision's message.
                - paths_changed (list[str]): Files the revision changed.
                  Populated for vault-wide queries (path=None) and folder
                  queries (the subtree files the revision changed). Always
                  empty for single-note queries, since the path is already
                  determined by the query arguments; callers know which
                  file the revision changed without needing it echoed back.
            - total (int): Count of entries in `revisions` (always equals
              `len(revisions)`; does NOT indicate how many revisions exist
              beyond the `limit` cap).

        Raises:
            ToolError: If the path or date filter is invalid, or the path uses
                an unsupported extension.
        """
        results = await asyncio.to_thread(
            vault.reader.get_history,
            path,
            since=since,
            until=until,
            limit=limit,
        )
        revisions = [asdict(r) for r in results]
        return {"revisions": revisions, "total": len(revisions)}

    @mcp.tool(
        icons=_TOOL_ICONS["get_diff"],
        annotations={
            "title": "Note Diff",
            "read_only_hint": True,
            "destructive_hint": False,
            "idempotent_hint": True,
        },
    )
    @tool_boundary
    @library_outcomes
    async def get_diff(
        path: str,
        since_revision: str | None = None,
        since_timestamp: str | None = None,
        per_revision: bool = False,
        limit: int | None = None,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Return how a note or attachment changed from an earlier revision to now, as
        one unified diff or one per revision.

        Pass exactly one of since_revision and since_timestamp; find revisions with
        get_history. A vault that keeps no history returns an empty diff.

        Args:
            path: A note or attachment path, such as `"notes/alpha.md"`; a binary attachment
                returns a summary of size and renames instead of a patch.
            since_revision: The revision to diff from: a `revision` value from
                get_history, passed as given.
            since_timestamp: An ISO date or date-time within 1970-2099, such as
                `"2026-04-01T00:00:00Z"`; `"now"`, `"today"` or `"yesterday"`; or whole
                numbers of seconds, minutes, hours, days, weeks, months or years
                followed by `"ago"`, such as `"1 week ago"`. Diffs from the latest
                revision at or before that time.
            per_revision: True for one diff per revision since the starting point, newest
                first; default false for a single diff.
            limit: With per_revision, how many of the most recent revisions to include,
                1 to 100; omit for all.

        Returns:
            Envelope dict whose shape depends on `per_revision`:

            - When per_revision=False:
                - diff (str): Unified diff from the starting point to the
                  note as it is now. Empty string when there are no changes.
                  May include a truncation notice if the diff exceeds 50 KB.
            - When per_revision=True:
                - revisions (list[dict]): One entry per revision,
                  newest-first. Each contains:
                    - revision (str): The revision's identifier.
                    - timestamp (str): ISO 8601 timestamp of the revision.
                    - message (str): First line of the revision's message.
                    - diff (str): Unified diff for this revision.
                - total (int): Count of entries in `revisions` (always equals
                  `len(revisions)`; does NOT indicate how many revisions exist
                  beyond the `limit` cap).

        Raises:
            ToolError: If the call does not give exactly one starting point
                or names a path with an unsupported extension, and when its
                revision or date is invalid or matches no revision.
        """
        result = await asyncio.to_thread(
            vault.reader.get_diff,
            path,
            since_revision=since_revision,
            since_timestamp=since_timestamp,
            per_revision=per_revision,
            limit=limit,
        )
        if isinstance(result, list):
            revisions = [asdict(r) for r in result]
            return {"revisions": revisions, "total": len(revisions)}
        return {"diff": result}

    @mcp.tool(
        tags={"write", "git-managed"},
        icons=_TOOL_ICONS["git_sync"],
        annotations={
            "title": "Sync with Git",
            "read_only_hint": False,
            "destructive_hint": False,
            "idempotent_hint": False,
        },
    )
    @tool_boundary
    @library_outcomes
    async def git_sync(
        direction: Literal["pull", "push", "both"] = "both",
        dry_run: bool = False,
        vault: Vault = Depends(get_vault),
    ) -> dict[str, Any]:
        """Pull from and push to the vault's git remote now; returns what each leg did.

        With direction "both" the pull runs first, and a failed pull skips the push.

        Args:
            direction: `pull`, `push` or `both` (default).
            dry_run: Report what a pull would do without changing anything; the push
                leg reports applied false without contacting the remote.

        Returns:
            Dict with the following fields:

            - direction (str): The requested direction, echoed back.
            - head_sha (str): Local HEAD SHA after the operation. May
              differ from the pre-call HEAD when the pull leg advanced
              the branch.
            - branch (str): Current branch name, or `"HEAD"` when the
              checkout is detached.
            - pull (dict | None): Payload from the pull leg, or `None`
              when direction is `"push"`. Contains:

              - applied (bool): true when the pull ran or there was nothing
                to bring in.
              - outcome (str): what the pull did. `"up_to_date"` (nothing
                to bring in), `"advanced"` (the remote's revisions were
                brought in; this copy had none of its own),
                `"merged"` (both sides had new revisions and were combined
                without conflict), `"conflicts_kept"`
                (both sides changed the same files: the remote's version
                stands and conflict_files lists the local versions kept
                beside them), `"not_combined"` (the two
                sides could not be combined and nothing moved),
                `"unrelated_history"` (the remote's history shares nothing
                with this vault's; nothing moved), `"remote_unreachable"`,
                `"no_remote"`, `"no_history"` or `"pull_disabled"` (nothing
                was received), or, on a dry run only, `"would_advance"` or
                `"would_merge"`.
              - revisions_received (int): revisions brought in.
              - revision_before (str), revision_after (str): the vault's
                revision before and after the pull.
              - conflict_files (list[str], optional): the `.conflict-mcp-*`
                files holding the local version of each file both sides
                changed.
              - would_change (bool, dry run only): true when a real pull
                would move the vault to another revision.
              - reindex_failed (bool, optional) and reindex_hint (str,
                optional): present when the search index could not be
                refreshed after the pull, so search serves stale results
                until the next reindex.

            - push (dict | None): Payload from the push leg, or `None`
              when direction is `"pull"` or when the pull leg failed with
              direction `"both"`. Contains:

              - applied (bool): true when the remote took the revisions or
                there was nothing to publish.
              - outcome (str): what the push did. `"published"`,
                `"nothing_to_publish"` (the remote already had every
                revision), `"remote_has_newer"` (the remote holds revisions
                this vault has not received; nothing was published),
                `"failed"` (the remote did not accept the push),
                `"no_remote"` or `"no_history"` (there was nothing to
                publish to, or from), or, on a dry run, `"not_previewable"`.
              - revisions_published (int): revisions the remote took.
              - remote_revision_before (str), remote_revision_after (str):
                the remote's revision before and after the push.
              - hint (str, optional): what to do next, present when nothing
                was published.
            - dry_run (bool): Only present when dry_run was true.

        Raises:
            InvalidRequestError: If the vault is not synced with a remote, so
                git_sync has nothing to do.
        """
        strategy = _resolve_managed_strategy(vault)
        git_root = strategy.resolve_force_repo()

        result: dict[str, Any] = {
            "direction": direction,
            "head_sha": await asyncio.to_thread(strategy.head_sha, git_root),
            "branch": await _get_branch_name(strategy, git_root),
            "pull": None,
            "push": None,
        }
        if dry_run:
            result["dry_run"] = True

        if direction in ("pull", "both"):
            pull_dict = await _run_pull_leg(strategy, vault, dry_run=dry_run)
            result["pull"] = pull_dict

            # Short-circuit the push leg when the pull failed in 'both' mode
            # so we don't push on top of an unreconciled local clone.
            # Excludes ``dry_run``: a projection reports ``applied=False``
            # whenever it predicts work, so falling through is correct — the
            # push leg's ``not_previewable`` outcome then surfaces in the
            # response, distinguishing a preview from a
            # real-pull-failed-push-skipped result.
            if direction == "both" and not pull_dict["applied"] and not dry_run:
                # Refresh head_sha defensively (today's force_pull leaves
                # HEAD in place on failure, but allowed to move).
                result["head_sha"] = await asyncio.to_thread(
                    strategy.head_sha, git_root
                )
                return result

        if direction in ("push", "both"):
            result["push"] = await _run_push_leg(strategy, dry_run=dry_run)

        # HEAD may have moved (pull leg advanced it).  Refresh once at the
        # end so the caller sees the post-sync state regardless of which
        # legs ran.
        result["head_sha"] = await asyncio.to_thread(strategy.head_sha, git_root)
        return result
