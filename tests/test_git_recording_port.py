"""The recording port: the git command-line engine, and the policy over any engine."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core._commit_scope import bound_folder_move
from markdown_vault_core._identity import Principal, bound_principal
from markdown_vault_core.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git._cli_engine import GitCliEngine
from markdown_vault_core.git._engine import (
    Accepted,
    EngineCommandError,
    EngineError,
    PendingChange,
    Signatory,
)
from markdown_vault_core.git._engines import NO_VERSION_CONTROL
from markdown_vault_core.git.strategy import (
    _CommitIdentity,
    _folder_subject_path,
    _record_batch,
    _record_write,
)
from markdown_vault_core.write_callback import WriteCallbackDispatcher
from tests.fixtures.git import _git_commit, _git_head, _run_git
from tests.fixtures.recording import ROOT, FakeRecorder, Revision, recording_store
from tests.fixtures.recording_contract import RecorderUnderTest, RecordingContract

if TYPE_CHECKING:
    from markdown_vault_core.types import WriteBatchItem

_SERVER = Signatory("Server", "server@example.com")
_IDENTITY = _CommitIdentity("Server", "server@example.com")


def _principal(name: str | None, email: str | None) -> Principal:
    return Principal(subject="u1", display_name=name, email=email, kind="human")


def _last(repo: Path) -> str:
    """Return the last commit's subject, author, committer and changes."""
    return _run_git(repo, "log", "-1", "--name-status", "--format=%s|%an <%ae>|%cn")


@pytest.mark.medium
class TestGitCliEngineKeepsTheContract(RecordingContract):
    """The git command line, on a real repository."""

    @pytest.fixture
    def subject(self, git_repo: Path) -> RecorderUnderTest:
        start = _git_head(git_repo)

        def revisions() -> list[Revision]:
            found = []
            for commit in _run_git(
                git_repo, "rev-list", "--reverse", f"{start}..HEAD"
            ).split():
                message, *people = _run_git(
                    git_repo, "log", "-1", "--format=%s%n%cn%n%ce%n%an%n%ae", commit
                ).splitlines()
                names = _run_git(
                    git_repo, "diff-tree", "--no-commit-id", "--name-only", "-r", commit
                ).splitlines()
                committer, author = Signatory(*people[:2]), Signatory(*people[2:])
                found.append(Revision(tuple(names), message, committer, author))
            return found

        return RecorderUnderTest(GitCliEngine(git_repo), revisions)


@pytest.mark.small
class TestFakeRecorderKeepsTheContract(RecordingContract):
    """The double the policy and the store are tested on."""

    @pytest.fixture
    def subject(self) -> RecorderUnderTest:
        engine = FakeRecorder(refuses=["refused.md"], empty=["never-there.md"])
        return RecorderUnderTest(engine, lambda: engine.revisions)


@pytest.mark.medium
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

    def test_a_move_from_an_unknown_path_differs_beside_an_unchanged_file(
        self, git_repo: Path
    ) -> None:
        engine = GitCliEngine(git_repo)
        _git_commit(git_repo, "same.md", "same\n", "same")
        (git_repo / "README.md").rename(git_repo / "moved.md")
        moved = engine.accept(PendingChange("move", git_repo / "moved.md"))
        unchanged = engine.accept(PendingChange("put", git_repo / "same.md"))
        assert moved is not None and unchanged is not None
        assert not engine.differs([unchanged])
        assert engine.differs([moved, unchanged])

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


def _items(*writes: tuple[str, str, str | None]) -> list[WriteBatchItem]:
    """Build batch items under ``/vault`` from ``(name, operation, old name)``."""
    return [
        (ROOT / name, operation, ROOT / old if old else None, None)  # type: ignore[misc]
        for name, operation, old in writes
    ]


@pytest.fixture
def git_log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    """Capture the git package's log at DEBUG."""
    caplog.set_level(logging.DEBUG, logger="markdown_vault_core.git")
    return caplog


