"""The tools of the vault apps: what each asks of the vault and how it answers.

What the vault finds is tested where it is found: the graphs in
``test_facet_graph.py``, notes, folders and hits in ``test_managers_search.py``, and
the text of a note in ``test_managers_document_read.py``. The annotation for a
knowledge bundle is tested over a whole server in ``test_tools_okf.py``.
"""

from __future__ import annotations

from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Any
from unittest.mock import call

import pytest
from fastmcp import Client

from markdown_vault_core.exceptions import (
    DocumentNotFoundError,
    EmbeddingsNotConfiguredError,
)
from markdown_vault_core.types import (
    AttachmentInfo,
    BacklinkInfo,
    DocumentMeta,
    GraphEdge,
    GraphNode,
    GraphView,
    GroupedResult,
    NoteContent,
    NoteContext,
    NoteInfo,
    OutlinkInfo,
    SectionHit,
    VaultStats,
)
from markdown_vault_mcp._server_apps import _APP_TOOL_NAMES, _APP_URI, _hashed

if TYPE_CHECKING:
    from tests.fixtures.stub_tools import StubTools

pytestmark = pytest.mark.small

_SIMILAR = GroupedResult("c.md", "C", "", 0.5, "semantic", {}, [])
_CONTEXT = NoteContext(
    path="n/b.md",
    title="B",
    folder="n",
    frontmatter={"tags": ["x"]},
    modified_at=2.5,
    backlinks=[BacklinkInfo("a.md", "A", "b", "markdown", None, "n/b.md")],
    outlinks=[
        OutlinkInfo("c.md", "c", "wikilink", None, "c", exists=True),
        OutlinkInfo("d.md", "d", "wikilink", None, "d", exists=False),
    ],
    similar=[_SIMILAR] * 3,
    folder_notes=["n/1.md", "n/2.md", "n/3.md", "n/4.md"],
    tags={"tags": ["x", "y"], "topics": ["z"]},
)
_GRAPH = GraphView(
    nodes=[
        GraphNode("a.md", "A", "note", "", 0),
        GraphNode("n/b.md", "B", "hub", "n", 1, note_type="Playbook"),
    ],
    edges=[GraphEdge("a.md", "n/b.md", "wikilink")],
    truncated=True,
)
_GRAPH_PAYLOAD = {
    "nodes": [
        {
            "id": "a.md",
            "label": "A",
            "group": "note",
            "folder": "",
            "backlink_count": 0,
        },
        {
            "id": "n/b.md",
            "label": "B",
            "group": "hub",
            "folder": "n",
            "backlink_count": 1,
            "note_type": "Playbook",
        },
    ],
    "edges": [{"from": "a.md", "to": "n/b.md", "type": "wikilink"}],
}


async def _answer(stub_tools: StubTools, tool: str, **arguments: Any) -> Any:
    """What *tool* answers; a tool of the page is called by the page's name for it."""
    name = _hashed(tool) if tool in _APP_TOOL_NAMES else tool
    result = await stub_tools.call(name, **arguments)
    assert not result.is_error, result.content
    payload = result.structured_content
    # A list or a null is wrapped, because structured content is an object.
    return payload["result"] if payload and set(payload) == {"result"} else payload


async def test_the_page_is_told_from_the_model(stub_tools: StubTools) -> None:
    """The client lists every tool; the host hides those that are for the page."""
    async with Client(stub_tools.server) as client:
        listed = await client.list_tools()
    ui = {t.name: t.meta["ui"] for t in listed if t.meta and "ui" in t.meta}
    page_only = {"resourceUri": _APP_URI, "visibility": ["app"]}
    assert ui == {
        **dict.fromkeys(_APP_TOOL_NAMES, page_only),
        "browse_vault": {"resourceUri": _APP_URI},
        "show_context": {"resourceUri": _APP_URI},
    }


