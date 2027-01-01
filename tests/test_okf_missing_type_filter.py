"""Missing-type filtering covers the indexed note population."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from fastmcp import Client

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.query_types import NoteQuery, PathQuery
from markdown_vault_core.scanner import parse_note_content
from markdown_vault_core.types import ListedNote
from tests.conftest import _parse_tool_data, wait_for_mcp_writer_drain
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.okf import stub_detector
from tests.fixtures.search_manager import content_store, ranked_vectors, search_manager
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from markdown_vault_core.managers.search import SearchManager


@pytest.mark.medium
@pytest.mark.parametrize("tool", ["search", "list_documents"])
async def test_missing_type_filter(
    tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only admitted non-reserved notes without a non-empty type match."""
    notes = {
        "index.md": '---\nokf_version: "0.2"\n---\nIndex',
        "absent.md": "Zebra",
        "number.md": "---\ntype: 42\n---\nZebra",
    }
    for path, content in notes.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
    async with Client(make_server()) as client:
        await wait_for_mcp_writer_drain(client)
        args: dict[str, Any] = {"filters": {"type": None}}
        if tool == "search":
            args.update(query="zebra", mode="keyword", limit=50)
        result = _parse_tool_data(await client.call_tool(tool, args))
        assert {row["path"] for row in result} == {"absent.md", "number.md"}
        args["filters"] = {"type": "42"}
        result = _parse_tool_data(await client.call_tool(tool, args))
        assert [row["path"] for row in result] == ["number.md"]


# Medium for its time, not for I/O: the notes have to outnumber the candidate
# pools the searches start from.
@pytest.mark.medium
@pytest.mark.parametrize(
    ("mode", "crowded"),
    [
        ("keyword", True),
        ("semantic", True),
        ("semantic", False),
        ("hybrid", True),
        ("hybrid", False),
    ],
)
def test_missing_type_search_reaches_beyond_candidate_pool(
    mode: str, crowded: bool
) -> None:
    """Typed hits cannot crowd the eligible notes out of either search channel."""
    typed = "---\ntype: Playbook\ntags: [keep]\n---\n" + "zebra " * 20
    notes = {f"typed{i:03}.md": typed for i in range(300)}
    notes["missing.md"] = "---\ntags: [keep]\n---\nzebra"
    notes["other.md"] = "---\ntags: [other]\n---\nzebra"
    paths = [f"typed{i % 300:03}.md" for i in range(4100)] + ["other.md", "missing.md"]
    if not crowded:
        paths.insert(0, paths.pop())
    store = ranked_vectors([(path, 1 - i / 10000) for i, path in enumerate(paths)])
    provider = Mock(wraps=MockEmbeddingProvider())
    manager = search_manager(
        notes,
        okf_detector=stub_detector(),
        indexed_fields=["type", "tags"],
        vectors=store,
        embedding_provider=provider,
    )
    results = manager.search(
        "zebra", mode=mode, limit=1, filters={"type": None, "tags": "keep"}
    )
    assert [row.path for row in results] == ["missing.md"]
    if mode == "keyword":
        return
    limits = [call.kwargs["limit"] for call in store.search.call_args_list]
    if crowded:
        assert len(limits) > 1 and limits[-1] >= len(paths)
    else:
        assert len(limits) == 1
    assert provider.embed_query.call_count == 1


@pytest.mark.small
@pytest.mark.parametrize(
    ("active", "filters"),
    [
        (False, {"type": None}),
        (True, {"tags": None}),
        (True, {"type": None, "stale": None}),
    ],
)
def test_unsupported_null_is_rejected(
    active: bool, filters: dict[str, str | None]
) -> None:
    """Only null type on an active bundle has missing-type semantics."""
    manager = search_manager({}, okf_detector=stub_detector(active=active))
    with pytest.raises(InvalidRequestError, match="null is supported only for type"):
        manager.search("zebra", mode="keyword", filters=filters)
    with pytest.raises(InvalidRequestError, match="null is supported only for type"):
        manager.list(filters=filters)


@pytest.mark.small
def test_plain_list_filter_does_not_probe_okf() -> None:
    """An ordinary equality listing does not inspect the OKF declaration."""
    detector = stub_detector()
    manager = search_manager(
        {"note.md": "---\ntags: [x]\n---\nNote"}, okf_detector=detector
    )
    assert [row.path for row in manager.list(filters={"tags": "x"})] == ["note.md"]
    detector.state.assert_not_called()  # type: ignore[attr-defined]


_UNTYPED_BUNDLE = {
    "index.md": '---\nokf_version: "0.3"\n---\nZebra',
    "log.md": "Zebra",
    "sub/index.md": "Zebra",
    "absent.md": "Zebra",
    "null.md": "---\ntype: null\n---\nZebra",
    "empty.md": '---\ntype: ""\n---\nZebra',
    "list.md": "---\ntype: []\n---\nZebra",
    "number.md": "---\ntype: 42\n---\nZebra",
    "blank.md": "---\ntype: '   '\n---\nZebra",
    "typed.md": "---\ntype: Playbook\n---\nZebra",
    ".hidden/absent.md": "Zebra",
    "notes/.wip.md": "Zebra",
}
_UNTYPED_MEMBERS = {
    "absent.md",
    "null.md",
    "empty.md",
    "list.md",
    "number.md",
    "blank.md",
}


