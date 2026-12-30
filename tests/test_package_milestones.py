"""Exercise release-package closure, retries and GitHub API semantics."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from datetime import datetime
from typing import Any

import pytest
from scripts import package_milestones as packages

pytestmark = pytest.mark.small

TAG = "2026-11-03T10:00:00+00:00"
BEFORE = "2026-11-03T09:00:00Z"
AFTER = "2026-11-03T11:00:00Z"


def milestone(
    number: int, title: str, state: str = "open", description: str = ""
) -> dict[str, Any]:
    return {
        "number": number,
        "title": title,
        "state": state,
        "description": description,
        "open_issues": 0,
        "closed_issues": 0,
    }


def item(
    number: int,
    package: int,
    *,
    closed_at: str | None = None,
    reason: str = "completed",
    pr: bool = False,
) -> dict[str, Any]:
    """An issue, or a PR; a closed PR counts as merged unless `reason` differs."""
    entry: dict[str, Any] = {
        "number": number,
        "milestone": {"number": package},
        "state": "closed" if closed_at else "open",
        "closed_at": closed_at,
    }
    if pr:
        merged = closed_at if reason == "completed" else None
        entry["pull_request"] = {"merged_at": merged}
    else:
        entry["state_reason"] = reason if closed_at else None
    return entry


class Tracker:
    def __init__(self) -> None:
        self.milestones = [
            milestone(20, "020 second"),
            milestone(9, "9.0"),
            milestone(10, "010 first"),
            milestone(30, "030 third", description="Minor. Third cut."),
        ]
        self.items: list[dict[str, Any]] = [
            item(31, 10, closed_at=BEFORE),
            item(32, 10),
            item(33, 30, closed_at=BEFORE, pr=True),
            item(34, 30, closed_at=BEFORE, reason="not_planned"),
        ]
        self.fail_close = False
        self.mutations: list[tuple[str, dict[str, Any]]] = []

    def api(self, path: str, *, fields: dict[str, Any] | None = None) -> Any:
        if fields is None:
            if "/milestones?" in path:
                return [self.counted(m) for m in self.milestones]
            number = int(path.split("milestone=")[1].split("&")[0])
            assert "state=all" in path
            return copy.deepcopy(
                [e for e in self.items if e["milestone"] == {"number": number}]
            )
        self.mutations.append((path, fields))
        number = int(path.rsplit("/", 1)[1])
        target = next(m for m in self.milestones if m["number"] == number)
        if not self.fail_close:
            target.update(fields)
        return self.counted(target)

    def counted(self, target: dict[str, Any]) -> dict[str, Any]:
        """Copy a milestone with GitHub's member counts filled in."""
        result = copy.deepcopy(target)
        for state in ("open", "closed"):
            result[f"{state}_issues"] = sum(
                e["milestone"] == {"number": target["number"]} and e["state"] == state
                for e in self.items
            )
        return result

    def get(self, number: int) -> dict[str, Any]:
        return next(m for m in self.milestones if m["number"] == number)


@pytest.fixture
def tracker(monkeypatch: pytest.MonkeyPatch) -> Tracker:
    instance = Tracker()
    monkeypatch.setattr(packages, "api", instance.api)
    monkeypatch.setattr(packages, "tag_time", lambda _: datetime.fromisoformat(TAG))
    # As many re-reads as in production, without the waits.
    monkeypatch.setattr(packages, "RELISTS", (0,) * len(packages.RELISTS))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    return instance


def test_closes_a_done_package_at_any_ordinal_and_keeps_its_title(
    tracker: Tracker, capsys: pytest.CaptureFixture[str]
) -> None:
    """Packages are an intended order; a later one can finish first (fastmcp-server-template#885)."""
    packages.run("close", "owner/repo", "4.3.0")
    third = tracker.get(30)
    assert third["state"] == "closed"
    assert third["title"] == "030 third"
    assert third["description"] == "Minor. Third cut.\n\nReleased in v4.3.0."
    # The partly shipped lower package stays open with its members.
    assert tracker.get(10)["state"] == "open"
    assert tracker.items[1]["milestone"] == {"number": 10}
    assert [path for path, _ in tracker.mutations] == ["repos/owner/repo/milestones/30"]
    assert "v4.3.0: closed package 030 third" in capsys.readouterr().out


