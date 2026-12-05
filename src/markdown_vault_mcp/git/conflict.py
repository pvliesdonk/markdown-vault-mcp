"""Rebase-conflict resolution mechanics.

Contract: every function here assumes the CALLER already holds
``GitWriteStrategy._lock`` and that a rebase is in progress (or being driven) on
``git_root``. These functions take no lock of their own -- serialization is the
strategy's responsibility. Subprocess calls are module-qualified
(``subprocess.run``, or ``run_git_capturing`` from ``git/_run.py``) so the test
suite's global ``subprocess.run`` monkeypatch still intercepts them.
"""

from __future__ import annotations

import datetime
import logging
import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import frontmatter

from markdown_vault_mcp._okf_log_merge import merge_log_texts
from markdown_vault_mcp._yaml12 import YAML12_HANDLER
from markdown_vault_mcp.git._run import run_git, run_git_capturing
from markdown_vault_mcp.git.health import log_git_stderr
from markdown_vault_mcp.git.types import (
    PULL_REASON_CONFLICT_RESOLUTION_FAILED,
    PullResult,
)
from markdown_vault_mcp.managers._write_kernel import atomic_write
from markdown_vault_mcp.okf import is_okf_reserved_file
from markdown_vault_mcp.scanner import parse_frontmatter
from markdown_vault_mcp.utils.fs import is_directory, path_exists
from markdown_vault_mcp.utils.text import read_text_utf8

if TYPE_CHECKING:
    import collections.abc

logger = logging.getLogger(__name__)


#: The frontmatter keys conflict marking writes. OKF 0.3 §4.1: "Producers
#: SHOULD name their own keys ``x-<producer>-<name>``", and future OKF
#: versions will not define keys that start with ``x-`` (#2455). They were
#: ``conflict_with`` and ``conflict_date`` before.
CONFLICT_WITH_KEY = "x-markdown-vault-mcp-conflict-with"
CONFLICT_DATE_KEY = "x-markdown-vault-mcp-conflict-date"


def resolve_rebase_conflicts(
    git_root: Path,
    env: dict[str, str] | None,
    *,
    conflicted: set[str] | None = None,
    generated_index: collections.abc.Callable[[Path], bool] | None = None,
) -> list[tuple[str, str]]:
    """Resolve rebase conflicts, preserving authored content.

    Called when ``git rebase <ref>`` (the resolved ``origin/<branch>``
    remote-tracking ref) has stopped at a conflict.
    For each conflicting file, saves the MCP version from ``REBASE_HEAD``.
    Compatible ``log.md`` files are merged by entry union and staged; other
    conflicts accept upstream via ``git checkout --ours``. Continues the
    rebase, looping if multiple commits conflict. A successful rebase removes
    unioned paths from the saved result and the optional conflict collector.
    A fallback or incomplete rebase retains them for sibling recovery.
    A designated index deleted upstream keeps its local copy for regeneration;
    any other reserved file stays deleted, its local bytes returned as saved.

    Args:
        git_root: Working-tree root.
        env: Optional Git environment.
        conflicted: Optional collector for all unmerged paths.
        generated_index: Optional authority check for generated index recovery.

    Returns:
        A list of ``(relative_path, saved_content)`` tuples for conflicts
        still requiring sibling recovery.  May be partial (not all commits
        resolved) if the iteration limit is hit; the caller is
        responsible for aborting any in-progress rebase before
        writing the conflict files.
    """
    root = str(git_root)
    saved: dict[str, str] = {}
    merged: set[str] = set()
    fallback: set[str] = set()
    max_iterations = 50  # safety limit

    for _ in range(max_iterations):
        # Identify conflicting files.  ``-z`` frames the paths by NUL: under
        # git's default ``core.quotePath`` a non-ASCII name comes back
        # octal-escaped inside double quotes, and every command below is then
        # handed a path no longer naming the conflicting file.
        result = run_git_capturing(
            git_root,
            "diff",
            "--name-only",
            "-z",
            "--diff-filter=U",
            preserve_newlines=True,
            env=env,
        )
        conflicting = [f for f in result.stdout.split("\0") if f]
        if not conflicting:
            # No unmerged paths: the rebase stopped for a reason this
            # resolver cannot fix (missing committer identity, a hook, a
            # lock).  Say so — the old silent ``break`` fell through to the
            # "loop exceeded" line and sent operators hunting for a merge
            # conflict that did not exist (#1362).  DEBUG for the reason
            # given at the loop-cap line below: this repeats every pull
            # cycle while the divergence stands; the rebase's own stderr
            # reaches the one-time transition line as its ``cause=``.
            logger.debug(
                "git_pull_rebase_no_unmerged_paths action=stop_conflict_resolution"
            )
            return list(saved.items())

        if conflicted is not None:
            conflicted.update(conflicting)
        for rel_path in conflicting:
            is_log = Path(rel_path).name == "log.md"
            if _save_and_merge_log(git_root, rel_path, env, saved, fallback):
                merged.add(rel_path)
                continue
            if is_log:
                fallback.add(rel_path)
            _accept_upstream(git_root, rel_path, env, generated_index)

        # Continue the rebase.  If another commit conflicts, the loop
        # iterates again.  ``--no-edit`` avoids opening an editor for
        # any automatically generated merge messages.
        cont = subprocess.run(
            ["git", "-C", root, "rebase", "--continue"],
            capture_output=True,
            text=True,
            env={**(env or {}), "GIT_EDITOR": "true"},
        )
        if cont.returncode == 0:
            # Retain provisional resolutions until the rebase has completed.
            for path in merged - fallback:
                saved.pop(path, None)
                if conflicted is not None:
                    conflicted.discard(path)
            return list(saved.items())
        # returncode != 0 means the next commit also has conflicts —
        # loop around and resolve again.

    # Natural loop exit means every iteration found conflicts and every
    # rebase --continue failed: the safety cap is the only remaining exit.
    # DEBUG, not ERROR (#1287): a clone stuck on the same divergence hits this
    # cap on every pull cycle, and that repetition is what let the reported
    # incident scroll past unnoticed.  The transition into the unsynced state
    # is logged once, loudly, by SyncHealthTracker; this line keeps the detail
    # for whoever is diagnosing it.
    logger.debug(
        "git_pull_conflict_resolution_exhausted max_iterations=%s saved_paths=%s",
        max_iterations,
        len(saved),
    )
    return list(saved.items())


