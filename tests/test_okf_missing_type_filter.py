"""Missing-type filtering covers the indexed note population."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from fastmcp import Client

from markdown_vault_core.exceptions import InvalidRequestError
from tests.conftest import _parse_tool_data, wait_for_mcp_writer_drain
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.okf import stub_detector
from tests.fixtures.search_manager import ranked_vectors, search_manager
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path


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
