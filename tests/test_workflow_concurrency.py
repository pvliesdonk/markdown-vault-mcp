"""Pull-request runs cancel superseded ones; branch runs are never cancelled (#2390)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


@pytest.mark.medium
@pytest.mark.parametrize("name", ["ci.yml", "codeql.yml", "spa-source-check.yml"])
def test_only_a_newer_run_of_the_same_pull_request_cancels_a_run(name: str) -> None:
    workflow = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))

    # One group per pull request, and one per commit for every other run.
    assert workflow["concurrency"] == {
        "group": (
            "${{ github.workflow }}-${{ github.event_name == 'pull_request'"
            " && github.ref || github.sha }}"
        ),
        "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
    }
