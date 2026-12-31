"""CI pull requests leave large tests out, with listed exceptions (#2796)."""

from __future__ import annotations

import ast
import io
from pathlib import Path
from typing import Any

import pytest
import yaml
from scripts.test_selection import (
    BROWSER_PATHS,
    EVERYTHING,
    WITHOUT_LARGE,
    main,
    postgres_paths,
    runs_browser_tests,
    selection,
    touches,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PATTERNS = [
    "packages/markdown-vault-core/src/markdown_vault_core/stores/**",
    "tests/*postgres*.py",
]
_STORE = "packages/markdown-vault-core/src/markdown_vault_core/stores/_postgres.py"
_OTHER = "packages/markdown-vault-core/src/markdown_vault_core/scanner.py"


def _select(
    changed: list[str] | None,
    *,
    event: str = "pull_request",
    head_ref: str = "feat/x",
    coverage: bool = False,
) -> str:
    return selection(event, head_ref, changed, coverage=coverage, patterns=_PATTERNS)


@pytest.mark.small
def test_a_pull_request_leaves_large_tests_out() -> None:
    assert _select([_OTHER], coverage=True) == WITHOUT_LARGE


@pytest.mark.small
@pytest.mark.parametrize("event", ["push", "schedule", "workflow_dispatch"])
def test_every_other_event_runs_everything(event: str) -> None:
    assert _select([_OTHER], event=event, head_ref="") == EVERYTHING


@pytest.mark.small
def test_a_release_pull_request_runs_everything() -> None:
    assert _select([_OTHER], head_ref="knope/prepare/main") == EVERYTHING


@pytest.mark.small
def test_an_unreadable_diff_runs_everything() -> None:
    assert _select(None) == EVERYTHING


@pytest.mark.small
def test_a_postgres_change_runs_large_tests_on_the_coverage_run_only() -> None:
    assert _select([_OTHER, _STORE], coverage=True) == EVERYTHING
    assert _select([_OTHER, _STORE], coverage=False) == WITHOUT_LARGE


@pytest.mark.small
def test_a_double_star_pattern_matches_nested_paths() -> None:
    assert touches(
        ["packages/markdown-vault-core/src/markdown_vault_core/stores/a/b.py"],
        _PATTERNS,
    )
    assert not touches([_OTHER], _PATTERNS)


@pytest.mark.medium
def test_the_paths_are_postgres_ranges_pull_request_paths() -> None:
    patterns = postgres_paths()
    assert "packages/markdown-vault-core/src/markdown_vault_core/stores/**" in patterns
    assert touches(["tests/fixtures/postgres.py"], patterns)


@pytest.mark.medium
def test_main_prints_the_expression_from_the_changed_files(
    capsys: pytest.CaptureFixture[str],
) -> None:
    argv = ["--event", "pull_request", "--head-ref", "feat/x"]

    main([*argv, "--coverage"], io.StringIO(f"{_STORE}\n\n"))
    main(argv, io.StringIO(f"{_STORE}\n"))
    main([*argv, "--diff-unavailable"], io.StringIO(f"{_STORE}\n"))

    assert capsys.readouterr().out.splitlines() == [
        EVERYTHING,
        WITHOUT_LARGE,
        EVERYTHING,
    ]


def _test_steps() -> list[dict[str, Any]]:
    workflow = yaml.safe_load(
        (_REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    )
    return list(workflow["jobs"]["test"]["steps"])


@pytest.mark.medium
def test_ci_runs_each_test_step_with_the_chosen_tests() -> None:
    steps = _test_steps()
    names = [step.get("name") for step in steps]
    chooser = names.index("Choose the tests")
    assert "scripts/test_selection.py" in steps[chooser]["run"]
    for name in ("Run tests", "Run tests with coverage"):
        step = steps[names.index(name)]
        assert names.index(name) > chooser
        assert step["env"]["MARKS"] == "${{ steps.select.outputs.marks }}"
        assert '-m "$MARKS"' in step["run"]


_WIZARD = "docs/javascripts/config-wizard/wizard.js"


@pytest.mark.small
def test_the_test_job_never_selects_browser_tests() -> None:
    assert "not browser" in EVERYTHING
    assert "not large" in WITHOUT_LARGE


@pytest.mark.small
@pytest.mark.parametrize(
    ("event", "head_ref", "changed", "runs"),
    [
        ("push", "", [_OTHER], True),
        ("pull_request", "knope/prepare/main", [_OTHER], True),
        ("pull_request", "feat/x", None, True),
        ("pull_request", "feat/x", [_OTHER, _WIZARD], True),
        ("pull_request", "feat/x", ["src/markdown_vault_mcp/static/app.html"], True),
        ("pull_request", "feat/x", [_OTHER], False),
    ],
    ids=["push", "release", "unreadable-diff", "wizard", "vault-app", "unrelated"],
)
def test_the_browser_job_runs_after_merge_and_on_pull_requests_that_touch_it(
    event: str, head_ref: str, changed: list[str] | None, runs: bool
) -> None:
    assert runs_browser_tests(event, head_ref, changed) is runs


@pytest.mark.medium
def test_main_prints_whether_the_browser_job_runs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    argv = ["--event", "pull_request", "--head-ref", "feat/x", "--browser"]

    main(argv, io.StringIO(f"{_WIZARD}\n"))
    main(argv, io.StringIO(f"{_OTHER}\n"))

    assert capsys.readouterr().out.splitlines() == ["run", "skip"]


def _marks_browser(path: Path) -> bool:
    """Return whether *path*'s code, not a string in it, uses ``pytest.mark.browser``."""
    text = path.read_text(encoding="utf-8")
    if "mark.browser" not in text:
        return False  # spares parsing every other test file
    tree = ast.parse(text)
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == "browser"
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "mark"
        for node in ast.walk(tree)
    )


@pytest.mark.medium
def test_every_browser_test_file_is_a_browser_path() -> None:
    files = sorted(
        path.relative_to(_REPO_ROOT).as_posix()
        for path in (_REPO_ROOT / "tests").glob("test_*.py")
        if _marks_browser(path)
    )
    assert files, "no browser-marked test file found"
    missing = [path for path in files if not touches([path], list(BROWSER_PATHS))]
    assert not missing, f"add these to BROWSER_PATHS: {missing}"


def _ci() -> dict[str, Any]:
    return dict(
        yaml.safe_load(
            (_REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        )
    )


@pytest.mark.medium
def test_ci_success_needs_the_browser_job_and_its_steps_follow_the_choice() -> None:
    jobs = _ci()["jobs"]
    assert "browser" in jobs["ci-success"]["needs"]
    steps = jobs["browser"]["steps"]
    names = [step.get("name") for step in steps]
    chooser = names.index("Choose whether to run")
    assert "--browser" in steps[chooser]["run"]
    for step in steps[chooser + 1 :]:
        assert step["if"] == "steps.select.outputs.browser == 'run'", step["name"]
    assert '-m "browser and not quarantine"' in steps[-1]["run"]
