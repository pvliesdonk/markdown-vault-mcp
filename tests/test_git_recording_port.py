"""The recording port: the git command-line engine, and the policy over any engine."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp._commit_scope import bound_folder_move
from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.git import strategy as strategy_module
from markdown_vault_mcp.git._cli_engine import GitCliEngine
from markdown_vault_mcp.git._engine import (
    Accepted,
    EngineCommandError,
    EngineError,
    PendingChange,
    Signatory,
)
from markdown_vault_mcp.git.strategy import (
    _CommitIdentity,
    _record_batch,
    _record_write,
)
from tests.fixtures.git import _git_commit, _git_head, _run_git

if TYPE_CHECKING:
    from collections.abc import Sequence

    from markdown_vault_mcp.types import WriteBatchItem

_SERVER = Signatory("Server", "server@example.com")
_IDENTITY = _CommitIdentity("Server", "server@example.com")


def _last(repo: Path) -> str:
    """Return the last commit's subject, author, committer and changes."""
    return _run_git(repo, "log", "-1", "--name-status", "--format=%s|%an <%ae>|%cn")


def _start_merge(repo: Path) -> None:
    """Leave *repo* in a merge whose one conflict is resolved and staged."""
    _git_commit(repo, "shared.md", "base\n", "base")
    _run_git(repo, "checkout", "-q", "-b", "side")
    _git_commit(repo, "shared.md", "side\n", "side")
    _run_git(repo, "checkout", "-q", "-")
    _git_commit(repo, "shared.md", "main\n", "main")
    with pytest.raises(Exception, match="merge"):
        _run_git(repo, "merge", "side")
    (repo / "shared.md").write_text("resolved\n")
    _run_git(repo, "add", "shared.md")


