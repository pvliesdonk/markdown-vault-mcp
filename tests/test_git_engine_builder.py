"""One place builds the engine for a vault, and every module asks it (#2749)."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.git import query
from markdown_vault_core.git import strategy as strategy_module
from markdown_vault_core.git._cli_engine import GitCliEngine
from markdown_vault_core.git._engine import Accepted, Engine, Integration
from markdown_vault_core.git._engines import (
    GIT_COMMAND_LINE,
    EngineBuilder,
    GitCommandLine,
)
from markdown_vault_core.git._no_history import NO_HISTORY
from markdown_vault_core.git.bootstrap import RepoBootstrap
from markdown_vault_core.git.health import SyncHealthTracker
from markdown_vault_core.git.push_scheduler import PushScheduler
from markdown_vault_core.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git.submodules import SubmoduleGuard, history_through
from markdown_vault_core.git.types import RevisionQuery

if TYPE_CHECKING:
    from tests.fixtures.git import GitRepoPair

_ANSWERS: dict[str, Any] = {
    "accept": Accepted(("handle",)),
    "differs": True,
    "current_revision": "rev",
    "received_revision": "rev",
    "counterpart": "origin/main",
    "has_unpublished": True,
    "has_unrecorded_changes": False,
    "has_history": False,
    "resolve_revision": "rev",
    "is_ancestor": True,
    "is_recorded": True,
    "changes_since": (),
    "changes_between": (),
    "receive_content": "",
    "nested_histories": ["sub"],
    "is_history_root": False,
    "descends": True,
    "revisions_beyond": 0,
}


class _FakeEngine:
    """Answers every port operation from a table and records what was asked."""

    def __init__(self, builder: _FakeBuilder, root: Path, env: object) -> None:
        self.root = root
        self.env = env
        self._builder = builder

    def keeps_history(self) -> bool:
        return True

    def nesting_record(self) -> Path:
        self._builder.asked.append("nesting_record")
        return self.root / "record"

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        def operation(*_args: object, **_kwargs: object) -> Any:
            self._builder.asked.append(name)
            # Looked at now: the store takes the entry out when it is done.
            if isinstance(self.env, dict) and "GIT_ASKPASS" in self.env:
                self._builder.asked_with_credentials.append(name)
            return self._builder.answers.get(name)

        return operation


class _FakeBuilder:
    """Hands out fake engines and records every request made of it."""

    def __init__(self, origin: str | None = None) -> None:
        self.engines: list[_FakeEngine] = []
        self.asked: list[str] = []
        self.asked_with_credentials: list[str] = []
        self.answers = dict(_ANSWERS)
        self.origin = origin
        self.cloned: list[tuple[str, Path, object]] = []
        self.no_history_reason = "fake"
        self.looked: list[Path] = []

    def history_root(self, directory: Path) -> Path | None:
        self.looked.append(directory)
        return directory

    def engine(self, root: Path, env: dict[str, str] | None = None) -> Any:
        engine = _FakeEngine(self, root, env)
        self.engines.append(engine)
        return engine

    def origin_address(self, root: Path) -> str | None:
        self.asked.append(f"origin_address {root.name}")
        return self.origin

    def clone(self, source: str, path: Path, env: dict[str, str] | None = None) -> None:
        self.cloned.append((source, path, env))
        path.mkdir(exist_ok=True)
        (path / "cloned").touch()

    def runtime_version(self) -> str:
        self.asked.append("runtime_version")
        return "fake 1"


@pytest.fixture
def no_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any attempt to launch a process: only the fake may answer."""

    def refuse(*args: object, **_kwargs: object) -> None:
        raise AssertionError(f"a process was launched: {args}")

    monkeypatch.setattr(subprocess, "run", refuse)


def _strategy(root: Path, builder: _FakeBuilder, **settings: Any) -> GitWriteStrategy:
    """Return a strategy over *builder* whose root is already known."""
    strategy = GitWriteStrategy(GitWriteSettings(**settings), repo_path=None)
    strategy._engines = builder
    strategy._repo_path = root
    strategy._bootstrap.git_root = root
    strategy._bootstrap.git_root_checked = True
    return strategy


