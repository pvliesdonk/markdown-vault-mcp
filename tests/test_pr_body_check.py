"""CI refuses a pull-request body with knope's breaking-change footer in it.

The squash commit takes the body as its message, and knope reads a line that
opens with ``BREAKING CHANGE:`` as a footer wherever it stands. It then takes
that line and all after it into the changelog (#2685).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from scripts.check_pr_body import find_footer_lines, main

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECKER = REPO_ROOT / "scripts" / "check_pr_body.py"

# What leaked into the changelog of 8.0.0-rc.0: prose under a heading, with
# more sections after it.
_LEAKED = (
    "## What & why\n\nText.\n\n## Breaking change\n\n"
    "BREAKING CHANGE: OKF_WRITE=true no longer keeps log.md current.\n\n"
    "## Local review\n\n- [x] Ran the skill.\n"
)


@pytest.mark.small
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
def test_a_line_that_opens_as_the_footer_is_found(line: str) -> None:
    assert find_footer_lines(f"Intro.\n\n{line}\n\nMore.\n{line}") == [3, 6]


@pytest.mark.small
@pytest.mark.parametrize(
    "body",
    [
        "",
        "This is a breaking change: the default moved.\n",
        "Breaking: OKF_WRITE now only stamps.\n",
        "- BREAKING CHANGE: inside a list item is not a footer\n",
        "BREAKING CHANGES are listed below.\n",
    ],
)
def test_other_text_passes(body: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(body) == 0
    assert capsys.readouterr() == (
        "Pull-request body OK: no breaking-change footer line.\n",
        "",
    )


@pytest.mark.small
def test_a_refused_body_is_annotated_with_the_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(_LEAKED) == 1

    shown = capsys.readouterr()
    assert shown.out.startswith("::error title=Pull-request body::Line 7 of the")
    assert "Mark the breaking change with `!` in the title only" in shown.err


@pytest.mark.medium
def test_the_script_reads_the_body_from_standard_input() -> None:
    ran = subprocess.run(
        [sys.executable, str(CHECKER)],
        input=_LEAKED,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ran.returncode == 1
    assert "Line 7 " in ran.stderr


@pytest.mark.medium
def test_ci_checks_the_body_in_the_job_of_the_title() -> None:
    """``test_commit_conventions.py`` checks that ``CI Success`` needs that job."""
    ci = yaml.safe_load(
        (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    )
    [check] = [
        step["run"]
        for step in ci["jobs"]["pr-title"]["steps"]
        if step.get("name") == "Check pull-request body"
    ]

    assert 'gh api "repos/${REPO}/pulls/${PR_NUMBER}" --jq \'.body // ""\'' in check
    assert "| python3 scripts/check_pr_body.py" in check


@pytest.mark.medium
def test_agents_md_names_the_check_and_offers_no_footer() -> None:
    prose = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "or add a `BREAKING CHANGE:` footer" not in prose
    assert "scripts/check_pr_body.py" in prose
