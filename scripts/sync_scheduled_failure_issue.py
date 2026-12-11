"""Open, refresh or close one tracking issue per watched workflow (#2792, #2842).

Run by `.github/workflows/scheduled-failure.yml` after a watched run on `main`
completes: a scheduled run of a listed workflow, or a push run of Property
tests. A failed run opens the workflow's tracking issue, or comments on the
open one; a successful run closes it. Any other conclusion (cancelled,
skipped) changes nothing.

Usage (the workflow passes these from ``github.event.workflow_run``)::

    python3 scripts/sync_scheduled_failure_issue.py \\
        --workflow "<name>" --conclusion <conclusion> --run-url <url>
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections.abc import Callable

ISSUE_LABEL = "ci"
FAILED = frozenset({"failure", "timed_out", "startup_failure"})
FOOTER = (
    "---\n"
    "_Agent-authored: written by `.github/workflows/scheduled-failure.yml` "
    "(a script written with [Claude Code](https://claude.ai/code)) under the "
    "repository's Actions token. Observation, not a decision by the account "
    "holder._\n"
)

Gh = Callable[[list[str], str | None], str]


def issue_title(workflow: str) -> str:
    """Return the fixed title of *workflow*'s tracking issue.

    Args:
        workflow: The workflow's ``name:``.

    Returns:
        The title, the same for every run of that workflow.
    """
    return f"{workflow} failed on main"


def _open_issue(gh: Gh, title: str) -> dict[str, object] | None:
    listed = json.loads(
        gh(
            [
                "issue",
                "list",
                "--state",
                "open",
                "--label",
                ISSUE_LABEL,
                "--limit",
                "200",
                "--json",
                "number,title",
            ],
            None,
        )
    )
    return next((issue for issue in listed if issue["title"] == title), None)


def sync_issue(workflow: str, conclusion: str, run_url: str, gh: Gh) -> str:
    """Bring *workflow*'s tracking issue in line with a run's conclusion.

    Args:
        workflow: The workflow's ``name:``.
        conclusion: The run's conclusion, as GitHub reports it.
        run_url: The completed run, cited in the issue.
        gh: Runs ``gh`` with the given arguments and optional stdin, returning
            stdout and raising on a non-zero exit.

    Returns:
        What it did: ``created``, ``commented``, ``closed`` or ``none``.
    """
    title = issue_title(workflow)
    if conclusion not in FAILED and conclusion != "success":
        return "none"
    issue = _open_issue(gh, title)
    if conclusion == "success":
        if issue is None:
            return "none"
        comment = f"The run {run_url} succeeded.\n\n"
        gh(
            ["issue", "close", str(issue["number"]), "--comment", comment + FOOTER],
            None,
        )
        return "closed"
    if issue is None:
        body = (
            f"A run of the `{workflow}` workflow on `main` failed "
            f"({conclusion}): {run_url}\n\n"
            "Each later failed run adds a comment here, and the next successful "
            "one closes this issue.\n\n" + FOOTER
        )
        args = ["issue", "create", "--title", title, "--label", ISSUE_LABEL]
        gh([*args, "--body-file", "-"], body)
        return "created"
    comment = f"The run {run_url} failed again ({conclusion}).\n\n"
    gh(["issue", "comment", str(issue["number"]), "--body-file", "-"], comment + FOOTER)
    return "commented"


def _run_gh(args: list[str], stdin: str | None) -> str:
    executable = shutil.which("gh")
    if executable is None:
        raise FileNotFoundError("gh is not on PATH")
    done = subprocess.run(  # noqa: S603, RUF100 -- fixed executable and argv list, no shell
        [executable, *args], input=stdin, capture_output=True, text=True, check=True
    )
    return done.stdout


def main(argv: list[str] | None = None) -> int:
    """Sync the tracking issue for one completed watched run.

    Args:
        argv: Command-line arguments; ``None`` reads ``sys.argv``.

    Returns:
        The process exit status.
    """
    parser = argparse.ArgumentParser(
        description="Sync the tracking issue for one completed watched run."
    )
    parser.add_argument("--workflow", required=True)
    parser.add_argument("--conclusion", required=True)
    parser.add_argument("--run-url", required=True)
    args = parser.parse_args(argv)
    outcome = sync_issue(args.workflow, args.conclusion, args.run_url, _run_gh)
    sys.stdout.write(f"{outcome}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
