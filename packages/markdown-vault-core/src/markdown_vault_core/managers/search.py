"""Search, list, and query manager.

Handles all search operations (keyword, semantic, hybrid), document listing,
folder/tag enumeration, recent notes, similar notes, and consolidated
context queries with dependency injection — receives only the FTS index,
source directory, and optional collaborators.
"""

from __future__ import annotations

import contextlib
import fnmatch
import functools
import json
import logging
import mimetypes
import sqlite3
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, TypeVar, cast

from markdown_vault_core._path_search import search_paths
from markdown_vault_core.embed_text import is_embeddable
from markdown_vault_core.exceptions import (
    ConfigurationError,
    DocumentNotFoundError,
    EmbeddingsNotConfiguredError,
    ExactQueriesNotSupportedError,
    InvalidRequestError,
    StoreCorruptError,
    StoreOpenError,
)
from markdown_vault_core.inventory import (
    HEAD_READ_CHARS,
    read_frontmatter,
)
from markdown_vault_core.managers._ranking import (
    ChannelRow as _ChannelRow,
)
from markdown_vault_core.managers._ranking import (
    GroupableFTS as _GroupableFTS,
)
from markdown_vault_core.managers._ranking import (
    PathScorableRow as _PathScorableRow,
)
from markdown_vault_core.managers._ranking import (
    SemanticRow as _SemanticRow,
)
from markdown_vault_core.managers._ranking import (
    apply_folder_boost as _apply_folder_boost,
)
from markdown_vault_core.managers._ranking import (
    apply_length_downweight as _apply_length_downweight,
)
from markdown_vault_core.managers._ranking import (
    apply_okf_downweight as _apply_okf_downweight,
)
from markdown_vault_core.managers._ranking import (
    compute_snippet_window as _compute_snippet_for_semantic,
)
from markdown_vault_core.managers._ranking import (
    group_by_path as _group_by_path,
)
from markdown_vault_core.okf import (
    OKF_FILTER_KEYS,
    derive_annotation,
    is_bundle_member_path,
    is_okf_reserved_file,
    matches_okf_filters,
    okf_downweight_factor,
    parse_stale_filter,
)
from markdown_vault_core.scanner import _resolve_title
from markdown_vault_core.types import (
    DEFAULT_SEARCH_MODES,
    AttachmentInfo,
    BacklinkInfo,
    DocumentMeta,
    GroupedResult,
    ListedNote,
    NoteContext,
    NoteInfo,
    OutlinkInfo,
    SectionHit,
    VaultStats,
)
from markdown_vault_core.utils import (
    effective_attachment_extensions,
    folder_matches,
    fts_row_to_note_info,
    is_path_excluded,
    normalize_folder,
    validate_path,
)

if TYPE_CHECKING:
    import builtins
    from collections.abc import Callable, Mapping, Sequence

    from markdown_vault_core.interfaces import (
        ContentEnumerator,
        EmbeddingStore,
        KeywordGraphIndex,
        RunsExactQueries,
    )
    from markdown_vault_core.managers._vector_slot import VectorStoreSlot
    from markdown_vault_core.managers.link import LinkManager
    from markdown_vault_core.okf import OkfDetector
    from markdown_vault_core.providers import EmbeddingProvider
    from markdown_vault_core.query_types import (
        NoteAggregate,
        NoteCount,
        NoteGrouping,
        NoteQuery,
        NoteQueryPage,
        PathQuery,
        PathSearchResult,
    )
    from markdown_vault_core.types import ContentEntry, FTSResult, NoteState

logger = logging.getLogger(__name__)

# RRF constant — standard value recommended in the original paper.
_RRF_K = 60

# Floor for the vector-search candidate pool, applied by both the semantic and
# the hybrid path. Vector search does a full linear scan and sort regardless of
# limit (see EmbeddingStore.search), so a wide floor only costs the final slice,
# not extra distance work. It keeps recall of the best-scoring documents from
# depending on how large a limit the caller passed.
_SEMANTIC_CANDIDATE_FLOOR = 1000

# Maximum folder peers returned by get_context().
_CONTEXT_FOLDER_PEERS_LIMIT = 20

#: Row type for the OKF ranking downweight — any channel row with path + score.
_RankT = TypeVar("_RankT", bound=_PathScorableRow)
_CandidateT = TypeVar("_CandidateT")

#: The path and ``section_id`` of the chunk a keyword snippet was cut from.
_SnippetKey = tuple[str, int]


class _ChunkText(NamedTuple):
    """What the two channels share about a chunk: its note, heading and text.

    The heading alone does not tell chunks apart: a note can repeat one, and
    every piece of a long section carries the section's. Neither does
    ``start_line``, which the pieces of one long source line share.
    """

    path: str
    heading: str | None
    content: str


#: A chunk, and which of a channel's rows with that same text it is, from 1.
_ChunkKey = tuple[_ChunkText, int]


def _chunk_text(row: _ChannelRow) -> _ChunkText:
    """Return what identifies *row*'s chunk in either channel."""
    return _ChunkText(row.path, row.heading, row.content)


def _rrf_accumulate(
    rows: Sequence[_ChannelRow],
    *,
    rrf_scores: dict[_ChunkKey, float],
    chunk_meta: dict[_ChunkKey, dict[str, Any]],
    channel_chunks: set[_ChunkText],
) -> None:
    """Fold one ranked channel into the Reciprocal Rank Fusion accumulators.

    Each row contributes ``1 / (_RRF_K + rank)`` to its own chunk. Sections of
    one note with the same heading and the same text stay separate chunks: the
    first in one channel pairs with the first in the other. ``chunk_meta``
    keeps the first channel's row payload per key (``setdefault``), so fold
    order decides which channel's metadata wins for chunks present in both.

    Args:
        rows: One channel's rows, pre-sorted by descending channel score.
        rrf_scores: Accumulated RRF score per chunk key (mutated).
        chunk_meta: First-seen row payload per chunk key (mutated).
        channel_chunks: The chunks this channel found (mutated).
    """
    seen: Counter[_ChunkText] = Counter()
    for rank, row in enumerate(rows, start=1):
        chunk = _chunk_text(row)
        seen[chunk] += 1
        key = (chunk, seen[chunk])
        rrf_scores[key] = rrf_scores.get(key, 0.0) + 1.0 / (_RRF_K + rank)
        channel_chunks.add(chunk)
        chunk_meta.setdefault(
            key,
            {
                "title": row.title,
                "folder": row.folder,
                "start_line": row.start_line,
                "section_id": row.section_id,
            },
        )


class _RebuildFailedError(Exception):
    """Carries a rebuild's error past the closed-store retry (#1904)."""

    def __init__(self, error: RuntimeError) -> None:
        super().__init__(str(error))
        self.error = error


