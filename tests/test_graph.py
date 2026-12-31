"""Tests for the index's link-graph queries."""

from __future__ import annotations

from contextlib import closing
from itertools import pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.types import (
    Chunk,
    LinkInfo,
    ParsedNote,
)
from tests.fixtures.link_index import link_index

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_note(
    path: str,
    title: str = "Test",
    links: list[LinkInfo] | None = None,
) -> ParsedNote:
    return ParsedNote(
        path=path,
        frontmatter={},
        title=title,
        chunks=[Chunk(heading=None, heading_level=0, content="body", start_line=0)],
        content_hash="abc",
        modified_at=0.0,
        links=links or [],
    )


# ---------------------------------------------------------------------------
# FTSIndex.get_orphan_notes
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestFTSGetOrphanNotes:
    def test_note_with_no_links_is_orphan(self) -> None:
        """A note with no outlinks and no backlinks is an orphan."""
        idx = FTSIndex(":memory:")
        idx.upsert_note(make_note("orphan.md"))
        rows = idx.get_orphan_notes()
        assert len(rows) == 1
        assert rows[0]["path"] == "orphan.md"

    def test_note_with_only_outlinks_is_not_orphan(self) -> None:
        """A note that has outlinks (even to non-indexed paths) is not an orphan."""
        idx = FTSIndex(":memory:")
        idx.upsert_note(
            make_note(
                "linker.md",
                links=[
                    LinkInfo(
                        target_path="other.md", link_text="T", link_type="markdown"
                    )
                ],
            )
        )
        rows = idx.get_orphan_notes()
        assert all(r["path"] != "linker.md" for r in rows)

    def test_note_with_only_backlinks_is_not_orphan(self) -> None:
        """A note that is linked to by other notes is not an orphan."""
        idx = FTSIndex(":memory:")
        idx.upsert_note(make_note("target.md"))
        idx.upsert_note(
            make_note(
                "source.md",
                links=[
                    LinkInfo(
                        target_path="target.md", link_text="T", link_type="markdown"
                    )
                ],
            )
        )
        rows = idx.get_orphan_notes()
        paths = {r["path"] for r in rows}
        assert "target.md" not in paths  # has backlink → not orphan
        assert "source.md" not in paths  # has outlink → not orphan

    def test_multiple_orphans_returned(self) -> None:
        """All orphan notes are returned."""
        idx = FTSIndex(":memory:")
        for i in range(3):
            idx.upsert_note(make_note(f"orphan{i}.md"))
        rows = idx.get_orphan_notes()
        assert len(rows) == 3

    def test_orphan_notes_ordered_by_path(self) -> None:
        """Results are ordered by path."""
        idx = FTSIndex(":memory:")
        for name in ["z.md", "a.md", "m.md"]:
            idx.upsert_note(make_note(name))
        rows = idx.get_orphan_notes()
        paths = [r["path"] for r in rows]
        assert paths == sorted(paths)

    def test_empty_vault_returns_empty(self) -> None:
        """get_orphan_notes returns [] when no documents are indexed."""
        idx = FTSIndex(":memory:")
        assert idx.get_orphan_notes() == []

    def test_orphan_row_includes_title_and_folder(self) -> None:
        """Each row contains path, title, folder, frontmatter_json, modified_at."""
        idx = FTSIndex(":memory:")
        note = ParsedNote(
            path="folder/note.md",
            frontmatter={"key": "val"},
            title="My Note",
            chunks=[Chunk(heading=None, heading_level=0, content="x", start_line=0)],
            content_hash="h",
            modified_at=1234.5,
        )
        idx.upsert_note(note)
        rows = idx.get_orphan_notes()
        assert len(rows) == 1
        assert rows[0]["title"] == "My Note"
        assert rows[0]["folder"] == "folder"


