"""Missing-type filtering covers the indexed note population."""

from pathlib import Path
from typing import Any, Literal

import pytest
from fastmcp import Client

from tests.conftest import _parse_tool_data, wait_for_mcp_writer_drain
from tests.server_factory import make_server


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


def test_missing_type_respects_admission_and_reserved_paths(tmp_path: Path) -> None:
    """Both manager paths apply the selector to admitted non-reserved notes."""
    from markdown_vault_mcp.fts_index import FTSIndex
    from markdown_vault_mcp.managers.search import SearchManager
    from markdown_vault_mcp.okf import OkfDetector
    from markdown_vault_mcp.scanner import scan_directory

    notes = {
        "index.md": '---\nokf_version: "0.2"\n---\nZebra',
        "log.md": "Zebra",
        "nested/index.md": "Zebra",
        "absent.md": "Zebra",
        "excluded.md": "Zebra",
    }
    for path, content in notes.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    fts = FTSIndex(db_path=":memory:")
    for note in scan_directory(tmp_path, exclude_patterns=["excluded.md"]):
        fts.upsert_note(note)
    mgr = SearchManager(
        fts=fts,
        source_dir=tmp_path,
        okf_detector=OkfDetector(tmp_path),
        exclude_patterns=["excluded.md"],
    )
    assert {row.path for row in mgr.list()} == {
        "index.md",
        "log.md",
        "nested/index.md",
        "absent.md",
    }
    assert {row.path for row in mgr.list(filters={"type": None})} == {"absent.md"}
    assert {
        row.path for row in mgr.search("zebra", mode="keyword", filters={"type": None})
    } == {"absent.md"}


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
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: Literal["keyword", "semantic", "hybrid"],
    crowded: bool,
) -> None:
    """Typed hits cannot crowd the eligible notes out of either search channel."""
    from markdown_vault_mcp.fts_index import FTSIndex
    from markdown_vault_mcp.managers.search import SearchManager
    from markdown_vault_mcp.okf import OkfDetector
    from markdown_vault_mcp.scanner import scan_directory
    from tests.conftest import MockEmbeddingProvider

    (tmp_path / "index.md").write_text('---\nokf_version: "0.2"\n---\nIndex')
    for i in range(300):
        (tmp_path / f"typed{i:03}.md").write_text(
            "---\ntype: Playbook\ntags: [keep]\n---\n" + "zebra " * 20
        )
    (tmp_path / "missing.md").write_text("---\ntags: [keep]\n---\nzebra")
    (tmp_path / "other.md").write_text("---\ntags: [other]\n---\nzebra")
    fts = FTSIndex(db_path=":memory:", indexed_frontmatter_fields=["type", "tags"])
    for note in scan_directory(tmp_path):
        fts.upsert_note(note)

    class CountingProvider(MockEmbeddingProvider):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        def embed_query(self, texts: list[str]) -> list[list[float]]:
            self.calls += 1
            return super().embed_query(texts)

    provider = CountingProvider()
    mgr = SearchManager(
        fts=fts,
        source_dir=tmp_path,
        indexed_frontmatter_fields=["type", "tags"],
        okf_detector=OkfDetector(tmp_path),
        embedding_provider=provider,
    )
    paths = [f"typed{i % 300:03}.md" for i in range(4100)] + ["other.md", "missing.md"]
    if not crowded:
        paths.insert(0, paths.pop())
    ranking = [
        {
            "path": path,
            "title": path,
            "folder": "",
            "heading": None,
            "content": "zebra",
            "score": 1 - i / 10000,
            "start_line": 1,
        }
        for i, path in enumerate(paths)
    ]
    calls: list[int] = []

    class FakeStore:
        count = len(ranking)

        class identity:
            dimension = 32

        def search(
            self, _vector: list[float], *, limit: int, folder: str | None
        ) -> list[dict[str, Any]]:
            assert folder is None
            calls.append(limit)
            return ranking[:limit]

    monkeypatch.setattr(mgr, "_load_vectors", lambda: FakeStore())
    results = mgr.search(
        "zebra", mode=mode, limit=1, filters={"type": None, "tags": "keep"}
    )
    assert [row.path for row in results] == ["missing.md"]
    if mode != "keyword":
        if crowded:
            assert len(calls) > 1 and calls[-1] >= len(ranking)
        else:
            assert len(calls) == 1
        assert provider.calls == 1


@pytest.mark.parametrize(
    "active,filters",
    [
        (False, {"type": None}),
        (True, {"tags": None}),
        (True, {"type": None, "stale": None}),
    ],
)
def test_unsupported_null_is_rejected(
    tmp_path: Path, active: bool, filters: dict[str, str | None]
) -> None:
    """Only null type on an active bundle has missing-type semantics."""
    from markdown_vault_mcp.exceptions import InvalidRequestError
    from markdown_vault_mcp.fts_index import FTSIndex
    from markdown_vault_mcp.managers.search import SearchManager
    from markdown_vault_mcp.okf import OkfDetector

    mgr = SearchManager(
        fts=FTSIndex(db_path=":memory:"),
        source_dir=tmp_path,
        okf_detector=OkfDetector(tmp_path, mode="on" if active else "off"),
    )
    with pytest.raises(InvalidRequestError, match="null is supported only for type"):
        mgr.search("zebra", mode="keyword", filters=filters)
    with pytest.raises(InvalidRequestError, match="null is supported only for type"):
        mgr.list(filters=filters)


