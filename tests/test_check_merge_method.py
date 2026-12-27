"""The check of how each new commit on ``main`` was merged (#2936).

``main`` takes a merge commit from an integration branch's final pull request
and from a release port pull request, and a squash from every other one.  The
ruleset cannot tell the two apart, so ``scripts/check_merge_method.py`` reads
each push to ``main`` after the fact.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from scripts.check_merge_method import (
    MERGE_COMMIT_PREFIXES,
    RULE,
    main,
    merge_commits,
    problems,
    source_branch,
)

from tests.fixtures.git import _run_git

REPO = "pvliesdonk/markdown-vault-mcp"
SHA = "2766074e14ee58035c8e25e94ab2b72c8b916c5d"


def pull(
    head_ref: str,
    merge_commit_sha: str = SHA,
    head_repo: str | None = REPO,
) -> dict[str, Any]:
    """One pull request, with the fields the check reads.

    The shape is GitHub's answer to ``GET /repos/{repo}/commits/{sha}/pulls``
    for the release port of v6.1.3, pull request 2208, cut to those fields.
    """
    return {
        "number": 2208,
        "state": "closed",
        "merge_commit_sha": merge_commit_sha,
        "head": {
            "ref": head_ref,
            "repo": None if head_repo is None else {"full_name": head_repo},
        },
        "base": {"ref": "main", "repo": {"full_name": REPO}},
    }


class Repo:
    """A repository in the working directory, with its first branch as main."""

    def __init__(self, path: Path) -> None:
        """Remember the repository and the branch it starts on.

        Args:
            path: The repository's working tree.
        """
        self.path = path
        self.main = self.git("branch", "--show-current")

    def git(self, *args: str) -> str:
        """Run git in the repository and return its output, stripped."""
        return _run_git(self.path, *args).strip()

    def head(self) -> str:
        """Return the commit main points to."""
        return self.git("rev-parse", self.main)

    def commit(self, subject: str) -> None:
        """Commit on the branch that is checked out."""
        self.git("commit", "-q", "--allow-empty", "-m", subject)

    def merge(self, branch: str) -> str:
        """Commit on ``branch``, new or not, and merge it into main.

        Returns:
            The merge commit.
        """
        if not self.git("branch", "--list", branch):
            self.git("branch", branch)
        self.git("switch", "-q", branch)
        self.commit(f"feat: work on {branch}")
        self.git("switch", "-q", self.main)
        self.git("merge", "-q", "--no-ff", "-m", f"merge {branch}", branch)
        return self.head()

    def branch_with_merge_of_main(self, branch: str) -> None:
        """Create ``branch``, move main on, and merge main into ``branch``."""
        self.git("switch", "-q", "-c", branch)
        self.commit("feat: on the branch")
        self.git("switch", "-q", self.main)
        self.commit("fix: on main")
        self.git("switch", "-q", branch)
        self.git("merge", "-q", "--no-ff", "-m", "merge main", self.main)
        self.git("switch", "-q", self.main)


@pytest.fixture
def repo(git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Repo:
    """A repository with one commit, as the working directory."""
    monkeypatch.chdir(git_repo)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.invalid")
    return Repo(git_repo)


# source_branch: which pull request a merge commit belongs to


@pytest.mark.small
@pytest.mark.parametrize(
    "head_ref", ["integration/work-lifecycle", "knope/port/v6.1.3"]
)
def test_the_head_branch_of_the_pull_request_merged_as_the_commit(
    head_ref: str,
) -> None:
    assert source_branch([pull(head_ref)], SHA, REPO) == head_ref


@pytest.mark.small
@pytest.mark.parametrize(
    "head_repo",
    [
        pytest.param("someone/markdown-vault-mcp", id="fork"),
        pytest.param(None, id="deleted-fork"),
    ],
)
@pytest.mark.parametrize("head_ref", ["integration/x", "knope/port/v9.9.9"])
def test_a_branch_of_a_fork_is_named_as_a_fork(
    head_repo: str | None, head_ref: str
) -> None:
    pulls = [pull(head_ref, head_repo=head_repo)]

    assert source_branch(pulls, SHA, REPO) == f"fork:{head_ref}"


@pytest.mark.small
def test_a_commit_without_pull_request_has_no_source_branch() -> None:
    assert source_branch([], SHA, REPO) is None


@pytest.mark.small
def test_a_pull_request_merged_as_another_commit_is_not_the_source() -> None:
    # GitHub also lists an open pull request that merely contains the commit.
    pulls = [pull("integration/later", merge_commit_sha="f" * 40)]

    assert source_branch(pulls, SHA, REPO) is None


@pytest.mark.small
def test_the_pull_request_merged_as_the_commit_is_found_among_others() -> None:
    pulls = [
        pull("integration/later", merge_commit_sha="f" * 40),
        pull("knope/port/v6.1.3"),
    ]

    assert source_branch(pulls, SHA, REPO) == "knope/port/v6.1.3"


# problems: which merge commits are not allowed


@pytest.mark.small
@pytest.mark.parametrize(
    "head_ref", ["integration/work-lifecycle", "knope/port/v6.1.3"]
)
def test_a_merge_commit_from_an_allowed_branch_passes(head_ref: str) -> None:
    assert problems([SHA], head_ref=lambda _: head_ref) == []


@pytest.mark.small
@pytest.mark.parametrize(
    "head_ref",
    [
        "feat/x",
        "knope/prepare/main",
        "renovate/all-minor-patch",
        "sync/work-lifecycle",
        "fork:integration/x",
        "fork:knope/port/v9.9.9",
    ],
)
def test_a_merge_commit_from_another_branch_fails(head_ref: str) -> None:
    assert problems([SHA], head_ref=lambda _: head_ref) == [
        f"2766074e1: merge commit from `{head_ref}`; {RULE}"
    ]


@pytest.mark.small
def test_a_merge_commit_without_pull_request_fails() -> None:
    assert problems([SHA], head_ref=lambda _: None) == [
        f"2766074e1: merge commit that is no pull request's merge; {RULE}"
    ]


@pytest.mark.medium
def test_the_port_script_names_its_branch_under_an_allowed_prefix() -> None:
    script = Path(__file__).resolve().parents[1] / "scripts" / "port_bookkeeping.sh"
    (branch,) = re.findall(r'^BRANCH="([^"]+)"$', script.read_text("utf-8"), re.M)

    assert branch.startswith(MERGE_COMMIT_PREFIXES)


# merge_commits: what a push added to main itself


@pytest.mark.medium
def test_squash_commits_are_not_listed(repo: Repo) -> None:
    before = repo.head()
    repo.commit("feat: one")

    assert merge_commits(before, repo.head()) == []


@pytest.mark.medium
def test_merges_inside_a_merged_branch_are_not_listed(repo: Repo) -> None:
    before = repo.head()
    repo.branch_with_merge_of_main("integration/sessions")
    final = repo.merge("integration/sessions")

    assert merge_commits(before, repo.head()) == [final]


@pytest.mark.medium
def test_every_merge_commit_of_a_push_is_listed_oldest_first(repo: Repo) -> None:
    before = repo.head()
    first = repo.merge("integration/earlier")
    repo.commit("fix: between the two")
    second = repo.merge("feat/x")

    assert merge_commits(before, repo.head()) == [first, second]


@pytest.mark.medium
def test_zero_before_checks_the_head_commit_only(repo: Repo) -> None:
    repo.merge("integration/earlier")
    sha = repo.merge("integration/sessions")

    assert merge_commits("0" * 40, sha) == [sha]


# main: the exit status is the check


def _pulls_from(head_ref: str | None) -> Any:
    def pulls_of_commit(_repo: str, sha: str) -> list[dict[str, Any]]:
        return [] if head_ref is None else [pull(head_ref, merge_commit_sha=sha)]

    return pulls_of_commit


@pytest.mark.medium
@pytest.mark.parametrize("branch", ["integration/sessions", "knope/port/v6.1.3"])
def test_main_passes_a_push_whose_merge_commit_is_allowed(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, branch: str
) -> None:
    monkeypatch.setenv("REPO", REPO)
    before = repo.head()
    repo.merge(branch)

    assert main([before, repo.head()], pulls_of_commit=_pulls_from(branch)) == 0


@pytest.mark.medium
@pytest.mark.parametrize("head_ref", ["feat/x", None])
def test_main_fails_a_push_whose_merge_commit_is_not_allowed(
    repo: Repo,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    head_ref: str | None,
) -> None:
    monkeypatch.setenv("REPO", REPO)
    before = repo.head()
    sha = repo.merge("feat/x")

    status = main([before, repo.head()], pulls_of_commit=_pulls_from(head_ref))

    assert status == 1
    assert (
        f"::error title=Merge method::{sha[:9]}: merge commit"
        in capsys.readouterr().out
    )


@pytest.mark.medium
def test_main_passes_a_push_of_squash_commits_without_asking_github(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPO", REPO)
    before = repo.head()
    repo.commit("feat: one")

    def never(_repo: str, _sha: str) -> list[dict[str, Any]]:
        raise AssertionError("no merge commit, so nothing to look up")

    assert main([before, repo.head()], pulls_of_commit=never) == 0


@pytest.mark.medium
def test_main_fails_when_git_does_not_have_the_commit(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("REPO", REPO)

    status = main(["e" * 40, repo.head()], pulls_of_commit=_pulls_from(None))

    assert status == 1
    assert "merge-method: git rev-list failed: " in capsys.readouterr().err


@pytest.mark.medium
def test_main_fails_when_github_refuses_the_lookup(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("REPO", REPO)
    before = repo.head()
    repo.merge("integration/sessions")

    def refused(_repo: str, _sha: str) -> list[dict[str, Any]]:
        raise subprocess.CalledProcessError(
            1, ["gh", "api", "repos/o/r/commits/x/pulls"], stderr="gh: Not Found\n"
        )

    assert main([before, repo.head()], pulls_of_commit=refused) == 1
    assert "merge-method: gh api failed: gh: Not Found" in capsys.readouterr().err


@pytest.mark.small
def test_main_refuses_to_run_without_a_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REPO", raising=False)

    with pytest.raises(SystemExit) as stopped:
        main(["a" * 40, "b" * 40], pulls_of_commit=_pulls_from(None))

    assert stopped.value.code == 2
