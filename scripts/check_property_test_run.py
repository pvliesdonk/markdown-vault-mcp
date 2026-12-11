"""Refuse a release unless its commit's Property tests run passed (#2843).

Release Prepare runs this before it drafts a release PR. The commit being
released is the head of the dispatched ref; the Property tests workflow runs
on every push to `main` and `release/**`, with ten times the Hypothesis
examples. A release proceeds when any run of that workflow for the commit
concluded successfully, so a passing re-run after a failure counts.

Usage::

    python3 scripts/check_property_test_run.py --sha <commit>
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections.abc import Callable

WORKFLOW = "property-tests.yml"

Gh = Callable[[list[str], str | None], str]


def verdict(runs: list[dict[str, str]], sha: str) -> tuple[bool, str]:
    """Decide whether the commit may be released, from its Property tests runs.

    Args:
        runs: The workflow's runs for the commit, as ``gh run list --json``
            returns them (``status``, ``conclusion``, ``url``, ``createdAt``).
        sha: The commit being released, named in the message.

    Returns:
        Whether the release may proceed, and the message to print.
    """
    passed = [run for run in runs if run.get("conclusion") == "success"]
    if passed:
        return True, f"Property tests passed for {sha}: {passed[0]['url']}"
    running = [run for run in runs if run.get("status") != "completed"]
    if running:
        return False, (
            f"Property tests are still running for {sha} ({running[0]['url']}); "
            "re-dispatch Release Prepare once the run passes."
        )
    if not runs:
        return False, (
            f"No Property tests run exists for {sha}. The workflow runs on every "
            "push to main and release/**; dispatch it on this ref "
            f"(gh workflow run {WORKFLOW} --ref <ref>) and re-dispatch Release "
            "Prepare once it passes."
        )
    latest = max(runs, key=lambda run: run.get("createdAt", ""))
    return False, (
        f"The Property tests run for {sha} concluded "
        f"{latest.get('conclusion') or 'without a result'}: {latest['url']}. "
        "Fix the failure, or re-run it if it was not the code, and re-dispatch "
        "Release Prepare once a run passes."
    )


def runs_for(sha: str, gh: Gh) -> list[dict[str, str]]:
    """Return the Property tests runs for *sha*.

    Args:
        sha: The commit.
        gh: Runs ``gh`` with the given arguments and optional stdin, returning
            stdout and raising on a non-zero exit.

    Returns:
        The runs, newest first, as ``gh run list --json`` reports them.
    """
    listed = gh(
        [
            "run",
            "list",
            "--workflow",
            WORKFLOW,
            "--commit",
            sha,
            "--limit",
            "50",
            "--json",
            "status,conclusion,url,createdAt",
        ],
        None,
    )
    loaded = json.loads(listed)
    if not isinstance(loaded, list):
        raise TypeError(f"gh run list returned {type(loaded).__name__}, not a list")
    return loaded


def _run_gh(args: list[str], stdin: str | None) -> str:
    executable = shutil.which("gh")
    if executable is None:
        raise FileNotFoundError("gh is not on PATH")
    done = subprocess.run(  # noqa: S603, RUF100 -- fixed executable and argv list, no shell
        [executable, *args], input=stdin, capture_output=True, text=True, check=True
    )
    return done.stdout


def main(argv: list[str] | None = None, gh: Gh = _run_gh) -> int:
    """Print the verdict for one commit, and fail when it may not be released.

    Args:
        argv: Command-line arguments; ``None`` reads ``sys.argv``.
        gh: Runs ``gh``; the real command line unless a test passes a double.

    Returns:
        ``0`` when the release may proceed, ``1`` otherwise.
    """
    parser = argparse.ArgumentParser(
        description="Refuse a release unless its commit's Property tests run passed."
    )
    parser.add_argument("--sha", required=True)
    args = parser.parse_args(argv)
    ok, message = verdict(runs_for(args.sha, gh), args.sha)
    if ok:
        sys.stdout.write(f"{message}\n")
        return 0
    sys.stdout.write(f"::error::{message}\n")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
