"""One-note literal attribution, parser exclusions and snapshot consistency."""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import asdict
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
import yaml
from fastmcp import Client

from markdown_vault_mcp.citations import inspect_citation_text
from markdown_vault_mcp.exceptions import (
    DocumentNotFoundError,
    DocumentUnreadableError,
    InvalidRequestError,
    NoteTooLargeError,
)
from markdown_vault_mcp.facets.reader import ReaderFacet
from markdown_vault_mcp.types import NoteContent, ParsedNote
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path


def _note(sources: object, body: str) -> str:
    return f"---\n{yaml.safe_dump({'sources': sources})}---\n{body}"


@pytest.mark.small
def test_literal_join_and_stable_ids() -> None:
    sources = [
        {"id": "a", "resource": "all queries in project X", "unknown": {"keep": 1}},
        {"id": "B", "resource": "../local.md"},
        {"id": " a ", "resource": "urn:scope"},
        {"resource": "https://example.invalid"},
    ]
    report = inspect_citation_text(
        "one.md", _note(sources, "`events_` claim[^a][^B] again[^a] missing[^b].")
    )
    assert report.sources == sources
    assert [
        (c.id, c.status, c.occurrences, c.source_indices) for c in report.citations
    ] == [("a", "matched", 2, [0]), ("B", "matched", 1, [1]), ("b", "unmatched", 1, [])]
    assert report.unkeyed_source_indices == [3]
    assert report.source_issues == []
    reordered = inspect_citation_text(
        "one.md", _note(list(reversed(sources)), "[^a][^B]")
    )
    assert [c.id for c in reordered.citations] == ["a", "B"]
    assert reordered.citations[0].source_indices == [3]
    assert "not support or truth" in report.scope


@pytest.mark.small
def test_duplicate_ids_are_ambiguous_even_when_resources_equal() -> None:
    sources = [{"id": "a", "resource": "same"}] * 2
    report = inspect_citation_text("one.md", _note(sources, "claim[^a]"))
    assert report.citations[0].status == "ambiguous"
    assert report.citations[0].source_indices == [0, 1]
    assert report.duplicate_ids == ["a"]
    unused = inspect_citation_text("one.md", _note(sources, "No markers"))
    assert unused.citations == []
    assert unused.duplicate_ids == ["a"]


@pytest.mark.small
@pytest.mark.parametrize("sources", ["wrong", 42])
def test_a_single_non_mapping_source_is_visible(sources: object) -> None:
    # OKF 0.3 §11.2 rule 2: one item is a list with one item (#2429).
    report = inspect_citation_text("one.md", _note(sources, "[^a]"))
    assert report.sources == sources
    assert report.source_issues == ["sources[0] is not a mapping"]
    assert report.citations[0].status == "unmatched"


@pytest.mark.small
@pytest.mark.parametrize("sources", [None, "", []])
def test_an_absent_source_collection_reports_nothing(sources: object) -> None:
    # §11.2 rule 1: null, "" and [] are the same as an absent key.
    report = inspect_citation_text("one.md", _note(sources, "[^a]"))
    assert report.source_issues == []
    assert report.citations[0].status == "unmatched"


@pytest.mark.small
def test_a_single_source_mapping_is_joined() -> None:
    source = {"id": "a", "resource": "urn:s"}
    report = inspect_citation_text("one.md", _note(source, "[^a]"))
    assert report.sources == source
    assert report.source_issues == []
    assert report.citations[0].status == "matched"
    assert report.citations[0].source_indices == [0]
    keyless = inspect_citation_text("one.md", _note({"id": "a"}, "[^a]"))
    assert keyless.source_issues == [
        "sources[0].resource is missing or not a nonempty string"
    ]


@pytest.mark.small
def test_a_single_source_mapping_yields_citation_edges() -> None:
    from markdown_vault_mcp.citations import citation_edges

    edges = citation_edges(_note({"id": "s", "resource": "https://x"}, "[^s]"))
    assert [(e.label, e.status, e.resource) for e in edges] == [
        ("", "declared", "https://x"),
        ("s", "matched", "https://x"),
    ]


