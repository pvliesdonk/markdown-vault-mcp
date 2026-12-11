"""Choose which tests a CI test run selects (#2796).

A pull request runs small and medium tests; large tests (the Docker
PostgreSQL fixture and the browser, marked by ``tests/fixtures/large_tests.py``)
run after merge and on a schedule. Three kinds of pull request run them too:

- a release pull request (head ``knope/prepare/<base>``), because merging it
  ships the tree and nothing later tests it before the tag;
- on the coverage run, a pull request that changes a path
  ``postgres-range.yml`` watches, because only large tests cover the
  PostgreSQL store, and the patch-coverage check would otherwise fail;
- a pull request whose changed files could not be listed.

Every other event runs everything. The output is the expression to pass to
``pytest -m``; it always keeps quarantined tests out, as ``pyproject.toml``'s
own ``-m`` does, because a command-line ``-m`` replaces that one.

Usage::

    git diff --name-only HEAD^1 HEAD | python3 scripts/test_selection.py \\
        --event pull_request --head-ref <branch> [--coverage]

The changed paths arrive on standard input, one per line; pass
``--diff-unavailable`` when they could not be listed.
"""

from __future__ import annotations

import argparse
import sys
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TextIO

import yaml

EVERYTHING = "not quarantine"
WITHOUT_LARGE = "not quarantine and not large"
RELEASE_HEAD_PREFIX = "knope/prepare/"
RANGE_WORKFLOW = Path(__file__).resolve().parents[1] / (
    ".github/workflows/postgres-range.yml"
)


def postgres_paths(workflow: Path = RANGE_WORKFLOW) -> list[str]:
    """Return the path patterns that run the PostgreSQL range on a pull request.

    Args:
        workflow: The ``postgres-range.yml`` workflow file.

    Returns:
        The ``on.pull_request.paths`` patterns.
    """
    data = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    # PyYAML reads the bare key `on` as the boolean True.
    triggers = data.get("on", data.get(True))
    return list(triggers["pull_request"]["paths"])


def touches(changed: list[str], patterns: list[str]) -> bool:
    """Return whether any changed path matches a workflow path pattern.

    ``fnmatch``'s ``*`` also matches ``/``, so a pattern matches at least
    the paths GitHub's filter does; a wider match only runs more tests.

    Args:
        changed: Repository-relative paths the pull request changes.
        patterns: GitHub workflow path patterns.

    Returns:
        ``True`` when a path matches a pattern.
    """
    return any(fnmatchcase(path, pattern) for path in changed for pattern in patterns)


def selection(
    event: str,
    head_ref: str,
    changed: list[str] | None,
    *,
    coverage: bool,
    patterns: list[str],
) -> str:
    """Return the ``pytest -m`` expression for one test run.

    Args:
        event: The GitHub event name.
        head_ref: The pull request's head branch; empty for other events.
        changed: The paths the pull request changes, or ``None`` when they
            could not be listed.
        coverage: Whether this is the run that measures patch coverage.
        patterns: The path patterns that bring large tests into the
            coverage run.

    Returns:
        ``EVERYTHING`` or ``WITHOUT_LARGE``.
    """
    if event != "pull_request" or head_ref.startswith(RELEASE_HEAD_PREFIX):
        return EVERYTHING
    if changed is None:
        return EVERYTHING
    if coverage and touches(changed, patterns):
        return EVERYTHING
    return WITHOUT_LARGE


def main(argv: list[str] | None = None, stdin: TextIO | None = None) -> int:
    """Print the ``pytest -m`` expression for one CI test run.

    Args:
        argv: Command-line arguments; ``None`` reads ``sys.argv``.
        stdin: The changed paths, one per line; ``None`` reads ``sys.stdin``.

    Returns:
        ``0``.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--event", required=True)
    parser.add_argument("--head-ref", default="")
    parser.add_argument(
        "--diff-unavailable",
        action="store_true",
        help="the changed paths could not be listed; stdin is not read",
    )
    parser.add_argument("--coverage", action="store_true")
    args = parser.parse_args(argv)
    changed = None
    if not args.diff_unavailable:
        source = sys.stdin if stdin is None else stdin
        changed = [line for line in source.read().splitlines() if line]
    sys.stdout.write(
        selection(
            args.event,
            args.head_ref,
            changed,
            coverage=args.coverage,
            patterns=postgres_paths(),
        )
        + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
