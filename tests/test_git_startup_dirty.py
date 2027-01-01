"""Startup visibility for uncommitted work, without claiming its ownership."""

from __future__ import annotations

import logging
import subprocess
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.git._cli_engine import _has_uncommitted_changes
from markdown_vault_core.git._engine import EngineError
from markdown_vault_core.git.health import SyncHealthTracker
from markdown_vault_core.git.strategy import GitWriteSettings, GitWriteStrategy
from tests.fixtures.clock import FakeClock
from tests.fixtures.exchange import (
    FakeExchange,
    exchanging_settings,
    exchanging_store,
)
from tests.fixtures.git import _run_git
from tests.fixtures.recording import ROOT, FakeRecorder, recording_settings

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair


@pytest.mark.medium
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
        assert health.reason == "unrecorded_changes"
        assert "neither records nor discards" in health.as_payload()["detail"]
        assert "git_worktree_dirty" in caplog.text
        assert _run_git(repo, "status", "--porcelain=v1", "-z") == before
        assert _run_git(repo, "rev-parse", "HEAD") == head
        assert _run_git(repo, "diff", "--cached") == index
    finally:
        strategy.close()


def _left_dirty() -> FakeExchange:
    """Return an engine at one revision, with leftovers and no remote."""
    engine = FakeExchange({"a": ()}, here="a", there=None, linked=False)
    engine.leftovers = True
    return engine


def _unstarted(engine: FakeExchange) -> GitWriteStrategy:
    """Return a store that was told of no vault folder yet."""
    return GitWriteStrategy(exchanging_settings(engine, enable_push=False))


@pytest.mark.small
@pytest.mark.parametrize(
    "enter",
    [
        lambda store, root: store.validate_startup(root),
        lambda store, root: store.start(repo_path=root, pull_interval_s=0),
    ],
    ids=["validate", "start"],
)
def test_startup_reports_leftovers_without_a_usable_remote(
    enter: Callable[[GitWriteStrategy, Path], None],
) -> None:
    engine = _left_dirty()
    store = _unstarted(engine)
    assert store.sync_health() is None

    enter(store, engine.root)

    health = store.sync_health()
    assert health is not None
    assert health.reason == "unrecorded_changes"


@pytest.mark.small
def test_a_first_sync_reports_leftovers_without_a_usable_remote() -> None:
    engine = _left_dirty()
    store = _unstarted(engine)

    assert store.sync_once(engine.root) is False

    assert store.sync_health() is not None
    assert engine.calls == []


@pytest.mark.small
def test_a_closed_store_does_not_look() -> None:
    engine = _left_dirty()
    store = _unstarted(engine)
    store.close()

    store.start(repo_path=engine.root, pull_interval_s=600)

    assert store.sync_health() is None
    assert engine.inspections == 0


@pytest.mark.medium
def test_an_ignored_file_is_no_leftover(
    git_repo_pair: GitRepoPair, caplog: pytest.LogCaptureFixture
) -> None:
    repo = git_repo_pair.local_path
    (repo / ".git" / "info" / "exclude").write_text("ignored.txt\n")
    (repo / "ignored.txt").write_text("ignored\n")

    store = GitWriteStrategy(
        GitWriteSettings(enable_push=False, git_lfs=False), repo_path=repo
    )

    assert store.sync_health() is None
    assert "git_worktree_dirty" not in caplog.text


