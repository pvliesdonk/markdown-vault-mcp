# ruff: noqa: ARG002 -- the store spells out every declared parameter
"""A store with the members ``VersionedStore`` declares, and no others (#1308).

Kept in a file of its own so a test can hand the same source to mypy.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import contextlib
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from markdown_vault_mcp._identity import Principal
    from markdown_vault_mcp.git import PullResult, PushResult, RevisionQuery
    from markdown_vault_mcp.types import (
        CommitDiff,
        HistoryEntry,
        RevisionContent,
        WriteBatchItem,
        WriteOperation,
    )


class DeclaredStore:
    """A store with the members ``VersionedStore`` declares, and no others.

    It records the calls the dispatcher makes.  Every opt-in is on; a subclass
    turns them off.
    """

    accepts_old_path = True
    accepts_principal = True
    accepts_batch = True
    accepts_primary_paths = True
    accepts_written_bytes = True

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def get_file_history(  # noqa: PLR0913, RUF100 -- the protocol's parameters
        self,
        repo_path: Path,
        path: Path | None,
        since: str | None,
        limit: int,
        until: str | None = None,
        *,
        is_dir: bool = False,
    ) -> list[HistoryEntry]:
        return []

    def get_file_diff(  # noqa: PLR0913, RUF100 -- the protocol's parameters
        self,
        repo_path: Path,
        path: Path,
        ref: str | None,
        per_revision: bool,
        since_timestamp: str | None = None,
        limit: int | None = None,
        *,
        summarize_binary: bool = False,
    ) -> str | list[CommitDiff]:
        return ""

    def get_file_at_ref(self, query: RevisionQuery) -> RevisionContent:
        raise NotImplementedError

    def committed_revision(self, repo_path: Path, path: Path) -> str | None:
        return None

    @property
    def is_managed(self) -> bool:
        return False

    def force_pull(self, *, dry_run: bool = False) -> PullResult:
        raise NotImplementedError

    def force_push(self, *, dry_run: bool = False) -> PushResult:
        raise NotImplementedError

    def sync_once(self, repo_path: Path) -> bool:
        return False

    def start(
        self,
        *,
        repo_path: Path,
        pull_interval_s: int,
        on_pull: Callable[[], object] | None = None,
        on_tick: Callable[[], object] | None = None,
    ) -> None: ...

    def stop(self) -> None: ...
    def flush(self) -> None: ...
    def close(self) -> None: ...

    def set_write_quiescer(
        self,
        pause_writes: Callable[[], contextlib.AbstractContextManager[None]],
        drain_writes: Callable[[], bool],
    ) -> None: ...

    def set_commit_observer(self, observer: Callable[[str, str], None]) -> None: ...

    def resolve_force_repo(self) -> Path:
        raise NotImplementedError

    def head_sha(self, git_root: Path) -> str:
        raise NotImplementedError

    def branch_name(self, git_root: Path) -> str:
        raise NotImplementedError

    def __call__(  # noqa: PLR0913, RUF100 -- the protocol's parameters
        self,
        path: Path,
        content: str,
        operation: WriteOperation,
        *,
        old_path: Path | None = None,
        principal: Principal | None = None,
        written_bytes: bytes | None = None,
    ) -> None:
        self.calls.append(("write", (path, content, operation), _passed(locals())))

    def on_write_batch(
        self,
        items: Sequence[WriteBatchItem],
        tool_name: str,
        *,
        primary_paths: frozenset[Path] | None = None,
        written_bytes: Sequence[bytes | None] | None = None,
    ) -> None:
        self.calls.append(("batch", (list(items), tool_name), _passed(locals())))


def _passed(arguments: dict[str, Any]) -> dict[str, Any]:
    """The opt-in keywords of *arguments* that carry a value."""
    names = ("old_path", "principal", "primary_paths", "written_bytes")
    return {name: arguments[name] for name in names if arguments.get(name) is not None}


class PerWriteStore(DeclaredStore):
    """The same store with every opt-in declared off."""

    accepts_old_path = False
    accepts_principal = False
    accepts_batch = False
    accepts_primary_paths = False
    accepts_written_bytes = False
