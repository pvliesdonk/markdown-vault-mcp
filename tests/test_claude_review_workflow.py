"""When the hosted review runs, and that nothing depends on it (#2930)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "claude-code-review.yml"
RULESETS = ROOT / ".github" / "rulesets"

HEAD_BRANCH = "github.event.pull_request.head.ref"


def _load(path: Path) -> dict[Any, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _job() -> dict[str, Any]:
    (job,) = _load(WORKFLOW)["jobs"].values()
    assert isinstance(job, dict)
    return job


def _step(name: str) -> dict[str, Any]:
    (step,) = [step for step in _job()["steps"] if step.get("name") == name]
    assert isinstance(step, dict)
    return step


def _one_line(expression: str) -> str:
    return " ".join(expression.split())


def _tool_rules(flag: str) -> set[str]:
    """The comma-separated rules *flag* carries in the review's ``claude_args``."""
    (line,) = [
        line
        for line in _step("Review")["with"]["claude_args"].splitlines()
        if line.startswith(f"{flag} ")
    ]
    return set(line.removeprefix(f"{flag} ").strip('"').split(","))


@pytest.mark.medium
def test_a_review_starts_only_when_a_pull_request_becomes_ready() -> None:
    triggers = _load(WORKFLOW)[True]

    assert triggers == {"pull_request": {"types": ["opened", "ready_for_review"]}}


@pytest.mark.medium
def test_the_job_runs_on_the_owners_own_ready_pull_request_and_no_other() -> None:
    conditions = set(_one_line(_job()["if"]).split(" && "))

    assert conditions == {
        "github.event.pull_request.draft == false",
        "github.event.pull_request.head.repo.full_name == github.repository",
        "github.event.pull_request.user.login == github.repository_owner",
        "github.event.sender.login == github.repository_owner",
        f"!startsWith({HEAD_BRANCH}, 'renovate/')",
        f"!startsWith({HEAD_BRANCH}, 'knope/')",
        f"!startsWith({HEAD_BRANCH}, 'integration/')",
        f"!startsWith({HEAD_BRANCH}, 'sync/')",
    }


@pytest.mark.medium
def test_a_second_review_of_a_pull_request_replaces_the_first() -> None:
    concurrency = _load(WORKFLOW)["concurrency"]

    assert concurrency == {
        "group": "${{ github.workflow }}-${{ github.event.pull_request.number }}",
        "cancel-in-progress": True,
    }


@pytest.mark.medium
def test_the_workflows_token_writes_only_the_notice() -> None:
    assert _load(WORKFLOW)["permissions"] == {"contents": "read"}
    assert _job()["permissions"] == {
        "contents": "read",
        "pull-requests": "write",
        "issues": "read",
        "actions": "read",
        "id-token": "write",
    }


@pytest.mark.medium
def test_no_ruleset_requires_the_review() -> None:
    workflow = _load(WORKFLOW)
    own_checks = {workflow["name"], _job()["name"]}
    required = {
        check["context"]
        for path in RULESETS.glob("*.json")
        for rule in json.loads(path.read_text(encoding="utf-8"))["rules"]
        if rule["type"] == "required_status_checks"
        for check in rule["parameters"]["required_status_checks"]
    }

    assert "CI Success" in required
    assert not own_checks & required


@pytest.mark.medium
def test_ci_success_cannot_wait_for_the_review() -> None:
    # `needs` reaches only jobs of its own workflow, so the review would have
    # to be a job of ci.yml or be called from one.
    assert "workflow_call" not in _load(WORKFLOW)[True]
    for job in _load(WORKFLOWS / "ci.yml")["jobs"].values():
        uses = [str(job.get("uses", ""))]
        uses += [str(step.get("uses", "")) for step in job.get("steps", [])]
        assert not any("claude" in used for used in uses)


@pytest.mark.medium
def test_the_review_waits_for_the_workflow_that_ci_success_belongs_to() -> None:
    ci = _load(WORKFLOWS / "ci.yml")
    wait = _step("Wait for CI on the head commit")

    assert "CI Success" in {job.get("name") for job in ci["jobs"].values()}
    assert f"--workflow {ci['name']} --commit" in wait["run"]


@pytest.mark.medium
def test_a_review_that_cannot_run_does_not_fail_the_job() -> None:
    assert _step("Review")["continue-on-error"] is True
    assert _step("Set up project environment")["continue-on-error"] is True


@pytest.mark.medium
def test_the_job_outlasts_the_wait_and_the_review_so_the_notice_can_run() -> None:
    wait = _step("Wait for CI on the head commit")["run"]

    assert "for _ in $(seq 90); do" in wait
    assert "sleep 20" in wait
    assert (
        90 * 20 / 60 + _step("Review")["timeout-minutes"] < (_job()["timeout-minutes"])
    )


