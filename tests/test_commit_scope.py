"""Tests for per-tool-call commit scoping (issue #1264).

Pins the four properties the grouping depends on: writes fired under one scope
reach the callback as a single batch named after the tool; concurrent scopes
never merge; a write with no scope keeps the previous per-write contract; and a
drain flushes still-open scopes rather than reporting success over work no
commit contains.
"""

from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING
from unittest import mock

import pytest

from markdown_vault_core._commit_scope import (
    CommitScope,
    auxiliary_commit_writes,
    bound_commit_scope,
    current_commit_scope,
    current_folder_move,
    is_auxiliary_commit_write,
)
from markdown_vault_core.write_callback import WriteCallbackDispatcher
from markdown_vault_mcp._server_commit_scope import CommitScopeMiddleware

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from typing import Any

    from markdown_vault_core.git.strategy import GitWriteStrategy
    from markdown_vault_core.types import WriteBatchItem


class _BatchRecorder:
    """A write callback that opts into batching and records both routes."""

    accepts_batch = True

    def __init__(self) -> None:
        self.batches: list[tuple[str, list[Path]]] = []
        self.singles: list[tuple[Path, str]] = []

    def __call__(
        self,
        abs_path: Path,
        content: str,  # noqa: ARG002 - required by the WriteCallback signature
        operation: str,
    ) -> None:
        self.singles.append((abs_path, operation))

    def on_write_batch(self, items: Sequence[WriteBatchItem], tool_name: str) -> None:
        self.batches.append((tool_name, [item[0] for item in items]))


class _PrimaryRecorder(_BatchRecorder):
    accepts_primary_paths = True

    def __init__(self) -> None:
        super().__init__()
        self.primary: list[frozenset[Path] | None] = []

    def on_write_batch(
        self,
        items: Sequence[WriteBatchItem],
        tool_name: str,
        *,
        primary_paths: frozenset[Path] | None = None,
    ) -> None:
        assert all(len(item) == 4 for item in items)
        super().on_write_batch(items, tool_name)
        self.primary.append(primary_paths)


class _PlainRecorder:
    """A callback that has NOT opted into batching."""

    def __init__(self) -> None:
        self.singles: list[tuple[Path, str]] = []

    def __call__(
        self,
        abs_path: Path,
        content: str,  # noqa: ARG002 - required by the WriteCallback signature
        operation: str,
    ) -> None:
        self.singles.append((abs_path, operation))


@pytest.mark.small
class TestScopeBinding:
    def test_no_scope_outside_a_tool_call(self) -> None:
        assert current_commit_scope() is None

    def test_scope_is_reset_afterward(self) -> None:
        with bound_commit_scope("write") as scope:
            assert current_commit_scope() is scope
        assert current_commit_scope() is None

    def test_each_binding_gets_a_distinct_token(self) -> None:
        with bound_commit_scope("write") as first:
            pass
        with bound_commit_scope("write") as second:
            pass
        assert first.token != second.token


