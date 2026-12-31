"""Tests for SearchManager over notes given as text, with no Vault."""

from __future__ import annotations

import logging
import math
import sqlite3
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, create_autospec

import pytest

from markdown_vault_core.exceptions import (
    ConfigurationError,
    DocumentNotFoundError,
    EmbeddingsNotConfiguredError,
    InvalidRequestError,
    StoreCorruptError,
)
from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.interfaces import VectorBackend
from markdown_vault_core.managers._vector_slot import VectorStoreSlot
from markdown_vault_core.managers.search import SearchManager
from markdown_vault_core.providers import EmbeddingProvider
from markdown_vault_core.scanner import HeadingChunker, parse_note_content
from markdown_vault_core.types import (
    AttachmentInfo,
    DocumentRows,
    GroupedResult,
    NoteContext,
    NoteInfo,
    SectionHit,
    VectorRow,
)
from markdown_vault_core.utils.fts import fts_row_to_note_info
from markdown_vault_core.vault import Vault, VaultSettings
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.link_index import link_index
from tests.fixtures.okf import stub_detector
from tests.fixtures.search_manager import (
    content_store,
    embedded_notes,
    ranked_vectors,
    search_manager,
    stored_vectors,
)
from tests.fixtures.vector_store_contract import doc

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: Two root notes that link to each other, and two in ``notes/``.
NOTES = {
    "alpha.md": (
        "---\ntitle: Alpha\ntags:\n  - a\n  - b\n---\n"
        "# Alpha\n\nHello world. Link to [beta](beta.md).\n"
    ),
    "beta.md": (
        "---\ntitle: Beta\ntags:\n  - b\n---\n"
        "# Beta\n\nGoodbye world. Back to [alpha](alpha.md).\n"
    ),
    "notes/gamma.md": (
        "---\ntitle: Gamma\ntags:\n  - c\n---\n"
        "# Gamma\n\nUnique gamma content in notes folder.\n"
    ),
    "notes/delta.md": "---\ntitle: Delta\n---\n# Delta\n\nDelta has no tags.\n",
}
ROOT_NOTES = {"alpha.md", "beta.md"}
FOLDER_NOTES = {"notes/gamma.md", "notes/delta.md"}


#: One note with two sections of the same heading; "beacon" ranks the first higher.
SAME_HEADING = {
    "log.md": "# Log\n## Updates\n"
    + "Beacon north\n" * 16
    + "## Updates\nBeacon south\n"
    + "Routine check\n" * 15
}


@pytest.fixture
def search_mgr() -> SearchManager:
    """A manager over ``NOTES`` in a vault without embeddings."""
    return search_manager(
        NOTES,
        indexed_fields=["tags"],
        embedding_provider=None,
        attachment_extensions=["png"],
    )


@pytest.fixture
def embedded_mgr() -> SearchManager:
    """A manager over ``NOTES`` in a vault whose embeddings are built."""
    return search_manager(NOTES, indexed_fields=["tags"], vectors=embedded_notes(NOTES))


def _paths(rows: list[Any]) -> list[str]:
    return [row.path for row in rows]


def _compass(section: SectionHit) -> str:
    """Which section of ``SAME_HEADING`` the text of *section* comes from."""
    (name,) = {name for name in ("north", "south") if name in section.content}
    return name


def _at_cosine(query: list[float], cosine: float) -> list[float]:
    """A two-dimensional unit vector whose cosine to *query* is *cosine*."""
    x, y = (value / math.hypot(*query) for value in query)
    sine = math.sqrt(1 - cosine * cosine)
    return [cosine * x - sine * y, cosine * y + sine * x]


@pytest.mark.small
def test_stats_reports_a_vault_snapshot(search_mgr: SearchManager) -> None:
    stats = search_mgr.stats()
    assert stats.document_count == 4
    assert stats.folder_count == 2
    assert stats.chunk_count == 4
    assert stats.link_count == 2  # alpha <-> beta
    assert stats.indexed_frontmatter_fields == ["tags"]
    assert stats.attachment_extensions == ["png"]
    assert stats.semantic_search_available is False


@pytest.mark.small
def test_stats_says_when_there_are_embeddings_to_search() -> None:
    assert search_manager({}).stats().semantic_search_available is True


@pytest.mark.small
def test_stats_names_the_default_attachment_extensions() -> None:
    assert {"png", "pdf"} <= set(search_manager({}).stats().attachment_extensions)


@pytest.mark.small
@pytest.mark.parametrize(
    ("configured", "reported"),
    [(["pdf", "docx"], ["docx", "pdf"]), (["*", "png"], ["*"])],
)
def test_stats_sorts_the_extensions_and_reduces_a_wildcard(
    configured: list[str], reported: list[str]
) -> None:
    manager = search_manager({}, attachment_extensions=configured)
    assert manager.stats().attachment_extensions == reported