# ---------------------------------------------------------------------------
# FTSIndex.get_most_linked
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestFTSGetMostLinked:
    def test_most_linked_returns_correct_counts(self) -> None:
        """get_most_linked returns notes sorted by backlink_count descending."""
        idx = FTSIndex(":memory:")
        idx.upsert_note(make_note("hub.md"))
        idx.upsert_note(make_note("less.md"))
        for i in range(3):
            idx.upsert_note(
                make_note(
                    f"src{i}.md",
                    links=[
                        LinkInfo(
                            target_path="hub.md", link_text="H", link_type="markdown"
                        )
                    ],
                )
            )
        idx.upsert_note(
            make_note(
                "src_less.md",
                links=[
                    LinkInfo(target_path="less.md", link_text="L", link_type="markdown")
                ],
            )
        )
        rows = idx.get_most_linked()
        assert rows[0]["path"] == "hub.md"
        assert rows[0]["backlink_count"] == 3
        assert rows[1]["path"] == "less.md"
        assert rows[1]["backlink_count"] == 1

    def test_get_most_linked_limit(self) -> None:
        """limit caps the number of results."""
        idx = FTSIndex(":memory:")
        for i in range(5):
            idx.upsert_note(make_note(f"target{i}.md"))
            idx.upsert_note(
                make_note(
                    f"src{i}.md",
                    links=[
                        LinkInfo(
                            target_path=f"target{i}.md",
                            link_text="T",
                            link_type="markdown",
                        )
                    ],
                )
            )
        rows = idx.get_most_linked(limit=3)
        assert len(rows) == 3

    def test_get_most_linked_empty_vault(self) -> None:
        """get_most_linked returns [] when no links exist."""
        idx = FTSIndex(":memory:")
        assert idx.get_most_linked() == []

    def test_most_linked_row_keys(self) -> None:
        """Each row contains path, title, folder, backlink_count."""
        idx = FTSIndex(":memory:")
        idx.upsert_note(make_note("notes/target.md", title="Target Note"))
        idx.upsert_note(
            make_note(
                "src.md",
                links=[
                    LinkInfo(
                        target_path="notes/target.md",
                        link_text="T",
                        link_type="markdown",
                    )
                ],
            )
        )
        rows = idx.get_most_linked()
        assert rows[0]["path"] == "notes/target.md"
        assert rows[0]["title"] == "Target Note"
        assert rows[0]["folder"] == "notes"
        assert "backlink_count" in rows[0]


# ---------------------------------------------------------------------------
# FTSIndex.get_connection_path
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestFTSGetConnectionPath:
    """Unit tests for FTSIndex.get_connection_path BFS logic."""

    def _make_idx(self) -> FTSIndex:
        return FTSIndex(":memory:")

    def test_direct_link_returns_two_hops(self) -> None:
        """A→B link yields path [A, B] with 1 hop."""
        idx = self._make_idx()
        idx.upsert_note(
            make_note(
                "a.md",
                links=[
                    LinkInfo(target_path="b.md", link_text="B", link_type="markdown")
                ],
            )
        )
        idx.upsert_note(make_note("b.md"))
        result = idx.get_connection_path("a.md", "b.md")
        assert result == ["a.md", "b.md"]

    def test_two_hop_path(self) -> None:
        """A→B→C query returns [A, B, C]."""
        idx = self._make_idx()
        idx.upsert_note(
            make_note(
                "a.md",
                links=[
                    LinkInfo(target_path="b.md", link_text="B", link_type="markdown")
                ],
            )
        )
        idx.upsert_note(
            make_note(
                "b.md",
                links=[
                    LinkInfo(target_path="c.md", link_text="C", link_type="markdown")
                ],
            )
        )
        idx.upsert_note(make_note("c.md"))
        result = idx.get_connection_path("a.md", "c.md")
        assert result == ["a.md", "b.md", "c.md"]

    def test_reverse_direction_undirected(self) -> None:
        """Only A→B exists; querying B→A still returns [B, A]."""
        idx = self._make_idx()
        idx.upsert_note(
            make_note(
                "a.md",
                links=[
                    LinkInfo(target_path="b.md", link_text="B", link_type="markdown")
                ],
            )
        )
        idx.upsert_note(make_note("b.md"))
        result = idx.get_connection_path("b.md", "a.md")
        assert result == ["b.md", "a.md"]

    def test_self_path(self) -> None:
        """Source == target returns a single-element list."""
        idx = self._make_idx()
        idx.upsert_note(make_note("a.md"))
        result = idx.get_connection_path("a.md", "a.md")
        assert result == ["a.md"]

    def test_no_connection_returns_none(self) -> None:
        """Isolated note with no links returns None."""
        idx = self._make_idx()
        idx.upsert_note(make_note("a.md"))
        idx.upsert_note(make_note("b.md"))
        result = idx.get_connection_path("a.md", "b.md")
        assert result is None

    def test_dangling_link_target_excluded_from_bfs(self) -> None:
        """Ghost nodes (links to non-indexed notes) do not appear in paths.

        a.md links to ghost.md (not indexed) and also to b.md.
        BFS must not traverse ghost.md — it is not a document.
        """
        idx = self._make_idx()
        idx.upsert_note(
            make_note(
                "a.md",
                links=[
                    LinkInfo(
                        target_path="ghost.md", link_text="Ghost", link_type="markdown"
                    ),
                    LinkInfo(target_path="b.md", link_text="B", link_type="markdown"),
                ],
            )
        )
        idx.upsert_note(make_note("b.md"))
        # ghost.md is intentionally NOT upserted — it is a dangling link target.
        # The path a→b should be found, and ghost.md must not appear anywhere.
        result = idx.get_connection_path("a.md", "b.md")
        assert result == ["a.md", "b.md"]
        # Also verify ghost node does not appear in any path traversal.
        assert result is not None
        assert "ghost.md" not in result

    def test_max_depth_exceeded_returns_none(self) -> None:
        """Path exists at depth 3 but max_depth=2 returns None."""
        idx = self._make_idx()
        idx.upsert_note(
            make_note(
                "a.md",
                links=[
                    LinkInfo(target_path="b.md", link_text="B", link_type="markdown")
                ],
            )
        )
        idx.upsert_note(
            make_note(
                "b.md",
                links=[
                    LinkInfo(target_path="c.md", link_text="C", link_type="markdown")
                ],
            )
        )
        idx.upsert_note(
            make_note(
                "c.md",
                links=[
                    LinkInfo(target_path="d.md", link_text="D", link_type="markdown")
                ],
            )
        )
        idx.upsert_note(make_note("d.md"))
        # Path A→B→C→D exists (depth 3); cap at 2 → not found.
        assert idx.get_connection_path("a.md", "d.md", max_depth=2) is None
        # With depth 3 it should be found.
        result = idx.get_connection_path("a.md", "d.md", max_depth=3)
        assert result == ["a.md", "b.md", "c.md", "d.md"]

    def test_max_depth_clamped_low(self) -> None:
        """max_depth=0 is clamped to 1; direct link still found."""
        idx = self._make_idx()
        idx.upsert_note(
            make_note(
                "a.md",
                links=[
                    LinkInfo(target_path="b.md", link_text="B", link_type="markdown")
                ],
            )
        )
        idx.upsert_note(make_note("b.md"))
        result = idx.get_connection_path("a.md", "b.md", max_depth=0)
        assert result == ["a.md", "b.md"]

    def test_max_depth_clamped_high(self) -> None:
        """A path of ten links is found whatever is asked; one of eleven never is."""
        idx = self._make_idx()
        chain = [f"n{i:02}.md" for i in range(12)]
        for path, following in pairwise(chain):
            link = LinkInfo(target_path=following, link_text="", link_type="markdown")
            idx.upsert_note(make_note(path, links=[link]))
        idx.upsert_note(make_note(chain[-1]))
        assert idx.get_connection_path(chain[0], chain[10], max_depth=99) == chain[:11]
        assert idx.get_connection_path(chain[0], chain[11], max_depth=99) is None

    def test_nonexistent_source_raises_value_error(self) -> None:
        """ValueError raised when source_path is not in documents table."""
        idx = self._make_idx()
        idx.upsert_note(make_note("b.md"))
        with pytest.raises(ValueError, match=r"missing\.md"):
            idx.get_connection_path("missing.md", "b.md")

    def test_nonexistent_target_raises_value_error(self) -> None:
        """ValueError raised when target_path is not in documents table."""
        idx = self._make_idx()
        idx.upsert_note(make_note("a.md"))
        with pytest.raises(ValueError, match=r"missing\.md"):
            idx.get_connection_path("a.md", "missing.md")