class TestTheDefaultBuilder:
    """The git command line is what every vault gets today."""

    @pytest.mark.small
    def test_it_builds_the_git_command_line_for_a_root_and_an_environment(
        self, absent_dir: Path
    ) -> None:
        env = {"GIT_TERMINAL_PROMPT": "0"}
        engine = GIT_COMMAND_LINE.engine(absent_dir, env)
        assert isinstance(GIT_COMMAND_LINE, GitCommandLine)
        assert isinstance(engine, GitCliEngine)
        assert (engine.root, engine._env) == (absent_dir, env)
        bare = GIT_COMMAND_LINE.engine(absent_dir)
        assert isinstance(bare, GitCliEngine)
        assert bare._env is None

    @pytest.mark.medium
    def test_it_answers_before_there_is_a_root(
        self, git_repo_pair: GitRepoPair, tmp_path: Path
    ) -> None:
        target = tmp_path / "cloned"
        GIT_COMMAND_LINE.clone(str(git_repo_pair.remote_path), target)
        assert GIT_COMMAND_LINE.origin_address(target) == str(git_repo_pair.remote_path)
        assert GIT_COMMAND_LINE.runtime_version().startswith("git version ")

    @pytest.mark.small
    def test_every_module_starts_from_it(self, absent_dir: Path) -> None:
        strategy = GitWriteStrategy(GitWriteSettings(git_lfs=False))
        try:
            assert strategy._engines is GIT_COMMAND_LINE
            assert strategy._bootstrap.engines is GIT_COMMAND_LINE
            assert strategy._push_scheduler._engines is GIT_COMMAND_LINE
            for seam in (strategy._recording, strategy._exchange, strategy._reading):
                assert isinstance(seam(absent_dir), GitCliEngine)
        finally:
            strategy.close()

    @pytest.mark.small
    def test_the_fake_is_a_builder(self) -> None:
        builder: EngineBuilder = _FakeBuilder()
        engine: Engine = builder.engine(Path("/vault"))
        assert engine.root == Path("/vault")


