"""What a conflicted pull does, and the earlier rebase-conflict mechanics.

The policy is :func:`resolve_conflicts`: given the conflicts an engine met
while integrating two revisions, it decides what stands at each conflicted
path and what is kept beside it, and runs no command.  The other copy's
version stands; this copy's version is kept as a
``<stem>.conflict-mcp-<timestamp><suffix>`` sibling.

The functions before it are the mechanics of the rebase a pull used to run.
No pull calls them any more.  Their contract: the CALLER holds
``GitWriteStrategy._lock`` and a rebase is in progress (or being driven) on
``git_root``; they take no lock of their own.  Subprocess calls are
module-qualified (``subprocess.run``, or ``run_git_capturing`` from
``git/_run.py``) so the test suite's global ``subprocess.run`` monkeypatch
still intercepts them.
"""

from __future__ import annotations

import datetime
import logging
import subprocess
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, NamedTuple

import frontmatter

from markdown_vault_mcp._yaml12 import YAML12_HANDLER
from markdown_vault_mcp.git._engine import Standing
from markdown_vault_mcp.git._run import literal_pathspec, run_git_capturing
from markdown_vault_mcp.git.health import log_git_stderr
from markdown_vault_mcp.git.types import (
    PULL_REASON_CONFLICT_RESOLUTION_FAILED,
    PullResult,
)
from markdown_vault_mcp.scanner import parse_frontmatter
from markdown_vault_mcp.utils.fs import is_directory, path_exists
from markdown_vault_mcp.utils.text import decode_utf8, read_text_utf8

