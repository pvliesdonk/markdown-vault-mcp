#!/usr/bin/env python3
"""Fail when a merge commit on main came from the wrong kind of pull request.

``main`` takes a squash from an issue or feature pull request and a merge
commit from two kinds only: an integration branch's final pull request
(``docs/contribute/integration-branches.md``) and a release port pull request
(``docs/contribute/release-process.md``, "Stabilisation branches").  A ruleset
cannot say so: its pull request rule names the allowed merge methods and no
head branch (``docs/design/reference/github-rulesets.md``, "Merge methods").
The ``Merge method`` job of ``ci.yml`` runs this script on every push to
``main``, so it reports a wrong merge after the fact; it cannot prevent one.

Only the first-parent line of the push is read: a merge of ``main`` inside
an integration branch, and the merge of the release commit inside a port
branch, belong to that branch's history and pass.

Usage, with ``REPO`` set to ``owner/name`` and ``gh`` signed in::

    python3 scripts/check_merge_method.py BEFORE AFTER

Exits 0 when every new merge commit is allowed, 1 otherwise, after printing
one GitHub workflow error annotation for each commit that is not.  It also
exits 1, naming the command that failed, when git does not have ``BEFORE``:
that is a force-push to ``main``, which the ruleset refuses without a bypass
and which is worth a red run of its own.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

# Head branches whose pull request is merged with a merge commit: an epic's
# integration branch, and the branch scripts/port_bookkeeping.sh opens a
# release port from.
MERGE_COMMIT_PREFIXES = ("integration/", "knope/port/")
RULE = (
    "only an integration branch's final pull request and a release port "
    "pull request are merged with a merge commit"
)
_ZERO = re.compile(r"0{40}|0{64}")

Pulls = list[dict[str, Any]]


def _run(*command: str) -> str:
    return subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def merge_commits(before: str, after: str) -> list[str]:
    """List the merge commits a push added to the branch itself.

    Args:
        before: The commit the branch pointed to before the push, or all
            zeros when the push created the branch; then only ``after`` is
            looked at.
        after: The commit the branch points to now.

    Returns:
        The merge commits on the first-parent line, oldest first.

    Raises:
        subprocess.CalledProcessError: When git does not have a commit.
    """
    commits = (
        ["--no-walk", after] if _ZERO.fullmatch(before) else [f"{before}..{after}"]
    )
    return _run(
        "git", "rev-list", "--first-parent", "--min-parents=2", "--reverse", *commits
    ).splitlines()


def source_branch(pulls: Pulls, sha: str, repo: str) -> str | None:
    """Name the head branch of the pull request that was merged as ``sha``.

    A fork can name a branch ``integration/x`` too, so a head branch that is
    not in ``repo`` is given as ``fork:<branch>``.

    Args:
        pulls: The pull requests GitHub's API lists for the commit.
        sha: The merge commit.
        repo: The repository the commit is in, as ``owner/name``.

    Returns:
        The head branch, or ``None`` when no listed pull request was merged
        as ``sha``.
    """
    for pull in pulls:
        if pull.get("merge_commit_sha") != sha:
            continue
        head = pull["head"]
        # GitHub gives null for the repository of a deleted fork.
        if head["repo"] is None or head["repo"]["full_name"] != repo:
            return f"fork:{head['ref']}"
        ref: str = head["ref"]
        return ref
    return None


def problems(shas: Sequence[str], head_ref: Callable[[str], str | None]) -> list[str]:
    """Say which merge commits no integration or port pull request made.

    Args:
        shas: The merge commits to check.
        head_ref: Gives the head branch of the pull request that was merged
            as a commit, or ``None`` when there is none.

    Returns:
        One sentence for each commit that is not allowed, in order.
    """
    found: list[str] = []
    for sha in shas:
        ref = head_ref(sha)
        if ref is None:
            # GitHub may not have tied the commit to its pull request yet.
            found.append(
                f"{sha[:9]}: merge commit that is no pull request's merge; {RULE}. "
                "Re-run this job if it was merged as one of those"
            )
        elif not ref.startswith(MERGE_COMMIT_PREFIXES):
            found.append(f"{sha[:9]}: merge commit from `{ref}`; {RULE}")
    return found


def _pulls_of_commit(repo: str, sha: str) -> Pulls:
    """Ask GitHub for the pull requests associated with ``sha``.

    What the endpoint lists for a commit on the default branch:
    ``docs/design/reference/github-commit-pull-requests.md``.
    """
    pulls: Pulls = json.loads(_run("gh", "api", f"repos/{repo}/commits/{sha}/pulls"))
    return pulls


def main(
    argv: Sequence[str] | None = None,
    pulls_of_commit: Callable[[str, str], Pulls] = _pulls_of_commit,
) -> int:
    """Check the commits of one push.

    Args:
        argv: The command line, without the program name.
        pulls_of_commit: Gives the pull requests GitHub associates with a
            commit of a repository; the default asks ``gh``.

    Returns:
        Process exit status: 0 when every new merge commit is allowed, 1
        when one is not or when git or ``gh`` failed.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Fail when a merge commit on main came from a pull request that "
            "is neither an integration branch's nor a release port."
        )
    )
    parser.add_argument("before", help="the commit main pointed to before the push")
    parser.add_argument("after", help="the commit main points to now")
    args = parser.parse_args(argv)
    repo = os.environ.get("REPO")
    if not repo:
        parser.error("set REPO to the repository, as owner/name")
    try:
        found = problems(
            merge_commits(args.before, args.after),
            head_ref=lambda sha: source_branch(pulls_of_commit(repo, sha), sha, repo),
        )
    except subprocess.CalledProcessError as error:
        # A commit git does not have, or a refused API call: one line, not a
        # traceback.
        command = " ".join(error.cmd[:2])
        reason = (error.stderr or "").strip().splitlines()
        detail = reason[0] if reason else f"exit status {error.returncode}"
        print(f"merge-method: {command} failed: {detail}", file=sys.stderr)
        return 1
    except OSError as error:
        # git or gh not on PATH.
        print(f"merge-method: {error}", file=sys.stderr)
        return 1
    for problem in found:
        print(f"merge-method: {problem}", file=sys.stderr)
        print(f"::error title=Merge method::{problem}")
    if not found:
        print("Merge method OK: no merge commit that is not allowed.")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