@pytest.mark.small
class TestKeywordSearch:
    def test_returns_the_matching_notes(self, search_mgr: SearchManager) -> None:
        results = search_mgr.search("world")
        assert set(_paths(results)) == ROOT_NOTES
        assert all(isinstance(r, GroupedResult) for r in results)
        assert {r.search_type for r in results} == {"keyword"}

    def test_respects_the_limit(self, search_mgr: SearchManager) -> None:
        assert len(search_mgr.search("world", limit=1)) == 1

    def test_a_result_carries_its_frontmatter(self, search_mgr: SearchManager) -> None:
        (alpha,) = search_mgr.search("Hello")
        assert alpha.frontmatter == {"title": "Alpha", "tags": ["a", "b"]}

    def test_a_note_removed_during_the_search_has_no_frontmatter(self) -> None:
        index = Mock(spec=FTSIndex, wraps=link_index(NOTES))
        index.get_note.return_value = None
        manager = search_manager({}, fts=index)
        (alpha,) = manager.search("Hello", mode="keyword")
        assert (alpha.path, alpha.frontmatter) == ("alpha.md", {})

    def test_a_note_removed_during_the_search_matches_no_okf_filter(self) -> None:
        index = Mock(spec=FTSIndex, wraps=link_index(NOTES))
        manager = search_manager({}, fts=index, okf_detector=stub_detector())

        def found() -> list[str]:
            filters = {"stale": "false"}
            return _paths(manager.search("Hello", mode="keyword", filters=filters))

        assert found() == ["alpha.md"]
        index.get_note.return_value = None
        assert found() == []

    def test_no_match_is_an_empty_list(self, search_mgr: SearchManager) -> None:
        assert search_mgr.search("zzzznonexistent") == []

    def test_a_hyphenated_query_finds_its_note(self) -> None:
        """#866: the index quotes the hyphen instead of refusing the query."""
        manager = search_manager(
            {"slug.md": "# Slug\n\nThe vault-mcp File-back pipeline runs nightly.\n"}
        )
        results = manager.search("vault-mcp File-back", mode="keyword")
        assert _paths(results) == ["slug.md"]

    def test_the_snippet_query_is_as_wide_as_the_ranking_query(self) -> None:
        """A survivor ranked low in the first pool still gets its snippet."""
        index = Mock(spec=FTSIndex, wraps=link_index(NOTES))
        manager = search_manager({}, fts=index)
        manager.search("world", mode="keyword", limit=10)
        ranking, snippets = index.search.call_args_list
        assert ranking.kwargs["snippet_words"] is None
        assert snippets.kwargs["snippet_words"] > 0
        assert snippets.kwargs["limit"] >= ranking.kwargs["limit"] >= 60

    @pytest.mark.parametrize("snippet_words", [5, 200])
    def test_two_sections_of_one_heading_each_show_their_own_text(
        self, snippet_words: int
    ) -> None:
        """The first ranks higher, and showed the second's text (#2909)."""
        manager = search_manager(SAME_HEADING, embedding_provider=None)
        (whole,) = manager.search("beacon", mode="keyword", snippet_words=0)
        (short,) = manager.search("beacon", mode="keyword", snippet_words=snippet_words)
        (one,) = manager.search(
            "beacon", mode="keyword", snippet_words=snippet_words, chunks_per_file=1
        )
        assert [_compass(section) for section in short.sections] == ["north", "south"]
        assert [_compass(section) for section in one.sections] == ["north"]
        assert [s.score for s in short.sections] == [s.score for s in whole.sections]


@pytest.mark.small
@pytest.mark.parametrize("mode", ["semantic", "hybrid"])
def test_an_explicit_vector_mode_is_refused_without_embeddings(
    search_mgr: SearchManager, mode: Any
) -> None:
    """Never downgraded to keyword results under another label.

    A blank query is refused too, so the caller learns of the missing
    configuration instead of getting an empty list.
    """
    for query in ("alpha", ""):
        with pytest.raises(
            EmbeddingsNotConfiguredError, match=r"not enabled.*mode='keyword'"
        ):
            search_mgr.search(query, mode=mode)


class TestList:
    @pytest.mark.small
    def test_lists_every_note_without_attachments(self) -> None:
        manager = search_manager(
            NOTES, content=content_store({**NOTES, "image.png": "png"})
        )
        items = manager.list()
        assert _paths(items) == sorted(NOTES)
        assert all(isinstance(i, NoteInfo) for i in items)

    @pytest.mark.small
    def test_a_pattern_selects_by_path(self, search_mgr: SearchManager) -> None:
        assert _paths(search_mgr.list(pattern="alpha*")) == ["alpha.md"]

    @pytest.mark.small
    def test_a_star_in_a_pattern_crosses_folders(
        self, search_mgr: SearchManager
    ) -> None:
        assert _paths(search_mgr.list(pattern="n*a.md")) == sorted(FOLDER_NOTES)

    @pytest.mark.small
    def test_an_excluded_path_is_not_listed(self) -> None:
        notes = {"drafts/wip.md": "# Wip\n", "notes/final.md": "# Final\n"}
        assert _paths(search_manager(notes).list()) == list(notes)
        manager = search_manager(notes, exclude_patterns=["drafts/*"])
        assert _paths(manager.list()) == ["notes/final.md"]

    @pytest.mark.small
    def test_attachments_are_listed_on_request(self) -> None:
        """An attachment's path and folder are vault-relative, ``/``-separated."""
        files = {**NOTES, "image.png": "png", "notes/scan.png": "scan!"}
        manager = search_manager(NOTES, content=content_store(files))
        items = manager.list(include_attachments=True)
        attachments = [i for i in items if isinstance(i, AttachmentInfo)]
        assert len(items) == 6
        assert [
            (a.path, a.folder, a.kind, a.mime_type, a.size_bytes) for a in attachments
        ] == [
            ("image.png", "", "attachment", "image/png", 3),
            ("notes/scan.png", "notes", "attachment", "image/png", 5),
        ]

    @pytest.mark.small
    def test_the_folder_filter_reaches_nested_attachments(self) -> None:
        files = {"image.png": "png", "notes/scan.png": "scan!"}
        manager = search_manager({}, content=content_store(files))
        for spelling in ("notes", "notes/", "/notes", "notes\\"):
            items = manager.list(folder=spelling, include_attachments=True)
            assert _paths(items) == ["notes/scan.png"], spelling

    @pytest.mark.small
    def test_a_pattern_and_an_exclusion_select_attachments_too(self) -> None:
        files = {"a.png": "a", "b.pdf": "b", "trash/c.png": "c"}
        manager = search_manager(
            {}, content=content_store(files), exclude_patterns=["trash/**"]
        )
        listed = manager.list(pattern="*.png", include_attachments=True)
        assert _paths(listed) == ["a.png"]

    @pytest.mark.small
    def test_an_attachment_the_store_cannot_read_is_left_out_and_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        manager = search_manager({}, content=content_store({"a.png": None}))
        with caplog.at_level(logging.WARNING):
            assert manager.list(include_attachments=True) == []
        assert "attachment_skipped path=a.png reason=stat_error" in caplog.text


