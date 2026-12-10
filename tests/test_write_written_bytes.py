"""The bytes a write stored travel with it to a callback that asked (#2726)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_mcp import write_callback as write_callback_module
from markdown_vault_mcp._commit_scope import bound_commit_scope
from markdown_vault_mcp.git._cli_engine import GitCliEngine
from markdown_vault_mcp.git._engine import Accepted, PendingChange, Signatory
from markdown_vault_mcp.git._engines import GitCommandLine
from markdown_vault_mcp.git.strategy import (
    GitWriteSettings,
    GitWriteStrategy,
    _CommitIdentity,
    _record_batch,
    _record_write,
    _WrittenItem,
)
from markdown_vault_mcp.managers._write_notifier import WriteNotifier
from markdown_vault_mcp.vault import Vault, VaultSettings
from markdown_vault_mcp.write_callback import WriteCallbackDispatcher

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from markdown_vault_mcp.types import WriteBatchItem

_IDENTITY = _CommitIdentity("Server", "server@example.com")
_PNG = b"\x89PNG\xff\xfe\x00\r\n"


class _Asking:
    """A write callback that opted into old paths and written bytes."""

    accepts_old_path = True
    accepts_written_bytes = True

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, str | None, bytes | None]] = []

    def __call__(
        self,
        path: Path,
        content: str,
        operation: str,
        *,
        old_path: Path | None = None,
        written_bytes: bytes | None = None,
    ) -> None:
        self.calls.append(
            (path.name, content, operation, old_path and old_path.name, written_bytes)
        )

    def stored(self, name: str, operation: str) -> bytes | None:
        """Return the bytes of the one *operation* reported for *name*."""
        (found,) = [c[4] for c in self.calls if (c[0], c[2]) == (name, operation)]
        return found


class _Batching(_Asking):
    """The same callback, taking a tool call's writes at once."""

    accepts_batch = True

    def __init__(self) -> None:
        super().__init__()
        self.batches: list[tuple[list[str], dict[str, Any]]] = []

    def on_write_batch(
        self, items: Sequence[WriteBatchItem], tool_name: str, **extra: Any
    ) -> None:
        del tool_name
        self.batches.append(([item[0].name for item in items], extra))


def _vault(root: Path, callback: Any) -> Vault:
    """Open a writable vault over *root* that reports writes to *callback*."""
    vault = Vault(
        source_dir=root / "vault",
        settings=VaultSettings(
            read_only=False,
            index_path=root / "index.db",
            state_path=root / "state",
            attachment_extensions=["png"],
        ),
        on_write=callback,
    )
    vault.index.build_index()
    return vault


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """A vault folder with one note that has a byte-order mark and CRLF."""
    root = tmp_path / "vault"
    (root / "notes").mkdir(parents=True)
    (root / "notes" / "crlf.md").write_bytes(b"\xef\xbb\xbfone\r\n[t](target.md)\r\n")
    (root / "notes" / "target.md").write_text("target\n", encoding="utf-8")
    (root / "notes" / "self.md").write_bytes(
        b"\xef\xbb\xbfself\r\n[me](self.md) [[notes/self]]\r\n"
    )
    (root / "notes" / "plain.md").write_text("plain\n", encoding="utf-8")
    (root / "notes" / "pic.png").write_bytes(_PNG)
    (root / "outside.md").write_text("[t](notes/target.md)\n", encoding="utf-8")
    return root


@pytest.fixture
def asking(tmp_path: Path, source: Path) -> Iterator[tuple[Vault, _Asking, Path]]:
    """A vault whose callback asked for written bytes, and its folder."""
    callback = _Asking()
    vault = _vault(tmp_path, callback)
    try:
        yield vault, callback, source
    finally:
        vault.close()


def _drain(vault: Vault) -> None:
    assert vault._write_callback.drain(timeout=10) is True


