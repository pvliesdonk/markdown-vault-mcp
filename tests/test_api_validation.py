"""API validation tests: verify Vault works with ifcraftcorpus settings.

Phase 1 gate — confirms that required_frontmatter exclusion, tag filtering,
list_tags, and stats all behave correctly before proceeding to Phase 2.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.vault import Vault, VaultSettings

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from markdown_vault_mcp.types import IndexStats


# ---------------------------------------------------------------------------
# Corpus fixture content
# ---------------------------------------------------------------------------

_EXEMPLAR1 = """\
---
title: The Haunted Manor
cluster: fiction
topics:
  - horror
  - gothic
  - haunted-house
---

# The Haunted Manor

A dark and stormy night at the old manor house. The doors creaked
with every gust of wind, and shadows danced along the walls.

## Chapter One

The protagonist arrived at midnight, carrying nothing but a lantern.
"""

_EXEMPLAR2 = """\
---
title: Space Explorer's Guide
cluster: nonfiction
topics:
  - science
  - space
  - exploration
---

# Space Explorer's Guide

A comprehensive guide to navigating the cosmos. From basic astronomy
to advanced navigation techniques.

## Navigation Basics

Stars have been used for navigation since ancient times.
"""

_EXEMPLAR3 = """\
---
title: Gothic Tales Collection
cluster: fiction
topics:
  - gothic
  - anthology
---

# Gothic Tales Collection

An anthology of gothic short stories spanning two centuries.
"""

_INCOMPLETE = """\
---
title: Incomplete Entry
---

