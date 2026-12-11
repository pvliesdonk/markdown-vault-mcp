"""CI pull requests leave large tests out, with listed exceptions (#2796)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from scripts.test_selection import (
    EVERYTHING,
    WITHOUT_LARGE,
    main,
    postgres_paths,
    selection,
    touches,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PATTERNS = ["src/markdown_vault_mcp/stores/**", "tests/*postgres*.py"]
_STORE = "src/markdown_vault_mcp/stores/_postgres.py"
_OTHER = "src/markdown_vault_mcp/scanner.py"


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
    assert touches(["src/markdown_vault_mcp/stores/a/b.py"], _PATTERNS)
    assert not touches([_OTHER], _PATTERNS)


@pytest.mark.medium
def test_the_paths_are_postgres_ranges_pull_request_paths() -> None:
    patterns = postgres_paths()
    assert "src/markdown_vault_mcp/stores/**" in patterns
    assert touches(["tests/fixtures/postgres.py"], patterns)


@pytest.mark.medium
def test_main_prints_the_expression_from_the_changed_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    changed = tmp_path / "changed.txt"
    changed.write_text(f"{_STORE}\n", encoding="utf-8")
    argv = ["--event", "pull_request", "--head-ref", "feat/x"]

    main([*argv, "--changed-files", str(changed), "--coverage"])
    main([*argv, "--changed-files", str(changed)])
    main([*argv, "--changed-files", str(tmp_path / "absent.txt")])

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