@pytest.mark.medium
class TestGrouping:
    @pytest.mark.parametrize("raise_batch", [False, True])
    def test_folder_roots_are_isolated_and_reset(self, raise_batch: bool) -> None:
        """Batch roots reset before unscoped callbacks, including after failure."""

        class Recorder(_BatchRecorder):
            def __init__(self) -> None:
                super().__init__()
                self.roots: list[tuple[Path, Path] | None] = []
                self.scopes: list[CommitScope | None] = []

            def on_write_batch(
                self, items: Sequence[WriteBatchItem], tool_name: str
            ) -> None:
                self.roots.append(current_folder_move())
                self.scopes.append(current_commit_scope())
                super().on_write_batch(items, tool_name)
                if raise_batch and tool_name == "move_folder":
                    raise RuntimeError("batch failure")

            def __call__(self, abs_path: Path, content: str, operation: str) -> None:
                self.roots.append(current_folder_move())
                self.scopes.append(current_commit_scope())
                super().__call__(abs_path, content, operation)

        cb = Recorder()
        dispatcher = WriteCallbackDispatcher(cb)
        with bound_commit_scope("write"):
            dispatcher.fire(Path("other.md"), "x", "write")
        with bound_commit_scope("move_folder") as folder:
            folder.folder_move = (Path("a"), Path("b"))
            dispatcher.fire(Path("b/x.md"), "x", "rename", old_path=Path("a/x.md"))
        assert dispatcher.drain(timeout=10)
        dispatcher.fire(Path("unscoped.md"), "x", "write")
        dispatcher.close()
        assert cb.roots == [None, (Path("a"), Path("b")), None]
        assert cb.scopes == [None, None, None]
        assert cb.batches == [
            ("write", [Path("other.md")]),
            ("move_folder", [Path("b/x.md")]),
        ]

    def test_one_scope_produces_one_batch(self) -> None:
        cb = _BatchRecorder()
        dispatcher = WriteCallbackDispatcher(cb)
        with bound_commit_scope("okf_convert_links") as scope:
            for i in range(5):
                dispatcher.fire(Path(f"{i}.md"), str(i), "write")
            dispatcher.end_scope(scope)
        dispatcher.close()

        assert cb.singles == []
        assert cb.batches == [
            ("okf_convert_links", [Path(f"{i}.md") for i in range(5)])
        ]

    @pytest.mark.parametrize("aware", [False, True])
    def test_primary_provenance_is_snapshotted_without_changing_legacy_batches(
        self, aware: bool
    ) -> None:
        cb = _PrimaryRecorder() if aware else _BatchRecorder()
        dispatcher = WriteCallbackDispatcher(cb)
        with bound_commit_scope("write") as first:
            # Reserved names can be primary, and arbitrary names secondary.
            dispatcher.fire(Path("index.md"), "manual", "write")
            with (
                pytest.raises(RuntimeError, match="maintenance failed"),
                auxiliary_commit_writes(),
            ):
                dispatcher.fire(Path("derived.md"), "derived", "write")
                raise RuntimeError("maintenance failed")
            assert not is_auxiliary_commit_write()
            with bound_commit_scope("write") as second:
                dispatcher.fire(Path("other.md"), "other", "write")
                dispatcher.end_scope(second)
            dispatcher.end_scope(first)
        dispatcher.close()

        assert cb.batches == [
            ("write", [Path("other.md")]),
            ("write", [Path("index.md"), Path("derived.md")]),
        ]
        if isinstance(cb, _PrimaryRecorder):
            assert cb.primary == [
                frozenset({Path("other.md")}),
                frozenset({Path("index.md")}),
            ]

    def test_a_scope_that_wrote_nothing_produces_no_batch(self) -> None:
        cb = _BatchRecorder()
        dispatcher = WriteCallbackDispatcher(cb)
        with bound_commit_scope("search") as scope:
            dispatcher.end_scope(scope)
        dispatcher.close()

        assert cb.batches == []
        assert cb.singles == []

    def test_writes_without_a_scope_dispatch_individually(self) -> None:
        cb = _BatchRecorder()
        dispatcher = WriteCallbackDispatcher(cb)
        dispatcher.fire(Path("a.md"), "body", "write")
        dispatcher.fire(Path("b.md"), "body", "write")
        dispatcher.close()

        assert cb.batches == []
        assert cb.singles == [(Path("a.md"), "write"), (Path("b.md"), "write")]

    def test_concurrent_scopes_do_not_merge(self) -> None:
        """Two tool calls interleaving in the queue stay separate commits.

        Grouping is keyed by token, not by queue position — position-based
        grouping would fold these two unrelated calls into one commit.
        """
        cb = _BatchRecorder()
        dispatcher = WriteCallbackDispatcher(cb)
        started = threading.Barrier(2)

        def worker(tool: str, name: str) -> None:
            with bound_commit_scope(tool) as scope:
                started.wait(timeout=5)
                dispatcher.fire(Path(name), "body", "write")
                dispatcher.end_scope(scope)

        threads = [
            threading.Thread(target=worker, args=("write", "one.md")),
            threading.Thread(target=worker, args=("edit", "two.md")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        dispatcher.close()

        assert len(cb.batches) == 2
        assert {tool for tool, _ in cb.batches} == {"write", "edit"}
        for _tool, paths in cb.batches:
            assert len(paths) == 1


@pytest.mark.medium
class TestBatchOptIn:
    def test_a_callback_without_the_opt_in_is_never_buffered(self) -> None:
        """Grouping costs nothing to a callback that cannot receive a group.

        Buffering a non-batch callback's writes would hold them for the length
        of the tool call and then replay them one by one — the delay and the
        retained content of grouping, with none of the benefit. So the scope is
        attached only for a callback that opted in, and these writes reach the
        callback *while the call is still running*, exactly as before.
        """
        cb = _PlainRecorder()
        arrived = threading.Event()
        cb_call = cb.__call__

        def recording(*args: object) -> None:
            cb_call(*args)  # type: ignore[arg-type]
            arrived.set()

        dispatcher = WriteCallbackDispatcher(recording)
        with bound_commit_scope("okf_convert_links") as scope:
            dispatcher.fire(Path("a.md"), "body", "write")
            assert arrived.wait(timeout=10), "write was buffered instead of dispatched"
            assert dispatcher._open_scopes == {}
            dispatcher.fire(Path("b.md"), "body", "delete")
            dispatcher.end_scope(scope)
        dispatcher.close()

        assert cb.singles == [(Path("a.md"), "write"), (Path("b.md"), "delete")]


@pytest.mark.medium
class TestDrainFlushesOpenScopes:
    def test_drain_commits_a_still_open_scope(self) -> None:
        """``drain`` is what a git pull waits on before merging.

        Returning with a group still buffered would let the merge run over
        writes that are on disk but in no commit.
        """
        cb = _BatchRecorder()
        dispatcher = WriteCallbackDispatcher(cb)
        with bound_commit_scope("okf_convert_links"):
            dispatcher.fire(Path("a.md"), "body", "write")
            # Deliberately no end_scope: the scope is still open.
            assert dispatcher.drain(timeout=10) is True
            assert cb.batches == [("okf_convert_links", [Path("a.md")])]
        dispatcher.close()

    def test_close_flushes_a_still_open_scope(self) -> None:
        cb = _BatchRecorder()
        dispatcher = WriteCallbackDispatcher(cb)
        with bound_commit_scope("move_folder"):
            dispatcher.fire(Path("a.md"), "body", "write")
        dispatcher.close()

        assert cb.batches == [("move_folder", [Path("a.md")])]

    def test_end_scope_after_a_drain_is_a_noop(self) -> None:
        cb = _BatchRecorder()
        dispatcher = WriteCallbackDispatcher(cb)
        with bound_commit_scope("write") as scope:
            dispatcher.fire(Path("a.md"), "body", "write")
            dispatcher.drain(timeout=10)
            dispatcher.end_scope(scope)
        dispatcher.close()

        assert cb.batches == [("write", [Path("a.md")])]


class TestFailureIsolation:
    @pytest.mark.medium
    def test_a_raising_batch_callback_does_not_kill_the_worker(self) -> None:
        class _Exploding(_BatchRecorder):
            def on_write_batch(
                self, items: Sequence[WriteBatchItem], tool_name: str
            ) -> None:
                if tool_name == "boom":
                    raise RuntimeError("batch failed")
                super().on_write_batch(items, tool_name)

        cb = _Exploding()
        dispatcher = WriteCallbackDispatcher(cb)
        with bound_commit_scope("boom") as first:
            dispatcher.fire(Path("a.md"), "body", "write")
            dispatcher.end_scope(first)
        with bound_commit_scope("write") as second:
            dispatcher.fire(Path("b.md"), "body", "write")
            dispatcher.end_scope(second)
        dispatcher.close()

        assert cb.batches == [("write", [Path("b.md")])]

    @pytest.mark.small
    def test_end_scope_is_a_noop_when_no_callback_is_configured(self) -> None:
        dispatcher = WriteCallbackDispatcher(None)
        with bound_commit_scope("write") as scope:
            dispatcher.end_scope(scope)
        dispatcher.close()

    @pytest.mark.medium
    def test_end_scope_after_close_is_a_noop(self) -> None:
        cb = _BatchRecorder()
        dispatcher = WriteCallbackDispatcher(cb)
        dispatcher.fire(Path("a.md"), "body", "write")
        dispatcher.close()
        with bound_commit_scope("write") as scope:
            dispatcher.end_scope(scope)
        assert cb.batches == []


class _FakeMessage:
    def __init__(self, name: str) -> None:
        self.name = name


class _FakeMiddlewareContext:
    def __init__(self, tool: str, fastmcp_context: object | None) -> None:
        self.message = _FakeMessage(tool)
        self.fastmcp_context = fastmcp_context


@pytest.mark.small
class TestMiddleware:
    @staticmethod
    async def _run(
        middleware: CommitScopeMiddleware,
        context: object,
        seen: list[CommitScope | None],
        *,
        raises: bool = False,
    ) -> str:
        async def call_next(_ctx: object) -> str:
            seen.append(current_commit_scope())
            if raises:
                raise RuntimeError("tool blew up")
            return "ok"

        return await middleware.on_call_tool(context, call_next)  # type: ignore[arg-type]

    @pytest.mark.asyncio
    async def test_scope_is_bound_during_the_call_and_reset_after(self) -> None:
        middleware = CommitScopeMiddleware()
        context = _FakeMiddlewareContext("write", None)
        seen: list[CommitScope | None] = []

        result = await self._run(middleware, context, seen)

        assert result == "ok"
        assert seen[0] is not None
        assert seen[0].tool_name == "write"
        assert current_commit_scope() is None

    @pytest.mark.asyncio
    async def test_scope_closes_even_when_the_tool_raises(self) -> None:
        """A tool that writes then fails must still commit what it wrote."""
        closed: list[CommitScope] = []

        class _Vault:
            def end_commit_scope(self, scope: CommitScope) -> None:
                closed.append(scope)

        middleware = CommitScopeMiddleware()
        context = _FakeMiddlewareContext("write", object())
        seen: list[CommitScope | None] = []

        with (
            mock.patch("markdown_vault_mcp.domain.get_vault", return_value=_Vault()),
            pytest.raises(RuntimeError, match="tool blew up"),
        ):
            await self._run(middleware, context, seen, raises=True)

        assert len(closed) == 1
        assert closed[0].tool_name == "write"
        assert current_commit_scope() is None

    @pytest.mark.asyncio
    async def test_close_is_skipped_without_a_fastmcp_context(self) -> None:
        middleware = CommitScopeMiddleware()
        context = _FakeMiddlewareContext("write", None)
        seen: list[CommitScope | None] = []

        with mock.patch("markdown_vault_mcp.domain.get_vault") as get_vault:
            assert await self._run(middleware, context, seen) == "ok"
        get_vault.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error", [RuntimeError("Vault not initialised"), ValueError("unexpected")]
    )
    async def test_close_failure_does_not_destroy_the_result(
        self, error: Exception
    ) -> None:
        """A bookkeeping failure must not replace a tool's result."""
        middleware = CommitScopeMiddleware()
        context = _FakeMiddlewareContext("write", object())
        seen: list[CommitScope | None] = []

        with mock.patch("markdown_vault_mcp.domain.get_vault", side_effect=error):
            assert await self._run(middleware, context, seen) == "ok"


def _repo(tmp_path: Path) -> Path:
    """A git repo holding one committed note."""
    import subprocess

    repo = tmp_path / "vault"
    repo.mkdir()
    for cmd in (
        ["git", "-C", str(repo), "init"],
        ["git", "-C", str(repo), "config", "user.email", "t@t.com"],
        ["git", "-C", str(repo), "config", "user.name", "T"],
        ["git", "-C", str(repo), "config", "commit.gpgsign", "false"],
    ):
        subprocess.run(cmd, capture_output=True, check=True)
    (repo / "note.md").write_text("# Note\n", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(repo), "add", "-A"], capture_output=True, check=True
    )
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "seed"],
        capture_output=True,
        check=True,
    )
    return repo


