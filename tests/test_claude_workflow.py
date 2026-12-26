"""Who starts a hosted Claude run, and what it may do on a contribution (#2931)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOW = (
    Path(__file__).resolve().parent.parent / ".github" / "workflows" / "claude.yml"
)

# The payload field that holds the association of whoever wrote the text.
ACTOR_ASSOCIATION = {
    "issue_comment": "github.event.comment.author_association",
    "issues": "github.event.issue.author_association",
    "pull_request_review_comment": "github.event.comment.author_association",
    "pull_request_review": "github.event.review.author_association",
}

# The payload object that holds the pull request, for each event that has one.
PULL_REQUEST = {
    "issue_comment": "github.event.issue",
    "pull_request_review_comment": "github.event.pull_request",
    "pull_request_review": "github.event.pull_request",
}


def _own(pull_request: str) -> str:
    """True of a pull request whose author the repository counts as its own."""
    return (
        """contains(fromJSON('["OWNER", "MEMBER", "COLLABORATOR"]'), """
        f"{pull_request}.author_association)"
    )


def _own_or_claudes(pull_request: str) -> str:
    """Also true of a pull request the write job opened itself."""
    return f"{_own(pull_request)} || {pull_request}.user.login == 'claude[bot]'"


REPOSITORYS_OWN = _own("github.event.issue")


def _workflow() -> dict[Any, Any]:
    loaded = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _alternatives(condition: str) -> list[str]:
    """Split a condition on the ``||`` operators outside every parenthesis."""
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(condition):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif depth == 0 and condition.startswith("||", index):
            parts.append(condition[start:index])
            start = index + 2
    parts.append(condition[start:])
    return [" ".join(part.split()) for part in parts]


def _job(name: str) -> dict[str, Any]:
    job: dict[str, Any] = _workflow()["jobs"][name]
    return job


def _run_condition() -> list[str]:
    return _alternatives(_job("claude")["if"])


def _claude_step(job: str) -> dict[str, Any]:
    (step,) = [
        step
        for step in _job(job)["steps"]
        if str(step.get("uses", "")).startswith("anthropics/claude-code-action@")
    ]
    return step


def _tool_rules(job: str, flag: str) -> list[str]:
    """The comma-separated rules *flag* carries in the job's ``claude_args``."""
    (line,) = [
        line
        for line in _claude_step(job)["with"]["claude_args"].splitlines()
        if line.startswith(f"{flag} ")
    ]
    return line.removeprefix(f"{flag} ").strip('"').split(",")


@pytest.mark.medium
def test_the_job_starts_on_no_event_the_condition_leaves_ungated() -> None:
    triggers = set(_workflow()[True])

    assert triggers == set(ACTOR_ASSOCIATION)
    assert len(_run_condition()) == len(triggers)


@pytest.mark.medium
@pytest.mark.parametrize("event", sorted(ACTOR_ASSOCIATION))
def test_each_event_requires_the_owner_as_the_writer(event: str) -> None:
    (alternative,) = [
        part for part in _run_condition() if f"github.event_name == '{event}'" in part
    ]

    assert f"&& {ACTOR_ASSOCIATION[event]} == 'OWNER'" in alternative


@pytest.mark.medium
@pytest.mark.parametrize("job", ["claude", "claude-contribution"])
def test_no_other_association_of_the_writer_starts_a_run(job: str) -> None:
    condition = " ".join(_job(job)["if"].split())
    for pull_request in set(PULL_REQUEST.values()):
        condition = condition.replace(_own(pull_request), "")

    for other in ("MEMBER", "COLLABORATOR", "CONTRIBUTOR"):
        assert other not in condition


@pytest.mark.medium
@pytest.mark.parametrize("event", sorted(PULL_REQUEST))
def test_the_job_that_can_push_takes_no_contributed_pull_request(event: str) -> None:
    (alternative,) = [
        part for part in _run_condition() if f"github.event_name == '{event}'" in part
    ]
    own = _own_or_claudes(PULL_REQUEST[event])
    not_a_pull_request = (
        "!github.event.issue.pull_request || " if event == "issue_comment" else ""
    )

    assert f"&& ( {not_a_pull_request}{own} )" in alternative


@pytest.mark.medium
def test_the_read_only_job_takes_the_owners_mention_on_a_contribution() -> None:
    condition = " ".join(_job("claude-contribution")["if"].split())

    assert condition == (
        "github.event_name == 'issue_comment' "
        "&& contains(github.event.comment.body, '@claude') "
        "&& github.event.comment.author_association == 'OWNER' "
        "&& github.event.issue.pull_request "
        f"&& !{REPOSITORYS_OWN} "
        "&& github.event.issue.user.login != 'claude[bot]'"
    )


@pytest.mark.medium
def test_the_read_only_job_holds_a_token_that_cannot_write_contents() -> None:
    assert _job("claude-contribution")["permissions"] == {
        "contents": "read",
        "pull-requests": "write",
        "issues": "write",
    }
    assert _claude_step("claude-contribution")["with"]["github_token"] == (
        "${{ github.token }}"
    )


@pytest.mark.medium
def test_only_the_read_only_job_lets_the_action_check_out_a_fork() -> None:
    assert _claude_step("claude-contribution")["with"]["allow_fork_prs"] == "true"
    assert "allow_fork_prs" not in _claude_step("claude")["with"]


@pytest.mark.medium
def test_the_read_only_job_keeps_the_actions_guards_for_untrusted_authors() -> None:
    assert "restrict_untrusted_prs" not in _claude_step("claude-contribution")["with"]


@pytest.mark.medium
def test_the_read_only_job_runs_no_project_code_before_claude() -> None:
    steps = _job("claude-contribution")["steps"]
    (checkout,) = [
        step
        for step in steps
        if str(step.get("uses", "")).startswith("actions/checkout@")
    ]

    assert "ref" not in checkout["with"]
    assert [step.get("uses", step.get("name")).split("@")[0] for step in steps] == [
        "actions/checkout",
        "Install pinned Claude Code (2.1.197, pre-background-subagents)",
        "anthropics/claude-code-action",
    ]


@pytest.mark.medium
def test_the_read_only_job_grants_tools_that_read_and_comment_only() -> None:
    allowed = _tool_rules("claude-contribution", "--allowedTools")

    assert set(allowed) == {
        "Task",
        "mcp__github__get_*",
        "mcp__github__list_*",
        "mcp__github__search_*",
        "mcp__github_inline_comment__*",
    }
    assert set(allowed) < set(_tool_rules("claude", "--allowedTools"))


@pytest.mark.medium
def test_the_read_only_job_has_no_shell_no_skill_and_no_tool_that_edits() -> None:
    assert set(_tool_rules("claude-contribution", "--disallowedTools")) >= {
        "Bash",
        "Skill",
        "Edit",
        "MultiEdit",
        "Write",
        "NotebookEdit",
    }


@pytest.mark.medium
def test_the_read_only_job_denies_reads_where_the_runner_keeps_secrets() -> None:
    assert set(_tool_rules("claude-contribution", "--disallowedTools")) >= {
        "Read(//proc/**)",
        "Read(//home/runner/work/_temp/**)",
        "Read(//home/runner/work/**/.git/**)",
    }


@pytest.mark.medium
def test_the_read_only_job_refuses_a_call_that_no_rule_allows() -> None:
    args = _claude_step("claude-contribution")["with"]["claude_args"].splitlines()

    assert "--permission-mode acceptEdits" in args
    assert "display_report" not in _claude_step("claude-contribution")["with"]


@pytest.mark.medium
def test_both_jobs_install_the_same_pinned_claude_code() -> None:
    installs = [
        [
            step
            for step in _job(job)["steps"]
            if "CLAUDE_CODE_VERSION" in step.get("env", {})
        ]
        for job in ("claude", "claude-contribution")
    ]

    assert len(installs[0]) == 1
    assert installs[0] == installs[1]


@pytest.mark.medium
def test_an_assignment_starts_no_job() -> None:
    assert _workflow()[True]["issues"]["types"] == ["opened"]