class TestBytesEqualTheFile:
    """What an opted-in callback receives is what the write left on disk."""

    def test_a_note_write_carries_non_ascii_and_crlf_as_stored(
        self, asking: tuple[Vault, _Asking, Path]
    ) -> None:
        vault, callback, source = asking
        vault.writer.write("new.md", "héllo ✓\r\nline\n")
        _drain(vault)
        stored = callback.stored("new.md", "write")
        assert stored == (source / "new.md").read_bytes()
        assert stored is not None
        assert b"\r\n" in stored
        assert "héllo ✓".encode() in stored

    def test_an_edit_and_an_append_carry_the_new_bytes(
        self, asking: tuple[Vault, _Asking, Path]
    ) -> None:
        vault, callback, source = asking
        vault.writer.edit("notes/plain.md", "plain", "pläin")
        _drain(vault)
        edited = callback.calls[-1]
        assert edited[:3] == ("plain.md", "pläin\n", "edit")
        assert edited[4] == (source / "notes/plain.md").read_bytes()
        vault.writer.append("notes/plain.md", "more ✓\n")
        _drain(vault)
        assert callback.calls[-1][4] == (source / "notes/plain.md").read_bytes()
        assert callback.calls[-1][4] != edited[4]

    def test_an_attachment_write_carries_bytes_that_are_not_text(
        self, asking: tuple[Vault, _Asking, Path]
    ) -> None:
        vault, callback, source = asking
        vault.writer.write_attachment("new.png", _PNG)
        _drain(vault)
        assert callback.calls == [("new.png", "", "write", None, _PNG)]
        assert (source / "new.png").read_bytes() == _PNG

    def test_an_empty_attachment_carries_empty_bytes_not_none(
        self, asking: tuple[Vault, _Asking, Path]
    ) -> None:
        vault, callback, _source = asking
        vault.writer.write_attachment("empty.png", b"")
        _drain(vault)
        assert callback.calls[-1][4] == b""

    def test_a_delete_carries_none(self, asking: tuple[Vault, _Asking, Path]) -> None:
        vault, callback, _source = asking
        vault.writer.delete("notes/plain.md")
        vault.writer.delete("notes/pic.png")
        _drain(vault)
        assert callback.calls == [
            ("plain.md", "", "delete", None, None),
            ("pic.png", "", "delete", None, None),
        ]

    def test_a_move_that_changes_nothing_carries_none(
        self, asking: tuple[Vault, _Asking, Path]
    ) -> None:
        vault, callback, source = asking
        vault.writer.rename("notes/crlf.md", "notes/moved.md", update_links=True)
        vault.writer.rename("notes/pic.png", "notes/pic2.png")
        _drain(vault)
        # The text is read back without the mark and the carriage returns;
        # the file still holds them, and no bytes are claimed for it.
        assert callback.calls == [
            ("moved.md", "one\n[t](target.md)\n", "rename", "crlf.md", None),
            ("pic2.png", "", "rename", "pic.png", None),
        ]
        assert (source / "notes/moved.md").read_bytes().startswith(b"\xef\xbb\xbfone\r")

    def test_a_rename_that_rewrites_links_carries_the_rewritten_bytes(
        self, asking: tuple[Vault, _Asking, Path]
    ) -> None:
        vault, callback, source = asking
        vault.writer.rename("notes/target.md", "notes/goal.md", update_links=True)
        _drain(vault)
        assert callback.stored("goal.md", "rename") is None
        for name, path in (("crlf.md", "notes/crlf.md"), ("outside.md", "outside.md")):
            stored = callback.stored(name, "edit")
            assert stored == (source / path).read_bytes()
            assert stored is not None
            assert b"goal.md" in stored

    def test_a_renamed_note_whose_own_links_are_rewritten_carries_its_bytes(
        self, asking: tuple[Vault, _Asking, Path]
    ) -> None:
        vault, callback, source = asking
        vault.writer.rename("notes/self.md", "notes/own.md", update_links=True)
        _drain(vault)
        stored = callback.stored("own.md", "rename")
        assert stored == (source / "notes/own.md").read_bytes()
        assert stored is not None
        assert b"own" in stored
        # The rewrite stores no mark and no carriage returns, and the text
        # the callback is handed agrees with the bytes this once.
        assert callback.calls == [
            ("own.md", stored.decode(), "rename", "self.md", stored)
        ]

    def test_a_folder_move_carries_bytes_only_for_what_it_rewrote(
        self, asking: tuple[Vault, _Asking, Path]
    ) -> None:
        vault, callback, source = asking
        vault.writer.move_folder("notes", "kept/far/away")
        _drain(vault)
        moved = source / "kept/far/away"
        assert callback.stored("plain.md", "rename") is None
        assert callback.stored("pic.png", "rename") is None
        assert (moved / "pic.png").read_bytes() == _PNG
        assert callback.stored("outside.md", "edit") == (
            (source / "outside.md").read_bytes()
        )
        stored = callback.stored("self.md", "rename")
        assert stored == (moved / "self.md").read_bytes()
        assert stored is not None
        assert b"kept/far/away/self" in stored