@pytest.mark.parametrize(
    ("arguments", "view"),
    [
        ({}, "browse"),
        ({"path": "n/b.md"}, "context"),
        ({"view": "graph"}, "graph"),
        ({"path": "n/b.md", "view": "note"}, "note"),
    ],
)
async def test_the_explorer_opens_on_a_view(
    stub_tools: StubTools, arguments: dict[str, str], view: str
) -> None:
    stub_tools.vault.reader.stats.return_value = VaultStats(0, 0, 0, False)
    stub_tools.vault.reader.get_metadata.return_value = None
    answer = await _answer(stub_tools, "browse_vault", **arguments)
    assert (answer["path"], answer["view"]) == (arguments.get("path"), view)


@pytest.mark.parametrize(
    ("semantic", "summary"),
    [
        (False, "Vault: 3 notes, 2 folders"),
        (True, "Vault: 3 notes, 2 folders\nSemantic search: available"),
    ],
)
async def test_the_explorer_sums_up_the_vault(
    stub_tools: StubTools, semantic: bool, summary: str
) -> None:
    stub_tools.vault.reader.stats.return_value = VaultStats(3, 9, 2, semantic)
    assert (await _answer(stub_tools, "browse_vault"))["summary"] == summary


@pytest.mark.parametrize(
    ("note", "summary"),
    [
        (
            DocumentMeta("n/b.md", "B", "n", {"title": "B", "tags": []}),
            "Note: B (n/b.md)\nFolder: n\nFrontmatter: title, tags",
        ),
        (DocumentMeta("n/b.md", "B", "n", {}), "Note: B (n/b.md)\nFolder: n"),
        (None, "Note not found: n/b.md"),
    ],
    ids=["with frontmatter", "without", "missing"],
)
async def test_the_explorer_sums_up_a_note(
    stub_tools: StubTools, note: DocumentMeta | None, summary: str
) -> None:
    """From the index alone: a note too large to read has a summary too."""
    reader = stub_tools.vault.reader
    reader.get_metadata.return_value = note
    answer = await _answer(stub_tools, "browse_vault", path="n/b.md")
    assert answer["summary"] == summary
    assert reader.mock_calls == [call.get_metadata("n/b.md")]


async def test_the_card_gets_the_whole_context(stub_tools: StubTools) -> None:
    reader = stub_tools.vault.reader
    reader.get_context.return_value = _CONTEXT
    answer = await _answer(stub_tools, "vault_context", path="n/b.md")
    assert answer == asdict(_CONTEXT)
    assert reader.mock_calls == [call.get_context("n/b.md")]


@pytest.mark.parametrize(
    ("tags", "last_line"),
    [(_CONTEXT.tags, ["Tags: 3 across 2 fields"]), ({}, [])],
    ids=["tags", "no tags"],
)
async def test_the_model_is_told_what_the_card_counts(
    stub_tools: StubTools, tags: dict[str, list[str]], last_line: list[str]
) -> None:
    reader = stub_tools.vault.reader
    reader.get_context.return_value = replace(_CONTEXT, tags=tags)
    answer = await _answer(stub_tools, "show_context", path="n/b.md")
    assert (answer["path"], answer["view"]) == ("n/b.md", "context")
    assert answer["summary"].split("\n") == [
        "Context for: B (n/b.md)",
        "Folder: n",
        "Backlinks: 1",
        "Outlinks: 2",
        "Similar notes: 3",
        "Folder peers: 4",
        *last_line,
    ]
    assert reader.mock_calls == [call.get_context("n/b.md")]


@pytest.mark.parametrize(
    ("tool", "expected"),
    [
        ("vault_context", {"error": "Note not found: x.md"}),
        (
            "show_context",
            {"path": "x.md", "view": "context", "summary": "Note not found: x.md"},
        ),
    ],
)
async def test_a_missing_note_is_an_answer_that_the_page_can_show(
    stub_tools: StubTools, tool: str, expected: dict[str, str]
) -> None:
    stub_tools.vault.reader.get_context.side_effect = DocumentNotFoundError("x.md")
    assert await _answer(stub_tools, tool, path="x.md") == expected


