"""The helper that groups ranked chunks by note (issue #469)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from markdown_vault_core.managers.search import _group_by_path


@dataclass
class _Row:
    path: str
    heading: str | None
    content: str
    score: float
    start_line: int = 0
    section_id: int = 0


@pytest.mark.small
def test_group_by_path_collapses_same_file():
    rows = [
        _Row("a.md", "X", "x1", 0.9, 5),
        _Row("a.md", "Y", "y1", 0.85, 20),
        _Row("b.md", None, "bb", 0.8, 0),
        _Row("a.md", "Z", "z1", 0.7, 50),
    ]
    groups = _group_by_path(rows, chunks_per_file=2, file_limit=10)
    assert [(g[0].path, len(g)) for g in groups] == [("a.md", 2), ("b.md", 1)]
    # a.md should keep its TWO best chunks (X 0.9 and Y 0.85), dropping Z 0.7.
    a_group_scores = sorted([r.score for r in groups[0]], reverse=True)
    assert a_group_scores == [0.9, 0.85]


@pytest.mark.small
def test_group_by_path_respects_file_limit():
    rows = [
        _Row("a.md", None, "", 0.9, 0),
        _Row("b.md", None, "", 0.8, 0),
        _Row("c.md", None, "", 0.7, 0),
    ]
    groups = _group_by_path(rows, chunks_per_file=2, file_limit=2)
    assert [g[0].path for g in groups] == ["a.md", "b.md"]


@pytest.mark.small
def test_group_by_path_section_ties_sort_by_start_line():
    """When two sections of the same file tie on score, document order wins."""
    rows = [
        _Row("a.md", "Late", "", 0.9, 100),
        _Row("a.md", "Early", "", 0.9, 5),
    ]
    groups = _group_by_path(rows, chunks_per_file=2, file_limit=10)
    headings = [r.heading for r in groups[0]]
    assert headings == ["Early", "Late"], (
        "ties on score should resolve by start_line ASC (document order)"
    )


@pytest.mark.small
def test_group_by_path_section_id_breaks_start_line_ties():
    """Chunks tying on both score and start_line resolve by section_id ASC.

    Models word-split fragments of one oversize source line: they share a
    score (uniform term frequency) and a start_line (same source line), so
    only section_id (the sections rowid, monotonic with document order)
    gives a deterministic order.  Input is deliberately section_id-shuffled.
    """
    rows = [
        _Row("a.md", "frag3", "", 0.9, 10, section_id=303),
        _Row("a.md", "frag1", "", 0.9, 10, section_id=101),
        _Row("a.md", "frag2", "", 0.9, 10, section_id=202),
    ]
    groups = _group_by_path(rows, chunks_per_file=5, file_limit=10)
    headings = [r.heading for r in groups[0]]
    assert headings == ["frag1", "frag2", "frag3"], (
        "score+start_line ties must resolve by section_id ASC"
    )


@pytest.mark.small
def test_group_by_path_rejects_zero_chunks_per_file():
    with pytest.raises(ValueError, match="chunks_per_file"):
        _group_by_path([], chunks_per_file=0, file_limit=10)


@pytest.mark.small
def test_group_by_path_preserves_score_desc_file_order():
    rows = [
        _Row("a.md", None, "", 0.6, 0),
        _Row("b.md", None, "", 0.9, 0),
        _Row("c.md", None, "", 0.7, 0),
    ]
    # Caller is responsible for pre-sorting by score DESC; helper trusts input.
    rows_sorted = sorted(rows, key=lambda r: r.score, reverse=True)
    groups = _group_by_path(rows_sorted, chunks_per_file=1, file_limit=10)
    assert [g[0].path for g in groups] == ["b.md", "c.md", "a.md"]
