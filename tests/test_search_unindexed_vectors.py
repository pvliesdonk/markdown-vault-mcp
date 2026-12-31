"""Search never returns a vector row of a note the keyword index lacks (#1505)."""

from __future__ import annotations

from typing import Any

import pytest

from markdown_vault_core.types import ANY_TOKEN
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.search_manager import embedded_notes, search_manager
from tests.fixtures.vector_store_contract import doc

QUERY = "harbour boats sailing"
NOTES = {
    "a.md": "# Alpha\n\nApples and pears.\n",
    "b.md": "# Beta\n\nBoats in the harbour.\n",
    "sub/c.md": "# Gamma\n\nWaves and tides.\n",
}


def _manager_with_ghost(path: str, vector: list[float], folder: str = "") -> Any:
    """A manager whose vector store also holds *path*, which has no index row."""
    vectors = embedded_notes(NOTES)
    vectors.replace_document(
        doc(path, [vector], folder=folder, title="Ghost"), expected_token=ANY_TOKEN
    )
    return search_manager(NOTES, vectors=vectors)


def _query_vector() -> list[float]:
    """The vector closest to the query there is: the query's own."""
    return MockEmbeddingProvider().embed_query([QUERY])[0]


@pytest.mark.small
@pytest.mark.parametrize("mode", ["semantic", "hybrid"])
def test_no_search_returns_an_unindexed_notes_vectors(mode: str) -> None:
    manager = _manager_with_ghost("ghost.md", _query_vector())
    results = manager.search(QUERY, mode=mode, limit=10)
    assert {r.path for r in results} == set(NOTES)


@pytest.mark.small
def test_get_similar_never_returns_an_unindexed_note() -> None:
    (row,) = embedded_notes(NOTES).rows_for("a.md")
    similar = _manager_with_ghost("ghost.md", list(row.vector)).get_similar("a.md")
    assert {r.path for r in similar} == {"b.md", "sub/c.md"}


@pytest.mark.small
def test_a_folder_search_skips_only_the_unindexed_note() -> None:
    manager = _manager_with_ghost("sub/ghost.md", _query_vector(), folder="sub")
    results = manager.search(QUERY, mode="semantic", folder="sub", limit=10)
    assert [r.path for r in results] == ["sub/c.md"]
