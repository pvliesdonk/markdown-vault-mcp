#!/usr/bin/env python3
"""Refuse a pull-request body that knope would read as a breaking-change footer.

The repository squash-merges with the pull-request body as the commit
message, so every line of the body reaches ``main`` verbatim.  knope, the
release tool, reads a line that opens with ``BREAKING CHANGE:`` (or
``BREAKING-CHANGE:``) as a conventional-commit footer wherever it sits, and
takes it and the lines after it into the ``Breaking Changes`` entry of
``CHANGELOG.md`` and the GitHub release body.  In a pull-request body such a
line is prose under a heading, followed by more template sections, so the
changelog entry picks up review checklists and self-review reports (#2685).

This project marks a breaking change with ``!`` in the title alone
(``AGENTS.md``, "Breaking Changes and the ``!`` Marker"), so a body never
needs the token at the start of a line.  The check refuses it there; the
same words mid-sentence or after other text on the line are fine.

Usage::

    gh api repos/OWNER/REPO/pulls/N --jq '.body // ""' | \
        python3 scripts/check_pr_body.py

Exits 0 when the body is clean, 1 otherwise, after printing a GitHub
workflow error annotation naming the offending lines.
"""

from __future__ import annotations

import re
import sys

# A conventional-commit breaking footer token at the start of a line,
# followed by either footer separator (`: ` or ` #`).  Case-insensitive and
# tolerant of leading whitespace, so the gate errs towards refusing.
_FOOTER_RE = re.compile(r"^\s*BREAKING[ -]CHANGE(?::|\s+#)", re.IGNORECASE)

_HOW_TO_FIX = (
    "Mark the breaking change with `!` in the title only, and reword the "
    "line so it does not open with the token (for example 'Breaking: ...' or "
    "'This breaks ...'). Then re-run this job: it reads the current body "
    "from the API, so no push is needed."
)


def find_footer_lines(body: str) -> list[int]:
    """Find the lines knope would read as a breaking-change footer.

    Args:
        body: The pull-request body, as GitHub reports it.

    Returns:
        The 1-based numbers of the offending lines, in order; empty when the
        body is clean.
    """
    return [
        number
        for number, line in enumerate(body.splitlines(), start=1)
        if _FOOTER_RE.match(line)
    ]


def main(stdin_text: str) -> int:
    """Run the check.

    Args:
        stdin_text: The pull-request body.

    Returns:
        Process exit status: 0 when the body is clean, 1 otherwise.
    """
    lines = find_footer_lines(stdin_text)
    if not lines:
        print("Pull-request body OK: no breaking-change footer line.")
        return 0
    numbers = ", ".join(str(n) for n in lines)
    summary = (
        f"Line {numbers} of the pull-request body opens with a "
        "BREAKING CHANGE footer token, which the squash commit carries into "
        "the changelog with every line after it."
    )
    print(f"{summary}\n{_HOW_TO_FIX}", file=sys.stderr)
    print(f"::error title=Pull-request body::{summary}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.stdin.read()))
