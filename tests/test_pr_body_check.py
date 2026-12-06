"""The pull-request body gate keeps knope's breaking-change footer out of prose.

The squash commit takes the pull-request body as its message, and knope reads
a line opening with ``BREAKING CHANGE:`` as a footer wherever it sits (#2685).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECKER = REPO_ROOT / "scripts" / "check_pr_body.py"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
AGENTS_MD = REPO_ROOT / "AGENTS.md"


def _run(body: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER)],
        input=body,
        capture_output=True,
        text=True,
        check=False,
    )


# The shape that leaked into the 8.0.0-rc.0 changelog: prose under a heading,
# then more template sections.
_LEAKED_SHAPE = (
    "## What & why\n\nText.\n\n## Breaking change\n\n"
    "BREAKING CHANGE: OKF_WRITE=true no longer keeps log.md current.\n\n"
    "## Local review\n\n- [x] Ran the skill.\n"
)


@pytest.mark.parametrize(
    "line",
    [
        "BREAKING CHANGE: something",
        "BREAKING-CHANGE: something",
        "breaking change: something",
        "  BREAKING CHANGE: indented",
        "BREAKING CHANGE #123",
    ],
)
def test_footer_shaped_lines_are_refused(line: str) -> None:
    result = _run(f"Intro.\n\n{line}\n\nMore.\n")
    assert result.returncode == 1
    assert "Line 3 " in result.stderr
    assert "::error title=Pull-request body::" in result.stdout


def test_the_leaked_shape_is_refused() -> None:
    result = _run(_LEAKED_SHAPE)
    assert result.returncode == 1
    assert "Line 7 " in result.stderr


@pytest.mark.parametrize(
    "body",
    [
        "",
        "Plain description.\n",
        "This is a breaking change: the default moved.\n",
        "Breaking: OKF_WRITE now only stamps.\n",
        "- BREAKING CHANGE: inside a list item is not a footer\n",
        "Mentions `BREAKING CHANGE:` mid-line.\n",
    ],
)
def test_clean_bodies_pass(body: str) -> None:
    result = _run(body)
    assert result.returncode == 0, result.stderr


def test_ci_runs_the_body_check_in_the_gated_job() -> None:
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    job = workflow.split("\n  pr-title:\n", 1)[1].split("\n  ci-success:\n", 1)[0]
    assert "python3 scripts/check_pr_body.py" in job
    assert "\n      - pr-title\n" in workflow


def test_agents_md_names_the_bang_as_the_only_marker() -> None:
    prose = AGENTS_MD.read_text(encoding="utf-8")
    assert "or add a `BREAKING CHANGE:` footer" not in prose
    assert "scripts/check_pr_body.py" in prose
