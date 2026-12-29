"""A vault whose folder is in no repository has the no-history engine (#2748)."""

from __future__ import annotations

import logging
import subprocess
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_mcp.exceptions import (
    ConfigurationError,
    InvalidRequestError,
    NoHistoryError,
)
from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy, query
from markdown_vault_mcp.git import _engines as engines_module
from markdown_vault_mcp.git._cli_engine import GitCliEngine
from markdown_vault_mcp.git._engine import (
    Accepted,
    Comparison,
    EngineRefusal,
    Integration,
    PendingChange,
    Signatory,
    Window,
)
from markdown_vault_mcp.git._engines import GIT_COMMAND_LINE
from markdown_vault_mcp.git._no_history import NO_HISTORY, NoHistory
from markdown_vault_mcp.git.bootstrap import RepoBootstrap
from markdown_vault_mcp.git.submodules import SubmoduleGuard, history_through
from markdown_vault_mcp.git.types import (
    PULL_OUTCOME_NO_HISTORY,
    PULL_OUTCOME_PULL_DISABLED,
    PUSH_OUTCOME_NO_HISTORY,
    PullResult,
    PushResult,
    RevisionQuery,
)
from markdown_vault_mcp.vault import Vault

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from markdown_vault_mcp.git._engine import Engine

_NOT_GIT_BACKED = (
    "Reading a note at a revision needs a vault that keeps a history; "
    "this vault keeps no history."
)
_WHO = Signatory("Bot", "bot@example.invalid")


@pytest.fixture(autouse=True)
def no_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any attempt to launch a process: nothing here may run git."""

    def refuse(*args: object, **_kwargs: object) -> None:
        raise AssertionError(f"a process was launched: {args}")

    monkeypatch.setattr(subprocess, "run", refuse)


@pytest.fixture
def looked(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Find no repository anywhere, and list each path that was looked from."""
    paths: list[Path] = []

    def find(path: Path) -> None:
        paths.append(path)

    monkeypatch.setattr(engines_module, "_find_git_root", find)
    return paths


@pytest.fixture
def strategy(absent_dir: Path, looked: list[Path]) -> Iterator[GitWriteStrategy]:
    """Return a syncing strategy with a token, over a folder in no repository."""
    del looked
    made = GitWriteStrategy(
        GitWriteSettings(token="t0k", push_delay_s=0), repo_path=absent_dir
    )
    yield made
    made.close()


