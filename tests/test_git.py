"""Tests for the git write strategy module."""

from __future__ import annotations

import hashlib
import logging
import subprocess
import time
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.config_sections._assembly import to_vault_instances
from markdown_vault_mcp.vault import VaultSettings

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair

from markdown_vault_mcp.git import (
    GitWriteSettings,
    GitWriteStrategy,
    _find_git_root,
)


@pytest.fixture
def git_repo_with_remote(
    tmp_path: Path,
    isolated_git: None,  # noqa: ARG001
) -> tuple[Path, Path]:
    """Create a working repo with a bare remote for push testing."""
    import subprocess

    bare = tmp_path / "bare.git"
    bare.mkdir()
    subprocess.run(
        ["git", "init", "--bare", str(bare)],
        check=True,
        capture_output=True,
    )

    work = tmp_path / "work"
    work.mkdir()
    subprocess.run(
        ["git", "init", str(work)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(work), "config", "user.email", "test@test.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(work), "config", "user.name", "Test"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(work), "remote", "add", "origin", str(bare)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(work), "config", "push.default", "current"],
        check=True,
        capture_output=True,
    )
    # Initial commit + push so upstream tracking exists.
    (work / "README.md").write_text("# Test\n")
    subprocess.run(
        ["git", "-C", str(work), "add", "."],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(work), "commit", "-m", "init"],
        check=True,
        capture_output=True,
    )
    # Detect the default branch name (main or master).
    branch_result = subprocess.run(
        ["git", "-C", str(work), "branch", "--show-current"],
        capture_output=True,
        text=True,
    )
    branch = branch_result.stdout.strip() or "main"
    subprocess.run(
        ["git", "-C", str(work), "push", "-u", "origin", branch],
        check=True,
        capture_output=True,
    )
    return work, bare


class TestFindGitRoot:
    def test_finds_root(self, git_repo: Path) -> None:
        """_find_git_root returns the repo root for a file inside it."""
        subdir = git_repo / "sub"
        subdir.mkdir()
        result = _find_git_root(subdir)
        assert result == git_repo

    def test_no_repo_returns_none(self, tmp_path: Path) -> None:
        """_find_git_root returns None when not in a git repo."""
        isolated = tmp_path / "no_git"
        isolated.mkdir()
        result = _find_git_root(isolated)
        assert result is None