def _subjects(repo: Path) -> list[str]:
    """Commit subjects, newest first."""
    import subprocess

    out = subprocess.run(
        ["git", "-C", str(repo), "log", "--format=%s"],
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.splitlines()


def _files_in_head(repo: Path) -> set[str]:
    import subprocess

    out = subprocess.run(
        ["git", "-C", str(repo), "show", "--name-only", "--format=", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    )
    return {line for line in out.stdout.splitlines() if line}


@pytest.mark.medium
class TestBatchCommitsForReal:
    """End-to-end against a real repo: the dispatcher plus GitWriteStrategy.

    The dispatcher tests above use a recorder, so they never exercise the code
    that actually stages and commits. These do.
    """

    @staticmethod
    def _strategy(
        repo: Path, strategy_cls: type[GitWriteStrategy] | None = None
    ) -> GitWriteStrategy:
        from markdown_vault_core.git.strategy import GitWriteSettings, GitWriteStrategy

        return (strategy_cls or GitWriteStrategy)(
            GitWriteSettings(
                token=None,
                repo_url=None,
                managed=False,
                enable_pull=False,
                enable_push=False,
            ),
            repo_path=repo,
        )

    def test_one_tool_call_makes_one_commit(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        strategy = self._strategy(repo)
        dispatcher = WriteCallbackDispatcher(strategy)
        before = len(_subjects(repo))

        with bound_commit_scope("okf_convert_links") as scope:
            for i in range(4):
                target = repo / f"n{i}.md"
                target.write_text(f"# {i}\n", encoding="utf-8")
                dispatcher.fire(target, f"# {i}\n", "write")
            dispatcher.end_scope(scope)
        dispatcher.close()
        strategy.close()

        subjects = _subjects(repo)
        assert len(subjects) == before + 1, subjects
        assert subjects[0] == "okf_convert_links: 4 files"
        assert _files_in_head(repo) == {f"n{i}.md" for i in range(4)}

    @pytest.mark.parametrize("tool", ["write", "edit", "append"])
    def test_okf_single_note_commit_keeps_its_path(
        self, tmp_path: Path, tool: str
    ) -> None:
        """Maintenance stays in the commit without replacing the note's subject."""
        from markdown_vault_core.vault import Vault, VaultSettings

        repo = _repo(tmp_path)
        strategy = self._strategy(repo)
        vault = Vault(
            source_dir=repo,
            settings=VaultSettings(
                read_only=False,
                okf_mode="on",
                okf_write=True,
                okf_maintain_index=True,
                okf_generated_indexes=("**",),
                okf_maintain_log=True,
            ),
            on_write=strategy,
        )
        vault.index.build_index()
        before = len(_subjects(repo))
        try:
            with bound_commit_scope(tool) as scope:
                if tool == "write":
                    vault.writer.write("note.md", "# Changed\n")
                elif tool == "edit":
                    vault.writer.edit("note.md", "# Note", "# Changed")
                else:
                    vault.writer.append("note.md", "More.\n")
                vault.end_commit_scope(scope)
        finally:
            vault.close()
            strategy.close()

        operation = "write" if tool == "write" else "edit"
        assert _subjects(repo)[0] == f"{operation}: note.md"
        assert len(_subjects(repo)) == before + 1
        assert _files_in_head(repo) == {"note.md", "index.md", "log.md"}

    @pytest.mark.parametrize("okf", [False, True])
    @pytest.mark.parametrize("backlinks", [False, True])
    def test_rename_subject_keeps_both_paths_with_derived_writes(
        self, tmp_path: Path, okf: bool, backlinks: bool
    ) -> None:
        """A rename names its source and destination, not its consequences."""
        from markdown_vault_core.git._run import run_git
        from markdown_vault_core.vault import Vault, VaultSettings

        repo = _repo(tmp_path)
        if backlinks:
            (repo / "source.md").write_text("[Note](note.md)\n", encoding="utf-8")
            run_git(str(repo), "add", "source.md")
            run_git(str(repo), "commit", "-m", "seed backlink")
        strategy = self._strategy(repo)
        vault = Vault(
            source_dir=repo,
            settings=VaultSettings(
                read_only=False,
                okf_mode="on" if okf else "off",
                okf_write=okf,
                okf_maintain_index=okf,
                okf_generated_indexes=("**",),
                okf_maintain_log=okf,
            ),
            on_write=strategy,
        )
        vault.index.build_index()
        before = len(_subjects(repo))
        try:
            with bound_commit_scope("rename") as scope:
                result = vault.writer.rename("note.md", "renamed.md", update_links=True)
                vault.end_commit_scope(scope)
        finally:
            vault.close()
            strategy.close()

        assert _subjects(repo)[0] == "rename: note.md -> renamed.md"
        assert len(_subjects(repo)) == before + 1
        assert result.updated_links == int(backlinks)
        expected = {"renamed.md"}
        if backlinks:
            expected.add("source.md")
            assert "renamed.md" in (repo / "source.md").read_text(encoding="utf-8")
        if okf:
            expected.add("index.md")
        assert _files_in_head(repo) == expected

    def _run_in_scope(self, repo: Path, tool: str, op: Callable[[Any], object]) -> None:
        """Run *op* against a fresh vault on *repo* inside one tool's scope."""
        from markdown_vault_core.vault import Vault, VaultSettings

        strategy = self._strategy(repo)
        vault = Vault(
            source_dir=repo,
            settings=VaultSettings(read_only=False),
            on_write=strategy,
        )
        vault.index.build_index()
        try:
            with bound_commit_scope(tool) as scope:
                op(vault)
                vault.end_commit_scope(scope)
        finally:
            vault.close()
            strategy.close()

    def test_rename_of_self_linking_note_keeps_both_paths(self, tmp_path: Path) -> None:
        """The renamed note's own link rewrite does not count as a second note."""
        from markdown_vault_core.git._run import run_git

        repo = _repo(tmp_path)
        (repo / "note.md").write_text("[Me](note.md)\n", encoding="utf-8")
        run_git(str(repo), "commit", "-am", "self link")

        self._run_in_scope(
            repo,
            "rename",
            lambda v: v.writer.rename("note.md", "renamed.md", update_links=True),
        )

        assert _subjects(repo)[0] == "rename: note.md -> renamed.md"
        assert "renamed.md" in (repo / "renamed.md").read_text(encoding="utf-8")

    def test_okf_delete_names_the_note_despite_index_refresh(
        self, tmp_path: Path
    ) -> None:
        """A delete's index-listing refresh does not replace its subject."""
        from markdown_vault_core.vault import Vault, VaultSettings

        repo = _repo(tmp_path)
        strategy = self._strategy(repo)
        vault = Vault(
            source_dir=repo,
            settings=VaultSettings(
                read_only=False,
                okf_mode="on",
                okf_write=True,
                okf_maintain_index=True,
                okf_generated_indexes=("**",),
                okf_maintain_log=True,
            ),
            on_write=strategy,
        )
        vault.index.build_index()
        try:
            for name in ("seed.md", "other.md"):
                with bound_commit_scope("write") as scope:
                    vault.writer.write(name, f"# {name}\n")
                    vault.end_commit_scope(scope)
            assert vault._write_callback.drain(timeout=10) is True
            assert "other.md" in (repo / "index.md").read_text(encoding="utf-8")
            with bound_commit_scope("delete") as scope:
                vault.writer.delete("other.md")
                vault.end_commit_scope(scope)
        finally:
            vault.close()
            strategy.close()

        assert _subjects(repo)[0] == "delete: other.md"
        assert "index.md" in _files_in_head(repo)

    @pytest.mark.parametrize(
        ("okf", "override"), [(False, False), (True, False), (False, True)]
    )
    def test_multi_file_folder_move_names_paths(
        self, tmp_path: Path, okf: bool, override: bool
    ) -> None:
        """Moved notes, backlinks and OKF maintenance share the folder subject."""
        from markdown_vault_core.git._run import run_git
        from markdown_vault_core.git.strategy import GitWriteStrategy

        class CustomStrategy(GitWriteStrategy):
            called = False

            def on_write_batch(
                self,
                items: Sequence[WriteBatchItem],
                tool_name: str,
                *,
                primary_paths: frozenset[Path] | None = None,
            ) -> None:
                self.called = True
                super().on_write_batch(items, tool_name, primary_paths=primary_paths)

        repo = _repo(tmp_path)
        (repo / "a").mkdir()
        (repo / "a" / "x.md").write_text("x\n", encoding="utf-8")
        (repo / "a" / "y.md").write_text("y\n", encoding="utf-8")
        run_git(str(repo), "add", "a")
        run_git(str(repo), "commit", "-m", "folder")

        from markdown_vault_core.vault import Vault, VaultSettings

        (repo / "source.md").write_text("[X](a/x.md)\n", encoding="utf-8")
        run_git(str(repo), "add", "source.md")
        run_git(str(repo), "commit", "-m", "backlink")
        strategy = self._strategy(repo, CustomStrategy if override else None)
        vault = Vault(
            source_dir=repo,
            settings=VaultSettings(
                read_only=False,
                okf_mode="on" if okf else "off",
                okf_write=okf,
                okf_maintain_index=okf,
                okf_generated_indexes=("**",),
                okf_maintain_log=okf,
            ),
            on_write=strategy,
        )
        vault.index.build_index()
        before = len(_subjects(repo))
        try:
            with bound_commit_scope("move_folder") as scope:
                vault.writer.move_folder("a", "b")
                vault.end_commit_scope(scope)
        finally:
            vault.close()
            strategy.close()

        if override:
            assert strategy.called
        assert _subjects(repo)[0] == "move_folder: a -> b"
        assert len(_subjects(repo)) == before + 1
        assert "b/x.md" in (repo / "source.md").read_text(encoding="utf-8")
        assert {"b/x.md", "b/y.md", "source.md"} <= _files_in_head(repo)
        if okf:
            assert "index.md" in _files_in_head(repo)

    def test_drained_folder_scope_does_not_name_plain_write(
        self, tmp_path: Path
    ) -> None:
        """Two scopes flushed together keep their own Git subjects."""
        from markdown_vault_core.git._run import run_git
        from markdown_vault_core.vault import Vault, VaultSettings

        repo = _repo(tmp_path)
        (repo / "a").mkdir()
        (repo / "a" / "x.md").write_text("x\n", encoding="utf-8")
        run_git(str(repo), "add", "a")
        run_git(str(repo), "commit", "-m", "folder")
        strategy = self._strategy(repo)
        vault = Vault(
            source_dir=repo, settings=VaultSettings(read_only=False), on_write=strategy
        )
        vault.index.build_index()
        try:
            with bound_commit_scope("move_folder"):
                vault.writer.move_folder("a", "b")
            with bound_commit_scope("write"):
                vault.writer.write("plain.md", "plain\n")
            assert vault._write_callback.drain(timeout=10)
        finally:
            vault.close()
            strategy.close()
        assert _subjects(repo)[:2] == ["write: plain.md", "move_folder: a -> b"]

    def test_callback_followup_write_commits_without_drain(
        self, tmp_path: Path
    ) -> None:
        """A batch callback's follow-up write commits while the vault stays open."""
        from markdown_vault_core.git._run import run_git
        from markdown_vault_core.git.strategy import GitWriteStrategy
        from markdown_vault_core.vault import Vault, VaultSettings

        finished = threading.Event()

        class FollowupStrategy(GitWriteStrategy):
            def on_write_batch(
                self,
                items: Sequence[WriteBatchItem],
                tool_name: str,
                *,
                primary_paths: frozenset[Path] | None = None,
            ) -> None:
                super().on_write_batch(items, tool_name, primary_paths=primary_paths)
                vault.writer.write("followup.md", "followup\n")

            def __call__(self, *args: Any, **kwargs: Any) -> None:
                super().__call__(*args, **kwargs)
                finished.set()

        repo = _repo(tmp_path)
        (repo / "a").mkdir()
        (repo / "a" / "x.md").write_text("x\n", encoding="utf-8")
        run_git(str(repo), "add", "a")
        run_git(str(repo), "commit", "-m", "folder")
        strategy = self._strategy(repo, FollowupStrategy)
        vault = Vault(
            source_dir=repo, settings=VaultSettings(read_only=False), on_write=strategy
        )
        vault.index.build_index()
        try:
            with bound_commit_scope("move_folder") as scope:
                vault.writer.move_folder("a", "b")
                vault.end_commit_scope(scope)
            assert finished.wait(timeout=5), (
                "callback write remains buffered without a scope end"
            )
            assert "followup.md" in _files_in_head(repo)
        finally:
            vault.close()
            strategy.close()


@pytest.mark.medium
class TestScopeSurvivesARealToolCall:
    """The grouping through the real MCP path, not a hand-bound scope (#1264).

    Every other test in this file binds the scope and calls ``fire`` on one
    thread, which is the case that works trivially. The design's load-bearing
    claim is the one those tests cannot reach: ``CommitScopeMiddleware`` binds
    the contextvar in ``on_call_tool``, the tool body runs in
    ``asyncio.to_thread``, and ``fire`` reads the scope back out of that
    thread's copied context. If that chain ever breaks, the scope silently
    reads as ``None`` and every commit goes back to being per file — the exact
    silent-fallback shape of #1218 — with no other test noticing.

    ``SOURCE_DIR`` being a git repository is enough: with no token and no
    repo URL the assembly still builds a commit-only ``GitWriteStrategy``.
    """

    @staticmethod
    def _vault_repo(tmp_path: Path) -> Path:
        import subprocess

        vault = tmp_path / "vault"
        (vault / "src").mkdir(parents=True)
        for cmd in (
            ["git", "-C", str(vault), "init"],
            ["git", "-C", str(vault), "config", "user.email", "t@t.com"],
            ["git", "-C", str(vault), "config", "user.name", "T"],
            ["git", "-C", str(vault), "config", "commit.gpgsign", "false"],
        ):
            subprocess.run(cmd, capture_output=True, check=True)
        for name in ("a", "b", "c"):
            (vault / "src" / f"{name}.md").write_text(f"# {name}\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(vault), "add", "-A"], capture_output=True, check=True
        )
        subprocess.run(
            ["git", "-C", str(vault), "commit", "-m", "seed"],
            capture_output=True,
            check=True,
        )
        return vault

    @staticmethod
    async def _drain() -> None:
        """Wait for the queued scope-end marker to reach the git callback."""
        from markdown_vault_mcp.domain import get_vault_singleton

        vault = get_vault_singleton()
        assert await asyncio.to_thread(vault._write_callback.drain, 30.0) is True

    @pytest.fixture
    def _git_vault_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> Iterator[Path]:
        for key in [k for k in os.environ if k.startswith("MARKDOWN_VAULT_MCP_")]:
            monkeypatch.delenv(key, raising=False)
        repo = self._vault_repo(tmp_path)
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(repo))
        yield repo

    async def test_a_bulk_tool_call_lands_in_one_commit(
        self, _git_vault_env: Path
    ) -> None:
        """``move_folder`` moves three files in one commit named for its roots."""
        from fastmcp import Client

        from tests.server_factory import make_server

        repo = _git_vault_env
        before = len(_subjects(repo))

        server = make_server()
        async with Client(server) as client:
            await client.call_tool("move_folder", {"old_dir": "src", "new_dir": "dst"})
            await self._drain()

        subjects = _subjects(repo)
        assert len(subjects) == before + 1, subjects
        assert subjects[0] == "move_folder: src -> dst"
        assert _files_in_head(repo) == {f"dst/{n}.md" for n in ("a", "b", "c")}

    async def test_move_into_explicit_git_worktree(
        self, _git_vault_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A move into an inherited Git worktree still records its destination."""
        import subprocess

        from fastmcp import Client

        from tests.server_factory import make_server

        vault = _git_vault_env.resolve()
        (vault / "a").mkdir()
        (vault / "a" / "x.md").write_text("# X\n", encoding="utf-8")
        worktree = vault / "working"
        worktree.mkdir()
        monkeypatch.setenv("GIT_DIR", str(vault / ".git"))
        monkeypatch.setenv("GIT_WORK_TREE", str(worktree))

        def git(*args: str) -> str:
            return subprocess.run(
                ["git", *args], capture_output=True, text=True, check=True
            ).stdout.strip()

        before = git("rev-parse", "HEAD")
        server = make_server()
        async with Client(server) as client:
            await client.call_tool(
                "move_folder", {"old_dir": "a", "new_dir": "working/b"}
            )
            await self._drain()

        assert (worktree / "b" / "x.md").is_file()
        assert git("rev-parse", "HEAD") != before
        assert git("log", "-1", "--format=%s") == f"move_folder: {vault / 'a'} -> b"
        assert (
            "b/x.md"
            in git(
                "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"
            ).splitlines()
        )
        assert not git("diff", "--cached", "--name-only")

    async def test_a_single_file_tool_call_still_names_its_path(
        self, _git_vault_env: Path
    ) -> None:
        """The common case keeps the subject it has always had."""
        from fastmcp import Client

        from tests.server_factory import make_server

        repo = _git_vault_env
        before = len(_subjects(repo))

        server = make_server()
        async with Client(server) as client:
            await client.call_tool("write", {"path": "note.md", "content": "# Note\n"})
            await self._drain()

        subjects = _subjects(repo)
        assert len(subjects) == before + 1, subjects
        assert subjects[0] == "write: note.md"

    async def test_a_read_only_tool_call_commits_nothing(
        self, _git_vault_env: Path
    ) -> None:
        """A scope that wrote nothing closes without producing a commit."""
        from fastmcp import Client

        from tests.server_factory import make_server

        repo = _git_vault_env
        before = len(_subjects(repo))

        server = make_server()
        async with Client(server) as client:
            await client.call_tool("list_documents", {})
            await self._drain()

        assert len(_subjects(repo)) == before