@pytest.mark.small
def test_malformed_records_do_not_hide_literal_matches() -> None:
    sources = [
        False,
        {"id": 12, "resource": "ok"},
        {"id": "a"},
        {"resource": "scope"},
        {"id": "", "resource": 42},
    ]
    report = inspect_citation_text("one.md", _note(sources, "[^a][^12]"))
    assert report.sources == sources
    assert len(report.source_issues) == 5
    assert report.unkeyed_source_indices == [3]
    assert report.citations[0].status == "matched"
    assert report.citations[1].status == "unmatched"


@pytest.mark.small
@pytest.mark.parametrize(
    "body",
    [
        "`[^a]`",
        "``[^a]``",
        "`line\n[^a]`",
        "~~~\n[^a]\n~~~",
        "```python\n[^a]",
        "    [^a]",
        "\\[^a]",
        "[^a]: prose",
        "[^x]: prose\n\n    continuation[^a]",
        "[link](note.md)",
        "[^a](note.md)",
        "[label][^a]",
        "[text [^a]](note.md)",
        "![alt [^a]](image.png)",
        "[[note|[^a]]]",
        "[[[^a]]]",
        "[[unclosed [^a]",
        "[text [^a]][nav]\n\n[nav]: note.md",
        "[^a][nav]\n\n[nav]: note.md",
        "<!--\n\n[^a]\n\n-->",
        "<script>\n\n[^a]\n\n</script>",
        '<span title="[^a]">text</span>',
        "[^two words]",
        "[^escaped\\]label]",
    ],
)
def test_non_citation_contexts(body: str) -> None:
    assert inspect_citation_text("one.md", body).citations == []


@pytest.mark.small
@pytest.mark.parametrize(
    "body",
    [
        "Claim `events_`[^a].",
        "[navigation](note.md) claim[^a].",
        "[navigation](note.md)[^a]",
        "See [[Other note]][^a]",
        "See [[Other note|alias]][^a].",
        "- List claim[^a]",
        "> Quote claim[^a]",
        "# Heading[^a]",
        "\\\\[^a]",
        "`unclosed text[^a]",
        "````\n[^hidden]\n```\n[^hidden]\n````\n\n[^a]",
        "<!--[^hidden]-->\n\n[^a]",
        "[^definition]: prose[^hidden]\n\nClaim[^a]",
    ],
)
def test_prose_around_excluded_contexts(body: str) -> None:
    assert [c.id for c in inspect_citation_text("one.md", body).citations] == ["a"]


@pytest.mark.small
def test_frontmatter_is_not_scanned_and_digest_covers_returned_text() -> None:
    content = _note([{"id": "a", "resource": "[^hidden]"}], "Claim[^a]\n").replace(
        "\n", "\r\n"
    )
    report = inspect_citation_text("one.md", content)
    assert [c.id for c in report.citations] == ["a"]
    assert (
        report.returned_text_sha256
        == hashlib.sha256(content.replace("\r\n", "\n").encode()).hexdigest()
    )
    assert inspect_citation_text("one.md", "plain").source_issues == []


@pytest.mark.small
def test_long_delimiters_and_repeated_markers() -> None:
    body = "`" * 16000 + "\n[^hidden]\n" + "`" * 16000 + "\n\n" + "[^a]" * 4000
    report = inspect_citation_text("one.md", body)
    assert len(report.citations) == 1
    assert report.citations[0].occurrences == 4000


@pytest.mark.small
def test_facet_uses_only_returned_content_snapshot() -> None:
    content = _note([{"id": "new", "resource": "new-scope"}], "Claim[^new]")
    manager = Mock()
    manager.read.return_value = NoteContent(
        path="one.md",
        title="old",
        folder="",
        content=content,
        frontmatter={"sources": [{"id": "old", "resource": "old"}]},
        modified_at=0,
        etag="old-file-etag",
    )
    reader = ReaderFacet(
        search_mgr=Mock(), doc_mgr=manager, git_query_mgr=Mock(), require_built=Mock()
    )
    report = reader.inspect_citations("one.md")
    manager.read.assert_called_once_with("one.md", section=None)
    assert report.citations[0].id == "new"
    assert report.citations[0].status == "matched"
    assert report.sources == [{"id": "new", "resource": "new-scope"}]
    assert report.returned_text_sha256 == hashlib.sha256(content.encode()).hexdigest()
    assert "etag" not in asdict(report)


