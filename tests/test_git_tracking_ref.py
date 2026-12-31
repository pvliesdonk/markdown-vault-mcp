"""Tests for tracking-independent remote-ref resolution.

Managed-git sync resolves the remote-tracking ref as ``origin/<branch>``
(:func:`markdown_vault_core.git._run.resolve_tracking_ref`) rather than the
branch's configured upstream (``@{upstream}``).  A managed clone may be a
detached or ``git clone --branch`` checkout that never had upstream tracking
configured; these tests pin the behaviour for the normal, non-tracking,
detached, and no-remote cases, plus an end-to-end ``force_pull`` on a clone
whose upstream tracking has been unset.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.git._run import resolve_tracking_ref
from tests.fixtures.exchange import FakeExchange, exchanging_store
from tests.fixtures.git import _run_git, _seed_remote_commit

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair


@pytest.mark.medium
class TestResolveTrackingRef:
    """:func:`resolve_tracking_ref` derives ``origin/<branch>`` locally."""

    def test_normal_clone_returns_origin_branch(
        self, git_repo_pair: GitRepoPair
    ) -> None:
        """A clone on ``main`` resolves to ``origin/main``."""
        assert resolve_tracking_ref(git_repo_pair.local_path) == "origin/main"

    def test_non_tracking_checkout_still_resolves(
        self, git_repo_pair: GitRepoPair
    ) -> None:
        """Resolution works even with no ``@{upstream}`` tracking configured.

        This is the core of the fix: unsetting the upstream makes
        ``@{upstream}`` fail, but ``origin/main`` still exists and is
        derived from the current branch name.
        """
        _run_git(git_repo_pair.local_path, "branch", "--unset-upstream")
        # Sanity: @{upstream} no longer resolves.
        upstream = subprocess.run(
            ["git", "-C", str(git_repo_pair.local_path), "rev-parse", "@{upstream}"],
            capture_output=True,
            text=True,
        )
        assert upstream.returncode != 0

        assert resolve_tracking_ref(git_repo_pair.local_path) == "origin/main"

    def test_detached_head_falls_back_to_origin_head(
        self, git_repo_pair: GitRepoPair
    ) -> None:
        """A detached HEAD with no current branch falls back to ``origin/HEAD``."""
        # origin/HEAD is not set by the manual-clone fixture; establish it.
        _run_git(git_repo_pair.local_path, "remote", "set-head", "origin", "main")
        head_sha = _run_git(git_repo_pair.local_path, "rev-parse", "HEAD").strip()
        _run_git(git_repo_pair.local_path, "checkout", head_sha)

        assert resolve_tracking_ref(git_repo_pair.local_path) == "origin/HEAD"

    def test_no_remote_returns_none(self, tmp_path: Path) -> None:
        """A repo with a commit but no ``origin`` resolves to ``None``."""
        assert resolve_tracking_ref(_no_remote_repo(tmp_path)) is None


def _no_remote_repo(tmp_path: Path) -> Path:
    """Create a repo with one commit on ``main`` and no ``origin`` remote."""
    repo = tmp_path / "no_remote"
    repo.mkdir()
    _run_git(repo, "init", "--initial-branch=main")
    _run_git(repo, "config", "user.email", "t@example.com")
    _run_git(repo, "config", "user.name", "T")
    (repo / "f.md").write_text("x\n")
    _run_git(repo, "add", "f.md")
    _run_git(repo, "commit", "-m", "c")
    return repo


@pytest.mark.small
class TestNoRemoteRefGuards:
    """Sync entry points bail out when no remote-tracking ref resolves."""

    def test_sync_once_skips_without_remote_ref(self) -> None:
        """:meth:`sync_once` contacts nobody and says HEAD did not move."""
        engine = FakeExchange({"a": ()}, here="a", there=None, linked=False)

        assert exchanging_store(engine).sync_once(engine.root) is False

        assert engine.calls == []

    def test_start_disables_loop_without_remote_ref(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """:meth:`start` starts no pull thread, which would fail a small test."""
        engine = FakeExchange({"a": ()}, here="a", there=None, linked=False)

        with caplog.at_level("INFO", logger="markdown_vault_core.git"):
            exchanging_store(engine).start(repo_path=engine.root, pull_interval_s=600)

        assert "context=start action=pull_loop_disabled" in caplog.text
        assert engine.calls == []


@pytest.mark.medium
class TestForcePullWithoutTracking:
    """End-to-end: ``force_pull`` works without ``@{upstream}`` configured."""

    def test_force_pull_merges_on_non_tracking_checkout(
        self, git_repo_pair: GitRepoPair
    ) -> None:
        """Divergent histories merge via the derived ref without ``@{upstream}``.

        The merge takes the revision of the resolved ``origin/<branch>`` ref,
        not ``@{upstream}``, on a clone whose upstream tracking has been
        unset, the path the fix exists for. A fast-forward and a conflict
        ask the same engine for the same ref, so one case stands for all.
        """
        from markdown_vault_core.git import (
            PULL_OUTCOME_MERGED,
            GitWriteSettings,
            GitWriteStrategy,
        )

        # Remote advances on file A; local commits a different file B.
        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_nt_rebase",
            file_name="remote_only.md",
            body="remote\n",
        )
        (git_repo_pair.local_path / "local_only.md").write_text("local\n")
        _run_git(git_repo_pair.local_path, "add", "local_only.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "local divergent")
        _run_git(git_repo_pair.local_path, "branch", "--unset-upstream")

        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=True, enable_push=False),
            repo_path=git_repo_pair.local_path,
        )
        result = strategy.force_pull()

        assert result.applied is True
        assert result.outcome == PULL_OUTCOME_MERGED
        assert (git_repo_pair.local_path / "remote_only.md").exists()
        assert (git_repo_pair.local_path / "local_only.md").exists()
