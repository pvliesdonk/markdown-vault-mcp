"""Only the repository owner's mention starts a hosted Claude run (#2931)."""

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


def _run_condition() -> list[str]:
    return _alternatives(_workflow()["jobs"]["claude"]["if"])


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
def test_no_other_association_starts_a_run() -> None:
    condition = _workflow()["jobs"]["claude"]["if"]

    assert "MEMBER" not in condition
    assert "COLLABORATOR" not in condition
    assert "CONTRIBUTOR" not in condition


@pytest.mark.medium
def test_an_assignment_starts_no_job() -> None:
    assert _workflow()[True]["issues"]["types"] == ["opened"]