@pytest.mark.parametrize(
    "options",
    [{}, {"depth": 2, "include_semantic": True, "max_nodes": 5}],
    ids=["defaults", "all given"],
)
async def test_the_graph_around_a_note(
    stub_tools: StubTools, options: dict[str, Any]
) -> None:
    graph = stub_tools.vault.graph
    graph.get_neighborhood.return_value = _GRAPH
    answer = await _answer(
        stub_tools, "vault_graph_neighborhood", path="a.md", **options
    )
    assert answer == {**_GRAPH_PAYLOAD, "truncated": True}
    asked = {"depth": 1, "include_semantic": False, "max_nodes": 200} | options
    assert graph.mock_calls == [call.get_neighborhood("a.md", **asked)]


@pytest.mark.parametrize(("options", "limit"), [({}, 20), ({"limit": 1}, 1)])
async def test_the_graph_of_the_hubs(
    stub_tools: StubTools, options: dict[str, int], limit: int
) -> None:
    graph = stub_tools.vault.graph
    graph.get_hub_graph.return_value = _GRAPH
    assert await _answer(stub_tools, "vault_graph_hubs", **options) == _GRAPH_PAYLOAD
    assert graph.mock_calls == [call.get_hub_graph(limit=limit)]


def _note(path: str) -> NoteInfo:
    folder = path.rpartition("/")[0]
    return NoteInfo(path, f"Title of {path}", folder, {}, 1.0)


@pytest.mark.parametrize(
    ("folder", "folders", "notes"),
    [
        (None, ["ai", "n", "p", "q", "r", "s"], ["a.md"]),
        ("n", ["n/deep"], ["n/b.md"]),
        ("ai", ["ai/llm"], []),
    ],
    ids=["root", "folder", "folder of folders"],
)
async def test_a_folder_lists_what_is_directly_in_it(
    stub_tools: StubTools, folder: str | None, folders: list[str], notes: list[str]
) -> None:
    """The vault names no folder that holds only folders, such as ``ai`` here."""
    reader = stub_tools.vault.reader
    reader.list_documents.return_value = [
        _note(path) for path in ("a.md", "n/b.md", "n/deep/c.md", "ai/llm/d.md")
    ]
    reader.list_folders.return_value = [
        *("", "ai/llm", "n", "n/deep", "n/deep/er"),
        *("p", "q", "r", "s"),
    ]
    answer = await _answer(stub_tools, "vault_list", folder=folder)
    assert answer["folders"] == folders
    assert [note["path"] for note in answer["notes"]] == notes
    assert reader.list_documents.mock_calls == [
        call(folder=folder, include_attachments=True)
    ]


async def test_a_closing_slash_changes_no_folder_name(stub_tools: StubTools) -> None:
    reader = stub_tools.vault.reader
    reader.list_documents.return_value = []
    reader.list_folders.return_value = ["n", "n/deep"]
    answer = await _answer(stub_tools, "vault_list", folder="n/")
    assert answer["folders"] == ["n/deep"]


async def test_an_attachment_is_listed_by_its_file_name(stub_tools: StubTools) -> None:
    reader = stub_tools.vault.reader
    reader.list_folders.return_value = ["n"]
    reader.list_documents.return_value = [
        _note("n/b.md"),
        AttachmentInfo("n/scan.pdf", "n", "application/pdf", 3, 1.0),
    ]
    assert (await _answer(stub_tools, "vault_list", folder="n"))["notes"] == [
        {"path": "n/b.md", "title": "Title of n/b.md", "kind": "note"},
        {"path": "n/scan.pdf", "title": "scan.pdf", "kind": "attachment"},
    ]