@pytest.mark.medium
def test_facet_keeps_existing_access_and_size_limits(tmp_path: Path) -> None:
    (tmp_path / "one.md").write_text("Claim[^a]", encoding="utf-8")
    (tmp_path / "other.txt").write_text("Claim[^a]", encoding="utf-8")
    vault = Vault(source_dir=tmp_path, settings=VaultSettings(max_note_read_bytes=5))
    try:
        with pytest.raises(NoteTooLargeError):
            vault.reader.inspect_citations("one.md")
        for path in ["other.txt", "ONE.MD", "folder"]:
            with pytest.raises(InvalidRequestError, match=r"not a \.md note"):
                vault.reader.inspect_citations(path)
        for path in ["missing.md", "/outside.md"]:
            with pytest.raises(DocumentNotFoundError):
                vault.reader.inspect_citations(path)
    finally:
        vault.close()


@pytest.mark.medium
async def test_tool_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    content = _note([{"id": "a", "resource": "never fetched"}], "Claim[^a]")
    (tmp_path / "one.md").write_text(content, encoding="utf-8")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
    async with Client(make_server()) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        tool = tools["inspect_citations"]
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint
        assert tool.annotations.title == "Inspect Note Citations"
        assert tool.icons
        reply = await client.call_tool("inspect_citations", {"path": "one.md"})
        assert reply.structured_content == asdict(
            inspect_citation_text("one.md", content)
        )
        with pytest.raises(Exception, match=r"Document not found: 'missing\.md'"):
            await client.call_tool("inspect_citations", {"path": "missing.md"})


@pytest.mark.small
def test_newer_unparseable_snapshot_is_unreadable_not_empty() -> None:
    manager = Mock()
    manager.read.return_value = NoteContent(
        path="one.md",
        title="old",
        folder="",
        content="---\nsources: [\n---\n[^new]",
        frontmatter={"sources": [{"id": "old", "resource": "old"}]},
        modified_at=0,
        etag="old-etag",
    )
    reader = ReaderFacet(
        search_mgr=Mock(), doc_mgr=manager, git_query_mgr=Mock(), require_built=Mock()
    )
    with pytest.raises(DocumentUnreadableError) as exc:
        reader.inspect_citations("one.md")
    assert isinstance(exc.value.__cause__, yaml.YAMLError)


@pytest.mark.small
@pytest.mark.parametrize(
    "body", ["[^a](", "[^a][]", "[^a][undefined]", "[text][^a]", "[t][ref][^a]"]
)
def test_incomplete_navigation_shapes_are_not_citations(body: str) -> None:
    assert inspect_citation_text("one.md", body).citations == []


@pytest.mark.small
def test_definition_interrupts_paragraph_without_becoming_a_marker() -> None:
    report = inspect_citation_text(
        "one.md", "Claim[^a]\n[^definition]: prose[^hidden]\n"
    )
    assert [citation.id for citation in report.citations] == ["a"]


@pytest.mark.small
def test_unresolved_labels_are_stored_once_per_note() -> None:
    from markdown_vault_mcp.citations import citation_edges

    multi = _note(
        [
            {"id": "a", "resource": "urn:one"},
            {"id": "b", "resource": "urn:two"},
            {"resource": "urn:one"},
        ],
        "[^a] [^missing]",
    )
    assert [(e.label, e.status, e.resource) for e in citation_edges(multi)] == [
        ("", "declared", "urn:one"),
        ("", "declared", "urn:two"),
        ("a", "matched", "urn:one"),
        ("missing", "unmatched", ""),
    ]

    # Invalid source entries declare nothing; unresolved labels keep no resource.
    sources = [
        False,
        {"id": "a", "resource": "urn:s"},
        {"id": "a", "resource": "urn:s"},
        {"id": "missing"},
        {"id": "blank", "resource": "   "},
    ]
    edges = citation_edges(_note(sources, "[^a] [^unknown] [^missing] [^blank]"))
    assert [(e.label, e.status, e.resource) for e in edges] == [
        ("", "declared", "urn:s"),
        ("a", "ambiguous", ""),
        ("unknown", "unmatched", ""),
        ("missing", "invalid_resource", ""),
        ("blank", "invalid_resource", ""),
    ]
    assert (
        citation_edges(_note({"bad": {"id": "a", "resource": "urn:s"}}, "[^a]")) == []
    )
    text = "---\nsources:\n  - id: a\n    resource: urn:s\n---\n[^a]\n"
    for newline in ("\r", "\r\n"):
        assert citation_edges(text.replace("\n", newline))[1].resource == "urn:s"