@pytest.mark.usefixtures("no_git")
class TestEveryModuleAsksTheBuilder:
    """With no process allowed, an injected builder's engines answer everything."""

    @pytest.mark.small
    def test_the_strategy_hands_one_builder_to_its_collaborators(
        self, absent_dir: Path
    ) -> None:
        builder = _FakeBuilder()
        strategy = _strategy(absent_dir, builder, git_lfs=False)
        try:
            assert strategy._bootstrap.engines is builder
            assert strategy._push_scheduler._engines is builder
        finally:
            strategy.close()

    @pytest.mark.medium
    def test_a_write_records_and_publishes_through_it(self, tmp_path: Path) -> None:
        builder = _FakeBuilder(origin="https://example.invalid/vault.git")
        strategy = _strategy(tmp_path, builder, token="t", push_delay_s=0)
        try:
            strategy(tmp_path / "a.md", "", "write", written_bytes=b"a")
            strategy.on_write_batch([(tmp_path / "b.md", "write", None, None)], "write")
            strategy.flush()
        finally:
            strategy.close()
        assert builder.asked == [
            f"origin_address {tmp_path.name}",
            # The first write's one-time start: unpublished work, then content.
            "counterpart",
            "has_unpublished",
            "publish",
            "receive_content",
            "accept",
            "differs",
            "record",
            "accept",
            "differs",
            "record",
            "publish",
        ]
        assert builder.asked_with_credentials == [
            "publish",
            "receive_content",
            "publish",
        ]
        assert all(engine.root == tmp_path for engine in builder.engines)
        assert strategy.sync_health() is None

    @pytest.mark.small
    def test_startup_validates_and_checks_the_working_tree_through_it(
        self, absent_dir: Path
    ) -> None:
        builder = _FakeBuilder(origin="https://example.invalid/vault.git")
        strategy = _strategy(absent_dir, builder, token="t", git_lfs=False)
        try:
            strategy.validate_startup(absent_dir)
        finally:
            strategy.close()
        assert builder.asked == [
            f"origin_address {absent_dir.name}",
            "runtime_version",
            "has_unrecorded_changes",
        ]

    @pytest.mark.small
    def test_a_pull_and_a_push_exchange_through_it(self, absent_dir: Path) -> None:
        builder = _FakeBuilder()
        strategy = _strategy(absent_dir, builder, git_lfs=False)
        try:
            pulled = strategy.force_pull()
            assert strategy.sync_once(absent_dir) is False
            pushed = strategy.force_push()
        finally:
            strategy.close()
        assert (pulled.applied, pulled.outcome) == (True, "up_to_date")
        assert (pushed.applied, pushed.outcome) == (True, "nothing_to_publish")
        assert {"receive", "current_revision", "received_revision"} <= set(
            builder.asked
        )
        assert builder.engines

    @pytest.mark.medium  # A token is handed to git through a script on the disk.
    @pytest.mark.parametrize(
        "answers",
        [
            {"current_revision": None},
            {
                "descends": False,
                "integrate": Integration(("rev", "theirs"), ()),
                "record_integration": "merged",
            },
        ],
        ids=["advanced", "merged"],
    )
    def test_a_pull_fetches_content_with_the_credentials_it_receives_with(
        self, tmp_path: Path, answers: dict[str, object]
    ) -> None:
        builder = _FakeBuilder()
        builder.answers.update(answers, received_revision="theirs")
        strategy = _strategy(tmp_path, builder, token="t")
        try:
            assert strategy.force_pull().applied is True
        finally:
            strategy.close()
        assert {"receive", "receive_content"} <= set(builder.asked_with_credentials)

    @pytest.mark.small
    def test_history_reads_go_through_it(self, absent_dir: Path) -> None:
        builder = _FakeBuilder()
        strategy = _strategy(absent_dir, builder, git_lfs=False)
        note = absent_dir / "a.md"
        try:
            assert strategy.get_file_history(absent_dir, note, None, 5) == []
            assert (
                strategy.get_file_diff(absent_dir, note, None, False, "2026-01-01")
                == ""
            )
            strategy.require_diff_base(absent_dir, "abc")
            assert strategy.committed_revision(absent_dir, note) is None
            builder.answers["has_history"] = True
            refusal = strategy.absent_at_ref(absent_dir, "gone.md", "abc")
            with pytest.raises(InvalidRequestError, match="not present"):
                strategy.get_file_at_ref(RevisionQuery(absent_dir, note, "abc", 10))
        finally:
            strategy.close()
        assert "not present" in str(refusal)
        assert len(builder.engines) == 6
        assert builder.asked == [
            "has_history",
            "has_history",
            "resolve_revision",
            "latest_revision",
            "resolve_revision",
            "has_history",
            "is_ancestor",
            "resolve_revision",
            "has_history",
            "is_ancestor",
            "changes_since",
            "entry_at",
        ]

    @pytest.mark.small
    def test_the_query_policy_takes_the_builder_it_is_handed(
        self, absent_dir: Path
    ) -> None:
        builder = _FakeBuilder()
        assert (
            query.resolve_path_at_ref(absent_dir, "a", "b.md", None, engines=builder)
            is None
        )
        assert builder.asked == ["changes_between"]

    @pytest.mark.small
    def test_the_scheduler_probes_and_publishes_through_the_bootstraps(
        self, absent_dir: Path
    ) -> None:
        builder = _FakeBuilder()
        lock = threading.Lock()
        bootstrap = RepoBootstrap(lock=lock, token=None, username="u", repo_url=None)
        bootstrap.engines = builder
        bootstrap.git_root = absent_dir
        scheduler = PushScheduler(
            lock=lock,
            bootstrap=bootstrap,
            health=SyncHealthTracker(),
            enable_push=True,
            push_delay_s=0,
        )
        scheduler.push_if_unpushed()
        scheduler.schedule_push()
        scheduler.do_push()
        assert builder.asked == ["counterpart", "has_unpublished", "publish", "publish"]

    @pytest.mark.medium
    def test_bootstrap_clones_and_reads_the_address_through_it(
        self, tmp_path: Path
    ) -> None:
        builder = _FakeBuilder(origin="https://example.invalid/vault.git")
        bootstrap = RepoBootstrap(
            lock=threading.Lock(),
            token=None,
            username="u",
            repo_url="https://example.invalid/vault.git",
            engines=builder,
        )
        target = tmp_path / "managed"
        bootstrap.ensure_managed_repo(target)
        assert builder.looked == [target]
        assert builder.cloned == [("https://example.invalid/vault.git", target, None)]
        assert builder.asked == ["origin_address managed"]
        assert bootstrap.git_root == target

    @pytest.mark.small
    def test_the_guard_asks_the_engine_it_builds(self, absent_dir: Path) -> None:
        builder = _FakeBuilder()
        guard = SubmoduleGuard(absent_dir, history_of=history_through(builder))
        assert guard.submodule_of(absent_dir / "sub" / "x.md") == ("sub", True)
        assert guard.submodule_of(absent_dir / "top.md", holding=False) is None
        assert [engine.root for engine in builder.engines] == [absent_dir.resolve()]
        assert builder.asked[:2] == ["nesting_record", "nested_histories"]
        assert "is_history_root" in builder.asked

    @pytest.mark.small
    def test_a_folder_in_no_repository_is_the_builders_to_answer(
        self, absent_dir: Path
    ) -> None:
        roots: list[Path | None] = []

        class _Builder(_FakeBuilder):
            def history_root(self, directory: Path) -> Path | None:
                del directory
                return None

            def engine(
                self, root: Path | None, env: dict[str, str] | None = None
            ) -> Any:
                del env
                roots.append(root)
                return NO_HISTORY

        builder = _Builder()
        guard = SubmoduleGuard(absent_dir, history_of=history_through(builder))
        assert guard.submodule_of(absent_dir / "x.md") is None
        assert guard.submodule_of(absent_dir / "y.md") is None
        assert roots == [None]
        assert builder.asked == []


@pytest.mark.small
def test_a_direct_single_write_defaults_to_the_package_builder(
    absent_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``_stage_and_commit`` without an engine asks the default builder."""
    builder = _FakeBuilder()
    monkeypatch.setattr(strategy_module, "GIT_COMMAND_LINE", builder)
    strategy_module._stage_and_commit(absent_dir, absent_dir / "a.md", "write")
    assert builder.asked == ["accept", "differs", "record"]