def test_cut_that_ships_none_of_a_package_leaves_it_open(tracker: Tracker) -> None:
    """scholar-mcp v3.1.1: a fix-only patch closed the next package (fastmcp-server-template#885)."""
    tracker.items = [item(41, 20), item(42, 20), item(43, 10)]
    packages.run("close", "owner/repo", "4.3.1")
    assert not tracker.mutations


@pytest.mark.parametrize(
    "members",
    [
        [item(41, 20, closed_at=BEFORE, reason="not_planned")],
        [item(41, 20, closed_at=BEFORE, reason="unmerged", pr=True)],
        [],
    ],
    ids=["not-planned", "unmerged-pr", "empty"],
)
def test_package_with_nothing_shipped_stays_open(
    tracker: Tracker, members: list[dict[str, Any]]
) -> None:
    tracker.items = members
    packages.run("close", "owner/repo", "4.3.0")
    assert not tracker.mutations


def test_member_closed_after_the_tag_waits_for_the_next_cut(tracker: Tracker) -> None:
    """A rerun after later work lands never credits this version with it."""
    tracker.items = [item(41, 20, closed_at=BEFORE), item(42, 20, closed_at=AFTER)]
    packages.run("close", "owner/repo", "4.3.0")
    assert not tracker.mutations
    tracker.milestones = [milestone(20, "020 second")]
    with pytest.MonkeyPatch.context() as later:
        later.setattr(
            packages,
            "tag_time",
            lambda _: datetime.fromisoformat(AFTER[:-1] + "+00:00"),
        )
        packages.run("close", "owner/repo", "4.4.0")
    assert tracker.get(20)["description"] == "Released in v4.4.0."


def test_rerun_is_idempotent(tracker: Tracker) -> None:
    packages.run("close", "owner/repo", "4.3.0")
    previous = copy.deepcopy(tracker.mutations)
    packages.run("close", "owner/repo", "4.3.0")
    assert tracker.mutations == previous