@pytest.mark.medium
def test_a_folder_in_no_repository_stays_quiet(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = GitWriteStrategy(
        GitWriteSettings(enable_push=False, git_lfs=False), repo_path=tmp_path
    )

    assert store.sync_health() is None
    assert "git_worktree" not in caplog.text


@pytest.mark.small
def test_a_write_after_a_clean_startup_opens_no_startup_condition() -> None:
    """Another write may still wait for its turn; that is not leftover work."""
    recorder = FakeRecorder()
    store = GitWriteStrategy(recording_settings(recorder), repo_path=ROOT)
    recorder.leftovers = True

    store(ROOT / "written.md", "written\n", "write")

    assert [revision.names for revision in recorder.revisions] == [("written.md",)]
    assert store.sync_health() is None


def _record_by_write(store: GitWriteStrategy, repo: Path) -> None:
    store(repo / "other.md", "other pending\n", "write")


def _record_by_batch(store: GitWriteStrategy, repo: Path) -> None:
    store.on_write_batch([(repo / "other.md", "write", None, None)], "write")


def _operator_records(store: GitWriteStrategy, repo: Path) -> None:
    before = store.sync_health()
    _run_git(repo, "add", "other.md")
    _run_git(repo, "commit", "-m", "operator recovery")
    # What a write result reads is remembered; it runs no git of its own.
    assert store.sync_health() == before


def _operator_records_before_a_pull(store: GitWriteStrategy, repo: Path) -> None:
    _operator_records(store, repo)
    store.sync_once(repo)


def _operator_records_before_a_push(store: GitWriteStrategy, repo: Path) -> None:
    _operator_records(store, repo)
    store.force_push()


@pytest.mark.medium
@pytest.mark.parametrize(
    "repair",
    [
        _record_by_write,
        _record_by_batch,
        _operator_records_before_a_pull,
        _operator_records_before_a_push,
    ],
)
def test_startup_dirt_clears_only_after_observing_a_clean_tree(
    git_repo_pair: GitRepoPair,
    caplog: pytest.LogCaptureFixture,
    repair: Callable[[GitWriteStrategy, Path], None],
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
            repair(strategy, repo)
        assert strategy.sync_health() is None
        assert caplog.text.count("git_worktree_dirty") == 1
        assert caplog.text.count("git_worktree_clean") == 1
    finally:
        strategy.close()


@pytest.mark.small
@pytest.mark.parametrize("dirt_clears_first", [False, True])
@pytest.mark.parametrize("last_remote", ["push", "pull"])
def test_worktree_and_remote_recovery_are_reported_independently(
    caplog: pytest.LogCaptureFixture, dirt_clears_first: bool, last_remote: str
) -> None:
    """Each condition logs recovery once, whichever one remains outstanding."""
    tracker = SyncHealthTracker()
    with caplog.at_level(logging.INFO):
        tracker.worktree_observed(dirty=True)
        dirty = tracker.snapshot()
        assert dirty is not None
        tracker.push_failed("failed")
        tracker.pull_failed("not_combined")
        assert tracker.snapshot() == dirty
        if dirt_clears_first:
            tracker.worktree_observed(dirty=False)
            remote = tracker.snapshot()
            assert remote is not None
            assert remote.reason == "failed"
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


#: How a look at the working tree can fail: git's own errors, and the one
#: any other engine raises.
_FAILED_LOOKS = [
    OSError("private detail"),
    subprocess.TimeoutExpired("git", 10),
    subprocess.CalledProcessError(1, "git", stderr="private detail"),
    EngineError("private detail"),
]


@pytest.mark.small
@pytest.mark.parametrize("failure", _FAILED_LOOKS, ids=lambda exc: type(exc).__name__)
def test_failed_status_does_not_clear_dirty_health(
    caplog: pytest.LogCaptureFixture, failure: Exception
) -> None:
    """A failed or timed-out observation is not evidence that work was saved."""
    engine = _left_dirty()
    store = exchanging_store(engine)
    dirty = store.sync_health()
    assert dirty is not None
    engine.leftovers = failure

    store.sync_once(engine.root)

    assert engine.inspections == 2
    assert store.sync_health() == dirty
    assert (
        f"git_worktree_check_failed action=inspect_git_status error={type(failure).__name__}"
        in caplog.text
    )
    assert "private detail" not in caplog.text


@pytest.mark.medium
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


@pytest.mark.small
def test_first_failed_check_is_retried_after_a_commit(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A startup inspection that failed is retried, warning only once."""
    clock = FakeClock()
    recorder = FakeRecorder()
    recorder.leftovers = subprocess.TimeoutExpired("git", 10)
    store = GitWriteStrategy(recording_settings(recorder, clock=clock), repo_path=ROOT)
    clock.advance(60)
    store(ROOT / "one.md", "written\n", "write")
    assert store.sync_health() is None
    assert caplog.text.count("git_worktree_check_failed") == 1

    recorder.leftovers = True
    clock.advance(60)
    store(ROOT / "two.md", "written\n", "write")

    health = store.sync_health()
    assert health is not None
    assert health.reason == "unrecorded_changes"


@pytest.mark.medium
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


@pytest.mark.medium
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
    (tmp_path / "nested" / ".git").mkdir(parents=True)
    (tmp_path / "plain").mkdir()
    assert _has_uncommitted_changes(status, tmp_path) is dirty


@pytest.mark.small
def test_failed_check_backs_off_before_retrying() -> None:
    """A status that keeps failing is rerun once a minute, not on every sync."""
    clock = FakeClock()
    engine = _left_dirty()
    engine.leftovers = subprocess.TimeoutExpired("git", 10)
    store = exchanging_store(engine, clock=clock)

    inspections = []
    for seconds in (0, 59, 1, 59, 1):
        clock.advance(seconds)
        store.sync_once(engine.root)
        inspections.append(engine.inspections)

    assert inspections == [1, 1, 2, 2, 3]