This document has a title but no cluster field.
"""

_NO_FRONTMATTER = """\
A plain document with no frontmatter at all.
"""


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def corpus_path(tmp_path: Path) -> Path:
    """Write corpus documents to tmp_path/corpus and return the corpus directory.

    Three documents satisfy required_frontmatter=["title", "cluster"]:
        exemplar1.md, exemplar2.md, exemplar3.md

    Two documents are excluded:
        incomplete.md  -- has title but no cluster
        no_frontmatter.md  -- has neither field
    """
    corpus = tmp_path / "corpus"
    corpus.mkdir()

    (corpus / "exemplar1.md").write_text(_EXEMPLAR1, encoding="utf-8")
    (corpus / "exemplar2.md").write_text(_EXEMPLAR2, encoding="utf-8")
    (corpus / "exemplar3.md").write_text(_EXEMPLAR3, encoding="utf-8")
    (corpus / "incomplete.md").write_text(_INCOMPLETE, encoding="utf-8")
    (corpus / "no_frontmatter.md").write_text(_NO_FRONTMATTER, encoding="utf-8")

    return corpus


@pytest.fixture
def corpus_vault(corpus_path: Path) -> Iterator[tuple[Vault, IndexStats]]:
    """A built Vault configured with ifcraftcorpus settings.

    Yields:
        Tuple of (vault, index_stats) so tests can inspect both.
    """
    vault = Vault(
        source_dir=corpus_path,
        settings=VaultSettings(
            required_frontmatter=["title", "cluster"],
            indexed_frontmatter_fields=["cluster", "topics"],
            read_only=True,
        ),
    )
    try:
        stats = vault.index.build_index()
        yield vault, stats
    finally:
        vault.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestRequiredFrontmatter:
    def test_required_frontmatter_excludes_incomplete(
        self, corpus_vault: tuple[Vault, IndexStats]
    ) -> None:
        """Only 3 documents are indexed; incomplete.md and no_frontmatter.md are skipped."""
        vault, _ = corpus_vault
        s = vault.reader.stats()
        assert s.document_count == 3

    def test_stats_skipped_count(self, corpus_vault: tuple[Vault, IndexStats]) -> None:
        """build_index() reports skipped == 2 (incomplete + no_frontmatter)."""
        _, index_stats = corpus_vault
        assert index_stats.skipped == 2


class TestSearchWithFilters:
    def test_search_with_cluster_filter(
        self, corpus_vault: tuple[Vault, IndexStats]
    ) -> None:
        """search(filters={"cluster": "nonfiction"}) returns only exemplar2."""
        vault, _ = corpus_vault
        results = vault.reader.search("guide", filters={"cluster": "nonfiction"})

        assert len(results) == 1
        assert results[0].path == "exemplar2.md"

    def test_search_with_fiction_filter(
        self, corpus_vault: tuple[Vault, IndexStats]
    ) -> None:
        """search(filters={"cluster": "fiction"}) returns only fiction docs."""
        vault, _ = corpus_vault
        results = vault.reader.search("gothic", filters={"cluster": "fiction"})

        paths = {r.path for r in results}
        # Keyword search for "gothic" only matches exemplar3.md (gothic in
        # title + body).  exemplar1.md has gothic only in frontmatter topics,
        # which is not in the FTS5 virtual table.
        assert paths == {"exemplar3.md"}, f"Unexpected paths in results: {paths}"

    def test_multi_tag_filter(self, corpus_vault: tuple[Vault, IndexStats]) -> None:
        """search with cluster=fiction AND topics=gothic returns only matching docs."""
        vault, _ = corpus_vault
        results = vault.reader.search(
            "gothic",
            filters={"cluster": "fiction", "topics": "gothic"},
        )

        paths = {r.path for r in results}
        # Keyword search for "gothic" only hits exemplar3.md (gothic in FTS
        # content).  The filters further restrict to cluster=fiction AND
        # topics=gothic, which exemplar3 satisfies.
        assert paths == {"exemplar3.md"}, f"Unexpected paths in results: {paths}"


class TestListTags:
    def test_list_tags_cluster(self, corpus_vault: tuple[Vault, IndexStats]) -> None:
        """list_tags("cluster") returns ["fiction", "nonfiction"] (sorted)."""
        vault, _ = corpus_vault
        clusters = vault.reader.list_tags("cluster")
        assert clusters == ["fiction", "nonfiction"]

    def test_list_tags_topics(self, corpus_vault: tuple[Vault, IndexStats]) -> None:
        """list_tags("topics") returns all distinct topic values from the 3 indexed docs."""
        vault, _ = corpus_vault
        topics = vault.reader.list_tags("topics")

        # Topics from the three indexed documents:
        #   exemplar1: horror, gothic, haunted-house
        #   exemplar2: science, space, exploration
        #   exemplar3: gothic, anthology
        expected = sorted(
            {
                "horror",
                "gothic",
                "haunted-house",
                "science",
                "space",
                "exploration",
                "anthology",
            }
        )
        assert topics == expected

    def test_list_tags_unindexed_field(
        self, corpus_vault: tuple[Vault, IndexStats]
    ) -> None:
        """list_tags("author") refuses — author is not an indexed field."""
        vault, _ = corpus_vault
        with pytest.raises(InvalidRequestError, match="'cluster', 'topics'"):
            vault.reader.list_tags("author")


class TestStats:
    def test_stats_indexed_fields(self, corpus_vault: tuple[Vault, IndexStats]) -> None:
        """The configured fields come first, then the OKF keys auto adds (#2487)."""
        vault, _ = corpus_vault
        s = vault.reader.stats()
        assert s.indexed_frontmatter_fields == [
            "cluster",
            "topics",
            "type",
            "status",
            "stale_after",
        ]


class TestFrontmatterInResults:
    def test_search_returns_frontmatter(
        self, corpus_vault: tuple[Vault, IndexStats]
    ) -> None:
        """Search results include the correct frontmatter dict for the matched document."""
        vault, _ = corpus_vault
        results = vault.reader.search("guide", filters={"cluster": "nonfiction"})

        assert len(results) == 1
        fm = results[0].frontmatter
        assert fm.get("title") == "Space Explorer's Guide"
        assert fm.get("cluster") == "nonfiction"
        assert "science" in fm.get("topics", [])