class TestTheEngine:
    """It records nothing, has no history, and says so."""

    @pytest.mark.small
    def test_it_says_it_keeps_no_history(self) -> None:
        engine: Engine = NO_HISTORY
        assert isinstance(engine, NoHistory)
        assert engine.keeps_history() is False
        assert GitCliEngine(Path("/vault")).keeps_history() is True

    @pytest.mark.small
    def test_reading_finds_no_revision(self) -> None:
        engine, window = NO_HISTORY, Window(5)
        assert engine.has_history() is False
        assert engine.resolve_revision("abcd1234") is None
        assert engine.revision_before("2026-01-01") is None
        assert engine.latest_revision("a.md") is None
        assert engine.entry_at("abcd1234", "a.md") is None
        assert engine.is_ancestor("abcd1234") is False
        assert engine.is_recorded("a.md") is False
        assert engine.matches_revision("abcd1234", "a.md") is False
        assert engine.has_parent("abcd1234") is False
        assert engine.is_binary(Comparison("a.md", None, None)) is False
        assert engine.empty_state() == ""
        assert list(engine.changes_since("abcd1234", "a.md")) == []
        listings: list[Any] = [
            engine.revisions_changing("a.md", start="x", since="y", first_parent=True),
            engine.revisions_under("a", window),
            engine.revisions_following("a.md", window),
            engine.revisions_touching("a.md", start="x", exclude=("y",), window=window),
            engine.revisions_since("a.md", "abcd1234", 3),
            engine.describe_revisions(["abcd1234"]),
            engine.outline_revisions(["abcd1234"]),
            engine.order_revisions(["abcd1234"]),
            engine.parents("abcd1234"),
            engine.changes_between(None, None),
        ]
        assert listings == [()] * len(listings)

    @pytest.mark.small
    def test_recording_takes_nothing_on(self) -> None:
        engine = NO_HISTORY
        change = PendingChange("put", Path("/vault/a.md"), content=b"a")
        assert engine.accept(change) is None
        assert engine.differs([]) is False
        assert engine.has_unrecorded_changes(10.0) is False

    @pytest.mark.small
    def test_exchange_has_nothing_to_receive_or_publish(self) -> None:
        engine = NO_HISTORY
        assert engine.counterpart() is None
        assert engine.received_revision("origin/main") is None
        assert engine.has_unpublished("origin/main") is False
        assert engine.descends("a", "b") is False
        assert engine.revisions_beyond("a", "b") == 0
        assert engine.receive_content() == ""
        engine.receive()
        engine.publish()

    @pytest.mark.medium
    def test_nesting_knows_no_nested_history(self, tmp_path: Path) -> None:
        (tmp_path / ".git").mkdir()
        assert NO_HISTORY.nested_histories() == ()
        assert NO_HISTORY.is_history_root(tmp_path) is False

    @pytest.mark.small
    @pytest.mark.parametrize(
        ("ask", "what"),
        [
            (lambda e: e.root, "it has no history root"),
            (lambda e: e.read_object("obj"), "it stores no content"),
            (
                lambda e: e.render(Comparison("a.md", "x", None)),
                "it has no recorded state to compare",
            ),
            (
                lambda e: e.render_first("x", "a.md", summary=True),
                "it has no recorded state to compare",
            ),
            (
                lambda e: e.record([Accepted(("h",))], "m", _WHO),
                "it records no revision",
            ),
            (lambda e: e.current_revision(), "the vault is at no revision"),
            (lambda e: e.integrate("a", "b"), "it has nothing to integrate"),
            (
                lambda e: e.record_integration(Integration(("h",)), "m", _WHO),
                "it records no revision",
            ),
            (lambda e: e.advance("a"), "the vault moves to no revision"),
            (lambda e: e.nesting_record(), "no file records nested histories"),
        ],
        ids=[
            "root",
            "read_object",
            "render",
            "render_first",
            "record",
            "current_revision",
            "integrate",
            "record_integration",
            "advance",
            "nesting_record",
        ],
    )
    def test_it_declines_what_needs_a_history_in_its_own_words(
        self, ask: Callable[[NoHistory], object], what: str
    ) -> None:
        with pytest.raises(EngineRefusal) as raised:
            ask(NO_HISTORY)
        assert str(raised.value) == f"this vault keeps no history, so {what}"
        assert (raised.value.cmd, raised.value.returncode) == ((), 1)
        assert "git" not in str(raised.value)


class TestTheBuilderDecides:
    """A root gets the git command line; "none found" gets the no-history engine."""

    @pytest.mark.small
    def test_a_root_gets_the_git_engine_and_none_gets_no_history(
        self, absent_dir: Path
    ) -> None:
        env = {"GIT_TERMINAL_PROMPT": "0"}
        with_root = GIT_COMMAND_LINE.engine(absent_dir, env)
        assert isinstance(with_root, GitCliEngine)
        assert with_root.keeps_history()
        assert GIT_COMMAND_LINE.engine(None) is NO_HISTORY
        assert GIT_COMMAND_LINE.engine(None, env) is NO_HISTORY

    @pytest.mark.small
    def test_the_strategy_hands_it_what_was_found(
        self, strategy: GitWriteStrategy, absent_dir: Path
    ) -> None:
        assert strategy._history(absent_dir) is NO_HISTORY
        strategy._git_root = absent_dir
        found = strategy._history(absent_dir)
        assert isinstance(found, GitCliEngine)
        assert found.root == absent_dir

    @pytest.mark.small
    def test_the_root_is_looked_for_once_from_the_first_written_file(
        self, absent_dir: Path, looked: list[Path]
    ) -> None:
        strategy = GitWriteStrategy(GitWriteSettings(token="t0k", push_delay_s=0))
        first = absent_dir / "deep" / "a.md"
        try:
            strategy(first, "", "write")
            strategy(absent_dir / "b.md", "", "write")
            strategy.on_write_batch(
                [(absent_dir / "c.md", "write", None, None)], "write"
            )
            assert strategy.sync_once(absent_dir) is False
            strategy.validate_startup(absent_dir)
            assert strategy.get_file_history(absent_dir, None, None, 5) == []
        finally:
            strategy.close()
        assert looked == [first]
        assert strategy._git_root is None

    @pytest.mark.small
    def test_a_store_given_its_folder_looks_from_it_at_once(
        self, strategy: GitWriteStrategy, absent_dir: Path, looked: list[Path]
    ) -> None:
        strategy(absent_dir / "deep" / "a.md", "", "write")
        assert looked == [absent_dir]

    @pytest.mark.medium
    def test_managed_mode_still_requires_a_repository(
        self, tmp_path: Path, looked: list[Path]
    ) -> None:
        (tmp_path / "x.md").write_text("x")
        bootstrap = RepoBootstrap(
            lock=threading.Lock(),
            token=None,
            username="u",
            repo_url="https://example.invalid/vault.git",
        )
        with pytest.raises(ConfigurationError) as raised:
            bootstrap.ensure_managed_repo(tmp_path)
        assert str(raised.value) == (
            "Managed mode requires SOURCE_DIR to be empty or a git repository: "
            f"{tmp_path}"
        )
        assert looked == [tmp_path]