async def test_the_preview_gets_the_note(stub_tools: StubTools) -> None:
    reader = stub_tools.vault.reader
    reader.read.return_value = NoteContent(
        "n/b.md", "B", "n", "---\nk: v\n---\ntext", {"k": "v"}, 2.5, etag="e"
    )
    assert await _answer(stub_tools, "vault_read", path="n/b.md") == {
        "path": "n/b.md",
        "title": "B",
        "frontmatter": {"k": "v"},
        "content": "---\nk: v\n---\ntext",
        "body": "text",
        "modified_at": 2.5,
    }
    assert reader.mock_calls == [call.read("n/b.md")]


@pytest.mark.parametrize(
    ("content", "body"),
    [
        pytest.param("---\n- a\n---\nB\n", "---\n- a\n---\nB\n", id="a list (#3071)"),
        pytest.param("---\nHi\n---\nB\n", "---\nHi\n---\nB\n", id="a sentence (#3071)"),
        pytest.param("---\n---\nB\n", "B\n", id="nothing"),
        pytest.param("\ufeff---\r\nx: 1\r\n---\r\nB", "B", id="properties, CRLF"),
        pytest.param("--- \nx: 1\n---\nB", "--- \nx: 1\n---\nB", id="no block"),
    ],
)
async def test_the_preview_draws_what_is_not_frontmatter(
    stub_tools: StubTools, content: str, body: str
) -> None:
    stub_tools.vault.reader.read.return_value = NoteContent(
        "b.md", "B", "", content, {}, 2.5
    )
    answer = await _answer(stub_tools, "vault_read", path="b.md")
    assert answer["body"] == body
    assert "unread_frontmatter" not in answer


async def test_the_preview_gets_an_unreadable_block_apart(
    stub_tools: StubTools,
) -> None:
    """With the reason, so the page can show both above the text (#3223)."""
    block = "---\ntitle: a: b\n---\n"
    stub_tools.vault.reader.read.return_value = NoteContent(
        "b.md", "b", "", f"{block}\nB\n", {}, 2.5, frontmatter_error="line 2: no"
    )
    answer = await _answer(stub_tools, "vault_read", path="b.md")
    assert answer["body"] == "B\n"
    assert answer["unread_frontmatter"] == {
        "reason": "line 2: no",
        "source": "---\ntitle: a: b\n---",
    }
    assert answer["content"] == f"{block}\nB\n"


async def test_the_preview_of_a_missing_note_is_null(stub_tools: StubTools) -> None:
    stub_tools.vault.reader.read.return_value = None
    assert await _answer(stub_tools, "vault_read", path="x.md") is None


@pytest.mark.parametrize(
    "options",
    [{}, {"mode": "keyword", "limit": 2}],
    ids=["defaults", "all given"],
)
async def test_the_search_bar_gets_the_best_section_of_each_note(
    stub_tools: StubTools, options: dict[str, Any]
) -> None:
    reader = stub_tools.vault.reader
    best, other = SectionHit("H", "x" * 201, 0.9), SectionHit("I", "other", 0.1)
    reader.search.return_value = [
        GroupedResult("a.md", "A", "", 0.9, "hybrid", {}, [best, other]),
        GroupedResult("b.md", "B", "", 0.2, "hybrid", {}, []),
    ]
    assert await _answer(stub_tools, "vault_search", query="q", **options) == [
        {"path": "a.md", "title": "A", "snippet": "x" * 200, "score": 0.9},
        {"path": "b.md", "title": "B", "snippet": "", "score": 0.2},
    ]
    asked = {"mode": "hybrid", "limit": 20} | options
    assert reader.mock_calls == [call.search("q", **asked)]


async def test_why_a_search_is_refused_reaches_the_search_bar(
    stub_tools: StubTools,
) -> None:
    refusal = EmbeddingsNotConfiguredError("no embeddings; use keyword")
    stub_tools.vault.reader.search.side_effect = refusal
    answer = await _answer(stub_tools, "vault_search", query="q", mode="semantic")
    assert answer == [{"error": "no embeddings; use keyword"}]
