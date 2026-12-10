"""One setting names the engine that keeps a vault's history (#2516, #2056)."""

from __future__ import annotations

import logging
import subprocess
import threading
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest

from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections import VaultSettings
from markdown_vault_mcp.config_sections._assembly import (
    to_vault_instances,
    to_vault_settings,
)
from markdown_vault_mcp.config_sections.git import VERSION_CONTROL_VALUES, GitConfig
from markdown_vault_mcp.exceptions import (
    ConfigurationError,
    InvalidRequestError,
    SubmodulePathError,
)
from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.git import _engines as engines_module
from markdown_vault_mcp.git._engine import EngineRefusal
from markdown_vault_mcp.git._engines import (
    GIT_COMMAND_LINE,
    NO_VERSION_CONTROL,
    engine_builder,
)
from markdown_vault_mcp.git._no_history import NO_HISTORY
from markdown_vault_mcp.git.bootstrap import RepoBootstrap
from markdown_vault_mcp.git.types import PULL_OUTCOME_PULL_DISABLED
from markdown_vault_mcp.vault import Vault
from tests.fixtures.git import make_superproject

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_PREFIX = "MARKDOWN_VAULT_MCP_"
_REAL_RUN = subprocess.run


def _git(repo: Path, *args: str) -> str:
    """Run git for the test itself, whatever the test patched."""
    done = _REAL_RUN(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


def _no_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any attempt to launch a process."""

    def refuse(*args: object, **_kwargs: object) -> None:
        raise AssertionError(f"a process was launched: {args}")

    monkeypatch.setattr(subprocess, "run", refuse)


@pytest.fixture
def repository(tmp_path: Path, isolated_git: None) -> Path:
    """Return a git repository with one committed note."""
    del isolated_git
    repo = tmp_path / "vault"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.invalid")
    (repo / "seed.md").write_text("# Seed\n\nhello\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "seed")
    return repo


def _serve(monkeypatch: pytest.MonkeyPatch, source: Path, **env: str) -> ProjectConfig:
    """Return the configuration a server reads for *source* and *env*."""
    monkeypatch.setenv(_PREFIX + "SOURCE_DIR", str(source))
    monkeypatch.setenv(_PREFIX + "READ_ONLY", "false")
    monkeypatch.setenv(_PREFIX + "WRITE_PROTECT_EXISTING", "false")
    for name, value in env.items():
        monkeypatch.setenv(_PREFIX + name, value)
    return ProjectConfig.from_env()


@pytest.fixture
def served(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Vault, GitWriteStrategy]]:
    """Serve *repository* with version control off, launching no process."""
    config = _serve(monkeypatch, repository, VERSION_CONTROL="none")
    _no_process(monkeypatch)
    instances = to_vault_instances(config)
    store = instances.git_strategy
    assert isinstance(store, GitWriteStrategy)
    vault = Vault(
        source_dir=config.source_dir,
        settings=to_vault_settings(config, instances=instances),
        git_strategy=store,
        on_write=instances.on_write,
    )
    try:
        yield vault, store
    finally:
        vault.close()
        instances.close()


class TestTheSetting:
    """``VERSION_CONTROL`` is ``git`` unless the operator says ``none``."""

    def test_the_default_is_git(self, tmp_path: Path) -> None:
        assert ProjectConfig(source_dir=tmp_path).version_control == "git"
        assert GitConfig().version_control == "git"
        assert VERSION_CONTROL_VALUES[0] == "git"

    @pytest.mark.parametrize(
        ("raw", "value"),
        [("none", "none"), (" None ", "none"), ("GIT", "git"), ("", "git")],
    )
    def test_the_environment_names_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str, value: str
    ) -> None:
        config = _serve(monkeypatch, tmp_path, VERSION_CONTROL=raw)
        assert config.version_control == value
        assert config.git.version_control == value

    def test_another_value_is_refused_with_the_values_that_exist(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(ConfigurationError) as from_env:
            _serve(monkeypatch, tmp_path, VERSION_CONTROL="libgit2")
        with pytest.raises(ConfigurationError) as direct:
            ProjectConfig(source_dir=tmp_path, version_control="off")
        assert str(from_env.value) == (
            "MARKDOWN_VAULT_MCP_VERSION_CONTROL must be one of git, none; "
            "got 'libgit2'."
        )
        assert str(direct.value).endswith("got 'off'.")

    def test_none_with_a_repository_url_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(ConfigurationError) as raised:
            _serve(
                monkeypatch,
                tmp_path,
                VERSION_CONTROL="none",
                GIT_REPO_URL="https://example.invalid/vault.git",
            )
        assert str(raised.value) == (
            "MARKDOWN_VAULT_MCP_VERSION_CONTROL=none cannot be combined with "
            "MARKDOWN_VAULT_MCP_GIT_REPO_URL: a repository URL makes the server "
            "clone that repository and synchronise with it. Unset GIT_REPO_URL "
            "to serve the folder without version control, or set "
            "VERSION_CONTROL=git."
        )

    def test_none_leaves_a_token_and_an_identity_unused(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        with caplog.at_level(logging.INFO, logger="markdown_vault_mcp"):
            config = _serve(
                monkeypatch,
                tmp_path,
                VERSION_CONTROL="none",
                GIT_TOKEN="t0k",
                GIT_COMMIT_NAME="Someone",
            )
        assert config.git.token == "t0k"
        assert config.git.synchronises is False
        assert VaultSettings.from_project_config(config).git_pull_interval_s == 0
        assert caplog.records == []

    def test_a_vault_synchronises_only_with_a_remote_and_version_control(self) -> None:
        url = "https://example.invalid/vault.git"
        assert GitConfig().synchronises is False
        assert GitConfig(repo_url=url).synchronises is True
        assert GitConfig(token="t0k").synchronises is True
        assert GitConfig(token="t0k", version_control="none").synchronises is False

    def test_every_value_names_a_builder(self) -> None:
        assert set(engines_module._BUILDERS) == set(VERSION_CONTROL_VALUES)
        assert engine_builder("git") is GIT_COMMAND_LINE
        assert engine_builder("none") is NO_VERSION_CONTROL


class TestTheBuilderForNone:
    """It answers every question with "nothing", and launches nothing."""

    def test_it_keeps_no_history_whatever_it_is_asked(
        self, repository: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _no_process(monkeypatch)
        builder = NO_VERSION_CONTROL
        assert builder.history_root(repository) is None
        assert builder.engine(repository) is NO_HISTORY
        assert builder.engine(None, {"X": "y"}) is NO_HISTORY
        assert builder.origin_address(repository) is None
        assert builder.runtime_version() == "none"
        assert builder.no_history_reason == "version_control_none"
        with pytest.raises(EngineRefusal) as declined:
            builder.clone("https://example.invalid/v.git", repository / "copy")
        assert str(declined.value.stderr) == (
            "this vault keeps no history, so it copies none"
        )

    def test_the_git_builder_finds_the_repository(self, repository: Path) -> None:
        assert GIT_COMMAND_LINE.history_root(repository) == repository
        assert GIT_COMMAND_LINE.no_history_reason == "no_repository"


class TestTheBuilderIsInPlaceFirst:
    """The store's constructor asks the builder its settings carry."""

    def test_assembly_builds_each_value_on_its_builder(
        self, repository: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for value, builder in (("git", GIT_COMMAND_LINE), ("none", NO_VERSION_CONTROL)):
            config = _serve(monkeypatch, repository, VERSION_CONTROL=value)
            instances = to_vault_instances(config)
            try:
                store = instances.git_strategy
                assert isinstance(store, GitWriteStrategy)
                assert store._engines is builder
                assert store._bootstrap.engines is builder
                assert store._push_scheduler._engines is builder
            finally:
                instances.close()

    def test_none_is_assembled_without_a_process(
        self,
        repository: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        config = _serve(monkeypatch, repository, VERSION_CONTROL="none", GIT_TOKEN="t")
        _no_process(monkeypatch)
        with caplog.at_level(logging.INFO, logger="markdown_vault_mcp"):
            instances = to_vault_instances(config)
        try:
            assert instances.git_pull_interval_s == 0
            assert instances.git_strategy.is_managed is False
            assert [r.getMessage() for r in caplog.records] == [
                f"version_control_off source_dir={repository}"
            ]
        finally:
            instances.close()

    def test_the_constructor_asks_the_settings_builder(self, tmp_path: Path) -> None:
        asked: list[str] = []
        url = "https://example.invalid/vault.git"

        class _Builder:
            no_history_reason = "fake"

            def history_root(self, directory: Path) -> Path | None:
                asked.append("history_root")
                return directory

            def engine(self, root: Path | None, env: Any = None) -> Any:
                del root, env
                asked.append("engine")
                return NO_HISTORY

            def origin_address(self, root: Path) -> str | None:
                del root
                asked.append("origin_address")
                return url

            def clone(self, source: str, path: Path, env: Any = None) -> None:
                del source, env
                asked.append("clone")
                path.mkdir()

            def runtime_version(self) -> str:
                raise AssertionError("a vault without history is not probed")

        settings = GitWriteSettings(repo_url=url, managed=True, engines=_Builder())
        store = GitWriteStrategy(settings=settings, repo_path=tmp_path / "managed")
        store.close()
        assert asked == ["clone", "history_root", "origin_address", "engine", "engine"]
        assert "engines" not in repr(settings)

    def test_managed_mode_without_version_control_says_why_it_cannot_clone(
        self, tmp_path: Path
    ) -> None:
        url = "https://example.invalid/vault.git"
        bootstrap = RepoBootstrap(
            lock=threading.Lock(),
            token=None,
            username="u",
            repo_url=url,
            engines=NO_VERSION_CONTROL,
        )
        with pytest.raises(ConfigurationError) as raised:
            bootstrap.ensure_managed_repo(tmp_path / "managed")
        assert str(raised.value) == (
            f"Failed to clone managed git repo {url!r} into "
            f"{tmp_path / 'managed'}: this vault keeps no history, so it copies none"
        )


class TestAVaultInsideARepositoryWithNone:
    """The server records nothing, and answers as a vault without history."""

    def test_a_write_is_an_ordinary_uncommitted_change(
        self, served: tuple[Vault, GitWriteStrategy], repository: Path
    ) -> None:
        vault, _store = served
        before = _git(repository, "log", "--format=%H")
        created = vault.writer.write("new.md", "# New\n\none\n")
        replaced = vault.writer.write("seed.md", "# Seed\n\nchanged\n")
        vault.writer.edit("new.md", old_text="one", new_text="two")
        vault.writer.rename("new.md", "moved.md")
        assert vault._write_callback.drain()
        assert created.previous_revision is None
        assert replaced.previous_revision is None
        assert _git(repository, "log", "--format=%H") == before
        assert _git(repository, "status", "--porcelain").splitlines() == [
            " M seed.md",
            "?? moved.md",
        ]

    def test_history_reads_answer_that_there_is_none(
        self, served: tuple[Vault, GitWriteStrategy], repository: Path
    ) -> None:
        vault, store = served
        head = _git(repository, "rev-parse", "HEAD").strip()
        assert vault.reader.get_history() == []
        assert vault.reader.get_history("seed.md") == []
        assert vault.reader.get_diff("seed.md", since_revision=head) == ""
        with pytest.raises(InvalidRequestError, match="this vault keeps no history"):
            vault.reader.read_revision("seed.md", head)
        assert vault.current_revision() is None
        pulled = vault.force_pull()
        assert pulled is not None
        assert (pulled.applied, pulled.outcome) == (False, PULL_OUTCOME_PULL_DISABLED)
        pushed = store.force_push()
        assert (pushed.applied, pushed.outcome) == (False, "no_history")
        assert pushed.hint == (
            "This vault keeps no history, so there is nothing to publish."
        )

    def test_starting_and_stopping_launch_nothing(
        self, served: tuple[Vault, GitWriteStrategy]
    ) -> None:
        vault, store = served
        vault.start()
        vault.sync_from_remote_before_index()
        store.flush()
        vault.stop()
        assert store._pull_thread is None


class TestTheGuardInsideASuperproject:
    """With ``none`` nothing is recorded, so no write can miss its commit."""

    def test_git_refuses_a_write_into_the_submodule(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = make_superproject(tmp_path)
        config = _serve(monkeypatch, source)
        instances = to_vault_instances(config)
        vault = Vault(
            source_dir=source,
            settings=to_vault_settings(config, instances=instances),
            git_strategy=instances.git_strategy,
            on_write=instances.on_write,
        )
        try:
            with pytest.raises(SubmodulePathError):
                vault.writer.write("sub/new.md", "# New\n")
        finally:
            vault.close()
            instances.close()

    def test_none_refuses_nothing_and_says_why_once(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        source = make_superproject(tmp_path)
        before = _git(source, "status", "--porcelain")
        config = _serve(monkeypatch, source, VERSION_CONTROL="none")
        _no_process(monkeypatch)
        instances = to_vault_instances(config)
        vault = Vault(
            source_dir=source,
            settings=to_vault_settings(config, instances=instances),
            git_strategy=instances.git_strategy,
            on_write=instances.on_write,
        )
        try:
            with caplog.at_level(logging.INFO, logger="markdown_vault_mcp.git"):
                vault.writer.write("sub/new.md", "# New\n")
                vault.writer.write("top-level.md", "# Top\n")
                assert vault._write_callback.drain()
        finally:
            vault.close()
            instances.close()
        assert (source / "sub" / "new.md").is_file()
        assert [r.getMessage() for r in caplog.records] == [
            f"submodule_guard_inactive source_dir={source.resolve()} "
            "reason=version_control_none"
        ]
        monkeypatch.setattr(subprocess, "run", _REAL_RUN)
        assert _git(source, "status", "--porcelain") != before

    def test_a_store_without_a_guard_of_its_own_gets_the_default(
        self, tmp_path: Path
    ) -> None:
        source = make_superproject(tmp_path)

        vault = Vault(
            source_dir=source,
            settings=VaultSettings(read_only=False),
            git_strategy=MagicMock(),
        )
        try:
            with pytest.raises(SubmodulePathError):
                vault.writer.write("sub/new.md", "# New\n")
        finally:
            vault.close()
