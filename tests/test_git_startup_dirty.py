"""Startup visibility for uncommitted work, without claiming its ownership."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy
from tests.fixtures.git import _run_git

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair


@pytest.mark.parametrize("change", ["modified", "staged", "deleted", "untracked"])
@pytest.mark.parametrize("managed", [False, True])
def test_startup_reports_but_preserves_uncommitted_work(
    git_repo_pair: GitRepoPair,
    caplog: pytest.LogCaptureFixture,
    change: str,
    managed: bool,
) -> None:
    """A restarted strategy reports the on-disk crash shape before any write."""
    repo = git_repo_pair.local_path
    note = repo / "README.md"
    if change == "deleted":
        note.unlink()
    elif change == "untracked":
        (repo / "new.md").write_text("not committed\n")
    else:
        note.write_text("not committed\n")
        if change == "staged":
            _run_git(repo, "add", "README.md")
    before = _run_git(repo, "status", "--porcelain=v1", "-z")
    head = _run_git(repo, "rev-parse", "HEAD")
    index = _run_git(repo, "diff", "--cached")

    with caplog.at_level(logging.WARNING):
        strategy = GitWriteStrategy(
            GitWriteSettings(
                repo_url=str(git_repo_pair.remote_path) if managed else None,
                managed=managed,
                enable_pull=managed,
                enable_push=False,
                git_lfs=False,
            ),
            repo_path=repo,
        )
    try:
        health = strategy.sync_health()
        assert health is not None
        assert health.reason == "uncommitted_changes"
        assert "neither commits nor discards" in health.as_payload()["detail"]
        assert "git_worktree_dirty" in caplog.text
        assert _run_git(repo, "status", "--porcelain=v1", "-z") == before
        assert _run_git(repo, "rev-parse", "HEAD") == head
        assert _run_git(repo, "diff", "--cached") == index
    finally:
        strategy.close()


@pytest.mark.parametrize("entry", ["constructor", "start", "sync", "closed"])
def test_startup_entry_points_check_only_an_open_strategy(
    git_repo_pair: GitRepoPair, entry: str
) -> None:
    """Open lifecycle entry points inspect even without a usable remote."""
    repo = git_repo_pair.local_path
    _run_git(repo, "remote", "remove", "origin")
    (repo / "README.md").write_text("pending\n")
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_push=False, git_lfs=False),
        repo_path=repo if entry == "constructor" else None,
    )
    try:
        if entry == "closed":
            strategy.close()
            with patch("subprocess.run", side_effect=AssertionError("closed git")):
                strategy.start(repo_path=repo, pull_interval_s=600)
            assert strategy.sync_health() is None
            return
        if entry == "start":
            strategy.start(repo_path=repo, pull_interval_s=0)
        elif entry == "sync":
            strategy.sync_once(repo)
        assert strategy.sync_health() is not None
    finally:
        strategy.close()


@pytest.mark.parametrize("with_git", [False, True])
def test_clean_or_non_git_startup_stays_quiet(
    git_repo_pair: GitRepoPair,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    with_git: bool,
) -> None:
    """Ignored files do not create a warning, nor does a plain-directory vault."""
    repo = git_repo_pair.local_path if with_git else tmp_path
    if with_git:
        (repo / ".git" / "info" / "exclude").write_text("ignored.txt\n")
        (repo / "ignored.txt").write_text("ignored\n")
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_push=False, git_lfs=False), repo_path=repo
    )
    try:
        assert strategy.sync_health() is None
        assert "git_worktree_dirty" not in caplog.text
        if with_git:
            # Normal queued writes after a clean startup must not open a
            # startup condition while another path is still pending.
            (repo / "pending.md").write_text("pending\n")
            (repo / "written.md").write_text("written\n")
            strategy(repo / "written.md", "written\n", "write")
            assert strategy.sync_health() is None
    finally:
        strategy.close()


@pytest.mark.parametrize(
    "repair", ["commit", "batch", "external_pull", "external_push"]
)
def test_startup_dirt_clears_only_after_observing_a_clean_tree(
    git_repo_pair: GitRepoPair, caplog: pytest.LogCaptureFixture, repair: str
) -> None:
    """Success at the remote or on one path does not hide another dirty path."""
    repo = git_repo_pair.local_path
    (repo / "README.md").write_text("pending\n")
    (repo / "other.md").write_text("other pending\n")
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_push=False, git_lfs=False), repo_path=repo
    )
    try:
        first = strategy.sync_health()
        assert first is not None
        assert strategy.force_pull().applied
        assert strategy.sync_health() == first
        assert strategy.force_push().applied
        assert strategy.sync_health() == first
        # One committed path is not the whole dirty tree.
        strategy(repo / "README.md", "pending\n", "write")
        assert strategy.sync_health() == first
        with caplog.at_level(logging.INFO):
            if repair == "commit":
                strategy(repo / "other.md", "other pending\n", "write")
            elif repair == "batch":
                strategy.on_write_batch(
                    [(repo / "other.md", "write", None, None)], "write"
                )
            else:
                _run_git(repo, "add", "other.md")
                _run_git(repo, "commit", "-m", "operator recovery")
                assert strategy.sync_health() == first  # cached, not a subprocess
                if repair == "external_push":
                    strategy.force_push()
                else:
                    strategy.sync_once(repo)
        assert strategy.sync_health() is None
        assert caplog.text.count("git_worktree_dirty") == 1
        assert caplog.text.count("git_worktree_clean") == 1
    finally:
        strategy.close()


@pytest.mark.parametrize("dirt_clears_first", [False, True])
@pytest.mark.parametrize("last_remote", ["push", "pull"])
def test_worktree_and_remote_recovery_are_reported_independently(
    caplog: pytest.LogCaptureFixture, dirt_clears_first: bool, last_remote: str
) -> None:
    """Each condition logs recovery once, whichever one remains outstanding."""
    from markdown_vault_mcp.git.health import SyncHealthTracker

    tracker = SyncHealthTracker()
    with caplog.at_level(logging.INFO):
        tracker.worktree_observed(dirty=True)
        dirty = tracker.snapshot()
        assert dirty is not None
        tracker.push_failed("push_failed")
        tracker.pull_failed("conflict_resolution_failed")
        assert tracker.snapshot() == dirty
        if dirt_clears_first:
            tracker.worktree_observed(dirty=False)
            remote = tracker.snapshot()
            assert remote is not None
            assert remote.reason == "push_failed"
            assert remote.since == dirty.since

        first_success = (
            tracker.pull_succeeded if last_remote == "push" else tracker.push_succeeded
        )
        last_success = (
            tracker.push_succeeded if last_remote == "push" else tracker.pull_succeeded
        )
        first_success()
        assert "git_remote_resynced" not in caplog.text
        last_success()
        assert caplog.text.count("git_remote_resynced") == 1
        if not dirt_clears_first:
            assert tracker.snapshot() == dirty
            tracker.worktree_observed(dirty=False)
        assert tracker.snapshot() is None

        # Repeated clean observations are not new recovery transitions.
        tracker.push_succeeded()
        tracker.pull_succeeded()
        tracker.worktree_observed(dirty=False)
        assert caplog.text.count("git_remote_unsynced") == 1
        assert caplog.text.count("git_remote_resynced") == 1
        assert caplog.text.count("git_worktree_clean") == 1


def test_failed_status_does_not_clear_dirty_health(
    git_repo_pair: GitRepoPair,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed or timed-out observation is not evidence that work was saved."""
    import subprocess

    monkeypatch.setattr("markdown_vault_mcp.git.strategy._WORKTREE_RETRY_S", 0.0)
    repo = git_repo_pair.local_path
    (repo / "README.md").write_text("pending\n")
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_push=False, git_lfs=False), repo_path=repo
    )
    dirty = strategy.sync_health()
    try:
        for failure in (
            OSError("private detail"),
            subprocess.TimeoutExpired("git", 10),
            subprocess.CalledProcessError(1, "git", stderr="private detail"),
        ):
            with patch("subprocess.run", side_effect=failure):
                with strategy._lock:
                    strategy._observe_worktree(repo)
                assert strategy.sync_health() == dirty
        assert "git_worktree_check_failed" in caplog.text
        assert "private detail" not in caplog.text
    finally:
        strategy.close()