def _save_and_merge_log(
    git_root: Path,
    rel_path: str,
    env: dict[str, str] | None,
    saved: dict[str, str],
    fallback: set[str],
) -> bool:
    is_log = Path(rel_path).name == "log.md"
    result = run_git_capturing(
        git_root,
        *(("cat-file", "--filters") if is_log else ("show",)),
        f"REBASE_HEAD:{rel_path}",
        preserve_newlines=True,
        env=env,
    )
    if result.returncode == 0:
        if not is_okf_reserved_file(rel_path):
            # Preserve the existing failure on invalid UTF-8 in concept notes.
            os.fsencode(result.stdout).decode("utf-8")
        saved[rel_path] = result.stdout
        return (
            is_log
            and rel_path not in fallback
            and _merge_log_conflict(git_root, rel_path, env, result.stdout)
        )
    logger.warning("git_conflict_mcp_version_unreadable path=%s", rel_path)
    if is_log:
        stages = _conflict_stages(git_root, rel_path, env)
        if stages is None or "3" in stages:
            raise RuntimeError(f"Cannot preserve replayed log: {rel_path}")
    return False


def _merge_log_conflict(
    git_root: Path, rel_path: str, env: dict[str, str] | None, local: str
) -> bool:
    upstream = run_git_capturing(
        git_root,
        "cat-file",
        "--filters",
        f":2:{rel_path}",
        preserve_newlines=True,
        env=env,
    )
    if upstream.returncode != 0:
        return False
    result = merge_log_texts(upstream.stdout, local)
    if result.text is None:
        logger.warning(
            "git_conflict_log_merge_fallback path=%s reason=%s", rel_path, result.reason
        )
        return False
    atomic_write(git_root / rel_path, os.fsencode(result.text))
    run_git(git_root, "add", pathspecs=[rel_path], env=env)
    logger.info(
        "git_conflict_log_merged path=%s entries_added=%d", rel_path, result.added
    )
    return True