@pytest.mark.small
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
        engine = FakeRecorder()
        path, op, old_path, _ = _items(("a.md", operation, old))[0]
        _record_write(engine, (path, op, old_path), _IDENTITY)
        assert engine.changes == [change]
        assert engine.revisions == [(("a.md",), subject, _SERVER, None)]
        assert f"git_committed path=a.md operation={operation}" in git_log.messages

    def test_the_author_is_named_only_when_it_is_someone_else(self) -> None:
        engine = FakeRecorder()
        write = (Path("/vault/a.md"), "write", None)
        for identity in (
            _CommitIdentity("Server", "server@example.com", "Ann", None),
            _CommitIdentity("Server", "server@example.com", None, "ann@example.com"),
            _CommitIdentity("Server", "server@example.com", "An<n>\n", "<a@x>\r"),
            _CommitIdentity("<Server>", "server@example.com", "Server", None),
            _CommitIdentity("Server", "server@example.com", "Server\n", None),
        ):
            _record_write(engine, write, identity)  # type: ignore[arg-type]
        assert [
            (committer, author) for _, _, committer, author in engine.revisions
        ] == [
            (_SERVER, Signatory("Ann", "server@example.com")),
            (_SERVER, Signatory("Server", "ann@example.com")),
            (_SERVER, Signatory("Ann", "a@x")),
            (Signatory("<Server>", "server@example.com"), None),
            (_SERVER, None),
        ]

    def test_a_path_not_below_the_root_is_named_in_full(self) -> None:
        """A vault reached through a symbolic link has such paths."""
        engine = FakeRecorder()
        new, old = Path("/link/a.md"), Path("/link/b.md")
        _record_write(engine, (new, "write", None), _IDENTITY)
        _record_write(engine, (new, "rename", old), _IDENTITY)
        assert [revision.message for revision in engine.revisions] == [
            "write: /link/a.md",
            "rename: /link/b.md -> /link/a.md",
        ]

    def test_a_write_with_nothing_to_record_or_no_change_is_skipped(
        self, git_log: pytest.LogCaptureFixture
    ) -> None:
        nothing = FakeRecorder(empty=["a.md"])
        _record_write(nothing, (Path("/vault/a.md"), "rename", None), _IDENTITY)
        same = FakeRecorder(differs=False)
        _record_write(same, (Path("/vault/a.md"), "write", None), _IDENTITY)
        assert nothing.revisions == same.revisions == []
        assert git_log.messages == [
            "git_stage_rename_noop path=/vault/a.md",
            "git_nothing_staged path=a.md operation=write",
        ]

    def test_a_single_write_lets_the_failure_out(self) -> None:
        engine = FakeRecorder(refuses=["a.md"])
        with pytest.raises(EngineError, match="cannot take on"):
            _record_write(engine, (Path("/vault/a.md"), "write", None), _IDENTITY)

    def test_a_batch_is_one_revision_without_the_item_that_failed(
        self, git_log: pytest.LogCaptureFixture
    ) -> None:
        engine = FakeRecorder(refuses=["bad.md"], empty=["gone.md"])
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
        nothing = FakeRecorder(empty=["a.md"], refuses=["b.md"])
        _record_batch(nothing, items, "tool", _IDENTITY)
        same = FakeRecorder(differs=False)
        _record_batch(same, items, "tool", _IDENTITY)
        assert nothing.revisions == same.revisions == []
        assert git_log.messages[-3:] == [
            "git_stage_failed path=/vault/b.md op=rename",
            "git_batch_nothing_staged tool=tool count=2",
            "git_batch_no_diff tool=tool",
        ]

    def test_a_sole_primary_path_names_the_batch(self) -> None:
        engine = FakeRecorder()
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
        engine = FakeRecorder(refuses=["bad.md"])
        items = _items(("a.md", "write", None), ("bad.md", "write", None))
        _record_batch(engine, items, "tool", _IDENTITY)
        assert engine.revisions == [(("a.md",), "tool: 1 file", _SERVER, None)]

    @pytest.mark.parametrize(
        ("names", "expected"),
        [
            (None, "write: 2 files"),
            (("note.md", "index.md"), "write: 2 files"),
            (("index.md",), "write: index.md"),
            ((), "write: 2 files"),
            (("missing.md",), "write: 2 files"),
            (("missing.md", "note.md"), "write: 2 files"),
        ],
    )
    def test_the_subject_follows_what_was_marked_primary_not_a_reserved_name(
        self, names: tuple[str, ...] | None, expected: str
    ) -> None:
        engine = FakeRecorder(refuses=["missing.md"])
        items = _items(
            ("missing.md", "write", None),
            ("note.md", "write", None),
            ("index.md", "write", None),
        )
        primary = None if names is None else frozenset(ROOT / name for name in names)
        _record_batch(engine, items, "write", _IDENTITY, primary)
        assert engine.revisions == [
            (("note.md", "index.md"), expected, _SERVER, None),
        ]

    @pytest.mark.parametrize(
        ("tool", "old", "new", "subject"),
        [
            ("move_folder", "old", "new", "move_folder: old -> new"),
            ("custom_move", "a", "archive ", 'custom_move: a -> "archive "'),
            (
                "move_folder",
                "a\n\nsource",
                "b\tdest",
                'move_folder: "a\\n\\nsource" -> "b\\tdest"',
            ),
        ],
    )
    def test_a_folder_move_names_its_roots(
        self, tool: str, old: str, new: str, subject: str
    ) -> None:
        engine = FakeRecorder()
        items = _items((f"{new}/a.md", "rename", f"{old}/a.md"))
        with bound_folder_move((ROOT / old, ROOT / new)):
            _record_batch(engine, items, tool, _IDENTITY)
        assert engine.revisions == [(("a.md",), subject, _SERVER, None)]

    def test_a_one_item_batch_is_named_after_its_path(self) -> None:
        engine = FakeRecorder()
        _record_batch(engine, _items(("a.md", "write", None)), "tool", _IDENTITY)
        assert engine.revisions == [(("a.md",), "write: a.md", _SERVER, None)]