class TestGitCliEngineRecording:
    """Each recording operation, against a real repository."""

    def test_a_put_is_accepted_and_recorded(self, git_repo: Path) -> None:
        engine = GitCliEngine(git_repo)
        note = git_repo / "note.md"
        note.write_text("note\n")
        receipt = engine.accept(PendingChange("put", note))
        assert receipt is not None and not receipt.everything
        assert engine.differs([receipt])
        engine.record([receipt], "write: note.md", _SERVER)
        assert _last(git_repo) == (
            "write: note.md|Server <server@example.com>|Server\n\nA\tnote.md\n"
        )
        assert not engine.differs([receipt])

    def test_a_remove_is_recorded_under_its_author(self, git_repo: Path) -> None:
        engine = GitCliEngine(git_repo)
        (git_repo / "README.md").unlink()
        receipt = engine.accept(PendingChange("remove", git_repo / "README.md"))
        assert receipt is not None
        engine.record([receipt], "delete", _SERVER, Signatory("Ann", "ann@example.com"))
        assert (
            _last(git_repo) == "delete|Ann <ann@example.com>|Server\n\nD\tREADME.md\n"
        )

    def test_a_move_takes_on_both_paths(self, git_repo: Path) -> None:
        engine = GitCliEngine(git_repo)
        old, new = git_repo / "README.md", git_repo / "moved.md"
        old.rename(new)
        receipt = engine.accept(PendingChange("move", new, old))
        assert receipt is not None and len(receipt.handle) == 2
        engine.record([receipt], "rename", _SERVER)
        assert "R100\tREADME.md\tmoved.md" in _last(git_repo)

    def test_a_move_from_an_unknown_path_takes_on_everything(
        self, git_repo: Path
    ) -> None:
        engine = GitCliEngine(git_repo)
        _git_commit(git_repo, "bystander.md", "one\n", "bystander")
        (git_repo / "bystander.md").write_text("two\n")
        (git_repo / "README.md").rename(git_repo / "moved.md")
        receipt = engine.accept(PendingChange("move", git_repo / "moved.md"))
        assert receipt == Accepted((), everything=True)
        assert engine.differs([receipt])
        engine.record([receipt], "rename", _SERVER)
        assert _last(git_repo) == (
            "rename|Server <server@example.com>|Server\n\n"
            "M\tbystander.md\nR100\tREADME.md\tmoved.md\n"
        )

    def test_a_move_between_excluded_paths_is_nothing_to_record(
        self, git_repo: Path
    ) -> None:
        _git_commit(git_repo, ".gitignore", "cache/\n", "ignore")
        cache = git_repo / "cache"
        cache.mkdir()
        (cache / "new.md").write_text("x\n")
        change = PendingChange("move", cache / "new.md", cache / "old.md")
        assert GitCliEngine(git_repo).accept(change) is None

    def test_a_change_git_refuses_fails_with_its_account(self, git_repo: Path) -> None:
        _run_git(git_repo, "config", "filter.broken.clean", "false")
        _run_git(git_repo, "config", "filter.broken.required", "true")
        (git_repo / ".gitattributes").write_text("*.md filter=broken\n")
        (git_repo / "note.md").write_text("x\n")
        with pytest.raises(EngineCommandError) as raised:
            GitCliEngine(git_repo).accept(PendingChange("put", git_repo / "note.md"))
        failure = raised.value
        assert isinstance(failure, EngineError)
        assert failure.cmd == [
            *("git", "-C", str(git_repo), "hash-object", "-w"),
            *("--path=note.md", "--stdin"),
        ]
        assert failure.returncode == 128
        assert "clean filter 'broken' failed" in (failure.stderr or "")

    def test_identical_content_does_not_differ(self, git_repo: Path) -> None:
        engine = GitCliEngine(git_repo)
        _git_commit(git_repo, "bystander.md", "one\n", "bystander")
        (git_repo / "bystander.md").write_text("staged\n")
        _run_git(git_repo, "add", "bystander.md")
        receipt = engine.accept(PendingChange("put", git_repo / "README.md"))
        assert receipt is not None
        assert not engine.differs([receipt])

    def test_recording_leaves_other_staged_work_alone(self, git_repo: Path) -> None:
        engine = GitCliEngine(git_repo)
        _git_commit(git_repo, "bystander.md", "one\n", "bystander")
        (git_repo / "bystander.md").write_text("staged\n")
        _run_git(git_repo, "add", "bystander.md")
        (git_repo / "note.md").write_text("note\n")
        receipt = engine.accept(PendingChange("put", git_repo / "note.md"))
        assert receipt is not None
        engine.record([receipt], "write", _SERVER)
        assert _last(git_repo).endswith("\n\nA\tnote.md\n")
        assert _run_git(git_repo, "status", "--porcelain") == "M  bystander.md\n"

    def test_recording_fails_during_a_merge(self, git_repo: Path) -> None:
        engine = GitCliEngine(git_repo)
        _start_merge(git_repo)
        head = _git_head(git_repo)
        (git_repo / "note.md").write_text("note\n")
        receipt = engine.accept(PendingChange("put", git_repo / "note.md"))
        assert receipt is not None
        with pytest.raises(EngineCommandError) as raised:
            engine.record([receipt], "write", _SERVER)
        assert "a merge is in progress" in (raised.value.stderr or "")
        assert _git_head(git_repo) == head
        assert (git_repo / ".git" / "MERGE_HEAD").exists()


class _FakeEngine:
    """A recording engine with no git behind it."""

    def __init__(
        self,
        *,
        refuses: Sequence[str] = (),
        empty: Sequence[str] = (),
        differs: bool = True,
    ) -> None:
        self.root = Path("/vault")
        self._refuses = refuses
        self._empty = empty
        self._differs = differs
        self.changes: list[PendingChange] = []
        self.revisions: list[
            tuple[tuple[str, ...], str, Signatory, Signatory | None]
        ] = []

    def accept(self, change: PendingChange) -> Accepted | None:
        self.changes.append(change)
        if change.path.name in self._refuses:
            raise EngineError(f"cannot take on {change.path.name}")
        if change.path.name in self._empty:
            return None
        return Accepted((change.path.name,))

    def differs(self, accepted: Sequence[Accepted]) -> bool:
        assert accepted
        return self._differs

    def record(
        self,
        accepted: Sequence[Accepted],
        message: str,
        committer: Signatory,
        author: Signatory | None = None,
    ) -> None:
        names = tuple(name for receipt in accepted for name in receipt.handle)
        self.revisions.append((names, message, committer, author))


def _items(*writes: tuple[str, str, str | None]) -> list[WriteBatchItem]:
    """Build batch items under ``/vault`` from ``(name, operation, old name)``."""
    root = Path("/vault")
    return [
        (root / name, operation, root / old if old else None, None)  # type: ignore[misc]
        for name, operation, old in writes
    ]