@pytest.mark.medium
def test_without_a_content_store_the_source_folder_is_listed(tmp_path: Path) -> None:
    """The default store takes the allowlist and leaves out hidden folders."""
    (tmp_path / ".hidden").mkdir()
    for name in ("image.png", "doc.txt", ".hidden/secret.png"):
        (tmp_path / name).write_bytes(b"x")
    manager = SearchManager(
        fts=FTSIndex(":memory:"), source_dir=tmp_path, attachment_extensions=["png"]
    )
    assert _paths(manager.list(include_attachments=True)) == ["image.png"]


@pytest.mark.medium
def test_attachments_are_listed_when_the_source_folder_is_a_link(
    tmp_path: Path,
) -> None:
    """The walk makes its paths relative to the folder as it was given."""
    real = tmp_path / "real"
    real.mkdir()
    (real / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    link = tmp_path / "vault"
    try:
        link.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation not supported here: {exc}")
    manager = SearchManager(fts=FTSIndex(":memory:"), source_dir=link)
    assert _paths(manager.list(include_attachments=True)) == ["image.png"]


@pytest.mark.small
class TestListIndexed:
    def test_lists_the_index_rows_in_path_order(self) -> None:
        """A row whose note has left the content store is listed too."""
        served = {path: text for path, text in NOTES.items() if path != "beta.md"}
        manager = search_manager(NOTES, content=content_store(served))
        assert "beta.md" not in _paths(manager.list())
        assert _paths(manager.list_indexed()) == sorted(NOTES)

    def test_a_folder_scopes_the_rows(self, search_mgr: SearchManager) -> None:
        notes = search_mgr.list_indexed(folder="notes")
        assert [(n.path, n.title) for n in notes] == [
            ("notes/delta.md", "Delta"),
            ("notes/gamma.md", "Gamma"),
        ]


@pytest.mark.small
def test_list_folders_names_every_folder(search_mgr: SearchManager) -> None:
    assert search_mgr.list_folders() == ["", "notes"]


@pytest.mark.small
class TestListTags:
    def test_returns_the_indexed_values(self, search_mgr: SearchManager) -> None:
        assert search_mgr.list_tags("tags") == ["a", "b", "c"]

    def test_an_unindexed_field_is_refused(self, search_mgr: SearchManager) -> None:
        with pytest.raises(InvalidRequestError, match="fields as field: 'tags'"):
            search_mgr.list_tags("nonexistent")

    def test_without_an_indexed_field_the_refusal_says_so(self) -> None:
        with pytest.raises(InvalidRequestError, match="indexes no frontmatter"):
            search_manager({}).list_tags()


@pytest.mark.small
def test_get_metadata_describes_an_indexed_note(search_mgr: SearchManager) -> None:
    alpha = search_mgr.get_metadata("alpha.md")
    assert alpha is not None
    assert (alpha.path, alpha.title, alpha.folder) == ("alpha.md", "Alpha", "")
    assert alpha.frontmatter == {"title": "Alpha", "tags": ["a", "b"]}
    assert search_mgr.get_metadata("missing.md") is None


@pytest.mark.small
@pytest.mark.parametrize(
    ("stored", "warnings"), [("{broken", 1), ("", 0)], ids=["damaged", "empty"]
)
def test_frontmatter_the_index_cannot_give_is_empty(
    caplog: pytest.LogCaptureFixture, stored: str, warnings: int
) -> None:
    index = Mock(spec=FTSIndex)
    index.get_note.return_value = {
        "path": "a.md",
        "title": "A",
        "folder": "",
        "frontmatter_json": stored,
        "modified_at": 0.0,
    }
    metadata = search_manager({}, fts=index).get_metadata("a.md")
    assert metadata is not None
    assert metadata.frontmatter == {}
    logged = [r for r in caplog.records if r.msg.startswith("frontmatter_json_invalid")]
    assert [r.levelno for r in logged] == [logging.WARNING] * warnings


@pytest.mark.small
def test_get_recent_returns_the_last_changed_notes_first(absent_dir: Path) -> None:
    changed = {"old.md": 1.0, "notes/new.md": 3.0, "mid.md": 2.0}
    index = FTSIndex(":memory:")
    index.build_from_notes(
        parse_note_content(b"# N\n", path, when) for path, when in changed.items()
    )
    manager = SearchManager(fts=index, source_dir=absent_dir)
    recent = manager.get_recent()
    assert all(isinstance(note, NoteInfo) for note in recent)
    assert _paths(recent) == ["notes/new.md", "mid.md", "old.md"]
    assert _paths(manager.get_recent(limit=2)) == ["notes/new.md", "mid.md"]


@pytest.mark.small
def test_get_similar_is_refused_without_embeddings(search_mgr: SearchManager) -> None:
    with pytest.raises(EmbeddingsNotConfiguredError, match="get_backlinks"):
        search_mgr.get_similar("alpha.md")


@pytest.mark.small
@pytest.mark.parametrize("limit", [0, 1])
def test_get_context_lists_at_most_the_asked_similar_notes(
    embedded_mgr: SearchManager, limit: int
) -> None:
    assert len(embedded_mgr.get_context("alpha.md").similar) > 1
    context = embedded_mgr.get_context("alpha.md", similar_limit=limit)
    assert len(context.similar) == limit


@pytest.mark.small
@pytest.mark.parametrize("operation", ["get_similar", "get_context"])
@pytest.mark.parametrize(
    ("path", "error", "message"),
    [
        ("no_such.md", DocumentNotFoundError, "Document not found"),
        ("image.png", InvalidRequestError, "Path must end with"),
        ("../../etc/passwd.md", InvalidRequestError, "traversal"),
    ],
)
def test_a_path_that_names_no_note_is_refused(
    search_mgr: SearchManager, operation: str, path: str, error: type, message: str
) -> None:
    """Both operations check the path themselves, so each runs every case."""
    with pytest.raises(error, match=message) as info:
        getattr(search_mgr, operation)(path)
    assert isinstance(info.value, ValueError)


@pytest.mark.small
class TestGetContext:
    def test_describes_the_note_and_its_neighbours(
        self, search_mgr: SearchManager
    ) -> None:
        ctx = search_mgr.get_context("alpha.md")
        assert isinstance(ctx, NoteContext)
        assert (ctx.path, ctx.title, ctx.folder) == ("alpha.md", "Alpha", "")
        assert ctx.frontmatter == {"title": "Alpha", "tags": ["a", "b"]}
        assert ctx.tags == {"tags": ["a", "b"]}
        assert [link.source_path for link in ctx.backlinks] == ["beta.md"]
        assert [link.target_path for link in ctx.outlinks] == ["beta.md"]
        assert ctx.folder_notes == ["beta.md"]

    def test_tells_when_the_note_was_changed(self) -> None:
        index = FTSIndex(":memory:")
        index.build_from_notes([parse_note_content(b"# N\n", "n.md", 3.0)])
        assert search_manager({}, fts=index).get_context("n.md").modified_at == 3.0

    def test_the_link_limit_applies_to_both_directions(
        self, search_mgr: SearchManager
    ) -> None:
        ctx = search_mgr.get_context("alpha.md", link_limit=0)
        assert (ctx.backlinks, ctx.outlinks) == ([], [])

    def test_links_come_from_the_index_without_a_link_manager(self) -> None:
        ctx = search_manager(NOTES, link_manager=None).get_context("alpha.md")
        assert [link.source_path for link in ctx.backlinks] == ["beta.md"]
        assert [(link.target_path, link.exists) for link in ctx.outlinks] == [
            ("beta.md", True)
        ]

    @pytest.mark.parametrize(
        "options", [{}, {"link_manager": None}], ids=["link manager", "index"]
    )
    @pytest.mark.parametrize("direction", ["backlinks", "outlinks"])
    def test_links_that_cannot_be_read_are_warned_about_not_raised(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        options: dict[str, Any],
        direction: str,
    ) -> None:
        index = link_index(NOTES)
        manager = search_manager(NOTES, fts=index, **options)
        monkeypatch.setattr(
            index,
            f"get_{direction}",
            Mock(side_effect=sqlite3.OperationalError("no such table: links")),
        )
        ctx = manager.get_context("alpha.md")
        links = {"backlinks": ctx.backlinks, "outlinks": ctx.outlinks}
        assert links.pop(direction) == []
        assert [len(others) for others in links.values()] == [1]
        assert [(r.levelname, r.message) for r in caplog.records] == [
            (
                "WARNING",
                f"get_context_{direction}_failed path=alpha.md "
                "error=no such table: links",
            )
        ]

    def test_without_embeddings_there_is_nothing_similar_and_no_warning(
        self, search_mgr: SearchManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            ctx = search_mgr.get_context("alpha.md")
        assert ctx.similar == []
        assert caplog.records == []

    def test_a_failing_similarity_search_is_warned_about_not_raised(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        vectors = ranked_vectors([("beta.md", 0.9)])
        vectors.similar_to_document.side_effect = ValueError("no vector index")
        manager = search_manager(NOTES, vectors=vectors)
        with caplog.at_level(logging.WARNING):
            ctx = manager.get_context("alpha.md")
        assert (ctx.title, ctx.similar) == ("Alpha", [])
        (record,) = caplog.records
        assert record.levelno == logging.WARNING
        assert record.getMessage().startswith("get_context_similar_failed")


@pytest.mark.small
@pytest.mark.parametrize(
    ("raw", "frontmatter"),
    [('{"tags": ["x"]}', {"tags": ["x"]}), ("not-json{{{", {}), ("", {}), (None, {})],
)
def test_a_row_becomes_a_note_info(
    raw: str | None, frontmatter: dict[str, Any]
) -> None:
    row = {
        "path": "test.md",
        "title": "Test",
        "folder": "",
        "frontmatter_json": raw,
        "modified_at": 1234567890.0,
        "content_chars": 42,
    }
    note = fts_row_to_note_info(row)
    assert isinstance(note, NoteInfo)
    assert (note.path, note.title, note.modified_at) == (
        "test.md",
        "Test",
        1234567890.0,
    )
    assert note.frontmatter == frontmatter
    assert note.content_chars == 42


@pytest.mark.small
@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
def test_snippet_words_bounds_a_section_and_zero_returns_it_whole(mode: Any) -> None:
    body = " ".join(f"word{i}" for i in range(40)) + " needle"
    notes = {"long.md": f"# Long\n\n{body}\n"}
    provider = MockEmbeddingProvider(dim=2)
    row = VectorRow(
        provider.embed_query(["needle"])[0],
        {"path": "long.md", "content": f"# Long\n\n{body}"},
    )
    manager = search_manager(
        notes,
        embedding_provider=provider,
        vectors=stored_vectors([DocumentRows("long.md", None, [row])], provider),
    )
    (short,) = manager.search("needle", mode=mode, snippet_words=5)
    (whole,) = manager.search("needle", mode=mode, snippet_words=0)
    (short_section,), (whole_section,) = short.sections, whole.sections
    assert "needle" in short_section.content
    assert len(short_section.content.split()) <= 7  # five words and two ellipses
    assert body in whole_section.content


@pytest.mark.small
class TestGetSimilarFilters:
    def test_every_other_note_is_a_candidate(self, embedded_mgr: SearchManager) -> None:
        similar = _paths(embedded_mgr.get_similar("alpha.md"))
        assert sorted(similar) == sorted(set(NOTES) - {"alpha.md"})

    def test_a_folder_matches_whole_names_only(
        self, embedded_mgr: SearchManager
    ) -> None:
        assert embedded_mgr.get_similar("alpha.md", folder="note") == []

    def test_a_filter_matches_a_scalar_or_a_list_member(
        self, embedded_mgr: SearchManager
    ) -> None:
        """``title`` is no indexed field: the filter reads any frontmatter key."""
        by_tag = embedded_mgr.get_similar("alpha.md", filters={"tags": "b"})
        by_title = embedded_mgr.get_similar("alpha.md", filters={"title": "Gamma"})
        assert (_paths(by_tag), _paths(by_title)) == (["beta.md"], ["notes/gamma.md"])

    def test_a_folder_and_a_filter_both_apply(
        self, embedded_mgr: SearchManager
    ) -> None:
        def similar(tag: str) -> list[str]:
            return _paths(
                embedded_mgr.get_similar(
                    "alpha.md", folder="notes", filters={"tags": tag}
                )
            )

        assert (similar("c"), similar("b")) == (["notes/gamma.md"], [])


@pytest.mark.small
@pytest.mark.parametrize(
    "options",
    [{}, {"chunks_per_file": VaultSettings().chunks_per_file}],
    ids=["manager", "settings"],
)
def test_a_note_shows_two_sections_unless_told_otherwise(
    options: dict[str, int],
) -> None:
    sections = "\n".join(f"## Part {n}\n\n" + "zebra\n" * 20 for n in range(3))
    (note,) = search_manager({"a.md": sections}, **options).search(
        "zebra", mode="keyword"
    )
    assert len(note.sections) == 2


@pytest.mark.small
@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
def test_notes_of_the_same_name_in_two_folders_are_two_results(mode: Any) -> None:
    notes = {"a/note.md": "# Note\n\nzebra\n", "b/note.md": "# Note\n\nzebra\n"}
    manager = search_manager(notes, vectors=embedded_notes(notes))
    assert sorted(_paths(manager.search("zebra", mode=mode))) == list(notes)


@pytest.mark.small
@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
def test_a_search_returns_only_notes_that_match_the_filter(
    embedded_mgr: SearchManager, mode: Any
) -> None:
    """Two notes match the words, and every note is a candidate by meaning."""
    unfiltered = {"alpha.md", "beta.md"} if mode == "keyword" else set(NOTES)
    assert set(_paths(embedded_mgr.search("world", mode=mode))) == unfiltered
    found = embedded_mgr.search("world", mode=mode, filters={"tags": "a"})
    assert _paths(found) == ["alpha.md"]


@pytest.mark.small
@pytest.mark.parametrize("mode", ["semantic", "hybrid"])
def test_recall_of_a_note_is_independent_of_the_limit(mode: Any) -> None:
    """A note ranked behind 50 chunks of two others is found at a small limit.

    Only three notes exist, so five results must hold all three. A pool of 50
    candidates would hold chunks of the two large notes alone.
    """
    provider = MockEmbeddingProvider(dim=2)
    query = provider.embed_query(["q"])[0]
    large = [_at_cosine(query, 0.75 + i * 0.0005) for i in range(50)]
    manager = search_manager(
        dict.fromkeys(("a.md", "b.md", "target.md"), "# N\n\nbody text\n"),
        embedding_provider=provider,
        vectors=stored_vectors(
            [
                doc("a.md", large[:25]),
                doc("b.md", large[25:]),
                doc("target.md", [_at_cosine(query, 0.7499)]),
            ],
            provider,
        ),
    )
    results = manager.search("q", mode=mode, limit=5, chunks_per_file=2)
    assert set(_paths(results)) == {"a.md", "b.md", "target.md"}


@pytest.fixture
def buried_folder_mgr() -> SearchManager:
    """``niche/`` holds two notes far behind the 1,001 chunks of another note.

    The chunks outnumber every candidate pool, so a pool filled before the
    folder is applied holds nothing from ``niche/``.
    """
    provider = MockEmbeddingProvider(dim=2)
    near = provider.embed_query(["q"])[0]
    far = _at_cosine(near, 0.1)
    niche = ("niche/n0.md", "niche/n1.md")
    return search_manager(
        dict.fromkeys(("ref.md", "bulk.md", *niche), "# N\n\nbody\n"),
        embedding_provider=provider,
        vectors=stored_vectors(
            [
                doc("ref.md", [near]),
                doc("bulk.md", [near] * 1001),
                *(doc(path, [far], folder="niche") for path in niche),
            ],
            provider,
        ),
    )


@pytest.mark.small
@pytest.mark.parametrize("mode", ["semantic", "hybrid"])
def test_a_folder_search_is_limit_independent(
    buried_folder_mgr: SearchManager, mode: Any
) -> None:
    """The folder is applied before the candidate cap, not after it (#1108)."""
    small = buried_folder_mgr.search("q", mode=mode, folder="niche", limit=1)
    large = buried_folder_mgr.search("q", mode=mode, folder="niche", limit=100)
    assert set(_paths(large)) == {"niche/n0.md", "niche/n1.md"}
    assert len(small) == 1 and set(_paths(small)) <= set(_paths(large))


@pytest.mark.small
def test_a_folder_scoped_get_similar_is_limit_independent(
    buried_folder_mgr: SearchManager,
) -> None:
    (result,) = buried_folder_mgr.get_similar("ref.md", folder="niche", limit=1)
    assert result.path.startswith("niche/")


@pytest.mark.small
def test_one_long_note_does_not_crowd_the_others_out_of_a_folder() -> None:
    """Grouping keeps one chunk per note, so the pool must reach past 120 (#1108)."""
    provider = MockEmbeddingProvider(dim=2)
    ref = provider.embed_query(["q"])[0]
    long = [_at_cosine(ref, 1 - i / 1000) for i in range(120)]
    paths = ("alpha.md", "notes/long.md", "notes/other.md")
    manager = search_manager(
        dict.fromkeys(paths, "# N\n\nbody\n"),
        embedding_provider=provider,
        vectors=stored_vectors(
            [
                doc("alpha.md", [ref]),
                doc("notes/long.md", long, folder="notes"),
                doc("notes/other.md", [_at_cosine(ref, 0.1)], folder="notes"),
            ],
            provider,
        ),
    )
    results = manager.get_similar(
        "alpha.md", folder="notes", limit=2, chunks_per_file=1
    )
    assert _paths(results) == ["notes/long.md", "notes/other.md"]


#: Every operation that takes a folder, as the paths it returns.
FOLDER_OPERATIONS: dict[str, Callable[[SearchManager, str | None], list[str]]] = {
    "keyword": lambda m, f: _paths(m.search("title", mode="keyword", folder=f)),
    "semantic": lambda m, f: _paths(m.search("title", mode="semantic", folder=f)),
    "hybrid": lambda m, f: _paths(m.search("title", mode="hybrid", folder=f)),
    "list": lambda m, f: _paths(m.list(folder=f)),
    "get_recent": lambda m, f: _paths(m.get_recent(folder=f)),
    "get_similar": lambda m, f: _paths(m.get_similar("ref/ref.md", folder=f)),
}


@pytest.mark.small
@pytest.mark.parametrize("operation", list(FOLDER_OPERATIONS))
def test_every_operation_reads_a_folder_the_same_way(operation: str) -> None:
    """Any spelling selects the folder's notes; ``""`` and ``"/"`` the top level's.

    Each operation has its own route to the index or the vector store, and
    each once read a spelling (#1103) or ``""`` (#1106) in its own way.
    """
    notes = {
        path: f"# Title\n\nabout {path}\n"
        for path in ("alpha.md", "beta.md", "notes/gamma.md", "notes/delta.md")
    }
    everything = {**notes, "ref/ref.md": "# Ref\n\nnothing\n"}
    manager = search_manager(everything, vectors=embedded_notes(everything))
    run = FOLDER_OPERATIONS[operation]
    assert set(run(manager, None)) >= set(notes)
    for spelling in ("notes", "notes/", "/notes", "/notes/", "notes\\"):
        assert set(run(manager, spelling)) == FOLDER_NOTES, spelling
    for spelling in ("", "/"):
        assert set(run(manager, spelling)) == ROOT_NOTES, spelling


@pytest.mark.small
class TestHybridLabels:
    def test_a_note_both_channels_find_is_hybrid(
        self, embedded_mgr: SearchManager
    ) -> None:
        results = embedded_mgr.search("world", mode="hybrid", limit=20)
        assert {r.path: r.search_type for r in results} == {
            "alpha.md": "hybrid",
            "beta.md": "hybrid",
            "notes/gamma.md": "semantic",
            "notes/delta.md": "semantic",
        }

    def test_a_note_both_channels_find_outranks_the_best_of_either(self) -> None:
        notes = {
            "words.md": "zebra zebra zebra\n",
            "both.md": "zebra among many other words of no interest\n",
            "meaning.md": "stripes\n",
        }
        manager = search_manager(
            notes,
            vectors=ranked_vectors(
                [("meaning.md", 0.9), ("both.md", 0.8)], notes=notes
            ),
        )
        assert _paths(manager.search("zebra", mode="keyword"))[0] == "words.md"
        assert _paths(manager.search("zebra", mode="semantic"))[0] == "meaning.md"
        assert _paths(manager.search("zebra", mode="hybrid"))[0] == "both.md"

    def test_a_repeated_heading_shows_the_text_of_the_section_that_ranked(
        self,
    ) -> None:
        manager = search_manager(SAME_HEADING, vectors=embedded_notes(SAME_HEADING))
        (whole,) = manager.search("beacon", mode="hybrid", snippet_words=0)
        (short,) = manager.search("beacon", mode="hybrid", snippet_words=5)
        shown = [_compass(section) for section in whole.sections]
        assert sorted(shown) == ["north", "south"]
        assert [_compass(section) for section in short.sections] == shown

    def test_a_section_scores_by_its_own_ranks_only(self) -> None:
        """Sections that share a heading do not add up to one hit (#3212)."""
        manager = search_manager(SAME_HEADING, vectors=embedded_notes(SAME_HEADING))
        ranks: dict[str, list[int]] = {"north": [], "south": []}
        for mode in ("keyword", "semantic"):
            (found,) = manager.search("beacon", mode=mode, snippet_words=0)
            for rank, section in enumerate(found.sections, start=1):
                ranks[_compass(section)].append(rank)
        (fused,) = manager.search("beacon", mode="hybrid", snippet_words=0)
        assert {_compass(s): s.score for s in fused.sections} == {
            name: pytest.approx(sum(1 / (60 + rank) for rank in found_at))
            for name, found_at in ranks.items()
        }

    @pytest.mark.parametrize("separator", ["\n\n", " "], ids=["paragraphs", "one line"])
    def test_a_long_section_does_not_outrank_a_focused_note(
        self, separator: str
    ) -> None:
        """The pieces of one section share a heading; on one line, a start line too."""
        chunker = HeadingChunker(max_chunk_words=20, chunk_overlap_words=0)
        pieces = [f"beacon part{n} " + "filler " * 16 for n in range(8)]
        notes = {
            "long.md": "# Long\n\n" + separator.join(pieces) + "\n",
            "focus.md": "# Focus\n\nbeacon beacon beacon\n",
        }
        manager = search_manager(
            notes,
            chunker=chunker,
            vectors=embedded_notes(notes, chunker=chunker),
        )
        focus, long = manager.search("beacon", mode="hybrid", snippet_words=0)
        assert (focus.path, long.path) == ("focus.md", "long.md")
        texts = [section.content for section in long.sections]
        assert len(set(texts)) == 2

    def test_twin_sections_stay_two_hits_found_by_both_channels(self) -> None:
        """Same heading and same text: the first pairs with the first."""
        notes = {"twin.md": "# Twin\n" + "## Note\nbeacon here\n" * 2}
        chunker = HeadingChunker(short_doc_lines=0)
        manager = search_manager(
            notes, chunker=chunker, vectors=embedded_notes(notes, chunker=chunker)
        )
        (twin,) = manager.search("beacon", mode="hybrid", snippet_words=0)
        assert twin.search_type == "hybrid"
        assert [section.score for section in twin.sections] == [
            pytest.approx(2 / 61),
            pytest.approx(2 / 62),
        ]

    def test_the_label_covers_every_section_not_the_first(self) -> None:
        """One section found by keyword and another by vector make a hybrid note."""
        provider = MockEmbeddingProvider()
        row = VectorRow(
            provider.embed_query(["zebra"])[0],
            {"path": "a.md", "heading": "Other", "content": "stripes", "start_line": 9},
        )
        manager = search_manager(
            {"a.md": "# Top\n\nzebra\n"},
            embedding_provider=provider,
            vectors=stored_vectors([DocumentRows("a.md", None, [row])], provider),
        )
        (result,) = manager.search("zebra", mode="hybrid")
        assert [s.heading for s in result.sections] == [None, "Other"]
        assert result.search_type == "hybrid"


@pytest.mark.small
def test_a_corrupt_store_is_rebuilt_and_searched(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A search that meets the damage first asks for the rebuild itself (#734)."""
    provider = MockEmbeddingProvider()
    backend = create_autospec(VectorBackend, instance=True)
    backend.open.side_effect = StoreCorruptError(
        "cut short", backend="stub", location="vec"
    )
    slot = VectorStoreSlot(
        backend=backend, location="vec", provider=provider, text_format="v1"
    )
    manager = search_manager(
        NOTES,
        embedding_provider=provider,
        vector_slot=slot,
        rebuild_embeddings=lambda: slot.replace(embedded_notes(NOTES)),
    )
    with caplog.at_level(logging.WARNING):
        results = manager.search("world", mode="semantic")
    assert set(_paths(results)) == set(NOTES)
    assert any(
        r.getMessage().startswith("vector_store_rebuild_started")
        for r in caplog.records
    )


BOOSTED = {
    "curated/note.md": "# Note\n\nshared magnetberry content for ranking.\n",
    "sessions/log.md": "# Note\n\nshared magnetberry content for ranking.\n",
}


@pytest.mark.small
@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
class TestFolderWeights:
    """Two notes with the same text score alike, so the weights decide the order."""

    @staticmethod
    def _search(mode: Any, weights: dict[str, float] | None) -> dict[str, float]:
        provider = MockEmbeddingProvider(dim=2)
        same = provider.embed_query(["magnetberry"])[0]
        rows = [
            DocumentRows(
                path,
                None,
                [
                    VectorRow(
                        same,
                        {
                            "path": path,
                            "folder": path.partition("/")[0],
                            "content": text,
                        },
                    )
                ],
            )
            for path, text in BOOSTED.items()
        ]
        manager = search_manager(
            BOOSTED,
            embedding_provider=provider,
            vectors=stored_vectors(rows, provider),
            folder_weights=weights,
        )
        return {r.path: r.score for r in manager.search("magnetberry", mode=mode)}

    def test_a_weight_scales_its_folders_score(self, mode: str) -> None:
        plain = self._search(mode, None)
        assert set(plain) == set(BOOSTED)
        for folder, note in (("curated", "note.md"), ("sessions", "log.md")):
            path = f"{folder}/{note}"
            demoted = self._search(mode, {folder: 0.5})
            assert demoted[path] == pytest.approx(plain[path] * 0.5)
            assert list(demoted)[-1] == path
            promoted = self._search(mode, {folder: 3.0})
            assert promoted[path] == pytest.approx(plain[path] * 3.0)
            assert next(iter(promoted)) == path


@pytest.mark.small
@pytest.mark.parametrize("mode", ["semantic", "hybrid"])
def test_a_blank_query_is_empty_and_embeds_nothing(mode: Any) -> None:
    """An embedding endpoint refuses blank input with an error (#1111)."""
    provider = create_autospec(EmbeddingProvider, instance=True)
    manager = search_manager(
        NOTES,
        embedding_provider=provider,
        vectors=ranked_vectors([("alpha.md", 0.9)]),
    )
    for query in ("", "   ", "\t\n"):
        assert manager.search(query, mode=mode) == []
    provider.embed_query.assert_not_called()
    provider.embed.assert_not_called()


@pytest.mark.small
class TestDefaultMode:
    """A search without a mode follows ``default_mode``."""

    @staticmethod
    def _kinds(**options: Any) -> set[str]:
        """The channels that answer a search only half the notes match by keyword."""
        manager = search_manager(NOTES, **options)
        return {r.search_type for r in manager.search("world")}

    def test_the_shipped_default_uses_the_embeddings_a_vault_has(self) -> None:
        assert self._kinds(vectors=embedded_notes(NOTES)) == {"hybrid", "semantic"}
        assert self._kinds(embedding_provider=None) == {"keyword"}

    @pytest.mark.parametrize(
        ("pinned", "kinds"),
        [
            ("auto", {"hybrid", "semantic"}),
            ("keyword", {"keyword"}),
            ("semantic", {"semantic"}),
            ("hybrid", {"hybrid", "semantic"}),
        ],
    )
    def test_a_pinned_mode_is_used(self, pinned: str, kinds: set[str]) -> None:
        """Keyword too, for an operator whose provider bills each query."""
        vectors = embedded_notes(NOTES)
        assert self._kinds(vectors=vectors, default_mode=pinned) == kinds

    @pytest.mark.parametrize("pinned", ["semantic", "hybrid"])
    def test_a_pinned_vector_mode_degrades_without_embeddings(
        self, pinned: str
    ) -> None:
        kinds = self._kinds(embedding_provider=None, default_mode=pinned)
        assert kinds == {"keyword"}

    @pytest.mark.parametrize("mode", ["fuzzy", "Hybrid", "", "auto "])
    def test_an_unknown_mode_is_refused_at_construction(self, mode: str) -> None:
        """Unchecked, it ran as hybrid at the first search (#1205)."""
        with pytest.raises(ConfigurationError, match="default_mode"):
            search_manager({}, default_mode=mode)

    def test_the_configuration_accepts_the_same_modes(self) -> None:
        from markdown_vault_core.types import DEFAULT_SEARCH_MODES
        from markdown_vault_mcp.config_sections.search import _SEARCH_MODES

        assert frozenset(DEFAULT_SEARCH_MODES) == _SEARCH_MODES


@pytest.mark.medium
def test_a_vault_refuses_an_unknown_default_mode(tmp_path: Path) -> None:
    """The path a library consumer takes, past the configuration's own check."""
    with pytest.raises(ConfigurationError, match="default_mode"):
        Vault(source_dir=tmp_path, settings=VaultSettings(default_search_mode="fuzzy"))