def test_listing_short_of_counts_refuses_closure(
    tracker: Tracker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """scholar-mcp v3.1.1 closed a package over three unlisted open issues (fastmcp-server-template#885)."""

    def api(path: str, *, fields: dict[str, Any] | None = None) -> Any:
        listed = tracker.api(path, fields=fields)
        if fields is None and "/issues?" in path:
            return [e for e in listed if "pull_request" in e]
        return listed

    monkeypatch.setattr(packages, "api", api)
    with pytest.raises(ValueError, match="Listed 1 of 2 items in 030 third"):
        packages.run("close", "owner/repo", "4.3.0")
    assert tracker.get(30)["state"] == "open"


@pytest.mark.parametrize("mode", ["close", "warn"])
def test_one_failing_package_does_not_stop_the_others(
    tracker: Tracker,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    tracker.items = [item(41, 10, closed_at=BEFORE), item(42, 30, closed_at=BEFORE)]

    def api(path: str, *, fields: dict[str, Any] | None = None) -> Any:
        if "milestone=10&" in path:
            return []
        return tracker.api(path, fields=fields)

    monkeypatch.setattr(packages, "api", api)
    with pytest.raises(ValueError, match="010 first: Listed 0 of 1 items"):
        packages.run(mode, "owner/repo", "4.3.0")
    assert "030 third" in capsys.readouterr().out
    assert tracker.get(10)["state"] == "open"
    assert tracker.get(30)["state"] == ("closed" if mode == "close" else "open")


def test_listing_that_catches_up_proceeds(
    tracker: Tracker, monkeypatch: pytest.MonkeyPatch
) -> None:
    short = 2

    def api(path: str, *, fields: dict[str, Any] | None = None) -> Any:
        nonlocal short
        if fields is None and "/issues?" in path and short:
            short -= 1
            return []
        return tracker.api(path, fields=fields)

    monkeypatch.setattr(packages, "api", api)
    packages.run("close", "owner/repo", "4.3.0")
    assert tracker.get(30)["state"] == "closed"


def test_unapplied_closure_fails_and_a_retry_completes(tracker: Tracker) -> None:
    tracker.fail_close = True
    with pytest.raises(ValueError, match="not applied"):
        packages.run("close", "owner/repo", "4.3.0")
    assert tracker.get(30)["state"] == "open"
    tracker.fail_close = False
    packages.run("close", "owner/repo", "4.3.0")
    assert tracker.get(30)["state"] == "closed"


def test_prerelease_refuses_mutations(tracker: Tracker) -> None:
    with pytest.raises(ValueError, match="stable"):
        packages.run("close", "owner/repo", "4.3.0-rc.1")
    assert not tracker.mutations


@pytest.mark.parametrize(
    "repo", ["--method=DELETE", "-X", "owner", "owner/repo/extra", "owner/re po"]
)
def test_malformed_repo_refuses_before_any_api_call(
    monkeypatch: pytest.MonkeyPatch, repo: str
) -> None:
    """``--repo`` becomes the start of every ``gh api`` path (#694)."""
    calls: list[str] = []
    monkeypatch.setattr(packages, "api", lambda path, **_: calls.append(path))
    with pytest.raises(ValueError, match="owner/name"):
        packages.run("warn", repo)
    assert not calls


def test_api_refuses_a_path_that_reads_as_a_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A path starting with ``-`` would be parsed by ``gh api`` as an option."""
    started: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", lambda command, **_: started.append(command))
    with pytest.raises(ValueError, match="path"):
        packages.api("--method=DELETE")
    assert not started


def test_warning_names_what_a_cut_closes_and_leaves(
    tracker: Tracker, capsys: pytest.CaptureFixture[str]
) -> None:
    tracker.milestones.append(milestone(40, "v4.2.0 stamped"))
    packages.run("warn", "owner/repo")
    output = capsys.readouterr().out
    assert "::warning::Milestone v4.2.0 stamped was stamped" in output
    assert (
        "::notice::Package 010 first: 1 open item(s); a stable cut leaves it open"
        in (output)
    )
    assert "::notice::Package 030 third is done; a stable cut closes it" in output
    assert "020 second" not in output
    assert not tracker.mutations


def test_warning_names_a_package_closed_without_shipping(
    tracker: Tracker, capsys: pytest.CaptureFixture[str]
) -> None:
    tracker.items = [item(41, 20, closed_at=BEFORE, reason="not_planned")]
    packages.run("warn", "owner/repo")
    assert (
        "Package 020 second: every item closed, none completed or merged"
        in capsys.readouterr().out
    )


def test_tag_time_reads_the_tag_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def execute(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, f"{TAG}\n", "")

    monkeypatch.setattr(subprocess, "run", execute)
    assert packages.tag_time("4.3.0") == datetime.fromisoformat(TAG)
    assert calls[0][-1] == "refs/tags/v4.3.0"


def test_api_combines_pages_and_sends_json_null(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def execute(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        payload = [[{"number": 20}], [{"number": 10}]]
        stdout = json.dumps(payload if "--paginate" in command else {"milestone": None})
        return subprocess.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setattr(subprocess, "run", execute)
    assert packages.api("repos/o/r/milestones") == [{"number": 20}, {"number": 10}]
    assert "--paginate" in calls[0][0] and "--slurp" in calls[0][0]
    assert packages.api("repos/o/r/issues/1", fields={"milestone": None}) == {
        "milestone": None
    }
    assert json.loads(calls[1][1]["input"]) == {"milestone": None}
    assert "--input" in calls[1][0]


def test_cli_failure_warns_without_failing_release(
    tracker: Tracker,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tracker.fail_close = True
    monkeypatch.setattr(
        sys,
        "argv",
        ["package_milestones.py", "close", "--repo", "o/r", "--version", "1.2.3"],
    )
    assert packages.main() == 0
    assert "::warning::Package bookkeeping incomplete" in capsys.readouterr().out
    assert tracker.get(30)["state"] == "open"