@pytest.mark.small
@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("a\n\nsource", '"a\\n\\nsource"'),
        ("b\tdest", '"b\\tdest"'),
        ("archive ", '"archive "'),
        ("a\u0085source", '"a\\u0085source"'),
        ("b\u2028dest", '"b\\u2028dest"'),
        ("b\u2029dest", '"b\\u2029dest"'),
        ("café", "café"),
    ],
)
def test_folder_move_escapes_unusual_subject_paths(name: str, expected: str) -> None:
    """Folder subject names stay identifiable on one line."""
    assert _folder_subject_path(Path(name)) == expected


@pytest.mark.small
class TestTheStore:
    """What the store itself decides around a recording."""

    def test_a_failed_batch_is_logged_on_one_line_with_the_token_redacted(
        self, git_log: pytest.LogCaptureFixture
    ) -> None:
        failure = EngineCommandError(["git", "commit"], 128, "fatal: s3cret\n  why\n")
        store = recording_store(FakeRecorder(failure=failure), token="s3cret")
        items = _items(("a.md", "write", None), ("b.md", "write", None))
        store.on_write_batch(items, "tool")
        assert "git_batch_failed tool=tool files=2 error=fatal: *** why" in (
            git_log.messages
        )

    def test_a_failed_write_is_logged_with_its_command(
        self, git_log: pytest.LogCaptureFixture
    ) -> None:
        failure = EngineCommandError(["git", "commit"], 128, "fatal: s3cret")
        store = recording_store(FakeRecorder(failure=failure), token="s3cret")
        store(ROOT / "a.md", "", "write")
        assert (
            "git_operation_failed path=/vault/a.md operation=write "
            "command=['git', 'commit'] returncode=128 error=fatal: ***"
        ) in git_log.messages

    def test_an_empty_batch_and_a_closed_store_record_nothing(self) -> None:
        engine = FakeRecorder()
        store = recording_store(engine)
        items = _items(("a.md", "write", None))
        store.on_write_batch([], "write")
        assert engine.changes == []
        store.on_write_batch(items, "write")
        assert len(engine.changes) == 1
        store.close()
        store.on_write_batch(items, "write")
        assert len(engine.changes) == 1

    def test_a_closed_store_records_no_single_write(self) -> None:
        engine = FakeRecorder()
        store = recording_store(engine)
        store.close()
        store(ROOT / "a.md", "", "write")
        assert engine.changes == []

    def test_a_write_without_a_history_is_skipped(
        self, git_log: pytest.LogCaptureFixture
    ) -> None:
        store = GitWriteStrategy(GitWriteSettings(engines=NO_VERSION_CONTROL))
        store(ROOT / "a.md", "", "write")
        store.on_write_batch(_items(("b.md", "write", None)), "write")
        assert git_log.messages == [
            "git_repo_not_found path=/vault/a.md",
            "git_repo_not_found path=/vault/b.md",
        ]

    @pytest.mark.parametrize(
        ("principal", "author"),
        [
            (None, None),
            (_principal(None, None), None),
            (_principal("Ann", None), Signatory("Ann", "server@example.com")),
            (
                _principal(None, "ann@example.com"),
                Signatory("Server", "ann@example.com"),
            ),
            (
                _principal("Ann", "ann@example.com"),
                Signatory("Ann", "ann@example.com"),
            ),
        ],
    )
    def test_who_wrote_is_the_author_and_the_server_the_committer(
        self, principal: Principal | None, author: Signatory | None
    ) -> None:
        """What a principal leaves out comes from the configured identity (#1160)."""
        engine = FakeRecorder()
        store = recording_store(
            engine, commit_name=_SERVER.name, commit_email=_SERVER.email
        )
        store(ROOT / "a.md", "", "write", principal=principal)
        store.on_write_batch([(ROOT / "b.md", "write", None, principal)], "write")
        assert engine.revisions == [
            (("a.md",), "write: a.md", _SERVER, author),
            (("b.md",), "write: b.md", _SERVER, author),
        ]


@pytest.mark.medium
def test_the_dispatcher_tells_the_store_who_wrote_and_what_moved() -> None:
    """The store runs on the dispatcher's thread, which has no request (#1218)."""
    engine = FakeRecorder()
    store = recording_store(
        engine, commit_name=_SERVER.name, commit_email=_SERVER.email
    )
    dispatcher = WriteCallbackDispatcher(store)
    try:
        with bound_principal(_principal("Ann", "ann@example.com")):
            dispatcher.fire(ROOT / "a.md", "", "rename", old_path=ROOT / "b.md")
    finally:
        dispatcher.close()
        store.close()
    assert engine.changes == [PendingChange("move", ROOT / "a.md", ROOT / "b.md")]
    assert engine.revisions == [
        (
            ("a.md",),
            "rename: b.md -> a.md",
            _SERVER,
            Signatory("Ann", "ann@example.com"),
        )
    ]
