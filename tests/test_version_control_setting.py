"""One setting names the engine that keeps a vault's history (#2516, #2056).

What a vault answers without a history is tested in ``test_git_no_history.py``
(the engine and the store) and ``test_vault_without_store.py`` (the vault).
"""

from __future__ import annotations

import contextlib
import logging
import subprocess
import threading
from typing import TYPE_CHECKING, get_args
from unittest.mock import MagicMock, create_autospec

import pytest

from markdown_vault_core.exceptions import ConfigurationError, SubmodulePathError
from markdown_vault_core.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git._engine import EngineRefusal
from markdown_vault_core.git._engines import (
    GIT_COMMAND_LINE,
    NO_VERSION_CONTROL,
    NoVersionControl,
    engine_builder,
)
from markdown_vault_core.git._no_history import NO_HISTORY
from markdown_vault_core.git.bootstrap import RepoBootstrap
from markdown_vault_core.git.types import VersionControl
from markdown_vault_core.vault import Vault
from markdown_vault_core.vault_settings import VaultSettings
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections._assembly import (
    settings_from_config,
    to_vault_instances,
    to_vault_settings,
)
from markdown_vault_mcp.config_sections.git import VERSION_CONTROL_VALUES, GitConfig
from tests.fixtures.declared_store import DeclaredStore
from tests.fixtures.git import make_superproject
from tests.fixtures.logging import own_logs_at

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from markdown_vault_core.git import VersionedStore
    from markdown_vault_core.git._engines import EngineBuilder

_PREFIX = "MARKDOWN_VAULT_MCP_"
_URL = "https://example.invalid/vault.git"
_REAL_RUN = subprocess.run