def _accept_upstream(
    git_root: Path,
    rel_path: str,
    env: dict[str, str] | None,
    generated_index: collections.abc.Callable[[Path], bool] | None,
) -> None:
    """Take upstream's side of one conflicting path and stage the result.

    During a rebase ``--ours`` is the branch being rebased onto (upstream) and
    ``--theirs`` the commit being replayed (our local MCP commit). A reserved
    file upstream deleted is the one exception to taking upstream: a designated
    generated index keeps the local copy for regeneration, any other stays
    deleted with its local bytes already saved for a sibling. A concept
    deleted upstream still raises.

    Args:
        git_root: Working-tree root.
        rel_path: Conflicting path, relative to *git_root*.
        env: Optional Git environment.
        generated_index: Optional authority check for generated indexes.

    Raises:
        subprocess.CalledProcessError: A git step failed and no exception applies.
    """
    try:
        run_git(git_root, "checkout", "--ours", pathspecs=[rel_path], env=env)
    except subprocess.CalledProcessError:
        if _upstream_deleted_generated(git_root, rel_path, env, generated_index):
            run_git(git_root, "checkout", "--theirs", pathspecs=[rel_path], env=env)
        elif is_okf_reserved_file(rel_path) and _upstream_deleted(
            git_root, rel_path, env
        ):
            run_git(git_root, "rm", pathspecs=[rel_path], env=env)
            return
        else:
            raise
    run_git(git_root, "add", pathspecs=[rel_path], env=env)


def _upstream_deleted_generated(
    git_root: Path,
    rel_path: str,
    env: dict[str, str] | None,
    generated_index: collections.abc.Callable[[Path], bool] | None,
) -> bool:
    """Recognize a designated index with an absent upstream conflict stage."""
    return (
        generated_index is not None
        and generated_index(git_root / rel_path)
        and _upstream_deleted(git_root, rel_path, env)
    )


def _upstream_deleted(
    git_root: Path, rel_path: str, env: dict[str, str] | None
) -> bool:
    """Recognize a conflict whose upstream stage is absent and local stage present."""
    stages = _conflict_stages(git_root, rel_path, env)
    return stages is not None and "2" not in stages and "3" in stages


def _conflict_stages(
    git_root: Path, rel_path: str, env: dict[str, str] | None
) -> set[str] | None:
    result = run_git_capturing(
        git_root, "ls-files", "--unmerged", "-z", pathspecs=[rel_path], env=env
    )
    if result.returncode:
        return None
    return {
        entry.partition("\t")[0].split()[-1]
        for entry in result.stdout.split("\0")
        if entry
    }


def resolve_conflicts_safely(
    git_root: Path,
    env: dict[str, str] | None,
    from_sha: str,
    *,
    token: str | None,
    resolve_fn: collections.abc.Callable[
        [Path, dict[str, str] | None], list[tuple[str, str]]
    ]
    | None = None,
) -> tuple[list[tuple[str, str]] | None, PullResult | None]:
    """Defensive wrapper around :func:`resolve_rebase_conflicts`.

    Catches the case where conflict resolution itself raises mid-loop,
    leaving the repository in a half-rebased state.  On exception:
    logs at ERROR with traceback, runs ``git rebase --abort`` defensively
    (logging WARNING if the abort itself fails — but not failing the
    overall recovery), and returns an early-exit ``PullResult`` so the
    caller can surface ``conflict_resolution_failed`` without a leftover
    ``rebase-merge`` directory.

    Args:
        git_root: Working-tree root.
        env: Optional GIT_ASKPASS environment.
        from_sha: HEAD SHA captured by the caller before the rebase
            attempt; reused on the failure path so the returned result
            has consistent ``from_sha == to_sha`` semantics.
        token: PAT used for redacting sensitive text in log messages.
        resolve_fn: Optional override for the conflict-resolution
            callable.  Defaults to :func:`resolve_rebase_conflicts`
            (resolved from this module's globals at call time, so tests
            monkeypatch ``conflict.resolve_rebase_conflicts`` directly;
            #893 removed the strategy-level delegation shims).

    Returns:
        ``(saved, None)`` on success — ``saved`` is the list of
        ``(rel_path, mcp_content)`` tuples from
        :func:`resolve_rebase_conflicts`.

        ``(None, PullResult)`` on failure — caller should return the
        ``PullResult`` immediately.
    """
    _resolve = resolve_fn if resolve_fn is not None else resolve_rebase_conflicts
    try:
        saved = _resolve(git_root, env)
    except Exception:
        logger.error(
            "git_conflict_resolution_raised action=abort_rebase",
            exc_info=True,
        )
        abort_proc = run_git_capturing(git_root, "rebase", "--abort", env=env)
        if abort_proc.returncode != 0:
            logger.warning(
                "git_conflict_defensive_abort_failed stderr=%s",
                log_git_stderr(abort_proc.stderr or "", token),
            )
        return None, PullResult.head_unchanged_failure(
            from_sha, PULL_REASON_CONFLICT_RESOLUTION_FAILED
        )
    return saved, None


