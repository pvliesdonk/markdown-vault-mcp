"""FTS-layer tests for subtree TOC aggregation and max_level filtering (#773)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.types import TocEntry
from tests.fixtures.link_index import link_index

if TYPE_CHECKING:
    from collections.abc import Iterator

    from markdown_vault_core.fts_index import FTSIndex

# Short notes on purpose: the default chunker keeps each as one heading-less
# chunk, and the outline must not depend on that (#2033).
_NOTES = {
    "Projects/alpha.md": (
        "---\ntitle: Alpha\n---\n# Alpha\n\n## Goals\n\nx\n\n### Detail\n\ny\n"
    ),
    "Projects/beta.md": "---\ntitle: Beta\n---\n# Beta\n\n## Plan\n\nz\n",
    "Projects/sub/gamma.md": "---\ntitle: Gamma\n---\n# Gamma\n\n## Nested\n\nq\n",
    # A root-level note whose name starts with "Project", which is no folder.
    "Projectile.md": "---\ntitle: Projectile\n---\n# Projectile\n",
    # A sibling folder whose name starts with "Project": the pattern must end
    # at the "/", so that "Projects/" does not match "Projectile/".
    "Projectile/note.md": (
        "---\ntitle: Projectile Note\n---\n# Projectile Note\n\n## Misc\n\nm\n"
    ),
}


@pytest.fixture()
def fts() -> Iterator[FTSIndex]:
    index = link_index(_NOTES)
    yield index
    index.close()


@pytest.mark.small
def test_subtree_toc_is_recursive_and_path_ordered(fts: FTSIndex) -> None:
    notes, truncated = fts.get_subtree_toc("Projects")
    assert truncated is False
    assert [n.path for n in notes] == [
        "Projects/alpha.md",
        "Projects/beta.md",
        "Projects/sub/gamma.md",
    ]
    alpha = notes[0]
    assert alpha.title == "Alpha"
    # Raw section headings only — no synthetic H1 prepended at this layer.
    assert TocEntry("Goals", 2) in alpha.headings
    assert TocEntry("Detail", 3) in alpha.headings
    assert alpha.headings.index(TocEntry("Goals", 2)) < alpha.headings.index(
        TocEntry("Detail", 3)
    )


@pytest.mark.small
def test_subtree_prefix_is_boundary_matched(fts: FTSIndex) -> None:
    notes, _ = fts.get_subtree_toc("Project")
    assert notes == []  # neither "Projects/..." nor "Projectile.md" match
    # Also verify "Projects/" prefix does not bleed into "Projectile/" folder.
    notes_all, _ = fts.get_subtree_toc("Projects")
    assert all(not n.path.startswith("Projectile/") for n in notes_all)


@pytest.mark.small
def test_subtree_max_level_filters_headings(fts: FTSIndex) -> None:
    notes, _ = fts.get_subtree_toc("Projects", max_level=2)
    alpha = next(n for n in notes if n.path == "Projects/alpha.md")
    levels = {h.level for h in alpha.headings}
    assert levels <= {1, 2}  # H3 "Detail" dropped


@pytest.mark.small
def test_subtree_max_notes_truncates(fts: FTSIndex) -> None:
    notes, truncated = fts.get_subtree_toc("Projects", max_notes=2)
    assert truncated is True
    assert len(notes) == 2
    assert [n.path for n in notes] == ["Projects/alpha.md", "Projects/beta.md"]


@pytest.mark.small
def test_subtree_max_notes_at_cap_not_truncated(fts: FTSIndex) -> None:
    notes, truncated = fts.get_subtree_toc("Projects", max_notes=3)
    assert truncated is False
    assert len(notes) == 3


@pytest.mark.small
def test_get_toc_max_level_filter(fts: FTSIndex) -> None:
    toc = fts.get_toc("Projects/alpha.md", max_level=2)
    assert all(h.level <= 2 for h in toc)
    assert TocEntry("Detail", 3) not in toc


@pytest.mark.small
def test_subtree_escapes_like_wildcards() -> None:
    fts = link_index(
        {
            "notes_2026/a.md": "---\ntitle: A\n---\n# A\n\n## Sec\n\nx\n",
            # In a subfolder: only descendants are matched with LIKE.
            "notesX2026/sub/b.md": "---\ntitle: B\n---\n# B\n\n## Sec\n\ny\n",
        }
    )
    notes, _ = fts.get_subtree_toc("notes_2026")
    fts.close()
    assert [n.path for n in notes] == ["notes_2026/a.md"]
