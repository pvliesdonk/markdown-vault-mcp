"""Tests for the git write strategy module."""

from __future__ import annotations

import hashlib
import subprocess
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
from tests.fixtures.git import _seed_remote_commit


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


class TestGitWriteStrategyClass:
    """Tests for the GitWriteStrategy class directly."""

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


class TestGitSyncOnce:
    @pytest.mark.medium
    def test_sync_once_fast_forwards(self, git_repo_pair: GitRepoPair) -> None:
        """sync_once() fast-forwards when the remote has advanced."""
        _seed_remote_commit(
            git_repo_pair,
            clone_name="other",
            file_name="theirs.md",
            body="# Remote advance\n",
        )
        local = git_repo_pair.local_path
        strategy = GitWriteStrategy(GitWriteSettings(enable_push=False, git_lfs=False))
        try:
            assert strategy.sync_once(local) is True
        finally:
            strategy.close()
        assert (local / "theirs.md").read_text() == "# Remote advance\n"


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


@pytest.mark.medium
def test_every_file_of_a_moved_folder_is_recorded(git_repo: Path) -> None:
    """A moved file the vault has no tool for is recorded too (#1238)."""
    from markdown_vault_mcp.vault import Vault
    from tests.fixtures.git import _run_git

    (git_repo / ".gitignore").write_text(".DS_Store\n")
    src, dst = git_repo / "src", git_repo / "dst"
    src.mkdir()
    for name in ("note.md", "photo.png", "data.bin", ".DS_Store"):
        (src / name).write_text(f"{name}\n")
    _run_git(git_repo, "add", ".")
    _run_git(git_repo, "commit", "-qm", "seed")
    strategy = GitWriteStrategy(GitWriteSettings(enable_pull=False, enable_push=False))
    vault = Vault(
        source_dir=git_repo,
        git_strategy=strategy,
        on_write=strategy,
        settings=VaultSettings(read_only=False),
    )
    try:
        vault.index.build_index()
        vault.writer.move_folder("src", "dst")
    finally:
        vault.close()
        strategy.close()

    assert _run_git(git_repo, "ls-tree", "-r", "--name-only", "HEAD").split() == [
        *(".gitignore", "README.md"),
        *("dst/data.bin", "dst/note.md", "dst/photo.png"),
    ]
    assert _run_git(git_repo, "status", "--porcelain") == ""
    assert (dst / ".DS_Store").exists()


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
