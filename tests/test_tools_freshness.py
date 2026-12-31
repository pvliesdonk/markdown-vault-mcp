"""How each index tool tells whether its answer may be behind the notes.

A tool that answers from the index says so in ``_meta.index_stale``, beside the
answer. That the vault knows of pending writes is tested in
``test_index_coordinator.py``.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import TYPE_CHECKING, Any, NamedTuple
from unittest.mock import Mock

import pytest
from fastmcp import Client

from markdown_vault_core.managers.index import IndexManager
from markdown_vault_core.query_types import (
    NoteAggregate,
    NoteCount,
    NoteQueryPage,
    PathSearchResult,
)
from markdown_vault_core.types import NoteContext, VaultStats
from markdown_vault_mcp.domain import get_vault_singleton
from tests.conftest import _meta_stale, wait_for_mcp_writer_drain
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools


class _Tool(NamedTuple):
    """What a tool needs, the method of the vault it asks, and an answer."""

    needed: dict[str, Any]
    method: str
    answer: Any


_NOTE = {"path": "a.md"}
_TOOLS: dict[str, _Tool] = {
    "aggregate_documents": _Tool(
        {"by": "tag"}, "reader.aggregate_documents", NoteAggregate(0, [], 0, False)
    ),
    "count_documents": _Tool({}, "reader.count_documents_matching", NoteCount(0)),
    "find_citing_notes": _Tool({"resource": "u"}, "reader.find_citing_notes", {}),
    "get_backlinks": _Tool(_NOTE, "graph.get_backlinks", []),
    "get_broken_links": _Tool({}, "graph.get_broken_links", []),
    "get_connection_path": _Tool(
        {"source": "a.md", "target": "b.md"}, "graph.get_connection_path", None
    ),
    "get_context": _Tool(
        _NOTE,
        "reader.get_context",
        NoteContext("a.md", "A", "", {}, 1.5, [], [], [], [], {}),
    ),
    "get_most_linked": _Tool({}, "graph.get_most_linked", []),
    "get_orphan_notes": _Tool({}, "graph.get_orphan_notes", []),
    "get_outlinks": _Tool(_NOTE, "graph.get_outlinks", []),
    "get_recent": _Tool({}, "reader.get_recent", []),
    "get_similar": _Tool(_NOTE, "reader.get_similar", []),
    "get_toc": _Tool(_NOTE, "reader.get_toc", []),
    "list_documents": _Tool({}, "reader.list_documents", []),
    "list_folders": _Tool({}, "reader.list_folders", []),
    "list_tags": _Tool({}, "reader.list_tags", []),
    "query_documents": _Tool(
        {}, "reader.query_documents", NoteQueryPage([], 0, 0, 20, False)
    ),
    "search": _Tool({"query": "a"}, "reader.search", []),
    "search_paths": _Tool(
        {"query": "a"},
        "reader.search_paths",
        PathSearchResult([], "complete", [], False),
    ),
    "stats": _Tool({}, "reader.stats", VaultStats(0, 0, 0, False, [], [], 0, 0, 0)),
}


def _asked(vault: Mock, tool: str) -> Mock:
    """The stubbed method that *tool* asks, with its answer set."""
    vault.okf_stats_report.return_value = {"capabilities": {}}
    facet, _, name = _TOOLS[tool].method.partition(".")
    method: Mock = getattr(getattr(vault, facet), name)
    method.return_value = _TOOLS[tool].answer
    return method


@pytest.mark.small
async def test_every_tool_that_can_wait_is_tested_here(stub_tools: StubTools) -> None:
    tools = await stub_tools.server.list_tools()
    waiting = {
        tool.name
        for tool in tools
        if "wait_for_pending_writes" in tool.parameters["properties"]
    }
    assert waiting == set(_TOOLS)


@pytest.mark.small
@pytest.mark.parametrize("wait", [False, True])
@pytest.mark.parametrize("tool", _TOOLS)
async def test_a_tool_waits_for_pending_writes_only_when_asked(
    stub_tools: StubTools, tool: str, wait: bool
) -> None:
    """The last look at the writer is for the note on how fresh the answer is."""
    vault = stub_tools.vault
    order = Mock()
    order.attach_mock(_asked(vault, tool), "read")
    order.attach_mock(vault.index.is_drained, "drained")
    needed = _TOOLS[tool].needed
    result = await stub_tools.call(tool, **needed, wait_for_pending_writes=wait)
    names = [name for name, _, _ in order.mock_calls]
    assert names == ["drained"] * wait + ["read", "drained"]
    assert _meta_stale(result) is False


@pytest.mark.medium  # Waits on the event loop's own clock between two looks.
async def test_the_wait_ends_when_the_writes_are_done(stub_tools: StubTools) -> None:
    _asked(stub_tools.vault, "list_folders")
    stub_tools.vault.index.is_drained.side_effect = [False, True, True]
    result = await stub_tools.call("list_folders", wait_for_pending_writes=True)
    assert _meta_stale(result) is False


@pytest.mark.small
@pytest.mark.parametrize("tool", _TOOLS)
async def test_an_answer_after_a_wait_in_vain_says_it_may_be_old(
    stub_tools: StubTools,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tool: str,
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_DRAIN_TIMEOUT_S", "0")
    _asked(stub_tools.vault, tool)
    stub_tools.vault.index.is_drained.side_effect = [False, True]  # Done by the answer.
    needed = _TOOLS[tool].needed
    result = await stub_tools.call(tool, **needed, wait_for_pending_writes=True)
    assert not result.is_error
    assert _meta_stale(result) is True
    warned = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert [r.getMessage() for r in warned] == [
        f"wait_for_drain_timeout tool={tool} timeout_s=0.0"
    ]


@pytest.mark.small
@pytest.mark.parametrize("tool", _TOOLS)
async def test_a_write_during_the_read_makes_the_answer_old(
    stub_tools: StubTools, tool: str
) -> None:
    index = stub_tools.vault.index
    method = _asked(stub_tools.vault, tool)

    def read(*_: Any, **__: Any) -> Any:
        index.write_generation.return_value += 1
        return _TOOLS[tool].answer

    method.side_effect = read
    result = await stub_tools.call(tool, **_TOOLS[tool].needed)
    assert _meta_stale(result) is True


@pytest.mark.small
@pytest.mark.parametrize("tool", ["get_toc", "list_folders", "stats"])
async def test_pending_writes_are_told_beside_the_same_answer(
    stub_tools: StubTools, tool: str
) -> None:
    """The note changes, the answer does not, whatever shape the tool gives it."""
    _asked(stub_tools.vault, tool)
    needed = _TOOLS[tool].needed
    fresh = await stub_tools.call(tool, **needed)
    stub_tools.vault.index.is_drained.return_value = False
    old = await stub_tools.call(tool, **needed)
    assert (_meta_stale(fresh), _meta_stale(old)) == (False, True)
    assert old.structured_content == fresh.structured_content


@pytest.mark.small
async def test_an_exact_query_repeats_the_note_in_its_answer(
    stub_tools: StubTools,
) -> None:
    _asked(stub_tools.vault, "count_documents")
    stub_tools.vault.index.is_drained.return_value = False
    result = await stub_tools.call("count_documents")
    told = {"total": 0, "index_stale": True}
    assert _meta_stale(result) is True
    assert result.structured_content == told
    assert json.loads(result.content[0].text) == told


@pytest.mark.medium  # The writer thread of a vault of files is what is observed.
async def test_a_busy_writer_is_told_until_it_is_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.md").write_text("# A\n")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    release = threading.Event()
    reindex = IndexManager.reindex

    def held(manager: IndexManager, *args: Any, **kwargs: Any) -> Any:
        assert release.wait(timeout=10)
        return reindex(manager, *args, **kwargs)

    async with Client(make_server()) as client:
        await wait_for_mcp_writer_drain(client)
        monkeypatch.setattr(IndexManager, "reindex", held)
        pending = get_vault_singleton().index.reindex_async()
        try:
            busy = await client.call_tool("list_documents", {})
        finally:
            release.set()
        done = await client.call_tool(
            "list_documents", {"wait_for_pending_writes": True}
        )
    assert pending.result(timeout=10).unchanged == 1
    assert (_meta_stale(busy), _meta_stale(done)) == (True, False)
    assert busy.structured_content == done.structured_content
    assert [note["path"] for note in done.structured_content["result"]] == ["a.md"]
