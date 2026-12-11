"""Release Prepare refuses unless the released commit's Property tests run passed (#2843)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from scripts.check_property_test_run import WORKFLOW, main, runs_for, verdict

from tests.fixtures.gh import FakeGh

SHA = "0123456789abcdef0123456789abcdef01234567"
PASSED = {
    "status": "completed",
    "conclusion": "success",
    "url": "https://github.com/o/r/actions/runs/2",
    "createdAt": "2026-12-11T10:00:00Z",
}
FAILED = {
    "status": "completed",
    "conclusion": "failure",
    "url": "https://github.com/o/r/actions/runs/1",
    "createdAt": "2026-12-11T09:00:00Z",
}
RUNNING = {
    "status": "in_progress",
    "conclusion": "",
    "url": "https://github.com/o/r/actions/runs/3",
    "createdAt": "2026-12-11T11:00:00Z",
}


@pytest.mark.small
def test_a_passed_run_lets_the_release_proceed() -> None:
    ok, message = verdict([PASSED], SHA)

    assert ok
    assert PASSED["url"] in message


@pytest.mark.small
def test_a_passing_re_run_counts_after_a_failure() -> None:
    ok, _ = verdict([FAILED, PASSED], SHA)

    assert ok


@pytest.mark.small
def test_a_run_still_in_progress_refuses_and_says_to_wait() -> None:
    ok, message = verdict([RUNNING, FAILED], SHA)

    assert not ok
    assert "still running" in message
    assert RUNNING["url"] in message


@pytest.mark.small
def test_a_failed_run_refuses_and_names_the_latest_run() -> None:
    older_cancelled = {**FAILED, "conclusion": "cancelled", "createdAt": "2026-12-10"}

    ok, message = verdict([older_cancelled, FAILED], SHA)

    assert not ok
    assert "concluded failure" in message
    assert FAILED["url"] in message


@pytest.mark.small
def test_no_run_refuses_and_says_how_to_start_one() -> None:
    ok, message = verdict([], SHA)

    assert not ok
    assert SHA in message
    assert f"gh workflow run {WORKFLOW}" in message


@pytest.mark.small
def test_the_runs_are_listed_for_the_released_commit() -> None:
    gh = FakeGh(runs=[PASSED])

    assert runs_for(SHA, gh) == [PASSED]

    args, _ = gh.calls[0]
    assert args[:2] == ["run", "list"]
    assert args[args.index("--workflow") + 1] == WORKFLOW
    assert args[args.index("--commit") + 1] == SHA


@pytest.mark.small
def test_runs_for_refuses_output_that_is_not_a_list() -> None:
    with pytest.raises(TypeError, match="not a list"):
        runs_for("abc123", lambda _args, _stdin: "{}")


@pytest.mark.small
def test_main_fails_with_an_error_annotation_when_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--sha", SHA], gh=FakeGh(runs=[FAILED])) == 1

    assert capsys.readouterr().out.startswith("::error::")


def _prepare_job() -> dict[Any, Any]:
    path = (
        Path(__file__).resolve().parent.parent / ".github/workflows/release-prepare.yml"
    )
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    job = loaded["jobs"]["prepare"]
    assert isinstance(job, dict)
    return job


@pytest.mark.medium
def test_release_prepare_checks_the_dispatched_commit_before_drafting_a_pr() -> None:
    job = _prepare_job()
    names = [step.get("name", "") for step in job["steps"]]
    gate = names.index("Refuse a commit whose Property tests run has not passed")
    step = job["steps"][gate]

    assert "scripts/check_property_test_run.py" in step["run"]
    assert step["env"]["SHA"] == "${{ github.sha }}"
    assert gate < names.index("Prepare the release PR")
    assert job["permissions"]["actions"] == "read"
