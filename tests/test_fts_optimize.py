"""Tests for FTS5 optimize after bulk purges (dead-segment hygiene).

Deleting rows from an FTS5 table only marks their tokens as deleted; the
dead entries stay in the on-disk segment b-trees until a merge. These tests
cover ``should_optimize`` thresholding, ``FTSIndex.optimize()`` behaviour,
and the bulk-purge call sites in ``IndexManager`` (including the issue #255
exclusion upgrade path).
"""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from markdown_vault_core.fts_index import (
    FTSIndex,
    should_optimize,
)
from markdown_vault_core.types import Chunk, ParsedNote
from tests.fixtures.index_manager import make_index_manager

if TYPE_CHECKING:
    from pathlib import Path

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_note(
    path: str = "test.md",
    title: str = "Test",
    chunks: list[Chunk] | None = None,
    content_hash: str = "abc123",
) -> ParsedNote:
    """Create a ParsedNote for testing.

    Args:
        path: Relative document path including ``.md`` extension.
        title: Document title.
        chunks: List of chunks. Defaults to a single generic chunk.
        content_hash: Hash string stored in the note.

    Returns:
        A fully-populated :class:`ParsedNote` suitable for indexing.
    """
    if chunks is None:
        chunks = [
            Chunk(heading="Test", heading_level=1, content="Test content", start_line=0)
        ]
    return ParsedNote(
        path=path,
        frontmatter={},
        title=title,
        chunks=chunks,
        content_hash=content_hash,
        modified_at=1000.0,
    )


class _FailingConnection:
    """Stand-in connection whose every execute raises OperationalError.

    ``sqlite3.Connection.execute`` cannot be patched on an instance (the
    attribute is read-only), so contention tests swap the whole connection
    for this stub instead.
    """

    def __init__(self, message: str) -> None:
        self._message = message

    def __enter__(self) -> _FailingConnection:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def execute(self, *_args: object, **_kwargs: object) -> None:
        raise sqlite3.OperationalError(self._message)


def _write_docs(directory: Path, count: int, prefix: str = "doc") -> list[Path]:
    """Write *count* small markdown files into *directory*.

    Args:
        directory: Target directory (created if missing).
        count: Number of files to create.
        prefix: Filename prefix.

    Returns:
        List of created file paths.
    """
    directory.mkdir(parents=True, exist_ok=True)
    files = []
    for i in range(count):
        f = directory / f"{prefix}{i}.md"
        f.write_text(
            f"# {prefix} {i}\n\nUnique content {prefix}{i} body text.\n",
            encoding="utf-8",
        )
        files.append(f)
    return files


def _dbstat_fts_data_size(db_path: Path) -> int | None:
    """Return SUM(pgsize) of the notes_fts_data shadow table via dbstat.

    Returns ``None`` when this SQLite build lacks the dbstat virtual table,
    so callers can skip size assertions in environments without it.
    """
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT SUM(pgsize) FROM dbstat WHERE name = 'notes_fts_data'"
        ).fetchone()
        return int(row[0] or 0)
    except sqlite3.OperationalError:
        return None
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# should_optimize thresholds
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestShouldOptimize:
    """Unit tests for the bulk-purge optimize threshold."""

    def test_purge_at_absolute_threshold_triggers(self) -> None:
        """Purging OPTIMIZE_MIN_PURGED_DOCS documents qualifies."""
        assert should_optimize(25, 1000) is True

    def test_purge_below_both_thresholds_does_not_trigger(self) -> None:
        """A small purge of a large corpus does not qualify."""
        assert should_optimize(24, 1000) is False

    def test_purge_at_fractional_threshold_triggers(self) -> None:
        """Purging >= 10% of a small corpus qualifies."""
        assert should_optimize(3, 20) is True  # 15% of corpus.

    def test_purge_below_fractional_threshold_does_not_trigger(self) -> None:
        """Purging < 10% of a small corpus does not qualify."""
        assert should_optimize(1, 20) is False  # 5% of corpus.

    def test_zero_purged_never_triggers(self) -> None:
        """No purge, no optimize."""
        assert should_optimize(0, 100) is False

    def test_empty_corpus_never_triggers(self) -> None:
        """Guard against division by zero on an empty corpus."""
        assert should_optimize(5, 0) is False


# ---------------------------------------------------------------------------
# FTSIndex.optimize()
# ---------------------------------------------------------------------------


