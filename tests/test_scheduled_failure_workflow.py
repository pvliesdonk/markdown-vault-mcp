"""A failed scheduled run opens, refreshes or closes a tracking issue (#2792)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from scripts.sync_scheduled_failure_issue import (
    FOOTER,
    ISSUE_LABEL,
    issue_title,
    sync_issue,
)

from tests.fixtures.gh import FakeGh

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
RUN = "https://github.com/o/r/actions/runs/1"
TITLE = issue_title("CI")


@pytest.mark.small
def test_a_failed_run_opens_the_workflows_issue() -> None:
    gh = FakeGh([{"number": 9, "title": "unrelated"}])

    assert sync_issue("CI", "failure", RUN, gh) == "created"

    args, body = gh.calls[-1]
    assert args[:2] == ["issue", "create"]
    assert args[args.index("--title") + 1] == TITLE
    assert args[args.index("--label") + 1] == ISSUE_LABEL
    assert body is not None
    assert RUN in body
    assert body.endswith(FOOTER)


@pytest.mark.small
def test_a_failed_run_comments_on_the_open_issue() -> None:
    gh = FakeGh([{"number": 7, "title": TITLE}])

    assert sync_issue("CI", "timed_out", RUN, gh) == "commented"

    args, comment = gh.calls[-1]
    assert args[:3] == ["issue", "comment", "7"]
    assert comment is not None
    assert RUN in comment


@pytest.mark.small
def test_a_successful_run_closes_the_open_issue() -> None:
    gh = FakeGh([{"number": 7, "title": TITLE}])

    assert sync_issue("CI", "success", RUN, gh) == "closed"

    assert gh.writes() == [["issue", "close"]]


@pytest.mark.small
def test_a_successful_run_with_no_open_issue_changes_nothing() -> None:
    gh = FakeGh([])

    assert sync_issue("CI", "success", RUN, gh) == "none"

    assert gh.writes() == []


@pytest.mark.small
def test_a_cancelled_run_changes_nothing() -> None:
    gh = FakeGh([{"number": 7, "title": TITLE}])

    assert sync_issue("CI", "cancelled", RUN, gh) == "none"

    assert gh.calls == []


def _workflow(name: str) -> dict[Any, Any]:
    loaded = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


@pytest.mark.medium
def test_every_scheduled_workflow_is_watched() -> None:
    scheduled = {
        str(_workflow(path.name)["name"])
        for path in WORKFLOWS.glob("*.yml")
        if "schedule" in (_workflow(path.name).get(True) or {})
    }
    watched = set(_workflow("scheduled-failure.yml")[True]["workflow_run"]["workflows"])

    assert scheduled
    assert scheduled == watched


@pytest.mark.medium
def test_the_sync_acts_on_scheduled_runs_and_property_test_pushes_only() -> None:
    condition = " ".join(
        _workflow("scheduled-failure.yml")["jobs"]["sync"]["if"].split()
    )

    assert condition == (
        "github.event.workflow_run.event == 'schedule' "
        "|| (github.event.workflow_run.event == 'push' "
        "&& github.event.workflow_run.name == 'Property tests' "
        "&& github.event.workflow_run.head_branch == "
        "github.event.repository.default_branch)"
    )


@pytest.mark.medium
def test_the_sync_takes_no_event_text_inline() -> None:
    job = _workflow("scheduled-failure.yml")["jobs"]["sync"]

    step = next(s for s in job["steps"] if "run" in s)
    assert "${{" not in step["run"]
    assert set(step["env"]) >= {"WORKFLOW_NAME", "CONCLUSION", "RUN_URL"}


@pytest.mark.medium
def test_property_tests_run_on_every_releasable_push_without_cancelling_a_commit() -> (
    None
):
    workflow = _workflow("property-tests.yml")

    assert workflow[True]["push"]["branches"] == ["main", "release/**"]
    assert "${{ github.sha }}" in workflow["concurrency"]["group"]
    assert workflow["concurrency"]["cancel-in-progress"] is False
