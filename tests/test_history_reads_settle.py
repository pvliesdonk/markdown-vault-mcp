"""A history read lets the revisions of writes that already returned land first (#2824)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.facets.reader import ReaderFacet
from markdown_vault_core.vault import Vault, VaultSettings

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_core.types import WriteOperation


class _RecordingGitQuery:
    """Answers every git-query call with an empty result, recording its name."""

    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    def __getattr__(self, name: str) -> Callable[..., list[Any]]:
        def call(*_args: object, **_kwargs: object) -> list[Any]:
            self._calls.append(name)
            return []

        return call


def _reader(calls: list[str]) -> ReaderFacet:
    def settle() -> bool:
        calls.append("settle")
        return True

    return ReaderFacet(
        search_mgr=None,  # type: ignore[arg-type]  # the history reads never touch it
        doc_mgr=None,  # type: ignore[arg-type]
        git_query_mgr=_RecordingGitQuery(calls),  # type: ignore[arg-type]
        require_built=lambda: None,
        settle_history=settle,
    )


@pytest.mark.small
@pytest.mark.parametrize(
    ("read", "query"),
    [
        (lambda r: r.get_history(), "get_history"),
        (lambda r: r.get_diff("note.md", since_revision="abc"), "get_diff"),
        (lambda r: r.read_revision("note.md", "abc"), "read_at_revision"),
    ],
    ids=["get_history", "get_diff", "read_revision"],
)
def test_a_history_read_settles_before_it_queries(
    read: Callable[[ReaderFacet], object], query: str
) -> None:
    calls: list[str] = []
    read(_reader(calls))
    assert calls[0] == "settle"
    assert query in calls


@pytest.mark.medium
def test_a_vault_history_read_waits_for_a_pending_recording(tmp_path: Path) -> None:
    # Medium: a Vault runs its writer and callback threads.
    entered, release = threading.Event(), threading.Event()
    order: list[str] = []

    def record(_path: Path, _content: str, _operation: WriteOperation) -> None:
        entered.set()
        assert release.wait(5)
        order.append("recorded")

    vault = Vault(
        source_dir=tmp_path, settings=VaultSettings(read_only=False), on_write=record
    )
    try:
        vault.writer.write("note.md", "# note\n")
        assert entered.wait(5)

        def read_history() -> None:
            vault.reader.get_history("note.md")
            order.append("history")

        reader = threading.Thread(target=read_history)
        reader.start()
        # Without the settle, the read returns while the recording is held.
        reader.join(timeout=0.2)
        release.set()
        reader.join(timeout=5)
        assert order == ["recorded", "history"]
    finally:
        release.set()
        vault.close()