@pytest.mark.small
def test_the_shorter_way_round_a_ring_is_found() -> None:
    """Each note reaches the two that are two links away, not the long way round."""
    ring = [f"n{i}.md" for i in range(5)]
    notes = {path: f"[next]({ring[(i + 1) % 5]})\n" for i, path in enumerate(ring)}
    with closing(link_index(notes)) as idx:
        for i, path in enumerate(ring):
            onward = [path, ring[(i + 1) % 5], ring[(i + 2) % 5]]
            assert idx.get_connection_path(onward[0], onward[2]) == onward
            assert idx.get_connection_path(onward[2], onward[0]) == onward[::-1]


_PATHS = ["a.md", "b.md", "n/c.md", "n/ø.md", "n/deep/e.md"]
_NUMBER = st.integers(0, len(_PATHS) - 1)


@pytest.mark.medium  # Hypothesis runs a hundred examples.
@given(st.sets(st.tuples(_NUMBER, _NUMBER)), _NUMBER, _NUMBER)
@settings(deadline=None)
def test_a_connection_is_a_shortest_one(
    links: set[tuple[int, int]], source: int, target: int
) -> None:
    notes = {
        path: "".join(f"[to](/{_PATHS[b]})\n" for a, b in sorted(links) if a == note)
        for note, path in enumerate(_PATHS)
    }
    with closing(link_index(notes)) as idx:
        found = idx.get_connection_path(_PATHS[source], _PATHS[target])

    # Widen the reached set one link at a time, in either direction.
    reached, hops = {source}, 0
    while target not in reached and hops < len(_PATHS):
        reached |= {b for a, b in links if a in reached} | {
            a for a, b in links if b in reached
        }
        hops += 1
    if target not in reached:
        assert found is None
        return
    assert found is not None
    assert (found[0], found[-1]) == (_PATHS[source], _PATHS[target])
    assert len(found) - 1 == hops
    for step in pairwise(_PATHS.index(path) for path in found):
        assert step in links or step[::-1] in links