@pytest.mark.medium
def test_unresolved_rows_are_linear_and_reach_each_declared_resource(
    tmp_path: Path,
) -> None:
    resources = [f"urn:source:{n}" for n in range(250)]
    sources = [
        {"id": f"source{n}", "resource": resource}
        for n, resource in enumerate(resources)
    ]
    sources[1]["id"] = "a"
    body = "[^a] " + " ".join(f"[^{n}]" for n in range(250))
    (tmp_path / "one.md").write_text(_note(sources, body), encoding="utf-8")
    vault = Vault(source_dir=tmp_path)
    try:
        vault.index.build_index()
        first = vault.reader.find_citing_notes(resources[0])
        second = vault.reader.find_citing_notes(resources[1])
        assert [r["path"] for r in first["citing"]] == []
        assert len(first["diagnostics"]) == len(second["diagnostics"]) == 250
        assert [(r["path"], r["labels"][0]["label"]) for r in second["citing"]] == [
            ("one.md", "a")
        ]
        count = vault._fts._conn().execute("SELECT count(*) FROM citations")
        assert count.fetchone()[0] == len(resources) + 251
    finally:
        vault.close()


@pytest.mark.medium
def test_reverse_citations_are_distinct_from_links(tmp_path: Path) -> None:
    resource = "https://example.invalid/source"
    for name in ("one", "two", "three"):
        (tmp_path / f"{name}.md").write_text(
            _note(
                [{"id": "a", "resource": resource}],
                "Claim[^a] and again[^a] and [^missing]",
            ),
            encoding="utf-8",
        )
    (tmp_path / "link.md").write_text(f"[link]({resource})", encoding="utf-8")
    (tmp_path / "unused.md").write_text(
        _note([{"id": "a", "resource": resource}], "unused"), encoding="utf-8"
    )
    vault = Vault(source_dir=tmp_path)
    try:
        vault.index.build_index()
        result = vault.reader.find_citing_notes(resource)
        assert [row["path"] for row in result["citing"]] == [
            "one.md",
            "three.md",
            "two.md",
        ]
        assert all(
            row["labels"] == [{"label": "a", "occurrences": 2}]
            for row in result["citing"]
        )
        assert result["unconverted_notes"] == 0
        assert [
            (r["path"], r["label"], r["status"]) for r in result["diagnostics"]
        ] == [
            (name, "missing", "unmatched") for name in ("one.md", "three.md", "two.md")
        ]
        with pytest.raises(InvalidRequestError):
            vault.reader.find_citing_notes("  ")
    finally:
        vault.close()


@pytest.mark.small
def test_citation_rows_follow_replacement_and_deletion() -> None:
    from markdown_vault_mcp.fts_index import FTSIndex
    from markdown_vault_mcp.scanner import parse_note_content

    def parsed(text: str) -> ParsedNote:
        return parse_note_content(text.encode("utf-8"), "one.md", 0.0)

    index = FTSIndex(":memory:")
    try:
        index.upsert_note(parsed(_note([{"id": "a", "resource": "urn:one"}], "[^a]")))
        index.set_chunking_meta(model=None, max_chunk_chars_override=None)
        assert len(index.get_citation_rows("urn:one")[0]) == 1
        index.upsert_note(parsed(_note([{"id": "b", "resource": "urn:two"}], "[^b]")))
        assert index.get_citation_rows("urn:one")[0] == []
        assert len(index.get_citation_rows("urn:two")[0]) == 1
        index.delete_by_path("one.md")
        assert index.get_citation_rows("urn:two")[0] == []
    finally:
        index.close()