def test_subdirectory_vault_reports_changes_in_its_repository(
    git_repo_pair: GitRepoPair,
) -> None:
    """Sync affects the full repository, not just the configured vault folder."""
    repo = git_repo_pair.local_path
    source = repo / "notes"
    source.mkdir()
    (repo / "README.md").write_text("operator edit outside vault\n")
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_push=False, git_lfs=False), repo_path=source
    )
    try:
        assert strategy.sync_health() is not None
    finally:
        strategy.close()


def test_first_failed_check_is_retried_after_a_commit(
    git_repo_pair: GitRepoPair,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A startup inspection that failed is retried, warning only once."""
    import subprocess

    monkeypatch.setattr("markdown_vault_mcp.git.strategy._WORKTREE_RETRY_S", 0.0)
    repo = git_repo_pair.local_path
    (repo / "other.md").write_text("left behind\n")
    real_run = subprocess.run

    def status_times_out(args: list[str], *a: object, **k: object) -> object:
        if "status" in args:
            raise subprocess.TimeoutExpired("git", 10)
        return real_run(args, *a, **k)  # type: ignore[call-overload]

    with patch("subprocess.run", side_effect=status_times_out):
        strategy = GitWriteStrategy(
            GitWriteSettings(enable_push=False, git_lfs=False), repo_path=repo
        )
        with strategy._lock:
            strategy._observe_worktree(repo)
    try:
        assert strategy.sync_health() is None
        assert caplog.text.count("git_worktree_check_failed") == 1
        strategy(repo / "README.md", "written\n", "write")
        health = strategy.sync_health()
        assert health is not None
        assert health.reason == "uncommitted_changes"
    finally:
        strategy.close()


def test_nested_repositories_and_lagging_submodules_are_not_dirt(
    git_repo_pair: GitRepoPair, tmp_path: Path
) -> None:
    """Read-only nested layouts stay listed by git but are not server work."""
    repo = git_repo_pair.local_path
    sub = tmp_path / "sub"
    sub.mkdir()
    _run_git(sub, "init", "-q")
    _run_git(sub, "config", "user.email", "test@example.com")
    _run_git(sub, "config", "user.name", "Test User")
    _run_git(sub, "commit", "-q", "--allow-empty", "-m", "s1")
    _run_git(
        repo,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "-q",
        str(sub),
        "sm",
    )
    _run_git(repo, "commit", "-q", "-m", "add submodule")
    _run_git(sub, "commit", "-q", "--allow-empty", "-m", "s2")
    _run_git(repo / "sm", "fetch", "-q")
    _run_git(repo / "sm", "checkout", "-q", "FETCH_HEAD")
    (repo / "sm" / "junk.md").write_text("inside the submodule\n")
    nested = repo / "nested"
    nested.mkdir()
    _run_git(nested, "init", "-q")
    (nested / "x.md").write_text("nested\n")
    assert _run_git(repo, "status", "--porcelain=v1")  # git still lists both
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_push=False, git_lfs=False), repo_path=repo
    )
    try:
        assert strategy.sync_health() is None
    finally:
        strategy.close()


@pytest.mark.parametrize(
    ("status", "dirty"),
    [
        (b"", False),
        (b"?? nested/\0", False),
        (b"?? plain/\0", True),
        (b"?? nested/\0 M a.md\0", True),
        (b"R  new.md\0old.md\0", True),
        (b"?? nested/\0R  nested/\0x\0", True),
    ],
)
def test_status_parser(tmp_path: Path, status: bytes, dirty: bool) -> None:
    """Only untracked directories holding a repository are discounted."""
    from markdown_vault_mcp.git._cli_engine import _has_uncommitted_changes

    (tmp_path / "nested" / ".git").mkdir(parents=True)
    (tmp_path / "plain").mkdir()
    assert _has_uncommitted_changes(status, tmp_path) is dirty


def test_failed_check_backs_off_before_retrying(
    git_repo_pair: GitRepoPair,
) -> None:
    """A status that keeps failing is not rerun on every commit."""
    import subprocess

    repo = git_repo_pair.local_path
    strategy = GitWriteStrategy(GitWriteSettings(enable_push=False, git_lfs=False))
    try:
        calls = 0

        def status_times_out(*_a: object, **_k: object) -> object:
            nonlocal calls
            calls += 1
            raise subprocess.TimeoutExpired("git", 10)

        with (
            patch("subprocess.run", side_effect=status_times_out),
            strategy._lock,
        ):
            strategy._observe_worktree(repo)
            strategy._observe_worktree(repo)
        assert calls == 1
        strategy._worktree_retry_at = 0.0  # back-off elapsed
        with strategy._lock:
            strategy._observe_worktree(repo)
        assert strategy._worktree_retry_at is None
    finally:
        strategy.close()
