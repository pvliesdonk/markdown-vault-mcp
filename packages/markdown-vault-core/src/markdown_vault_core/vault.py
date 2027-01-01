"""Thin facade tying all markdown-vault-core modules together.

:class:`Vault` is the primary public API for the library.  MCP tools,
LangChain wrappers, and CLI commands all go through this class.
"""

from __future__ import annotations

import contextlib
import functools
import logging
import os
import subprocess
import threading
from typing import TYPE_CHECKING, Any

# Importing the backend module registers it; the vault then opens the index
# through the registry, as every store will (#1766).
import markdown_vault_core.stores.numpy_sidecar  # registers the numpy backend
import markdown_vault_core.stores.sqlite_keyword
import markdown_vault_core.stores.sqlite_vectors  # noqa: F401
from markdown_vault_core._okf_capabilities import OkfCapabilityGrants, capability_report
from markdown_vault_core._path_policy import PathPolicy, closed_patterns
from markdown_vault_core._templates import list_templates
from markdown_vault_core.conventions import ConventionsResolver
from markdown_vault_core.embed_text import EmbedTextBuilder
from markdown_vault_core.exceptions import ConfigurationError, NoHistoryError
from markdown_vault_core.facets import (
    GraphFacet,
    IndexFacet,
    ReaderFacet,
    SummarizeFacet,
    WriterFacet,
)
from markdown_vault_core.git import SyncHealthReporter, SyncTimeReporter
from markdown_vault_core.indexing import IndexWriteCoordinator
from markdown_vault_core.indexing.head_reconciler import IndexHeadReconciler
from markdown_vault_core.managers._vector_slot import VectorStoreSlot
from markdown_vault_core.okf import (
    OkfAuditReport,
    OkfDetector,
    OkfState,
    ReservedFrontmatterPolicy,
    audit_bundle,
)
from markdown_vault_core.scanner import (
    ChunkStrategy,
    HeadingChunker,
    WholeDocumentChunker,
)
from markdown_vault_core.source_probe import FileContentEnumerator
from markdown_vault_core.stores.registry import get_backend
from markdown_vault_core.tracker import ChangeTracker
from markdown_vault_core.types import ContentListing
from markdown_vault_core.utils.fs import ClosedPattern

# _DEFAULT_STATE_* are re-exported here for backwards compatibility (the
# state-path default historically lived in this module). They now name only
# the pre-#1693 location that _adopt_legacy_state_file reads from.
from markdown_vault_core.vault_settings import (
    _DEFAULT_STATE_FILENAME as _DEFAULT_STATE_FILENAME,
)
from markdown_vault_core.vault_settings import (
    _DEFAULT_STATE_SUBDIR as _DEFAULT_STATE_SUBDIR,
)
from markdown_vault_core.vault_settings import (
    VaultSettings as VaultSettings,  # re-export: settings-first construction (#1158)
)
from markdown_vault_core.write_callback import WriteCallbackDispatcher

if TYPE_CHECKING:
    from collections.abc import Iterator
    from concurrent.futures import Future
    from datetime import datetime
    from pathlib import Path

    from markdown_vault_core._required_fields import RequiredFieldsGuard
    from markdown_vault_core.conventions import ConventionEntry
    from markdown_vault_core.git import (
        PullResult,
        PushResult,
        SyncHealth,
        VersionedStore,
    )
    from markdown_vault_core.git.submodules import SubmoduleGuard
    from markdown_vault_core.indexing.head_reconciler import ReconcileOutcome
    from markdown_vault_core.interfaces import EmbeddingStore, VectorBackend
    from markdown_vault_core.providers import EmbeddingProvider
    from markdown_vault_core.summarizer import Summarizer
    from markdown_vault_core.types import (
        WriteCallback,
    )

logger = logging.getLogger(__name__)

# How long close() waits for the index writer to drain (#1896).
_WRITER_DRAIN_TIMEOUT_S = 30.0


def _adopt_legacy_state_file(source_dir: Path, state_path: Path | None) -> None:
    """Seed the state file from its pre-#1693 copy in the vault, once.

    Without this, the first reindex after an upgrade finds no state, treats
    every note as added and re-embeds it. The legacy file is only read: it is
    the vault owner's to delete, and is reported as safe to delete.

    Args:
        source_dir: The vault root.
        state_path: The state file this vault now uses, or ``None`` (memory).
    """
    from markdown_vault_core.utils.fs import is_regular_file, path_exists

    legacy = source_dir / _DEFAULT_STATE_SUBDIR / _DEFAULT_STATE_FILENAME
    try:
        if not is_regular_file(legacy):
            return
        if state_path is not None and path_exists(state_path):
            # An explicit STATE_PATH may name the legacy file another way.
            if state_path.samefile(legacy):
                return
        elif state_path is not None:
            _copy_into_place(legacy, state_path)
            logger.info("legacy_state_file_copied from=%s to=%s", legacy, state_path)
    except OSError as exc:
        # Best effort: without the copy the next reindex re-parses every note.
        logger.warning("legacy_state_file_copy_failed path=%s error=%s", legacy, exc)
        return
    logger.info("legacy_state_file_unused path=%s detail=safe_to_delete", legacy)


