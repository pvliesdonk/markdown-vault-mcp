"""Which pull-request titles CI accepts, and what ``AGENTS.md`` says of them.

A squash merge makes the title the subject of the commit, and knope, the
release tool, builds the version and ``CHANGELOG.md`` from these subjects. It
counts ``feat``, ``fix`` and the ``!`` marker, and ignores every other subject
without a word. So ``scripts/check_pr_title.py`` refuses a type nobody chose,
and ``AGENTS.md`` names the types it accepts and those that count.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from scripts.check_pr_title import ALLOWED_TYPES, REVERT_CAVEAT, check_title, main

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECKER = REPO_ROOT / "scripts" / "check_pr_title.py"

#: What knope counts, next to the ``!`` marker. It is fixed in knope, which
#: has no setting for it.
KNOPE_COUNTED_TYPES = {"feat", "fix"}


@pytest.mark.small
def test_every_type_knope_counts_is_accepted() -> None:
    assert set(ALLOWED_TYPES) >= KNOPE_COUNTED_TYPES


@pytest.mark.medium
def test_agents_md_names_the_accepted_types_and_those_that_count() -> None:
    prose = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")

    assert [kind for kind in ALLOWED_TYPES if f"`{kind}`" not in prose] == []
    assert "Only `feat`, `fix`, and the `!` marker drive releases" in prose


@pytest.mark.medium
def test_ci_success_waits_for_the_job_that_checks_the_title() -> None:
    ci = yaml.safe_load(
        (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    )
    jobs = ci["jobs"]
    [check] = [
        step["run"]
        for step in jobs["pr-title"]["steps"]
        if step.get("name") == "Check pull-request title"
    ]

    # The title as it is now: a re-run replays the event with the old one.
    assert 'TITLE="$(gh api "repos/${REPO}/pulls/${PR_NUMBER}" --jq .title)"' in check
    assert 'python3 scripts/check_pr_title.py "$TITLE"' in check
    assert "pr-title" in jobs["ci-success"]["needs"]


@pytest.mark.small
@pytest.mark.parametrize("kind", ALLOWED_TYPES)
def test_an_accepted_type_passes(kind: str) -> None:
    assert check_title(f"{kind}: add a thing") is None


@pytest.mark.small
@pytest.mark.parametrize(
    "title",
    [
        "fix(search): stop the writer thread",
        "feat!: drop the deprecated alias",
        "feat(config)!: drop the deprecated alias",
        "revert: feat(search): add hybrid ranking",
        "  feat: add a thing \n",
    ],
    ids=["scope", "breaking", "scope and breaking", "a colon in it", "spaces around"],
)
def test_the_parts_around_the_type_are_accepted(title: str) -> None:
    assert check_title(title) is None


_NOT_CONVENTIONAL = "The pull-request title is not a conventional-commit subject."


@pytest.mark.small
@pytest.mark.parametrize(
    ("title", "reason"),
    [
        ("", "The pull-request title is empty."),
        ("  ", "The pull-request title is empty."),
        ("Modify the CI workflow", _NOT_CONVENTIONAL),
        ("feat: ", _NOT_CONVENTIONAL),
        ("fix:no space after the colon", _NOT_CONVENTIONAL),
        ("fix(): an empty scope", _NOT_CONVENTIONAL),
        ('Reverted "feat: add a thing"', _NOT_CONVENTIONAL),
        ('Revert ""', _NOT_CONVENTIONAL),
        ("diag(review): pin the action", "'diag' is not an accepted commit type."),
        ("Feat: add a thing", "'Feat' is not an accepted commit type."),
    ],
)
def test_another_title_is_refused_with_the_reason(title: str, reason: str) -> None:
    problem = check_title(title)

    assert problem is not None
    assert problem.startswith(reason)
    # What the author can do about it.
    if not reason.startswith("The pull-request title is empty"):
        assert ", ".join(ALLOWED_TYPES) in problem
    assert "Retitle the pull request, then re-run this job" in problem


@pytest.mark.small
def test_a_type_in_capitals_gets_a_hint() -> None:
    known = check_title("Feat: add a thing")
    unknown = check_title("Diag: add a thing")

    assert known is not None
    assert "use 'feat', not 'Feat'" in known
    assert unknown is not None
    assert "case-sensitive" not in unknown


@pytest.mark.small
def test_a_refused_title_is_annotated(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["Modify the CI workflow"]) == 1

    shown = capsys.readouterr()
    assert shown.out == f"::error title=Pull-request title::{_NOT_CONVENTIONAL}\n"
    assert shown.err == f"{check_title('Modify the CI workflow')}\n"


@pytest.mark.small
@pytest.mark.parametrize(
    "title", ['Revert "feat: add a thing"', 'Revert "Revert "feat: add a thing""']
)
def test_a_title_git_writes_for_a_revert_passes_with_a_warning(
    capsys: pytest.CaptureFixture[str], title: str
) -> None:
    """knope counts no form of a revert, so the changelog will not have it."""
    assert main([title]) == 0

    assert f"::warning title=Revert title::{REVERT_CAVEAT}\n" in capsys.readouterr().out
    assert "Neither revert form reaches CHANGELOG.md" in REVERT_CAVEAT


@pytest.mark.small
def test_a_conventional_title_passes_without_a_warning(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["revert: feat: add a thing"]) == 0

    assert capsys.readouterr() == (
        "Pull-request title OK: revert: feat: add a thing\n",
        "",
    )


@pytest.mark.small
def test_the_accepted_types_can_be_listed(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--list"]) == 0
    assert capsys.readouterr().out.split() == list(ALLOWED_TYPES)


@pytest.mark.small
@pytest.mark.parametrize("arguments", [[], ["feat: a", "feat: b"]], ids=["none", "two"])
def test_the_command_takes_one_title(
    capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    assert main(arguments) == 2
    assert "usage: check_pr_title.py" in capsys.readouterr().err


@pytest.mark.medium
@pytest.mark.parametrize(("title", "status"), [("feat: a", 0), ("prose", 1)])
def test_the_script_ends_with_the_status_of_the_check(title: str, status: int) -> None:
    ran = subprocess.run(
        [sys.executable, str(CHECKER), title], capture_output=True, check=False
    )
    assert ran.returncode == status
