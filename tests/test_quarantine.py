"""Flaky tests are quarantined with a tracking issue and run only on a schedule (#2793)."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parent.parent
# pytest-playwright keeps a process-global assertion scope that an in-process
# inner run would nest, and pytest-asyncio warns about an unset loop scope in
# the inner config; the inner runs need neither a browser nor an event loop.
_PLUGIN = (
    "-p",
    "tests.fixtures.quarantine",
    "-p",
    "no:playwright",
    "-p",
    "no:asyncio",
    "-p",
    "no:randomly",
)
_MARKER = ("-o", "markers=quarantine(issue): flaky")


@pytest.mark.medium
@pytest.mark.parametrize(
    "mark",
    [
        "@pytest.mark.quarantine",
        "@pytest.mark.quarantine(issue=0)",
        "@pytest.mark.quarantine(issue='2836')",
        "@pytest.mark.quarantine(issue=True)",
    ],
    ids=["no-issue", "not-positive", "not-an-int", "a-bool"],
)
def test_a_quarantine_mark_without_a_tracking_issue_fails_collection(
    pytester: pytest.Pytester, mark: str
) -> None:
    pytester.makepyfile(f"import pytest\n\n{mark}\ndef test_it():\n    pass\n")

    result = pytester.runpytest(*_PLUGIN, *_MARKER)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*must name their tracking issue*test_it*"])


@pytest.mark.medium
def test_a_quarantine_mark_with_a_tracking_issue_runs_when_selected(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyfile(
        "import pytest\n\n@pytest.mark.quarantine(issue=2836)\ndef test_it():\n"
        "    pass\n"
    )

    result = pytester.runpytest(*_PLUGIN, *_MARKER, "-m", "quarantine")

    result.assert_outcomes(passed=1)


def _ci_workflow() -> dict[Any, Any]:
    text = (_REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    loaded = yaml.safe_load(text)
    assert isinstance(loaded, dict)
    return loaded


@pytest.mark.medium
def test_runs_leave_quarantined_tests_out_unless_they_select_them() -> None:
    config = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text("utf-8"))
    pytest_config = config["tool"]["pytest"]["ini_options"]
    addopts = pytest_config["addopts"]

    assert addopts[addopts.index("-m") + 1] == "not quarantine"
    assert any(m.startswith("quarantine(issue):") for m in pytest_config["markers"])


@pytest.mark.medium
def test_quarantined_tests_run_on_the_schedule_outside_ci_success() -> None:
    jobs = _ci_workflow()["jobs"]
    job = jobs["quarantine"]

    assert job["if"] == (
        "github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'"
    )
    run = next(step["run"] for step in job["steps"] if "run" in step)
    assert "-m quarantine" in run
    assert "|| [ $? -eq 5 ]" in run
    assert "quarantine" not in jobs["ci-success"]["needs"]