@pytest.mark.small
@pytest.mark.parametrize("surface", ["list", "keyword", "semantic", "hybrid"])
def test_missing_type_matches_untyped_bundle_members_only(surface: str) -> None:
    """Every form of no type matches; reserved files and dot paths never do."""
    manager = search_manager(
        _UNTYPED_BUNDLE,
        okf_detector=stub_detector(),
        vectors=ranked_vectors([(path, 0.9) for path in _UNTYPED_BUNDLE]),
    )
    filters: dict[str, str | None] = {"type": None}
    rows: list[Any] = (
        manager.list(filters=filters)
        if surface == "list"
        else manager.search("zebra", mode=surface, limit=50, filters=filters)
    )
    assert {row.path for row in rows} == _UNTYPED_MEMBERS


@pytest.mark.small
def test_missing_type_listing_leaves_out_an_excluded_note() -> None:
    manager = search_manager(
        {"absent.md": "Zebra", "drafts/absent.md": "Zebra"},
        okf_detector=stub_detector(),
        exclude_patterns=["drafts/**"],
    )
    listed = manager.list(filters={"type": None})
    assert [row.path for row in listed] == ["absent.md"]


@pytest.mark.small
def test_okf_stats_counts_the_notes_the_filter_selects() -> None:
    stats = search_manager(_UNTYPED_BUNDLE, okf_detector=stub_detector()).okf_stats()
    assert stats is not None
    assert stats["untyped_count"] == len(_UNTYPED_MEMBERS)


@pytest.fixture
def unread_index() -> Iterator[FTSIndex]:
    """An index of two notes, one with frontmatter it could not read (#3257)."""
    index = FTSIndex(":memory:")
    for path, error in (("bad.md", "line 2: bad"), ("plain.md", None)):
        note = parse_note_content(b"Zebra", path, 0.0)
        index.upsert_note(replace(note, frontmatter_error=error))
    yield index
    index.close()


def _unread_manager(index: FTSIndex, *, complete: bool = True) -> SearchManager:
    files = {"bad.md": "Zebra", "plain.md": "Zebra"} if complete else {}
    return search_manager(
        {},
        fts=index,
        content=content_store(files, complete=complete),
        okf_detector=stub_detector(),
        vectors=ranked_vectors([("bad.md", 0.9), ("plain.md", 0.8)]),
    )


@pytest.mark.small
@pytest.mark.parametrize("surface", ["list", "lost", "keyword", "semantic", "hybrid"])
@pytest.mark.parametrize(
    "filters",
    [
        {"type": None},
        {"status": "stable"},
        {"stale": "false"},
        {"trust_tier": "unverified"},
    ],
    ids=lambda filters: next(iter(filters)),
)
def test_unread_frontmatter_matches_no_default(
    unread_index: FTSIndex, surface: str, filters: dict[str, str | None]
) -> None:
    """``lost`` lists the rows of a folder the store could not read."""
    manager = _unread_manager(unread_index, complete=surface != "lost")
    rows: list[Any] = (
        manager.list(filters=filters)
        if surface in ("list", "lost")
        else manager.search("zebra", mode=surface, limit=50, filters=filters)
    )
    assert [row.path for row in rows] == ["plain.md"]


@pytest.mark.small
def test_unread_frontmatter_is_listed_as_malformed(unread_index: FTSIndex) -> None:
    listed = _unread_manager(unread_index).list()
    assert [(row.path, row.state) for row in listed if isinstance(row, ListedNote)] == [
        ("bad.md", "malformed"),
        ("plain.md", "searchable"),
    ]


@pytest.mark.small
def test_unread_frontmatter_is_in_no_okf_count(unread_index: FTSIndex) -> None:
    stats = _unread_manager(unread_index).okf_stats()
    assert stats is not None
    assert (stats["untyped_count"], stats["status"], stats["trust"]) == (
        1,
        {"stable": 1},
        {"unverified": 1},
    )


@pytest.mark.small
@pytest.mark.parametrize("surface", ["keyword", "semantic", "hybrid", "query", "paths"])
def test_a_hit_says_why_its_frontmatter_was_not_read(
    unread_index: FTSIndex, surface: str
) -> None:
    """#3258: only the note whose frontmatter could not be read has a reason."""
    manager = _unread_manager(unread_index)
    found: dict[str, str | None]
    if surface == "query":
        page = manager.query_documents(NoteQuery(query="zebra"))
        found = {item["path"]: item["frontmatter_error"] for item in page.items}
    elif surface == "paths":
        paths = manager.search_paths(PathQuery(query="md"))
        found = {item["path"]: item["frontmatter_error"] for item in paths.items}
    else:
        hits = manager.search("zebra", mode=surface, limit=50)
        found = {hit.path: hit.frontmatter_error for hit in hits}
    assert found == {"bad.md": "line 2: bad", "plain.md": None}


@pytest.mark.small
def test_context_says_why_frontmatter_was_not_read(unread_index: FTSIndex) -> None:
    manager = _unread_manager(unread_index)
    assert manager.get_context("bad.md").frontmatter_error == "line 2: bad"
    assert manager.get_context("plain.md").frontmatter_error is None