class TestGitWriteStrategy:
    def test_commit_on_write(self, git_repo: Path) -> None:
        """Strategy commits after a write operation."""

        callback = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")

        callback(test_file, "# Note\n", "write")

        # Verify commit was created.
        result = subprocess.run(
            ["git", "-C", str(git_repo), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "write: note.md" in result.stdout

    def test_commit_on_edit(self, git_repo: Path) -> None:
        """Strategy commits after an edit operation."""

        callback = GitWriteStrategy(GitWriteSettings(push_delay_s=0))

        # First create the file and commit it.
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")
        callback(test_file, "# Note\n", "write")

        # Now edit it.
        test_file.write_text("# Edited Note\n")
        callback(test_file, "# Edited Note\n", "edit")

        result = subprocess.run(
            ["git", "-C", str(git_repo), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "edit: note.md" in result.stdout

    def test_commit_on_delete(self, git_repo: Path) -> None:
        """Strategy stages deletion after a delete operation."""

        callback = GitWriteStrategy(GitWriteSettings(push_delay_s=0))

        # README.md is already tracked. Delete it.
        readme = git_repo / "README.md"
        readme.unlink()

        callback(readme, "", "delete")

        result = subprocess.run(
            ["git", "-C", str(git_repo), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "delete: README.md" in result.stdout

    def test_commit_on_rename(self, git_repo: Path) -> None:
        """Strategy stages both old deletion and new addition on rename."""

        callback = GitWriteStrategy(GitWriteSettings(push_delay_s=0))

        # First create and track a file.
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")
        callback(test_file, "# Note\n", "write")

        # Simulate rename: move file on disk, then call callback with new path.
        new_file = git_repo / "renamed.md"
        test_file.rename(new_file)
        callback(new_file, "# Note\n", "rename")

        result = subprocess.run(
            ["git", "-C", str(git_repo), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "rename: renamed.md" in result.stdout

        # Verify the old file is not left as an unstaged deletion.
        status = subprocess.run(
            ["git", "-C", str(git_repo), "status", "--porcelain"],
            capture_output=True,
            text=True,
        )
        assert status.stdout.strip() == ""

    def test_commit_on_rename_of_untracked_file(self, git_repo: Path) -> None:
        """Rename of a never-committed file: only new path is committed."""

        callback = GitWriteStrategy(GitWriteSettings(push_delay_s=0))

        # Create file on disk without going through the callback.
        untracked = git_repo / "untracked.md"
        untracked.write_text("# Untracked\n")

        # Simulate rename: move file, call callback with new path.
        new_file = git_repo / "renamed_untracked.md"
        untracked.rename(new_file)
        callback(new_file, "# Untracked\n", "rename")

        # Commit should succeed; new file is added.
        result = subprocess.run(
            ["git", "-C", str(git_repo), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "rename: renamed_untracked.md" in result.stdout

        # Working tree is clean.
        status = subprocess.run(
            ["git", "-C", str(git_repo), "status", "--porcelain"],
            capture_output=True,
            text=True,
        )
        assert status.stdout.strip() == ""

    def test_no_repo_logs_warning(self, tmp_path: Path) -> None:
        """Strategy logs warning and skips when not in a git repo."""
        isolated = tmp_path / "no_git"
        isolated.mkdir()
        test_file = isolated / "note.md"
        test_file.write_text("# Note\n")

        callback = GitWriteStrategy(GitWriteSettings(push_delay_s=0))

        # Should not raise, just log a warning.
        callback(test_file, "# Note\n", "write")

    def test_no_op_write_skips_commit(self, git_repo: Path) -> None:
        """Writing identical content should not produce an error commit."""

        callback = GitWriteStrategy(GitWriteSettings(push_delay_s=0))

        # Create and commit the file.
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")
        callback(test_file, "# Note\n", "write")

        # Write identical content again — should not error.
        callback(test_file, "# Note\n", "write")

        # Only one write commit should exist (not two).
        result = subprocess.run(
            ["git", "-C", str(git_repo), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert result.stdout.count("write: note.md") == 1

    def test_push_failure_does_not_propagate(self, git_repo: Path) -> None:
        """Push failure is logged but does not raise."""
        callback = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")

        # Push will fail (no remote configured) but should not raise.
        callback(test_file, "# Note\n", "write")

    def test_callback_with_token(self, git_repo: Path) -> None:
        """Strategy accepts a token parameter without error."""
        callback = GitWriteStrategy(
            GitWriteSettings(token="ghp_test_token", push_delay_s=0)
        )
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")

        # Should commit successfully (push will fail — no remote).
        callback(test_file, "# Note\n", "write")


class TestGitWriteStrategyClass:
    """Tests for the GitWriteStrategy class directly."""

    def test_flush_pushes_to_remote(
        self, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """flush() pushes accumulated commits to the bare remote."""

        work, bare = git_repo_with_remote

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        md_file = work / "test.md"
        md_file.write_text("# Test\n")
        strategy(md_file, "# Test\n", "write")

        # Not pushed yet (push_delay_s=0 means push only on close/flush).
        result = subprocess.run(
            ["git", "-C", str(bare), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "write: test.md" not in result.stdout

        # Flush triggers push.
        strategy.flush()

        result = subprocess.run(
            ["git", "-C", str(bare), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "write: test.md" in result.stdout

    def test_close_flushes(self, git_repo_with_remote: tuple[Path, Path]) -> None:
        """close() flushes pending push and marks strategy as closed."""

        work, bare = git_repo_with_remote

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        md_file = work / "test.md"
        md_file.write_text("# Test\n")
        strategy(md_file, "# Test\n", "write")

        strategy.close()

        result = subprocess.run(
            ["git", "-C", str(bare), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "write: test.md" in result.stdout

        # Further writes are ignored after close.
        md_file.write_text("# Updated\n")
        strategy(md_file, "# Updated\n", "edit")
        result2 = subprocess.run(
            ["git", "-C", str(work), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "edit: test.md" not in result2.stdout

    def test_deferred_push_fires_after_delay(
        self, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """Timer-based push fires after push_delay_s of idle."""

        work, bare = git_repo_with_remote

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0.3))
        md_file = work / "test.md"
        md_file.write_text("# Test\n")
        strategy(md_file, "# Test\n", "write")

        # Not pushed immediately.
        result = subprocess.run(
            ["git", "-C", str(bare), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "write: test.md" not in result.stdout

        # Poll until push lands (max 3s).
        for _ in range(30):
            time.sleep(0.1)
            result = subprocess.run(
                ["git", "-C", str(bare), "log", "--oneline"],
                capture_output=True,
                text=True,
            )
            if "write: test.md" in result.stdout:
                break
        else:
            pytest.fail("Deferred push did not fire within 3 seconds")

        strategy.close()

    def test_multiple_writes_single_push(
        self,
        git_repo_with_remote: tuple[Path, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Multiple rapid writes coalesce into a single deferred push (#430).

        Verified deterministically rather than by racing the debounce timer: a
        long ``push_delay_s`` guarantees the timer never fires during the
        synchronous body, the pending state is asserted directly, and the push
        is then forced via ``flush()`` while counting the underlying ``_push``
        calls. (The earlier "assert not-yet-in-the-bare-log right after the
        writes" approach raced the 0.3 s timer and was flaky on Python 3.14.)
        """
        import markdown_vault_mcp.git.push_scheduler as git_push_scheduler

        work, bare = git_repo_with_remote

        push_calls: list[tuple[object, ...]] = []
        real_push = git_push_scheduler._push

        def counting_push(*args: object, **kwargs: object) -> None:
            push_calls.append(args)
            real_push(*args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(git_push_scheduler, "_push", counting_push)

        # 30 s delay: the idle timer cannot fire during the writes below, so
        # there is no timer race to lose.
        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=30.0))
        try:
            for i in range(5):
                md_file = work / f"note_{i}.md"
                md_file.write_text(f"# Note {i}\n")
                strategy(md_file, f"# Note {i}\n", "write")

            # The 5 rapid writes coalesced into exactly one pending push (each
            # write cancelled + rescheduled the single idle timer), and nothing
            # has been pushed yet — deterministic, not timer-dependent.
            assert strategy._push_pending is True
            assert strategy._timer is not None
            assert push_calls == []

            # Force the single deferred push.
            strategy.flush()

            # One push call delivered all 5 commits — coalesced, not 5 pushes.
            assert len(push_calls) == 1
            result = subprocess.run(
                ["git", "-C", str(bare), "log", "--oneline"],
                capture_output=True,
                text=True,
            )
            for i in range(5):
                assert f"write: note_{i}.md" in result.stdout
        finally:
            strategy.close()

    def test_push_with_token_to_bare_remote(
        self, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """Push with token uses GIT_ASKPASS against a local bare remote."""

        work, bare = git_repo_with_remote

        strategy = GitWriteStrategy(
            GitWriteSettings(token="dummy_token", push_delay_s=0)
        )
        md_file = work / "test.md"
        md_file.write_text("# Test\n")
        strategy(md_file, "# Test\n", "write")
        strategy.flush()

        result = subprocess.run(
            ["git", "-C", str(bare), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "write: test.md" in result.stdout

    def test_token_not_in_command_args(self, tmp_path: Path) -> None:
        """Token must not appear in any git command-line arguments."""

        from unittest.mock import patch

        recorded_cmds: list[list[str]] = []
        original_run = subprocess.run

        def recording_run(cmd: list[str], **kwargs):  # type: ignore[no-untyped-def]
            recorded_cmds.append(list(cmd))
            return original_run(cmd, **kwargs)

        # Set up repo with remote inline so we can patch subprocess.
        bare = tmp_path / "bare.git"
        bare.mkdir()
        subprocess.run(
            ["git", "init", "--bare", str(bare)],
            check=True,
            capture_output=True,
        )
        work = tmp_path / "work"
        work.mkdir()
        subprocess.run(
            ["git", "init", str(work)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(work), "config", "user.email", "test@test.com"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(work), "config", "user.name", "Test"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(work), "remote", "add", "origin", str(bare)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(work), "config", "push.default", "current"],
            check=True,
            capture_output=True,
        )

        secret_token = "super_secret_pat_xyz"
        strategy = GitWriteStrategy(
            GitWriteSettings(token=secret_token, push_delay_s=0)
        )
        md_file = work / "check.md"
        md_file.write_text("# Check\n")

        with patch("markdown_vault_mcp.git.subprocess.run", side_effect=recording_run):
            strategy(md_file, "# Check\n", "write")
            strategy.flush()

        for cmd in recorded_cmds:
            for arg in cmd:
                assert secret_token not in arg, (
                    f"Token found in command argument: {cmd!r}"
                )

    def test_git_env_askpass_uses_configured_username(self) -> None:
        """Askpass helper returns username for username prompts."""

        strategy = GitWriteStrategy(
            GitWriteSettings(token="topsecret", username="oauth2")
        )
        env = strategy._git_env()
        assert env is not None
        script = env["GIT_ASKPASS"]
        try:
            username = subprocess.run(
                [script, "Username for 'https://example.com':"],
                capture_output=True,
                text=True,
                check=True,
                env=env,
            ).stdout.strip()
            password = subprocess.run(
                [script, "Password for 'https://example.com':"],
                capture_output=True,
                text=True,
                check=True,
                env=env,
            ).stdout.strip()
            assert username == "oauth2"
            assert password == "topsecret"
        finally:
            strategy._cleanup_git_env(env)

    def test_askpass_script_is_executable_and_cleanup_pops_key(self) -> None:
        """GIT_ASKPASS script has exec bit set; cleanup_git_env removes key from dict.

        Regression test for two issues:
        1. The script must be executable (S_IXUSR) — git cannot run it otherwise.
           This guards against accidentally dropping the fchmod/chmod call.
        2. cleanup_git_env must pop (not just read) GIT_ASKPASS so the stale
           key is gone from the env dict after cleanup.
        """
        import stat
        from pathlib import Path

        from markdown_vault_mcp.git._run import _build_askpass_env, cleanup_git_env

        env = _build_askpass_env("tok", "user")
        script_path = env["GIT_ASKPASS"]
        try:
            # (1) exec bit must be set
            assert Path(script_path).stat().st_mode & stat.S_IXUSR, (
                f"GIT_ASKPASS script {script_path!r} is not executable"
            )
            # (2) cleanup removes the key from the dict AND unlinks the file
            cleanup_git_env(env)
            assert "GIT_ASKPASS" not in env, (
                "cleanup_git_env must pop GIT_ASKPASS from the env dict"
            )
            assert not Path(script_path).exists(), (
                "cleanup_git_env must unlink the temporary script file"
            )
        except AssertionError:
            # Ensure we don't leak the script on assertion failure before cleanup ran.
            import contextlib

            with contextlib.suppress(OSError):
                Path(script_path).unlink()
            raise

    def test_build_askpass_env_chmod_fallback_without_fchmod(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """On platforms without ``os.fchmod`` (e.g. Windows), the exec bit is set
        via ``os.chmod`` on the path and the script is still produced.

        Guards the portability fallback in ``_build_askpass_env``: removing
        ``os.fchmod`` must not raise ``AttributeError`` and must still yield an
        executable askpass script.
        """
        import os
        import stat
        from pathlib import Path

        from markdown_vault_mcp.git._run import _build_askpass_env, cleanup_git_env

        monkeypatch.delattr(os, "fchmod", raising=False)

        env = _build_askpass_env("tok", "user")
        script_path = env["GIT_ASKPASS"]
        try:
            assert Path(script_path).stat().st_mode & stat.S_IXUSR, (
                "chmod fallback did not make the askpass script executable"
            )
        finally:
            cleanup_git_env(env)

    def test_build_askpass_env_unlinks_script_on_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """If a step after mkstemp fails, the temp script is unlinked (no leak).

        Guards the ``except BaseException`` cleanup path in ``_build_askpass_env``
        (#659): when ``os.fchmod`` raises, the still-owned fd is closed, the
        just-created temp file is removed, and the original error propagates.
        """
        import os
        import tempfile
        from pathlib import Path

        from markdown_vault_mcp.git import _run

        created: dict[str, str] = {}
        real_mkstemp = tempfile.mkstemp

        def recording_mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
            fd, path = real_mkstemp(*args, **kwargs)  # type: ignore[arg-type]
            created["path"] = path
            return fd, path

        def boom(*_args: object, **_kwargs: object) -> None:
            raise OSError("simulated fchmod failure")

        monkeypatch.setattr(tempfile, "mkstemp", recording_mkstemp)
        monkeypatch.setattr(os, "fchmod", boom)

        with pytest.raises(OSError, match="simulated fchmod failure"):
            _run._build_askpass_env("tok", "user")

        assert "path" in created, "mkstemp was not reached"
        assert not Path(created["path"]).exists(), (
            "temp askpass script leaked when _build_askpass_env failed mid-build"
        )

    def test_build_askpass_env_write_failure_propagates_not_ebadf(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A write failure inside the fdopen block propagates the original error.

        Exercises the second branch of the ``except BaseException`` cleanup in
        ``_build_askpass_env`` (#659): when ``f.write`` raises inside the
        ``with os.fdopen(fd)`` block, the context manager has already closed the
        fd, so the explicit ``os.close(fd)`` in the handler is a double-close that
        raises ``OSError(EBADF)``.  The ``contextlib.suppress(OSError)`` must
        absorb it so the ORIGINAL error propagates (not a misleading "Bad file
        descriptor"), and the temp script must still be unlinked.
        """
        import os
        import tempfile
        from pathlib import Path

        from markdown_vault_mcp.git import _run

        created: dict[str, str] = {}
        real_mkstemp = tempfile.mkstemp
        real_fdopen = os.fdopen

        def recording_mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
            fd, path = real_mkstemp(*args, **kwargs)  # type: ignore[arg-type]
            created["path"] = path
            return fd, path

        class _BoomWriter:
            """Delegates ``__exit__`` to the real file (closing the fd) but
            raises on ``write`` to force a failure inside the ``with`` block."""

            def __init__(self, real: object) -> None:
                self._real = real

            def __enter__(self) -> _BoomWriter:
                return self

            def __exit__(self, *exc: object) -> object:
                return self._real.__exit__(*exc)  # type: ignore[attr-defined]

            def write(self, *_args: object, **_kwargs: object) -> None:
                raise RuntimeError("simulated write failure")

        def fake_fdopen(fd: int, *args: object, **kwargs: object) -> _BoomWriter:
            return _BoomWriter(real_fdopen(fd, *args, **kwargs))  # type: ignore[arg-type]

        monkeypatch.setattr(tempfile, "mkstemp", recording_mkstemp)
        monkeypatch.setattr(os, "fdopen", fake_fdopen)

        with pytest.raises(RuntimeError, match="simulated write failure"):
            _run._build_askpass_env("tok", "user")

        assert "path" in created, "mkstemp was not reached"
        assert not Path(created["path"]).exists(), (
            "temp askpass script leaked when write failed inside the fdopen block"
        )

    def test_startup_recovery_pushes_unpushed(
        self, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """On first invocation, unpushed local commits are pushed."""

        work, bare = git_repo_with_remote

        # Create a local commit without pushing.
        md_file = work / "local_only.md"
        md_file.write_text("# Local\n")
        subprocess.run(
            ["git", "-C", str(work), "add", "--", str(md_file)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(work), "commit", "-m", "local only"],
            check=True,
            capture_output=True,
        )

        # Verify not on remote.
        result = subprocess.run(
            ["git", "-C", str(bare), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "local only" not in result.stdout

        # Create strategy and trigger first invocation.
        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        md_file2 = work / "trigger.md"
        md_file2.write_text("# Trigger\n")
        strategy(md_file2, "# Trigger\n", "write")
        strategy.flush()

        # Both the old unpushed commit and the new one should be on remote.
        result = subprocess.run(
            ["git", "-C", str(bare), "log", "--oneline"],
            capture_output=True,
            text=True,
        )
        assert "local only" in result.stdout
        assert "write: trigger.md" in result.stdout

    def test_do_push_keeps_pending_on_failure(self, tmp_path: Path) -> None:
        """A failed push leaves _push_pending set so the pull loop retries (#957)."""
        from unittest.mock import patch

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        strategy._git_root = tmp_path
        strategy._push_pending = True

        fake_exc = subprocess.CalledProcessError(
            returncode=128,
            cmd=["git", "push", "origin"],
            stderr="non-fast-forward",
        )
        with patch("markdown_vault_mcp.git.push_scheduler._push", side_effect=fake_exc):
            # _do_push_safe swallows the error; the flag must stay set.
            strategy._push_scheduler.do_push_safe()

        assert strategy._push_pending is True

    def test_do_push_clears_pending_on_success(self, tmp_path: Path) -> None:
        """A successful push clears _push_pending (#957)."""
        from unittest.mock import patch

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        strategy._git_root = tmp_path
        strategy._push_pending = True

        with patch("markdown_vault_mcp.git.push_scheduler._push") as mock_push:
            strategy._push_scheduler.do_push()

        assert mock_push.called
        assert strategy._push_pending is False


class TestConfigIntegration:
    def test_git_token_wires_up_strategy(self, tmp_path: Path) -> None:
        """Legacy mode: token-only config still wires pull+push strategy."""
        from markdown_vault_mcp.config import ProjectConfig

        config = ProjectConfig(
            source_dir=tmp_path,
            read_only=False,
            git_token="ghp_test",
        )
        instances = to_vault_instances(config)
        assert instances.on_write is not None
        assert isinstance(instances.on_write, GitWriteStrategy)
        assert instances.git_pull_interval_s == 600

    def test_no_git_token_uses_local_only_mode(self, tmp_path: Path) -> None:
        """No token and no repo URL uses local-only mode with no pull loop."""
        from markdown_vault_mcp.config import ProjectConfig

        config = ProjectConfig(
            source_dir=tmp_path,
            read_only=False,
        )
        instances = to_vault_instances(config)
        assert instances.on_write is not None
        assert instances.git_pull_interval_s == 0

    def test_git_repo_url_enables_managed_mode(self, tmp_path: Path) -> None:
        """Managed mode uses configured pull interval and write callback."""

        from markdown_vault_mcp.config import ProjectConfig

        bare = tmp_path / "remote.git"
        subprocess.run(
            ["git", "init", "--bare", str(bare)],
            check=True,
            capture_output=True,
        )

        config = ProjectConfig(
            source_dir=tmp_path / "vault",
            read_only=False,
            git_repo_url=str(bare),
            git_token="ghp_test",
            git_pull_interval_s=321,
        )
        instances = to_vault_instances(config)
        assert instances.on_write is not None
        assert instances.git_pull_interval_s == 321

    def test_push_delay_passed_to_strategy(self, tmp_path: Path) -> None:
        """to_vault_instances() passes git_push_delay_s to strategy."""
        from markdown_vault_mcp.config import ProjectConfig

        config = ProjectConfig(
            source_dir=tmp_path,
            read_only=False,
            git_token="ghp_test",
            git_push_delay_s=60.0,
        )
        instances = to_vault_instances(config)
        strategy = instances.on_write
        assert isinstance(strategy, GitWriteStrategy)
        assert strategy._push_delay_s == 60.0

    def test_from_env_reads_push_delay(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ProjectConfig.from_env() reads GIT_PUSH_DELAY_S from environment."""
        from markdown_vault_mcp.config import ProjectConfig

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GIT_PUSH_DELAY_S", "45")
        config = ProjectConfig.from_env()
        assert config.git.push_delay_s == 45.0

    def test_from_env_invalid_push_delay_raises(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ProjectConfig.from_env() raises on a non-numeric GIT_PUSH_DELAY_S (#638)."""
        from markdown_vault_mcp.config import ProjectConfig
        from markdown_vault_mcp.exceptions import ConfigurationError

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GIT_PUSH_DELAY_S", "not_a_number")
        with pytest.raises(ConfigurationError):
            ProjectConfig.from_env()


class TestVaultCloseWiresStrategy:
    def test_vault_close_leaves_on_write_to_its_owner(self, tmp_path: Path) -> None:
        """Vault.close() never closes an injected on_write; its owner does (#1765)."""
        from markdown_vault_mcp.vault import Vault

        closed = []

        class MockStrategy:
            def __call__(self, path, content, operation):  # type: ignore[no-untyped-def]
                pass

            def close(self) -> None:
                closed.append(True)

        vault = tmp_path / "vault"
        vault.mkdir()
        (vault / "test.md").write_text("# Test\n")
        col = Vault(
            source_dir=vault,
            settings=VaultSettings(
                read_only=False,
            ),
            on_write=MockStrategy(),  # type: ignore[arg-type]
        )
        col.close()

        assert closed == []


class TestTokenRedactionInLogs:
    """Token must never appear in log output — even when it leaks via stderr."""

    def test_stage_and_commit_error_token_redacted(
        self, git_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """CalledProcessError in __call__ redacts token from logged stderr."""

        from unittest.mock import patch

        secret = "ghp_supersecret_token_xyz"
        strategy = GitWriteStrategy(GitWriteSettings(token=secret, push_delay_s=0))

        # Force _git_root to the repo so we skip the init path.
        strategy._git_root = git_repo
        strategy._checked = True

        fake_exc = subprocess.CalledProcessError(
            returncode=1,
            cmd=["git", "commit"],
            stderr=f"remote: Invalid credentials {secret}",
        )

        with (
            patch(
                "markdown_vault_mcp.git.strategy._stage_and_commit",
                side_effect=fake_exc,
            ),
            caplog.at_level(logging.ERROR, logger="markdown_vault_mcp.git"),
        ):
            test_file = git_repo / "note.md"
            test_file.write_text("# Note\n")
            strategy(test_file, "# Note\n", "write")

        log_text = " ".join(r.message for r in caplog.records)
        assert secret not in log_text
        assert "***" in log_text

    def test_do_push_safe_called_process_error_token_redacted(
        self, git_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """_do_push_safe redacts token when push raises CalledProcessError."""

        from unittest.mock import patch

        secret = "ghp_push_secret_abc123"
        strategy = GitWriteStrategy(GitWriteSettings(token=secret, push_delay_s=0))
        strategy._git_root = git_repo
        strategy._push_pending = True

        fake_exc = subprocess.CalledProcessError(
            returncode=128,
            cmd=["git", "push", "origin"],
            stderr=f"fatal: authentication failed — token={secret}",
        )

        with (
            patch("markdown_vault_mcp.git.push_scheduler._push", side_effect=fake_exc),
            # The per-attempt line moved to WARNING in #1330 — DEBUG was
            # invisible at the level deployments run at, so an operator saw
            # the transition into the unsynced state and never its cause.
            caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp.git"),
        ):
            strategy._push_scheduler.do_push_safe()

        log_text = " ".join(r.message for r in caplog.records)
        assert secret not in log_text
        assert "***" in log_text

    def test_do_push_safe_generic_exception_caught(
        self, git_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """_do_push_safe catches generic Exception and logs it without propagating."""

        from unittest.mock import patch

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        strategy._git_root = git_repo
        strategy._push_pending = True

        with (
            patch(
                "markdown_vault_mcp.git.push_scheduler._push",
                side_effect=RuntimeError("network down"),
            ),
            caplog.at_level(logging.ERROR, logger="markdown_vault_mcp.git"),
        ):
            # Must not raise.
            strategy._push_scheduler.do_push_safe()

        assert any("git_push_unexpected_error" in r.message for r in caplog.records)

    def test_push_if_unpushed_token_redacted_on_failure(
        self, git_repo_with_remote: tuple[Path, Path], caplog: pytest.LogCaptureFixture
    ) -> None:
        """_push_if_unpushed redacts token in logged error when startup push fails."""

        from unittest.mock import patch

        work, _bare = git_repo_with_remote

        # Create an unpushed local commit so _push_if_unpushed actually calls _push.
        md_file = work / "unpushed.md"
        md_file.write_text("# Unpushed\n")
        subprocess.run(
            ["git", "-C", str(work), "add", "--", str(md_file)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(work), "commit", "-m", "unpushed"],
            check=True,
            capture_output=True,
        )

        secret = "ghp_startup_token_999"
        strategy = GitWriteStrategy(GitWriteSettings(token=secret, push_delay_s=0))
        strategy._git_root = work

        fake_exc = subprocess.CalledProcessError(
            returncode=128,
            cmd=["git", "push", "origin"],
            stderr=f"remote: bad credentials {secret}",
        )

        with (
            patch("markdown_vault_mcp.git.push_scheduler._push", side_effect=fake_exc),
            caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp.git"),
        ):
            strategy._push_scheduler.push_if_unpushed()

        log_text = " ".join(r.message for r in caplog.records)
        assert secret not in log_text
        assert "***" in log_text


class TestGitLfsSupport:
    """Tests for the git_lfs parameter on GitWriteStrategy."""

    def test_git_lfs_pull_on_init(
        self, git_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """When git_lfs=True, git lfs pull is called during first invocation."""

        from unittest.mock import patch

        strategy = GitWriteStrategy(GitWriteSettings(git_lfs=True))
        strategy._git_root = git_repo
        strategy._checked = True  # skip _find_git_root; trigger lfs directly

        recorded_cmds: list[list[str]] = []

        def mock_run(cmd: list[str], **kwargs):  # type: ignore[no-untyped-def]  # noqa: ARG001
            from unittest.mock import MagicMock

            recorded_cmds.append(list(cmd))
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with (
            patch("markdown_vault_mcp.git.subprocess.run", side_effect=mock_run),
            caplog.at_level(logging.INFO, logger="markdown_vault_mcp.git"),
        ):
            strategy._lfs_pull()

        lfs_cmds = [c for c in recorded_cmds if "lfs" in c]
        assert len(lfs_cmds) == 1
        assert lfs_cmds[0] == [
            "git",
            "-C",
            str(git_repo),
            "lfs",
            "pull",
        ]
        assert any("git_lfs_pull_succeeded" in r.message for r in caplog.records)

    def test_git_lfs_disabled_skips_pull(self, git_repo: Path) -> None:
        """When git_lfs=False, no git lfs commands are issued."""
        from unittest.mock import patch

        strategy = GitWriteStrategy(GitWriteSettings(git_lfs=False))
        strategy._git_root = git_repo

        recorded_cmds: list[list[str]] = []

        def mock_run(cmd: list[str], **kwargs):  # type: ignore[no-untyped-def]  # noqa: ARG001
            from unittest.mock import MagicMock

            recorded_cmds.append(list(cmd))
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("markdown_vault_mcp.git.subprocess.run", side_effect=mock_run):
            strategy._lfs_pull()

        lfs_cmds = [c for c in recorded_cmds if "lfs" in c]
        assert lfs_cmds == []

    def test_git_lfs_pull_failure_logged_not_raised(
        self, git_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """LFS pull failure is logged at ERROR but does not propagate."""

        from unittest.mock import patch

        strategy = GitWriteStrategy(GitWriteSettings(git_lfs=True))
        strategy._git_root = git_repo

        fake_exc = subprocess.CalledProcessError(
            returncode=1,
            cmd=["git", "-C", str(git_repo), "lfs", "pull"],
            stderr="error: failed to fetch some/object",
        )

        with (
            patch("markdown_vault_mcp.git.subprocess.run", side_effect=fake_exc),
            caplog.at_level(logging.ERROR, logger="markdown_vault_mcp.git"),
        ):
            # Must not raise.
            strategy._lfs_pull()

        assert any("git_lfs_pull_failed" in r.message for r in caplog.records)

    def test_git_lfs_pull_file_not_found_logged_not_raised(
        self, git_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """When git-lfs is not on PATH, logs ERROR and does not propagate."""

        from unittest.mock import patch

        strategy = GitWriteStrategy(GitWriteSettings(git_lfs=True))
        strategy._git_root = git_repo

        with (
            patch(
                "markdown_vault_mcp.git.subprocess.run",
                side_effect=FileNotFoundError("git not found"),
            ),
            caplog.at_level(logging.ERROR, logger="markdown_vault_mcp.git"),
        ):
            # Must not raise.
            strategy._lfs_pull()

        assert any("git_lfs_pull_failed" in r.message for r in caplog.records)

    def test_git_lfs_default_is_true(self) -> None:
        """GitWriteStrategy defaults to git_lfs=True."""
        strategy = GitWriteStrategy()
        assert strategy._git_lfs is True

    def test_lfs_pull_triggered_via_call(self, git_repo: Path) -> None:
        """__call__() triggers _lfs_pull() on first invocation when git_lfs=True."""
        from unittest.mock import MagicMock, patch

        strategy = GitWriteStrategy(GitWriteSettings(git_lfs=True, push_delay_s=0))

        lfs_pull_mock = MagicMock()
        commit_mock = MagicMock()
        push_if_unpushed_mock = MagicMock()

        test_file = git_repo / "note.md"
        test_file.write_text("# Test\n")

        with (
            patch.object(strategy, "_lfs_pull", lfs_pull_mock),
            patch.object(
                strategy._push_scheduler, "push_if_unpushed", push_if_unpushed_mock
            ),
            patch("markdown_vault_mcp.git.strategy._stage_and_commit", commit_mock),
        ):
            # First call — triggers lazy init including _lfs_pull.
            strategy(test_file, "# Test\n", "write")
            assert lfs_pull_mock.call_count == 1, (
                "_lfs_pull must be called on first __call__"
            )

            # Second call — lazy init is skipped; _lfs_pull not called again.
            strategy(test_file, "# Test\n", "write")
            assert lfs_pull_mock.call_count == 1, "_lfs_pull must not be called again"


class TestStageAndCommitPathHandling:
    """Path fallback and rejection through real Git repositories."""

    def test_symlinked_path_commits_with_full_path_subject(
        self, git_repo: Path, tmp_path: Path
    ) -> None:
        """A path via an alias can stage despite being lexical outside the root."""
        from tests.fixtures.git import _run_git

        alias = tmp_path / "alias"
        try:
            alias.symlink_to(git_repo, target_is_directory=True)
        except OSError as exc:
            import os

            if os.name == "nt":
                pytest.skip(f"directory symlinks unavailable: {exc}")
            raise
        note = alias / "note.md"
        note.write_bytes(b"note\n")
        strategy = GitWriteStrategy(GitWriteSettings(enable_push=False, git_lfs=False))
        try:
            strategy(note, "note\n", "write")
            assert (
                _run_git(git_repo, "log", "-1", "--format=%s").strip()
                == f"write: {note}"
            )
            assert _run_git(git_repo, "show", "HEAD:note.md") == "note\n"
        finally:
            strategy.close()

    def test_outside_path_is_rejected_without_a_commit(
        self, git_repo: Path, tmp_path: Path
    ) -> None:
        """A truly outside file cannot be staged into this repository."""
        from markdown_vault_mcp.git import _stage_and_commit
        from markdown_vault_mcp.git._engine import EngineCommandError
        from tests.fixtures.git import _git_head, _run_git

        outside = tmp_path / "outside.md"
        outside.write_bytes(b"outside\n")
        before = _git_head(git_repo)
        with pytest.raises(EngineCommandError):
            _stage_and_commit(git_repo, outside, "write")
        assert _git_head(git_repo) == before
        assert _run_git(git_repo, "status", "--porcelain") == ""


class TestGlobMetacharactersInNoteNames:
    """A note named like a glob is one note, not a pattern (#1303, #1304).

    Git reads a pathspec as a wildmatch pattern unless told otherwise, so
    ``b[1].md`` selected ``b1.md``: the note's history listed its sibling's
    commits, and its write swept the sibling's uncommitted work into the
    note's own commit.
    """

    @staticmethod
    def _seed_sibling(repo: Path) -> Path:
        """Commit ``b1.md``, the note a bare ``b[1].md`` pathspec matches."""
        sibling = repo / "b1.md"
        sibling.write_text("# sibling v1\n")
        subprocess.run(
            ["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", "seed sibling"],
            check=True,
            capture_output=True,
        )
        return sibling

    @staticmethod
    def _porcelain(repo: Path) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    @staticmethod
    def _last_commit_files(repo: Path) -> list[str]:
        """Paths in the last commit, with ``--no-renames`` so a rename shows both.

        Matches :func:`_commit_files` further down this module: without it git
        renders a rename as the new name alone, and a test asserting the two
        sides would be reading git's presentation rather than what was staged.
        """
        out = subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "show",
                "--format=",
                "--name-only",
                "--no-renames",
                "HEAD",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        return sorted(line for line in out.splitlines() if line)

    def test_delete_stages_only_the_notes_own_removal(self, git_repo: Path) -> None:
        """Deleting the note does not stage the sibling's pending edit."""
        callback = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
        sibling = self._seed_sibling(git_repo)
        note = git_repo / "b[1].md"
        note.write_text("# bracket note\n")
        callback(note, "# bracket note\n", "write")

        sibling.write_text("# sibling v2, still being written\n")
        note.unlink()
        callback(note, "", "delete")

        assert self._last_commit_files(git_repo) == ["b[1].md"]
        assert self._porcelain(git_repo) == " M b1.md\n"

    def test_rename_stages_both_sides_of_the_note_and_nothing_else(
        self, git_repo: Path
    ) -> None:
        """The riskiest conversion: two pathspec lists, built beside raw compares."""
        from markdown_vault_mcp.git import _stage_and_commit

        callback = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
        sibling = self._seed_sibling(git_repo)
        old_abs = git_repo / "b[1].md"
        old_abs.write_text("# bracket note\n")
        callback(old_abs, "# bracket note\n", "write")

        sibling.write_text("# sibling v2, still being written\n")
        new_abs = git_repo / "b[2].md"
        old_abs.rename(new_abs)

        _stage_and_commit(git_repo, new_abs, "rename", old_path=old_abs)

        assert self._last_commit_files(git_repo) == ["b[1].md", "b[2].md"]
        assert self._porcelain(git_repo) == " M b1.md\n"

    def test_history_of_a_glob_named_note_is_its_own(self, git_repo: Path) -> None:
        """#1303: the note reports its commits, not every match of its name."""
        from markdown_vault_mcp.managers.git_query import GitQueryManager

        callback = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
        sibling = self._seed_sibling(git_repo)
        note = git_repo / "b[1].md"
        note.write_text("# bracket note\n")
        callback(note, "# bracket note\n", "write")
        # A commit that touches the sibling only, after the note exists.
        sibling.write_text("# sibling v2\n")
        callback(sibling, "# sibling v2\n", "write")

        mgr = GitQueryManager(GitWriteStrategy(), git_repo)

        assert [entry.message for entry in mgr.get_history("b[1].md", limit=10)] == [
            "write: b[1].md"
        ]
        # The sibling is unaffected in the other direction: its own history is
        # still whole.
        assert len(mgr.get_history("b1.md", limit=10)) == 2


class TestGitSyncOnce:
    def test_sync_once_fast_forwards(
        self, tmp_path: Path, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """sync_once() fast-forwards when the remote has advanced."""

        work, bare = git_repo_with_remote

        other = tmp_path / "other"
        subprocess.run(
            ["git", "clone", str(bare), str(other)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "config", "user.email", "test@test.com"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "config", "user.name", "Test"],
            check=True,
            capture_output=True,
        )

        (other / "README.md").write_text("# Remote advance\n")
        subprocess.run(
            ["git", "-C", str(other), "add", "."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "commit", "-m", "remote advance"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "push"],
            check=True,
            capture_output=True,
        )

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        did_advance = strategy.sync_once(work)
        assert did_advance is True
        assert "Remote advance" in (work / "README.md").read_text()

    def test_sync_once_passes_env_to_lfs_pull(
        self, tmp_path: Path, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """sync_once() forwards the auth env to git lfs pull."""

        work, bare = git_repo_with_remote

        other = tmp_path / "other"
        subprocess.run(
            ["git", "clone", str(bare), str(other)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "config", "user.email", "test@test.com"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "config", "user.name", "Test"],
            check=True,
            capture_output=True,
        )
        (other / "README.md").write_text("# Remote advance\n")
        subprocess.run(
            ["git", "-C", str(other), "add", "."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "commit", "-m", "remote advance"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "push"],
            check=True,
            capture_output=True,
        )

        strategy = GitWriteStrategy(GitWriteSettings(token="ghp_test", push_delay_s=0))
        captured: list[dict[str, str] | None] = []

        def fake_lfs_pull(env: dict[str, str] | None = None) -> None:
            # Snapshot the env at call time: sync_once's finally-block runs
            # cleanup_git_env(env), which pops GIT_ASKPASS from the same dict,
            # so a by-reference capture would not see it post-cleanup (#659).
            captured.append(dict(env) if env is not None else None)

        strategy._lfs_pull = fake_lfs_pull  # type: ignore[assignment]
        did_advance = strategy.sync_once(work)
        assert did_advance is True
        assert captured
        assert captured[-1] is not None
        assert "GIT_ASKPASS" in captured[-1]

    def test_sync_once_conflict_preserves_existing_frontmatter(
        self,
        tmp_path: Path,
        git_repo_with_remote: tuple[Path, Path],
    ) -> None:
        """Conflict resolution preserves existing frontmatter on both files."""
        import frontmatter as fm

        work, bare = git_repo_with_remote

        # Local commit with frontmatter.
        (work / "note.md").write_text(
            "---\ntitle: MCP Note\ntags: [test]\n---\n# MCP content\n"
        )
        subprocess.run(
            ["git", "-C", str(work), "add", "."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(work), "commit", "-m", "local note"],
            check=True,
            capture_output=True,
        )

        # Remote commit on same file with different frontmatter.
        other = tmp_path / "other"
        subprocess.run(
            ["git", "clone", str(bare), str(other)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "config", "user.email", "test@test.com"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "config", "user.name", "Test"],
            check=True,
            capture_output=True,
        )
        (other / "note.md").write_text(
            "---\ntitle: Obsidian Note\ntags: [vault]\n---\n# Obsidian content\n"
        )
        subprocess.run(
            ["git", "-C", str(other), "add", "."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "commit", "-m", "remote note"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "push"],
            check=True,
            capture_output=True,
        )

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        did_advance = strategy.sync_once(work)
        assert did_advance is True

        # Original: upstream frontmatter preserved + conflict fields added.
        orig_post = fm.loads((work / "note.md").read_text())
        assert orig_post.metadata["title"] == "Obsidian Note"
        assert orig_post.metadata["tags"] == ["vault"]
        assert "x-markdown-vault-mcp-conflict-with" in orig_post.metadata
        # Existing fields keep their order; the conflict fields append (#2029).
        assert list(orig_post.metadata) == [
            "title",
            "tags",
            "x-markdown-vault-mcp-conflict-with",
            "x-markdown-vault-mcp-conflict-date",
        ]

        # Conflict file: MCP frontmatter preserved + conflict fields added.
        conflict_files = list(work.glob("note.conflict-mcp-*.md"))
        assert len(conflict_files) == 1
        conflict_post = fm.loads(conflict_files[0].read_text())
        assert conflict_post.metadata["title"] == "MCP Note"
        assert conflict_post.metadata["tags"] == ["test"]
        assert conflict_post.metadata["x-markdown-vault-mcp-conflict-with"] == "note.md"
        assert list(conflict_post.metadata) == [
            "title",
            "tags",
            "x-markdown-vault-mcp-conflict-with",
            "x-markdown-vault-mcp-conflict-date",
        ]

    def test_sync_once_conflict_non_conflicting_files_preserved(
        self,
        tmp_path: Path,
        git_repo_with_remote: tuple[Path, Path],
    ) -> None:
        """Non-conflicting local changes in the same commit survive the pull."""

        work, bare = git_repo_with_remote

        # Local commit: modify README.md AND add a new file.
        (work / "README.md").write_text("# Local diverge\n")
        (work / "safe-note.md").write_text("# Safe note\n")
        subprocess.run(
            ["git", "-C", str(work), "add", "."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(work), "commit", "-m", "local changes"],
            check=True,
            capture_output=True,
        )

        # Remote: only modify README.md (conflict), leave safe-note.md alone.
        other = tmp_path / "other"
        subprocess.run(
            ["git", "clone", str(bare), str(other)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "config", "user.email", "test@test.com"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "config", "user.name", "Test"],
            check=True,
            capture_output=True,
        )
        (other / "README.md").write_text("# Remote diverge\n")
        subprocess.run(
            ["git", "-C", str(other), "add", "."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "commit", "-m", "remote diverge"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "push"],
            check=True,
            capture_output=True,
        )

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        did_advance = strategy.sync_once(work)
        assert did_advance is True

        # Non-conflicting file preserved by the merge.
        assert (work / "safe-note.md").exists()
        assert "# Safe note" in (work / "safe-note.md").read_text()

        # Conflict file created for README.md.
        conflict_files = list(work.glob("README.conflict-mcp-*.md"))
        assert len(conflict_files) == 1

    def test_sync_once_conflict_commit_failure_returns_false(
        self,
        tmp_path: Path,
        git_repo_with_remote: tuple[Path, Path],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """sync_once returns False when the merge revision cannot be recorded.

        Nothing has moved by then, so HEAD stays where it was (#462).
        """
        import subprocess as _real_subprocess

        work, bare = git_repo_with_remote

        # Local-only divergent commit on README.md.
        (work / "README.md").write_text("# Local diverge\n")
        subprocess.run(
            ["git", "-C", str(work), "add", "."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(work), "commit", "-m", "local diverge"],
            check=True,
            capture_output=True,
        )

        # Advance remote via sibling clone, conflicting on the same file.
        other = tmp_path / "other"
        subprocess.run(
            ["git", "clone", str(bare), str(other)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "config", "user.email", "test@test.com"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "config", "user.name", "Test"],
            check=True,
            capture_output=True,
        )
        (other / "README.md").write_text("# Remote diverge\n")
        subprocess.run(
            ["git", "-C", str(other), "add", "."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "commit", "-m", "remote diverge"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(other), "push"],
            check=True,
            capture_output=True,
        )

        real_run = _real_subprocess.run

        def _patched_run(args: list[str], **kwargs: object) -> object:
            # Fail only the recording of the merge; let everything else run.
            if isinstance(args, list) and "commit-tree" in args:
                raise _real_subprocess.CalledProcessError(
                    128, args, "", "fatal: the store refused the revision"
                )
            return real_run(args, **kwargs)  # type: ignore[call-overload]

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        head_before = subprocess.run(
            ["git", "-C", str(work), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        # DEBUG since #1287: the per-cycle detail line moved down there;
        # the once-per-outage line comes from the sync-health tracker.
        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp.git"):
            monkeypatch.setattr(_real_subprocess, "run", _patched_run)
            did_advance = strategy.sync_once(work)
            monkeypatch.undo()
        head_after = subprocess.run(
            ["git", "-C", str(work), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        # Commit failed → sync_once reports no advance to the caller.
        assert did_advance is False
        # The detail line still names what happened, for whoever is diagnosing.
        assert any(
            "git_integration_failed" in r.message
            and "the store refused the revision" in r.getMessage()
            for r in caplog.records
        )
        # Operator visibility is the tracker's once-per-outage line (#1287).
        assert any(
            "git_remote_unsynced" in r.message and r.levelno == logging.ERROR
            for r in caplog.records
        )
        # Nothing is moved before the merge revision exists.
        assert head_after == head_before
        assert (work / "README.md").read_text() == "# Local diverge\n"
        assert not list(work.glob("*.conflict-mcp-*"))


class TestRebaseInProgress:
    """A rebase another process left unfinished in the served clone."""

    def test_real_interrupted_rebase_refuses_until_aborted(
        self,
        git_repo_pair: GitRepoPair,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A halted rebase is refused and manual abort restores local work."""
        from tests.fixtures.git import _git_clone, _git_commit, _git_head, _run_git

        local = git_repo_pair.local_path
        other = _git_clone(git_repo_pair, tmp_path)
        local_head = _git_commit(local, "README.md", "local\n", "local")
        _git_commit(other, "README.md", "remote\n", "remote")
        _run_git(other, "push")
        _run_git(local, "fetch")
        halted = subprocess.run(
            ["git", "-C", str(local), "rebase", "origin/main"], capture_output=True
        )
        assert halted.returncode != 0
        strategy = GitWriteStrategy(GitWriteSettings(enable_push=False, git_lfs=False))
        try:
            assert (local / ".git" / "rebase-merge").is_dir()
            halted_head = _git_head(local)
            unmerged = _run_git(local, "ls-files", "-u")
            assert unmerged
            with caplog.at_level(logging.WARNING, logger="markdown_vault_mcp.git"):
                assert strategy.sync_once(local) is False
            assert "git_worktree_dirty" in caplog.text
            assert "recovery=manual" in caplog.text
            assert (local / ".git" / "rebase-merge").is_dir()
            assert _git_head(local) == halted_head
            assert _run_git(local, "ls-files", "-u") == unmerged
            _run_git(local, "rebase", "--abort")
            assert not (local / ".git" / "rebase-merge").exists()
            assert _git_head(local) == local_head
            assert (local / "README.md").read_text() == "local\n"
        finally:
            strategy.close()
            subprocess.run(
                ["git", "-C", str(local), "rebase", "--abort"], capture_output=True
            )


class TestGitPullLoop:
    def test_start_runs_tick_with_pause_and_on_pull(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """start() runs a tick, using pause_writes and calling on_pull."""
        import contextlib
        import time
        from types import SimpleNamespace

        calls: list[str] = []

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))

        # Pretend tmp_path is a git repo with an upstream so start() launches the loop.
        monkeypatch.setattr(strategy, "_ensure_git_root", lambda _p: tmp_path)
        monkeypatch.setattr(
            "markdown_vault_mcp.git.subprocess.run",
            lambda *_args, **_kwargs: SimpleNamespace(
                returncode=0, stdout="", stderr=""
            ),
        )

        timer_flags: list[object] = []

        def fake_sync_once(repo_path: Path, **kwargs: object) -> bool:  # noqa: ARG001
            calls.append("sync")
            timer_flags.append(kwargs.get("timer_driven"))
            return True

        monkeypatch.setattr(strategy, "sync_once", fake_sync_once)

        pause_calls: list[str] = []

        @contextlib.contextmanager
        def pause() -> None:
            pause_calls.append("pause")
            yield

        on_pull_calls: list[str] = []

        def on_pull() -> None:
            on_pull_calls.append("pull")

        strategy.set_write_quiescer(pause_writes=pause, drain_writes=lambda: True)
        strategy.start(
            repo_path=tmp_path,
            pull_interval_s=3600,
            on_pull=on_pull,
        )
        time.sleep(0.05)
        strategy.stop()

        assert calls
        assert pause_calls
        assert on_pull_calls
        # The loop's tick declares itself timer-driven, which is what keeps
        # its per-cycle lines at DEBUG (#1362).
        assert timer_flags
        assert all(flag is True for flag in timer_flags)

    def test_start_runs_tick_without_pause(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """start() runs a tick when pause_writes is None."""
        import time
        from types import SimpleNamespace

        calls: list[str] = []

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))

        monkeypatch.setattr(strategy, "_ensure_git_root", lambda _p: tmp_path)
        monkeypatch.setattr(
            "markdown_vault_mcp.git.subprocess.run",
            lambda *_args, **_kwargs: SimpleNamespace(
                returncode=0, stdout="", stderr=""
            ),
        )

        def fake_sync_once(repo_path: Path, **_: object) -> bool:  # noqa: ARG001
            calls.append("sync")
            return True

        monkeypatch.setattr(strategy, "sync_once", fake_sync_once)

        on_pull_calls: list[str] = []

        def on_pull() -> None:
            on_pull_calls.append("pull")

        strategy.start(
            repo_path=tmp_path,
            pull_interval_s=3600,
            on_pull=on_pull,
        )
        time.sleep(0.05)
        strategy.stop()

        assert calls
        assert on_pull_calls

    def test_tick_exceptions_do_not_kill_thread(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Exceptions inside a pull tick are logged and the loop continues."""
        import contextlib
        import time
        from types import SimpleNamespace

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))

        # Pretend tmp_path is a git repo with an upstream so start() launches the loop.
        monkeypatch.setattr(strategy, "_ensure_git_root", lambda _p: tmp_path)
        monkeypatch.setattr(
            "markdown_vault_mcp.git.subprocess.run",
            lambda *_args, **_kwargs: SimpleNamespace(
                returncode=0, stdout="", stderr=""
            ),
        )

        def boom(_repo_path: Path, **_: object) -> bool:
            raise RuntimeError("boom")

        monkeypatch.setattr(strategy, "sync_once", boom)

        @contextlib.contextmanager
        def pause() -> None:
            yield

        strategy.start(
            repo_path=tmp_path,
            pull_interval_s=3600,
            on_pull=lambda: None,
        )
        time.sleep(0.05)

        assert strategy._pull_thread is not None
        assert strategy._pull_thread.is_alive()

        strategy.stop()

    def test_pull_loop_retries_pending_push(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The pull loop attempts a pending push after each tick (#957)."""
        import time
        from types import SimpleNamespace
        from unittest.mock import patch

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))

        # Mirror the existing TestGitPullLoop setup so start() launches the
        # loop: a fake git root and a subprocess.run stub for the tracking-ref
        # check inside start().
        monkeypatch.setattr(strategy, "_ensure_git_root", lambda _p: tmp_path)
        monkeypatch.setattr(
            "markdown_vault_mcp.git.subprocess.run",
            lambda *_args, **_kwargs: SimpleNamespace(
                returncode=0, stdout="", stderr=""
            ),
        )
        monkeypatch.setattr(strategy, "sync_once", lambda _repo, **_: True)
        strategy._git_root = tmp_path
        # Simulate a deferred push that failed and left the flag set.
        strategy._push_pending = True

        push_calls: list[int] = []
        with patch(
            "markdown_vault_mcp.git.push_scheduler._push",
            side_effect=lambda *_a, **_k: push_calls.append(1),
        ):
            strategy.start(repo_path=tmp_path, pull_interval_s=3600)
            time.sleep(0.05)
            strategy.stop()

        assert push_calls, "pull loop did not retry the pending push"

    def test_pull_loop_retry_of_a_rejected_push_does_not_warn(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A timer-driven retry logs at DEBUG, not once per tick at WARNING (#1330)."""
        import logging
        import subprocess
        import time
        from types import SimpleNamespace
        from unittest.mock import patch

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        monkeypatch.setattr(strategy, "_ensure_git_root", lambda _p: tmp_path)
        monkeypatch.setattr(
            "markdown_vault_mcp.git.subprocess.run",
            lambda *_args, **_kwargs: SimpleNamespace(
                returncode=0, stdout="", stderr=""
            ),
        )
        monkeypatch.setattr(strategy, "sync_once", lambda _repo, **_: True)
        strategy._git_root = tmp_path
        strategy._push_pending = True
        rejected = subprocess.CalledProcessError(
            returncode=1, cmd=["git", "push", "origin"], stderr="pre-receive hook"
        )

        with (
            patch("markdown_vault_mcp.git.push_scheduler._push", side_effect=rejected),
            caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp.git"),
        ):
            strategy.start(repo_path=tmp_path, pull_interval_s=3600)
            time.sleep(0.05)
            strategy.stop()

        attempts = [r for r in caplog.records if "git_push_failed" in r.message]
        assert attempts, "pull loop did not retry the pending push"
        assert {r.levelno for r in attempts} == {logging.DEBUG}

    def test_pull_loop_retries_after_non_ff_rebase(
        self,
        git_repo_pair: GitRepoPair,
        tmp_path: Path,
    ) -> None:
        """A non-ff push failure is retried after the pull tick rebases (#957)."""
        import time

        from tests.fixtures.git import _run_git

        remote = git_repo_pair.remote_path
        local = git_repo_pair.local_path

        # A second clone of the same bare remote -- the "other client" that
        # advances the remote and makes the strategy's local non-fast-forward.
        other = tmp_path / "other"
        _run_git(tmp_path, "clone", str(remote), str(other))
        _run_git(other, "config", "user.email", "other@example.com")
        _run_git(other, "config", "user.name", "Other")
        (other / "other.md").write_text("other\n")
        _run_git(other, "add", "other.md")
        _run_git(other, "commit", "-m", "other commit")
        _run_git(other, "push", "origin", "main")
        # The bare remote now has a commit the strategy's local has not seen.

        # The strategy owns `local`. repo_path=local makes the constructor's
        # validate_startup() populate self._git_root. Make a local commit so
        # there is something to push, set the pending flag (simulating a
        # deferred push that has not fired), then attempt the push -- it must
        # fail non-ff and leave the flag set (Task 1's invariant).
        strategy = GitWriteStrategy(
            GitWriteSettings(token=None, push_delay_s=0), repo_path=local
        )
        (local / "local.md").write_text("local\n")
        _run_git(local, "add", "local.md")
        _run_git(local, "commit", "-m", "local commit")
        strategy._push_pending = True
        strategy._push_scheduler.do_push_safe()
        assert strategy._push_pending is True

        # Start the pull loop with a long interval so exactly one tick fires.
        # The tick fetches (sees the other client's commit), the ff-only merge
        # diverges, the rebase replays the local commit on top, then the retry
        # push succeeds and clears the flag. Poll until the flag clears.
        strategy.start(repo_path=local, pull_interval_s=3600)
        try:
            deadline = time.time() + 5.0
            while strategy._push_pending and time.time() < deadline:
                time.sleep(0.05)
        finally:
            strategy.stop()

        # The retry push succeeded: the bare remote now carries the local
        # commit, and the pending flag was cleared.
        log = _run_git(remote, "log", "--oneline")
        assert "local commit" in log
        assert strategy._push_pending is False

    def test_pull_loop_skips_push_retry_when_push_disabled(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The pull-loop push retry is skipped when push is disabled (#957).

        A push-disabled deployment keeps no off-site copy by design, so the
        pull loop must not attempt a retry push after a tick even when a push
        is pending. Covers the False branch of the ``_enable_push`` gate.
        """
        import time
        from types import SimpleNamespace

        strategy = GitWriteStrategy(
            GitWriteSettings(token=None, push_delay_s=0, enable_push=False)
        )

        monkeypatch.setattr(strategy, "_ensure_git_root", lambda _p: tmp_path)
        monkeypatch.setattr(
            "markdown_vault_mcp.git.subprocess.run",
            lambda *_args, **_kwargs: SimpleNamespace(
                returncode=0, stdout="", stderr=""
            ),
        )
        monkeypatch.setattr(strategy, "sync_once", lambda _p, **_: True)

        # A pending push exists, and the retry hook is observable.
        strategy._push_pending = True
        safe_calls: list[str] = []
        monkeypatch.setattr(
            strategy._push_scheduler, "do_push_safe", lambda: safe_calls.append("push")
        )

        strategy.start(repo_path=tmp_path, pull_interval_s=3600)
        time.sleep(0.05)
        strategy.stop()

        # The gate skipped the retry: the pending flag is unchanged and the
        # retry hook was never invoked.
        assert safe_calls == []
        assert strategy._push_pending is True


class TestManagedGitMode:
    def test_managed_mode_clones_into_empty_source_dir(
        self, tmp_path: Path, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """Managed mode clones when SOURCE_DIR exists but is empty."""
        _work, bare = git_repo_with_remote

        vault = tmp_path / "vault"
        vault.mkdir()

        strategy = GitWriteStrategy(
            GitWriteSettings(repo_url=str(bare), managed=True, push_delay_s=0),
            repo_path=vault,
        )

        assert (vault / "README.md").exists()
        assert strategy._git_root == vault

    def test_managed_mode_remote_mismatch_raises(
        self, tmp_path: Path, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """Managed mode rejects existing repos with a different origin URL."""

        work, _bare = git_repo_with_remote
        other_bare = tmp_path / "other.git"
        subprocess.run(
            ["git", "init", "--bare", str(other_bare)],
            check=True,
            capture_output=True,
        )

        from markdown_vault_mcp.exceptions import ConfigurationError

        with pytest.raises(ConfigurationError, match="remote mismatch"):
            GitWriteStrategy(
                GitWriteSettings(
                    repo_url=str(other_bare), managed=True, push_delay_s=0
                ),
                repo_path=work,
            )

    def test_managed_mode_non_git_non_empty_dir_raises(self, tmp_path: Path) -> None:
        """Managed mode requires SOURCE_DIR to be empty or an existing git repo."""
        from markdown_vault_mcp.exceptions import ConfigurationError

        vault = tmp_path / "vault"
        vault.mkdir()
        (vault / "notes.md").write_text("# Notes\n")

        with pytest.raises(ConfigurationError, match="empty or a git repository"):
            GitWriteStrategy(
                GitWriteSettings(
                    repo_url="https://github.com/acme/vault.git", managed=True
                ),
                repo_path=vault,
            )

    def test_managed_mode_requires_directory_path(self, tmp_path: Path) -> None:
        """Managed mode rejects SOURCE_DIR that points to an existing file."""
        from markdown_vault_mcp.exceptions import ConfigurationError

        target = tmp_path / "vault"
        target.write_text("not a directory")

        with pytest.raises(ConfigurationError, match="to be a directory"):
            GitWriteStrategy(
                GitWriteSettings(
                    repo_url="https://github.com/acme/vault.git", managed=True
                ),
                repo_path=target,
            )

    def test_managed_mode_rejects_ssh_repo_url_with_token(self, tmp_path: Path) -> None:
        """Managed mode rejects SSH repo URLs when token auth is configured."""
        from markdown_vault_mcp.exceptions import ConfigurationError

        with pytest.raises(ConfigurationError, match="requires HTTPS"):
            GitWriteStrategy(
                GitWriteSettings(
                    repo_url="git@github.com:owner/repo.git",
                    token="ghp_secret",
                    managed=True,
                ),
                repo_path=tmp_path / "vault",
            )

    def test_managed_mode_clone_file_not_found_raises(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Managed clone raises ConfigurationError when git is unavailable."""
        from markdown_vault_mcp.exceptions import ConfigurationError

        vault = tmp_path / "vault"
        vault.mkdir()

        def fake_run(*_args, **_kwargs):  # type: ignore[no-untyped-def]
            raise FileNotFoundError("git not found")

        monkeypatch.setattr("markdown_vault_mcp.git.subprocess.run", fake_run)

        with pytest.raises(ConfigurationError, match="git is not installed"):
            GitWriteStrategy(
                GitWriteSettings(
                    repo_url="https://github.com/acme/vault.git", managed=True
                ),
                repo_path=vault,
            )

    def test_managed_mode_requires_origin_remote(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Managed mode errors when an existing git repo has no origin remote."""

        from types import SimpleNamespace

        from markdown_vault_mcp.exceptions import ConfigurationError

        vault = tmp_path / "vault"
        vault.mkdir()
        subprocess.run(["git", "init", str(vault)], check=True, capture_output=True)

        original_run = subprocess.run

        def fake_run(cmd, **_kwargs):  # type: ignore[no-untyped-def]
            if cmd[:3] == ["git", "-C", str(vault)] and cmd[3:] == [
                "remote",
                "get-url",
                "origin",
            ]:
                return SimpleNamespace(returncode=2, stdout="", stderr="no origin")
            return original_run(cmd, **_kwargs)

        monkeypatch.setattr("markdown_vault_mcp.git.subprocess.run", fake_run)

        with pytest.raises(ConfigurationError, match="requires an 'origin'"):
            GitWriteStrategy(
                GitWriteSettings(
                    repo_url="https://github.com/acme/vault.git", managed=True
                ),
                repo_path=vault,
            )

    def test_local_only_mode_commits_without_push(
        self, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """Local-only mode commits writes and never pushes to origin."""

        work, bare = git_repo_with_remote

        strategy = GitWriteStrategy(
            GitWriteSettings(
                managed=False, enable_pull=False, enable_push=False, push_delay_s=0
            ),
            repo_path=work,
        )
        md_file = work / "local_only.md"
        md_file.write_text("# Local\n")
        strategy(md_file, "# Local\n", "write")
        strategy.flush()

        local_log = subprocess.run(
            ["git", "-C", str(work), "log", "--oneline"],
            capture_output=True,
            text=True,
            check=True,
        )
        remote_log = subprocess.run(
            ["git", "-C", str(bare), "log", "--oneline"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "write: local_only.md" in local_log.stdout
        assert "write: local_only.md" not in remote_log.stdout


class TestCheckRemoteProtocol:
    """Tests for SSH remote validation when token auth is enabled."""

    @staticmethod
    def _make_run(url: str):
        from types import SimpleNamespace

        def fake_run(cmd, **_kwargs):
            if "get-url" in cmd:
                return SimpleNamespace(returncode=0, stdout=url + "\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        return fake_run

    def test_ssh_git_at_raises_with_token(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from markdown_vault_mcp.exceptions import ConfigurationError

        strategy = GitWriteStrategy(GitWriteSettings(token="ghp_secret"))
        strategy._git_root = tmp_path

        monkeypatch.setattr(
            "markdown_vault_mcp.git.subprocess.run",
            self._make_run("git@github.com:owner/repo.git"),
        )

        with pytest.raises(ConfigurationError) as exc_info:
            strategy._bootstrap.check_remote_protocol(tmp_path)

        msg = str(exc_info.value)
        assert "SSH transport" in msg
        assert "remote set-url origin https://github.com/owner/repo.git" in msg

    def test_https_remote_does_not_raise(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        strategy = GitWriteStrategy(GitWriteSettings(token="ghp_secret"))
        strategy._git_root = tmp_path

        monkeypatch.setattr(
            "markdown_vault_mcp.git.subprocess.run",
            self._make_run("https://github.com/owner/repo.git"),
        )

        strategy._bootstrap.check_remote_protocol(tmp_path)

    def test_no_token_does_not_raise_for_ssh_remote(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        strategy = GitWriteStrategy(GitWriteSettings(token=None))
        strategy._git_root = tmp_path

        monkeypatch.setattr(
            "markdown_vault_mcp.git.subprocess.run",
            self._make_run("git@github.com:owner/repo.git"),
        )

        strategy._bootstrap.check_remote_protocol(tmp_path)

    def test_startup_validation_raises_in_constructor(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from markdown_vault_mcp.exceptions import ConfigurationError

        monkeypatch.setattr(
            "markdown_vault_mcp.git._engines._find_git_root",
            lambda _repo_path: tmp_path,
        )
        monkeypatch.setattr(
            "markdown_vault_mcp.git.subprocess.run",
            self._make_run("ssh://git@github.com/owner/repo.git"),
        )

        with pytest.raises(ConfigurationError) as exc_info:
            GitWriteStrategy(GitWriteSettings(token="ghp_secret"), repo_path=tmp_path)

        msg = str(exc_info.value)
        assert "SSH transport" in msg
        assert "https://github.com/owner/repo.git" in msg


class TestGetFileDiff:
    """Tests for GitWriteStrategy.get_file_diff()."""

    def _make_repo_with_commits(self, tmp_path: Path) -> tuple[Path, str]:
        """Create a repo with two commits; return repo path and first commit SHA."""
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(
            ["git", "-C", str(repo), "init"], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "config", "user.email", "test@test.com"],
            capture_output=True,
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(repo), "config", "user.name", "Test"],
            capture_output=True,
            check=True,
        )
        (repo / "note.md").write_text("# Note v1\n")
        subprocess.run(
            ["git", "-C", str(repo), "add", "."], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", "write: note.md"],
            capture_output=True,
            check=True,
        )
        first_sha = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        (repo / "note.md").write_text("# Note v2\n")
        subprocess.run(
            ["git", "-C", str(repo), "add", "."], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", "edit: note.md"],
            capture_output=True,
            check=True,
        )
        return repo, first_sha

    @pytest.mark.small
    def test_parse_log_block_rejects_malformed_blocks(self) -> None:
        """Empty and header-short log blocks are skipped, not parsed."""
        from markdown_vault_mcp.git._cli_engine import _outline

        assert _outline("") is None
        assert _outline("   \n  ") is None
        # Header with fewer than 3 NUL-separated fields is malformed.
        assert _outline("sha\x00ts") is None

    @pytest.mark.medium
    def test_prefix_a_commit_shares_with_a_blob_resolves(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A prefix a commit shares with a blob is a commit, not a refusal (#1608)."""
        # These dates make grow and rename share their first four hex digits (#1995).
        monkeypatch.setenv("GIT_AUTHOR_DATE", "1700085487 +0000")
        monkeypatch.setenv("GIT_COMMITTER_DATE", "1700085487 +0000")
        repo, _ = self._make_repo_with_commits(tmp_path)
        git = ["git", "-C", str(repo)]
        lines = "".join(f"line {i}\n" for i in range(10))
        (repo / "note.md").write_text(lines)
        subprocess.run([*git, "commit", "-qam", "grow"], check=True)
        subprocess.run([*git, "mv", "note.md", "moved.md"], check=True)
        (repo / "moved.md").write_text(lines + "line 10\n")
        subprocess.run([*git, "commit", "-qam", "rename"], check=True)
        # Choose the prefix after all commits exist; only the blob should collide.
        prefix = subprocess.run(
            [*git, "rev-parse", "--short=4", "HEAD^"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        n = 0
        while True:
            body = f"collide {n}\n".encode()
            header = f"blob {len(body)}\0".encode()
            # git's own object id, not a security use.
            blob_id = hashlib.sha1(header + body, usedforsecurity=False).hexdigest()
            if blob_id.startswith(prefix):
                break
            n += 1
        subprocess.run(
            [*git, "hash-object", "-w", "--stdin"],
            input=body,
            capture_output=True,
            check=True,
        )
        diff = GitWriteStrategy().get_file_diff(
            repo, repo / "moved.md", prefix, per_revision=False
        )
        # The rename is paired, not reported as a new file.
        assert isinstance(diff, str)
        assert "a/note.md b/moved.md" in diff
        assert GitWriteStrategy().get_file_diff(
            repo, repo / "moved.md", prefix, per_revision=True
        )

    @pytest.mark.small
    @pytest.mark.parametrize(
        ("records", "current", "expected"),
        [
            (
                "M\0other.md\0R092\0old\tname.md\0new\tname.md\0",
                "new\tname.md",
                "old\tname.md",
            ),
            ("M\0other.md\0A\0added.md\0", "missing.md", None),
            (
                "R092\0other_old.md\0other_new.md\0R100\0old.md\0target.md\0",
                "target.md",
                "old.md",
            ),
            (
                "C092\0copied_src.md\0copied_dst.md\0R100\0old.md\0wanted.md\0",
                "wanted.md",
                "old.md",
            ),
            (
                "C092\0copied_src.md\0copied_dst.md\0R100\0old.md\0wanted.md\0",
                "copied_dst.md",
                None,
            ),
        ],
        ids=[
            "tab-name",
            "no-match",
            "skip-unrelated-rename",
            "skip-copy-then-rename",
            "copy-not-resolved",
        ],
    )
    def test_resolve_path_at_ref_handles_tab_in_filename(
        self,
        absent_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
        records: str,
        current: str,
        expected: str | None,
    ) -> None:
        """Usable NUL records preserve tabs and consume unrelated records fully.

        A copy (``C*``) record has three fields like a rename; the parser must
        skip all three to reach the rename after it.
        """

        def fake_run(
            *_args: object, **_kw: object
        ) -> subprocess.CompletedProcess[bytes]:
            return subprocess.CompletedProcess([], 0, records.encode(), b"")

        monkeypatch.setattr("markdown_vault_mcp.git.subprocess.run", fake_run)
        assert (
            GitWriteStrategy._resolve_path_at_ref(
                absent_dir, "deadbeef", current, env=None
            )
            == expected
        )


class TestGitPackageImportClean:
    """The git package must not import fastmcp (#1160).

    Request identity is resolved at the MCP tool edge into a Principal and
    passed into the strategy; a fastmcp import creeping back into ``git/``
    would re-couple the write path to the request context — the coupling
    whose dispatcher-thread read silently broke the claims (#1218).
    """

    def test_no_git_submodule_imports_fastmcp(self) -> None:
        """No module under markdown_vault_mcp/git/ imports fastmcp."""
        import re
        from pathlib import Path

        import markdown_vault_mcp.git as git_pkg

        pkg_dir = Path(git_pkg.__file__).resolve().parent
        # Match module imports of fastmcp (and submodules), but not a
        # distinct package whose name merely starts with ``fastmcp``.
        pattern = re.compile(r"^\s*(?:from|import)\s+fastmcp(?:\.|\s|$)", re.M)
        offenders = [
            str(f.relative_to(pkg_dir))
            for f in sorted(pkg_dir.glob("*.py"))
            if pattern.search(f.read_text(encoding="utf-8"))
        ]
        assert offenders == []


class TestPrincipalGitIdentity:
    """Principal-based git author attribution in GitWriteStrategy (#1160).

    Claims are resolved at the MCP tool edge into a Principal; the strategy
    consumes its display_name/email as the commit author instead of reading
    the request token itself (which is unreachable on the dispatcher thread,
    #1218).
    """

    def _get_commit_identity(self, repo: Path) -> tuple[str, str]:
        """Return (author_name, author_email) of the most recent commit."""
        name = subprocess.run(
            ["git", "-C", str(repo), "log", "-1", "--format=%aN"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        email = subprocess.run(
            ["git", "-C", str(repo), "log", "-1", "--format=%aE"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        return name, email

    def test_principal_name_used_when_present(self, git_repo: Path) -> None:
        """A principal display_name becomes the commit author name."""
        from markdown_vault_mcp._identity import Principal

        strategy = GitWriteStrategy(
            GitWriteSettings(commit_name="bot", commit_email="bot@example.com")
        )
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")

        principal = Principal(
            subject="user123", display_name="Alice Human", email=None, kind="human"
        )
        strategy(test_file, "# Note\n", "write", principal=principal)

        name, email = self._get_commit_identity(git_repo)
        assert name == "Alice Human"
        assert email == "bot@example.com"

    def test_principal_email_used_when_present(self, git_repo: Path) -> None:
        """A principal email becomes the commit author email."""
        from markdown_vault_mcp._identity import Principal

        strategy = GitWriteStrategy(
            GitWriteSettings(commit_name="bot", commit_email="bot@example.com")
        )
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")

        principal = Principal(
            subject="user123",
            display_name=None,
            email="alice@humans.org",
            kind="human",
        )
        strategy(test_file, "# Note\n", "write", principal=principal)

        name, email = self._get_commit_identity(git_repo)
        assert name == "bot"
        assert email == "alice@humans.org"

    def test_principal_name_and_email_used_when_both_present(
        self, git_repo: Path
    ) -> None:
        """Both author fields come from the principal when both are present."""
        from markdown_vault_mcp._identity import Principal

        strategy = GitWriteStrategy(
            GitWriteSettings(commit_name="bot", commit_email="bot@example.com")
        )
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")

        principal = Principal(
            subject="user123",
            display_name="Alice Human",
            email="alice@humans.org",
            kind="human",
        )
        strategy(test_file, "# Note\n", "write", principal=principal)

        name, email = self._get_commit_identity(git_repo)
        assert name == "Alice Human"
        assert email == "alice@humans.org"

    def test_falls_back_to_configured_when_no_principal(self, git_repo: Path) -> None:
        """Without a principal, the configured static name and email are used."""
        strategy = GitWriteStrategy(
            GitWriteSettings(commit_name="bot", commit_email="bot@example.com")
        )
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")

        strategy(test_file, "# Note\n", "write")

        name, email = self._get_commit_identity(git_repo)
        assert name == "bot"
        assert email == "bot@example.com"

    def test_falls_back_when_principal_fields_are_none(self, git_repo: Path) -> None:
        """A principal with no claim-derived fields falls back to the static identity.

        This is the shape resolve_mcp_principal produces when the token has a
        subject but the configured claims are absent — the pre-#1160
        claim-absent fallback, expressed over the resolved value.
        """
        from markdown_vault_mcp._identity import Principal

        strategy = GitWriteStrategy(
            GitWriteSettings(commit_name="bot", commit_email="bot@example.com")
        )
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")

        principal = Principal(
            subject="user123", display_name=None, email=None, kind="human"
        )
        strategy(test_file, "# Note\n", "write", principal=principal)

        name, email = self._get_commit_identity(git_repo)
        assert name == "bot"
        assert email == "bot@example.com"

    def test_no_claim_config_is_backward_compatible(self, git_repo: Path) -> None:
        """Without claim config, strategy uses static name/email as before."""
        strategy = GitWriteStrategy(
            GitWriteSettings(commit_name="my-bot", commit_email="mybot@example.com")
        )
        test_file = git_repo / "note.md"
        test_file.write_text("# Note\n")
        strategy(test_file, "# Note\n", "write")

        name, email = self._get_commit_identity(git_repo)
        assert name == "my-bot"
        assert email == "mybot@example.com"


class TestGitClaimConfig:
    """Tests for GIT_COMMIT_NAME_CLAIM and GIT_COMMIT_EMAIL_CLAIM config loading."""

    def test_from_env_reads_name_claim(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ProjectConfig.from_env() reads GIT_COMMIT_NAME_CLAIM from the environment."""
        from markdown_vault_mcp.config import ProjectConfig

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GIT_COMMIT_NAME_CLAIM", "name")
        config = ProjectConfig.from_env()
        assert config.git.commit_name_claim == "name"

    def test_from_env_reads_email_claim(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ProjectConfig.from_env() reads GIT_COMMIT_EMAIL_CLAIM from the environment."""
        from markdown_vault_mcp.config import ProjectConfig

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GIT_COMMIT_EMAIL_CLAIM", "email")
        config = ProjectConfig.from_env()
        assert config.git.commit_email_claim == "email"

    def test_from_env_claim_defaults_to_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Claim env vars default to None when not set."""
        from markdown_vault_mcp.config import ProjectConfig

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_GIT_COMMIT_NAME_CLAIM", raising=False)
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_GIT_COMMIT_EMAIL_CLAIM", raising=False)
        config = ProjectConfig.from_env()
        assert config.git.commit_name_claim is None
        assert config.git.commit_email_claim is None

    def test_claim_config_registered_beside_strategy(self, tmp_path: Path) -> None:
        """Assembly builds the strategy and registers keys with the identity layer.

        Claim extraction happens at the MCP tool edge (#1160).
        """
        from markdown_vault_mcp import _identity
        from markdown_vault_mcp.config import ProjectConfig

        config = ProjectConfig(
            source_dir=tmp_path,
            read_only=False,
            git_commit_name_claim="name",
            git_commit_email_claim="email",
        )
        try:
            instances = to_vault_instances(config)
            strategy = instances.on_write
            assert isinstance(strategy, GitWriteStrategy)
            assert _identity._name_claim == "name"
            assert _identity._email_claim == "email"
        finally:
            # Module-level registration; reset so no claim keys leak into
            # other tests' resolve_mcp_principal calls.
            _identity.configure_identity_claims(name_claim=None, email_claim=None)

    def test_claims_registered_by_to_vault_instances(self, tmp_path: Path) -> None:
        """The assembly registers claim keys, not the git-strategy builder.

        The registration moved out of ``_build_git_strategy`` (#1231) so
        configuring identity is not the git builder's job.  Pinned against
        ``to_vault_instances`` directly, since that is now the owner.
        """
        from markdown_vault_mcp import _identity
        from markdown_vault_mcp.config import ProjectConfig
        from markdown_vault_mcp.config_sections._assembly import to_vault_instances

        config = ProjectConfig(
            source_dir=tmp_path,
            read_only=False,
            git_commit_name_claim="name",
            git_commit_email_claim="email",
        )
        try:
            to_vault_instances(config)

            assert _identity._name_claim == "name"
            assert _identity._email_claim == "email"
        finally:
            _identity.configure_identity_claims(name_claim=None, email_claim=None)


class TestServiceSubjectsRegistration:
    def test_service_subjects_registered_by_to_vault_instances(
        self, tmp_path: Path
    ) -> None:
        """The assembly registers the declared service subjects (#1480)."""
        from markdown_vault_mcp import _identity
        from markdown_vault_mcp.config import ProjectConfig
        from markdown_vault_mcp.config_sections._assembly import to_vault_instances

        config = ProjectConfig(source_dir=tmp_path, service_subjects=["4f7e-sa"])
        try:
            to_vault_instances(config)
            assert _identity._service_subjects == frozenset({"4f7e-sa"})
        finally:
            _identity.configure_service_subjects(None)


class TestStageAndCommitAuthorSplit:
    """_stage_and_commit sets --author separately from the committer when provided."""

    def _get_log(self, repo: Path, fmt: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), "log", "-1", f"--format={fmt}"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def test_both_author_fields_differ_from_committer(self, git_repo: Path) -> None:
        """When author_name/email differ, git records separate author and committer."""
        from markdown_vault_mcp.git import _stage_and_commit

        f = git_repo / "note.md"
        f.write_text("# hi\n")
        _stage_and_commit(
            git_repo,
            f,
            "write",
            commit_name="bot",
            commit_email="bot@srv.com",
            author_name="Alice",
            author_email="alice@humans.org",
        )

        assert self._get_log(git_repo, "%aN") == "Alice"
        assert self._get_log(git_repo, "%aE") == "alice@humans.org"
        assert self._get_log(git_repo, "%cN") == "bot"
        assert self._get_log(git_repo, "%cE") == "bot@srv.com"

    def test_only_author_name_differs(self, git_repo: Path) -> None:
        """When only author_name differs, author email falls back to committer email."""
        from markdown_vault_mcp.git import _stage_and_commit

        f = git_repo / "note.md"
        f.write_text("# hi\n")
        _stage_and_commit(
            git_repo,
            f,
            "write",
            commit_name="bot",
            commit_email="bot@srv.com",
            author_name="Alice",
            author_email=None,
        )

        assert self._get_log(git_repo, "%aN") == "Alice"
        assert self._get_log(git_repo, "%aE") == "bot@srv.com"  # email unchanged
        assert self._get_log(git_repo, "%cN") == "bot"

    def test_only_author_email_differs(self, git_repo: Path) -> None:
        """When only author_email differs, author name falls back to committer name."""
        from markdown_vault_mcp.git import _stage_and_commit

        f = git_repo / "note.md"
        f.write_text("# hi\n")
        _stage_and_commit(
            git_repo,
            f,
            "write",
            commit_name="bot",
            commit_email="bot@srv.com",
            author_name=None,
            author_email="alice@humans.org",
        )

        assert self._get_log(git_repo, "%aN") == "bot"  # name unchanged
        assert self._get_log(git_repo, "%aE") == "alice@humans.org"
        assert self._get_log(git_repo, "%cE") == "bot@srv.com"

    def test_no_author_fields_author_equals_committer(self, git_repo: Path) -> None:
        """Without author_name/email, author and committer are identical (backward compat)."""
        from markdown_vault_mcp.git import _stage_and_commit

        f = git_repo / "note.md"
        f.write_text("# hi\n")
        _stage_and_commit(
            git_repo,
            f,
            "write",
            commit_name="bot",
            commit_email="bot@srv.com",
        )

        assert self._get_log(git_repo, "%aN") == self._get_log(git_repo, "%cN")
        assert self._get_log(git_repo, "%aE") == self._get_log(git_repo, "%cE")

    def test_author_same_as_committer_no_author_flag(self, git_repo: Path) -> None:
        """When author_name/email match committer, no --author flag: author == committer."""
        from markdown_vault_mcp.git import _stage_and_commit

        f = git_repo / "note.md"
        f.write_text("# hi\n")
        _stage_and_commit(
            git_repo,
            f,
            "write",
            commit_name="bot",
            commit_email="bot@srv.com",
            author_name="bot",
            author_email="bot@srv.com",
        )

        assert self._get_log(git_repo, "%aN") == "bot"
        assert self._get_log(git_repo, "%cN") == "bot"
        assert self._get_log(git_repo, "%aE") == self._get_log(git_repo, "%cE")

    def test_newline_in_author_name_is_stripped(self, git_repo: Path) -> None:
        """Newlines in author_name are stripped to prevent commit-object header injection."""
        from markdown_vault_mcp.git import _stage_and_commit

        f = git_repo / "note.md"
        f.write_text("# hi\n")
        _stage_and_commit(
            git_repo,
            f,
            "write",
            commit_name="bot",
            commit_email="bot@srv.com",
            author_name="Alice\ngpgsig: injected",
            author_email="alice@humans.org",
        )

        author_name = self._get_log(git_repo, "%aN")
        # The newline is stripped, preventing header injection; the remaining
        # text is stored as part of the author name (harmless).
        assert "\n" not in author_name
        assert "Alice" in author_name

    def test_angle_brackets_in_author_name_are_stripped(self, git_repo: Path) -> None:
        """Angle brackets in author_name are stripped so the Name <email> format is not broken."""
        from markdown_vault_mcp.git import _stage_and_commit

        f = git_repo / "note.md"
        f.write_text("# hi\n")
        _stage_and_commit(
            git_repo,
            f,
            "write",
            commit_name="bot",
            commit_email="bot@srv.com",
            author_name="Alice <injected@evil.com>",
            author_email="alice@humans.org",
        )

        author_name = self._get_log(git_repo, "%aN")
        assert "<" not in author_name
        assert ">" not in author_name
        assert "Alice" in author_name

    def test_commit_name_with_angle_brackets_no_spurious_author(
        self, git_repo: Path
    ) -> None:
        """commit_name containing angle brackets does not trigger spurious --author."""
        from markdown_vault_mcp.git import _stage_and_commit

        f = git_repo / "note.md"
        f.write_text("# hi\n")
        # commit_name has angle brackets — same content as what _sanitize would produce
        # when no author override is configured.  No --author flag should be added.
        _stage_and_commit(
            git_repo,
            f,
            "write",
            commit_name="Vault Bot <bot@srv>",
            commit_email="bot@srv.com",
        )

        # author == committer (no --author flag spuriously added)
        assert self._get_log(git_repo, "%aN") == self._get_log(git_repo, "%cN")
        assert self._get_log(git_repo, "%aE") == self._get_log(git_repo, "%cE")

    def test_sanitized_claim_matching_committer_not_added_as_author(
        self, git_repo: Path
    ) -> None:
        """OIDC claim that sanitizes to the committer value is not added as --author."""
        from markdown_vault_mcp.git import _stage_and_commit

        f = git_repo / "note.md"
        f.write_text("# hi\n")
        # claim "bot\n" sanitizes to "bot" == commit_name — no attribution split expected
        _stage_and_commit(
            git_repo,
            f,
            "write",
            commit_name="bot",
            commit_email="bot@srv.com",
            author_name="bot\n",
            author_email="bot@srv.com",
        )

        assert self._get_log(git_repo, "%aN") == self._get_log(git_repo, "%cN")
        assert self._get_log(git_repo, "%aE") == self._get_log(git_repo, "%cE")


class TestOidcClaimAuthorCommitterSplit:
    """GitWriteStrategy uses the principal for author only; committer stays static."""

    def _get_identity(self, repo: Path) -> tuple[str, str, str, str]:
        """Return (author_name, author_email, committer_name, committer_email)."""

        def _log(fmt: str) -> str:
            return subprocess.run(
                ["git", "-C", str(repo), "log", "-1", f"--format={fmt}"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()

        return _log("%aN"), _log("%aE"), _log("%cN"), _log("%cE")

    def test_principal_sets_author_committer_stays_static(self, git_repo: Path) -> None:
        """With a claim-carrying principal, author = principal, committer = static."""
        from markdown_vault_mcp._identity import Principal

        strategy = GitWriteStrategy(
            GitWriteSettings(
                enable_push=False, commit_name="bot", commit_email="bot@srv.com"
            )
        )
        f = git_repo / "note.md"
        f.write_text("# hi\n")

        principal = Principal(
            subject="user123",
            display_name="Alice Human",
            email="alice@humans.org",
            kind="human",
        )
        strategy(f, "# hi\n", "write", principal=principal)

        a_name, a_email, c_name, c_email = self._get_identity(git_repo)
        assert a_name == "Alice Human"
        assert a_email == "alice@humans.org"
        assert c_name == "bot"
        assert c_email == "bot@srv.com"

    def test_no_principal_author_equals_committer(self, git_repo: Path) -> None:
        """Without a principal, author and committer are both the static identity."""
        strategy = GitWriteStrategy(
            GitWriteSettings(
                enable_push=False, commit_name="bot", commit_email="bot@srv.com"
            )
        )
        f = git_repo / "note.md"
        f.write_text("# hi\n")
        strategy(f, "# hi\n", "write")

        a_name, a_email, c_name, c_email = self._get_identity(git_repo)
        assert a_name == c_name == "bot"
        assert a_email == c_email == "bot@srv.com"

    def test_empty_principal_falls_back_author_equals_committer(
        self, git_repo: Path
    ) -> None:
        """A principal with no claim fields falls back to the static identity."""
        from markdown_vault_mcp._identity import Principal

        strategy = GitWriteStrategy(
            GitWriteSettings(
                enable_push=False, commit_name="bot", commit_email="bot@srv.com"
            )
        )
        f = git_repo / "note.md"
        f.write_text("# hi\n")

        principal = Principal(subject=None, display_name=None, email=None, kind="local")
        strategy(f, "# hi\n", "write", principal=principal)

        a_name, a_email, c_name, c_email = self._get_identity(git_repo)
        assert a_name == c_name == "bot"
        assert a_email == c_email == "bot@srv.com"

    def test_only_name_present_committer_email_unchanged(self, git_repo: Path) -> None:
        """Name-only principal: author name = principal, email = static for both."""
        from markdown_vault_mcp._identity import Principal

        strategy = GitWriteStrategy(
            GitWriteSettings(
                enable_push=False, commit_name="bot", commit_email="bot@srv.com"
            )
        )
        f = git_repo / "note.md"
        f.write_text("# hi\n")

        principal = Principal(
            subject="user123", display_name="Alice Human", email=None, kind="human"
        )
        strategy(f, "# hi\n", "write", principal=principal)

        a_name, a_email, c_name, c_email = self._get_identity(git_repo)
        assert a_name == "Alice Human"
        assert a_email == "bot@srv.com"
        assert c_name == "bot"
        assert c_email == "bot@srv.com"


class TestPrincipalThroughDispatcher:
    """#1218 regression: claim identity must survive the dispatcher thread.

    The pre-#1160 strategy read the OIDC claims itself, per commit, via
    FastMCP's ``get_access_token()`` — but the strategy runs on the
    write-callback dispatcher's own daemon thread, where no request context
    exists, so that read always returned ``None`` and the configured
    ``GIT_COMMIT_NAME_CLAIM`` / ``GIT_COMMIT_EMAIL_CLAIM`` silently never
    applied on the deployed write path. This test drives a write through a
    REAL ``WriteCallbackDispatcher`` (real worker thread) wired to a real
    ``GitWriteStrategy`` — the seam every prior claims test bypassed by
    calling the strategy synchronously. Against the old code this scenario
    committed with the static author (the token read yields ``None`` on the
    worker); with identity captured at ``fire()`` time it commits with the
    claim-derived author while the committer stays static.
    """

    def test_bound_principal_survives_dispatcher_thread(self, git_repo: Path) -> None:
        """Author = claim-derived principal, committer = static, via the worker."""
        from markdown_vault_mcp._identity import Principal, bound_principal
        from markdown_vault_mcp.write_callback import WriteCallbackDispatcher

        strategy = GitWriteStrategy(
            GitWriteSettings(commit_name="bot", commit_email="bot@srv.com")
        )
        dispatcher = WriteCallbackDispatcher(strategy)
        f = git_repo / "note.md"
        f.write_text("# hi\n")

        principal = Principal(
            subject="user123",
            display_name="Alice Human",
            email="alice@humans.org",
            kind="human",
        )
        # fire() runs on the (simulated) request-side thread where the
        # contextvar is bound; the commit runs on the dispatcher worker.
        with bound_principal(principal):
            dispatcher.fire(f, "# hi\n", "write")
        assert dispatcher.drain(timeout=10.0)
        dispatcher.close()
        strategy.close()

        def _log(fmt: str) -> str:
            return subprocess.run(
                ["git", "-C", str(git_repo), "log", "-1", f"--format={fmt}"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()

        assert _log("%aN") == "Alice Human"
        assert _log("%aE") == "alice@humans.org"
        assert _log("%cN") == "bot"
        assert _log("%cE") == "bot@srv.com"


class TestWriteQuiescer:
    def test_quiesce_writes_pauses_then_drains_then_yields(self) -> None:
        """_quiesce_writes enters pause_writes, calls drain, then yields — in order (#571)."""
        import contextlib

        events: list[str] = []

        @contextlib.contextmanager
        def fake_pause():
            events.append("pause-enter")
            try:
                yield
            finally:
                events.append("pause-exit")

        def fake_drain() -> bool:
            events.append("drain")
            return True

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        strategy.set_write_quiescer(pause_writes=fake_pause, drain_writes=fake_drain)
        with strategy._quiesce_writes():
            events.append("body")
        assert events == ["pause-enter", "drain", "body", "pause-exit"]

    def test_quiesce_writes_noop_when_unset(self) -> None:
        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        ran: list[str] = []
        with strategy._quiesce_writes():
            ran.append("body")
        assert ran == ["body"]  # no pause/drain wired -> just runs

    def test_quiesce_writes_skip_bypasses_pause_and_drain(self) -> None:
        import contextlib

        events: list[str] = []

        @contextlib.contextmanager
        def fake_pause():
            events.append("pause")
            yield

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        strategy.set_write_quiescer(
            pause_writes=fake_pause, drain_writes=lambda: events.append("drain") or True
        )
        with strategy._quiesce_writes(skip=True):
            events.append("body")
        assert events == ["body"]  # skip -> no pause, no drain

    def test_quiesce_writes_warns_and_proceeds_when_drain_incomplete(
        self, caplog
    ) -> None:
        """If drain_writes() returns False (queue didn't fully drain), the merge
        still proceeds, with a WARNING (#571 — never block the pull)."""
        import contextlib
        import logging

        @contextlib.contextmanager
        def fake_pause():
            yield

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        strategy.set_write_quiescer(pause_writes=fake_pause, drain_writes=lambda: False)
        ran: list[str] = []
        with caplog.at_level(logging.WARNING), strategy._quiesce_writes():
            ran.append("body")
        assert ran == ["body"]  # proceeded despite incomplete drain
        assert any(
            "git_write_queue_drain_incomplete" in r.getMessage() for r in caplog.records
        ), [r.getMessage() for r in caplog.records]


class TestDrainBeforePull:
    """#571: a write that lands on disk just before a pull is drained (committed)
    by the quiescer so the merge runs on a clean tree — no dirty-tree abort, no
    spurious conflict-sibling churn."""

    @staticmethod
    def _advance_upstream(bare: Path, work: Path, rel: str, content: str) -> None:
        """Make the bare remote one commit ahead on *rel*, leaving *work* behind."""
        import subprocess
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                ["git", "clone", str(bare), tmp], check=True, capture_output=True
            )
            (Path(tmp) / rel).write_text(content)
            subprocess.run(
                ["git", "-C", tmp, "add", "-A"], check=True, capture_output=True
            )
            subprocess.run(
                [
                    "git",
                    "-C",
                    tmp,
                    "-c",
                    "user.email=up@e",
                    "-c",
                    "user.name=up",
                    "commit",
                    "-m",
                    f"upstream: {rel}",
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "-C", tmp, "push", "origin", "HEAD"],
                check=True,
                capture_output=True,
            )
        subprocess.run(
            ["git", "-C", str(work), "fetch", "origin"], check=True, capture_output=True
        )

    @staticmethod
    def _commit_dirty(work: Path) -> bool:
        """Stand-in for the dispatcher worker: commit whatever is on disk in *work*.
        Returns True so the quiescer treats the drain as complete."""
        import subprocess

        subprocess.run(
            ["git", "-C", str(work), "add", "-A"], check=True, capture_output=True
        )
        subprocess.run(
            ["git", "-C", str(work), "commit", "-m", "write: deferred"],
            check=True,
            capture_output=True,
        )
        return True

    def test_force_pull_quiesces_dirty_write_upstream_untouched(
        self, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """Write lands uncommitted; upstream advanced a DIFFERENT file. The drain
        commits the local write first, so the pull applies cleanly, the write
        survives, and no conflict sibling is produced."""
        import contextlib

        work, bare = git_repo_with_remote
        self._advance_upstream(bare, work, "upstream.md", "# upstream\n")
        (work / "local.md").write_text("# local mcp write\n")  # dirty (uncommitted)

        strategy = GitWriteStrategy(
            GitWriteSettings(token=None, enable_push=False, push_delay_s=0),
            repo_path=work,
        )
        strategy.set_write_quiescer(
            pause_writes=contextlib.nullcontext,
            drain_writes=lambda: self._commit_dirty(work),
        )
        try:
            result = strategy.force_pull()
            assert result.applied is True
            assert result.outcome != "not_combined"
            assert (work / "local.md").read_text() == "# local mcp write\n"
            assert not list(work.glob("*.conflict-mcp-*.md"))
        finally:
            strategy.close()

    def test_force_pull_quiesces_dirty_write_upstream_touched_same_file(
        self, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """Same race but upstream touched the SAME file. Pre-fix this aborted the
        pull on the dirty tree (conflict_resolution_failed). With drain-before-pull
        the write is committed first, so the divergence is handled by rebase + the
        Syncthing-style sibling machinery (#232): HEAD advances and the MCP write
        is preserved as a .conflict-mcp sibling."""
        import contextlib

        work, bare = git_repo_with_remote
        self._advance_upstream(bare, work, "local.md", "# upstream version\n")
        (work / "local.md").write_text("# local mcp write\n")  # dirty (uncommitted)

        strategy = GitWriteStrategy(
            GitWriteSettings(token=None, enable_push=False, push_delay_s=0),
            repo_path=work,
        )
        strategy.set_write_quiescer(
            pause_writes=contextlib.nullcontext,
            drain_writes=lambda: self._commit_dirty(work),
        )
        try:
            result = strategy.force_pull()
            # NOT a dirty-tree abort (the pre-fix failure mode).
            assert result.outcome != "not_combined"
            assert result.applied is True
            # The MCP write is preserved as a conflict sibling.
            siblings = list(work.glob("local.conflict-mcp-*.md"))
            assert siblings, "MCP write was not preserved as a conflict sibling"
            assert any("# local mcp write" in s.read_text() for s in siblings)
        finally:
            strategy.close()

    def test_force_pull_drains_real_dispatcher_via_strategy_no_deadlock(
        self, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """End-to-end lock-order guard: the real WriteCallbackDispatcher worker
        commits via the strategy (taking _lock) while force_pull drains BEFORE
        acquiring _lock for the merge — so the worker commits freely during the
        drain. force_pull completes (no deadlock) and the queued write lands."""
        import contextlib
        import subprocess

        from markdown_vault_mcp.write_callback import WriteCallbackDispatcher

        work, bare = git_repo_with_remote
        self._advance_upstream(bare, work, "upstream.md", "# upstream\n")

        strategy = GitWriteStrategy(
            GitWriteSettings(token=None, enable_push=False, push_delay_s=0),
            repo_path=work,
        )
        # The dispatcher's callback IS the strategy: the worker thread commits via
        # strategy.__call__ -> _stage_and_commit, which takes strategy._lock.
        dispatcher = WriteCallbackDispatcher(strategy)
        (work / "local.md").write_text("# local mcp write\n")
        dispatcher.fire(work / "local.md", "# local mcp write\n", "write")
        strategy.set_write_quiescer(
            pause_writes=contextlib.nullcontext,
            drain_writes=lambda: dispatcher.drain(timeout=10.0),
        )
        try:
            result = strategy.force_pull()  # drains (worker commits) THEN merges
            assert result.applied is True
            assert (work / "local.md").exists()
            log = subprocess.run(
                ["git", "-C", str(work), "log", "--oneline"],
                capture_output=True,
                text=True,
                check=True,
            )
            assert "write: local.md" in log.stdout
        finally:
            dispatcher.close()
            strategy.close()

    def test_sync_once_quiesces_dirty_write_upstream_touched_same_file(
        self, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """The PERIODIC pull path (sync_once) also quiesces (#571): a dirty write
        racing the periodic sync is committed first, so the same-file divergence
        rebases with a .conflict-mcp sibling instead of aborting on the dirty tree
        (pre-fix: sync_once would return False with HEAD unchanged)."""
        import contextlib

        work, bare = git_repo_with_remote
        self._advance_upstream(bare, work, "local.md", "# upstream version\n")
        (work / "local.md").write_text("# local mcp write\n")  # dirty (uncommitted)

        strategy = GitWriteStrategy(
            GitWriteSettings(token=None, enable_push=False, push_delay_s=0),
            repo_path=work,
        )
        strategy.set_write_quiescer(
            pause_writes=contextlib.nullcontext,
            drain_writes=lambda: self._commit_dirty(work),
        )
        try:
            advanced = strategy.sync_once(work)
            assert advanced is True  # HEAD moved (rebased) — not a dirty-tree abort
            siblings = list(work.glob("local.conflict-mcp-*.md"))
            assert siblings, "MCP write was not preserved as a conflict sibling"
            assert any("# local mcp write" in s.read_text() for s in siblings)
        finally:
            strategy.close()

    def test_force_pull_dry_run_skips_quiesce(
        self, git_repo_with_remote: tuple[Path, Path]
    ) -> None:
        """A dry-run pull inspects only and must NOT pause writes or drain (#571);
        otherwise a read-only `is there anything new?` probe would needlessly
        block writers."""
        import contextlib

        work, _bare = git_repo_with_remote
        calls = {"pause": 0, "drain": 0}

        @contextlib.contextmanager
        def counting_pause():
            calls["pause"] += 1
            yield

        def counting_drain() -> bool:
            calls["drain"] += 1
            return True

        strategy = GitWriteStrategy(
            GitWriteSettings(token=None, enable_push=False, push_delay_s=0),
            repo_path=work,
        )
        strategy.set_write_quiescer(
            pause_writes=counting_pause, drain_writes=counting_drain
        )
        try:
            strategy.force_pull(dry_run=True)
            assert calls == {"pause": 0, "drain": 0}
        finally:
            strategy.close()


# ---------------------------------------------------------------------------
# scoped rename staging (#894)
# ---------------------------------------------------------------------------


def _commit_files(repo: Path, ref: str = "HEAD") -> set[str]:
    """Return the repo-relative paths touched by *ref*."""
    import subprocess

    out = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "show",
            "--name-only",
            "--no-renames",
            "--format=",
            ref,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return {line for line in out.stdout.splitlines() if line.strip()}


def _worktree_status(repo: Path) -> set[str]:
    """Return ``git status --porcelain`` lines for *repo*."""
    import subprocess

    out = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    )
    return {line for line in out.stdout.splitlines() if line.strip()}


class TestRenameStagingIsScoped:
    """A rename auto-commit contains only the two paths it renamed (#894)."""

    @staticmethod
    def _seed(repo: Path) -> None:
        """Commit a note and an unrelated bystander file."""
        import subprocess

        (repo / "note.md").write_text("# Note\n", encoding="utf-8")
        (repo / "bystander.md").write_text("# Bystander\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(repo), "add", "."], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", "seed"],
            capture_output=True,
            check=True,
        )

    def test_unrelated_dirty_file_stays_out_of_the_rename_commit(
        self, git_repo: Path
    ) -> None:
        """The reported failure: a concurrent edit must not be swept in.

        A vault edited outside the server (Obsidian writing straight to disk)
        leaves tracked modifications the server never touched. Before #894 the
        rename path staged them with a pathspec-less ``git add -u``, pushing
        content the user had not chosen to commit.
        """
        from markdown_vault_mcp.git import _stage_and_commit

        self._seed(git_repo)

        # A concurrent, unrelated edit the server never saw.
        (git_repo / "bystander.md").write_text("# Edited elsewhere\n", encoding="utf-8")

        old_abs = git_repo / "note.md"
        new_abs = git_repo / "renamed.md"
        old_abs.rename(new_abs)

        _stage_and_commit(git_repo, new_abs, "rename", old_path=old_abs)

        assert _commit_files(git_repo) == {"note.md", "renamed.md"}
        # The bystander's edit is still uncommitted, exactly as the user left it.
        assert _worktree_status(git_repo) == {" M bystander.md"}

    def test_never_committed_old_path_still_records_the_move(
        self, git_repo: Path
    ) -> None:
        """``add -A`` covers an old path git never tracked.

        ``git add -u`` recorded no deletion for a file written straight into
        the vault by another tool, so the commit only added the new path.
        """
        from markdown_vault_mcp.git import _stage_and_commit

        self._seed(git_repo)

        old_abs = git_repo / "untracked.md"
        old_abs.write_text("# Never committed\n", encoding="utf-8")
        new_abs = git_repo / "now-tracked.md"
        old_abs.rename(new_abs)

        _stage_and_commit(git_repo, new_abs, "rename", old_path=old_abs)

        # Nothing to delete (the old path was never tracked), so the commit
        # carries the new path — and the working tree is clean afterwards.
        assert _commit_files(git_repo) == {"now-tracked.md"}
        assert _worktree_status(git_repo) == set()

    def test_rename_into_a_subfolder_is_scoped(self, git_repo: Path) -> None:
        """Scoping holds when the destination is a new directory."""
        from markdown_vault_mcp.git import _stage_and_commit

        self._seed(git_repo)
        (git_repo / "bystander.md").write_text("# Dirty\n", encoding="utf-8")

        old_abs = git_repo / "note.md"
        new_abs = git_repo / "archive" / "note.md"
        new_abs.parent.mkdir()
        old_abs.rename(new_abs)

        _stage_and_commit(git_repo, new_abs, "rename", old_path=old_abs)

        assert _commit_files(git_repo) == {"note.md", "archive/note.md"}
        assert _worktree_status(git_repo) == {" M bystander.md"}

    def test_strategy_forwards_old_path(self, git_repo: Path) -> None:
        """GitWriteStrategy threads ``old_path`` into the staging helper."""
        from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy

        self._seed(git_repo)
        (git_repo / "bystander.md").write_text("# Dirty\n", encoding="utf-8")

        old_abs = git_repo / "note.md"
        new_abs = git_repo / "renamed.md"
        old_abs.rename(new_abs)

        strategy = GitWriteStrategy(
            GitWriteSettings(
                token=None,
                repo_url=None,
                managed=False,
                enable_pull=False,
                enable_push=False,
            ),
            repo_path=git_repo,
        )
        try:
            strategy(new_abs, "", "rename", old_path=old_abs)
        finally:
            strategy.close()

        assert _commit_files(git_repo) == {"note.md", "renamed.md"}
        assert _worktree_status(git_repo) == {" M bystander.md"}

    def test_strategy_advertises_the_opt_in(self) -> None:
        """The dispatcher's capability probe finds the strategy's opt-in."""
        from markdown_vault_mcp.git.strategy import GitWriteStrategy
        from markdown_vault_mcp.types import ACCEPTS_OLD_PATH_ATTR

        assert getattr(GitWriteStrategy, ACCEPTS_OLD_PATH_ATTR) is True


class TestRenameCommitEndToEnd:
    """The scoped staging survives the full Vault → dispatcher → git path."""

    @staticmethod
    def _vault_repo(tmp_path: Path) -> Path:
        """A git repo holding two committed notes."""
        import subprocess

        vault = tmp_path / "vault"
        vault.mkdir()
        for cmd in (
            ["git", "-C", str(vault), "init"],
            ["git", "-C", str(vault), "config", "user.email", "t@t.com"],
            ["git", "-C", str(vault), "config", "user.name", "T"],
        ):
            subprocess.run(cmd, capture_output=True, check=True)
        (vault / "note.md").write_text("# Note\n", encoding="utf-8")
        (vault / "bystander.md").write_text("# Bystander\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(vault), "add", "."], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(vault), "commit", "-m", "seed"],
            capture_output=True,
            check=True,
        )
        return vault

    def test_vault_rename_does_not_commit_a_concurrent_edit(
        self, tmp_path: Path
    ) -> None:
        """End-to-end shape of the #894 report.

        An external tool edits one note while the server renames another.
        The rename's auto-commit must carry only the renamed paths, and the
        external edit must still be sitting uncommitted afterwards.
        """
        from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy
        from markdown_vault_mcp.vault import Vault

        vault = self._vault_repo(tmp_path)
        strategy = GitWriteStrategy(
            GitWriteSettings(
                token=None,
                repo_url=None,
                managed=False,
                enable_pull=False,
                enable_push=False,
            ),
            repo_path=vault,
        )
        col = Vault(
            source_dir=vault,
            git_strategy=strategy,
            on_write=strategy,
            settings=VaultSettings(
                read_only=False,
            ),
        )
        try:
            col.index.build_index()
            # The concurrent, server-invisible edit.
            (vault / "bystander.md").write_text("# Edited in Obsidian\n", "utf-8")

            col.writer.rename("note.md", "renamed.md")
            col._write_callback.drain()
        finally:
            col.close()

        assert _commit_files(vault) == {"note.md", "renamed.md"}
        # The external edit is still uncommitted: it was not the server's to
        # commit. The Vault keeps no state in the vault (#1693).
        assert _worktree_status(vault) == {" M bystander.md"}


# ---------------------------------------------------------------------------
# gitignored renames (#1238)
# ---------------------------------------------------------------------------


class TestRenameStagingSkipsIgnoredPaths:
    """A gitignored file's move is a no-op for git, not a failed ``git add``.

    Since #1238 ``move_folder`` reports *every* moved file to the write
    callback, not just the ones on the attachment allowlist. That is what
    lets git learn about a moved ``.bin`` or ``.txt``; it also means the
    vault's own ignored clutter (``.DS_Store``, ``.obsidian/``) now reaches
    the staging helper. ``git add -A`` exits non-zero on an explicitly named
    ignored pathspec, so without filtering each such file would raise
    ``CalledProcessError`` and log a git error on every folder move.
    """

    @staticmethod
    def _seed(repo: Path) -> None:
        """Commit a note plus a ``.gitignore`` excluding ``.DS_Store``."""
        import subprocess

        (repo / ".gitignore").write_text(".DS_Store\ncache/\n", encoding="utf-8")
        (repo / "note.md").write_text("# Note\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(repo), "add", "."], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", "seed"],
            capture_output=True,
            check=True,
        )

    def test_moving_an_ignored_file_does_not_raise(self, git_repo: Path) -> None:
        """Both sides ignored: nothing to stage, and no error."""
        from markdown_vault_mcp.git import _stage_and_commit

        self._seed(git_repo)
        head_before = _head(git_repo)

        old_abs = git_repo / "a" / ".DS_Store"
        new_abs = git_repo / "b" / ".DS_Store"
        old_abs.parent.mkdir()
        new_abs.parent.mkdir()
        new_abs.write_bytes(b"junk")

        _stage_and_commit(git_repo, new_abs, "rename", old_path=old_abs)

        # Nothing was staged, so nothing was committed and the ignored file
        # stays invisible to git rather than being force-added.
        assert _head(git_repo) == head_before
        assert _worktree_status(git_repo) == set()

    def test_ignored_destination_still_records_the_deletion(
        self, git_repo: Path
    ) -> None:
        """An ignored destination drops out without committing bystander work."""
        from unittest.mock import patch

        from markdown_vault_mcp.git import _stage_and_commit
        from tests.fixtures.git import _run_git

        self._seed(git_repo)
        old_abs = git_repo / "note.md"
        new_abs = git_repo / "cache" / "note.md"
        new_abs.parent.mkdir()
        old_abs.rename(new_abs)
        bystander = git_repo / "bystander.md"
        bystander.write_text("staged\n")
        _run_git(git_repo, "add", "--", bystander.name)
        bystander.write_text("unstaged\n")

        with patch(
            "markdown_vault_mcp.git._cli_engine._ignored_paths",
            return_value={str(new_abs)},
        ) as probe:
            _stage_and_commit(git_repo, new_abs, "rename", old_path=old_abs)

        probe.assert_called_once_with(str(git_repo), (old_abs, new_abs))
        assert _commit_files(git_repo) == {"note.md"}
        assert _worktree_status(git_repo) == {"AM bystander.md"}
        assert _run_git(git_repo, "show", ":bystander.md") == "staged\n"
        assert bystander.read_text() == "unstaged\n"
        assert new_abs.exists()

    @staticmethod
    def _commit_legacy(repo: Path) -> Path:
        """Force-commit ``cache/legacy.md``, tracked despite ``cache/`` being ignored.

        The awkward case ``check-ignore --no-index`` exists for: a file
        committed before its directory was excluded stays tracked, yet
        ``git add -A`` still refuses to name it. The default, index-aware
        ``check-ignore`` would call it "not ignored" and let it through.
        """
        import subprocess

        legacy = repo / "cache" / "legacy.md"
        legacy.parent.mkdir()
        legacy.write_text("# Legacy\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(repo), "add", "-f", "--", str(legacy)],
            capture_output=True,
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", "legacy"],
            capture_output=True,
            check=True,
        )
        return legacy

    def test_tracked_file_moved_within_an_ignored_directory_records_the_deletion(
        self, git_repo: Path
    ) -> None:
        """The destination is unstageable, but the departure is still real.

        Dropping the old path because an exclude rule covers it would leave
        git serving content the vault no longer has there. ``git add -u``
        records the deletion: it acts on tracked files only, so the exclude
        rules never apply to it.
        """
        from markdown_vault_mcp.git import _stage_and_commit

        self._seed(git_repo)
        legacy = self._commit_legacy(git_repo)
        head_before = _head(git_repo)

        moved = git_repo / "cache" / "moved.md"
        legacy.rename(moved)

        _stage_and_commit(git_repo, moved, "rename", old_path=legacy)

        assert _head(git_repo) != head_before
        assert _commit_files(git_repo) == {"cache/legacy.md"}
        # The old path is gone from the index; the new one is ignored, so it
        # stays out of the repository rather than being force-added.
        assert "cache/legacy.md" not in _tracked_files(git_repo)
        assert "cache/moved.md" not in _tracked_files(git_repo)

    def test_tracked_file_moved_out_of_an_ignored_directory_stages_both_sides(
        self, git_repo: Path
    ) -> None:
        """Codex P2: the deletion must not be dropped with the ignored old path.

        Filtering the old path out of the ``add -A`` pathspec staged the
        arrival at the new path while silently leaving the departure
        unstaged, so the commit added a file without removing the one it
        replaced.
        """
        from markdown_vault_mcp.git import _stage_and_commit

        self._seed(git_repo)
        legacy = self._commit_legacy(git_repo)

        moved = git_repo / "kept.md"
        legacy.rename(moved)

        _stage_and_commit(git_repo, moved, "rename", old_path=legacy)

        assert _commit_files(git_repo) == {"cache/legacy.md", "kept.md"}
        assert _worktree_status(git_repo) == set()

    def test_a_noop_rename_does_not_commit_unrelated_staged_work(
        self, git_repo: Path
    ) -> None:
        """Codex P1: skipping the ``git add`` must skip the commit too.

        With nothing staged for this operation, ``_stage_and_commit`` used to
        fall through to a repository-wide diff check, see the operator's own
        staged work and commit it under the rename's message — the exact class
        of leak #894 exists to prevent, through a new door. Bailing out is
        still what happens here: there is no pathspec to scope a check to
        when nothing was staged at all.
        """
        import subprocess

        from markdown_vault_mcp.git import _stage_and_commit

        self._seed(git_repo)

        # The operator stages something of their own, deliberately uncommitted.
        (git_repo / "note.md").write_text("# Staged by the operator\n", "utf-8")
        subprocess.run(
            ["git", "-C", str(git_repo), "add", "--", str(git_repo / "note.md")],
            capture_output=True,
            check=True,
        )
        head_before = _head(git_repo)

        old_abs = git_repo / "a" / ".DS_Store"
        new_abs = git_repo / "b" / ".DS_Store"
        old_abs.parent.mkdir()
        new_abs.parent.mkdir()
        new_abs.write_bytes(b"junk")

        _stage_and_commit(git_repo, new_abs, "rename", old_path=old_abs)

        assert _head(git_repo) == head_before
        # Still staged, still theirs to commit when they choose.
        assert _worktree_status(git_repo) == {"M  note.md"}


def _head(repo: Path) -> str:
    """Return the repository's current HEAD sha."""
    import subprocess

    out = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.strip()


class TestMoveFolderCommitsEveryFile:
    """``move_folder`` end-to-end over a real git-backed vault (#1238)."""

    @staticmethod
    def _vault_repo(tmp_path: Path) -> Path:
        """A git repo whose ``src/`` folder holds a note and three artifacts."""
        import subprocess

        vault = tmp_path / "vault"
        vault.mkdir()
        for cmd in (
            ["git", "-C", str(vault), "init"],
            ["git", "-C", str(vault), "config", "user.email", "t@t.com"],
            ["git", "-C", str(vault), "config", "user.name", "T"],
        ):
            subprocess.run(cmd, capture_output=True, check=True)
        (vault / ".gitignore").write_text(".DS_Store\n", encoding="utf-8")
        src = vault / "src"
        src.mkdir()
        (src / "note.md").write_text("# Note\n", encoding="utf-8")
        (src / "photo.png").write_bytes(b"\x89PNG\r\n")
        # Not on the attachment allowlist, so before #1238 it moved without a
        # callback and git was never told.
        (src / "data.bin").write_bytes(b"\x00\x01")
        (src / ".DS_Store").write_bytes(b"junk")
        subprocess.run(
            ["git", "-C", str(vault), "add", "."], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(vault), "commit", "-m", "seed"],
            capture_output=True,
            check=True,
        )
        return vault

    def test_every_moved_file_lands_in_a_commit(self, tmp_path: Path) -> None:
        """After the move, git tracks the files at their new paths only.

        The regression #1238 fixes: a non-allowlisted file was moved on disk
        but never staged, leaving the repository with an unstaged delete and
        an untracked add that no later commit would pick up.
        """
        from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy
        from markdown_vault_mcp.vault import Vault

        vault = self._vault_repo(tmp_path)
        strategy = GitWriteStrategy(
            GitWriteSettings(
                token=None,
                repo_url=None,
                managed=False,
                enable_pull=False,
                enable_push=False,
            ),
            repo_path=vault,
        )
        col = Vault(
            source_dir=vault,
            git_strategy=strategy,
            on_write=strategy,
            settings=VaultSettings(
                read_only=False,
            ),
        )
        try:
            col.index.build_index()
            col.writer.move_folder("src", "dst")
            col._write_callback.drain()
        finally:
            col.close()

        tracked = _tracked_files(vault)
        assert "dst/note.md" in tracked
        assert "dst/photo.png" in tracked
        assert "dst/data.bin" in tracked
        assert not any(name.startswith("src/") for name in tracked)
        # The ignored file moved on disk but stayed out of the repository,
        # and staging it never errored.
        assert (vault / "dst" / ".DS_Store").exists()
        assert ".DS_Store" not in " ".join(tracked)

    def test_the_move_leaves_no_unstaged_remnant(self, tmp_path: Path) -> None:
        """Nothing from the moved folder is left dirty or untracked."""
        from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy
        from markdown_vault_mcp.vault import Vault

        vault = self._vault_repo(tmp_path)
        strategy = GitWriteStrategy(
            GitWriteSettings(
                token=None,
                repo_url=None,
                managed=False,
                enable_pull=False,
                enable_push=False,
            ),
            repo_path=vault,
        )
        col = Vault(
            source_dir=vault,
            git_strategy=strategy,
            on_write=strategy,
            settings=VaultSettings(
                read_only=False,
            ),
        )
        try:
            col.index.build_index()
            col.writer.move_folder("src", "dst")
            col._write_callback.drain()
        finally:
            col.close()

        # Nothing remains: the Vault keeps no state in the vault (#1693).
        assert _worktree_status(vault) == set()


def _tracked_files(repo: Path) -> set[str]:
    """Return every path in the repository index."""
    import subprocess

    out = subprocess.run(
        ["git", "-C", str(repo), "ls-files"],
        capture_output=True,
        text=True,
        check=True,
    )
    return {line for line in out.stdout.splitlines() if line.strip()}


# ---------------------------------------------------------------------------
# scoped commits (#1249, #1273)
# ---------------------------------------------------------------------------


class TestCommitsAreScopedToTheOperation:
    """An auto-commit carries the operation's own paths and nothing else.

    Both halves of the decision used to be repository-wide.
    ``git diff --cached --quiet`` without a pathspec answers "does the index
    differ from HEAD anywhere", which is not the question a commit decision
    asks (#1249); and ``git commit`` without a pathspec commits the whole
    index, so even a write with a diff of its own swept an operator's
    deliberately-uncommitted work into a commit titled after a vault write
    they did not make (#1273).
    """

    @staticmethod
    def _stage_operator_work(repo: Path) -> None:
        """Leave a staged-but-uncommitted change of the operator's own behind."""
        import subprocess

        (repo / "operator.md").write_text("# Theirs\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(repo), "add", "--", str(repo / "operator.md")],
            capture_output=True,
            check=True,
        )

    def test_a_byte_identical_write_leaves_staged_work_alone(
        self, git_repo: Path
    ) -> None:
        """The staging succeeds and records nothing, so there is nothing to commit."""
        from markdown_vault_mcp.git import _stage_and_commit

        self._stage_operator_work(git_repo)
        head_before = _head(git_repo)

        # README.md is already committed with exactly these bytes.
        (git_repo / "README.md").write_text("# Test\n", encoding="utf-8")
        _stage_and_commit(git_repo, git_repo / "README.md", "write")

        assert _head(git_repo) == head_before
        assert _worktree_status(git_repo) == {"A  operator.md"}

    def test_a_real_write_commits_only_its_own_path(self, git_repo: Path) -> None:
        """#1273: a diff of its own is no licence to commit everything staged.

        ``git commit`` without a pathspec commits the whole index, so the
        operator's deliberately-uncommitted work rode along in a commit
        titled after a vault write they did not make.
        """
        from markdown_vault_mcp.git import _stage_and_commit

        self._stage_operator_work(git_repo)

        (git_repo / "vault-note.md").write_text("# Vault\n", encoding="utf-8")
        _stage_and_commit(git_repo, git_repo / "vault-note.md", "write")

        assert _commit_files(git_repo) == {"vault-note.md"}
        assert _worktree_status(git_repo) == {"A  operator.md"}

    def test_a_write_during_a_merge_commits_nothing(self, git_repo: Path) -> None:
        """Recording is refused mid-merge, and that is the right failure.

        A commit there would conclude the operator's in-progress merge under
        a subject titled after a vault write. The strategy logs the refusal
        and leaves the merge alone.
        """
        import subprocess

        strategy = GitWriteStrategy(
            GitWriteSettings(
                token=None,
                repo_url=None,
                managed=False,
                enable_pull=False,
                enable_push=False,
            ),
            repo_path=git_repo,
        )
        try:
            self._start_a_merge(git_repo)
            head_before = _head(git_repo)

            (git_repo / "vault-note.md").write_text("# Vault\n", encoding="utf-8")
            strategy(git_repo / "vault-note.md", "# Vault\n", "write")
        finally:
            strategy.close()

        assert _head(git_repo) == head_before
        assert (git_repo / ".git" / "MERGE_HEAD").exists()
        # The merge is still the operator's to finish.
        assert (
            subprocess.run(
                ["git", "-C", str(git_repo), "rev-parse", "--verify", "MERGE_HEAD"],
                capture_output=True,
                check=False,
            ).returncode
            == 0
        )

    @staticmethod
    def _start_a_merge(repo: Path) -> None:
        """Leave the repository with ``MERGE_HEAD`` set and nothing committed."""
        import subprocess

        def _git(*args: str) -> None:
            subprocess.run(
                ["git", "-C", str(repo), *args], capture_output=True, check=True
            )

        _git("checkout", "-b", "side")
        (repo / "side.md").write_text("# Side\n", encoding="utf-8")
        _git("add", "-A")
        _git("commit", "-m", "side")
        _git("checkout", "-")
        (repo / "trunk.md").write_text("# Trunk\n", encoding="utf-8")
        _git("add", "-A")
        _git("commit", "-m", "trunk")
        _git("merge", "--no-commit", "--no-ff", "side")

    def test_a_real_write_still_commits(self, git_repo: Path) -> None:
        """The scoped check must not suppress a commit that has a diff of its own."""
        from markdown_vault_mcp.git import _stage_and_commit

        head_before = _head(git_repo)
        (git_repo / "new.md").write_text("# New\n", encoding="utf-8")
        _stage_and_commit(git_repo, git_repo / "new.md", "write")

        assert _head(git_repo) != head_before
        assert "new.md" in _commit_files(git_repo)


# ---------------------------------------------------------------------------
# batched exclude probe (#1250)
# ---------------------------------------------------------------------------


class TestTheExcludeProbeIsAskedOnce:
    """Both sides of a rename are one ``check-ignore`` call, not two.

    ``move_folder`` fires a rename callback per moved file, so the probe count
    scales with subtree size and process spawn dominates the rule matching.
    """

    @staticmethod
    def _seed(repo: Path) -> None:
        """Commit a note, a ``.gitignore``, and a tracked file inside ``cache/``."""
        (repo / ".gitignore").write_text(".DS_Store\ncache/\n", encoding="utf-8")
        (repo / "note.md").write_text("# Note\n", encoding="utf-8")
        legacy = repo / "cache" / "legacy.md"
        legacy.parent.mkdir()
        legacy.write_text("# Legacy\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(repo), "add", "."], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "add", "-f", "--", str(legacy)],
            capture_output=True,
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", "seed"],
            capture_output=True,
            check=True,
        )

    @staticmethod
    def _count_check_ignore(repo: Path, old: Path, new: Path) -> int:
        """Run one rename through the strategy, counting ``check-ignore`` spawns."""
        from unittest import mock

        from markdown_vault_mcp.git import _stage_and_commit

        real_run = subprocess.run
        calls = 0

        def _counting(cmd, *args, **kwargs):  # type: ignore[no-untyped-def]
            nonlocal calls
            if isinstance(cmd, list) and "check-ignore" in cmd:
                calls += 1
            return real_run(cmd, *args, **kwargs)

        with mock.patch("markdown_vault_mcp.git.strategy.subprocess.run", _counting):
            _stage_and_commit(repo, new, "rename", old_path=old)
        return calls

    def test_an_ordinary_rename_probes_once(self, git_repo: Path) -> None:
        """Neither side is excluded, and the answer for both costs one call."""
        self._seed(git_repo)

        old_abs = git_repo / "note.md"
        new_abs = git_repo / "moved.md"
        old_abs.rename(new_abs)

        assert self._count_check_ignore(git_repo, old_abs, new_abs) == 1
        assert _commit_files(git_repo) == {"note.md", "moved.md"}

    def test_one_call_answers_for_both_sides_at_once(self, git_repo: Path) -> None:
        """The awkward case: old tracked-but-ignored, new ignored, one probe.

        Batching must not lose the per-path resolution — the deletion is still
        recorded and the ignored destination still stays out of the repository.
        """
        self._seed(git_repo)

        old_abs = git_repo / "cache" / "legacy.md"
        new_abs = git_repo / "cache" / "moved.md"
        old_abs.rename(new_abs)

        assert self._count_check_ignore(git_repo, old_abs, new_abs) == 1
        assert _commit_files(git_repo) == {"cache/legacy.md"}
        assert "cache/moved.md" not in _tracked_files(git_repo)


class TestTheExcludeProbeItself:
    """``_ignored_paths`` reports a subset, keyed by the strings it was given."""

    @pytest.mark.parametrize("marker", ["\r", "\r\n", "\n", "\t", "é", "plain"])
    def test_it_reports_only_the_excluded_paths(
        self, git_repo: Path, marker: str
    ) -> None:
        """A mixed batch comes back as the excluded subset, verbatim."""
        from markdown_vault_mcp.git._cli_engine import _ignored_paths

        (git_repo / ".gitignore").write_text("cache/\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(git_repo), "add", "."], capture_output=True, check=True
        )

        excluded = git_repo / "cache" / f"{marker}note.md"
        kept = git_repo / "\nnote.md"

        assert _ignored_paths(str(git_repo), (excluded, kept)) == {str(excluded)}

    def test_a_tracked_file_under_an_ignored_directory_still_counts(
        self, git_repo: Path
    ) -> None:
        """``--no-index`` is load-bearing: ``git add`` refuses it even so.

        The index-aware default would call this file "not ignored", and the
        staging that trusts the answer would then fail its whole invocation.
        """
        from markdown_vault_mcp.git._cli_engine import _ignored_paths

        (git_repo / ".gitignore").write_text("cache/\n", encoding="utf-8")
        legacy = git_repo / "cache" / "legacy.md"
        legacy.parent.mkdir()
        legacy.write_text("# Legacy\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(git_repo), "add", "-f", "--", str(legacy)],
            capture_output=True,
            check=True,
        )

        assert _ignored_paths(str(git_repo), (legacy,)) == {str(legacy)}

    def test_no_paths_asks_git_nothing(self, git_repo: Path) -> None:
        """The empty batch is answered without a subprocess."""
        from unittest import mock

        from markdown_vault_mcp.git._cli_engine import _ignored_paths

        with mock.patch(
            "markdown_vault_mcp.git._cli_engine.subprocess.run"
        ) as run_mock:
            assert _ignored_paths(str(git_repo), ()) == set()
        run_mock.assert_not_called()

    def test_a_failing_probe_reports_no_exclusions(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Exit 1 means "none"; above that is a failure, answered the same way.

        Reporting an exclusion nobody asked for would drop a real path from
        the staging pathspec; reporting none lets the ``git add`` that follows
        fail loudly with git's own stderr — and when the paths were not
        excluded after all, that ``git add`` succeeds and the warning is the
        only record that the answer came from a failure.
        """
        from markdown_vault_mcp.git._cli_engine import _ignored_paths

        not_a_repo = tmp_path / "plain"
        not_a_repo.mkdir()

        with caplog.at_level(logging.WARNING):
            assert _ignored_paths(str(not_a_repo), (not_a_repo / "x.md",)) == set()

        assert any("git_check_ignore_failed" in r.message for r in caplog.records)

    def test_a_signalled_probe_is_a_failure_too(
        self, git_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A killed probe reports a negative code, which no ``> 1`` test catches.

        It would fall through to parsing the empty reply as "none excluded" —
        the same safe answer, but reached silently, losing the one record that
        the filter answered from a failure.
        """
        from unittest import mock

        from markdown_vault_mcp.git._cli_engine import _ignored_paths

        killed = subprocess.CompletedProcess(
            args=["git", "check-ignore"],
            returncode=-9,
            stdout=b"",
            stderr=b"partial\n error\n",
        )
        with (
            mock.patch(
                "markdown_vault_mcp.git._cli_engine.subprocess.run", return_value=killed
            ),
            caplog.at_level(logging.WARNING),
        ):
            assert _ignored_paths(str(git_repo), (git_repo / "x.md",)) == set()

        line = next(
            r for r in caplog.records if r.msg.startswith("git_check_ignore_failed")
        )
        assert line.getMessage().endswith("stderr=partial error")


# ---------------------------------------------------------------------------
# Paths git would otherwise quote (#1282)
# ---------------------------------------------------------------------------


def _commit_all(repo: Path, message: str) -> str:
    """Stage everything in *repo*, commit it, and return the resulting SHA."""
    subprocess.run(
        ["git", "-C", str(repo), "add", "-A"], capture_output=True, check=True
    )
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", message],
        capture_output=True,
        check=True,
    )
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


class TestConflictPathsAreUsable:
    """The conflicted-file reader is the same class of bug (#1282).

    Without ``-z`` git quotes a non-ASCII name in what it lists, and a
    resolver handed that rendering reads and writes a path that names no
    file.
    """

    def test_a_non_ascii_conflict_is_resolved_and_saved(
        self,
        tmp_path: Path,
        git_repo_with_remote: tuple[Path, Path],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A conflict on ``journée.md`` resolves and its MCP version is saved."""
        work, bare = git_repo_with_remote
        note = "journée.md"

        # Seed the note on both sides so the two edits below actually collide.
        (work / note).write_text("# base\n")
        _commit_all(work, "add: journée")
        subprocess.run(
            ["git", "-C", str(work), "push"], check=True, capture_output=True
        )

        (work / note).write_text("# local diverge\n")
        _commit_all(work, "local diverge")

        other = tmp_path / "other"
        subprocess.run(
            ["git", "clone", str(bare), str(other)], check=True, capture_output=True
        )
        for args in (
            ["config", "user.email", "test@test.com"],
            ["config", "user.name", "Test"],
        ):
            subprocess.run(
                ["git", "-C", str(other), *args], check=True, capture_output=True
            )
        (other / note).write_text("# remote diverge\n")
        _commit_all(other, "remote diverge")
        subprocess.run(
            ["git", "-C", str(other), "push"], check=True, capture_output=True
        )

        strategy = GitWriteStrategy(GitWriteSettings(token=None, push_delay_s=0))
        with caplog.at_level(logging.WARNING, logger="markdown_vault_mcp.git"):
            assert strategy.sync_once(work) is True

        # Upstream won the note itself, and the MCP version was preserved
        # beside it — neither happens if the resolver was handed a quoted path.
        assert "# remote diverge" in (work / note).read_text()
        saved = list(work.glob("journée.conflict-mcp-*.md"))
        assert len(saved) == 1
        assert "# local diverge" in saved[0].read_text()
        assert not any("git_integration_failed" in r.message for r in caplog.records)


@pytest.mark.small
class TestZBlockFraming:
    """Framing traps in :func:`_split_z_block` that only bite at the edges."""

    def test_an_empty_subject_is_a_field_not_padding(self) -> None:
        """Only one trailing empty token is git's; the rest are real fields."""
        from markdown_vault_mcp.git._cli_engine import _split_z_block

        # `git log -z` on a commit with an empty message: the subject field is
        # empty, and git's own terminator adds one more empty token.
        split = _split_z_block("sha\0short\0ts\0author\0\0", 5)
        assert split is not None
        header, paths = split
        assert header == ["sha", "short", "ts", "author", ""]
        assert paths == []

    def test_a_leading_newline_in_a_filename_survives(self) -> None:
        """Exactly one newline separates the header from the file list."""
        from markdown_vault_mcp.git._cli_engine import _split_z_block

        split = _split_z_block("sha\0short\0ts\0author\0subj\0\n\nlead.md\0", 5)
        assert split is not None
        header, paths = split
        assert header[-1] == "subj"
        assert paths == ["\nlead.md"]

    def test_a_short_block_is_rejected(self) -> None:
        """Fewer header fields than the format promised is malformed."""
        from markdown_vault_mcp.git._cli_engine import _split_z_block

        assert _split_z_block("", 5) is None
        assert _split_z_block("sha\0short\0", 5) is None
