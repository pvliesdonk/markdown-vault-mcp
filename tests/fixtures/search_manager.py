"""A ``SearchManager`` over notes given as text, for small search tests.

The index is the real one, in memory; the content store is a stub that lists
the same notes; the vector store is a stub that answers with a ranking the
test chooses. No file is read and no thread is started.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import create_autospec

from markdown_vault_mcp.fts_index import FTSIndex
from markdown_vault_mcp.interfaces import ContentEnumerator, EmbeddingStore
from markdown_vault_mcp.managers.search import SearchManager
from markdown_vault_mcp.scanner import parse_note_content
from markdown_vault_mcp.types import ContentEntry, ContentListing
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.paths import ABSENT_DIR

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from markdown_vault_mcp.okf import OkfDetector
    from markdown_vault_mcp.providers import EmbeddingProvider


def search_manager(
    notes: Mapping[str, str],
    *,
    okf_detector: OkfDetector | None = None,
    indexed_fields: Sequence[str] = (),
    vectors: EmbeddingStore | None = None,
    embedding_provider: EmbeddingProvider | None = None,
) -> SearchManager:
    """Build a manager whose index and content store both hold *notes*.

    Args:
        notes: Each note's vault-relative path mapped to its full text.
        okf_detector: The OKF detector, usually
            :func:`tests.fixtures.okf.stub_detector`.
        indexed_fields: The frontmatter keys the index can filter on.
        vectors: The vector store semantic and hybrid search read, usually
            :func:`ranked_vectors`.
        embedding_provider: What embeds the query; ``None`` for the shared
            fake.

    Returns:
        The manager.
    """
    fts = FTSIndex(":memory:", indexed_frontmatter_fields=list(indexed_fields))
    fts.build_from_notes(
        parse_note_content(text.encode("utf-8"), path, 0.0)
        for path, text in notes.items()
    )
    content = create_autospec(ContentEnumerator, instance=True)
    content.list_content.return_value = ContentListing(
        tuple(ContentEntry(path, "note", len(notes[path])) for path in sorted(notes)),
        complete=True,
    )
    manager = SearchManager(
        fts=fts,
        source_dir=ABSENT_DIR,
        indexed_frontmatter_fields=list(indexed_fields),
        okf_detector=okf_detector,
        embedding_provider=embedding_provider or MockEmbeddingProvider(),
        content=content,
    )
    if vectors is not None:
        manager.vectors = vectors
    return manager


def ranked_vectors(ranking: Sequence[tuple[str, float]]) -> Any:
    """A vector store whose every search returns *ranking*, best first.

    Args:
        ranking: ``(path, score)`` pairs, in the order the store ranks them.

    Returns:
        A stub of :class:`~markdown_vault_mcp.interfaces.EmbeddingStore`; a
        test reads the limits it was asked for from ``search.call_args_list``.
    """
    rows = [
        {
            "path": path,
            "title": path,
            "folder": "",
            "heading": None,
            "content": "zebra",
            "score": score,
            "start_line": 1,
        }
        for path, score in ranking
    ]
    store = create_autospec(EmbeddingStore, instance=True)
    store.count = len(rows)
    store.identity.dimension = MockEmbeddingProvider().dimension
    store.search.side_effect = lambda _vector, *, limit, **_scope: rows[:limit]
    return store
