"""Search collapses a note's chunks into one result (issue #469)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.types import GroupedResult
from tests.fixtures.search_manager import embedded_notes, search_manager

if TYPE_CHECKING:
    from markdown_vault_core.managers.search import SearchManager

#: ``multi.md`` is long enough to be split into a chunk per heading.
NOTES = {
    "multi.md": (
        "# A\n\n"
        + "foo something foo\n" * 12
        + "\n## B\n\n"
        + "foo elsewhere foo\n" * 12
        + "\n## C\n\nfoo third section foo\n"
    ),
    "other.md": "# Other\n\n" + "baz baz baz\n" * 12,
}


@pytest.fixture
def manager() -> SearchManager:
    """A manager over ``NOTES``, keyword index and vectors both."""
    return search_manager(NOTES, vectors=embedded_notes(NOTES))


@pytest.mark.small
@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
@pytest.mark.parametrize("per_file", [1, 2, 3])
def test_a_notes_chunks_become_the_sections_of_one_result(
    manager: SearchManager, mode: Any, per_file: int
) -> None:
    """Each mode groups its own rows, so each runs every cap."""
    results = manager.search("foo", mode=mode, chunks_per_file=per_file)
    assert all(isinstance(r, GroupedResult) for r in results)
    assert len({r.path for r in results}) == len(results)
    (multi,) = (r for r in results if r.path == "multi.md")
    assert len(multi.sections) == per_file
    assert multi.score == max(section.score for section in multi.sections)


@pytest.mark.small
def test_a_cap_below_one_is_refused(manager: SearchManager) -> None:
    with pytest.raises(InvalidRequestError, match="chunks_per_file"):
        manager.search("foo", chunks_per_file=0)


@pytest.mark.small
def test_get_similar_returns_a_note_once(manager: SearchManager) -> None:
    (multi,) = manager.get_similar("other.md", limit=10, chunks_per_file=2)
    assert (multi.path, len(multi.sections)) == ("multi.md", 2)
    assert multi.score == max(section.score for section in multi.sections)


@pytest.mark.small
def test_get_context_keeps_one_section_of_a_similar_note(
    manager: SearchManager,
) -> None:
    (multi,) = manager.get_context("other.md").similar
    assert isinstance(multi, GroupedResult)
    assert (multi.path, len(multi.sections)) == ("multi.md", 1)


@pytest.mark.small
def test_a_similar_notes_score_is_not_lowered_for_its_length(
    manager: SearchManager,
) -> None:
    """A semantic search lowers the score of a long note; similarity does not (#472)."""
    vectors = manager.vectors
    assert vectors is not None
    raw = vectors.similar_to_document("other.md", limit=10)
    best = max(row["score"] for row in raw)
    (similar,) = manager.get_similar("other.md")
    (context,) = manager.get_context("other.md").similar
    assert similar.score == context.score == pytest.approx(best)