class SearchManager:
    """Manages search, listing, and query operations against the vault.

    Args:
        fts: The FTS index to query.
        source_dir: Absolute path to the vault root directory.
        embeddings_path: Base path of the embedding store's files.
            ``None`` keeps the vectors in memory; semantic search follows
            *embedding_provider* alone (#1708).
        embedding_provider: Provider used to generate embeddings.
        indexed_frontmatter_fields: Frontmatter keys promoted to
            ``document_tags`` for structured filtering.
        exclude_patterns: Glob patterns for paths to exclude from listing.
        attachment_extensions: Allowed non-.md extensions.  ``None`` uses
            the default set.
        link_manager: Optional :class:`LinkManager` for context queries.
        okf_detector: Optional OKF detection probe; enables
            :meth:`okf_stats`. ``None`` keeps every OKF surface inert.
        rebuild_embeddings: Callback to rebuild all embeddings from scratch.
            Invoked by ``_load_vectors`` on any unrecoverable sidecar fault —
            an embedding-identity mismatch (provider, model, or provider
            variant), an embedding-text format mismatch, a row-count
            mismatch, or a truncated/zero-byte/incomplete sidecar; and by
            ``_search_vectors`` when the query vector's length differs from
            a populated store's dimension (#1904). ``None``
            leaves the store alone and the search raises the store's
            :exc:`~markdown_vault_core.exceptions.StoreCorruptError` or
            :exc:`~markdown_vault_core.exceptions.StoreIncompatibleError`
            (#1734, #1778).
        folder_weights: Folder-prefix score multipliers applied to every
            search mode just before file grouping.  ``None`` disables the
            boost.
        embed_text_format: The current embedding-text format token; a
            persisted vector sidecar with a different token routes to
            ``rebuild_embeddings``.
        vector_slot: The vault's vector store; ``None`` builds one from
            *embeddings_path* and *embedding_provider* with the numpy backend.
        content: What the content store serves, which :meth:`list` lists
            (#1442); ``None`` lists *source_dir* with the default served set
            and conventions filenames, and no templates folder.
        required_frontmatter: The frontmatter keys a note must carry for the
            index to admit it; :meth:`list` lists a note missing one as
            ``not_admitted``.
    """

    def __init__(
        self,
        fts: KeywordGraphIndex,
        source_dir: Path,
        *,
        embeddings_path: Path | None = None,
        embedding_provider: EmbeddingProvider | None = None,
        indexed_frontmatter_fields: list[str] | None = None,
        exclude_patterns: list[str] | None = None,
        attachment_extensions: Sequence[str] | None = None,
        link_manager: LinkManager | None = None,
        okf_detector: OkfDetector | None = None,
        rebuild_embeddings: Callable[[], None] | None = None,
        chunks_per_file: int = 2,
        snippet_words: int = 200,
        length_downweight_alpha: float = 0.25,
        default_mode: str = "auto",
        folder_weights: dict[str, float] | None = None,
        embed_text_format: str = "v1",
        vector_slot: VectorStoreSlot | None = None,
        content: ContentEnumerator | None = None,
        required_frontmatter: Sequence[str] | None = None,
        title_field: str = "title",
    ) -> None:
        self._fts = fts
        self._source_dir = source_dir
        self._embeddings_path = embeddings_path
        self._embedding_provider = embedding_provider
        self._indexed_frontmatter_fields: list[str] = indexed_frontmatter_fields or []
        self._exclude_patterns = exclude_patterns
        self._attachment_extensions = attachment_extensions
        self._link_manager = link_manager
        self._okf = okf_detector
        self._rebuild_embeddings = rebuild_embeddings
        self._chunks_per_file = chunks_per_file
        self._snippet_words = snippet_words
        self._length_downweight_alpha = length_downweight_alpha
        if default_mode not in DEFAULT_SEARCH_MODES:
            # The configuration boundary already rejects this, but a library
            # consumer reaches Vault/SearchManager without passing through it.
            # Unvalidated, an unrecognised mode survives _resolve_mode's cast
            # and lands in search()'s final dispatch branch, running hybrid
            # under a name nobody asked for (#1205).
            raise ConfigurationError(
                "default_mode must be one of "
                f"{', '.join(sorted(DEFAULT_SEARCH_MODES))}; got {default_mode!r}"
            )
        self._default_mode = default_mode
        self._folder_weights = folder_weights
        self._embed_text_format = embed_text_format

        if vector_slot is None:
            from markdown_vault_core.managers._vector_slot import VectorStoreSlot
            from markdown_vault_core.stores.numpy_sidecar import NumpySidecarBackend

            vector_slot = VectorStoreSlot(
                backend=NumpySidecarBackend(),
                location=embeddings_path,
                provider=embedding_provider,
                text_format=embed_text_format,
            )
        # The vector store is opened lazily through the slot (#1777).
        self._slot = vector_slot
        if content is None:
            from markdown_vault_core.source_probe import FileContentEnumerator

            content = FileContentEnumerator(
                source_dir, attachment_extensions=attachment_extensions
            )
        self._content = content
        self._required_frontmatter = tuple(required_frontmatter or ())
        self._title_field = title_field

    # ------------------------------------------------------------------
    # Vector index property (shared with IndexManager's EmbeddingsManager)
    # ------------------------------------------------------------------

    @property
    def vectors(self) -> EmbeddingStore | None:
        """Return the installed vector store, or ``None`` until it is opened."""
        return self._slot.current()

    @vectors.setter
    def vectors(self, value: EmbeddingStore | None) -> None:
        self._slot.replace(value)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _validate_path(self, path: str) -> None:
        """Validate that *path* ends with ``.md`` and stays inside source_dir.

        Args:
            path: Relative vault path to validate.

        Raises:
            InvalidRequestError: If the path does not end with ``.md`` or escapes
                the source directory.
        """
        validate_path(path, self._source_dir)

    def _vectors_available(self) -> bool:
        """Report whether semantic search is configured for this vault.

        Returns:
            ``True`` when an embedding provider is set; its vectors may be
            held in memory (#1708).
        """
        return self._embedding_provider is not None

    def _resolve_mode(
        self, mode: Literal["keyword", "semantic", "hybrid"] | None
    ) -> Literal["keyword", "semantic", "hybrid"]:
        """Resolve a caller's *mode* against the configured default.

        ``None`` means "no preference", so the configured ``default_mode``
        applies. The shipped default, ``"auto"``, picks ``"hybrid"`` when
        this vault has embeddings and ``"keyword"`` when it does not: a
        vault that paid to build a vector index should search it without
        every caller having to ask.

        A pinned ``"semantic"``/``"hybrid"`` default degrades the same way
        as ``"auto"`` when embeddings are absent, rather than raising — so
        no configured default can make an unconfigured vault unsearchable.

        An explicit mode is honoured verbatim, including when it cannot be
        served. Silently downgrading a caller who asked for semantic search
        would return keyword results under a semantic label; that failure
        belongs at the call site.

        Args:
            mode: The caller's requested mode, or ``None`` for the default.

        Returns:
            The mode to execute.
        """
        if mode is not None:
            return mode
        default = self._default_mode
        if default != "keyword" and not self._vectors_available():
            logger.debug(
                "search_default_mode_fallback requested_mode=%r fallback_mode=keyword",
                default,
            )
            return "keyword"
        if default == "auto":
            return "hybrid"
        return cast('Literal["keyword", "semantic", "hybrid"]', default)

    def _require_vectors(self) -> None:
        """Raise :class:`EmbeddingsNotConfiguredError` if semantic search is unconfigured."""
        if not self._vectors_available():
            raise EmbeddingsNotConfiguredError(
                "Semantic search is not enabled on this server; search with "
                "mode='keyword' instead."
            )

    def _vector_rows(
        self, read: Callable[[EmbeddingStore], list[dict[str, Any]]]
    ) -> list[dict[str, Any]]:
        """Run *read* on the vault's store; once more on the store a build swapped in.

        A first build closes the store a read took before any vectors
        existed (#1504). A read that loses that race reads the store the
        build installed instead of failing. A read that finds the store
        damaged, although it opened, has it moved aside and rebuilt on the
        writer thread, as a store that fails its open is, and reads the
        rebuilt one (#1881). Any other failure propagates.

        Raises:
            RuntimeError: If the store is closed and was not replaced.
            StoreCorruptError: If the store is damaged and this manager has
                no ``rebuild_embeddings``.
        """
        store = self._load_vectors()
        if store is None:
            return []
        try:
            return read(store)
        except RuntimeError:
            replaced = self._load_vectors()
            if replaced is None or replaced is store:
                raise
            return read(replaced)
        except StoreCorruptError:
            if self._rebuild_embeddings is None:
                raise
            # The store passed is the one this read opened. A read that
            # for_query sent to another store and that store failed is
            # retried once on it here, and recovered at the next search.
            rebuilt = self._slot.rebuilt_after_read(store, self._rebuild_embeddings)
            if rebuilt is None:
                raise
            return read(rebuilt)

    def _search_vectors(
        self,
        query: str,
        limit: int,
        folder: str | None,
        *,
        embed: Callable[[str], list[float]] | None = None,
    ) -> list[dict[str, Any]]:
        """Search the vault's store for *query*; an empty store embeds nothing.

        A query vector of another length than the store's sends the store to
        its slot first, which rebuilds or refuses it (#1904). A rebuild that
        fails is raised as it is, never retried as a closed store by
        :meth:`_vector_rows`.

        Args:
            query: The search text.
            limit: Maximum number of rows.
            folder: Restrict to this folder prefix, or ``None``.
            embed: Optional request-local query embedding callable.

        Returns:
            The store's rows, best first.

        Raises:
            StoreIncompatibleError: If the store holds vectors of another
                dimension and may not be rebuilt.
            RuntimeError: If the rebuild fails.
        """

        def read(store: EmbeddingStore) -> list[dict[str, Any]]:
            if not store.count:
                return []
            vector = (embed or self._query_vector)(query)
            try:
                store = self._slot.for_query(
                    store, len(vector), rebuild=self._rebuild_embeddings
                )
            except RuntimeError as exc:
                raise _RebuildFailedError(exc) from exc
            return store.search(vector, limit=limit, folder=folder)

        try:
            return self._vector_rows(read)
        except _RebuildFailedError as failed:
            raise failed.error from failed.error.__cause__

    def _load_vectors(self) -> EmbeddingStore | None:
        """Open or return the vault's vector store through its slot (#1777).

        See :class:`~markdown_vault_core.managers._vector_slot.VectorStoreSlot`
        for what happens when the store will not open.

        Returns:
            The store, or ``None`` when it is held in memory and not built
            yet: there is nothing to search then.

        Raises:
            RuntimeError: If called without a prior ``_require_vectors()``
                (``_embedding_provider`` is ``None``).
            StoreCorruptError: If the store is damaged and this manager has
                no ``rebuild_embeddings``.
            StoreIncompatibleError: If the store is of another identity and
                this manager has no ``rebuild_embeddings``.
            ValueError: If a rebuild fails to produce a usable store.
        """
        if self._embedding_provider is None:
            raise RuntimeError(
                "_require_vectors() must be called before _load_vectors()"
            )
        if self._slot.current() is None and self._slot.location is None:
            # Held in memory (#1708) and not built yet: there is nothing to
            # search. Opening here would install a store over the one a
            # running build_embeddings is filling, and computing the identity
            # would probe the provider, which may be down.
            return None
        return self._slot.get(rebuild=self._rebuild_embeddings)

    def _query_vector(self, query: str) -> list[float]:
        """Embed *query* the way the index embeds queries."""
        if self._embedding_provider is None:  # pragma: no cover - guarded by callers
            raise RuntimeError("_require_vectors() must be called first")
        return self._embedding_provider.embed_query([query])[0]

    def _get_frontmatter(self, path: str) -> dict[str, Any]:
        """Return the frontmatter dict for a document from the FTS index.

        Falls back to an empty dict if the document is not found.

        Args:
            path: Relative document path.

        Returns:
            Parsed frontmatter dict.
        """
        return self._frontmatter_and_error(path)[0]

    def _frontmatter_and_error(self, path: str) -> tuple[dict[str, Any], str | None]:
        """Return a note's indexed frontmatter and why it could not be read.

        A note with a reason has empty frontmatter, but it is not a note
        without properties, so no filter may take it for one (#3257).

        Args:
            path: Relative document path.

        Returns:
            The frontmatter dict, and the reason or ``None``; empty and
            ``None`` when the index does not hold the note.
        """
        row = self._fts.get_note(path)
        if row is None:
            return {}, None
        return (
            self._parse_frontmatter_json(row.get("frontmatter_json"), path),
            row.get("frontmatter_error"),
        )

    @staticmethod
    def _parse_frontmatter_json(raw: Any, path: str) -> dict[str, Any]:
        """Decode a ``frontmatter_json`` cell into a dict.

        Returns ``{}`` when the cell is empty or does not parse.

        Args:
            raw: The ``frontmatter_json`` column value.
            path: Document path, for the warning message only.

        Returns:
            Parsed frontmatter dict, or ``{}``.
        """
        if not raw:
            return {}
        try:
            result: dict[str, Any] = json.loads(raw)
            return result
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning("frontmatter_json_invalid path=%s error=%s", path, exc)
            return {}

    def get_metadata(self, path: str) -> DocumentMeta | None:
        """Return lightweight metadata for *path* without reading the document.

        Reads only the FTS ``documents`` row — no file I/O and no
        ``max_note_read_bytes`` cap — so it is the right call for consumers that
        need a title / folder / frontmatter (e.g. graph node labels) rather than
        the document body.

        Args:
            path: Relative document path.

        Returns:
            A :class:`~markdown_vault_core.types.DocumentMeta`, or ``None`` if the
            document is not indexed.
        """
        row = self._fts.get_note(path)
        if row is None:
            return None
        return DocumentMeta(
            path=row["path"],
            title=row["title"],
            folder=row["folder"],
            frontmatter=self._parse_frontmatter_json(row.get("frontmatter_json"), path),
        )

    def _row_matches_filters(self, path: str, filters: dict[str, str]) -> bool:
        """Return ``True`` if the document at *path* satisfies all *filters*.

        Looks up frontmatter from the FTS index and checks each key/value
        pair.  List-valued frontmatter fields are matched by membership.

        Args:
            path: Relative document path.
            filters: Dict of ``{frontmatter_key: value}`` pairs.

        Returns:
            ``True`` if the document exists and all filter conditions are met.
        """
        note_row = self._fts.get_note(path)
        if note_row is None:
            return False
        fm_raw = note_row.get("frontmatter_json")
        fm: dict[str, Any] = {}
        if fm_raw:
            with contextlib.suppress(json.JSONDecodeError, TypeError):
                fm = json.loads(fm_raw)
        return self._metadata_matches_filters(fm, filters)

    @staticmethod
    def _metadata_matches_filters(
        metadata: dict[str, Any], filters: dict[str, str]
    ) -> bool:
        """Match a frontmatter dict against plain equality filters.

        List-valued fields are matched by membership; scalars by ``str``
        equality. Absent keys never match.

        Args:
            metadata: Parsed frontmatter dict.
            filters: ``{frontmatter_key: value}`` pairs (AND semantics).

        Returns:
            ``True`` when every pair matches.
        """
        for key, value in filters.items():
            fm_val = metadata.get(key)
            if fm_val is None:
                return False
            if isinstance(fm_val, list):
                if str(value) not in [str(v) for v in fm_val]:
                    return False
            else:
                if str(fm_val) != str(value):
                    return False
        return True

    def _split_okf_filters(
        self, filters: Mapping[str, str | None] | None
    ) -> tuple[dict[str, str] | None, dict[str, str | None]]:
        """Split *filters* into plain tag filters and OKF dimensions.

        The OKF dimensions (:data:`~markdown_vault_core.okf.OKF_FILTER_KEYS`:
        ``status`` / ``stale`` / ``trust_tier``) and a null ``type`` get OKF
        semantics only when a detector is wired and read semantics are
        active; otherwise every string value stays a plain filter,
        preserving pre-OKF behavior. A null value is accepted only for
        ``type`` on an active bundle. A ``stale`` value is validated eagerly
        so an invalid spelling fails the whole call instead of silently
        matching nothing.

        Args:
            filters: The caller's ``filters`` mapping, or ``None``.

        Returns:
            ``(plain_filters_or_None, okf_filters)`` — the second dict is
            empty when OKF semantics do not apply.

        Raises:
            InvalidRequestError: If a null filter is unsupported or an active
                ``stale`` value is not a true/false spelling.
        """
        if not filters:
            return None, {}
        active = (
            self._okf is not None
            and any(
                k in OKF_FILTER_KEYS or (k == "type" and v is None)
                for k, v in filters.items()
            )
            and self._okf.state().active
        )
        plain: dict[str, str] = {}
        okf_filters: dict[str, str | None] = {}
        for key, value in filters.items():
            if active and key == "type" and value is None:
                okf_filters[key] = value
            elif value is None:
                raise InvalidRequestError(
                    "null is supported only for type on an active OKF bundle"
                )
            elif active and key in OKF_FILTER_KEYS:
                okf_filters[key] = value
            else:
                plain[key] = value
        if "stale" in okf_filters:
            parse_stale_filter(cast("str", okf_filters["stale"]))
        return (plain or None), okf_filters

    def _path_matches_okf(self, path: str, okf_filters: dict[str, str | None]) -> bool:
        """Evaluate the OKF filter dimensions for one document path.

        Args:
            path: Relative document path.
            okf_filters: OKF-dimension filters (non-empty).

        Returns:
            ``True`` when the document exists and matches; ``False`` when its
            frontmatter could not be read, since the defaults an absent field
            has (``stable``, not stale, untyped) are not known of it.
        """
        note_row = self._fts.get_note(path)
        if note_row is None or note_row.get("frontmatter_error") is not None:
            return False
        metadata = self._parse_frontmatter_json(note_row.get("frontmatter_json"), path)
        return matches_okf_filters(metadata, okf_filters, path=path)

    def _filter_rows_okf(
        self, rows: builtins.list[FTSResult], okf_filters: dict[str, str | None]
    ) -> builtins.list[FTSResult]:
        """Drop FTS chunk rows whose document fails the OKF dimensions.

        Verdicts are memoized per path: chunk rows repeat documents, and
        the evaluation costs one ``get_note`` lookup per distinct path.

        Args:
            rows: Candidate chunk rows.
            okf_filters: OKF-dimension filters; empty passes rows through.

        Returns:
            The surviving rows, order preserved.
        """
        if not okf_filters:
            return rows
        verdicts: dict[str, bool] = {}
        kept: builtins.list[FTSResult] = []
        for row in rows:
            verdict = verdicts.get(row.path)
            if verdict is None:
                verdict = self._path_matches_okf(row.path, okf_filters)
                verdicts[row.path] = verdict
            if verdict:
                kept.append(row)
        return kept

    def _rank_okf(self, rows: builtins.list[_RankT]) -> builtins.list[_RankT]:
        """Apply the OKF ranking downweight (design §5, #965) on active bundles.

        A no-op — the rows are returned unchanged, so ranking stays
        byte-identical — unless an OKF detector is wired and the vault is
        active. When active, ``deprecated`` / stale / reserved-file hits are
        demoted via :func:`~markdown_vault_core.managers._ranking.apply_okf_downweight`.
        The per-path OKF factor is memoised (one ``get_note`` frontmatter
        lookup per distinct path, mirroring :meth:`_filter_rows_okf`).

        Args:
            rows: Candidate rows carrying ``path`` and ``score``.

        Returns:
            The rows, downweighted and re-sorted when active, else unchanged.
        """
        if self._okf is None or not self._okf.state().active:
            return rows
        factors: dict[str, float] = {}

        def factor_for(path: str) -> float:
            cached = factors.get(path)
            if cached is None:
                # A path outside the bundle carries no lifecycle to weigh.
                cached = (
                    okf_downweight_factor(
                        derive_annotation(self._get_frontmatter(path)), path
                    )
                    if is_bundle_member_path(path)
                    else 1.0
                )
                factors[path] = cached
            return cached

        return _apply_okf_downweight(rows, factor_for=factor_for)

    @staticmethod
    def _widen_for_post_filter(
        candidate_limit: int,
        *,
        filters: dict[str, str] | None = None,
        okf_filters: dict[str, str | None] | None = None,
    ) -> int:
        """Widen a candidate pool when a post-filter will thin it.

        Frontmatter and OKF dimensions are evaluated after the pool is
        capped (each needs a per-path lookup, so they cannot ride along in
        the similarity scan), and every candidate they discard is one the
        result list never gets back.  Widening mitigates that; it does not
        remove it.  The folder scope is treated exactly instead — it is
        passed to the store as ``folder`` — so it is deliberately not a
        reason to widen (#1108).

        Args:
            candidate_limit: The mode's normal candidate cap.
            filters: Frontmatter equality filters; empty leaves the cap
                alone.
            okf_filters: OKF-dimension filters; empty leaves the cap alone.

        Returns:
            The (possibly widened) cap.
        """
        if not filters and not okf_filters:
            return candidate_limit
        return max(candidate_limit * 4, 200)

    @staticmethod
    def _retrieve_candidates(
        fetch: Callable[[int], list[_CandidateT]],
        filter_rows: Callable[[list[_CandidateT]], list[_CandidateT]],
        *,
        candidate_limit: int,
        enough: Callable[[list[_CandidateT]], bool] | None,
    ) -> tuple[list[_CandidateT], int]:
        """Expand a ranked pool until enough filtered notes survive or it ends."""
        while True:
            rows = fetch(candidate_limit)
            filtered = filter_rows(rows)
            if enough is None or enough(filtered) or len(rows) < candidate_limit:
                return filtered, candidate_limit
            candidate_limit *= 2

    def _post_filter_semantic_rows(
        self,
        raw: builtins.list[dict[str, Any]],
        *,
        filters: dict[str, str] | None,
        okf_filters: dict[str, str | None] | None = None,
    ) -> builtins.list[dict[str, Any]]:
        """Apply frontmatter and OKF filters to vector-search rows.

        Vector search carries no structured metadata, so these two
        dimensions are checked after the fact: *filters* against
        frontmatter via :meth:`_row_matches_filters` (any frontmatter key —
        not limited to ``indexed_frontmatter_fields``), *okf_filters*
        against the OKF annotations.  Both need a per-path lookup, which is
        why they cannot ride along in the similarity scan the way the
        folder scope does (it is the store's ``folder`` argument), and why callers
        widen the candidate pool for them (see
        :meth:`_widen_for_post_filter`).

        The folder scope is deliberately absent: it is applied inside
        the store's ``search`` / ``similar_to_document`` before the
        candidate cap, so repeating
        it here would be a second place for one rule to live (#1108).

        Args:
            raw: Result dicts from the store's ``search`` /
                ``similar_to_document``.
            filters: Optional ``{frontmatter_key: value}`` equality filters.
            okf_filters: Optional OKF-dimension filters.

        Returns:
            The rows that satisfy every condition, original order preserved.
        """
        okf_filters = okf_filters or {}
        okf_verdicts: dict[str, bool] = {}
        filtered: builtins.list[dict[str, Any]] = []
        for r in raw:
            if filters and not self._row_matches_filters(r["path"], filters):
                continue
            if okf_filters:
                verdict = okf_verdicts.get(r["path"])
                if verdict is None:
                    verdict = self._path_matches_okf(r["path"], okf_filters)
                    okf_verdicts[r["path"]] = verdict
                if not verdict:
                    continue
            filtered.append(r)
        return filtered

    def _effective_attachment_extensions(self) -> frozenset[str]:
        """Return the effective set of allowed attachment extensions.

        Returns:
            Frozenset of lower-case extension strings (without leading dot).
            The special value ``frozenset(["*"])`` means all non-.md files.
        """
        return effective_attachment_extensions(self._attachment_extensions)

    def _is_path_excluded(self, path: str) -> bool:
        """Check whether *path* matches any configured exclude pattern.

        Args:
            path: Relative POSIX path string.

        Returns:
            ``True`` if the path matches any pattern in
            ``self._exclude_patterns``.
        """
        return is_path_excluded(path, self._exclude_patterns)

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def _exact_queries(self) -> RunsExactQueries:
        """Return the index's exact-query capability, or refuse without one.

        Raises:
            ExactQueriesNotSupportedError: The keyword index does not implement
                :class:`~markdown_vault_core.interfaces.RunsExactQueries`.
        """
        from markdown_vault_core.interfaces import RunsExactQueries

        if not isinstance(self._fts, RunsExactQueries):
            raise ExactQueriesNotSupportedError(
                "This vault's keyword index does not support exact queries. "
                "Call search for ranked matches instead."
            )
        return self._fts

    def search_paths(self, request: PathQuery) -> PathSearchResult:
        """Discover indexed paths with bounded optional typo matching.

        Args:
            request: Literal query, population predicates and output cap.

        Returns:
            Metadata matches with separate approximate coverage and truncation.

        Raises:
            ExactQueriesNotSupportedError: The keyword index does not support
                exact queries, which path discovery is built on.
        """
        return search_paths(self._exact_queries(), request)

    def query_documents(self, spec: NoteQuery) -> NoteQueryPage:
        """Return a bounded page of the exhaustive indexed population.

        Args:
            spec: Validated predicates and page presentation.

        Returns:
            Exact total and bounded note items from one read view.

        Raises:
            InvalidRequestError: An equality field is not an indexed exact field,
                or the keyword index does not support exact queries.
        """
        return self._exact_queries().query_documents(spec)

    def count_documents_matching(self, spec: NoteQuery) -> NoteCount:
        """Count the exhaustive indexed population without reading snippets.

        Args:
            spec: Validated indexed predicates.

        Returns:
            Exact number of matching notes.

        Raises:
            InvalidRequestError: An equality field is not an indexed exact field,
                or the keyword index does not support exact queries.
        """
        return self._exact_queries().count_documents_matching(spec)

    def aggregate_documents(
        self, spec: NoteQuery, grouping: NoteGrouping
    ) -> NoteAggregate:
        """Group the exhaustive indexed population into bounded buckets.

        Args:
            spec: Validated indexed predicates.
            grouping: Folder, tag or UTC-month grouping and bucket limit.

        Returns:
            Exact population total and bounded bucket counts.

        Raises:
            InvalidRequestError: A predicate or grouping field is not indexed,
                or the keyword index does not support exact queries.
        """
        return self._exact_queries().aggregate_documents(spec, grouping)

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        mode: Literal["keyword", "semantic", "hybrid"] | None = None,
        filters: Mapping[str, str | None] | None = None,
        folder: str | None = None,
        chunks_per_file: int | None = None,
        snippet_words: int | None = None,
    ) -> list[GroupedResult]:
        """Search the vault.

        Args:
            query: Search string.
            limit: Maximum number of files (not chunks) to return.
            mode: ``"keyword"`` for BM25 FTS5, ``"semantic"`` for cosine
                similarity, or ``"hybrid"`` for Reciprocal Rank Fusion of
                both.
            filters: Dict of ``{frontmatter_key: value}`` pairs (AND
                semantics).  Only works for fields in
                ``indexed_frontmatter_fields`` for keyword search. On an
                active OKF bundle, ``{"type": None}`` selects the indexed
                untyped notes :meth:`okf_stats` counts, never a reserved
                file or a path outside the bundle.
            folder: If provided, restrict results to documents in this
                folder (and its sub-folders).  ``""`` restricts to
                root-level documents; the value is folded through
                :func:`normalize_folder`, so ``"X/"`` and ``"X"`` select
                the same notes on every channel.
            chunks_per_file: Maximum number of sections returned per file.
                ``None`` uses the instance default (``self._chunks_per_file``).
            snippet_words: Width of the FTS5 snippet window in words.
                ``0`` returns full chunk content.  ``None`` uses the instance
                default (``self._snippet_words``).

        Returns:
            List of :class:`~markdown_vault_core.types.GroupedResult` ordered
            by descending file score (max of section scores).

        Raises:
            InvalidRequestError: If a null filter is unsupported or an active
                OKF ``stale`` value is not a true/false spelling.
            EmbeddingsNotConfiguredError: If *mode* is ``"semantic"`` or
                ``"hybrid"`` but no embedding provider is configured (a
                ``ValueError`` subclass).
        """
        eff_cap = (
            chunks_per_file if chunks_per_file is not None else self._chunks_per_file
        )
        eff_snip = snippet_words if snippet_words is not None else self._snippet_words
        folder = normalize_folder(folder)
        plain_filters, okf_filters = self._split_okf_filters(filters)

        mode = self._resolve_mode(mode)

        if mode == "keyword":
            return self._keyword_search(
                query,
                limit=limit,
                filters=plain_filters,
                folder=folder,
                chunks_per_file=eff_cap,
                snippet_words=eff_snip,
                okf_filters=okf_filters,
            )

        if mode == "semantic":
            self._require_vectors()
            if not is_embeddable(query):
                return self._no_embeddable_query(mode)
            return self._semantic_search(
                query,
                limit=limit,
                filters=plain_filters,
                folder=folder,
                chunks_per_file=eff_cap,
                snippet_words=eff_snip,
                okf_filters=okf_filters,
            )

        # hybrid
        self._require_vectors()
        if not is_embeddable(query):
            return self._no_embeddable_query(mode)
        return self._hybrid_search(
            query,
            limit=limit,
            filters=plain_filters,
            folder=folder,
            chunks_per_file=eff_cap,
            snippet_words=eff_snip,
            okf_filters=okf_filters,
        )

    @staticmethod
    def _no_embeddable_query(mode: str) -> builtins.list[GroupedResult]:
        """Return the empty result for a query with nothing to embed.

        An empty or whitespace-only query carries no signal, and every
        OpenAI-compatible provider rejects ``[""]`` with a hard HTTP 400
        (#1111) — the read-side twin of the indexing failure in #1087. The
        guard sits here rather than in the store so the
        hybrid channel, which would otherwise reach the provider through its
        own call site, takes the same path.

        Returning ``[]`` matches the posture of the adjacent ``limit <= 0``
        guard in the store's ``search``.

        Args:
            mode: The requested search mode, for the log line only.

        Returns:
            An empty result list.
        """
        logger.debug("search_blank_query mode=%s", mode)
        return []

    def _adapt_semantic_rows(
        self, rows: builtins.list[dict[str, Any]]
    ) -> builtins.list[_SemanticRow]:
        """Adapt raw vector-store rows to the ranking-pipeline row contract.

        Chunk counts are batch-fetched from FTS so the length downweight can
        normalize multi-chunk documents.  Shared by the semantic and hybrid
        channels and :meth:`get_similar`, so it is also where a row of a note
        the keyword index does not hold is dropped: a tombstoned note keeps
        its vectors until it is fixed, and a keyword-index gap can leave
        rows behind, but neither reaches a result (#1505).

        Args:
            rows: Post-filtered dicts from the store's ``search`` /
                ``similar_to_document``.

        Returns:
            :class:`_SemanticRow` adapter rows, for indexed notes only, in
            the order given.
        """
        chunk_counts = self._fts.get_chunk_counts({r["path"] for r in rows})
        return [
            _SemanticRow(
                path=r["path"],
                title=r.get("title", ""),
                folder=r.get("folder", ""),
                heading=r.get("heading"),
                content=r.get("content", ""),
                score=r.get("score", 0.0),
                chunk_count=chunk_counts[r["path"]],
                start_line=int(r.get("start_line", 0)),
                section_id=0,  # vector store has no sections rowid; see dataclass
            )
            for r in rows
            if r["path"] in chunk_counts
        ]

    def _assemble_grouped_results(
        self,
        groups: Sequence[Sequence[_ChannelRow]],
        *,
        query: str,
        snippet_words: int,
        snippet_map: Mapping[_SnippetKey, str] | None = None,
        search_type: Literal["keyword", "semantic", "hybrid"]
        | Callable[[Sequence[_ChannelRow]], Literal["keyword", "semantic", "hybrid"]],
    ) -> builtins.list[GroupedResult]:
        """Fold file groups into :class:`GroupedResult` objects.

        The shared tail of every search channel: per-section content
        resolution (snippet-map hit → recompute → raw content), file score
        (max of section scores), and frontmatter enrichment.

        Args:
            groups: File groups from :func:`group_by_path`; rows must expose
                ``path`` / ``title`` / ``folder`` / ``heading`` /
                ``content`` / ``score`` / ``section_id``.
            query: The search query (drives snippet recomputation).
            snippet_words: Snippet window width; ``0`` returns raw content.
            snippet_map: Optional snippets from :meth:`_fetch_snippet_map`;
                missing keys fall back to recomputation.
            search_type: Either a fixed channel label or a callable deriving
                the label per group (the hybrid channel's union rule).

        Returns:
            List of :class:`GroupedResult`, one per group, in group order.
        """
        out: builtins.list[GroupedResult] = []
        for group in groups:
            sections: builtins.list[SectionHit] = []
            for r in group:
                key = (r.path, r.section_id)
                if snippet_map and key in snippet_map:
                    content = snippet_map[key]
                elif snippet_words > 0:
                    content = _compute_snippet_for_semantic(
                        r.content, query, snippet_words=snippet_words
                    )
                else:
                    content = r.content
                sections.append(
                    SectionHit(heading=r.heading, content=content, score=r.score)
                )
            head = group[0]
            frontmatter, frontmatter_error = self._frontmatter_and_error(head.path)
            file_type = search_type(group) if callable(search_type) else search_type
            out.append(
                GroupedResult(
                    path=head.path,
                    title=head.title,
                    folder=head.folder,
                    score=max(s.score for s in sections),
                    search_type=file_type,
                    frontmatter=frontmatter,
                    sections=sections,
                    frontmatter_error=frontmatter_error,
                )
            )
        return out

    def _keyword_search(
        self,
        query: str,
        *,
        limit: int,
        filters: dict[str, str] | None,
        folder: str | None,
        chunks_per_file: int,
        snippet_words: int,
        okf_filters: dict[str, str | None] | None = None,
    ) -> list[GroupedResult]:
        okf_filters = okf_filters or {}
        candidate_limit = self._widen_for_post_filter(
            max(limit * (chunks_per_file + 4), 50), okf_filters=okf_filters
        )

        raw, candidate_limit = self._retrieve_candidates(
            lambda cap: self._fts.search(
                query, limit=cap, filters=filters, folder=folder, snippet_words=None
            ),
            lambda rows: self._filter_rows_okf(rows, okf_filters),
            candidate_limit=candidate_limit,
            enough=(lambda rows: len({row.path for row in rows}) >= limit)
            if "type" in okf_filters
            else None,
        )
        downweighted = _apply_length_downweight(
            raw, alpha=self._length_downweight_alpha
        )
        downweighted = _apply_folder_boost(downweighted, weights=self._folder_weights)
        downweighted = self._rank_okf(downweighted)
        groupable: list[_GroupableFTS] = [
            _GroupableFTS(
                path=r.path,
                title=r.title,
                folder=r.folder,
                heading=r.heading,
                content=r.content,
                score=r.score,
                start_line=r.start_line,
                section_id=r.section_id,
            )
            for r in downweighted
        ]
        groups = _group_by_path(
            groupable, chunks_per_file=chunks_per_file, file_limit=limit
        )

        if snippet_words > 0:
            snippets_by_key = self._fetch_snippet_map(
                query,
                groups,
                snippet_words=snippet_words,
                folder=folder,
                filters=filters,
                candidate_limit=candidate_limit,
            )
        else:
            snippets_by_key = {}

        return self._assemble_grouped_results(
            groups,
            query=query,
            snippet_words=snippet_words,
            snippet_map=snippets_by_key,
            search_type="keyword",
        )

    def _fetch_snippet_map(
        self,
        query: str,
        groups: Sequence[Sequence[_ChannelRow]],
        *,
        snippet_words: int,
        folder: str | None,
        filters: dict[str, str] | None,
        candidate_limit: int,
    ) -> dict[_SnippetKey, str]:
        """Re-query FTS with snippet projection, for the sections in *groups*.

        Returns a ``{(path, section_id): snippet}`` map: a note can hold two
        sections of one heading (#2909). A row without a ``section_id``, as
        every vector row is, gets no snippet here.

        Pool is widened to at least the caller's initial ``candidate_limit``
        (so the snippet re-query is never narrower than the ranking query) and
        scoped via the same ``folder`` / ``filters`` so a narrowly-scoped
        initial search doesn't fall back to a global re-query.

        The caller falls back to the survivor's own ``content`` when a key is
        missing from the map (rare FTS rank inversion).

        Args:
            query: The search query string.
            groups: The file groups that survived ranking and capping.
            snippet_words: Width of the FTS5 snippet window.
            folder: Folder restriction forwarded from the original search.
            filters: Frontmatter filters forwarded from the original search.
            candidate_limit: The caller's initial candidate pool size; used as
                a floor so the snippet re-query is at least as wide as the
                ranking query.
        """
        wanted = {(r.path, r.section_id) for g in groups for r in g if r.section_id}
        if not wanted:
            return {}
        candidate_n = max(candidate_limit, len(wanted) * 4, 50)
        rows = self._fts.search(
            query,
            limit=candidate_n,
            folder=folder,
            filters=filters,
            snippet_words=snippet_words,
        )
        return {
            (r.path, r.section_id): r.content
            for r in rows
            if (r.path, r.section_id) in wanted
        }

    def _semantic_search(
        self,
        query: str,
        *,
        limit: int,
        filters: dict[str, str] | None = None,
        folder: str | None = None,
        chunks_per_file: int,
        snippet_words: int,
        okf_filters: dict[str, str | None] | None = None,
    ) -> list[GroupedResult]:
        okf_filters = okf_filters or {}
        candidate_limit = self._widen_for_post_filter(
            max(limit * (chunks_per_file + 4), _SEMANTIC_CANDIDATE_FLOOR),
            filters=filters,
            okf_filters=okf_filters,
        )
        embed = functools.cache(self._query_vector)
        raw, candidate_limit = self._retrieve_candidates(
            lambda cap: self._search_vectors(query, cap, folder, embed=embed),
            lambda rows: self._post_filter_semantic_rows(
                rows, filters=filters, okf_filters=okf_filters
            ),
            candidate_limit=candidate_limit,
            enough=(lambda rows: len({row["path"] for row in rows}) >= limit)
            if "type" in okf_filters
            else None,
        )
        rows = self._adapt_semantic_rows(raw)

        downweighted = _apply_length_downweight(
            rows, alpha=self._length_downweight_alpha
        )
        downweighted = _apply_folder_boost(downweighted, weights=self._folder_weights)
        downweighted = self._rank_okf(downweighted)
        groups = _group_by_path(
            downweighted, chunks_per_file=chunks_per_file, file_limit=limit
        )

        return self._assemble_grouped_results(
            groups,
            query=query,
            snippet_words=snippet_words,
            search_type="semantic",
        )

    def _hybrid_search(
        self,
        query: str,
        *,
        limit: int,
        filters: dict[str, str] | None,
        folder: str | None,
        chunks_per_file: int,
        snippet_words: int,
        okf_filters: dict[str, str | None] | None = None,
    ) -> list[GroupedResult]:
        """RRF merge of keyword and semantic results, then field-collapse."""
        okf_filters = okf_filters or {}
        # The two channels size their candidate pools independently. FTS keeps a
        # floor of 50 (a BM25 query does real work per candidate). The vector
        # channel uses the same full-scan floor as _semantic_search, since it
        # goes through the identical store search and the same recall cap
        # applies: a floor-50 pool drops a document whose best chunk ranks just
        # past 50 from the RRF merge at small limits.
        fts_candidate_limit = self._widen_for_post_filter(
            max(limit * (chunks_per_file + 4), 50), okf_filters=okf_filters
        )
        vec_candidate_limit = self._widen_for_post_filter(
            max(limit * (chunks_per_file + 4), _SEMANTIC_CANDIDATE_FLOOR),
            filters=filters,
            okf_filters=okf_filters,
        )

        fts_raw, fts_candidate_limit = self._retrieve_candidates(
            lambda cap: self._fts.search(
                query, limit=cap, filters=filters, folder=folder, snippet_words=None
            ),
            lambda rows: self._filter_rows_okf(rows, okf_filters),
            candidate_limit=fts_candidate_limit,
            enough=(lambda rows: len({row.path for row in rows}) >= limit)
            if "type" in okf_filters
            else None,
        )
        fts_results: list[FTSResult] = _apply_length_downweight(
            fts_raw, alpha=self._length_downweight_alpha
        )

        embed = functools.cache(self._query_vector)
        vec_raw, vec_candidate_limit = self._retrieve_candidates(
            lambda cap: self._search_vectors(query, cap, folder, embed=embed),
            lambda rows: self._post_filter_semantic_rows(
                rows, filters=filters, okf_filters=okf_filters
            ),
            candidate_limit=vec_candidate_limit,
            enough=(lambda rows: len({row["path"] for row in rows}) >= limit)
            if "type" in okf_filters
            else None,
        )
        vec_rows = _apply_length_downweight(
            self._adapt_semantic_rows(vec_raw),
            alpha=self._length_downweight_alpha,
        )

        rrf_scores: dict[_ChunkKey, float] = {}
        chunk_meta: dict[_ChunkKey, dict[str, Any]] = {}
        keyword_chunks: set[_ChunkText] = set()
        vec_chunks: set[_ChunkText] = set()

        # FTS results are folded before vector results, so chunk_meta's
        # setdefault keeps the keyword channel's section_id (a real sections
        # rowid >= 1) for any chunk present in both channels; a vector-only
        # chunk keeps section_id=0.  Both are correct: the keyword rowid is
        # the authoritative tie-break value, and vector-only ties are
        # measure-zero (distinct embeddings -> distinct cosine scores).
        _rrf_accumulate(
            fts_results,
            rrf_scores=rrf_scores,
            chunk_meta=chunk_meta,
            channel_chunks=keyword_chunks,
        )
        _rrf_accumulate(
            vec_rows,
            rrf_scores=rrf_scores,
            chunk_meta=chunk_meta,
            channel_chunks=vec_chunks,
        )

        sorted_keys = sorted(rrf_scores, key=lambda k: rrf_scores[k], reverse=True)

        groupable_rows: list[_GroupableFTS] = [
            _GroupableFTS(
                path=k[0].path,
                title=chunk_meta[k]["title"],
                folder=chunk_meta[k]["folder"],
                heading=k[0].heading,
                content=k[0].content,
                score=rrf_scores[k],
                start_line=int(chunk_meta[k].get("start_line", 0)),
                section_id=int(chunk_meta[k].get("section_id", 0)),
            )
            for k in sorted_keys
        ]
        # Post-RRF multiplicative boost: RRF scores are always positive, so
        # the folder weight scales them directly before file grouping.
        groupable_rows = _apply_folder_boost(
            groupable_rows, weights=self._folder_weights
        )
        groupable_rows = self._rank_okf(groupable_rows)
        groups = _group_by_path(
            groupable_rows, chunks_per_file=chunks_per_file, file_limit=limit
        )

        snippet_map: dict[_SnippetKey, str] = {}
        if snippet_words > 0:
            snippet_map = self._fetch_snippet_map(
                query,
                groups,
                snippet_words=snippet_words,
                folder=folder,
                filters=filters,
                candidate_limit=fts_candidate_limit,
            )

        def _group_search_type(
            group: Sequence[_ChannelRow],
        ) -> Literal["keyword", "semantic", "hybrid"]:
            # File-level search_type: union over the group's sections.
            # "hybrid" if the group spans both channels — covers both
            # (a) any single section appeared in both channels and
            # (b) some sections keyword-only, others semantic-only.  Set
            # theory makes (a) a subset of (in_keyword AND in_vec), so the
            # single conjunction below catches both cases.  Otherwise the
            # group is single-channel.
            group_chunks = {_chunk_text(r) for r in group}
            in_keyword = bool(group_chunks & keyword_chunks)
            in_vec = bool(group_chunks & vec_chunks)
            if in_keyword and in_vec:
                return "hybrid"
            if in_keyword:
                return "keyword"
            return "semantic"

        return self._assemble_grouped_results(
            groups,
            query=query,
            snippet_words=snippet_words,
            snippet_map=snippet_map,
            search_type=_group_search_type,
        )

    # ------------------------------------------------------------------
    # List / enumerate
    # ------------------------------------------------------------------

    def list(
        self,
        *,
        folder: str | None = None,
        pattern: str | None = None,
        include_attachments: bool = False,
        filters: Mapping[str, str | None] | None = None,
    ) -> list[NoteInfo | AttachmentInfo]:
        """List the notes (and optionally attachments) the vault serves.

        What exists comes from the content store, never from the index
        (#1442): a note the index holds no row for is listed with a
        :attr:`~markdown_vault_core.types.ListedNote.state` saying why search
        cannot return it, and an index row whose file is gone is not listed.
        The exclude patterns narrow the listing as retrieval policy; a note
        missing a required field is listed as ``not_admitted``. When the store's walk
        was incomplete, a note the index holds that the walk did not reach
        is listed as ``unavailable``, never left out as if it were gone.

        Args:
            folder: If provided, only return documents in this folder (and
                sub-folders).  ``""`` restricts to root-level documents;
                the value is folded through :func:`normalize_folder`.
            pattern: Unix glob matched against the relative path using
                :func:`fnmatch.fnmatch`.  Example: ``"Journal/*.md"``.
            include_attachments: When ``True``, also return the attachments
                the store lists.  Each
                :class:`~markdown_vault_core.types.AttachmentInfo` entry
                includes ``kind="attachment"`` and ``mime_type``.
            filters: Optional ``{frontmatter_key: value}`` equality filters
                (AND semantics), evaluated against each note's frontmatter
                (any key, list membership for list values). On
                an active OKF bundle the dimensions ``status`` (absent
                means ``stable``), ``stale`` (``true``/``false``), and
                ``trust_tier`` carry OKF semantics; ``{"type": None}``
                selects the untyped notes :meth:`okf_stats` counts, never a
                reserved file or a path outside the bundle. A note whose
                frontmatter could not be read (``malformed``,
                ``unreadable``) matches no filter, and neither does an
                attachment.

        Returns:
            :class:`~markdown_vault_core.types.ListedNote` objects in path
            order, then (optionally)
            :class:`~markdown_vault_core.types.AttachmentInfo` objects in
            path order.

        Raises:
            InvalidRequestError: If a null filter is unsupported or an active
                OKF ``stale`` value is not a true/false spelling.
        """
        folder = normalize_folder(folder)
        plain_filters, okf_filters = self._split_okf_filters(filters)
        # The store walks only the folder's subtree; "" (the top level) keeps
        # the whole walk, filtered below.
        listing = self._content.list_content(folder=folder or None)
        entries = [
            entry
            for entry in listing.entries
            if self._is_listed(entry.path, folder, pattern)
        ]
        notes = self._listed_notes(entries, folder, pattern, listing.complete)
        if filters:
            notes = [
                note
                for note in notes
                if self._note_matches(note, plain_filters, okf_filters)
            ]
        listed: list[NoteInfo | AttachmentInfo] = list(notes)
        if not include_attachments or filters:
            # Attachments carry no frontmatter: any filter excludes them.
            return listed
        for entry in entries:
            if entry.kind == "attachment":
                attachment = _attachment_info(entry)
                if attachment is not None:
                    listed.append(attachment)
        return listed

    def list_indexed(self, *, folder: str | None = None) -> builtins.list[NoteInfo]:
        """List the notes the keyword index holds, in path order.

        This is the index's population, which the server's own upkeep that is
        defined over the index reads; a client listing goes through
        :meth:`list` instead.

        Args:
            folder: A folder already folded through :func:`normalize_folder`,
                or ``None`` for the whole vault.

        Returns:
            One :class:`~markdown_vault_core.types.NoteInfo` per live row.
        """
        return [
            fts_row_to_note_info(row) for row in self._fts.list_notes(folder=folder)
        ]

    def list_served_notes(
        self, *, folder: str | None = None
    ) -> builtins.list[ListedNote] | None:
        """List the notes the content store serves under *folder*, from one walk.

        The population generated navigation is built from (#1442): what the
        store serves, not what search admits, so the exclude patterns narrow
        nothing here, and a note missing a required field is listed, as
        :meth:`list` lists it. The index supplies a note's metadata where
        it holds a live row; any other note is read as :meth:`list` reads it.

        Args:
            folder: A folder already folded through :func:`normalize_folder`;
                ``None`` or ``""`` for the whole vault. The listing covers the
                folder's whole subtree.

        Returns:
            The notes in path order, or ``None`` when the store's walk was
            incomplete: part of the subtree is unavailable, never empty. A
            vault whose walk found nothing while the index holds nothing
            either is empty, and gives an empty list.
        """
        entries = self.list_served_content(folder=folder)
        if entries is None:
            return None
        return self._listed_notes([*entries], folder or None, None, complete=True)

    def list_served_content(
        self, *, folder: str | None = None
    ) -> tuple[ContentEntry, ...] | None:
        """List what the content store serves under *folder*, from one walk.

        The notes and attachments as the store listed them, before any
        retrieval policy: the exclude patterns narrow nothing, and an entry
        whose facts the store could not read is kept (#1442).

        Args:
            folder: A folder already folded through :func:`normalize_folder`;
                ``None`` or ``""`` for the whole vault. The listing covers the
                folder's whole subtree.

        Returns:
            The entries in path order, or ``None`` when the store's walk was
            incomplete: part of the subtree is unavailable, never empty. A
            vault whose walk found nothing while the index holds nothing
            either is empty, and gives no entries.
        """
        listing = self._content.list_content(folder=folder or None)
        if listing.complete:
            return listing.entries
        # An empty vault reads as an incomplete walk (#1791); with nothing
        # listed and nothing indexed there is nothing a consumer could lose.
        if folder or listing.entries or self._fts.has_documents():
            return None
        return ()

    def list_unindexed_notes(self) -> tuple[builtins.list[ListedNote], bool]:
        """List the served notes the index holds no live row for, from one walk.

        For a lookup that answers from the index's rows and reads only what
        the index left out (#1442): an index-excluded note, one not indexed
        yet, a malformed or unreadable one, or one missing a required field.
        Each note is read as :meth:`list` reads it.

        Returns:
            The notes in path order, and whether the store's walk was
            complete: when it was not, notes in the folders it could not
            read are missing. A walk that found nothing while the index holds
            nothing either is an empty vault, and complete.
        """
        from markdown_vault_core.interfaces import ListsNoteStates

        listing = self._content.list_content()
        # The live paths alone: a note's state needs no tombstone (#2645).
        rows = (
            self._fts.list_note_states()
            if isinstance(self._fts, ListsNoteStates)
            else self._fts.list_notes()
        )
        live = frozenset(row["path"] for row in rows)
        notes = [
            self._unindexed_note(entry)
            for entry in listing.entries
            if entry.kind == "note" and entry.path not in live
        ]
        # An empty vault reads as an incomplete walk (#1791); with nothing
        # listed and nothing indexed, nothing can be missing.
        empty = not listing.entries and not self._fts.has_documents()
        return notes, listing.complete or empty

    def _is_listed(self, path: str, folder: str | None, pattern: str | None) -> bool:
        """Whether *path* falls in the listing's scope and is not excluded."""
        if self._is_path_excluded(path):
            return False
        if pattern and not fnmatch.fnmatch(path, pattern):
            return False
        return folder is None or folder_matches(_parent_folder(path), folder)

    def _listed_notes(
        self,
        entries: builtins.list[ContentEntry],
        folder: str | None,
        pattern: str | None,
        complete: bool,
    ) -> builtins.list[ListedNote]:
        """The notes among *entries*, with the index's metadata where it has a row.

        Args:
            entries: The store's entries in scope, in path order.
            folder: The normalized folder scope, for the index's rows.
            pattern: The path glob, for the rows an incomplete walk missed.
            complete: Whether the store's walk read every folder.

        Returns:
            The listed notes in path order.
        """
        rows = {row["path"]: row for row in self._fts.list_notes(folder=folder)}
        notes: builtins.list[ListedNote] = []
        for entry in entries:
            if entry.kind != "note":
                continue
            row = rows.pop(entry.path, None)
            if row is None:
                notes.append(self._unindexed_note(entry))
            elif row.get("frontmatter_error") is None:
                notes.append(_listed(row, "searchable"))
            else:
                notes.append(_listed(row, "malformed"))
        if complete:
            return notes
        # The walk missed part of the store: what the index last saw there is
        # unavailable, not absent (storage north star, #1442).
        notes.extend(
            _listed(row, "unavailable")
            for path, row in rows.items()
            if self._content.serves(path) and self._is_listed(path, folder, pattern)
        )
        notes.sort(key=lambda note: note.path)
        return notes

    def _unindexed_note(self, entry: ContentEntry) -> ListedNote:
        """A listed note the index holds no row for.

        Its frontmatter, and its title as the index would resolve it, come
        from the store's bounded read, parsed once as the inventory reads it
        (:func:`~markdown_vault_core.inventory.read_frontmatter`); a note the
        store could not read is titled by its file stem. A block that does not
        parse is text without properties, as the index takes it (#3225), so
        the note is not indexed yet or lacks the required fields. A note whose
        frontmatter lacks a required field is ``not_admitted``: an ordinary
        member the index does not admit (account holder, #1610, 30 November
        2026), judged from the note as it is now, whether the index recorded
        the skip or has not read it yet.
        """
        head = self._content.read_head(entry.path, HEAD_READ_CHARS + 1)
        read = read_frontmatter(head)
        body = read.body if read.state == "ok" else head or ""
        state: NoteState = "unreadable" if read.state == "unreadable" else "not_indexed"
        frontmatter = dict(read.metadata)
        if state == "not_indexed" and any(
            field not in frontmatter for field in self._required_frontmatter
        ):
            state = "not_admitted"
        return ListedNote(
            path=entry.path,
            # Titled as the index would title it, from what the bounded read
            # holds, so a note keeps its title once it is indexed.
            title=(
                PurePosixPath(entry.path).stem
                if state == "unreadable"
                else _resolve_title(
                    frontmatter, body, Path(entry.path), self._title_field
                )
            ),
            folder=_parent_folder(entry.path),
            frontmatter=frontmatter,
            modified_at=entry.modified_at or 0.0,
            state=state,
        )

    def _is_frontmatter_unread(self, note: ListedNote) -> bool:
        """Whether *note* lists as without properties because none could be read."""
        if note.state in ("malformed", "unreadable"):
            return True
        if note.state == "unavailable":
            return self._frontmatter_and_error(note.path)[1] is not None
        if note.state == "searchable" or note.frontmatter:
            return False
        # Not in the index, so only the note itself can say.
        head = self._content.read_head(note.path, HEAD_READ_CHARS + 1)
        return read_frontmatter(head).state != "ok"

    def _note_matches(
        self,
        note: ListedNote,
        plain_filters: dict[str, str] | None,
        okf_filters: dict[str, str | None],
    ) -> bool:
        """Whether *note* matches every filter; unread frontmatter matches none."""
        if plain_filters and not self._metadata_matches_filters(
            note.frontmatter, plain_filters
        ):
            return False
        if okf_filters and not matches_okf_filters(
            note.frontmatter, okf_filters, path=note.path
        ):
            return False
        # Last, because it may read the note a second time.
        return not self._is_frontmatter_unread(note)

    def list_folders(self) -> builtins.list[str]:
        """Return all distinct folder values across the indexed vault.

        Returns:
            Sorted list of folder strings (``""`` for the vault root).
        """
        return self._fts.list_folders()

    def list_tags(self, field: str = "tags") -> builtins.list[str]:
        """Return all distinct values indexed for a given frontmatter field.

        Args:
            field: Frontmatter key to query (default: ``"tags"``).

        Returns:
            Sorted list of distinct value strings.

        Raises:
            InvalidRequestError: If *field* is not in
                ``indexed_frontmatter_fields``: the index holds no values for
                it, so an empty list would claim the vault has none (#1599).
        """
        if field not in self._indexed_frontmatter_fields:
            if not self._indexed_frontmatter_fields:
                raise InvalidRequestError(
                    f"Field {field!r} is not indexed: this vault indexes no "
                    "frontmatter fields. Use list_documents with filters, or "
                    "read notes' frontmatter, instead."
                )
            indexed = ", ".join(repr(f) for f in self._indexed_frontmatter_fields)
            raise InvalidRequestError(
                f"Field {field!r} is not indexed, so its values cannot be "
                f"listed. Pass one of the indexed fields as field: {indexed}."
            )
        return self._fts.list_field_values(field)

    def stats(self) -> VaultStats:
        """Return vault-wide statistics.

        Returns:
            :class:`~markdown_vault_core.types.VaultStats` snapshot.
        """
        rows = self._fts.list_notes()
        doc_count = len(rows)

        # Chunk count via the public FTSIndex method.
        chunk_count = self._fts.count_chunks()

        folders = self._fts.list_folders()
        folder_count = len(folders)

        semantic_available = self._embedding_provider is not None

        exts = self._effective_attachment_extensions()
        attachment_extensions = ["*"] if "*" in exts else sorted(exts)

        return VaultStats(
            document_count=doc_count,
            chunk_count=chunk_count,
            folder_count=folder_count,
            semantic_search_available=semantic_available,
            indexed_frontmatter_fields=list(self._indexed_frontmatter_fields),
            attachment_extensions=attachment_extensions,
            link_count=self._fts.count_links(),
            broken_link_count=self._fts.count_broken_links(),
            orphan_count=self._fts.count_orphans(),
        )

    def okf_stats(self) -> dict[str, Any] | None:
        """Return the OKF section of the vault statistics, if active.

        Iterates the same ``documents`` rows :meth:`stats` already counts
        and aggregates the OKF read annotations: a ``type`` histogram (plus
        an untyped count), lifecycle-``status`` and trust-tier breakdowns,
        and the stale-note count. These counts cover indexed notes; the OKF
        audit also examines retrieval-excluded bundle members. Reserved bundle
        files (``index.md`` / ``log.md``) are excluded from every histogram
        and reported on their own as ``reserved_count``. A note whose
        frontmatter could not be read is in none of them: the audit reports
        it (#3257).

        Returns:
            The aggregate dict, or ``None`` when no OKF detector is wired
            or OKF read semantics are not active; ``stats`` then carries
            only the capability report (#1432).
        """
        if self._okf is None:
            return None
        state = self._okf.state()
        if not state.active:
            return None
        types: dict[str, int] = {}
        status: dict[str, int] = {}
        trust: dict[str, int] = {}
        untyped = 0
        stale = 0
        reserved = 0
        for row in self._fts.list_notes():
            if not is_bundle_member_path(row["path"]):
                # Not part of the bundle (OKF 0.3 §3.2 rule 4, #2451).
                continue
            if is_okf_reserved_file(row["path"]):
                reserved += 1
                continue
            if row.get("frontmatter_error") is not None:
                continue
            metadata = self._parse_frontmatter_json(
                row.get("frontmatter_json"), row["path"]
            )
            annotation = derive_annotation(metadata)
            note_type = annotation.get("type")
            if note_type is None:
                untyped += 1
            else:
                types[note_type] = types.get(note_type, 0) + 1
            note_status = annotation["status"]
            status[note_status] = status.get(note_status, 0) + 1
            tier = annotation["trust_tier"]
            trust[tier] = trust.get(tier, 0) + 1
            if annotation["stale"]:
                stale += 1
        return {
            "mode": state.mode,
            "declared_version": state.declared_version,
            "types": dict(sorted(types.items())),
            "untyped_count": untyped,
            "status": dict(sorted(status.items())),
            "trust": dict(sorted(trust.items())),
            "stale_count": stale,
            "reserved_count": reserved,
        }

    # ------------------------------------------------------------------
    # Recent / similar / context
    # ------------------------------------------------------------------

    def get_recent(
        self, *, limit: int = 20, folder: str | None = None
    ) -> builtins.list[NoteInfo]:
        """Return the most recently modified documents.

        Args:
            limit: Maximum number of documents to return.
            folder: If provided, restrict to documents in this folder
                (exact match or sub-folder prefix).  ``""`` restricts to
                root-level documents; the value is folded through
                :func:`normalize_folder`.

        Returns:
            List of :class:`~markdown_vault_core.types.NoteInfo` objects
            ordered by modification time (most recent first).
        """
        rows = self._fts.get_recent(limit=limit, folder=normalize_folder(folder))
        return [fts_row_to_note_info(row) for row in rows]

    def get_similar(
        self,
        path: str,
        *,
        limit: int = 10,
        chunks_per_file: int | None = None,
        folder: str | None = None,
        filters: dict[str, str] | None = None,
    ) -> builtins.list[GroupedResult]:
        """Return the most semantically similar documents (field-collapsed).

        Uses the stored embedding vectors for ``path`` (averaged across
        chunks) to compute cosine similarity, then collapses chunks of the
        same target document into a single :class:`GroupedResult`.

        Args:
            path: Relative path of the reference document.
            limit: Maximum number of *files* to return.
            chunks_per_file: Maximum sections returned per result file.
                ``None`` uses the instance default.
            folder: If provided, restrict results to documents in this
                folder (exact match or sub-folder prefix).  ``""``
                restricts to root-level documents; the value is folded
                through :func:`normalize_folder`.
            filters: Optional ``{frontmatter_key: value}`` equality filters,
                ANDed. Applied post-hoc against each candidate's full
                frontmatter (any key — not limited to
                ``indexed_frontmatter_fields``); list-valued fields match by
                membership.

        Returns:
            List of :class:`~markdown_vault_core.types.GroupedResult` ordered
            by descending file score (max of section scores).  Empty list
            when the document has no stored vectors yet.

        Raises:
            DocumentNotFoundError: If no document exists at the given path.
            EmbeddingsNotConfiguredError: If the vault has no embeddings: an
                opt-in feature left off, which the caller works around (#1599).
            InvalidRequestError: If ``chunks_per_file`` < 1.
        """
        self._validate_path(path)
        if self._fts.get_note(path) is None:
            raise DocumentNotFoundError.note(path)
        folder = normalize_folder(folder)

        if not self._vectors_available():
            raise EmbeddingsNotConfiguredError(
                "Finding similar notes needs embeddings, which this server does "
                "not have. Use get_backlinks and get_outlinks, or search with "
                "mode='keyword' for the note's key terms."
            )

        eff_cpf = (
            chunks_per_file if chunks_per_file is not None else self._chunks_per_file
        )
        filters, okf_filters = self._split_okf_filters(filters)
        candidate_limit = self._widen_for_post_filter(
            max(limit * (eff_cpf + 4), 50),
            filters=filters,
            okf_filters=okf_filters,
        )
        if folder is not None:
            # The scope itself is exact now — the store applies ``folder`` inside
            # the similarity scan — but the pool still has to be wide enough
            # that one long document *inside* the folder cannot fill it and
            # collapse the grouped result to a single file: grouping keeps
            # only ``eff_cpf`` chunks per path, so a pool of one path's chunks
            # yields one result. This widening has always been here; it just
            # answers a different question than the post-filter one above.
            candidate_limit = max(candidate_limit * 4, 200)
        raw_results = self._vector_rows(
            lambda store: (
                store.similar_to_document(path, limit=candidate_limit, folder=folder)
                if store.count
                else []
            ),
        )
        if not raw_results:
            return []
        raw_results = self._post_filter_semantic_rows(
            raw_results, filters=filters, okf_filters=okf_filters
        )

        rows = self._adapt_semantic_rows(raw_results)
        # Skip downweight: grouping already dedupes multi-chunk docs; see #472.
        downweighted = _apply_length_downweight(rows, alpha=0.0)
        groups = _group_by_path(downweighted, chunks_per_file=eff_cpf, file_limit=limit)

        # snippet_words=0: similarity results return full section content.
        return self._assemble_grouped_results(
            groups, query="", snippet_words=0, search_type="semantic"
        )

    def _context_backlinks(
        self, path: str, link_limit: int
    ) -> builtins.list[BacklinkInfo]:
        """Collect backlinks for :meth:`get_context` (best effort).

        Uses the :class:`LinkManager` when wired (the production path —
        ``vault.py`` always injects one), else falls back to raw FTS rows.
        Failures are logged and yield an empty list rather than failing the
        whole dossier.
        """
        if self._link_manager is not None:
            try:
                return self._link_manager.get_backlinks(path, limit=link_limit)
            except (ValueError, sqlite3.OperationalError) as exc:
                logger.warning(
                    "get_context_backlinks_failed path=%s error=%s", path, exc
                )
            return []
        try:
            backlinks = self._fts.get_backlinks(path, limit=link_limit)
            return [
                BacklinkInfo(
                    source_path=r["source_path"],
                    source_title=r["source_title"],
                    link_text=r["link_text"],
                    link_type=r["link_type"],
                    fragment=r["fragment"],
                    raw_target=r["raw_target"],
                )
                for r in backlinks
            ]
        except sqlite3.OperationalError as exc:
            logger.warning(
                "get_context_backlinks_failed path=%s error=%s",
                path,
                exc,
            )
        return []

    def _context_outlinks(
        self, path: str, link_limit: int
    ) -> builtins.list[OutlinkInfo]:
        """Collect outlinks for :meth:`get_context` (best effort).

        Mirror of :meth:`_context_backlinks` for the outgoing direction.
        """
        if self._link_manager is not None:
            try:
                return self._link_manager.get_outlinks(path, limit=link_limit)
            except (ValueError, sqlite3.OperationalError) as exc:
                logger.warning(
                    "get_context_outlinks_failed path=%s error=%s", path, exc
                )
            return []
        try:
            outlinks = self._fts.get_outlinks(path, limit=link_limit)
            return [
                OutlinkInfo(
                    target_path=r["target_path"],
                    link_text=r["link_text"],
                    link_type=r["link_type"],
                    fragment=r["fragment"],
                    exists=bool(r["target_exists"]),
                    raw_target=r["raw_target"],
                )
                for r in outlinks
            ]
        except sqlite3.OperationalError as exc:
            logger.warning(
                "get_context_outlinks_failed path=%s error=%s",
                path,
                exc,
            )
        return []

    def get_context(
        self,
        path: str,
        *,
        similar_limit: int = 5,
        link_limit: int = 10,
    ) -> NoteContext:
        """Return a consolidated context dossier for a document.

        Combines backlinks, outlinks, similar notes, folder peers, and
        indexed frontmatter tags into a single response, saving the caller
        multiple round trips.

        Args:
            path: Relative path of the document (e.g.
                ``"notes/topic.md"``).
            similar_limit: Maximum number of similar notes to include.
            link_limit: Maximum number of backlinks and outlinks to include.

        Returns:
            A :class:`~markdown_vault_core.types.NoteContext` object.

        Raises:
            DocumentNotFoundError: If no document exists at the given path.
        """
        self._validate_path(path)
        row = self._fts.get_note(path)
        if row is None:
            raise DocumentNotFoundError.note(path)

        frontmatter = self._get_frontmatter(path)

        backlink_objs = self._context_backlinks(path, link_limit)
        outlink_objs = self._context_outlinks(path, link_limit)

        # Similar notes — field-collapsed via shared get_similar core so the
        # dossier never re-applies the cap on top of the cap (#469).  Use
        # chunks_per_file=1 to keep dossiers compact: one best section per
        # file gives the LLM enough to decide drill-worthiness.
        similar_grouped: list[GroupedResult] = []
        if similar_limit > 0 and self._embedding_provider is not None:
            try:
                similar_grouped = self.get_similar(
                    path, limit=similar_limit, chunks_per_file=1
                )
            except (ValueError, StoreOpenError) as exc:
                # The outer guard + get_similar's own not-configured check mean
                # this only fires on a genuine internal failure (e.g. a store
                # this process may not rebuild, #1778) — surface it at
                # WARNING instead of silently reducing the dossier to similar=[]
                # (#804). Not broadened to Exception: unexpected types propagate.
                logger.warning("get_context_similar_failed path=%s error=%s", path, exc)

        # Folder peers — other notes in the same folder, capped.
        folder = row["folder"]
        folder_rows = self._fts.list_notes(folder=folder)
        folder_notes = [r["path"] for r in folder_rows if r["path"] != path][
            :_CONTEXT_FOLDER_PEERS_LIMIT
        ]

        # Tags — indexed frontmatter fields present on this document.
        tags: dict[str, list[str]] = {}
        for field in self._indexed_frontmatter_fields:
            value = frontmatter.get(field)
            if value is None:
                continue
            if isinstance(value, list):
                tags[field] = [str(v) for v in value]
            else:
                tags[field] = [str(value)]

        return NoteContext(
            path=path,
            title=row["title"],
            folder=folder,
            frontmatter=frontmatter,
            modified_at=row["modified_at"],
            backlinks=backlink_objs,
            outlinks=outlink_objs,
            similar=similar_grouped,
            folder_notes=folder_notes,
            tags=tags,
            frontmatter_error=row.get("frontmatter_error"),
        )


def _listed(row: dict[str, Any], state: NoteState) -> ListedNote:
    """The listing row for a note the index holds a row for."""
    return ListedNote(**vars(fts_row_to_note_info(row)), state=state)


def _parent_folder(path: str) -> str:
    """The folder of vault-relative *path*, ``""`` at the vault root."""
    parent = PurePosixPath(path).parent.as_posix()
    return "" if parent == "." else parent


def _attachment_info(entry: ContentEntry) -> AttachmentInfo | None:
    """The listing row for an attachment the store listed.

    An attachment whose facts the store could not read is left out of the
    listing, and said so, rather than failing the listing whole (#1625).
    """
    if entry.size is None or entry.modified_at is None:
        logger.warning("attachment_skipped path=%s reason=stat_error", entry.path)
        return None
    mime_type, _ = mimetypes.guess_type(entry.path)
    return AttachmentInfo(
        path=entry.path,
        folder=_parent_folder(entry.path),
        mime_type=mime_type,
        size_bytes=entry.size,
        modified_at=entry.modified_at,
    )