def _copy_into_place(source: Path, dest: Path) -> None:
    """Copy *source* to *dest* through a temp file, so *dest* is never partial.

    Args:
        source: The file to copy.
        dest: Where it lands; its directory is created when missing.

    Raises:
        OSError: If the copy or the rename fails; the temp file is removed.
    """
    import shutil
    import tempfile
    from pathlib import Path

    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, suffix=".tmp")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        shutil.copyfile(source, tmp)
        tmp.replace(dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _resolve_chunk_strategy(strategy: str | ChunkStrategy) -> ChunkStrategy:
    """Return a concrete ChunkStrategy from a string name or pass-through.

    Args:
        strategy: Either ``"heading"``, ``"whole"``, or a :class:`ChunkStrategy`
            instance.

    Returns:
        A concrete :class:`ChunkStrategy` instance.

    Raises:
        ValueError: If *strategy* is an unrecognised string name.
    """
    if isinstance(strategy, str):
        if strategy == "heading":
            return HeadingChunker()
        if strategy == "whole":
            return WholeDocumentChunker()
        raise ValueError(
            f"Unknown chunk_strategy {strategy!r}. "
            "Valid string values: 'heading', 'whole'."
        )
    return strategy


def _configured_vector_backend(settings: VaultSettings) -> Any:
    """Construct the vector backend *settings* name, in its search mode (#1377).

    Raises:
        ConfigurationError: If the store names no registered backend, or the
            search mode or workspace is one the store cannot serve.
    """
    if settings.embedding_store == "postgres":
        return _postgres_backend(settings)
    search = settings.effective_embedding_search()
    try:
        factory = get_backend("vector", settings.embedding_store)
    except LookupError as exc:
        raise ConfigurationError(str(exc)) from exc
    if settings.embedding_store != "sqlite":
        if search != "resident":
            raise ConfigurationError(
                f"embedding_search={search!r} needs "
                f"embedding_store='sqlite' (EMBEDDING_STORE=sqlite); the "
                f"{settings.embedding_store!r} store is resident only."
            )
        return factory()
    try:
        return factory(
            search=search,
            workspace_bytes=settings.embedding_search_workspace_bytes,
        )
    except ValueError as exc:
        raise ConfigurationError(f"Vector search settings refused: {exc}") from exc


def _postgres_backend(settings: VaultSettings) -> Any:
    """Build the PostgreSQL backend *settings* describe (#1504).

    The module is imported here, not at the top: it needs the ``postgres``
    extra, which only this store does.

    Raises:
        ConfigurationError: If the ``postgres`` extra is missing, the search
            mode is not ``streamed``, the DSN or schema is missing, or the
            pool settings are out of range. No message quotes the DSN.
    """
    try:
        from markdown_vault_core.stores._postgres import (
            PoolSettings,
            statement_timeout_ms,
        )
        from markdown_vault_core.stores.postgres_vectors import PostgresVectorBackend
    except ImportError as exc:
        # The import error names a module, never the DSN.
        raise ConfigurationError(
            "EMBEDDING_STORE=postgres needs the postgres extra: "
            f"pip install 'markdown-vault-mcp[postgres]' ({exc})."
        ) from exc
    if settings.effective_embedding_search() != "streamed":
        raise ConfigurationError(
            "embedding_store='postgres' searches in the database: set "
            "embedding_search='streamed' (EMBEDDING_SEARCH=streamed), or "
            "leave it unset."
        )
    if not (settings.embedding_postgres_dsn or "").strip():
        raise ConfigurationError(
            "embedding_store='postgres' needs embedding_postgres_dsn "
            "(EMBEDDING_POSTGRES_DSN)."
        )
    if not _postgres_schema(settings):
        raise ConfigurationError(
            "embedding_store='postgres' needs embedding_postgres_schema "
            "(EMBEDDING_POSTGRES_SCHEMA)."
        )
    pool = PoolSettings(
        pool_size=settings.embedding_postgres_pool_size,
        statement_timeout_s=settings.embedding_postgres_statement_timeout_s,
    )
    try:
        statement_timeout_ms(pool)  # refuse bad pool settings now, not at first use
    except ValueError as exc:
        raise ConfigurationError(
            "PostgreSQL pool settings refused "
            "(embedding_postgres_pool_size / EMBEDDING_POSTGRES_POOL_SIZE, "
            "embedding_postgres_statement_timeout_s / "
            f"EMBEDDING_POSTGRES_STATEMENT_TIMEOUT_S): {exc}"
        ) from exc
    # Passed straight through: the DSN is never bound to a local name here.
    return PostgresVectorBackend(
        (settings.embedding_postgres_dsn or "").strip(), pool=pool
    )


def _postgres_schema(settings: VaultSettings) -> str:
    """The configured schema, stripped; ``""`` when none is set."""
    return (settings.embedding_postgres_schema or "").strip()


def _store_without_history(source_dir: Path) -> VersionedStore:
    """Return the store of a vault that was given none (#2504).

    It is the store a served vault has with version control off: built on
    the engine that records nothing, exchanged with no other copy.  It looks
    for no repository, launches no process and starts no thread or timer.

    Args:
        source_dir: The vault root.
    """
    from markdown_vault_core.git import GitWriteSettings, GitWriteStrategy
    from markdown_vault_core.git._engines import NO_VERSION_CONTROL

    return GitWriteStrategy(
        settings=GitWriteSettings(
            engines=NO_VERSION_CONTROL, enable_pull=False, enable_push=False
        ),
        repo_path=source_dir,
    )


class Vault:
    """Facade over FTS5 index, vector index, and change tracker.

    Instantiate once per vault root.  The read / write / graph / index
    operations live on the four facets, reached through the :attr:`reader` /
    :attr:`writer` / :attr:`graph` / :attr:`index` accessors (e.g.
    ``vault.reader.search(...)``); this class itself exposes only
    construction, those accessors, and lifecycle.

    Callers must invoke :meth:`IndexFacet.build_index` before bucket-3
    relational/FTS-backed queries (:meth:`GraphFacet.get_backlinks`,
    :meth:`GraphFacet.get_outlinks`, :meth:`ReaderFacet.get_similar`,
    :meth:`ReaderFacet.get_context`, :meth:`GraphFacet.get_connection_path`,
    :meth:`ReaderFacet.get_toc`) or the bucket-4 coordinators
    :meth:`IndexFacet.reindex` and :meth:`IndexFacet.build_embeddings`;
    otherwise :exc:`~markdown_vault_core.exceptions.IndexUnavailableError` is
    raised. :meth:`IndexFacet.build_index` must also precede :meth:`start` —
    see :meth:`start` for the rationale.
    Bucket-1 file operations (:meth:`ReaderFacet.read`,
    :meth:`WriterFacet.write`, :meth:`WriterFacet.edit`,
    :meth:`WriterFacet.delete`, :meth:`WriterFacet.rename`,
    :meth:`WriterFacet.write_attachment`) and bucket-2 aggregate queries
    (:meth:`ReaderFacet.search`, :meth:`ReaderFacet.list_documents`,
    :meth:`ReaderFacet.stats`, …) work on an unbuilt index — bucket-1 hits
    disk directly; bucket-2 returns whatever is currently in the index (empty
    on cold start). See issue #525.

    **Index lifecycle (issues #513, #526, #559).** The MCP server
    lifespan submits a :class:`~markdown_vault_core.indexing.BuildIndex`
    job to the single-owner
    :class:`~markdown_vault_core.indexing.IndexWriter` via
    :meth:`IndexFacet.build_index_async` and yields immediately. On a warm
    restart the persisted FTS completeness sentinel (PR #526) causes
    :meth:`IndexFacet.build_index_async` to return an already-resolved
    ``Future`` in O(1) without touching the writer queue. On a cold
    restart the writer thread runs the job asynchronously while the
    lifespan yields; bucket-3/4 MCP tool *clients* block on the
    :class:`markdown_vault_mcp._server_queryable.needs_queryable`
    decorator, which calls :meth:`IndexFacet.wait_until_queryable` with a
    bounded default timeout
    (``MARKDOWN_VAULT_MCP_BUILD_TIMEOUT_S``, default 60s). The
    library stays honest: bucket-3/4 *methods* keep the PR #525
    raise-immediately contract via :meth:`_require_built`.
    Internal callers (lifespan, git pull loop, CLI, direct library
    users) get the raise contract and handle "not ready" with
    caller-appropriate logic — never block.

    **Thread safety (issue #519):** every facet operation and lifecycle method
    is safe to call from any thread, concurrently with other reads and writes
    from any other thread. Index mutations (FTS + vector index) are serialised
    by the single-owner :class:`~markdown_vault_core.indexing.IndexWriter`
    thread (#559); file-mutation operations on disk are serialised via
    ``_file_write_lock`` (RLock) so two MCP write tools racing on the
    same path do not tear. ``close()`` is safe from any thread; after
    ``close()`` the vault must not be used. Cross-method atomicity
    (e.g. read-then-write without intervening concurrent write) is the
    caller's responsibility — pass ``if_match=`` to write methods for
    optimistic concurrency. ``fork()`` is not supported. See ``docs/design/design.md``
    "Vault thread-safety contract" for the underlying per-thread
    SQLite-connection model.

    **Construction (#1225).** Pass ``source_dir`` and optional
    :class:`~markdown_vault_core.vault_settings.VaultSettings`.
    All configuration knobs belong on ``settings``; the five collaborators
    remain explicit keyword arguments. Omitting settings uses
    ``VaultSettings()``: read-only, with no chunk overlap. These library
    defaults remain independent of the server's operator defaults.

    Args:
        source_dir: Root directory of the markdown vault.
        settings: Configuration settings. ``None`` uses ``VaultSettings()``.
        embedding_provider: Provider used to generate embeddings; semantic
            search is on whenever one is given. Its vectors persist beside
            the index, or at ``settings.embeddings_path``, or in the
            PostgreSQL schema ``settings.embedding_postgres_schema`` names
            (``embedding_store="postgres"``), and stay in memory without
            any of them.
        summarizer: Optional summarization backend. Without one the
            :attr:`summarizer` accessor raises.
        git_strategy: The store that keeps the vault's history, started via
            :meth:`start` and stopped via :meth:`stop`. Injected, so
            :meth:`close` leaves closing it to the caller (#1765). ``None``
            gives the vault a store that keeps no history, the one a served
            vault has with ``MARKDOWN_VAULT_MCP_VERSION_CONTROL=none``
            (#2504): history and diff validate their arguments and answer
            empty, a revision read is refused, :meth:`current_revision` is ``None``
            and :meth:`force_pull` reports ``pull_disabled``. The vault
            built that store, so :meth:`close` closes it.
        on_write: Callback invoked after successful writes; see
            :obj:`~markdown_vault_core.types.WriteCallback`. Injected, so
            :meth:`close` leaves closing it to the caller (#1765).
        chunk_strategy: ``"heading"`` (default), ``"whole"``, or a custom
            :class:`~markdown_vault_core.scanner.ChunkStrategy` instance.
        vector_store: An open vector store to use instead of opening one;
            the caller owns it: the vault never rebuilds or closes it.
        vector_backend: The backend the vault opens its vector store with,
            instead of the one ``settings.embedding_store`` names; the vault
            owns and closes the store it opens.

    Raises:
        StoreBusyError: If another process owns the keyword index (#1890).
        StoreUnavailableError: If the keyword index cannot be opened; so do
            ``StoreCorruptError`` and ``StoreUnsupportedSchemaError`` (#1766).
        ConfigurationError: If ``settings.embedding_store`` names no
            registered backend.
        ValueError: If ``vector_store`` is given without an
            ``embedding_provider``, or the chunk strategy is unknown.
    """

    # The public boundary keeps the root, settings, and five collaborators explicit.
    def __init__(  # noqa: PLR0913, RUF100
        self,
        *,
        source_dir: Path,
        settings: VaultSettings | None = None,
        embedding_provider: EmbeddingProvider | None = None,
        summarizer: Summarizer | None = None,
        git_strategy: VersionedStore | None = None,
        on_write: WriteCallback | None = None,
        chunk_strategy: str | ChunkStrategy = "heading",
        vector_store: EmbeddingStore | None = None,
        vector_backend: VectorBackend | None = None,
    ) -> None:
        if settings is None:
            settings = VaultSettings()
        self._source_dir = source_dir
        self._embedding_provider = embedding_provider
        self._summarizer = summarizer
        self._on_write = on_write
        # A vault built without a store keeps no history (#2504): it gets the
        # store of one, which it then owns and closes.
        self._owns_store = git_strategy is None
        self._git_strategy: VersionedStore = (
            _store_without_history(source_dir) if git_strategy is None else git_strategy
        )
        self._injected_vector_store = vector_store
        self._injected_vector_backend = vector_backend
        self._configure(settings, chunk_strategy)
        self._build_managers(settings)
        self._build_facets(settings)

    def _configure(
        self, settings: VaultSettings, chunk_strategy: str | ChunkStrategy
    ) -> None:
        """Normalise settings into the vault's configuration attributes.

        Owns the construction-time derivations: OKF detection and the
        indexed-field extension, chunker construction, the conventions-file
        exclude derivation, and the state-path default.

        Args:
            settings: The resolved construction settings.
            chunk_strategy: ``"heading"`` (default), ``"whole"``, or a custom
                :class:`~markdown_vault_core.scanner.ChunkStrategy` instance.

        Raises:
            ValueError: If *chunk_strategy* is an unrecognised string name,
                or ``settings.conventions_file`` contains fnmatch
                metacharacters.
        """
        self._index_path = settings.index_path
        self._embeddings_path = settings.effective_embeddings_path()
        self._embedding_batch_size = settings.embedding_batch_size
        self._read_only = settings.read_only
        self._write_protect_existing = settings.write_protect_existing
        # OKF detection (disk probe, index-independent). The grant keeps the
        # server's own OKF actions on whatever the declaration says (#2487);
        # the first state() latches a declaration present at startup. Unless
        # OKF is off, the OKF scalar keys join the effective indexed-field set
        # whether or not the vault declares OKF, so a declaration arriving
        # mid-run finds `document_tags` already carrying them and nothing
        # waits for a restart (design okf.md §3). The extended set feeds the
        # chunking provenance string, so the first startup on this rule
        # rebuilds the index once.
        self._okf = OkfDetector(
            self._source_dir,
            settings.okf_mode,
            granted=(
                settings.okf_write
                or settings.okf_maintain_index
                or settings.okf_maintain_log
            ),
        )
        self._okf.state()
        self._okf_grants = OkfCapabilityGrants(
            stamp=settings.okf_write,
            maintain_index=settings.okf_maintain_index,
            maintain_log=settings.okf_maintain_log,
            generated_indexes=tuple(settings.okf_generated_indexes or ()),
            read_only=settings.read_only,
        )
        configured_field_count = len(settings.indexed_frontmatter_fields or [])
        self._indexed_frontmatter_fields: list[str] = (
            settings.effective_indexed_fields()
        )
        extended = self._indexed_frontmatter_fields[configured_field_count:]
        if extended:
            logger.info("okf_indexed_fields_extended fields=%s", ",".join(extended))
        self._required_frontmatter = (
            list(settings.required_frontmatter)
            if settings.required_frontmatter is not None
            else None
        )
        # Only inject max_chunk_words when the caller has not provided a
        # custom ChunkStrategy instance or an explicit string name override.
        if isinstance(chunk_strategy, str) and chunk_strategy == "heading":
            self._chunk_strategy: ChunkStrategy = HeadingChunker(
                max_chunk_words=settings.max_chunk_words,
                max_chunk_chars=settings.max_chunk_chars,
                chunk_overlap_words=settings.chunk_overlap_words,
            )
        else:
            # NOTE: When a caller passes an explicit chunk_strategy instance
            # (e.g. HeadingChunker(max_chunk_words=None) for legacy H1/H2-only
            # behaviour), we honour their construction as-is. The Vault-level
            # max_chunk_words only takes effect for the conventional default
            # ("heading" string), so explicit-instance callers retain full control.
            self._chunk_strategy = _resolve_chunk_strategy(chunk_strategy)
        # The derived cap (max_chunk_chars) is passed straight to the chunker
        # above and kept nowhere else — it is deliberately NOT a warm-restart
        # key, so a transient model-context read does not trigger a rebuild.
        # Stable warm-restart keys recorded into FTS meta at build time (#649):
        # the embedding model name and the explicit char-cap override. A change
        # to either rejects the short-circuit and cold-rebuilds.
        self._max_chunk_chars_override = settings.max_chunk_chars_override
        # None when no provider is configured.
        self._embed_model_name: str | None = (
            self._embedding_provider.model_name
            if self._embedding_provider is not None
            else None
        )
        # Curated-ranking knobs. ONE shared EmbedTextBuilder is constructed
        # here and threaded to every embedding site so hot, cold, converge,
        # and flush paths all produce identical embedding input.
        self._title_field = settings.title_field
        self._searchable_frontmatter_fields: list[str] = list(
            settings.searchable_frontmatter_fields or []
        )
        self._embed_builder = EmbedTextBuilder(
            embed_context=settings.embed_context,
            searchable_fields=tuple(self._searchable_frontmatter_fields),
            embed_input=settings.embed_input,
        )
        self._git_pull_interval_s = settings.git_pull_interval_s
        # The resolver prunes its folder walk with the *configured* patterns
        # only — the derived patterns from effective_exclude_patterns() would
        # otherwise exclude the convention files themselves.
        self._templates_folder = settings.templates_folder
        self._conventions = ConventionsResolver(
            self._source_dir,
            settings.conventions_file,
            exclude_patterns=settings.exclude_patterns,
        )
        # Convention files are index-excluded but stay disk-readable; the
        # derivation (both fnmatch forms) and the metacharacter validation
        # live on VaultSettings.
        effective_excludes = settings.effective_exclude_patterns()
        self._exclude_patterns: list[str] | None = (
            list(effective_excludes) if effective_excludes is not None else None
        )
        # The index leaves out what the server does not serve, too (#2602):
        # existence is decided once, below the index. Kept apart from
        # _exclude_patterns, the configured list the config resource reports,
        # and marked so the walk judges a link's target by these alone.
        self._index_excludes = [
            *(self._exclude_patterns or []),
            *map(ClosedPattern, closed_patterns(settings.no_access_patterns)),
        ]
        self._attachment_extensions = settings.attachment_extensions
        self._max_note_read_bytes = settings.max_note_read_bytes
        self._summarize_max_notes = settings.summarize_max_notes
        self._summarize_max_input_chars = settings.summarize_max_input_chars
        # Beside the index, or in memory without one; never in the vault (#1693).
        self._state_path = settings.effective_state_path(self._source_dir)
        if settings.owns_index_files:
            _adopt_legacy_state_file(self._source_dir, self._state_path)

    def _build_vector_slot(self, settings: VaultSettings) -> VectorStoreSlot:
        """Build the slot that opens, rebuilds and closes the vault's vector store.

        Raises:
            ValueError: If a vector store was injected without a provider.
            ConfigurationError: If the settings name no registered backend,
                or a search mode or workspace it cannot serve.
        """
        if self._injected_vector_store is not None and self._embedding_provider is None:
            raise ValueError(
                "vector_store needs an embedding_provider: the vault embeds queries."
            )
        backend = self._injected_vector_backend
        location: Path | str | None = self._embeddings_path
        if backend is None:
            backend = _configured_vector_backend(settings)
            if settings.embedding_store == "postgres":
                location = _postgres_schema(settings)  # the schema is the place
        return VectorStoreSlot(
            backend=backend,
            location=location,
            provider=self._embedding_provider,
            text_format=self._embed_builder.format_token(),
            owns_files=settings.owns_index_files,
            store=self._injected_vector_store,
        )

    def _build_managers(self, settings: VaultSettings) -> None:
        """Construct the index/tracker sub-modules and the manager layer.

        Args:
            settings: The resolved construction settings (search-ranking
                knobs and the OKF write toggle are consumed here).
        """
        # Sub-module construction.
        keyword_backend = get_backend("keyword", "sqlite")(
            indexed_frontmatter_fields=self._indexed_frontmatter_fields or None,
            searchable_frontmatter_fields=self._searchable_frontmatter_fields or None,
            fts_weights=settings.fts_weights,
        )
        # None opens in memory, which is always this process's own; a file
        # another process owns is only read (#1758). Open outcomes are typed
        # (#1766) and propagate: a vault never cold-builds over a store it
        # could not open.
        self._fts = keyword_backend.open(
            self._index_path, owns_files=settings.owns_index_files
        )
        self._tracker = ChangeTracker(self._state_path)

        # Build-readiness state, the IndexWriter thread, async build
        # orchestration, status/drain, and dirty routing are owned by the
        # IndexWriteCoordinator (#576); Vault delegates to it.

        # Lock for file-mutation atomicity only (#559). The IndexWriter
        # thread is the serialization point for index mutations; this lock
        # serialises ONLY the read-modify-write of files in DocumentManager
        # so two MCP write tools racing on the same path don't tear.
        self._file_write_lock = threading.RLock()

        # Manager modules (dependency-injected, no back-reference).
        from markdown_vault_core.managers.document import DocumentManager
        from markdown_vault_core.managers.git_query import GitQueryManager
        from markdown_vault_core.managers.index import IndexManager
        from markdown_vault_core.managers.link import LinkManager
        from markdown_vault_core.managers.search import SearchManager

        # 1. LinkManager (no deps)
        self._link_mgr = LinkManager(fts=self._fts, source_dir=self._source_dir)
        # 1b. GitQueryManager (git history/diff/revision reads; needs
        #     git_strategy + source_dir + the note read cap)
        self._git_query_mgr = GitQueryManager(
            self._git_strategy,
            self._source_dir,
            attachment_extensions=self._attachment_extensions,
            max_note_read_bytes=self._max_note_read_bytes,
        )
        # 2. IndexManager (needs fts, tracker, the vector slot — NOT search_mgr)
        #    The slot is built first and shared with SearchManager, so both
        #    see one store.  No write_lock — the IndexWriter thread is the
        #    sole mutator of indices (#559).
        self._vector_slot = self._build_vector_slot(settings)
        self._index_mgr = IndexManager(
            fts=self._fts,
            tracker=self._tracker,
            source_dir=self._source_dir,
            embeddings_path=self._embeddings_path,
            embedding_provider=self._embedding_provider,
            chunk_strategy=self._chunk_strategy,
            exclude_patterns=self._index_excludes,
            required_frontmatter=self._required_frontmatter,
            indexed_frontmatter_fields=self._indexed_frontmatter_fields,
            vector_slot=self._vector_slot,
            embed_model_name=self._embed_model_name,
            max_chunk_chars_override=self._max_chunk_chars_override,
            title_field=self._title_field,
            attachment_extensions=self._attachment_extensions,
            embed_text_builder=self._embed_builder,
            embedding_batch_size=self._embedding_batch_size,
            scratch_dir=self._state_path.parent
            if self._state_path is not None
            else None,
        )
        # Index-write orchestration: owns the single-owner IndexWriter
        # thread + the build-readiness state machine (#576).  Constructed
        # after IndexManager (it routes jobs to it) and before SearchManager
        # (whose rebuild_embeddings callback targets the coordinator).
        chunking_meta = self._index_mgr.chunking_meta
        self._coordinator = IndexWriteCoordinator(
            fts=self._fts,
            index_mgr=self._index_mgr,
            index_path=self._index_path,
            file_write_lock=self._file_write_lock,
            embed_model_name=chunking_meta.model,
            max_chunk_chars_override=chunking_meta.max_chunk_chars_override,
            title_field=chunking_meta.title_field,
            searchable_fields=chunking_meta.searchable_fields,
            indexed_frontmatter_fields=chunking_meta.indexed_frontmatter_fields,
            attachment_extensions=chunking_meta.attachment_extensions,
        )
        # One client path policy for every facet: the facets are the client
        # boundary, while server upkeep calls the managers directly (#2605).
        # It knows the root so a link into a closed folder is closed too, and
        # the operator's list of what the server does not serve (#2602).
        self._path_policy = PathPolicy(
            self._source_dir, no_access=settings.no_access_patterns
        )
        # What the store serves as content, within the same bound and without
        # the vault metadata (#1442): listings and the OKF
        # audit enumerate through it.
        self._content = FileContentEnumerator(
            self._source_dir,
            policy=self._path_policy,
            conventions_file=settings.conventions_file,
            templates_folder=settings.templates_folder,
            attachment_extensions=settings.attachment_extensions,
        )
        # 3. SearchManager (receives IndexManager callbacks via constructor)
        self._search_mgr = SearchManager(
            fts=self._fts,
            source_dir=self._source_dir,
            embeddings_path=self._embeddings_path,
            embedding_provider=self._embedding_provider,
            indexed_frontmatter_fields=self._indexed_frontmatter_fields,
            okf_detector=self._okf,
            exclude_patterns=self._index_excludes,
            attachment_extensions=self._attachment_extensions,
            content=self._content,
            required_frontmatter=self._required_frontmatter,
            title_field=self._title_field,
            link_manager=self._link_mgr,
            # rebuild_embeddings is invoked from SearchManager._load_vectors when an
            # owned store is corrupt or of another identity (a model change),
            # from _search_vectors on a query of another dimension (#1904), and
            # from _vector_rows when a read finds the store damaged (#1881).  The
            # coordinator routes it through the writer thread, preserving the
            # single-owner invariant (#559): only the writer thread mutates indexes.
            # Without it a search raises instead (#1734).
            rebuild_embeddings=(
                self._coordinator.rebuild_embeddings
                if settings.owns_index_files
                else None
            ),
            chunks_per_file=settings.chunks_per_file,
            snippet_words=settings.snippet_words,
            length_downweight_alpha=settings.length_downweight_alpha,
            default_mode=settings.default_search_mode,
            folder_weights=settings.folder_weights,
            embed_text_format=self._embed_builder.format_token(),
            vector_slot=self._vector_slot,
        )
        # Deferred write callback (issue #175): the git-commit on_write
        # callback runs on a background worker so write methods return after
        # the disk write and index submission.  Constructed before DocumentManager, whose
        # ``on_write_callback`` is wired to ``fire`` (#599).
        self._write_callback = WriteCallbackDispatcher(self._on_write)
        # #571: let the puller pause new writes and drain pending commits
        # before a merge so it runs on a clean tree. Wired here (not in start())
        # so the interactive force_pull is covered even when the periodic pull
        # loop is disabled. drain is late-bound to the dispatcher just built.
        self._git_strategy.set_write_quiescer(
            pause_writes=self.pause_writes,
            drain_writes=self._write_callback.drain,
        )

        # 4. DocumentManager (mark_paths_dirty routes through the writer)
        from markdown_vault_core._okf_write import (
            build_okf_write_enrich,
            package_version,
        )

        # OKF provenance stamping (#964): None (zero overhead) unless
        # OKF_WRITE is on; when on, it stamps `generated` provenance
        # for write/edit of a concept. OKF_WRITE grants nothing else (#2380).
        self._okf_write_enrich = build_okf_write_enrich(
            okf_write=settings.okf_write,
            detector=self._okf,
            version=package_version(),
        )
        self._doc_mgr = DocumentManager(
            fts=self._fts,
            source_dir=self._source_dir,
            write_lock=self._file_write_lock,
            chunk_strategy=self._chunk_strategy,
            read_only=self._read_only,
            write_protect_existing=self._write_protect_existing,
            exclude_patterns=self._index_excludes,
            attachment_extensions=self._attachment_extensions,
            max_note_read_bytes=self._max_note_read_bytes,
            on_write_callback=self._write_callback.fire,
            mark_paths_dirty=self._coordinator.mark_paths_dirty,
            sync_index=self._coordinator.prepare_index_read,
            title_field=self._title_field,
            okf_write_enrich=self._okf_write_enrich,
            submodule_guard=self._build_submodule_guard(),
            required_fields=self._build_required_fields_guard(),
        )

    def _build_required_fields_guard(self) -> RequiredFieldsGuard | None:
        """Report writes the required-frontmatter gate would not admit (#1606).

        ``None`` when no field is required, so the write path does nothing
        extra. The guard reads OKF read semantics, not a grant, to tell
        navigation from notes, and the mode, so a root ``index.md`` that
        declares OKF under ``auto`` counts as navigation.
        """
        if not self._required_frontmatter:
            return None
        from markdown_vault_core._required_fields import RequiredFieldsGuard
        from markdown_vault_core.utils import is_path_excluded

        return RequiredFieldsGuard(
            required=tuple(self._required_frontmatter),
            is_excluded=lambda path: is_path_excluded(path, self._exclude_patterns),
            okf_state=self._okf.state,
        )

    def _build_submodule_guard(self) -> SubmoduleGuard | None:
        """Guard writes into git submodules or nested repositories (#1564, #1949).

        Only a writable vault that was given a store gets a guard; the guard
        itself refuses nothing outside a repository.  A store that builds
        its own guard (``submodule_guard(source_dir)``, as
        :class:`~markdown_vault_core.git.GitWriteStrategy` does) decides which
        histories it looks in, so a store that keeps none guards nothing
        (#2516); any other store gets the default guard.  The store the
        vault built for itself keeps no history by construction, so it has
        nothing to guard, and the guard's one-time ``submodule_guard_inactive``
        line, which tells an operator why a served vault guards nothing,
        would say it of a vault nobody asked to keep history (#2504).
        """
        if self._read_only or self._owns_store:
            return None
        from markdown_vault_core.git.submodules import SubmoduleGuard

        build = getattr(self._git_strategy, "submodule_guard", None)
        guard = build(self._source_dir) if callable(build) else None
        if isinstance(guard, SubmoduleGuard):
            return guard
        return SubmoduleGuard(self._source_dir)

    def _build_head_reconciler(self) -> IndexHeadReconciler:
        """Wire the reconciler that keeps the index at the git HEAD (#1532).

        It reindexes until the index reflects HEAD, whatever moved it, and
        the strategy reports the commits of the server's own writes, which
        the index already holds.  A vault that keeps no history is at no
        revision, so its reconciler never reindexes: it answers
        ``"current"``, or ``"deferred"`` while an adopted boot reindex runs.
        """
        reconciler = IndexHeadReconciler(
            read_head=self.current_revision,
            # Late-bound so the reindex seen is whatever the facet holds now.
            reindex=lambda: self._index_facet.reindex(),
            pause_writes=self.pause_writes,
        )
        self._git_strategy.set_commit_observer(reconciler.note_own_commit)
        return reconciler

    def _build_facets(self, settings: VaultSettings) -> None:
        """Construct the facet layer over the managers/coordinator (#604).

        Args:
            settings: The resolved construction settings (the OKF write
                toggle gates the convention maintainer).
        """
        from markdown_vault_core.managers.citations import CitationManager
        from markdown_vault_core.managers.link_report import UnresolvedLinkReporter
        from markdown_vault_core.managers.okf_migrate import OkfMigrationManager

        # Facets (#604): thin views over the shared managers/coordinator, exposed via the reader/writer/graph/index accessors.
        self._reader_facet = ReaderFacet(
            search_mgr=self._search_mgr,
            doc_mgr=self._doc_mgr,
            git_query_mgr=self._git_query_mgr,
            require_built=self._require_built,
            citation_mgr=CitationManager(
                self._fts,
                lambda: self._okf.state().active,
                content=self._content,
                unindexed_notes=self._search_mgr.list_unindexed_notes,
            ),
            okf_audit=self._okf_audit,
            okf_write_state=lambda: self.okf_write_state(active=True),
            path_policy=self._path_policy,
            settle_history=functools.partial(
                self._write_callback.drain, purpose="history_read"
            ),
        )
        # The reserved files the OKF generators write are subject to this
        # vault's own required-frontmatter gate, so the generators need the
        # gate's terms to produce files that survive it (#1174, #1175).
        reserved_frontmatter = ReservedFrontmatterPolicy(
            title_field=self._title_field,
            required_fields=tuple(self._required_frontmatter or ()),
        )
        self._okf_migrate = OkfMigrationManager(
            doc_mgr=self._doc_mgr,
            link_mgr=self._link_mgr,
            search_mgr=self._search_mgr,
            git_query_mgr=self._git_query_mgr,
            require_built=self._require_built,
            reserved_frontmatter=reserved_frontmatter,
        )
        # OKF reserved-file upkeep (#964, phase 5b): built only when the
        # operator grants index or log upkeep, each its own grant apart from
        # stamping (#2380). On a successful write/edit it appends to the
        # folder's log.md and refreshes its index.md as secondary writes, each
        # only under its grant; failures degrade to a WARNING.
        self._okf_convention = None
        if settings.okf_maintain_index or settings.okf_maintain_log:
            from markdown_vault_core._okf_convention import ConventionMaintainer

            self._okf_convention = ConventionMaintainer(
                doc_mgr=self._doc_mgr,
                okf_migrate=self._okf_migrate,
                detector=self._okf,
                maintain_index=settings.okf_maintain_index,
                maintain_log=settings.okf_maintain_log,
                generated_indexes=tuple(settings.okf_generated_indexes or ()),
                write_lock=self._file_write_lock,
                reserved_frontmatter=reserved_frontmatter,
                source_dir=self._source_dir,
            )
        self._writer_facet = WriterFacet(
            self._doc_mgr,
            okf_migrate=self._okf_migrate,
            convention_maintainer=self._okf_convention,
            # The overwrite breadcrumb (#1137) reads git state, so it is the
            # git-query manager's answer — bound here rather than handing the
            # write facet the store itself.
            previous_revision=self._git_query_mgr.committed_revision,
            link_reporter=UnresolvedLinkReporter(
                fts=self._fts,
                source_dir=self._source_dir,
                attachment_extensions=self._attachment_extensions,
                is_queryable=self._coordinator.is_queryable,
                refresh_index=self._coordinator.prepare_index_read,
            ),
            path_policy=self._path_policy,
        )
        self._graph_facet = GraphFacet(
            link_mgr=self._link_mgr,
            search_mgr=self._search_mgr,
            require_built=self._require_built,
            okf_detector=self._okf,
            path_policy=self._path_policy,
        )
        self._index_facet = IndexFacet(
            coordinator=self._coordinator, index_mgr=self._index_mgr
        )
        self._head_reconciler = self._build_head_reconciler()
        # Summarize facet is present only when a backend was supplied (the
        # summarize tool is otherwise hidden at the server layer). Promotion
        # of slow calls to pollable background jobs is owned by ``_jobs`` at
        # the server layer, not by the vault (#1033).
        self._summarize_facet: SummarizeFacet | None = None
        if self._summarizer is not None:
            from markdown_vault_core.managers.summarize import SummarizeManager

            summarize_mgr = SummarizeManager(
                doc_mgr=self._doc_mgr,
                summarizer=self._summarizer,
                max_notes=self._summarize_max_notes,
                max_input_chars=self._summarize_max_input_chars,
            )
            self._summarize_facet = SummarizeFacet(
                summarize_mgr=summarize_mgr,
                require_built=self._require_built,
                path_policy=self._path_policy,
            )

    # ------------------------------------------------------------------
    # Facets (#604)
    # ------------------------------------------------------------------

    @property
    def reader(self) -> ReaderFacet:
        """Read-only facet: search, read, list, toc, similar, stats, history."""
        return self._reader_facet

    @property
    def writer(self) -> WriterFacet:
        """Document-mutation facet: write/edit/append/delete/rename/attachments."""
        return self._writer_facet

    @property
    def graph(self) -> GraphFacet:
        """Link-graph facet: backlinks, outlinks, broken, orphans, paths."""
        return self._graph_facet

    @property
    def index(self) -> IndexFacet:
        """Index facet: build/reindex/embeddings, readiness, writer status."""
        return self._index_facet

    @property
    def summarizer(self) -> SummarizeFacet:
        """Summarize facet: LLM-backed note/subtree summarization.

        Raises:
            RuntimeError: If no summarization backend was configured (set
                ``OPENAI_API_KEY`` or an OpenAI-compatible base URL and
                install the ``[summarize]`` extra).
        """
        if self._summarize_facet is None:
            raise RuntimeError(
                "Summarization is not configured. Set OPENAI_API_KEY (or an "
                "OpenAI-compatible base URL) and install the SDK with: "
                "pip install 'markdown-vault-mcp[summarize]'"
            )
        return self._summarize_facet

    def get_conventions(self, path: str = "") -> list[ConventionEntry]:
        """Return the folder conventions that apply to a note or a folder.

        A conventions file (``VaultSettings.conventions_file``) tells how the
        notes in its folder and below are to be written. Each one adds to those
        above it. They are read from disk, so this answers before the index
        is built.

        Args:
            path: Vault-relative path of a note, which has the conventions of
                its folder, or of a folder; ``""`` for the vault root. Nothing
                has to exist there.

        Returns:
            One entry per conventions file, from the vault root down to the
            folder. Empty when none applies, or when the settings turn
            conventions off.

        Raises:
            InvalidRequestError: If *path* holds a NUL byte or leaves the
                vault.
        """
        return self._conventions.for_path(path)

    def list_convention_folders(self) -> list[str]:
        """Return every folder that has a conventions file of its own.

        This walks the whole vault. Folders below a hidden folder, and those
        ``VaultSettings.exclude_patterns`` leaves out, are not named.

        Returns:
            Sorted vault-relative folders, ``""`` for the vault root. Empty
            when there are none, when the settings turn conventions off, and
            while the vault folder does not exist yet.

        Raises:
            OSError: If the file system refuses access to the vault folder.
        """
        return self._conventions.list_folders()

    def list_templates(self) -> list[str] | None:
        """Return the note templates of the vault.

        They are the notes in ``VaultSettings.templates_folder`` and below it.
        They are read from disk, so this answers before the index is built and
        names a template that ``VaultSettings.exclude_patterns`` leaves out.
        Pass a path to ``reader.read`` for the text.

        Returns:
            Vault-relative paths: the templates of a folder by name, then
            those of each folder below it. Files and folders with a name that
            starts with a dot are left out, and so are links that lead out of
            the templates folder. ``None`` when the vault has no templates
            folder: the settings name none, or it is not there.

        Raises:
            InvalidRequestError: If the templates folder lies outside the
                vault.
            OSError: If the file system refuses access to a folder.
        """
        return list_templates(self._source_dir, self._templates_folder)

    def okf_state(self) -> OkfState:
        """Return whether the vault is read as an OKF bundle, as of now.

        This reads the start of the root ``index.md`` from disk, so it answers
        before the index is built. Ask once for a piece of work and keep the
        answer, so that all of it goes by the same state.

        Returns:
            The state. Its ``active`` says whether :func:`okf_annotation
            <markdown_vault_core.okf_annotation>` applies to the notes.
        """
        return self._okf.state()

    def okf_write_state(self, *, active: bool) -> tuple[bool, bool]:
        """Return configured and effective OKF provenance-stamping state.

        Kept for compatibility: it is the ``stamp`` entry of
        :meth:`okf_capabilities`, which also reports index and log
        upkeep. ``OKF_WRITE`` grants stamping only (#2380).

        Args:
            active: Whether the vault's own OKF actions are on
                (:attr:`OkfState.own_actions_active
                <markdown_vault_core.OkfState.own_actions_active>`);
                stamping is effective only when this is true as well.

        Returns:
            Configured ``OKF_WRITE`` flag and whether stamping is effective.
        """
        stamp = self.okf_capabilities()["stamp"]
        return stamp["configured"], stamp["effective"] and active

    def okf_capabilities(self, state: OkfState | None = None) -> dict[str, Any]:
        """Report each OKF capability's configured and effective state (#1432).

        Entries ``stamp``, ``maintain_index`` and ``maintain_log`` each
        carry ``configured``, ``effective`` and a ``reason`` (``active``,
        ``okf_mode_off``, ``not_granted``, ``read_only`` or
        ``no_designation``); ``maintain_index`` also lists
        its ``generated_indexes`` patterns. ``read_semantics`` reports
        whether OKF read semantics apply, with ``okf_mode_on``, ``declared``,
        ``not_declared`` or ``okf_mode_off`` as the reason.

        Args:
            state: What :meth:`okf_state` returned; asked again when ``None``.
                Pass the one you already hold, so that its other fields and
                the report agree.

        Returns:
            The JSON-ready report.
        """
        return capability_report(
            self._okf_grants, state if state is not None else self._okf.state()
        )

    def okf_stats_report(self) -> dict[str, Any]:
        """Return the ``okf`` section of ``stats``: capabilities, plus counts.

        The ``capabilities`` key is always present, so an operator can see why
        read semantics or a capability is off. The OKF counts of
        :meth:`ReaderFacet.okf_stats
        <markdown_vault_core.facets.reader.ReaderFacet.okf_stats>` join it
        while read semantics are active. The report and the choice to add the
        counts come from one detection probe; read semantics stay on once on,
        so the probe the counts take themselves finds them on as well.

        Returns:
            The JSON-ready section.
        """
        state = self._okf.state()
        section = self._reader_facet.okf_stats() if state.active else None
        report = dict(section or {})
        report["capabilities"] = self.okf_capabilities(state)
        return report

    def _okf_audit(self) -> OkfAuditReport:
        """Run the OKF conformance audit over this vault (#962).

        Bound into :class:`ReaderFacet` with the live detection state. OKF
        works on the content the store serves (#2602, #1442): a file the path
        policy closes, a conventions file and the templates folder are not
        audited. The exclude settings change no conformance count; the notes
        they keep out of search are counted apart (#1442).
        """
        from markdown_vault_core.utils import is_path_excluded

        return audit_bundle(
            self._source_dir,
            detector=self._okf,
            content=self._audit_listing,
            is_index_excluded=lambda path: is_path_excluded(
                path, self._exclude_patterns
            ),
        )

    def _audit_listing(self) -> ContentListing:
        """The content listing the audit reads, its completeness as the stack judges it.

        An empty vault folder reads as an incomplete walk (#1791). With an
        empty index as well it is a new vault, where nothing can be missing,
        so the audit reports it complete, as the generated listings do.
        """
        listing = self._content.list_content()
        if listing.complete or listing.entries or self._fts.has_documents():
            return listing
        return ContentListing((), complete=True)

    @property
    def exclude_patterns(self) -> list[str] | None:
        """The effective exclusion patterns, including derived ones.

        Contains the configured patterns plus the conventions-file patterns
        derived in ``__init__``. The scanner, reconcile and incremental index
        paths enforce these and also leave out every path the server does not
        serve (#2602), which this list does not repeat.
        """
        return self._exclude_patterns

    @property
    def source_dir(self) -> Path:
        """The vault's root directory."""
        return self._source_dir

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @contextlib.contextmanager
    def pause_writes(self) -> Iterator[None]:
        """Block file-mutation write operations until the context exits.

        Holds the :attr:`_file_write_lock` so concurrent
        :class:`DocumentManager` document-mutation calls block on
        the lock until the context exits. Index mutations on the
        :class:`IndexWriter` thread continue unaffected — the writer
        thread does not contend on this lock.  Reads and search remain
        unblocked at the Python level.
        """
        with self._file_write_lock:
            yield

    def group_writes(self, label: str) -> contextlib.AbstractContextManager[None]:
        """Record the writes made inside the block as one change.

        Without it, every write is recorded on its own. A group is not a
        transaction: each write reaches the file at once, and when the block
        raises, the writes it had made stay and are still recorded, together.

        The change is recorded in the background after the block ends, so
        leaving the block does not wait for it. A change that touched one
        document is described by that document's path, a folder move by its two
        folders, and any other by *label* and the number of files.

        Only writes made in the block's own context belong to the group. That
        includes :func:`asyncio.to_thread` and tasks started in the block, but
        not a :class:`threading.Thread` you start, or work still running when
        the block ends: those writes are recorded on their own. So are writes
        to another vault. A group opened inside a group is recorded as a
        change of its own. A pull or a history read during the block first
        records what was written so far, which splits the group in two. So does
        a write by another author, see
        :func:`~markdown_vault_core.change_author`.

        On a vault without a store the block changes nothing, and neither does
        it for an ``on_write`` callback that did not set ``accepts_batch``.

        Args:
            label: What the writes are for, on one line, such as
                ``"import-minutes"``.

        Returns:
            A context manager that groups the writes made while it is entered.

        Raises:
            InvalidRequestError: If *label* is blank or longer than one line.
        """
        return self._write_callback.group(label)

    def sync_from_remote_before_index(self) -> None:
        """One-time git fetch + ff-only update before build_index().

        Intended to run during server startup before the initial index build.
        No reindex is triggered here: on a cold start build_index() will scan
        the updated working tree, but on a warm restart build_index_async()
        short-circuits in O(1) on the existing FTS sentinel and scans
        nothing. In that case the boot reindex (gated by
        ``config.boot_reindex``, see #1535) is what actually indexes the tree
        this pull just updated — with it disabled, the server accepts the
        index at the resulting HEAD and only reindexes once HEAD moves on.
        """
        if self._git_pull_interval_s <= 0:
            return
        self._git_strategy.sync_once(self._source_dir)

    def start(self) -> None:
        """Start background tasks for this Vault (e.g. git pull loop).

        Call :meth:`IndexFacet.build_index` (or submit it) **before**
        :meth:`start`. The git pull loop reconciles the index with HEAD after
        every tick through :meth:`reconcile_index_with_revision` (#1532); a tick
        that finds the index still unbuilt defers to the next one.
        """
        if self._git_pull_interval_s <= 0:
            return
        self._git_strategy.start(
            repo_path=self._source_dir,
            pull_interval_s=self._git_pull_interval_s,
            on_tick=self._reconcile_on_tick,
        )

    def _reconcile_on_tick(self) -> None:
        """Pull-loop hook: reconcile the index with HEAD after every tick."""
        self.reconcile_index_with_revision(source="pull_loop")

    def current_revision(self, *, strict: bool = False) -> str | None:
        """Return the vault's current revision.

        Args:
            strict: Raise when the revision cannot be read, instead of
                answering ``None``.

        Returns:
            The revision, or ``None`` for a vault that keeps no
            history or holds no revision yet, or, unless *strict*, when it
            cannot be read.

        Raises:
            subprocess.CalledProcessError: When *strict* and git cannot read it.
            OSError: When *strict* and git cannot be run.
        """
        try:
            return self._git_strategy.current_revision(self._source_dir) or None
        except NoHistoryError:
            # Not a failed read: there is no revision, and nothing to log.
            return None
        except (subprocess.CalledProcessError, FileNotFoundError, OSError):
            if strict:
                raise
            logger.debug("git_head_unreadable path=%s", self._source_dir, exc_info=True)
            return None

    def reconcile_index_with_revision(self, *, source: str) -> ReconcileOutcome:
        """Reindex when the index does not yet reflect the current revision.

        Level-triggered (#1532): a reindex lost after a pull (the index still
        building, a writer error, a pull reported as not applied although
        HEAD advanced) is retried by the next call instead of waiting for the
        next pull that moves HEAD.  Called by the pull loop on every tick, by
        webhook deliveries and by the ``sync_now`` tool.

        Args:
            source: Which caller asked, for the log line.

        Returns:
            What happened; for a vault that keeps no history,
            ``"current"``, or ``"deferred"`` while a reindex handed to
            :meth:`adopt_boot_reindex` is still running.
        """
        return self._head_reconciler.reconcile(source=source)

    def adopt_boot_reindex(self, pending: Future[Any], head: str | None) -> None:
        """Count the submitted boot reindex as the reconcile of *head*.

        Reconciles defer until it finishes rather than pausing writes behind
        it and scanning twice; *head* is recorded once it succeeds.

        Args:
            pending: The boot reindex returned by ``reindex_async()``.
            head: The HEAD left by the startup sync, which it covers.
        """
        self._head_reconciler.adopt_pending_reindex(pending, head)

    def mark_index_reconciled(self, head: str | None) -> None:
        """Record that the index reflects *head* without reindexing.

        Used by the server's startup once the boot reindex has covered the
        tree at *head*, or when that reindex is disabled by configuration.

        Args:
            head: The HEAD the index reflects.
        """
        self._head_reconciler.mark_reconciled(head)

    @property
    def is_managed(self) -> bool:
        """Whether the vault is a copy of a remote that the vault itself keeps.

        Such a vault made its copy from the remote it was given, so pulling
        and pushing on request always has a remote to work with.
        """
        return self._git_strategy.is_managed

    def sync_health(self) -> SyncHealth | None:
        """Report changes that are not recorded or do not reach the remote.

        Returns:
            What is wrong, as last observed, or ``None`` when there is
            nothing to report. It never waits for a pull or push under way.
        """
        store = self._git_strategy
        return store.sync_health() if isinstance(store, SyncHealthReporter) else None

    @property
    def synchronizes(self) -> bool:
        """Whether the vault exchanges revisions with other copies of it.

        ``False`` also for a store that does not say when it last did.
        """
        store = self._git_strategy
        return isinstance(store, SyncTimeReporter) and store.synchronizes

    @property
    def last_synchronized(self) -> datetime | None:
        """When the vault last held all its other copies had published, in UTC.

        It stands still while the other copies cannot be reached. The vault's
        own unpublished revisions do not count against it; :meth:`sync_health`
        reports those. ``None`` until the vault has synchronized since it was
        opened, and on a vault that does not synchronize.
        """
        store = self._git_strategy
        return store.last_synchronized if isinstance(store, SyncTimeReporter) else None

    def force_push(self, *, dry_run: bool = False) -> PushResult:
        """Push the vault's own revisions to the remote now, and wait for it.

        Args:
            dry_run: Push nothing and do not contact the remote. Whether the
                remote would accept a push cannot be previewed, so the result
                says no more than that.

        Returns:
            What the push did. A vault without history has nothing to push:
            its result is not applied and says so.
        """
        return self._git_strategy.force_push(dry_run=dry_run)

    def force_pull(self, *, dry_run: bool = False) -> PullResult:
        """Pull from the git remote synchronously.

        Thin public facade over :meth:`~markdown_vault_core.git.Syncer.force_pull`
        used by the webhook handler and the ``sync_now`` tool so the store
        stays an implementation detail. It does not refresh the index:
        :meth:`reconcile_index_with_revision` does.

        The strategy self-quiesces around its own merge: it pauses new writes
        (via the :meth:`pause_writes` callable wired in :meth:`__init__` through
        ``set_write_quiescer``) and drains the deferred-commit queue before the
        merge, so a write that landed just before the pull is committed first
        and the merge runs on a clean tree (#571). This facade therefore no
        longer wraps ``pause_writes`` itself.

        Args:
            dry_run: Report what a pull would do without changing the vault.

        Returns:
            :class:`~markdown_vault_core.git.PullResult` from the strategy. A
            vault built without a store has no copy to pull from: its result
            is not applied and carries the outcome ``"pull_disabled"``.
        """
        # The strategy now self-quiesces (pause + drain) around the merge (#571),
        # so the previous outer pause_writes() wrap here is redundant.
        return self._git_strategy.force_pull(dry_run=dry_run)

    def retry_pending_push(self) -> None:
        """Push what a write left pending, after a webhook delivery's pull.

        Thin public facade over
        :meth:`~markdown_vault_core.git.Syncer.retry_pending_push`, called by
        the webhook handler after :meth:`force_pull` (#2506).  A vault that
        syncs by webhook with the periodic pull off has no other moment at
        which a push the remote rejected as behind is tried again before
        the next write.  It does nothing when no push is pending, when
        pushing is off, or when the vault keeps no history.
        """
        self._git_strategy.retry_pending_push()

    def stop(self) -> None:
        """Stop background tasks (e.g. git pull loop) without closing the vault.

        Safe to call multiple times.  A no-op if no pull loop was started.
        The SQLite connection and write callback remain open; only the pull
        loop thread is signalled to stop.
        """
        self._git_strategy.stop()

    def close(self) -> None:
        """Release what the vault opened.

        Stops the pull loop :meth:`start` started, drains the index writer
        (deferred embeddings included) and the pending write callbacks,
        then closes the stores. A writer job still running after the drain
        timeout keeps the keyword index and the vector store open: closing
        either would cut the job's writes short (#1896). They then keep
        their connections and writer locks until the job ends and they are
        collected, or the process exits, and ``index_close_skipped`` is
        logged. A later ``close()`` closes them once the job has ended. The
        collaborators passed to the constructor (``git_strategy``,
        ``on_write``, ``embedding_provider``, ``summarizer``) belong to
        whoever built them and are not closed here (#1765): close them
        after the vault, so a flushed push follows the drained commits. The
        store a vault built for itself, having been given none, is the
        vault's and is closed here (#2504).
        """
        # 0. Stop the pull loop start() launched: its ticks call back into
        # this vault, and the strategy object itself stays its owner's (#1765).
        self.stop()

        # 1. Close the coordinator: it closes the single-owner IndexWriter,
        # draining pending jobs, and reports whether the worker stopped.
        # Must precede the store closes below — the drain writes to both
        # (#576, #1896).  The hasattr guard covers __init__ failing before
        # _coordinator was set.
        writer_stopped = True
        if hasattr(self, "_coordinator"):
            writer_stopped = self._coordinator.close(timeout=_WRITER_DRAIN_TIMEOUT_S)

        # 2. Deferred embedding updates are flushed by the IndexWriter
        # before it stops; no further flush needed here (#559).

        # 3. Drain the write-callback queue (git commits). The callback
        # itself is its owner's to close (#1765).
        self._write_callback.close(timeout=30.0)
        if self._owns_store:
            self._git_strategy.close()

        if not writer_stopped:
            # Leave both stores to the job still writing to them (#1896).
            logger.warning(
                "index_close_skipped reason=writer_running db_path=%s timeout_s=%s",
                self._index_path,
                _WRITER_DRAIN_TIMEOUT_S,
            )
            return

        # Close the vector store the vault opened; it persists what is
        # pending. An injected store is its owner's (#1765, #1777).
        if hasattr(self, "_vector_slot"):
            self._vector_slot.close()

        # 4. Close SQLite.
        self._fts.close()

    # ------------------------------------------------------------------
    # Indexing readiness (issue #525)
    # ------------------------------------------------------------------

    def _require_built(self) -> None:
        """Raise :exc:`IndexUnavailableError` if :meth:`IndexFacet.build_index` has not run."""
        self._coordinator.require_built()

    @property
    def _vectors(self) -> EmbeddingStore | None:
        """The open vector store, or ``None`` (a test hook)."""
        return self._vector_slot.current()

    @_vectors.setter
    def _vectors(self, value: EmbeddingStore | None) -> None:
        self._vector_slot.replace(value)