@pytest.fixture
def git_log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    """Capture the git package's log at DEBUG."""
    caplog.set_level(logging.DEBUG, logger="markdown_vault_mcp.git")
    return caplog


class TestRecordingPolicy:
    """What a tool call records, decided over an engine that is not git."""

    @pytest.mark.parametrize(
        ("operation", "old", "change", "subject"),
        [
            ("write", None, PendingChange("put", Path("/vault/a.md")), "write: a.md"),
            ("edit", None, PendingChange("put", Path("/vault/a.md")), "edit: a.md"),
            (
                "delete",
                None,
                PendingChange("remove", Path("/vault/a.md")),
                "delete: a.md",
            ),
            (
                "rename",
                "b.md",
                PendingChange("move", Path("/vault/a.md"), Path("/vault/b.md")),
                "rename: b.md -> a.md",
            ),
            (
                "rename",
                None,
                PendingChange("move", Path("/vault/a.md")),
                "rename: a.md",
            ),
        ],
    )
    def test_a_write_is_one_revision_named_after_its_path(
        self,
        git_log: pytest.LogCaptureFixture,
        operation: str,
        old: str | None,
        change: PendingChange,
        subject: str,
    ) -> None:
        engine = _FakeEngine()
        path, op, old_path, _ = _items(("a.md", operation, old))[0]
        _record_write(engine, (path, op, old_path), _IDENTITY)
        assert engine.changes == [change]
        assert engine.revisions == [(("a.md",), subject, _SERVER, None)]
        assert f"git_committed path=a.md operation={operation}" in git_log.messages

    def test_the_author_is_named_only_when_it_is_someone_else(self) -> None:
        engine = _FakeEngine()
        write = (Path("/vault/a.md"), "write", None)
        for identity in (
            _CommitIdentity("Server", "server@example.com", "Ann", None),
            _CommitIdentity("Server", "server@example.com", "An<n>\n", "a@x"),
            _CommitIdentity("<Server>", "server@example.com", "Server", None),
        ):
            _record_write(engine, write, identity)  # type: ignore[arg-type]
        assert [
            (committer, author) for _, _, committer, author in engine.revisions
        ] == [
            (_SERVER, Signatory("Ann", "server@example.com")),
            (_SERVER, Signatory("Ann", "a@x")),
            (Signatory("<Server>", "server@example.com"), None),
        ]

    def test_a_write_with_nothing_to_record_or_no_change_is_skipped(
        self, git_log: pytest.LogCaptureFixture
    ) -> None:
        nothing = _FakeEngine(empty=["a.md"])
        _record_write(nothing, (Path("/vault/a.md"), "rename", None), _IDENTITY)
        same = _FakeEngine(differs=False)
        _record_write(same, (Path("/vault/a.md"), "write", None), _IDENTITY)
        assert nothing.revisions == same.revisions == []
        assert git_log.messages == [
            "git_stage_rename_noop path=/vault/a.md",
            "git_nothing_staged path=a.md operation=write",
        ]

    def test_a_single_write_lets_the_failure_out(self) -> None:
        engine = _FakeEngine(refuses=["a.md"])
        with pytest.raises(EngineError, match="cannot take on"):
            _record_write(engine, (Path("/vault/a.md"), "write", None), _IDENTITY)

    def test_a_batch_is_one_revision_without_the_item_that_failed(
        self, git_log: pytest.LogCaptureFixture
    ) -> None:
        engine = _FakeEngine(refuses=["bad.md"], empty=["gone.md"])
        items = _items(
            ("a.md", "write", None),
            ("bad.md", "write", None),
            ("gone.md", "rename", "was.md"),
            ("b.md", "delete", None),
        )
        _record_batch(engine, items, "tool", _IDENTITY)
        assert [change.kind for change in engine.changes] == [
            "put",
            "put",
            "move",
            "remove",
        ]
        assert engine.revisions == [(("a.md", "b.md"), "tool: 2 files", _SERVER, None)]
        failed = [r for r in git_log.records if r.msg.startswith("git_stage_failed")]
        assert [r.getMessage() for r in failed] == [
            "git_stage_failed path=/vault/bad.md op=write"
        ]
        assert failed[0].exc_info is not None
        assert git_log.messages[-1] == "git_batch_committed tool=tool files=2"

    def test_a_batch_with_nothing_accepted_or_no_change_is_skipped(
        self, git_log: pytest.LogCaptureFixture
    ) -> None:
        items = _items(("a.md", "rename", "x.md"), ("b.md", "rename", "y.md"))
        nothing = _FakeEngine(empty=["a.md", "b.md"])
        _record_batch(nothing, items, "tool", _IDENTITY)
        same = _FakeEngine(differs=False)
        _record_batch(same, items, "tool", _IDENTITY)
        assert nothing.revisions == same.revisions == []
        assert git_log.messages[-3:] == [
            "git_stage_rename_noop path=/vault/b.md",
            "git_batch_nothing_staged tool=tool count=2",
            "git_batch_no_diff tool=tool",
        ]

    def test_a_sole_primary_path_names_the_batch(self) -> None:
        engine = _FakeEngine()
        items = _items(
            ("a.md", "rename", "old.md"),
            ("a.md", "write", None),
            ("log.md", "write", None),
        )
        primary = frozenset({Path("/vault/a.md")})
        _record_batch(engine, items, "rename", _IDENTITY, primary)
        assert engine.revisions == [
            (("a.md", "a.md", "log.md"), "rename: old.md -> a.md", _SERVER, None)
        ]

    def test_one_item_left_of_several_counts_one_file(self) -> None:
        engine = _FakeEngine(refuses=["bad.md"])
        items = _items(("a.md", "write", None), ("bad.md", "write", None))
        _record_batch(engine, items, "tool", _IDENTITY)
        assert engine.revisions == [(("a.md",), "tool: 1 file", _SERVER, None)]

    def test_a_folder_move_names_its_roots(self) -> None:
        engine = _FakeEngine()
        items = _items(("new/a.md", "rename", "old/a.md"))
        with bound_folder_move((Path("/vault/old"), Path("/vault/new"))):
            _record_batch(engine, items, "move_folder", _IDENTITY)
        assert engine.revisions == [
            (("a.md",), "move_folder: old -> new", _SERVER, None)
        ]

    def test_a_one_item_batch_is_named_after_its_path(self) -> None:
        engine = _FakeEngine()
        _record_batch(engine, _items(("a.md", "write", None)), "tool", _IDENTITY)
        assert engine.revisions == [(("a.md",), "write: a.md", _SERVER, None)]