@pytest.mark.small
class TestTheHistoryPolicy:
    """What ``query`` answers a vault without history, as it always did."""

    def test_a_history_listing_is_empty(self, absent_dir: Path) -> None:
        for path, is_dir in (
            (None, False),
            (absent_dir / "a.md", False),
            (absent_dir, True),
        ):
            assert (
                query.get_file_history(
                    None,
                    absent_dir,
                    path,
                    "1 week ago",
                    5,
                    token="t",
                    username="u",
                    is_dir=is_dir,
                )
                == []
            )

    def test_a_diff_is_empty_and_its_base_is_not_checked(
        self, absent_dir: Path
    ) -> None:
        note = absent_dir / "a.md"
        asks: dict[str, Any] = {"token": None, "username": "u"}
        assert query.get_file_diff(None, note, "nope", False, **asks) == ""
        assert query.get_file_diff(None, note, "nope", True, **asks) == []
        assert query.get_file_diff(None, note, None, False, "2020-01-01", **asks) == ""
        assert query.get_file_diff(None, note, None, True, "2020-01-01", **asks) == []
        assert query.get_file_diff(None, note, None, False, **asks) == ""
        assert query.require_diff_base(None, "nope", **asks) is None  # type: ignore[func-returns-value]

    def test_a_revision_read_is_refused_before_the_revision_is_looked_at(
        self, absent_dir: Path
    ) -> None:
        outside = absent_dir.parent / "elsewhere.md"
        for path, ref in ((absent_dir / "a.md", "abcd1234"), (outside, "not a sha!")):
            with pytest.raises(InvalidRequestError) as raised:
                query.get_file_at_ref(
                    None,
                    RevisionQuery(absent_dir, path, ref, 100),
                    token=None,
                    username="u",
                )
            assert str(raised.value) == _NOT_GIT_BACKED
        with pytest.raises(InvalidRequestError) as raised:
            query.absent_at_ref(
                None, absent_dir, "gone.md", "zz!", token="t", username="u"
            )
        assert str(raised.value) == _NOT_GIT_BACKED

    def test_no_revision_holds_what_a_write_replaces(self, absent_dir: Path) -> None:
        outside = absent_dir.parent / "elsewhere.md"
        for path in (absent_dir / "a.md", outside):
            assert (
                query.committed_revision(None, path, token=None, username="u") is None
            )