def test_a_log_repair_carries_the_retained_and_the_repaired_bytes(
    tmp_path: Path,
) -> None:
    """Both files a log repair writes are reported with the bytes they hold."""
    stacked = Path("tests/fixtures/okf_log_repair/stacked.md.txt").read_bytes()
    (tmp_path / "vault").mkdir()
    (tmp_path / "vault" / "log.md").write_bytes(stacked)
    callback = _Asking()
    vault = _vault(tmp_path, callback)
    try:
        manager = vault.writer._doc_mgr
        preview = manager.okf_preview_log_repair("log.md")
        manager.okf_apply_log_repair("log.md", etag=preview.etag)
        _drain(vault)
    finally:
        vault.close()
    backup = "log.md.frontmatter-repair.bak"
    assert [c[0] for c in callback.calls] == [backup, "log.md"]
    assert callback.stored(backup, "write") == stacked
    repaired = (tmp_path / "vault" / "log.md").read_bytes()
    assert callback.stored("log.md", "write") == repaired != stacked


class TestCallbacksThatDidNotAsk:
    """A callback without the opt-in is called as it always was."""

    def test_a_three_argument_callback_sees_text_only(
        self, tmp_path: Path, source: Path
    ) -> None:
        calls: list[tuple[Any, ...]] = []

        def plain(*args: Any, **kwargs: Any) -> None:
            calls.append((args[0].name, *args[1:], kwargs))

        vault = _vault(tmp_path, plain)
        try:
            vault.writer.write("new.md", "héllo\n")
            vault.writer.write_attachment("new.png", _PNG)
            vault.writer.rename("notes/crlf.md", "notes/moved.md")
            vault.writer.delete("new.md")
        finally:
            vault.close()
        assert source.is_dir()
        assert calls == [
            ("new.md", "héllo\n", "write", {}),
            ("new.png", "", "write", {}),
            ("moved.md", "one\n[t](target.md)\n", "rename", {}),
            ("new.md", "", "delete", {}),
        ]
        assert vault._write_callback._held_bytes == 0

    def test_the_notifier_keeps_the_three_argument_call(self) -> None:
        calls: list[tuple[Any, ...]] = []
        notifier = WriteNotifier(lambda *args: calls.append(args))
        notifier.fire(Path("a.md"), "a", "write", b"a")
        notifier.fire_rename(Path("b.md"), "b", Path("a.md"), b"b")
        assert calls == [
            (Path("a.md"), "a", "write"),
            (Path("b.md"), "b", "rename"),
        ]

    def test_a_batch_callback_without_the_opt_in_gets_two_arguments(self) -> None:
        callback = _Batching()
        callback.accepts_written_bytes = False  # type: ignore[misc]
        dispatcher = WriteCallbackDispatcher(callback)
        with bound_commit_scope("tool") as scope:
            dispatcher.fire(Path("a.md"), "a", "write", written_bytes=b"a")
        dispatcher.end_scope(scope)
        dispatcher.close()
        assert callback.batches == [(["a.md"], {})]