def rebase_in_progress(
    git_root: Path,
    env: dict[str, str] | None,
    *,
    token: str | None,
) -> bool:
    """Return True if a rebase is in progress in this working tree.

    Reliable signal: the existence of ``.git/rebase-merge`` or
    ``.git/rebase-apply`` directories.  ``REBASE_HEAD`` ref is NOT
    reliable — git keeps it around after a successful ``rebase
    --continue`` for use as a backup reference, so its mere existence
    does not mean a rebase is in flight.  Resolves ``GIT_DIR`` via
    ``rev-parse`` so this works inside worktrees and submodules where
    the directory is not the repo's literal ``.git``.

    On ``rev-parse --git-dir`` failure (which means we genuinely cannot
    tell), this conservatively returns ``True`` so the caller's abort
    runs — abort on a clean tree fails loudly (and is logged), but
    failing to abort a real in-progress rebase would leave the repo
    wedged for every subsequent ``force_pull``.  The underlying
    rev-parse failure is logged at ERROR with token-redacted stderr.

    Args:
        git_root: Working-tree root.
        env: Optional GIT_ASKPASS environment.
        token: PAT used for redacting sensitive text in log messages.

    Returns:
        ``True`` if a rebase appears to be in progress (or if we cannot
        tell); ``False`` only when ``rev-parse --git-dir`` succeeded
        AND no ``rebase-merge`` / ``rebase-apply`` directory exists.
    """
    git_dir_proc = run_git_capturing(git_root, "rev-parse", "--git-dir", env=env)
    if git_dir_proc.returncode != 0:
        logger.error(
            "git_conflict_git_dir_lookup_failed "
            "action=assume_rebase_in_progress stderr=%s",
            log_git_stderr(git_dir_proc.stderr or "", token),
        )
        return True

    git_dir = Path(git_dir_proc.stdout.strip())
    if not git_dir.is_absolute():
        git_dir = git_root / git_dir
    try:
        return is_directory(git_dir / "rebase-merge") or is_directory(
            git_dir / "rebase-apply"
        )
    except OSError as exc:
        # Cannot tell: assume a rebase, as for a failed rev-parse above, so
        # the caller's abort runs rather than wedging every later pull
        # (#661). Never "no rebase" on a refused stat (#1625).
        logger.error(
            "git_conflict_rebase_dir_stat_failed action=assume_rebase_in_progress "
            "path=%s error=%s",
            git_dir,
            exc,
        )
        return True


def abort_in_progress_rebase(
    git_root: Path,
    env: dict[str, str] | None,
    *,
    token: str | None,
) -> bool:
    """Run ``git rebase --abort`` synchronously.

    Args:
        git_root: Working-tree root.
        env: Optional GIT_ASKPASS environment.
        token: PAT used for redacting sensitive text in log messages.

    Returns:
        ``True`` if abort succeeded; ``False`` if abort itself failed
        (in which case the caller should bail out — the working tree
        may be inconsistent).  Failure is logged at ERROR with
        token-redacted stderr.
    """
    abort_proc = run_git_capturing(git_root, "rebase", "--abort", env=env)
    if abort_proc.returncode != 0:
        logger.error(
            "git_conflict_abort_failed stderr=%s",
            log_git_stderr(abort_proc.stderr or "", token),
        )
        return False
    return True


def latest_log_snapshots(
    git_root: Path, env: dict[str, str] | None, saved: list[tuple[str, str]], ref: str
) -> list[tuple[str, str]]:
    """Replace saved logs with the original tip in working-tree form after an abort.

    Missing or unreadable blobs are omitted so the caller reports them unsaved
    instead of overwriting a local deletion with the upstream copy.

    Args:
        git_root: Working-tree root.
        env: Optional Git environment.
        saved: Previously saved conflict contents.
        ref: Original local branch tip.

    Returns:
        Saved contents with log snapshots refreshed from the original tip.
    """
    refreshed = []
    for path, content in saved:
        if Path(path).name == "log.md":
            result = run_git_capturing(
                git_root,
                "cat-file",
                "--filters",
                f"{ref}:{path}",
                preserve_newlines=True,
                env=env,
            )
            if result.returncode != 0:
                continue
            content = result.stdout
        refreshed.append((path, content))
    return refreshed