class TestOptimize:
    """Unit tests for FTSIndex.optimize()."""

    @pytest.mark.small
    def test_optimize_runs_and_returns_true(self) -> None:
        """optimize() executes the FTS5 optimize command and reports success."""
        idx = FTSIndex(":memory:")
        idx.build_from_notes([make_note("a.md"), make_note("b.md")])
        idx.delete_by_path("a.md")

        assert idx.optimize() is True

    @pytest.mark.small
    def test_optimize_preserves_search_results(self) -> None:
        """Surviving documents remain searchable after optimize()."""
        idx = FTSIndex(":memory:")
        idx.build_from_notes(
            [
                make_note(
                    "keep.md",
                    chunks=[
                        Chunk(
                            heading="K",
                            heading_level=1,
                            content="zanzibar survives",
                            start_line=0,
                        )
                    ],
                ),
                make_note("drop.md"),
            ]
        )
        idx.delete_by_path("drop.md")
        idx.optimize()

        results = idx.search("zanzibar")
        assert [r.path for r in results] == ["keep.md"]

    @pytest.mark.medium
    def test_optimize_shrinks_dead_segments(self, tmp_path: Path) -> None:
        """After a bulk delete, optimize() shrinks the FTS5 segment b-trees.

        Measured via the dbstat virtual table; the size assertion is skipped
        when this SQLite build does not provide dbstat.
        """
        db_path = tmp_path / "index.db"
        idx = FTSIndex(db_path)
        # Index enough distinct-token content for measurable segments.
        notes = [
            make_note(
                f"doc{i}.md",
                chunks=[
                    Chunk(
                        heading=f"Heading {i}",
                        heading_level=1,
                        content=" ".join(f"token{i}word{j}" for j in range(200)),
                        start_line=0,
                    )
                ],
                content_hash=f"hash{i}",
            )
            for i in range(40)
        ]
        idx.build_from_notes(notes)

        for i in range(40):
            idx.delete_by_path(f"doc{i}.md")
        size_before = _dbstat_fts_data_size(db_path)

        assert idx.optimize() is True
        size_after = _dbstat_fts_data_size(db_path)
        idx.close()

        if size_before is None or size_after is None:
            pytest.skip("dbstat virtual table not available in this SQLite build")
        assert size_after < size_before

    @pytest.mark.small
    def test_optimize_tolerates_busy_database(self, monkeypatch) -> None:
        """A busy database skips the optimize instead of raising."""
        idx = FTSIndex(":memory:")
        idx.build_from_notes([make_note("a.md")])

        monkeypatch.setattr(
            idx, "_conn", lambda: _FailingConnection("database is busy")
        )
        assert idx.optimize() is False

    @pytest.mark.small
    def test_optimize_tolerates_locked_past_retry_budget(self, monkeypatch) -> None:
        """A lock held past the retry budget skips the optimize."""
        idx = FTSIndex(":memory:")
        idx.build_from_notes([make_note("a.md")])

        def _exhausted(_operation, **_kwargs):
            raise sqlite3.OperationalError("database table is locked: notes_fts")

        monkeypatch.setattr(
            "markdown_vault_core.fts_index._retry_on_sqlite_locked", _exhausted
        )
        assert idx.optimize() is False

    @pytest.mark.small
    def test_optimize_propagates_other_operational_errors(self, monkeypatch) -> None:
        """Non-lock OperationalErrors are not swallowed."""
        idx = FTSIndex(":memory:")

        monkeypatch.setattr(idx, "_conn", lambda: _FailingConnection("disk I/O error"))
        with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
            idx.optimize()


# ---------------------------------------------------------------------------
# IndexManager bulk-purge call sites
# ---------------------------------------------------------------------------


@pytest.mark.medium
@pytest.mark.parametrize(("purged", "runs"), [(26, 1), (1, 0)])
class TestBulkPurgeOptimize:
    """The index manager optimizes after a purge past the threshold (#255)."""

    def test_a_reindex_counts_the_deleted_notes(
        self, tmp_path: Path, purged: int, runs: int
    ) -> None:
        vault = tmp_path / "vault"
        files = _write_docs(vault, 30)
        mgr, fts, _ = make_index_manager(vault, tmp_path)
        mgr.build_index()
        for path in files[:purged]:
            path.unlink()
        with patch.object(fts, "optimize", wraps=fts.optimize) as spy:
            assert mgr.reindex().deleted == purged
        assert spy.call_count == runs

    def test_a_build_counts_the_newly_excluded_notes(
        self, tmp_path: Path, purged: int, runs: int
    ) -> None:
        vault = tmp_path / "vault"
        _write_docs(vault, 30)
        _write_docs(vault / ".claude", purged, prefix="transcript")
        before, fts, _ = make_index_manager(vault, tmp_path / "s1")
        before.build_index()
        mgr, _, _ = make_index_manager(
            vault, tmp_path / "s2", fts=fts, exclude_patterns=[".claude/**"]
        )
        with patch.object(fts, "optimize", wraps=fts.optimize) as spy:
            mgr.build_index()
        assert len(fts.list_notes()) == 30
        assert spy.call_count == runs