def test_plain_list_filter_does_not_probe_okf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ordinary equality listing does not inspect the OKF declaration."""
    from markdown_vault_mcp.fts_index import FTSIndex
    from markdown_vault_mcp.managers.search import SearchManager
    from markdown_vault_mcp.okf import OkfDetector
    from markdown_vault_mcp.scanner import scan_directory

    (tmp_path / "note.md").write_text("---\ntags: [x]\n---\nNote")
    fts = FTSIndex(db_path=":memory:")
    for note in scan_directory(tmp_path):
        fts.upsert_note(note)
    detector = OkfDetector(tmp_path)

    def unexpected_state() -> None:
        pytest.fail("plain filters must not inspect OKF state")

    monkeypatch.setattr(detector, "state", unexpected_state)
    mgr = SearchManager(fts=fts, source_dir=tmp_path, okf_detector=detector)
    assert [row.path for row in mgr.list(filters={"tags": "x"})] == ["note.md"]


_UNTYPED_BUNDLE = {
    "index.md": '---\nokf_version: "0.3"\n---\nZebra',
    "log.md": "Zebra",
    "sub/index.md": "Zebra",
    "absent.md": "Zebra",
    "null.md": "---\ntype: null\n---\nZebra",
    "empty.md": '---\ntype: ""\n---\nZebra',
    "list.md": "---\ntype: []\n---\nZebra",
    "typed.md": "---\ntype: Playbook\n---\nZebra",
    ".hidden/absent.md": "Zebra",
    "notes/.wip.md": "Zebra",
}
_UNTYPED_MEMBERS = {"absent.md", "null.md", "empty.md", "list.md"}


@pytest.mark.parametrize("surface", ["list", "keyword", "semantic", "hybrid"])
def test_missing_type_matches_untyped_bundle_members_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, surface: str
) -> None:
    """Absent, null, empty and [] match; reserved and dot paths never do."""
    from markdown_vault_mcp.fts_index import FTSIndex
    from markdown_vault_mcp.managers.search import SearchManager
    from markdown_vault_mcp.okf import OkfDetector
    from markdown_vault_mcp.scanner import scan_directory
    from tests.conftest import MockEmbeddingProvider

    for path, content in _UNTYPED_BUNDLE.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    fts = FTSIndex(db_path=":memory:")
    for note in scan_directory(tmp_path):
        fts.upsert_note(note)
    assert {row["path"] for row in fts.list_notes()} == set(_UNTYPED_BUNDLE)
    mgr = SearchManager(
        fts=fts,
        source_dir=tmp_path,
        okf_detector=OkfDetector(tmp_path),
        embedding_provider=MockEmbeddingProvider(),
    )
    ranking = [
        {
            "path": path,
            "title": path,
            "folder": "",
            "heading": None,
            "content": "zebra",
            "score": 1 - i / 100,
            "start_line": 1,
        }
        for i, path in enumerate(sorted(_UNTYPED_BUNDLE))
    ]

    class FakeStore:
        count = len(ranking)

        class identity:
            dimension = 32

        def search(
            self, _vector: list[float], *, limit: int, folder: str | None
        ) -> list[dict[str, Any]]:
            assert folder is None
            return ranking[:limit]

    monkeypatch.setattr(mgr, "_load_vectors", lambda: FakeStore())
    filters: dict[str, str | None] = {"type": None}
    if surface == "list":
        paths = {row.path for row in mgr.list(filters=filters)}
    else:
        paths = {
            row.path
            for row in mgr.search("zebra", mode=surface, limit=50, filters=filters)
        }
    assert paths == _UNTYPED_MEMBERS


def test_missing_type_agrees_with_untyped_count(tmp_path: Path) -> None:
    """The selector and okf_stats share one reading of an untyped note."""
    from markdown_vault_mcp.fts_index import FTSIndex
    from markdown_vault_mcp.managers.search import SearchManager
    from markdown_vault_mcp.okf import OkfDetector
    from markdown_vault_mcp.scanner import scan_directory

    notes = {
        **_UNTYPED_BUNDLE,
        "number.md": "---\ntype: 42\n---\nZebra",
        "blank.md": "---\ntype: '   '\n---\nZebra",
    }
    for path, content in notes.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    fts = FTSIndex(db_path=":memory:")
    for note in scan_directory(tmp_path):
        fts.upsert_note(note)
    mgr = SearchManager(
        fts=fts, source_dir=tmp_path, okf_detector=OkfDetector(tmp_path)
    )
    listed = {row.path for row in mgr.list(filters={"type": None})}
    assert listed == _UNTYPED_MEMBERS | {"number.md", "blank.md"}
    stats = mgr.okf_stats()
    assert stats is not None
    assert stats["untyped_count"] == len(listed)