@pytest.mark.medium
async def test_reverse_lookup_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "one.md").write_text(
        _note([{"id": "a", "resource": "urn:source"}], "[^a]"), encoding="utf-8"
    )
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    async with Client(make_server()) as client:
        reply = await client.call_tool("find_citing_notes", {"resource": "urn:source"})
        assert reply.structured_content["citing"][0]["path"] == "one.md"
        assert reply.meta is not None and "index_stale" in reply.meta


@pytest.mark.medium
def test_reserved_paths_follow_effective_okf_mode(tmp_path: Path) -> None:
    for name in ("index.md", "log.md"):
        (tmp_path / name).write_text(
            _note([{"id": "a", "resource": "urn:s"}], "[^a] [^x]"), encoding="utf-8"
        )
    for mode, expected in (("off", ["index.md", "log.md"]), ("on", [])):
        vault = Vault(source_dir=tmp_path, settings=VaultSettings(okf_mode=mode))
        try:
            vault.index.build_index()
            result = vault.reader.find_citing_notes("urn:s")
            assert [r["path"] for r in result["citing"]] == expected
            assert [r["path"] for r in result["diagnostics"]] == expected
        finally:
            vault.close()


@pytest.mark.medium
@pytest.mark.parametrize("version", ["12", "14", "missing_table", "missing_column"])
def test_citation_lookup_refuses_incompatible_semantics(
    tmp_path: Path, version: str
) -> None:
    import sqlite3

    from markdown_vault_mcp.exceptions import IndexUnavailableError
    from markdown_vault_mcp.fts_index import FTSIndex

    db = tmp_path / "old.db"
    index = FTSIndex(db)
    # Sibling A6 (8d9f823a) and B2 (9f6d3870) stamp 13 without this schema.
    if version in ("missing_table", "missing_column"):
        index.set_chunking_meta(model=None, max_chunk_chars_override=None)
        if version == "missing_table":
            index._conn().execute("DROP TABLE citations")
        else:
            index._conn().execute(
                "INSERT INTO documents(path, title, content_hash, modified_at) VALUES('old.md', 'Old', 'hash', 0)"
            )
            index._conn().execute("ALTER TABLE documents DROP COLUMN citations_derived")
            index._conn().commit()
    index.close()
    if version not in ("missing_table", "missing_column"):
        with sqlite3.connect(db) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('index_semantics_version', ?)",
                (version,),
            )
    reader = FTSIndex(db, read_only=True)
    try:
        with pytest.raises(IndexUnavailableError) as exc:
            reader.get_citation_rows("urn:s")
        assert exc.value.reason == "never_built"
    finally:
        reader.close()
    if version == "missing_column":
        writer = FTSIndex(db)
        try:
            assert writer.get_citation_rows("urn:s")[1] == 1
        finally:
            writer.close()


@pytest.mark.medium
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root bypasses directory permissions",
)
@pytest.mark.parametrize("version", [12, 14])
def test_upgrade_reports_unconverted_after_unreadable_walk(
    tmp_path: Path, version: int
) -> None:
    from markdown_vault_mcp.fts_index import FTSIndex

    root = tmp_path / "notes"
    root.mkdir()
    hidden = root / "hidden"
    hidden.mkdir()
    for path in (hidden / "one.md", root / "two.md", root / "three.md"):
        path.write_text(
            _note([{"id": "a", "resource": "urn:s"}], "[^a]"), encoding="utf-8"
        )
    db = tmp_path / "index.db"
    vault = Vault(
        source_dir=root,
        settings=VaultSettings(index_path=db, state_path=tmp_path / "state.json"),
    )
    try:
        vault.index.build_index()
        conn = vault._fts._conn()
        conn.execute("UPDATE documents SET citations_derived=?", (version,))
        conn.execute(
            "UPDATE meta SET value=? WHERE key='index_semantics_version'",
            (str(version),),
        )
        hidden.chmod(0)
        try:
            assert not vault.index.build_index().walk_complete
            result = vault.reader.find_citing_notes("urn:s")
            assert result["unconverted_notes"] == 1
            assert [r["path"] for r in result["citing"]] == ["three.md", "two.md"]
            reader = FTSIndex(db, read_only=True)
            try:
                assert reader.get_citation_rows("urn:s")[1] == 1
            finally:
                reader.close()
        finally:
            hidden.chmod(0o755)
        vault.index.reindex()
        result = vault.reader.find_citing_notes("urn:s")
        assert result["unconverted_notes"] == 0
        assert [r["path"] for r in result["citing"]] == [
            "hidden/one.md",
            "three.md",
            "two.md",
        ]
    finally:
        vault.close()
    reader = FTSIndex(db, read_only=True)
    try:
        assert reader.get_citation_rows("urn:s")[1] == 0
    finally:
        reader.close()