class TestDispatcher:
    """The dispatcher keeps the bytes beside the items, up to its limit."""

    def test_a_batch_gets_one_entry_per_item_in_order(self) -> None:
        callback = _Batching()
        dispatcher = WriteCallbackDispatcher(callback)
        with bound_commit_scope("tool") as scope:
            dispatcher.fire(Path("a.md"), "a", "write", written_bytes=b"a")
            dispatcher.fire(Path("b.md"), "", "delete")
            dispatcher.fire(Path("c.png"), "", "write", written_bytes=b"")
        dispatcher.end_scope(scope)
        dispatcher.close()
        assert callback.batches == [
            (["a.md", "b.md", "c.png"], {"written_bytes": (b"a", None, b"")})
        ]
        assert dispatcher._held_bytes == 0

    def test_a_write_past_the_limit_travels_without_bytes(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(write_callback_module, "_HELD_BYTES_LIMIT", 4)
        callback = _Batching()
        dispatcher = WriteCallbackDispatcher(callback)
        with caplog.at_level("DEBUG", logger=write_callback_module.__name__):
            with bound_commit_scope("tool") as scope:
                dispatcher.fire(Path("a.md"), "abc", "write", written_bytes=b"abc")
                dispatcher.fire(Path("b.md"), "de", "write", written_bytes=b"de")
                dispatcher.fire(Path("c.md"), "f", "write", written_bytes=b"f")
            dispatcher.end_scope(scope)
            assert dispatcher.drain(timeout=10) is True
            # The flush released what was held, so the next write is kept.
            dispatcher.fire(Path("d.md"), "gh", "write", written_bytes=b"gh")
        dispatcher.close()
        assert callback.batches == [
            (["a.md", "b.md", "c.md"], {"written_bytes": (b"abc", None, b"f")})
        ]
        assert callback.calls == [("d.md", "gh", "write", None, b"gh")]
        assert dispatcher._held_bytes == 0
        assert [r.getMessage() for r in caplog.records] == [
            "write_callback_bytes_not_held path=b.md size=2 held=3"
        ]


class _FakeEngine:
    """A recording engine that keeps the changes it is handed."""

    def __init__(self, root: Path = Path("/vault")) -> None:
        self.root = root
        self.changes: list[PendingChange] = []

    def keeps_history(self) -> bool:
        return True

    def accept(self, change: PendingChange) -> Accepted | None:
        self.changes.append(change)
        return Accepted((change.path.name,))

    def differs(self, accepted: Sequence[Accepted]) -> bool:
        return bool(accepted)

    def has_unrecorded_changes(self, timeout: float) -> bool:
        del timeout
        return False

    def record(
        self,
        accepted: Sequence[Accepted],
        message: str,
        committer: Signatory,
        author: Signatory | None = None,
    ) -> None:
        del accepted, message, committer, author


class TestStrategyHandsBytesToThePort:
    """The policy puts a write's bytes on the change it hands the engine."""

    def test_a_single_write_carries_its_bytes(self) -> None:
        engine = _FakeEngine()
        note = Path("/vault/a.md")
        _record_write(engine, (note, "write", None), _IDENTITY, b"a\n")
        _record_write(engine, (note, "edit", None), _IDENTITY)
        assert engine.changes == [
            PendingChange("put", note, content=b"a\n"),
            PendingChange("put", note),
        ]

    def test_a_batch_carries_each_items_bytes(self) -> None:
        engine = _FakeEngine()
        root = Path("/vault")
        items: list[WriteBatchItem | _WrittenItem] = [
            _WrittenItem(root / "a.md", "write", None, None, b"a"),
            _WrittenItem(root / "b.md", "rename", root / "old.md", None, b"b"),
            _WrittenItem(root / "c.md", "rename", root / "was.md", None, None),
            _WrittenItem(root / "d.md", "delete", None, None, b"ignored"),
            (root / "e.md", "edit", None, None),
        ]
        _record_batch(engine, items, "tool", _IDENTITY)
        assert engine.changes == [
            PendingChange("put", root / "a.md", content=b"a"),
            PendingChange("move", root / "b.md", root / "old.md", b"b"),
            PendingChange("move", root / "c.md", root / "was.md"),
            PendingChange("remove", root / "d.md"),
            PendingChange("put", root / "e.md"),
        ]

    def test_a_one_item_batch_carries_its_bytes(self) -> None:
        engine = _FakeEngine()
        note = Path("/vault/a.md")
        _record_batch(
            engine, [_WrittenItem(note, "write", None, None, b"a")], "t", _IDENTITY
        )
        assert engine.changes == [PendingChange("put", note, content=b"a")]

    def test_the_strategy_passes_both_entry_points_bytes_to_the_engine(
        self, git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = _FakeEngine(git_repo)
        monkeypatch.setattr(
            GitCommandLine, "engine", lambda _self, _root, _env=None: engine
        )
        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=False, enable_push=False, git_lfs=False),
            repo_path=git_repo,
        )
        one, two = git_repo / "one.md", git_repo / "two.png"
        try:
            assert strategy.accepts_written_bytes is True
            strategy(one, "one", "write", written_bytes=b"one")
            strategy.on_write_batch(
                [(one, "edit", None, None), (two, "write", None, None)],
                "tool",
                written_bytes=(b"1", _PNG),
            )
            strategy.on_write_batch([(one, "edit", None, None)], "tool")
            with pytest.raises(ValueError, match="shorter"):
                strategy.on_write_batch(
                    [(one, "edit", None, None)], "tool", written_bytes=()
                )
        finally:
            strategy.close()
        assert engine.changes == [
            PendingChange("put", one, content=b"one"),
            PendingChange("put", one, content=b"1"),
            PendingChange("put", two, content=_PNG),
            PendingChange("put", one),
        ]

    def test_a_subclass_overriding_an_entry_point_is_not_opted_in(
        self, git_repo: Path
    ) -> None:
        class Older(GitWriteStrategy):
            def on_write_batch(  # type: ignore[override]
                self, items: Sequence[WriteBatchItem], tool_name: str
            ) -> None:
                super().on_write_batch(items, tool_name)

        strategy = Older(
            GitWriteSettings(enable_pull=False, enable_push=False, git_lfs=False),
            repo_path=git_repo,
        )
        try:
            assert strategy.accepts_written_bytes is False
            dispatcher = WriteCallbackDispatcher(strategy)
            with bound_commit_scope("write") as scope:
                (git_repo / "a.md").write_text("a\n", encoding="utf-8")
                dispatcher.fire(git_repo / "a.md", "a\n", "write", written_bytes=b"a\n")
            dispatcher.end_scope(scope)
            dispatcher.close()
            assert dispatcher._held_bytes == 0
        finally:
            strategy.close()
        assert (git_repo / ".git").is_dir()