class TestStrategyReportsAnEngineFailure:
    """The strategy logs an engine's failed command as it logs git's."""

    def test_a_failed_batch_is_logged_with_the_token_redacted(
        self,
        git_repo: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_log: pytest.LogCaptureFixture,
    ) -> None:
        def fail(*_args: object) -> None:
            raise EngineCommandError(["git", "commit"], 128, "fatal: s3cret")

        monkeypatch.setattr(strategy_module, "_record_batch", fail)
        strategy = GitWriteStrategy(
            GitWriteSettings(
                token="s3cret", enable_pull=False, enable_push=False, git_lfs=False
            )
        )
        try:
            strategy.on_write_batch([(git_repo / "a.md", "write", None, None)], "tool")
            strategy(git_repo / "a.md", "", "write")
        finally:
            strategy.close()
        assert "git_batch_failed tool=tool files=1 error=fatal: ***" in git_log.messages

    def test_a_failed_write_is_logged_with_its_command(
        self,
        git_repo: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_log: pytest.LogCaptureFixture,
    ) -> None:
        def fail(*_args: object, **_kwargs: object) -> None:
            raise EngineCommandError(["git", "commit"], 128, "fatal: s3cret")

        monkeypatch.setattr(strategy_module, "_stage_and_commit", fail)
        strategy = GitWriteStrategy(
            GitWriteSettings(
                token="s3cret", enable_pull=False, enable_push=False, git_lfs=False
            )
        )
        try:
            strategy(git_repo / "a.md", "", "write")
        finally:
            strategy.close()
        assert (
            f"git_operation_failed path={git_repo / 'a.md'} operation=write "
            "command=['git', 'commit'] returncode=128 error=fatal: ***"
        ) in git_log.messages