def restore_upstream_paths(
    git_root: Path,
    env: dict[str, str] | None,
    saved: list[tuple[str, str]],
    ref: str,
    *,
    token: str | None,
) -> list[tuple[str, str]]:
    """Restore upstream content for each conflict path after rebase abort.

    After ``git rebase --abort`` the working tree reverts to the
    pre-rebase MCP state — every file in ``saved`` again contains the
    MCP version, not the upstream version.  For each path we run
    ``git checkout <ref> -- <path>`` to bring back the upstream
    bytes so :func:`write_conflict_files` reads the right side
    (canonical = upstream, sibling = MCP).

    On per-path checkout failure (file deleted upstream, permission
    error, etc.), the path is DROPPED from the returned list — writing
    a sibling that contains the same MCP bytes as the canonical path
    would defeat the "remote wins, local preserved" invariant.  Each
    drop is logged at ERROR with the path name and token-redacted
    stderr so an operator can investigate.

    Args:
        git_root: Working-tree root.
        env: Optional GIT_ASKPASS environment.
        saved: List of ``(rel_path, mcp_content)`` tuples returned by
            :func:`resolve_conflicts_safely`.
        ref: Remote-tracking ref to restore from (``origin/<branch>``).
        token: PAT used for redacting sensitive text in log messages.

    Returns:
        Subset of ``saved`` whose upstream restore succeeded.  May be
        empty if every checkout failed.
    """
    restored: list[tuple[str, str]] = []
    for rel_path, mcp_content in saved:
        checkout_proc = run_git_capturing(
            git_root,
            "checkout",
            ref,
            pathspecs=[rel_path],
            env=env,
        )
        if checkout_proc.returncode != 0:
            logger.error(
                "git_conflict_upstream_restore_failed "
                "path=%r action=drop_sibling stderr=%s",
                rel_path,
                log_git_stderr(checkout_proc.stderr or "", token),
            )
            continue
        restored.append((rel_path, mcp_content))
    return restored


