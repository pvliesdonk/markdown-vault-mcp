"""A git vault with no commits yet has an empty history, not a fault (#1608)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.git._cli_engine import GitCliEngine
from markdown_vault_core.git._engine import EngineCommandError
from markdown_vault_core.git.strategy import GitWriteStrategy
from tests.fixtures.git import GitRepoPair, _git_clone, _git_commit, _run_git

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def unborn(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    (repo / "note.md").write_text("# Note\n")
    return repo


@pytest.mark.medium
@pytest.mark.parametrize("scope", ["vault", "file", "folder"])
def test_history_is_empty(unborn: Path, scope: str) -> None:
    path = {"vault": None, "file": unborn / "note.md", "folder": unborn}[scope]
    entries = GitWriteStrategy().get_file_history(
        unborn, path, None, 10, is_dir=scope == "folder"
    )
    assert entries == []


@pytest.mark.medium
@pytest.mark.parametrize(("per_revision", "empty"), [(False, ""), (True, [])])
def test_diff_since_a_timestamp_is_empty(
    unborn: Path, per_revision: bool, empty: object
) -> None:
    diff = GitWriteStrategy().get_file_diff(
        unborn,
        unborn / "note.md",
        None,
        per_revision=per_revision,
        since_timestamp="2026-01-01T00:00:00Z",
    )
    assert diff == empty


@pytest.mark.medium
def test_head_probe_outside_a_repository_is_a_fault(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="could not read HEAD"):
        GitCliEngine(tmp_path, None).has_history()


@pytest.mark.medium
def test_corrupt_branch_ref_is_a_fault_not_an_empty_history(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    git = ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    branch = subprocess.run(
        [*git, "symbolic-ref", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    (repo / ".git" / branch).write_text("garbage\n")
    with pytest.raises(ValueError):
        GitWriteStrategy().get_file_history(repo, None, None, 10)


# What the exchange port answers while a copy, or its remote, holds no
# revision yet (#2771).


@pytest.mark.medium
def test_the_engine_is_at_no_revision_until_one_is_recorded(
    empty_repo_pair: GitRepoPair,
) -> None:
    local = empty_repo_pair.local_path
    engine = GitCliEngine(local)

    assert engine.current_revision() is None
    recorded = _git_commit(local, "a.md", "a\n", "a")
    assert engine.current_revision() == recorded


@pytest.mark.medium
def test_an_unreadable_head_is_a_fault_not_no_revision(
    empty_repo_pair: GitRepoPair, tmp_path: Path
) -> None:
    local = empty_repo_pair.local_path
    _git_commit(local, "a.md", "a\n", "a")
    (local / ".git" / "refs" / "heads" / "main").write_text("garbage\n")
    outside = tmp_path / "outside"
    outside.mkdir()

    for root in (local, outside):
        with pytest.raises(EngineCommandError):
            GitCliEngine(root).current_revision()


@pytest.mark.medium
def test_an_empty_remote_has_a_counterpart_with_no_revision(
    empty_repo_pair: GitRepoPair,
) -> None:
    local = empty_repo_pair.local_path
    engine = GitCliEngine(local)

    assert engine.counterpart() == "origin/main"
    assert engine.received_revision("origin/main") is None
    assert engine.has_unpublished("origin/main") is False
    recorded = _git_commit(local, "a.md", "a\n", "a")
    assert engine.has_unpublished("origin/main") is True
    assert engine.revisions_beyond(recorded, None) == 1
    _run_git(local, "config", "--unset", "branch.main.remote")
    assert engine.counterpart() is None


@pytest.mark.medium
def test_a_remote_that_holds_another_line_is_no_counterpart(
    empty_repo_pair: GitRepoPair, tmp_path: Path
) -> None:
    """Only a remote with no branch at all stands in for the one to come."""
    local = empty_repo_pair.local_path
    other = _git_clone(empty_repo_pair, tmp_path)
    _git_commit(other, "a.md", "a\n", "a")
    _run_git(other, "push", "-q", "origin", "HEAD:elsewhere")
    _run_git(local, "fetch", "-q", "origin")
    engine = GitCliEngine(local)

    assert engine.counterpart() is None
    with pytest.raises(EngineCommandError):
        engine.has_unpublished("origin/elsewhere")
    _run_git(local, "remote", "remove", "origin")
    assert engine.counterpart() is None
