"""The tools that read and list notes: what each asks of the vault and answers.

What the vault finds is tested where it is found: ``test_managers_search.py``
for the listings, ``test_managers_document_read.py`` for a note and its outline,
``test_managers_artifacts.py`` for an attachment and ``test_citations.py`` for
the sources. ``test_cli_read.py`` has the payload of one read.
"""

from __future__ import annotations

import base64
from dataclasses import asdict
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, call

import pytest
from fastmcp import Client

from markdown_vault_mcp.citations import CitationReport
from markdown_vault_mcp.exceptions import DocumentNotFoundError, InvalidRequestError
from markdown_vault_mcp.types import (
    AttachmentContent,
    AttachmentInfo,
    FileEtag,
    ListedNote,
    NoteContent,
    NoteInfo,
    RevisionContent,
    SubtreeNote,
    SubtreeToc,
    TocEntry,
    VaultStats,
)
from tests.conftest import _meta_stale, _parse_tool_data
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools

_NOTE = NoteContent("n/a.md", "A", "n", "# A\n", {"tags": ["x"]}, 1.5, "e")
_REVISION = RevisionContent("n/a.md", "old.md", "abcd", "# Old\n")
_ETAG = FileEtag("n/a.md", 4, 1.5, "e")
_PICTURE = AttachmentContent("p.png", "image/png", 1, "eA==", 2.5, "f")
_LISTED: list[Any] = [
    ListedNote("n/a.md", "A", "n", {"tags": ["x"]}, 1.5, content_chars=3),
    ListedNote("bad.md", "bad", "", {}, 2.5, state="malformed"),
    AttachmentInfo("p.png", "", "image/png", 1, 2.5),
]
_RECENT = [NoteInfo("n/a.md", "A", "n", {"tags": ["x"]}, 1.5, content_chars=3)]
_HEADINGS = [TocEntry("A", 1), TocEntry("Part", 2)]
_SUBTREE = SubtreeToc("n", [SubtreeNote("n/a.md", "A", _HEADINGS, 3)], truncated=True)
_STATS = VaultStats(4, 7, 2, True, ["tags"], ["png"], 3, 1, 2)
_CITATIONS = CitationReport("n/a.md", "hash", [{"id": "s"}], [], ["issue"], ["s"], [0])
_CITING = {"resource": "urn:x", "citing": [{"path": "n/a.md"}]}

#: A tool, its arguments, what it then calls on the reader, and the answer.
_ANSWERS: list[tuple[str, dict[str, Any], Any, Any]] = [
    ("read", {"path": "n/a.md"}, call.read("n/a.md", section=None), _NOTE),
    (
        "read",
        {"path": "n/a.md", "section": "Part"},
        call.read("n/a.md", section="Part"),
        _NOTE,
    ),
    (
        "read",
        {"path": "n/a.md", "revision": "ab", "section": "Part"},
        call.read_revision("n/a.md", "ab", section="Part"),
        _REVISION,
    ),
    (
        "read",
        {"path": "n/a.md", "include_content": False},
        call.read_etag("n/a.md"),
        _ETAG,
    ),
    ("read", {"path": "p.png"}, call.read_attachment("p.png"), _PICTURE),
    (
        "list_documents",
        {},
        call.list_documents(
            folder=None, pattern=None, include_attachments=False, filters=None
        ),
        _LISTED,
    ),
    (
        "list_documents",
        {
            "folder": "",
            "pattern": "*.md",
            "include_attachments": True,
            "filters": {"tags": "x", "type": None},
        },
        call.list_documents(
            folder="",
            pattern="*.md",
            include_attachments=True,
            filters={"tags": "x", "type": None},
        ),
        _LISTED,
    ),
    ("list_folders", {}, call.list_folders(), ["", "n"]),
    ("list_tags", {}, call.list_tags("tags"), ["x", "y"]),
    ("list_tags", {"field": "cluster"}, call.list_tags("cluster"), ["x"]),
    ("get_recent", {}, call.get_recent(limit=20, folder=None), _RECENT),
    (
        "get_recent",
        {"limit": 1, "folder": ""},
        call.get_recent(limit=1, folder=""),
        _RECENT,
    ),
    (
        "inspect_citations",
        {"path": "n/a.md"},
        call.inspect_citations("n/a.md"),
        _CITATIONS,
    ),
    (
        "find_citing_notes",
        {"resource": "urn:x"},
        call.find_citing_notes("urn:x"),
        _CITING,
    ),
]