def _vault_with(root: Path, files: dict[str, str], **settings: object) -> Vault:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    vault = Vault(source_dir=root, settings=VaultSettings(**settings))  # type: ignore[arg-type]
    vault.index.build_index()
    return vault


_CITING = _note([{"id": "a", "resource": "urn:s"}], "Claim[^a] and [^x]\n")
#: One note per shape the citation rows take for ``urn:s``.
_SHAPES = {
    "cites.md": _CITING,
    "uncited.md": _note([{"id": "a", "resource": "urn:s"}], "No marker.\n"),
    "uncited-with-marker.md": _note(
        [{"id": "a", "resource": "urn:s"}, {"id": "b", "resource": "urn:t"}],
        "Only the other[^b].\n",
    ),
    "ambiguous.md": _note(
        [{"id": "a", "resource": "urn:s"}, {"id": "a", "resource": "urn:t"}],
        "Which[^a]?\n",
    ),
    "invalid.md": _note(
        [{"id": "a", "resource": "urn:s"}, {"id": "b", "resource": 7}],
        "Bad[^b] good[^a]\n",
    ),
    "other.md": _note([{"id": "a", "resource": "urn:t"}], "Elsewhere[^a]\n"),
}


@pytest.mark.medium
class TestCitationLookupOverTheInventory:
    """Citation lookup covers every served note, not what search admits (#1442).

    OKF north star: "Citation lookup runs over the bundle's inventory, not over
    what search admits, like every other enumeration here."
    """

    def test_finds_an_index_excluded_note(self, tmp_path: Path) -> None:
        vault = _vault_with(
            tmp_path,
            {"kept.md": _CITING, "drafts/wip.md": _CITING},
            exclude_patterns=["drafts/**"],
        )
        try:
            result = vault.reader.find_citing_notes("urn:s")
            assert [r["path"] for r in result["citing"]] == [
                "drafts/wip.md",
                "kept.md",
            ]
            assert result["citing"][0]["labels"] == [{"label": "a", "occurrences": 1}]
            assert [(r["path"], r["label"]) for r in result["diagnostics"]] == [
                ("drafts/wip.md", "x"),
                ("kept.md", "x"),
            ]
            assert result["complete"] is True
        finally:
            vault.close()

    def test_an_unindexed_note_reports_what_it_will_once_indexed(
        self, tmp_path: Path
    ) -> None:
        vault = _vault_with(tmp_path, {"seed.md": "# Seed\n"})
        try:
            for rel, text in _SHAPES.items():
                (tmp_path / rel).write_text(text, encoding="utf-8")
            unindexed = vault.reader.find_citing_notes("urn:s")
            vault.index.reindex()
            indexed = vault.reader.find_citing_notes("urn:s")
            assert indexed["citing"], "the shapes must cite urn:s once indexed"
            for key in ("citing", "diagnostics"):
                assert unindexed[key] == indexed[key]
        finally:
            vault.close()

    def test_finds_a_note_missing_a_required_field(self, tmp_path: Path) -> None:
        # REQUIRED_FIELDS decides index admission only (#1610): such a note
        # is an ordinary member, and its citations count.
        vault = _vault_with(
            tmp_path,
            {"kept.md": "---\ntitle: Kept\n---\n# K\n"},
            required_frontmatter=["title"],
        )
        try:
            (tmp_path / "untitled.md").write_text(_CITING, encoding="utf-8")
            vault.index.reindex()
            result = vault.reader.find_citing_notes("urn:s")
            assert [r["path"] for r in result["citing"]] == ["untitled.md"]
            assert [r.path for r in vault.reader.list_documents()] == [
                "kept.md",
                "untitled.md",
            ]
        finally:
            vault.close()

    def test_resource_matches_exactly(self, tmp_path: Path) -> None:
        vault = _vault_with(
            tmp_path, {"drafts/wip.md": _CITING}, exclude_patterns=["drafts/**"]
        )
        try:
            assert vault.reader.find_citing_notes("urn:S")["citing"] == []
            assert vault.reader.find_citing_notes("urn:s ")["citing"] == []
            assert vault.reader.find_citing_notes("urn:s")["citing"] != []
        finally:
            vault.close()

    def test_vault_metadata_cites_nothing(self, tmp_path: Path) -> None:
        # The templates folder is metadata, never a note (storage north star),
        # even where the index still holds its rows.
        vault = _vault_with(
            tmp_path,
            {"kept.md": _CITING, "_templates/daily.md": _CITING},
            templates_folder="_templates",
        )
        try:
            result = vault.reader.find_citing_notes("urn:s")
            assert [r["path"] for r in result["citing"]] == ["kept.md"]
            assert [r["path"] for r in result["diagnostics"]] == ["kept.md"]
        finally:
            vault.close()

    def test_an_unindexed_reserved_file_is_left_out_under_okf(
        self, tmp_path: Path
    ) -> None:
        vault = _vault_with(tmp_path, {"kept.md": _CITING}, okf_mode="on")
        try:
            (tmp_path / "log.md").write_text(_CITING, encoding="utf-8")
            result = vault.reader.find_citing_notes("urn:s")
            assert [r["path"] for r in result["citing"]] == ["kept.md"]
        finally:
            vault.close()

    @pytest.mark.skipif(
        hasattr(os, "geteuid") and os.geteuid() == 0,
        reason="root bypasses directory permissions",
    )
    def test_an_unreadable_folder_keeps_the_indexed_answer(
        self, tmp_path: Path
    ) -> None:
        vault = _vault_with(tmp_path, {"kept.md": _CITING, "locked/one.md": _CITING})
        locked = tmp_path / "locked"
        try:
            locked.chmod(0)
            result = vault.reader.find_citing_notes("urn:s")
            # The index's rows do not depend on the walk.
            assert [r["path"] for r in result["citing"]] == [
                "kept.md",
                "locked/one.md",
            ]
            assert result["complete"] is False
        finally:
            locked.chmod(0o755)
            vault.close()

    def test_a_declaring_note_that_cannot_be_read_is_reported(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        vault = _vault_with(
            tmp_path,
            {"kept.md": _CITING, "drafts/wip.md": _CITING},
            exclude_patterns=["drafts/**"],
        )
        real_read = vault._content.read_head

        def head_only(path: str, limit: int) -> str | None:
            # The bounded read succeeds; the whole-note read does not.
            return None if limit > 1_000_000 else real_read(path, limit)

        monkeypatch.setattr(vault._content, "read_head", head_only)
        caplog.set_level(
            logging.WARNING, logger="markdown_vault_mcp.managers.citations"
        )
        try:
            result = vault.reader.find_citing_notes("urn:s")
            assert [r["path"] for r in result["citing"]] == ["kept.md"]
            assert result["complete"] is False
            assert [r.args for r in caplog.records] == [("drafts/wip.md",)]
        finally:
            vault.close()

    def test_an_empty_vault_is_complete(self, tmp_path: Path) -> None:
        # An empty root reads as an incomplete walk (#1791); with nothing
        # indexed either, nothing can be missing.
        vault = _vault_with(tmp_path, {})
        try:
            result = vault.reader.find_citing_notes("urn:s")
            assert (result["citing"], result["complete"]) == ([], True)
        finally:
            vault.close()

    def test_inspect_citations_reads_an_index_excluded_note(
        self, tmp_path: Path
    ) -> None:
        vault = _vault_with(
            tmp_path, {"drafts/wip.md": _CITING}, exclude_patterns=["drafts/**"]
        )
        try:
            report = vault.reader.inspect_citations("drafts/wip.md")
            assert [c.id for c in report.citations] == ["a", "x"]
        finally:
            vault.close()