@pytest.mark.small
class TestTheStorePolicy:
    """What the strategy answers a vault without history, as it always did."""

    def test_a_write_says_so_at_debug_and_records_nothing(
        self,
        strategy: GitWriteStrategy,
        absent_dir: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        note = absent_dir / "a.md"
        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp.git"):
            strategy(note, "", "write", written_bytes=b"a")
            strategy.on_write_batch([(note, "write", None, None)], "write")
            strategy.flush()
        assert [(r.name, r.levelname, r.getMessage()) for r in caplog.records] == [
            (
                "markdown_vault_mcp.git.strategy",
                "DEBUG",
                f"git_repo_not_found path={note}",
            )
        ] * 2
        assert strategy._write_init_done is False
        assert strategy._push_pending is False
        assert strategy.sync_health() is None

    def test_startup_and_sync_do_nothing_and_log_nothing(
        self,
        strategy: GitWriteStrategy,
        absent_dir: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp.git"):
            strategy.validate_startup(absent_dir)
            assert strategy.sync_once(absent_dir) is False
            assert strategy.sync_once(absent_dir, timer_driven=True) is False
            strategy.start(repo_path=absent_dir, pull_interval_s=5)
        assert caplog.records == []
        assert strategy._pull_thread is None
        assert strategy._worktree_wanted is False
        assert strategy._worktree_checked is False
        assert strategy._bootstrap._version_checked is False
        assert strategy.sync_health() is None

    def test_its_history_reads_answer_as_the_policy_does(
        self, strategy: GitWriteStrategy, absent_dir: Path
    ) -> None:
        note = absent_dir / "a.md"
        assert strategy.get_file_history(absent_dir, note, None, 5) == []
        assert strategy.get_file_diff(absent_dir, note, "abcd1234", False) == ""
        assert strategy.get_file_diff(absent_dir, note, "abcd1234", True) == []
        strategy.require_diff_base(absent_dir, "abcd1234")
        assert strategy.committed_revision(absent_dir, note) is None
        with pytest.raises(InvalidRequestError) as read:
            strategy.get_file_at_ref(RevisionQuery(absent_dir, note, "abcd1234", 100))
        with pytest.raises(InvalidRequestError) as absent:
            strategy.absent_at_ref(absent_dir, "gone.md", "abcd1234")
        assert str(read.value) == str(absent.value) == _NOT_GIT_BACKED

    def test_a_disabled_pull_answers_before_any_engine(
        self, absent_dir: Path, looked: list[Path]
    ) -> None:
        del looked
        made = GitWriteStrategy(
            GitWriteSettings(enable_pull=False), repo_path=absent_dir
        )
        try:
            pulled = made.force_pull()
        finally:
            made.close()
        assert (pulled.applied, pulled.outcome) == (False, PULL_OUTCOME_PULL_DISABLED)
        assert (
            pulled.revision_before,
            pulled.revision_after,
            pulled.revisions_received,
        ) == ("", "", 0)


class TestTheForcedSyncAndTheHeadRead:
    """What a vault without history answers where it once ran git and failed."""

    @pytest.mark.small
    def test_the_head_read_says_there_is_no_revision(
        self,
        strategy: GitWriteStrategy,
        absent_dir: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        with (
            caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"),
            pytest.raises(NoHistoryError) as head,
        ):
            strategy.current_revision(absent_dir)
        assert (
            str(head.value) == "This vault keeps no history, so it is at no revision."
        )
        assert caplog.records == []

    @pytest.mark.medium
    def test_the_vault_has_no_head_and_logs_nothing(
        self,
        strategy: GitWriteStrategy,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        vault = Vault(source_dir=tmp_path, git_strategy=strategy)
        try:
            with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
                assert vault.current_revision() is None
                assert vault.reconcile_index_with_revision(source="test") == "current"
            assert [r.getMessage() for r in caplog.records] == []
        finally:
            vault.close()

    @pytest.mark.medium
    def test_a_head_that_cannot_be_read_is_still_logged(
        self,
        strategy: GitWriteStrategy,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        def unreadable(_root: Path) -> str:
            raise subprocess.CalledProcessError(128, ["engine"])

        monkeypatch.setattr(strategy, "current_revision", unreadable)
        vault = Vault(source_dir=tmp_path, git_strategy=strategy)
        try:
            with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp.vault"):
                assert vault.current_revision() is None
            assert [r.getMessage() for r in caplog.records] == [
                f"git_head_unreadable path={tmp_path}"
            ]
        finally:
            vault.close()

    @pytest.mark.small
    @pytest.mark.parametrize("dry_run", [False, True])
    def test_a_forced_pull_has_nothing_to_sync_with(
        self,
        strategy: GitWriteStrategy,
        caplog: pytest.LogCaptureFixture,
        dry_run: bool,
    ) -> None:
        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
            pulled = strategy.force_pull(dry_run=dry_run)
        assert pulled == PullResult(
            applied=False,
            revisions_received=0,
            revision_before="",
            revision_after="",
            outcome=PULL_OUTCOME_NO_HISTORY,
        )
        assert caplog.records == []
        assert strategy.sync_health() is None

    @pytest.mark.small
    @pytest.mark.parametrize("dry_run", [False, True])
    def test_a_forced_push_has_nothing_to_publish(
        self,
        strategy: GitWriteStrategy,
        caplog: pytest.LogCaptureFixture,
        dry_run: bool,
    ) -> None:
        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
            pushed = strategy.force_push(dry_run=dry_run)
        assert pushed == PushResult(
            applied=False,
            revisions_published=0,
            remote_revision_before="",
            remote_revision_after="",
            outcome=PUSH_OUTCOME_NO_HISTORY,
            hint="This vault keeps no history, so there is nothing to publish.",
        )
        assert caplog.records == []
        assert strategy.sync_health() is None
        assert strategy._worktree_checked is False

    @pytest.mark.small
    def test_a_forced_sync_still_needs_the_folder_it_was_built_with(
        self, looked: list[Path]
    ) -> None:
        made = GitWriteStrategy(GitWriteSettings(token="t0k", push_delay_s=0))
        try:
            for ask in (made.force_pull, made.force_push):
                with pytest.raises(RuntimeError, match="requires repo_path"):
                    ask()
        finally:
            made.close()
        assert looked == []


@pytest.mark.small
class TestThePushSchedulerAndStoredContent:
    """A push, a flush and the content kept apart ask the engine, not the root."""

    def test_nothing_is_pushed_and_nothing_is_said(
        self,
        strategy: GitWriteStrategy,
        absent_dir: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        pushed: list[Path] = []
        scheduler = strategy._push_scheduler
        scheduler._push = pushed.append
        scheduler._has_unpushed = lambda root: bool(pushed.append(root)) or True
        strategy._git_lfs = True
        strategy.validate_startup(absent_dir)
        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
            scheduler.schedule_push()
            scheduler.do_push()
            scheduler.do_push_safe(retry=True)
            scheduler.push_if_unpushed()
            strategy.flush()
            strategy._lfs_pull()
        assert pushed == []
        assert caplog.records == []
        assert strategy._push_pending is True
        assert strategy.sync_health() is None

    def test_a_found_root_is_what_the_push_is_given(
        self, strategy: GitWriteStrategy, absent_dir: Path
    ) -> None:
        pushed: list[Path] = []
        scheduler = strategy._push_scheduler
        scheduler._push = pushed.append
        scheduler._has_unpushed = lambda _root: True
        strategy._git_root = absent_dir
        scheduler.push_if_unpushed()
        scheduler.schedule_push()
        strategy.flush()
        assert pushed == [absent_dir, absent_dir]
        assert strategy._push_pending is False


class TestTheNestingGuard:
    """The guard's default asks the builder, and no history means nothing nested."""

    @pytest.mark.medium
    def test_it_guards_nothing_and_says_so_once(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr(engines_module, "_find_git_root", lambda _path: None)
        (tmp_path / "deep" / ".git").mkdir(parents=True)
        guard = SubmoduleGuard(tmp_path)
        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp.git"):
            assert guard.submodule_of(tmp_path / "deep" / "x.md") is None
            assert guard.submodule_of(tmp_path) is None
            guard.refuse(tmp_path / "deep", "path", "deep")
        assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
            (
                "INFO",
                f"submodule_guard_inactive source_dir={tmp_path.resolve()} "
                "reason=no_repository",
            )
        ]

    @pytest.mark.small
    def test_the_default_returns_what_the_builder_built_for_a_root(
        self, absent_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(engines_module, "_find_git_root", lambda path: path)
        found = history_through(GIT_COMMAND_LINE)(absent_dir)
        assert isinstance(found, GitCliEngine)
        assert found.root == absent_dir.resolve()
        monkeypatch.setattr(engines_module, "_find_git_root", lambda _path: None)
        assert history_through(GIT_COMMAND_LINE)(absent_dir) is None


@pytest.mark.small
def test_a_query_on_a_vault_in_no_repository_writes_no_credentials(
    absent_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """History, diff and breadcrumb queries create no credentials helper there."""
    from markdown_vault_mcp.git import query

    def refuse(*_args: object, **_kwargs: object) -> dict[str, str]:
        raise AssertionError("credentials were built for a vault with no history")

    monkeypatch.setattr(query, "git_env", refuse)
    note = absent_dir / "note.md"
    assert (
        query.get_file_history(
            None, absent_dir, note, None, 5, token="secret", username="u"
        )
        == []
    )
    assert query.committed_revision(None, note, token="secret", username="u") is None