def _plain(answer: Any) -> Any:
    """*answer* as JSON has it: each record a mapping."""
    if isinstance(answer, list):
        return [_plain(item) for item in answer]
    return asdict(answer) if hasattr(answer, "__dataclass_fields__") else answer


@pytest.mark.small
@pytest.mark.parametrize(
    ("tool", "arguments", "asked", "answer"),
    _ANSWERS,
    ids=[" ".join([asked[0], *arguments]) for _, arguments, asked, _ in _ANSWERS],
)
async def test_a_request_reaches_the_vault_and_its_answer_the_client(
    stub_tools: StubTools,
    tool: str,
    arguments: dict[str, Any],
    asked: Any,
    answer: Any,
) -> None:
    reader = stub_tools.vault.reader
    getattr(reader, asked[0]).return_value = answer
    result = await stub_tools.call(tool, **arguments)
    payload = _plain(answer)
    assert result.structured_content == (
        {"result": payload} if isinstance(answer, list) else payload
    )
    assert reader.mock_calls == [asked]


@pytest.mark.small
@pytest.mark.parametrize(
    ("arguments", "asked", "answer"),
    [
        ({"path": "n/a.md"}, call("n/a.md", max_level=None, max_notes=200), _HEADINGS),
        ({"path": "n/a.md"}, call("n/a.md", max_level=None, max_notes=200), []),
        (
            {"path": "n", "max_level": 1, "max_notes": 1},
            call("n", max_level=1, max_notes=1),
            _SUBTREE,
        ),
    ],
    ids=["a note", "a note without headings", "a folder"],
)
async def test_an_outline_of_either_shape_is_a_result(
    stub_tools: StubTools, arguments: dict[str, Any], asked: Any, answer: Any
) -> None:
    """The output schema has one place for the list and for the mapping."""
    stub_tools.vault.reader.get_toc.return_value = answer
    result = await stub_tools.call("get_toc", **arguments)
    assert result.structured_content == {"result": _plain(answer)}
    assert _parse_tool_data(result) == _plain(answer)
    assert stub_tools.vault.reader.get_toc.mock_calls == [asked]


@pytest.mark.small
async def test_the_counts_come_with_the_state_of_the_bundle(
    stub_tools: StubTools,
) -> None:
    report = {"capabilities": {"read_semantics": "off"}}
    stub_tools.vault.reader.stats.return_value = _STATS
    stub_tools.vault.okf_stats_report.return_value = report
    result = await stub_tools.call("stats")
    assert result.structured_content == {**asdict(_STATS), "okf": report}


#: The tools that answer from the index, with an answer for each.
_INDEXED: dict[str, tuple[dict[str, Any], Any]] = {
    "find_citing_notes": ({"resource": "urn:x"}, _CITING),
    "get_recent": ({}, _RECENT),
    "get_toc": ({"path": "n"}, _SUBTREE),
    "list_documents": ({}, _LISTED),
    "list_folders": ({}, ["n"]),
    "list_tags": ({}, ["x"]),
    "stats": ({}, _STATS),
}


@pytest.mark.small
@pytest.mark.parametrize("wait", [False, True])
@pytest.mark.parametrize("tool", _INDEXED)
async def test_a_tool_waits_for_pending_writes_only_when_asked(
    stub_tools: StubTools, tool: str, wait: bool
) -> None:
    """The last look at the writer is for the note on how fresh the answer is."""
    arguments, answer = _INDEXED[tool]
    vault = stub_tools.vault
    vault.okf_stats_report.return_value = {}
    method = getattr(vault.reader, tool)
    method.return_value = answer
    order = Mock()
    order.attach_mock(method, "read")
    order.attach_mock(vault.index.is_drained, "drained")
    result = await stub_tools.call(tool, **arguments, wait_for_pending_writes=wait)
    names = [name for name, _, _ in order.mock_calls]
    assert names == ["drained"] * wait + ["read", "drained"]
    assert _meta_stale(result) is False