def test_the_vault_hands_the_strategy_the_bytes_on_disk(
    git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end: the change the engine is handed holds the file's bytes."""
    seen: list[tuple[PendingChange, bytes | None]] = []

    class Watching(GitCliEngine):
        def accept(self, change: PendingChange) -> Accepted | None:
            on_disk = change.path.read_bytes() if change.kind != "remove" else None
            seen.append((change, on_disk))
            return super().accept(change)

    monkeypatch.setattr(
        GitCommandLine, "engine", lambda _self, root, env=None: Watching(root, env)
    )
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_pull=False, enable_push=False, git_lfs=False),
        repo_path=git_repo,
    )
    vault = Vault(
        source_dir=git_repo,
        settings=VaultSettings(
            read_only=False,
            index_path=tmp_path / "index.db",
            state_path=tmp_path / "state",
            attachment_extensions=["png"],
        ),
        git_strategy=strategy,
        on_write=strategy,
    )
    try:
        vault.writer.write("note.md", "héllo\r\n")
        # Without the wait the delete below could land first (#2128).
        assert vault._write_callback.drain(timeout=10) is True
        with bound_commit_scope("write_attachment") as scope:
            vault.writer.write_attachment("pic.png", _PNG)
        vault.end_commit_scope(scope)
        vault.writer.delete("note.md")
    finally:
        vault.close()
        strategy.close()
    assert [(c.kind, c.path.name, c.content) for c, _disk in seen] == [
        ("put", "note.md", "héllo\r\n".encode()),
        ("put", "pic.png", _PNG),
        ("remove", "note.md", None),
    ]
    assert all(c.content == disk for c, disk in seen)
