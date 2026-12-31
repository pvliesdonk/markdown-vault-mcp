"""One-note literal attribution, parser exclusions and snapshot consistency."""

from __future__ import annotations

import hashlib
import os
import sys
import time
from dataclasses import asdict
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
import yaml
from fastmcp import Client

from markdown_vault_core.citations import citation_edges, inspect_citation_text
from markdown_vault_core.exceptions import (
    DocumentNotFoundError,
    DocumentUnreadableError,
    InvalidRequestError,
)
from markdown_vault_core.facets.reader import ReaderFacet
from markdown_vault_core.fts_index import INDEX_SEMANTICS_VERSION
from markdown_vault_core.managers.citations import CitationManager
from markdown_vault_core.scanner import parse_note_content
from markdown_vault_core.types import NoteContent, ParsedNote
from markdown_vault_core.vault import Vault, VaultSettings
from tests.fixtures.document_manager import document_manager
from tests.fixtures.link_index import link_index
from tests.fixtures.paths import ABSENT_DIR
from tests.fixtures.search_manager import content_store, search_manager
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from markdown_vault_core.fts_index import FTSIndex
    from markdown_vault_core.types import ListedNote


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
def test_a_tag_that_holds_a_no_break_space_is_text() -> None:
    # An HTML block would hide the marker, and the index would store no citation.
    text = _note([{"id": "a", "resource": "x"}], "<a\u00a0title>\nclaim[^a]\n")
    assert [(e.label, e.status) for e in citation_edges(text)] == [
        ("", "declared"),
        ("a", "matched"),
    ]


# Medium: the time is the only sign of the defect (#3206). It doubled with each
# attribute, to 25 s for this line; it now takes about a millisecond.
@pytest.mark.medium
def test_a_tag_with_ambiguous_attributes_is_read_in_linear_time() -> None:
    started = time.perf_counter()
    report = inspect_citation_text("one.md", "x <a" + " a=x\u00a0b" * 26 + " ![^a]")
    elapsed = time.perf_counter() - started

    assert [c.id for c in report.citations] == ["a"]
    assert elapsed < 3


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


def _facet_without_notes() -> ReaderFacet:
    """A reader over a folder that holds no file."""
    return ReaderFacet(
        search_mgr=Mock(),
        doc_mgr=document_manager(ABSENT_DIR, {}),
        git_query_mgr=Mock(),
        require_built=Mock(),
    )


@pytest.mark.small
@pytest.mark.parametrize("path", ["other.txt", "ONE.MD", "folder"])
def test_only_a_note_path_can_be_inspected(path: str) -> None:
    with pytest.raises(InvalidRequestError, match=r"not a \.md note"):
        _facet_without_notes().inspect_citations(path)


@pytest.mark.small
@pytest.mark.parametrize("path", ["missing.md", "/outside.md"])
def test_a_note_that_is_not_there_cannot_be_inspected(path: str) -> None:
    with pytest.raises(DocumentNotFoundError):
        _facet_without_notes().inspect_citations(path)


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


@pytest.mark.small
def test_citation_rows_follow_replacement_and_deletion() -> None:
    from markdown_vault_core.fts_index import FTSIndex
    from markdown_vault_core.scanner import parse_note_content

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
@pytest.mark.parametrize(
    "version",
    [
        str(INDEX_SEMANTICS_VERSION - 1),
        str(INDEX_SEMANTICS_VERSION + 1),
        "missing_table",
        "missing_column",
    ],
)
def test_citation_lookup_refuses_incompatible_semantics(
    tmp_path: Path, version: str
) -> None:
    import sqlite3

    from markdown_vault_core.exceptions import IndexUnavailableError
    from markdown_vault_core.fts_index import FTSIndex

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
@pytest.mark.parametrize(
    "version", [INDEX_SEMANTICS_VERSION - 1, INDEX_SEMANTICS_VERSION + 1]
)
def test_upgrade_reports_unconverted_after_unreadable_walk(
    tmp_path: Path, version: int
) -> None:
    from markdown_vault_core.fts_index import FTSIndex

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


def _index_of(notes: Mapping[str, str]) -> FTSIndex:
    """An in-memory index of *notes*, stamped as a completed build stamps it."""
    index = link_index(notes)
    index.set_chunking_meta(model=None, max_chunk_chars_override=None)
    return index


def _citations(
    indexed: Mapping[str, str],
    outside: Mapping[str, str] | None = None,
    *,
    content: Any = None,
    okf: bool = False,
    required: Sequence[str] = (),
) -> CitationManager:
    """A lookup over notes the index holds and served notes *outside* it.

    *content* takes the place of a content store that serves both.
    """
    index = _index_of(indexed)
    if content is None:
        content = content_store({**indexed, **(outside or {})})
    search = search_manager(
        {}, fts=index, content=content, required_frontmatter=list(required)
    )
    return CitationManager(
        index,
        lambda: okf,
        content=content,
        unindexed_notes=search.list_unindexed_notes,
    )