if TYPE_CHECKING:
    import collections.abc
    from collections.abc import Callable, Sequence

    from markdown_vault_mcp.git._engine import Conflict, Stored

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
) -> list[tuple[str, str]]:
    """Resolve rebase conflicts by accepting theirs and saving ours.

    Called when ``git rebase <ref>`` (the resolved ``origin/<branch>``
    remote-tracking ref) has stopped at a conflict.
    For each conflicting file, saves the MCP version from
    ``REBASE_HEAD``, then accepts the upstream version via
    ``git checkout --ours``.  Continues the rebase, looping if
    multiple commits conflict.

    Returns:
        A list of ``(relative_path, saved_content)`` tuples for the
        files that had conflicts.  May be partial (not all commits
        resolved) if the iteration limit is hit; the caller is
        responsible for aborting any in-progress rebase before
        writing the conflict files.
    """
    root = str(git_root)
    saved: dict[str, str] = {}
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

        for rel_path in conflicting:
            # Save the MCP version (the commit being rebased).
            show_result = subprocess.run(
                ["git", "-C", root, "show", f"REBASE_HEAD:{rel_path}"],
                capture_output=True,
                text=True,
                env=env,
            )
            if show_result.returncode == 0:
                saved[rel_path] = show_result.stdout
            else:
                logger.warning(
                    "git_conflict_mcp_version_unreadable path=%s",
                    rel_path,
                )

            # Accept upstream's version.  During rebase, --ours is the
            # branch being rebased onto (upstream), --theirs is the
            # commit being replayed (our local MCP commit).
            subprocess.run(
                [
                    "git",
                    "-C",
                    root,
                    "checkout",
                    "--ours",
                    "--",
                    literal_pathspec(rel_path),
                ],
                capture_output=True,
                text=True,
                env=env,
                check=True,
            )
            subprocess.run(
                ["git", "-C", root, "add", "--", literal_pathspec(rel_path)],
                capture_output=True,
                text=True,
                env=env,
                check=True,
            )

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
            # Rebase completed successfully.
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
            "--",
            literal_pathspec(rel_path),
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

    For each ``(relative_path, content)`` in *saved*:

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
    root = str(git_root)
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
    subprocess.run(
        ["git", "-C", root, "add", "--", *map(literal_pathspec, paths_to_add)],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )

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
    commit_result = subprocess.run(
        [
            "git",
            "-C",
            root,
            "-c",
            f"user.name={commit_name}",
            "-c",
            f"user.email={commit_email}",
            "commit",
            "-m",
            f"conflict: saved {n} MCP version(s) for manual reconciliation\n\n{file_list}",
        ],
        capture_output=True,
        text=True,
        env=env,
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


class ConflictNotResolved(ValueError):
    """A conflict the policy does not decide; its text is the engine's account."""


class Resolution(NamedTuple):
    """What the policy decided for the conflicts of one pull.

    Attributes:
        standing: What the merged state holds at each conflicted path and at
            each sibling.
        siblings: The sibling paths, history-relative, in the conflicts'
            order.
    """

    standing: tuple[Standing, ...]
    siblings: tuple[str, ...]


def conflict_message(siblings: Sequence[str]) -> str:
    """Return what the revision that keeps *siblings* says about itself."""
    return (
        f"conflict: saved {len(siblings)} MCP version(s) for manual "
        f"reconciliation\n\n{', '.join(siblings)}"
    )


def _sibling_path(path: str, timestamp: str, taken: Callable[[str], bool]) -> str:
    """Return the first free sibling name for *path*.

    ``<stem>.conflict-mcp-<timestamp><suffix>`` in the same directory; where
    that is taken, ``-2``, ``-3`` and so on follow the timestamp.
    """
    original = PurePosixPath(path)
    number = 1
    while True:
        mark = timestamp if number == 1 else f"{timestamp}-{number}"
        name = f"{original.stem}.conflict-mcp-{mark}{original.suffix}"
        candidate = str(original.parent / name)
        if not taken(candidate):
            return candidate
        number += 1


def _note_text(
    path: str, stored: Stored | None, read: Callable[[str], bytes]
) -> str | None:
    """Return what *stored* holds as the text of the Markdown note at *path*.

    ``None`` for a path that is no ``.md`` file, which is not read, and for
    bytes that are not UTF-8.  Nothing stored reads as an empty note.
    """
    if PurePosixPath(path).suffix != ".md":
        return None
    if stored is None:
        return ""
    try:
        return decode_utf8(read(stored.object_id))
    except UnicodeDecodeError:
        return None


def _marked(
    text: str, path: str, points_at: str, date: str, *, sibling: bool = False
) -> bytes:
    """Return the note *text* with the two conflict keys in its frontmatter.

    Unreadable frontmatter is kept as body under a new block.  A note whose
    every line ends in CRLF keeps CRLF; any other comes out with LF.

    Args:
        text: The note.
        path: Where the result is to stand.
        points_at: The path of the other file of the pair.
        date: The pull's time.
        sibling: Whether *path* is the sibling, which decides the name of
            the line that reports unreadable frontmatter.
    """
    crlf = "\r\n" in text and "\n" not in text.replace("\r\n", "")
    text = text.replace("\r\n", "\n")
    try:
        post = parse_frontmatter(text)
    except Exception:
        if sibling:
            logger.warning(
                "git_conflict_frontmatter_parse_failed path=%s fallback=plain_content",
                path,
                exc_info=True,
            )
        else:
            logger.warning(
                "git_conflict_original_frontmatter_parse_failed "
                "path=%s fallback=plain_content",
                path,
                exc_info=True,
            )
        post = frontmatter.Post(text)
    post.metadata[CONFLICT_WITH_KEY] = points_at
    post.metadata[CONFLICT_DATE_KEY] = date
    marked = frontmatter.dumps(post, handler=YAML12_HANDLER, sort_keys=False)
    return (marked.replace("\n", "\r\n") if crlf else marked).encode("utf-8")


def _undecided(conflict: Conflict) -> bool:
    """Return whether *conflict* is one the policy leaves alone."""
    if conflict.kind == "contents":
        return conflict.here is None or conflict.there is None
    if conflict.kind == "removed":
        return (conflict.here is None) == (conflict.there is None)
    return True


def _kept_beside(
    conflict: Conflict, sibling: str, read: Callable[[str], bytes], date: str
) -> tuple[Standing, Standing]:
    """Return what stands at *conflict*'s path, and this copy's side at *sibling*.

    Two Markdown notes that both read as UTF-8 get the conflict keys; any
    other pair is the two stored objects, unchanged.
    """
    here, there = conflict.here, conflict.there
    ours = _note_text(conflict.path, here, read)
    theirs = _note_text(conflict.path, there, read)
    if ours is None or theirs is None:
        return Standing(conflict.path, there), Standing(sibling, here)
    kept = Standing(
        sibling,
        content=_marked(ours, sibling, conflict.path, date, sibling=True),
    )
    if there is None:
        return Standing(conflict.path), kept
    marked = _marked(theirs, conflict.path, sibling, date)
    return Standing(conflict.path, content=marked), kept


def resolve_conflicts(
    conflicts: Sequence[Conflict],
    read: Callable[[str], bytes],
    taken: Callable[[str], bool],
    when: datetime.datetime,
) -> Resolution:
    """Decide what stands at each conflicted path, and what is kept beside it.

    The other copy's version stands.  This copy's version is kept as a
    sibling named after the pull's time; where the other copy removed the
    file, the path is gone and the sibling remains.  Where this copy removed
    the file and the other changed it, the file stands and nothing is kept.
    Nothing is decided for a pull unless every conflict can be.

    Args:
        conflicts: The conflicts the engine met.
        read: Returns the bytes of a stored object, by its identifier.
        taken: Returns whether a history-relative path is already in use.
        when: The pull's time, in UTC.

    Returns:
        The standing entries to record, and the siblings among them.

    Raises:
        ConflictNotResolved: When a conflict is neither two differing files
            nor a file one side removed.
    """
    for conflict in conflicts:
        if _undecided(conflict):
            account = conflict.description or f"a conflict of kind {conflict.kind}"
            raise ConflictNotResolved(f"{conflict.path}: {account}")
    timestamp = when.strftime("%Y%m%d-%H%M%S")
    date = when.isoformat(timespec="seconds")
    standing: list[Standing] = []
    siblings: list[str] = []
    for conflict in conflicts:
        if conflict.here is None:
            standing.append(Standing(conflict.path, conflict.there))
            continue
        sibling = _sibling_path(
            conflict.path, timestamp, lambda path: path in siblings or taken(path)
        )
        siblings.append(sibling)
        standing.extend(_kept_beside(conflict, sibling, read, date))
    return Resolution(tuple(standing), tuple(siblings))