def _git(repo: Path, *args: str) -> str:
    """Run git for the test itself, also while ``no_process`` is in force."""
    done = _REAL_RUN(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


@pytest.fixture
def no_process(monkeypatch: pytest.MonkeyPatch) -> None:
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
def serve() -> Iterator[Callable[[ProjectConfig], Vault]]:
    """Build vaults on the store their configuration names, and close them."""
    with contextlib.ExitStack() as opened:

        def build(config: ProjectConfig) -> Vault:
            instances = to_vault_instances(config)
            opened.callback(instances.close)
            vault = Vault(
                source_dir=config.source_dir,
                settings=to_vault_settings(config, instances=instances),
                git_strategy=instances.git_strategy,
                on_write=instances.on_write,
            )
            opened.callback(vault.close)
            return vault

        yield build


@pytest.mark.small
class TestTheSetting:
    """``VERSION_CONTROL`` is ``git`` unless the operator says ``none``."""

    def test_the_default_is_git(self, absent_dir: Path) -> None:
        assert ProjectConfig(source_dir=absent_dir).version_control == "git"
        assert GitConfig().version_control == "git"
        assert VERSION_CONTROL_VALUES[0] == "git"

    @pytest.mark.parametrize(
        ("raw", "value"),
        [("none", "none"), (" None ", "none"), ("GIT", "git"), ("", "git")],
    )
    def test_the_environment_names_it(
        self, absent_dir: Path, monkeypatch: pytest.MonkeyPatch, raw: str, value: str
    ) -> None:
        config = _serve(monkeypatch, absent_dir, VERSION_CONTROL=raw)
        assert config.version_control == value
        assert config.git.version_control == value

    def test_another_value_is_refused_with_the_values_that_exist(
        self, absent_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(ConfigurationError) as from_env:
            _serve(monkeypatch, absent_dir, VERSION_CONTROL="libgit2")
        with pytest.raises(ConfigurationError) as direct:
            ProjectConfig(source_dir=absent_dir, version_control="off")
        assert str(from_env.value) == (
            "MARKDOWN_VAULT_MCP_VERSION_CONTROL must be one of git, none; "
            "got 'libgit2'."
        )
        assert str(direct.value).endswith("got 'off'.")

    def test_none_with_a_repository_url_is_refused(
        self, absent_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(ConfigurationError) as raised:
            _serve(
                monkeypatch,
                absent_dir,
                VERSION_CONTROL="none",
                GIT_REPO_URL=_URL,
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
        absent_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        with own_logs_at(caplog, logging.INFO):
            config = _serve(
                monkeypatch,
                absent_dir,
                VERSION_CONTROL="none",
                GIT_TOKEN="t0k",
                GIT_COMMIT_NAME="Someone",
            )
        assert config.git.token == "t0k"
        assert config.git.synchronises is False
        assert settings_from_config(config).git_pull_interval_s == 0
        assert caplog.records == []

    def test_a_vault_synchronises_only_with_a_remote_and_version_control(self) -> None:
        assert GitConfig().synchronises is False
        assert GitConfig(repo_url=_URL).synchronises is True
        assert GitConfig(token="t0k").synchronises is True
        assert GitConfig(token="t0k", version_control="none").synchronises is False

    def test_the_server_offers_what_the_library_has_a_builder_for(self) -> None:
        values = get_args(VersionControl)
        assert values == VERSION_CONTROL_VALUES
        assert [engine_builder(value) for value in values] == [
            GIT_COMMAND_LINE,
            NO_VERSION_CONTROL,
        ]


@pytest.mark.small
class TestTheLibrarysSetting:
    """``GitWriteSettings.version_control`` chooses for a program of one's own."""

    @pytest.mark.parametrize(
        ("settings", "builder"),
        [
            (GitWriteSettings(), GIT_COMMAND_LINE),
            (GitWriteSettings(version_control="none"), NO_VERSION_CONTROL),
            (
                GitWriteSettings(version_control="none", engines=GIT_COMMAND_LINE),
                GIT_COMMAND_LINE,
            ),
        ],
        ids=["default", "none", "a builder of one's own"],
    )
    def test_it_names_the_builder_of_the_store(
        self, settings: GitWriteSettings, builder: EngineBuilder
    ) -> None:
        store = GitWriteStrategy(settings)
        assert store._bootstrap.engines is builder
        store.close()

    def test_another_value_is_refused(self) -> None:
        with pytest.raises(ConfigurationError) as raised:
            GitWriteSettings(version_control="svn")  # type: ignore[arg-type]
        assert str(raised.value) == (
            "version_control must be one of git, none; got 'svn'."
        )


@pytest.mark.small
@pytest.mark.usefixtures("no_process")
def test_the_builder_for_none_answers_nothing_and_launches_nothing(
    absent_dir: Path,
) -> None:
    builder = NO_VERSION_CONTROL
    assert builder.history_root(absent_dir) is None
    assert builder.engine(absent_dir) is NO_HISTORY
    assert builder.engine(None, {"X": "y"}) is NO_HISTORY
    assert builder.origin_address(absent_dir) is None
    assert builder.runtime_version() == "none"
    with pytest.raises(EngineRefusal) as declined:
        builder.clone(_URL, absent_dir / "copy")
    assert str(declined.value.stderr) == (
        "this vault keeps no history, so it copies none"
    )


class TestTheBuilderIsInPlaceFirst:
    """The store's constructor asks the builder its settings carry."""

    @pytest.mark.small
    @pytest.mark.usefixtures("no_process")
    def test_none_is_assembled_without_a_process(
        self, absent_dir: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        config = ProjectConfig(
            source_dir=absent_dir, version_control="none", git_token="t"
        )
        with own_logs_at(caplog, logging.INFO):
            instances = to_vault_instances(config)
        try:
            assert instances.git_pull_interval_s == 0
            assert instances.git_strategy.is_managed is False
            assert [r.getMessage() for r in caplog.records] == [
                f"version_control_off source_dir={absent_dir}"
            ]
        finally:
            instances.close()

    @pytest.mark.medium  # The managed folder is made on the disk.
    def test_the_constructor_asks_the_settings_builder(self, tmp_path: Path) -> None:
        folder = tmp_path / "managed"
        builder = create_autospec(NoVersionControl, instance=True)
        builder.clone.side_effect = lambda _source, path, _env: path.mkdir()
        builder.history_root.side_effect = lambda directory: directory
        builder.origin_address.return_value = _URL
        builder.engine.return_value = NO_HISTORY
        settings = GitWriteSettings(repo_url=_URL, managed=True, engines=builder)
        GitWriteStrategy(settings=settings, repo_path=folder).close()
        # Each question once, in the order first asked. The runtime version is
        # not among them: this builder's engine keeps no history.
        assert list(dict.fromkeys(call[0] for call in builder.mock_calls)) == [
            "clone",
            "history_root",
            "origin_address",
            "engine",
        ]

    @pytest.mark.small
    def test_the_settings_print_without_their_builder(self) -> None:
        assert "engines" not in repr(GitWriteSettings(engines=NO_VERSION_CONTROL))

    @pytest.mark.medium  # The folder to clone into is made on the disk.
    def test_managed_mode_without_version_control_says_why_it_cannot_clone(
        self, tmp_path: Path
    ) -> None:
        bootstrap = RepoBootstrap(
            lock=threading.Lock(),
            token=None,
            username="u",
            repo_url=_URL,
            engines=NO_VERSION_CONTROL,
        )
        with pytest.raises(ConfigurationError) as raised:
            bootstrap.ensure_managed_repo(tmp_path / "managed")
        assert str(raised.value) == (
            f"Failed to clone managed git repo {_URL!r} into "
            f"{tmp_path / 'managed'}: this vault keeps no history, so it copies none"
        )


@pytest.mark.medium
class TestAVaultInsideARepository:
    """The setting decides whether the repository around a vault is its history."""

    def test_with_git_the_repository_is_its_history(
        self,
        repository: Path,
        monkeypatch: pytest.MonkeyPatch,
        serve: Callable[[ProjectConfig], Vault],
    ) -> None:
        vault = serve(_serve(monkeypatch, repository, VERSION_CONTROL="git"))
        head = _git(repository, "rev-parse", "HEAD").strip()
        assert vault.current_revision() == head
        assert [e.revision for e in vault.reader.get_history("seed.md")] == [head]

    def test_with_none_a_write_is_an_ordinary_uncommitted_change(
        self,
        repository: Path,
        monkeypatch: pytest.MonkeyPatch,
        serve: Callable[[ProjectConfig], Vault],
        no_process: None,
    ) -> None:
        del no_process
        vault = serve(_serve(monkeypatch, repository, VERSION_CONTROL="none"))
        before = _git(repository, "log", "--format=%H")
        created = vault.writer.write("new.md", "# New\n\none\n")
        replaced = vault.writer.write("seed.md", "# Seed\n\nchanged\n")
        vault.writer.edit("new.md", old_text="one", new_text="two")
        vault.writer.rename("new.md", "moved.md")
        vault.close()
        assert created.previous_revision is None
        assert replaced.previous_revision is None
        assert _git(repository, "log", "--format=%H") == before
        assert _git(repository, "status", "--porcelain").splitlines() == [
            " M seed.md",
            "?? moved.md",
        ]

    def test_with_none_it_has_no_history_and_launches_nothing(
        self,
        repository: Path,
        monkeypatch: pytest.MonkeyPatch,
        serve: Callable[[ProjectConfig], Vault],
        no_process: None,
    ) -> None:
        del no_process
        vault = serve(_serve(monkeypatch, repository, VERSION_CONTROL="none"))
        vault.start()
        vault.sync_from_remote_before_index()
        assert vault.current_revision() is None
        assert vault.reader.get_history("seed.md") == []
        vault.stop()


@pytest.mark.medium
class TestTheGuardInsideASuperproject:
    """With ``none`` nothing is recorded, so no write can miss its commit."""

    def test_none_refuses_nothing_and_says_why_once(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        serve: Callable[[ProjectConfig], Vault],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        source = make_superproject(tmp_path)
        vault = serve(_serve(monkeypatch, source, VERSION_CONTROL="none"))
        with caplog.at_level(logging.INFO, logger="markdown_vault_core.git"):
            vault.writer.write("sub/new.md", "# New\n")
            vault.writer.write("top-level.md", "# Top\n")
            vault.close()
        assert (source / "sub" / "new.md").is_file()
        assert [r.getMessage() for r in caplog.records] == [
            f"submodule_guard_inactive source_dir={source.resolve()} "
            "reason=version_control_none"
        ]

    # A mock answers any name, so the second store has a method of the guard's
    # name that builds something else.
    @pytest.mark.parametrize("store", [DeclaredStore, MagicMock])
    def test_a_store_without_a_guard_of_its_own_gets_the_default(
        self, tmp_path: Path, store: Callable[[], VersionedStore]
    ) -> None:
        source = make_superproject(tmp_path)
        vault = Vault(
            source_dir=source,
            settings=VaultSettings(read_only=False),
            git_strategy=store(),
        )
        try:
            with pytest.raises(SubmodulePathError):
                vault.writer.write("sub/new.md", "# New\n")
        finally:
            vault.close()