def _paths(rows: list[dict[str, Any]]) -> list[str]:
    return [row["path"] for row in rows]


@pytest.mark.small
class TestCitationLookup:
    """Citation lookup covers every served note, not what search admits (#1442).

    OKF north star: "Citation lookup runs over the bundle's inventory, not over
    what search admits, like every other enumeration here."
    """

    def test_only_a_note_that_cites_the_resource_is_found(self) -> None:
        resource = "https://example.invalid/source"
        source = [{"id": "a", "resource": resource}]
        cites_twice = _note(source, "Claim[^a] and again[^a] and [^missing]")
        result = _citations(
            {
                "two.md": cites_twice,
                "one.md": cites_twice,
                "link.md": f"[link]({resource})",
                "unused.md": _note(source, "unused"),
            }
        ).find_citing(resource)
        assert [(r["path"], r["labels"]) for r in result["citing"]] == [
            ("one.md", [{"label": "a", "occurrences": 2}]),
            ("two.md", [{"label": "a", "occurrences": 2}]),
        ]
        assert [
            (r["path"], r["label"], r["status"]) for r in result["diagnostics"]
        ] == [("one.md", "missing", "unmatched"), ("two.md", "missing", "unmatched")]
        assert result["unconverted_notes"] == 0
        assert result["complete"] is True

    def test_a_blank_resource_is_refused(self) -> None:
        with pytest.raises(InvalidRequestError, match="resource is blank"):
            _citations({}).find_citing("  ")

    def test_an_unresolved_label_is_reported_for_each_declared_resource(self) -> None:
        labels = 20
        sources = [{"id": f"s{n}", "resource": f"urn:{n}"} for n in range(labels)]
        sources[1]["id"] = "a"
        text = _note(sources, "[^a] " + " ".join(f"[^{n}]" for n in range(labels)))
        # A row per source and per label, not one for each pair of them.
        assert len(citation_edges(text)) == labels + labels + 1
        citations = _citations({"one.md": text})
        uncited, cited = citations.find_citing("urn:0"), citations.find_citing("urn:1")
        assert len(uncited["diagnostics"]) == len(cited["diagnostics"]) == labels
        assert _paths(uncited["citing"]) == []
        assert [(r["path"], r["labels"]) for r in cited["citing"]] == [
            ("one.md", [{"label": "a", "occurrences": 1}])
        ]

    def test_a_note_outside_the_index_is_listed_among_the_others(self) -> None:
        result = _citations(
            {"kept.md": _CITING}, {"drafts/wip.md": _CITING}
        ).find_citing("urn:s")
        assert _paths(result["citing"]) == ["drafts/wip.md", "kept.md"]
        assert _paths(result["diagnostics"]) == ["drafts/wip.md", "kept.md"]

    def test_a_note_outside_the_index_reports_what_it_will_once_indexed(self) -> None:
        outside = _citations({}, _SHAPES).find_citing("urn:s")
        indexed = _citations(_SHAPES).find_citing("urn:s")
        assert indexed["citing"], "the shapes must cite urn:s once indexed"
        assert outside["citing"] == indexed["citing"]
        assert outside["diagnostics"] == indexed["diagnostics"]

    def test_a_note_indexed_during_the_lookup_is_found_once(self) -> None:
        index = _index_of({})
        content = content_store({"before.md": _CITING, "after.md": _CITING})
        search = search_manager({}, fts=index, content=content)

        def add_to_index(path: str) -> None:
            index.upsert_note(parse_note_content(_CITING.encode(), path, 0.0))

        def list_while_indexing() -> tuple[list[ListedNote], bool]:
            add_to_index("before.md")
            listed = search.list_unindexed_notes()
            add_to_index("after.md")
            return listed

        citations = CitationManager(
            index, lambda: False, content=content, unindexed_notes=list_while_indexing
        )
        result = citations.find_citing("urn:s")
        label = {"label": "a", "occurrences": 1}
        assert [(r["path"], r["labels"]) for r in result["citing"]] == [
            ("after.md", [label]),
            ("before.md", [label]),
        ]

    def test_an_indexed_note_is_answered_from_the_index(self) -> None:
        edited = content_store({"one.md": _CITING})
        result = _citations({"one.md": "# Uncited\n"}, content=edited).find_citing(
            "urn:s"
        )
        assert _paths(result["citing"]) == []

    def test_a_note_missing_a_required_field_is_found(self) -> None:
        # REQUIRED_FIELDS decides index admission only (#1610): such a note
        # is an ordinary member, and its citations count.
        result = _citations(
            {}, {"untitled.md": _CITING}, required=["title"]
        ).find_citing("urn:s")
        assert _paths(result["citing"]) == ["untitled.md"]

    @pytest.mark.parametrize(
        ("resource", "found"),
        [("urn:s", ["in.md", "out.md"]), ("urn:S", []), ("urn:s ", [])],
    )
    def test_the_resource_matches_exactly(
        self, resource: str, found: list[str]
    ) -> None:
        result = _citations({"in.md": _CITING}, {"out.md": _CITING}).find_citing(
            resource
        )
        assert _paths(result["citing"]) == found

    def test_an_indexed_note_the_store_does_not_serve_is_left_out(self) -> None:
        # The templates folder is metadata, never a note (storage north star),
        # even where the index still holds its rows.
        notes = {"kept.md": _CITING, "_templates/daily.md": _CITING}
        content = content_store(notes)
        content.serves.side_effect = lambda path: not path.startswith("_templates/")
        result = _citations(notes, content=content).find_citing("urn:s")
        assert _paths(result["citing"]) == ["kept.md"]
        assert _paths(result["diagnostics"]) == ["kept.md"]

    @pytest.mark.parametrize(
        ("okf", "found"),
        [(False, [".wip.md", "index.md", "kept.md", "log.md"]), (True, ["kept.md"])],
    )
    def test_okf_leaves_out_reserved_files_and_dot_files(
        self, okf: bool, found: list[str]
    ) -> None:
        result = _citations(
            {".wip.md": _CITING, "index.md": _CITING, "kept.md": _CITING},
            {"log.md": _CITING},
            okf=okf,
        ).find_citing("urn:s")
        assert _paths(result["citing"]) == found
        assert _paths(result["diagnostics"]) == found

    def test_an_incomplete_walk_keeps_the_indexed_answer(self) -> None:
        # The index's rows do not depend on the walk.
        seen = content_store({"kept.md": _CITING}, complete=False)
        result = _citations(
            {"kept.md": _CITING, "locked/one.md": _CITING}, content=seen
        ).find_citing("urn:s")
        assert _paths(result["citing"]) == ["kept.md", "locked/one.md"]
        assert result["complete"] is False

    @pytest.mark.parametrize(("indexed", "complete"), [({}, True), (_SHAPES, False)])
    def test_an_empty_folder_is_complete_only_without_indexed_notes(
        self, indexed: dict[str, str], complete: bool
    ) -> None:
        # An empty root reads as an incomplete walk (#1791); with nothing
        # indexed either, nothing can be missing.
        nothing = content_store({}, complete=False)
        result = _citations(indexed, content=nothing).find_citing("urn:s")
        assert result["complete"] is complete

    def test_a_declaring_note_that_cannot_be_read_is_reported(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        def head_only(_path: str, limit: int) -> str | None:
            # The bounded read succeeds; the whole-note read does not.
            return None if limit == sys.maxsize else _CITING

        content = content_store({"kept.md": _CITING, "drafts/wip.md": _CITING})
        content.read_head.side_effect = head_only
        result = _citations({"kept.md": _CITING}, content=content).find_citing("urn:s")
        assert _paths(result["citing"]) == ["kept.md"]
        assert result["complete"] is False
        assert (
            "citation_note_unread path=drafts/wip.md reason=unreadable"
            in caplog.messages
        )

    def test_a_note_declaring_another_resource_is_not_read_whole(self) -> None:
        other = _CITING.replace("urn:s", "urn:S")
        content = content_store({"other.md": other})
        content.read_head.side_effect = lambda _path, limit: (
            None if limit == sys.maxsize else other
        )
        result = _citations({}, content=content).find_citing("urn:s")
        assert result["complete"] is True


# A vault starts its writer thread, so this cannot be small.
@pytest.mark.medium
@pytest.mark.parametrize(
    ("index", "found"),
    [
        ('---\nokf_version: "0.3"\n---\n', ["drafts/wip.md", "kept.md"]),
        ("# No bundle\n", ["drafts/wip.md", "kept.md", "log.md"]),
    ],
)
def test_a_vault_looks_up_citations_over_what_it_serves(
    tmp_path: Path, index: str, found: list[str]
) -> None:
    for path in ("kept.md", "drafts/wip.md", "_templates/daily.md", "log.md"):
        (tmp_path / path).parent.mkdir(exist_ok=True)
        (tmp_path / path).write_text(_CITING, encoding="utf-8")
    (tmp_path / "index.md").write_text(index, encoding="utf-8")
    settings = VaultSettings(
        exclude_patterns=["drafts/**"], templates_folder="_templates", okf_mode="auto"
    )
    vault = Vault(source_dir=tmp_path, settings=settings)
    try:
        vault.index.build_index()
        result = vault.reader.find_citing_notes("urn:s")
    finally:
        vault.close()
    assert _paths(result["citing"]) == found
    assert result["complete"] is True