def write_conflict_files(
    git_root: Path,
    saved: list[tuple[str, str]],
    env: dict[str, str] | None,
    *,
    commit_name: str,
    commit_email: str,
    token: str | None,
) -> list[str] | None:
    """Write conflict files and add conflict frontmatter to both sides.

    Reserved index and log siblings preserve the local text verbatim without
    reading or annotating the original. For other saved paths:

    1. Write the MCP version as ``<stem>.conflict-mcp-<timestamp><ext>``
       with :data:`CONFLICT_WITH_KEY` and :data:`CONFLICT_DATE_KEY`
       frontmatter.
    2. Merge the same two keys into the original
       file's existing frontmatter.  If the original cannot be read or
       rewritten (removed/inaccessible after the existence check, or not
       valid UTF-8), its update is skipped with a logged warning — the
       conflict sibling is still written and counted.

    Returns:
        List of conflict file relative paths that were written and
        committed.  Returns ``None`` when the final ``git commit`` step
        failed (nothing-to-commit, hook failure, signing failure, etc.)
        so callers can surface ``conflict_resolution_failed`` instead of
        implying a successful conflict-resolution commit.  Returns an
        empty list when *saved* is empty (nothing to do).
    """
    now = datetime.datetime.now(tz=datetime.UTC)
    timestamp = now.strftime("%Y%m%d-%H%M%S")
    conflict_date = now.isoformat(timespec="seconds")
    written: list[str] = []
    # Originals we actually rewrote with conflict frontmatter. Only these
    # get staged into the conflict commit — an original whose update was skipped
    # (#662 OSError/UnicodeDecodeError guard) must NOT be re-staged here (#675).
    updated_originals: list[str] = []

    for rel_path, mcp_content in saved:
        original = Path(rel_path)
        conflict_name = f"{original.stem}.conflict-mcp-{timestamp}{original.suffix}"
        conflict_rel = str(original.parent / conflict_name)

        if is_okf_reserved_file(rel_path):
            written.append(_write_reserved_sibling(git_root, conflict_rel, mcp_content))
            continue

        # --- Write conflict file (MCP version) ---
        try:
            post = parse_frontmatter(mcp_content)
        except Exception:
            # If frontmatter parsing fails, treat as plain content.
            logger.warning(
                "git_conflict_frontmatter_parse_failed path=%s fallback=plain_content",
                conflict_rel,
                exc_info=True,
            )
            post = frontmatter.Post(mcp_content)

        post.metadata[CONFLICT_WITH_KEY] = rel_path
        post.metadata[CONFLICT_DATE_KEY] = conflict_date

        conflict_abs = git_root / conflict_rel
        conflict_abs.parent.mkdir(parents=True, exist_ok=True)
        conflict_abs.write_text(
            frontmatter.dumps(post, handler=YAML12_HANDLER, sort_keys=False),
            encoding="utf-8",
        )

        # --- Update original file with conflict frontmatter ---
        original_abs = git_root / rel_path
        try:
            original_present = path_exists(original_abs)
        except OSError:
            # Treated as present so the read below fails into its handler,
            # which skips just this original (#1625).
            original_present = True
        if original_present:
            try:
                # Read once and reuse this content for the parse-failure
                # fallback below (the prior version re-read the file there). The
                # read_text and write_text both sit inside this try, so if the
                # original was removed/became inaccessible after the existence
                # check (TOCTOU) or is not valid UTF-8, the error is caught below
                # and skips just this original's update instead of crashing the
                # whole pull.
                content = read_text_utf8(original_abs)
                try:
                    orig_post = parse_frontmatter(content)
                except Exception:
                    logger.warning(
                        "git_conflict_original_frontmatter_parse_failed "
                        "path=%s fallback=plain_content",
                        rel_path,
                        exc_info=True,
                    )
                    orig_post = frontmatter.Post(content)
                orig_post.metadata[CONFLICT_WITH_KEY] = conflict_rel
                orig_post.metadata[CONFLICT_DATE_KEY] = conflict_date
                original_abs.write_text(
                    frontmatter.dumps(
                        orig_post, handler=YAML12_HANDLER, sort_keys=False
                    ),
                    encoding="utf-8",
                )
                updated_originals.append(rel_path)
            except (OSError, UnicodeDecodeError):
                # OSError: removed/inaccessible after the existence check (TOCTOU), permission,
                # or a write-back failure. UnicodeDecodeError (a ValueError, not an
                # OSError): the original is not valid UTF-8, so we cannot read it as
                # text to merge frontmatter. Either way, skip just this original's
                # update; the conflict sibling is already written.
                logger.warning(
                    "git_conflict_original_update_failed path=%s action=skip_update",
                    rel_path,
                    exc_info=True,
                )

        written.append(conflict_rel)

    if not written:
        return written

    # Stage only the files we actually touched: originals we rewrote with
    # conflict frontmatter (NOT ones whose update was skipped — #675;
    # re-staging a skipped original here would needlessly re-add an untouched
    # file, or stage a *deletion* for a TOCTOU-removed one) plus the new
    # conflict siblings. A skipped original keeps whatever the rebase already
    # staged for it (the upstream version), which the pathspec-less commit
    # below still captures.
    paths_to_add = updated_originals + written
    run_git(git_root, "add", pathspecs=paths_to_add, env=env)

    n = len(written)
    file_list = ", ".join(written)
    # Conflict resolution runs on the pull background thread, with no acting
    # Principal (#1160) — per-user attribution does not apply here.  Use the
    # static server identity directly.
    # NOTE: this commit is pathspec-less — it commits the whole staged index,
    # not just ``paths_to_add``. That is intentional: it also captures upstream
    # content already staged during conflict resolution (by the rebase's merge,
    # or by the ``checkout <ref>`` (``origin/<branch>``) restore on the
    # rebase-abort path). It
    # relies on the caller holding ``_lock`` so no unrelated change is staged.
    commit_result = run_git_capturing(
        git_root,
        "-c",
        f"user.name={commit_name}",
        "-c",
        f"user.email={commit_email}",
        "commit",
        "-m",
        f"conflict: saved {n} MCP version(s) for manual reconciliation\n\n{file_list}",
        env=env,
        whole_repo=True,
    )
    if commit_result.returncode != 0:
        # DEBUG for the reason given at the loop-cap line above (#1287): this
        # outcome marks the clone unsynced, and the tracker logs that once.
        logger.debug(
            "git_conflict_commit_failed rc=%d stderr=%s",
            commit_result.returncode,
            log_git_stderr(
                commit_result.stderr or commit_result.stdout or "",
                token,
            ),
        )
        return None

    return written


def _write_reserved_sibling(git_root: Path, conflict_rel: str, content: str) -> str:
    target = git_root / conflict_rel
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(target, os.fsencode(content))
    return conflict_rel
