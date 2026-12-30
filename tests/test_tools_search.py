"""The tools that search and query notes: what each asks of the vault and answers.

Which notes match is tested where they are found: ``test_managers_search.py``
for the ranked search, ``test_structured_queries.py`` for the exact queries and
``test_path_search.py`` for the paths.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, call

import pytest
from fastmcp import Client

from markdown_vault_mcp.exceptions import (
    EmbeddingsNotConfiguredError,
    ExactQueriesNotSupportedError,
    InvalidRequestError,
)
from markdown_vault_mcp.query_types import (
    NoteAggregate,
    NoteCount,
    NoteGrouping,
    NoteQuery,
    NoteQueryItem,
    NoteQueryPage,
    PathQuery,
    PathSearchResult,
)
from markdown_vault_mcp.types import GroupedResult, SectionHit
from tests.conftest import _meta_stale
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools

_HIT = GroupedResult(
    "n/a.md", "A", "n", 0.5, "keyword", {"tags": ["x"]}, [SectionHit("H", "text", 0.5)]
)
_ITEM: NoteQueryItem = {
    "path": "n/a.md",
    "title": "A",
    "folder": "n",
    "frontmatter": {"tags": ["x"]},
    "modified_at": 1.5,
    "score": None,
}
_FOUND: NoteQueryItem = {
    **_ITEM,
    "score": 0.5,
    "sections": [{"heading": None, "content": "text", "score": 0.5}],
}
_PAGE = NoteQueryPage([_ITEM, _FOUND], total=9, offset=0, limit=20, truncated=True)
_GROUPS = NoteAggregate(
    3, [{"key": "x", "count": 2}, {"key": None, "count": 1}], 1, truncated=False
)
_PATHS = PathSearchResult([_ITEM], "limited", ["time_limit"], truncated=True)

#: Each predicate with a value of its own, as the three exact queries take them.
_PREDICATES: dict[str, Any] = {
    "query": "word",
    "scope": "body",
    "path": "n/a.md",
    "folder": "",
    "pattern": "*.md",
    "filters": {"tags": "x"},
    "modified_after": "2020-01-01T00:00:00Z",
    "modified_before": "2021-01-01T00:00:00Z",
}
_PAGING = {"offset": 1, "limit": 2, "chunks_per_file": 3, "snippet_words": 4}
_LOOKUP = {"query": "a", "folder": "", "filters": {"k": "v"}, "fuzzy": True, "limit": 2}

#: An exact query: its method on the reader, what it needs, and an answer.
_EXACT: dict[str, tuple[str, dict[str, Any], Any]] = {
    "query_documents": ("query_documents", {}, _PAGE),
    "count_documents": ("count_documents_matching", {}, NoteCount(9)),
    "aggregate_documents": ("aggregate_documents", {"by": "folder"}, _GROUPS),
    "search_paths": ("search_paths", {"query": "a"}, _PATHS),
}
_TOOLS: dict[str, tuple[str, dict[str, Any], Any]] = {
    "search": ("search", {"query": "a"}, [_HIT]),
    **_EXACT,
}


@pytest.mark.small
@pytest.mark.parametrize(
    ("tool", "arguments", "asked"),
    [
        ("query_documents", {}, call.query_documents(NoteQuery())),
        (
            "query_documents",
            {**_PREDICATES, **_PAGING},
            call.query_documents(NoteQuery(**_PREDICATES, **_PAGING)),
        ),
        ("count_documents", {}, call.count_documents_matching(NoteQuery())),
        (
            "count_documents",
            _PREDICATES,
            call.count_documents_matching(NoteQuery(**_PREDICATES)),
        ),
        (
            "aggregate_documents",
            {"by": "month"},
            call.aggregate_documents(NoteQuery(), NoteGrouping(by="month")),
        ),
        (
            "aggregate_documents",
            {**_PREDICATES, "by": "tag", "field": "kind", "limit": 2},
            call.aggregate_documents(
                NoteQuery(**_PREDICATES), NoteGrouping(by="tag", field="kind", limit=2)
            ),
        ),
        ("search_paths", {"query": "a"}, call.search_paths(PathQuery("a"))),
        ("search_paths", _LOOKUP, call.search_paths(PathQuery(**_LOOKUP))),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
async def test_an_exact_query_reaches_the_vault_and_its_answer_the_client(
    stub_tools: StubTools, tool: str, arguments: dict[str, Any], asked: Any
) -> None:
    method, _, answer = _EXACT[tool]
    reader = stub_tools.vault.reader
    getattr(reader, method).return_value = answer
    result = await stub_tools.call(tool, **arguments)
    assert result.structured_content == {**asdict(answer), "index_stale": False}
    assert reader.mock_calls == [asked]


@pytest.mark.small
@pytest.mark.parametrize(
    "chosen",
    [
        {},
        {
            "limit": 1,
            "mode": "hybrid",
            "folder": "",
            "filters": {"tags": "x", "type": None},
            "chunks_per_file": 3,
            "snippet_words": 0,
        },
    ],
    ids=["the defaults", "every option"],
)
async def test_a_search_reaches_the_vault_and_its_hits_the_client(
    stub_tools: StubTools, chosen: dict[str, Any]
) -> None:
    reader = stub_tools.vault.reader
    reader.search.return_value = [_HIT]
    result = await stub_tools.call("search", query="word", **chosen)
    assert result.structured_content == {"result": [asdict(_HIT)]}
    unchosen = {
        "limit": 10,
        "mode": None,
        "folder": None,
        "filters": None,
        "chunks_per_file": None,
        "snippet_words": None,
    }
    assert reader.mock_calls == [call.search("word", **{**unchosen, **chosen})]


@pytest.mark.small
@pytest.mark.parametrize("tool", ["search", "query_documents", "search_paths"])
async def test_a_note_of_a_bundle_comes_with_its_annotation(
    stub_tools: StubTools, tool: str
) -> None:
    stub_tools.vault.okf.state.return_value.active = True
    method, needed, answer = _TOOLS[tool]
    getattr(stub_tools.vault.reader, method).return_value = answer
    data = (await stub_tools.call(tool, **needed)).structured_content
    notes = data["result" if tool == "search" else "items"]
    assert notes
    assert {note["okf"]["status"] for note in notes} == {"stable"}


@pytest.mark.small
@pytest.mark.parametrize("wait", [False, True])
@pytest.mark.parametrize("tool", _TOOLS)
async def test_a_tool_waits_for_pending_writes_only_when_asked(
    stub_tools: StubTools, tool: str, wait: bool
) -> None:
    """The last look at the writer is for the note on how fresh the answer is."""
    method, needed, answer = _TOOLS[tool]
    vault = stub_tools.vault
    getattr(vault.reader, method).return_value = answer
    order = Mock()
    order.attach_mock(getattr(vault.reader, method), "read")
    order.attach_mock(vault.index.is_drained, "drained")
    result = await stub_tools.call(tool, **needed, wait_for_pending_writes=wait)
    names = [name for name, _, _ in order.mock_calls]
    assert names == ["drained"] * wait + ["read", "drained"]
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
    method, needed, answer = _TOOLS[tool]
    vault = stub_tools.vault
    getattr(vault.reader, method).return_value = answer
    vault.index.is_drained.side_effect = [False, True]  # Done by the answer.
    result = await stub_tools.call(tool, **needed, wait_for_pending_writes=True)
    assert not result.is_error
    assert _meta_stale(result) is True
    if tool != "search":
        assert result.structured_content["index_stale"] is True
        assert json.loads(result.content[0].text)["index_stale"] is True
    warned = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert [r.getMessage() for r in warned] == [
        f"wait_for_drain_timeout tool={tool} timeout_s=0.0"
    ]


@pytest.mark.small
@pytest.mark.parametrize("tool", _TOOLS)
async def test_a_write_during_the_read_makes_the_answer_old(
    stub_tools: StubTools, tool: str
) -> None:
    method, needed, answer = _TOOLS[tool]
    vault = stub_tools.vault

    def read(*_: Any, **__: Any) -> Any:
        vault.index.write_generation.return_value += 1
        return answer

    getattr(vault.reader, method).side_effect = read
    assert _meta_stale(await stub_tools.call(tool, **needed)) is True


def _logged(caplog: pytest.LogCaptureFixture) -> list[int]:
    return [
        r.levelno for r in caplog.records if r.getMessage().startswith("Error calling")
    ]


@pytest.mark.small
@pytest.mark.parametrize("tool", _EXACT)
async def test_a_refused_query_says_where_to_look(
    stub_tools: StubTools, caplog: pytest.LogCaptureFixture, tool: str
) -> None:
    method, needed, _ = _EXACT[tool]
    refusal = InvalidRequestError("no field 'x'")
    getattr(stub_tools.vault.reader, method).side_effect = refusal
    with caplog.at_level(logging.INFO):
        result = await stub_tools.call(tool, **needed)
    assert result.is_error
    assert result.content[0].text == (
        f"{tool}: no field 'x'. Call stats for indexed_frontmatter_fields; "
        "use search for computed OKF filters."
    )
    assert _logged(caplog) == [logging.INFO]


@pytest.mark.small
@pytest.mark.parametrize(
    ("tool", "refusal"),
    [
        ("query_documents", ExactQueriesNotSupportedError("Call search instead.")),
        ("search", EmbeddingsNotConfiguredError("No embeddings here.")),
    ],
    ids=["an index without exact queries", "a vault without embeddings"],
)
async def test_a_refusal_that_says_it_all_is_passed_on(
    stub_tools: StubTools, tool: str, refusal: Exception
) -> None:
    getattr(stub_tools.vault.reader, tool).side_effect = refusal
    result = await stub_tools.call(tool, query="a")
    assert result.is_error
    assert result.content[0].text == str(refusal)


@pytest.mark.small
@pytest.mark.parametrize("tool", _TOOLS)
async def test_a_fault_is_not_told_as_a_refusal(
    stub_tools: StubTools, caplog: pytest.LogCaptureFixture, tool: str
) -> None:
    """A bare ValueError, as stored JSON that cannot be decoded raises."""
    method, needed, _ = _TOOLS[tool]
    getattr(stub_tools.vault.reader, method).side_effect = ValueError("bad row")
    result = await stub_tools.call(tool, **needed)
    assert result.is_error
    assert "request itself was fine" in result.content[0].text
    assert "bad row" not in result.content[0].text
    assert [r.levelno for r in caplog.records if r.exc_info] == [logging.ERROR]


@pytest.mark.small
@pytest.mark.parametrize(
    ("tool", "arguments", "told"),
    [
        ("query_documents", {"modified_after": "yesterday"}, "RFC3339"),
        ("count_documents", {"modified_after": "yesterday"}, "RFC3339"),
        (
            "aggregate_documents",
            {"by": "tag", "modified_after": "yesterday"},
            "RFC3339",
        ),
        ("search_paths", {"query": " "}, "nonblank"),
    ],
)
async def test_a_request_that_cannot_be_is_refused_unasked(
    stub_tools: StubTools,
    caplog: pytest.LogCaptureFixture,
    tool: str,
    arguments: dict[str, Any],
    told: str,
) -> None:
    with caplog.at_level(logging.INFO):
        result = await stub_tools.call(tool, **arguments)
    assert result.is_error
    assert told in result.content[0].text
    assert _logged(caplog) == [logging.INFO]
    assert stub_tools.vault.reader.mock_calls == []


@pytest.mark.small
@pytest.mark.parametrize(
    ("tool", "wrong"),
    [
        # Of the library, and not offered.
        ("query_documents", {"order": "path"}),
        ("query_documents", {"pattern_mode": "prefix"}),
        # Not turned into a number or a text.
        ("query_documents", {"limit": True}),
        ("query_documents", {"offset": 1.5}),
        ("query_documents", {"filters": {"tags": 42}}),
        # No such choice.
        ("aggregate_documents", {"by": "year"}),
        ("search", {"query": "a", "mode": "fuzzy"}),
    ],
    ids=str,
)
async def test_the_schema_refuses_what_a_tool_does_not_take(
    stub_tools: StubTools, tool: str, wrong: dict[str, Any]
) -> None:
    result = await stub_tools.call(tool, **wrong)
    assert result.is_error
    assert list(wrong)[-1] in result.content[0].text
    assert stub_tools.vault.reader.mock_calls == []


@pytest.mark.small
async def test_an_exact_query_presents_itself(stub_tools: StubTools) -> None:
    async with Client(stub_tools.server) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
    for name, (_, _, answer) in _EXACT.items():
        tool = tools[name]
        assert tool.annotations.read_only_hint, name
        assert tool.annotations.idempotent_hint, name
        assert tool.icons, name
        assert set(tool.output_schema["required"]) == {*asdict(answer), "index_stale"}


@pytest.mark.small
async def test_a_client_can_see_the_bounds_of_a_query(stub_tools: StubTools) -> None:
    """The library refuses what is out of bounds; here a client can read them."""
    async with Client(stub_tools.server) as client:
        schemas = {tool.name: tool.input_schema for tool in await client.list_tools()}
    keys = ("enum", "minimum", "maximum", "minLength", "maxLength")
    bounds = {
        (tool, name): tuple(schema[key] for key in keys if key in schema)
        for tool in _EXACT
        for name, schema in schemas[tool]["properties"].items()
        if schema.keys() & set(keys)
    }
    scope = (["all", "metadata", "body"],)
    assert bounds == {
        ("query_documents", "scope"): scope,
        ("query_documents", "offset"): (0,),
        ("query_documents", "limit"): (1, 1000),
        ("query_documents", "chunks_per_file"): (1,),
        ("query_documents", "snippet_words"): (0,),
        ("count_documents", "scope"): scope,
        ("aggregate_documents", "by"): (["folder", "tag", "month"],),
        ("aggregate_documents", "scope"): scope,
        ("aggregate_documents", "limit"): (1, 1000),
        ("search_paths", "query"): (1, 256),
        ("search_paths", "limit"): (1, 1000),
    }


@pytest.mark.medium  # The server builds a vault of files, with its writer thread.
async def test_the_tools_answer_from_a_vault_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {
        "index.md": '---\nokf_version: "0.2"\n---\n# Index\n',
        "a.md": "---\ntags: [x, y]\n---\n# A\n\ntarget one two three\n",
        "n/target.md": "---\ntags: [x]\n---\n# B\n\nother\n",
        "n/targat.md": "---\ntags: [z]\nstatus: draft\n---\n# C\n\ntarget\n",
    }
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(exist_ok=True)
        (tmp_path / path).write_text(text)
        os.utime(tmp_path / path, (1700000000, 1700000000))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEXED_FIELDS", "tags")

    async with Client(make_server()) as client:

        async def ask(tool: str, **arguments: Any) -> Any:
            data = (await client.call_tool(tool, arguments)).structured_content
            return data["result"] if tool == "search" else data

        hits = await ask("search", query="target", wait_for_pending_writes=True)
        assert {"a.md", "n/targat.md"} <= {hit["path"] for hit in hits}
        hits = await ask("search", query="target", folder="n")
        assert {hit["path"]: hit["okf"]["status"] for hit in hits} == {
            "n/target.md": "stable",
            "n/targat.md": "draft",
        }

        for predicates, paths in [
            ({"query": "target", "scope": "body"}, {"a.md", "n/targat.md"}),
            ({"query": "target", "scope": "metadata"}, {"n/target.md"}),
            ({"filters": {"tags": "x"}}, {"a.md", "n/target.md"}),
            ({"folder": "n", "pattern": "*gat*"}, {"n/targat.md"}),
            ({"modified_before": "2023-01-01T00:00:00Z"}, set()),
        ]:
            page = await ask("query_documents", **predicates)
            count = await ask("count_documents", **predicates)
            groups = await ask("aggregate_documents", by="folder", **predicates)
            assert {item["path"] for item in page["items"]} == paths
            totals = {page["total"], count["total"], groups["total"]}
            assert totals == {len(paths)}

        found = await ask("search_paths", query="target", fuzzy=True)
        assert [item["path"] for item in found["items"]] == [
            "n/target.md",
            "n/targat.md",
        ]
        assert found["coverage"] == "complete"

        for tool, arguments, told in [
            ("count_documents", {"filters": {"status": "draft"}}, "status"),
            ("search", {"query": "a", "mode": "semantic"}, "not enabled"),
        ]:
            refused = await client.call_tool(tool, arguments, raise_on_error=False)
            assert refused.is_error
            assert told in refused.content[0].text
