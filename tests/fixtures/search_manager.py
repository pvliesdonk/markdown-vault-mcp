"""A ``SearchManager`` over notes given as text, for small search tests.

The index is the real one, in memory; the content store is a stub that lists
the same notes; the vector store is the real one, in memory, or a stub that
answers with a ranking the test chooses. No file is read and no thread is
started.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import create_autospec

from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.interfaces import ContentEnumerator, EmbeddingStore
from markdown_vault_core.managers.link import LinkManager
from markdown_vault_core.managers.search import SearchManager
from markdown_vault_core.scanner import parse_note_content
from markdown_vault_core.stores.numpy_sidecar import NumpySidecarBackend
from markdown_vault_core.types import (
    ANY_TOKEN,
    ContentEntry,
    ContentListing,
    DocumentRows,
    EmbeddingIdentity,
    VectorRow,
)
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.paths import ABSENT_DIR

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from markdown_vault_core.providers import EmbeddingProvider
    from markdown_vault_core.scanner import ChunkStrategy


def _index_of(
    notes: Mapping[str, str],
    indexed_fields: Sequence[str],
    chunker: ChunkStrategy | None,
) -> FTSIndex:
    """Return a real index of *notes*, in memory."""
    fts = FTSIndex(":memory:", indexed_frontmatter_fields=list(indexed_fields))
    fts.build_from_notes(
        parse_note_content(text.encode("utf-8"), path, 0.0, chunk_strategy=chunker)
        for path, text in notes.items()
    )
    fts.resolve_vault_wikilinks()
    return fts


def search_manager(
    notes: Mapping[str, str],
    *,
    indexed_fields: Sequence[str] = (),
    vectors: EmbeddingStore | None = None,
    chunker: ChunkStrategy | None = None,
    **options: Any,
) -> SearchManager:
    """Build a manager whose index and content store both hold *notes*.

    Args:
        notes: Each note's vault-relative path mapped to its full text.
        indexed_fields: The frontmatter keys the index can filter on.
        vectors: The vector store semantic and hybrid search read, usually
            :func:`ranked_vectors` or :func:`embedded_notes`.
        chunker: How the notes are cut into chunks; ``None`` cuts at headings
            only. Give :func:`embedded_notes` the same one.
        **options: Passed to :class:`SearchManager` as they are. An
            ``okf_detector`` is usually
            :func:`tests.fixtures.okf.stub_detector`. The defaults are the
            shared fake as ``embedding_provider``, :func:`content_store` of
            *notes* as ``content``, and a real ``link_manager``. An ``fts``
            given here takes the place of the index of *notes*.

    Returns:
        The manager.
    """
    index = options.get("fts") or _index_of(notes, indexed_fields, chunker)
    manager = SearchManager(
        source_dir=ABSENT_DIR,
        indexed_frontmatter_fields=list(indexed_fields),
        **{
            "fts": index,
            "embedding_provider": MockEmbeddingProvider(),
            "content": content_store(notes),
            "link_manager": LinkManager(fts=index, source_dir=ABSENT_DIR),
            **options,
        },
    )
    if vectors is not None:
        manager.vectors = vectors
    return manager


def content_store(files: Mapping[str, str | None], *, complete: bool = True) -> Any:
    """A content store that lists *files*, whatever folder it is asked for.

    Args:
        files: Each file's vault-relative path mapped to its text, ``None``
            for a file the store lists but cannot read. A path that does not
            end in ``.md`` is an attachment.
        complete: Whether the listing says every folder was read.

    Returns:
        A stub of :class:`~markdown_vault_core.interfaces.ContentEnumerator`,
        whose files all changed at time 0.
    """
    content = create_autospec(ContentEnumerator, instance=True)
    content.list_content.return_value = ContentListing(
        tuple(
            ContentEntry(
                path,
                "note" if path.endswith(".md") else "attachment",
                None if text is None else len(text),
                modified_at=0.0,
            )
            for path, text in sorted(files.items())
        ),
        complete=complete,
    )
    content.serves.return_value = True
    content.read_head.side_effect = lambda path, limit: (
        None if (text := files[path]) is None else text[:limit]
    )
    return content


def stored_vectors(
    documents: Iterable[DocumentRows], provider: EmbeddingProvider
) -> EmbeddingStore:
    """The real vector store, in memory, holding *documents*.

    Args:
        documents: The rows of each note, usually built with
            :func:`tests.fixtures.vector_store_contract.doc`.
        provider: The provider whose identity the store carries: the one the
            manager embeds its queries with.

    Returns:
        The store.
    """
    store = NumpySidecarBackend().open(None, EmbeddingIdentity.of(provider, "v1"))
    for document in documents:
        store.replace_document(document, expected_token=ANY_TOKEN)
    return store


def embedded_notes(
    notes: Mapping[str, str],
    provider: EmbeddingProvider | None = None,
    *,
    chunker: ChunkStrategy | None = None,
) -> EmbeddingStore:
    """The real vector store, in memory, holding a row for each chunk of *notes*.

    Args:
        notes: Each note's vault-relative path mapped to its full text.
        provider: The provider that embeds the chunks; ``None`` is the shared
            fake, as in :func:`search_manager`.
        chunker: How the notes are cut into chunks, as in
            :func:`search_manager`.

    Returns:
        The store.
    """
    embedder = provider if provider is not None else MockEmbeddingProvider()
    documents = []
    for path, text in notes.items():
        note = parse_note_content(
            text.encode("utf-8"), path, 0.0, chunk_strategy=chunker
        )
        vectors = embedder.embed([chunk.content for chunk in note.chunks])
        rows = [
            VectorRow(
                vector,
                {
                    "path": path,
                    "title": note.title,
                    "folder": path.rpartition("/")[0],
                    "heading": chunk.heading,
                    "content": chunk.content,
                    "start_line": chunk.start_line,
                },
            )
            for vector, chunk in zip(vectors, note.chunks, strict=True)
        ]
        documents.append(DocumentRows(path, None, rows))
    return stored_vectors(documents, embedder)


def ranked_vectors(
    ranking: Sequence[tuple[str, float]], *, notes: Mapping[str, str] | None = None
) -> Any:
    """A vector store whose every search returns *ranking*, best first.

    Args:
        ranking: ``(path, score)`` pairs, in the order the store ranks them.
        notes: The text of each ranked note, a single chunk without a heading;
            a hybrid search pairs a row with the keyword hit of the same text.
            ``None`` gives every row the text ``zebra``.

    Returns:
        A stub of :class:`~markdown_vault_core.interfaces.EmbeddingStore`; a
        test reads the limits it was asked for from ``search.call_args_list``.
    """
    rows = [
        {
            "path": path,
            "title": path,
            "folder": "",
            "heading": None,
            "content": "zebra" if notes is None else notes[path].strip(),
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
