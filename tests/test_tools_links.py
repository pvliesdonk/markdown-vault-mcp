"""The tools that follow links: what each asks of the vault and how it answers.

What the vault finds is tested where it is found, in ``test_managers_link.py``,
``test_managers_search.py`` and ``test_facet_graph.py``.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, call

import pytest
from fastmcp import Client

from markdown_vault_core.exceptions import (
    DocumentNotFoundError,
    EmbeddingsNotConfiguredError,
)
from markdown_vault_core.types import (
    BacklinkInfo,
    BrokenLinkInfo,
    GroupedResult,
    MostLinkedNote,
    NoteContext,
    NoteInfo,
    OutlinkInfo,
    SectionHit,
)
from tests.conftest import _meta_stale, _parse_tool_data
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools

_BACKLINK = BacklinkInfo("a.md", "A", "the b", "markdown", "#part", "b.md#part")
_OUTLINK = OutlinkInfo("b.md", "the b", "wikilink", None, "b", exists=True)
_BROKEN = BrokenLinkInfo("a.md", "A", "gone.md", "gone", "reference", None, "gone.md")
_ORPHAN = NoteInfo("n/o.md", "O", "n", {"tags": ["x"]}, 1.5, content_chars=3)
_HUB = MostLinkedNote("n/hub.md", "Hub", "n", 4)
_SIMILAR = GroupedResult(
    "c.md", "C", "", 0.5, "semantic", {}, [SectionHit("H", "text", 0.5)]
)
_CONTEXT = NoteContext(
    path="b.md",
    title="B",
    folder="",
    frontmatter={"tags": ["x"]},
    modified_at=2.5,
    backlinks=[_BACKLINK],
    outlinks=[_OUTLINK],
    similar=[_SIMILAR],
    folder_notes=["a.md"],
    tags={"tags": ["x"]},
)

#: A tool, the facet method it asks, and an answer of that method.
_METHODS: dict[str, tuple[str, Any]] = {
    "get_backlinks": ("graph.get_backlinks", [_BACKLINK]),
    "get_outlinks": ("graph.get_outlinks", [_OUTLINK]),
    "get_broken_links": ("graph.get_broken_links", [_BROKEN]),
    "get_orphan_notes": ("graph.get_orphan_notes", [_ORPHAN]),
    "get_most_linked": ("graph.get_most_linked", [_HUB]),
    "get_connection_path": ("graph.get_connection_path", ["a.md", "b.md"]),
    "get_similar": ("reader.get_similar", [_SIMILAR]),
    "get_context": ("reader.get_context", _CONTEXT),
}

#: The arguments each tool cannot do without.
_REQUIRED: dict[str, dict[str, Any]] = {
    "get_backlinks": {"path": "b.md"},
    "get_outlinks": {"path": "b.md"},
    "get_broken_links": {},
    "get_orphan_notes": {},
    "get_most_linked": {},
    "get_connection_path": {"source": "a.md", "target": "b.md"},
    "get_similar": {"path": "b.md"},
    "get_context": {"path": "b.md"},
}


def _method(vault: Mock, tool: str) -> Mock:
    """The stubbed method that *tool* asks, with its answer set."""
    name, answer = _METHODS[tool]
    facet, _, method = name.partition(".")
    stub: Mock = getattr(getattr(vault, facet), method)
    stub.return_value = answer
    return stub


@pytest.mark.small
@pytest.mark.parametrize(
    ("tool", "options", "asked"),
    [
        ("get_backlinks", {}, call("b.md", limit=None)),
        ("get_backlinks", {"limit": 3}, call("b.md", limit=3)),
        ("get_outlinks", {}, call("b.md", limit=None)),
        ("get_outlinks", {"limit": 3}, call("b.md", limit=3)),
        ("get_broken_links", {}, call(folder=None)),
        ("get_broken_links", {"folder": ""}, call(folder="")),
        ("get_orphan_notes", {}, call()),
        ("get_most_linked", {}, call(limit=10)),
        ("get_most_linked", {"limit": 1}, call(limit=1)),
        ("get_connection_path", {}, call("a.md", "b.md", 10)),
        ("get_connection_path", {"max_depth": 2}, call("a.md", "b.md", 2)),
        (
            "get_similar",
            {},
            call("b.md", limit=10, chunks_per_file=None, folder=None, filters=None),
        ),
        (
            "get_similar",
            {"limit": 5, "chunks_per_file": 1, "folder": "n", "filters": {"t": "x"}},
            call("b.md", limit=5, chunks_per_file=1, folder="n", filters={"t": "x"}),
        ),
        ("get_context", {}, call("b.md", similar_limit=5, link_limit=10)),
        (
            "get_context",
            {"similar_limit": 0, "link_limit": 1},
            call("b.md", similar_limit=0, link_limit=1),
        ),
    ],
)
async def test_a_tool_asks_the_vault_what_the_client_asked(
    stub_tools: StubTools, tool: str, options: dict[str, Any], asked: Any
) -> None:
    method = _method(stub_tools.vault, tool)
    result = await stub_tools.call(tool, **_REQUIRED[tool], **options)
    assert not result.is_error, result.content
    assert method.mock_calls == [asked]


@pytest.mark.small
@pytest.mark.parametrize(
    "tool",
    sorted(_METHODS.keys() - {"get_connection_path"}),
)
async def test_an_answer_reaches_the_client_whole(
    stub_tools: StubTools, tool: str
) -> None:
    _method(stub_tools.vault, tool)
    answer = _METHODS[tool][1]
    result = await stub_tools.call(tool, **_REQUIRED[tool])
    if isinstance(answer, list):
        payload = {"result": [asdict(item) for item in answer]}
    else:
        payload = asdict(answer)
    assert result.structured_content == payload
    assert _meta_stale(result) is False


@pytest.mark.small
@pytest.mark.parametrize(
    ("chain", "payload"),
    [
        (
            ["a.md", "m.md", "b.md"],
            {"found": True, "path": ["a.md", "m.md", "b.md"], "hops": 2},
        ),
        (["a.md"], {"found": True, "path": ["a.md"], "hops": 0}),
        (None, {"found": False, "path": [], "hops": -1}),
    ],
    ids=["connected", "the note itself", "not connected"],
)
async def test_a_connection_is_counted_in_links(
    stub_tools: StubTools, chain: list[str] | None, payload: dict[str, Any]
) -> None:
    stub_tools.vault.graph.get_connection_path.return_value = chain
    result = await stub_tools.call("get_connection_path", source="a.md", target="b.md")
    assert result.structured_content == payload


@pytest.mark.small
@pytest.mark.parametrize("wait", [False, True])
@pytest.mark.parametrize("tool", _METHODS)
async def test_a_tool_waits_for_pending_writes_only_when_asked(
    stub_tools: StubTools, tool: str, wait: bool
) -> None:
    """The last look at the writer is for the note on how fresh the answer is."""
    order = Mock()
    order.attach_mock(_method(stub_tools.vault, tool), "read")
    order.attach_mock(stub_tools.vault.index.is_drained, "drained")
    await stub_tools.call(tool, **_REQUIRED[tool], wait_for_pending_writes=wait)
    names = [name for name, _, _ in order.mock_calls]
    assert names == ["drained"] * wait + ["read", "drained"]


@pytest.mark.small
@pytest.mark.parametrize(
    ("tool", "refusal"),
    [
        *(
            (tool, DocumentNotFoundError.note("b.md"))
            for tool, arguments in _REQUIRED.items()
            if arguments
        ),
        ("get_similar", EmbeddingsNotConfiguredError("needs embeddings; use links")),
    ],
)
async def test_what_the_vault_refuses_is_told_to_the_client(
    stub_tools: StubTools, tool: str, refusal: Exception
) -> None:
    _method(stub_tools.vault, tool).side_effect = refusal
    result = await stub_tools.call(tool, **_REQUIRED[tool])
    assert result.is_error
    assert [block.text for block in result.content] == [str(refusal)]


@pytest.mark.medium  # The server builds a vault of files, with its writer thread.
async def test_the_tools_answer_from_a_vault_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.md").write_text("# A\n\n[b](b.md) and [gone](gone.md)\n")
    (tmp_path / "b.md").write_text("# B\n")
    (tmp_path / "alone.md").write_text("# Alone\n")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    async with Client(make_server()) as client:

        async def ask(tool: str, **arguments: Any) -> Any:
            arguments["wait_for_pending_writes"] = True
            return _parse_tool_data(await client.call_tool(tool, arguments))

        assert [n["source_path"] for n in await ask("get_backlinks", path="b.md")] == [
            "a.md"
        ]
        assert {
            n["target_path"]: n["exists"]
            for n in await ask("get_outlinks", path="a.md")
        } == {"b.md": True, "gone.md": False}
        assert [n["target_path"] for n in await ask("get_broken_links")] == ["gone.md"]
        assert [n["path"] for n in await ask("get_orphan_notes")] == ["alone.md"]
        assert [n["path"] for n in await ask("get_most_linked")] == ["b.md"]
        connection = await ask("get_connection_path", source="b.md", target="a.md")
        assert connection["path"] == ["b.md", "a.md"]
        context = await ask("get_context", path="b.md")
        read = (await client.call_tool("read", {"path": "b.md"})).data
        assert context["modified_at"] == read["modified_at"]
        assert context["folder_notes"] == ["a.md", "alone.md"]
        refused = await client.call_tool(
            "get_similar", {"path": "b.md"}, raise_on_error=False
        )
        assert refused.is_error
        assert "needs embeddings" in refused.content[0].text
