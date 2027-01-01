"""Tests for FTS5 snippet() projection in FTSIndex.search."""

from __future__ import annotations

import pytest

from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.scanner import HeadingChunker, parse_note_content


def _upsert(fts: FTSIndex, name: str, body: str) -> None:
    fts.upsert_note(
        parse_note_content(body.encode("utf-8"), name, 0.0, HeadingChunker())
    )


@pytest.mark.small
def test_snippet_words_zero_returns_full_content():
    """snippet_words=0 (or None) returns the full chunk content."""
    fts = FTSIndex(db_path=":memory:")
    body = "# A\n" + "alpha " * 50 + "needle " + "alpha " * 50 + "\n"
    _upsert(fts, "doc.md", body)

    [r] = fts.search("needle", limit=10, snippet_words=0)
    # Full chunk: ~101 words.
    assert "alpha alpha" in r.content
    assert len(r.content.split()) > 50


@pytest.mark.small
def test_snippet_words_caps_returned_text():
    """snippet_words=20 returns roughly 20 tokens centered on the match."""
    fts = FTSIndex(db_path=":memory:")
    body = "# A\n" + "alpha " * 100 + "needle " + "alpha " * 100 + "\n"
    _upsert(fts, "doc.md", body)

    [r] = fts.search("needle", limit=10, snippet_words=20)
    assert "needle" in r.content
    assert len(r.content.split()) <= 30  # 20 + ellipsis slack


@pytest.mark.small
def test_snippet_includes_ellipsis_marker_when_truncated():
    """Truncated snippets include the … marker."""
    fts = FTSIndex(db_path=":memory:")
    body = "# A\n" + "alpha " * 200 + "needle " + "alpha " * 200 + "\n"
    _upsert(fts, "doc.md", body)

    [r] = fts.search("needle", limit=10, snippet_words=10)
    assert "…" in r.content


@pytest.mark.small
def test_chunk_count_populated_on_fts_result():
    """FTSResult exposes the parent doc's chunk_count."""
    fts = FTSIndex(db_path=":memory:")
    body = "# A\nalpha needle\n## B\nbeta\n## C\ngamma\n"
    _upsert(fts, "doc.md", body)

    results = fts.search("needle", limit=10)
    assert results[0].chunk_count >= 1
    assert (
        results[0].chunk_count
        == fts._conn()
        .execute("SELECT chunk_count FROM documents WHERE path = 'doc.md'")
        .fetchone()["chunk_count"]
    )