@pytest.mark.medium
def test_the_job_ends_by_saying_that_the_review_did_not_come() -> None:
    notice = _job()["steps"][-1]

    assert notice == _step("Say that the review did not come")
    assert _one_line(notice["if"]) == (
        "!cancelled() && ( steps.review.outcome != 'success' || "
        "steps.review.outputs.conclusion != 'success' )"
    )
    assert _step("Review")["id"] == "review"


@pytest.mark.medium
def test_the_notice_is_posted_with_the_workflows_own_token() -> None:
    notice = _step("Say that the review did not come")

    assert notice["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert notice["env"]["PR"] == "${{ github.event.pull_request.number }}"
    assert 'gh pr comment "$PR" --repo "$REPO"' in notice["run"]
    assert "Unless a report with a verdict is on this pull request" in notice["run"]
    assert "settled on green CI alone" in notice["run"]
    assert "continue-on-error" not in notice


@pytest.mark.medium
def test_the_review_signs_in_with_the_subscription_and_takes_no_fork() -> None:
    inputs = _step("Review")["with"]

    assert inputs["claude_code_oauth_token"] == "${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}"
    assert "anthropic_api_key" not in inputs
    assert "allow_fork_prs" not in inputs
    assert "restrict_untrusted_prs" not in inputs


@pytest.mark.medium
def test_the_review_runs_the_claude_code_the_action_installs() -> None:
    # claude.yml pins an older Claude Code; the review runs the action's own.
    assert "path_to_claude_code_executable" not in _step("Review")["with"]
    assert not any("claude.ai/install" in s.get("run", "") for s in _job()["steps"])
    assert "--permission-mode" not in _step("Review")["with"]["claude_args"]


@pytest.mark.medium
def test_the_review_is_granted_what_it_reads_and_one_command_that_runs() -> None:
    assert _tool_rules("--allowedTools") == {
        "Skill",
        "Agent",
        "Task",
        "mcp__github_inline_comment__*",
        "Bash(gh pr view:*)",
        "Bash(gh pr diff:*)",
        "Bash(git show origin/main:REVIEW.md)",
        "Bash(uv run pytest:*)",
    }


@pytest.mark.medium
def test_the_review_is_refused_the_tools_that_change_a_file() -> None:
    assert _tool_rules("--disallowedTools") == {
        "Edit",
        "MultiEdit",
        "Write",
        "NotebookEdit",
        "Read(//proc/**)",
        "Bash(git add:*)",
        "Bash(git rm:*)",
        "Bash(git commit:*)",
        "Bash(git push:*)",
    }


@pytest.mark.medium
def test_the_review_is_shown_only_the_owners_comments() -> None:
    inputs = _step("Review")["with"]

    assert inputs["include_comments_by_actor"] == "${{ github.repository_owner }}"
    assert "exclude_comments_by_actor" not in inputs


@pytest.mark.medium
def test_the_prompt_names_sections_and_verdicts_that_review_md_defines() -> None:
    prompt = _one_line(_step("Review")["with"]["prompt"])
    rules = (ROOT / "REVIEW.md").read_text(encoding="utf-8")

    assert "`git show origin/main:REVIEW.md`" in prompt
    assert "the sections CI result and Verdict" in prompt
    assert "\n## CI result\n" in rules
    assert "\n## Verdict\n" in rules
    for verdict in ("Ready to merge", "Waiting for CI", "Actions required"):
        assert f"`{verdict}`" in rules


@pytest.mark.medium
def test_the_review_reads_the_rules_after_the_default_branch_is_recorded() -> None:
    names = [step.get("name") for step in _job()["steps"]]
    record = _step("Record the default branch")

    assert _step("Checkout repository")["with"]["fetch-depth"] == 0
    assert record["run"] == 'git remote set-head origin "$DEFAULT_BRANCH"'
    assert names.index("Record the default branch") < names.index("Review")
    assert names.index("Wait for CI on the head commit") < names.index("Review")


@pytest.mark.medium
def test_the_review_keeps_one_comment_and_reads_ci() -> None:
    review = _step("Review")

    assert review["with"]["track_progress"] is True
    assert review["with"]["additional_permissions"].split() == ["actions:", "read"]
    assert review["with"]["include_fix_links"] is False
    # Without it the action ends the run at the first result, before the
    # review's agents report (anthropics/claude-code-action#1499).
    assert review["env"] == {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}


@pytest.mark.medium
def test_the_review_sets_no_scrub_and_no_sandbox() -> None:
    # With the scrub and without the sandbox's programs, no command runs.
    environments = [_load(WORKFLOW).get("env", {}), _job().get("env", {})]
    environments += [step.get("env", {}) for step in _job()["steps"]]

    assert not any("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB" in env for env in environments)
    assert "allowed_non_write_users" not in _step("Review")["with"]