@pytest.mark.small
@pytest.mark.parametrize(
    ("tool", "arguments", "method", "refusal"),
    [
        ("read", {"path": "gone.png"}, "read_attachment", DocumentNotFoundError),
        (
            "read",
            {"path": "a.md", "include_content": False},
            "read_etag",
            DocumentNotFoundError,
        ),
        (
            "read",
            {"path": "a.md", "section": "Nope"},
            "read",
            InvalidRequestError,
        ),
        ("get_toc", {"path": "gone.md"}, "get_toc", DocumentNotFoundError),
        ("list_tags", {"field": "nope"}, "list_tags", InvalidRequestError),
        (
            "inspect_citations",
            {"path": "gone.md"},
            "inspect_citations",
            DocumentNotFoundError,
        ),
    ],
)
async def test_what_the_vault_refuses_is_told_to_the_client(
    stub_tools: StubTools,
    tool: str,
    arguments: dict[str, Any],
    method: str,
    refusal: type[Exception],
) -> None:
    getattr(stub_tools.vault.reader, method).side_effect = refusal("not like this")
    result = await stub_tools.call(tool, **arguments)
    assert result.is_error
    assert [block.text for block in result.content] == ["not like this"]


@pytest.mark.small
async def test_a_note_that_is_not_there_is_an_error(stub_tools: StubTools) -> None:
    stub_tools.vault.reader.read.return_value = None
    result = await stub_tools.call("read", path="gone.md")
    assert result.is_error
    assert "gone.md" in result.content[0].text


@pytest.mark.medium  # The server builds a vault of files, with its writer thread.
async def test_the_tools_answer_from_a_vault_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {
        "a.md": "---\ncluster: fiction\n---\n# A\n\ntop\n",
        "n/b.md": "# B\n\nintro\n\n## One\n\nfirst\n\n## Two\n\nsecond\n",
        "drafts/c.md": "# C\n",
        "_templates/daily.md": "# Daily\n",
    }
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(exist_ok=True)
        (tmp_path / path).write_text(text)
    (tmp_path / "p.pdf").write_bytes(b"%PDF raw")
    for name, value in {
        "SOURCE_DIR": str(tmp_path),
        "INDEXED_FIELDS": "cluster",
        "INDEX_EXCLUDE": "drafts/**",
        "ATTACHMENT_EXTENSIONS": "pdf",
    }.items():
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{name}", value)

    async with Client(make_server()) as client:

        async def ask(tool: str, **arguments: Any) -> Any:
            return _parse_tool_data(await client.call_tool(tool, arguments))

        stats = await ask("stats", wait_for_pending_writes=True)
        assert stats["attachment_extensions"] == ["pdf"]
        assert stats["semantic_search_available"] is False
        assert [row["path"] for row in await ask("list_documents")] == [
            "a.md",
            "n/b.md",
        ]
        rows = await ask("list_documents", include_attachments=True)
        assert {row["path"]: row["kind"] for row in rows} == {
            "a.md": "note",
            "n/b.md": "note",
            "p.pdf": "attachment",
        }
        folders = await ask("list_folders")
        assert "n" in folders
        assert "drafts" not in folders
        assert await ask("list_tags", field="cluster") == ["fiction"]
        assert [n["path"] for n in await ask("get_recent", folder="n")] == ["n/b.md"]
        assert await ask("get_toc", path="n/b.md") == [
            {"heading": "B", "level": 1},
            {"heading": "One", "level": 2},
            {"heading": "Two", "level": 2},
        ]
        # What the listing leaves out can still be read by its path.
        for path in ("drafts/c.md", "_templates/daily.md"):
            assert (await ask("read", path=path))["content"].startswith("#")
        attachment = await ask("read", path="p.pdf")
        assert base64.b64decode(attachment["content_base64"]) == b"%PDF raw"
        section = (await ask("read", path="n/b.md", section="One"))["content"]
        assert "first" in section
        assert "second" not in section
        refused = await client.call_tool(
            "read", {"path": "n/b.md", "section": "Nope"}, raise_on_error=False
        )
        assert refused.is_error
        assert "Nope" in refused.content[0].text
