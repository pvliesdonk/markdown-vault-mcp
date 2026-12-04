"""Index build, reindex, and deferred FTS-refresh manager.

Handles FTS index construction and incremental reindexing via
:class:`~markdown_vault_mcp.tracker.ChangeTracker` — all with dependency
injection and no back-reference to :class:`Vault`. The vector-embedding
lifecycle (cold build, convergence, inline embedding, deferred flush,
status) lives in the composed
:class:`~markdown_vault_mcp.managers.embeddings.EmbeddingsManager`
(#1157); :class:`IndexManager` keeps thin delegations so callers see one
unchanged surface.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import yaml

from markdown_vault_mcp._path_policy import is_canonical_vault_path, real_vault_path
from markdown_vault_mcp.embed_text import EmbedTextBuilder
from markdown_vault_mcp.fts_index import (
    INDEX_SEMANTICS_VERSION,
    ChunkingMeta,
    should_optimize,
)
from markdown_vault_mcp.hashing import compute_file_hash
from markdown_vault_mcp.interfaces import ListsNoteStates
from markdown_vault_mcp.managers.embeddings import (
    _EMBED_KEPT,
    _EMBEDDING_BATCH_SIZE,
    EmbeddingsManager,
)
from markdown_vault_mcp.okf import is_okf_reserved_file
from markdown_vault_mcp.scanner import (
    CategorizedSkip,
    parse_note,
    parse_note_categorized,
    scan_directory,
)
from markdown_vault_mcp.source_probe import holds_entries
from markdown_vault_mcp.tracker import is_under, unread_prefixes
from markdown_vault_mcp.types import (
    IndexStats,
    ParsedNote,
    ReindexResult,
    SkippedFile,
)
from markdown_vault_mcp.utils import (
    canonical_attachment_extensions,
    effective_attachment_extensions,
    is_note,
    is_path_excluded,
)
from markdown_vault_mcp.utils.fs import (
    closed_by,
    could_be_regular_file,
    is_regular_file,
    iter_markdown_files,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from pathlib import Path

    from markdown_vault_mcp.interfaces import EmbeddingStore, KeywordGraphIndex
    from markdown_vault_mcp.managers._vector_slot import VectorStoreSlot
    from markdown_vault_mcp.providers import EmbeddingProvider
    from markdown_vault_mcp.scanner import ChunkStrategy
    from markdown_vault_mcp.tracker import ChangeTracker

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    """Return the current time in UTC; a seam for tests."""
    return datetime.now(UTC)


# Wall-clock gap between mid-pass ``state.json`` snapshots during a reindex.
# Without them an interrupted pass — a short-lived MCP client exiting while
# the boot reindex runs — restarts from the last COMPLETED pass and redoes
# every note it had already committed (#1535). Time-based rather than
# note-count-based because note sizes vary by orders of magnitude. ``0.0``
# checkpoints after every note, which is how the tests exercise it. The
# value trades measured cost against restart latency: at a benchmarked
# ~119 ms per checkpoint on a 25k-note vault, 30s is about 0.4% overhead
# while halving the worst-case redone upsert work versus 60s.
_CHECKPOINT_INTERVAL_S = 30.0


@dataclass
class _KeptRows:
    """Rows a build kept under directories its walk could not read."""

    notes: list[ParsedNote] = field(default_factory=list)
    skip_reasons: dict[str, dict[str, str]] = field(default_factory=dict)


@dataclass
class _ScanResult:
    """What a build's scan left: thin note states, counts and walk errors."""

    notes: list[ParsedNote] = field(default_factory=list)
    chunks: int = 0
    errored: int = 0
    walk_errors: list[OSError] = field(default_factory=list)


def _unhashed_state_note(row: dict[str, Any]) -> ParsedNote:
    """A tracker-state note for a kept row, hash-less so it re-parses (#1929)."""
    return ParsedNote(
        path=row["path"],
        frontmatter={},
        title=row["title"],
        chunks=[],
        content_hash="",
        modified_at=row["modified_at"],
    )


class IndexManager:
    """Manages index building and reindexing; composes the embedding lifecycle.

    The vector-embedding lifecycle lives in the composed
    :class:`~markdown_vault_mcp.managers.embeddings.EmbeddingsManager`
    (#1157); the embedding-related constructor arguments below are forwarded
    to it, and thin delegations (:meth:`build_embeddings`,
    :meth:`embeddings_status`, :meth:`flush_dirty_embeddings`) keep this
    class's public surface unchanged.

    Args:
        fts: The FTS index to populate and query.
        tracker: Hash-based change tracker for incremental reindexing.
        source_dir: Absolute path to the vault root directory.
        embeddings_path: Base path of the embedding store's files.
            ``None`` keeps the vectors in memory (#1708).
        embedding_provider: Provider used to generate embeddings.
        chunk_strategy: Strategy for splitting documents into chunks.
        exclude_patterns: Glob patterns for paths to exclude from indexing.
        required_frontmatter: If provided, documents missing any listed
            field are excluded from the index entirely.
        indexed_frontmatter_fields: Frontmatter keys promoted to the
            ``document_tags`` table for structured filtering.
        embed_model_name: Embedding model name in force at build time, or
            ``None`` when no provider is configured. Recorded into FTS meta
            after a successful build so a later warm-restart can detect a
            model change (#649).
        max_chunk_chars_override: The explicit operator char-cap override in
            force at build time, or ``None`` when the cap was derived from the
            model context. Recorded into FTS meta alongside the model as a
            stable warm-restart key (#649).
        title_field: Frontmatter key consulted first when resolving document
            titles; threaded to every ``parse_note``/``scan_directory`` call
            and recorded into FTS meta as a warm-restart key.
        attachment_extensions: Configured attachment allowlist (``None`` =
            the default set). Link extraction consults it to tell a reference
            naming an attachment from one naming a note (#1333), so it is
            threaded to every parse call and recorded into FTS meta as a
            warm-restart key.
        embed_text_builder: Shared
            :class:`~markdown_vault_mcp.embed_text.EmbedTextBuilder` used at
            every embedding site so hot, cold, converge, and flush paths all
            produce identical embedding input. ``None`` constructs the
            default (v1 no-op) builder.
        embedding_batch_size: Maximum number of chunk texts sent to the
            embedding provider per call in the cold-build, convergence, and
            inline-reindex paths. Defaults to the module constant
            ``_EMBEDDING_BATCH_SIZE``.
        vector_slot: Passed to ``EmbeddingsManager``: the vault's vector store.
        okf_admission_active: Current effective OKF state, if applicable.
        scratch_dir: Directory for full-build scratch; ``None`` uses the temporary directory.
    """

    def __init__(
        self,
        fts: KeywordGraphIndex,
        tracker: ChangeTracker,
        source_dir: Path,
        *,
        embeddings_path: Path | None = None,
        embedding_provider: EmbeddingProvider | None = None,
        chunk_strategy: ChunkStrategy,
        exclude_patterns: list[str] | None = None,
        required_frontmatter: list[str] | None = None,
        indexed_frontmatter_fields: list[str] | None = None,
        embed_model_name: str | None = None,
        max_chunk_chars_override: int | None = None,
        title_field: str = "title",
        attachment_extensions: Sequence[str] | None = None,
        embed_text_builder: EmbedTextBuilder | None = None,
        embedding_batch_size: int = _EMBEDDING_BATCH_SIZE,
        vector_slot: VectorStoreSlot | None = None,
        okf_admission_active: Callable[[], bool | None] | None = None,
        scratch_dir: Path | None = None,
    ) -> None:
        self._fts = fts
        self._tracker = tracker
        self._source_dir = source_dir
        self._chunk_strategy = chunk_strategy
        self._exclude_patterns = exclude_patterns
        self._okf_admission_active = okf_admission_active
        self._required_frontmatter = required_frontmatter
        self._memory_exempt: bool | None = None
        self._indexed_frontmatter_fields: list[str] = indexed_frontmatter_fields or []
        # Chunking provenance recorded into FTS meta after a successful build
        # (#649): the shared chunker's char cap derives from the embedding
        # model (or an explicit override), so a change to either stable input
        # invalidates FTS chunk boundaries.
        self._embed_model_name = embed_model_name
        self._max_chunk_chars_override = max_chunk_chars_override
        self._title_field = title_field
        self._attachment_extensions = effective_attachment_extensions(
            attachment_extensions
        )
        self._embed_builder = embed_text_builder or EmbedTextBuilder()
        # Whether the last pass found an empty vault folder (#1791).
        self._vault_root_empty = False
        # When skip status first fell behind the index, until a scan (#2616).
        self._skip_status_stale_since: str | None = None
        # Composed vector-lifecycle collaborator (#1157). The shared path
        # helpers are injected as callables (per the #736 precedent) so the
        # exclusion and discovery semantics stay defined here.
        self._embeddings = EmbeddingsManager(
            fts=fts,
            source_dir=source_dir,
            embeddings_path=embeddings_path,
            embedding_provider=embedding_provider,
            embed_text_builder=self._embed_builder,
            embedding_batch_size=embedding_batch_size,
            is_path_excluded=self._is_vector_excluded,
            vector_slot=vector_slot,
            scratch_dir=scratch_dir,
        )

    @property
    def chunking_meta(self) -> ChunkingMeta:
        """Return the canonical provenance of this manager's build inputs.

        The build writer and the vault's warm-start comparison both consume
        this representation, so field lists and attachment settings are not
        rendered independently at the two sites.

        Returns:
            Stable build inputs in the existing stored representation.
        """
        return ChunkingMeta(
            model=self._embed_model_name,
            max_chunk_chars_override=self._max_chunk_chars_override,
            title_field=self._title_field,
            searchable_fields=",".join(self._embed_builder.searchable_fields),
            indexed_frontmatter_fields=",".join(self._indexed_frontmatter_fields),
            semantics_version=INDEX_SEMANTICS_VERSION,
            attachment_extensions=canonical_attachment_extensions(
                self._attachment_extensions
            ),
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _is_path_excluded(self, path: str) -> bool:
        """Check whether *path* matches any configured exclude pattern.

        Args:
            path: Relative POSIX path string.

        Returns:
            ``True`` if the path matches any pattern in
            ``self._exclude_patterns``.
        """
        return is_path_excluded(path, self._exclude_patterns)

    def _is_vector_excluded(self, path: str) -> bool:
        """Whether a path's vectors go once it has no keyword rows.

        An excluded path, or one whose real location the server does not
        serve: a link into a closed folder, whose file is still there
        (#2602). The vector reconciler asks only about paths with no keyword
        rows.

        Args:
            path: Relative POSIX path string.

        Returns:
            ``True`` when the vectors of *path* are to be removed.
        """
        return self._is_path_excluded(path) or self._closed_by_location(path)

    def _closed_by_location(self, path: str) -> bool:
        """Whether *path*'s real location is one the server does not serve."""
        real = real_vault_path(self._source_dir, path)
        return real is not None and closed_by(real, self._exclude_patterns)

    def _discover_indexable_candidates(
        self, *, on_walk_error: Callable[[OSError], None] | None = None
    ) -> list[tuple[Path, str]]:
        """Discover markdown files eligible for indexing, with relative paths.

        Applies the per-file :meth:`_is_path_excluded` filter as the correctness
        layer: ``iter_markdown_files`` prunes only directory-shaped exclude
        patterns, so a file-shaped exclude (such as ``notes/*`` or ``*.draft.md``)
        still needs the per-file check. Excluded files are therefore invisible
        everywhere — neither skip-counted nor recorded in ``skipped_state``
        (#257/#832) — matching ``detect_changes``. Non-files (such as broken
        symlinks) are dropped; a path whose stat is refused is kept as a
        candidate, so its read decides rather than a silent drop (#1625).

        Returns:
            ``(absolute_path, relative_posix_path)`` pairs for non-excluded
            files, in discovery order.
        """
        candidates: list[tuple[Path, str]] = []
        for abs_path in iter_markdown_files(
            self._source_dir,
            self._exclude_patterns,
            on_error=on_walk_error,
        ):
            if not could_be_regular_file(abs_path):
                continue
            # iter_markdown_files yields paths built as source_dir / rel, so
            # relative_to always succeeds (no outside-source_dir guard needed).
            rel_str = abs_path.relative_to(self._source_dir).as_posix()
            if self._is_path_excluded(rel_str):
                continue
            candidates.append((abs_path, rel_str))
        return candidates

    def _embed_note_inline(self, vectors: EmbeddingStore, note: ParsedNote) -> int:
        """Embed one changed note's chunks inline, resiliently (#930).

        Thin delegation to
        :meth:`~markdown_vault_mcp.managers.embeddings.EmbeddingsManager._embed_note_inline`
        (#1157); see there for the full contract.

        Args:
            vectors: The store to write.
            note: The parsed note whose chunks to (re-)embed.

        Returns:
            ``_EMBED_OK`` or ``_EMBED_KEPT``, the disposition codes defined
            in ``managers/embeddings.py``.
        """
        return self._embeddings._embed_note_inline(vectors, note)

    # ------------------------------------------------------------------
    # Shared indexing helpers
    # ------------------------------------------------------------------

    def _record_skip_hash(
        self,
        skipped: dict[str, str],
        rel_path: str,
        abs_path: Path,
        *,
        event: str,
        surfaced: bool,
    ) -> bool:
        """Record ``compute_file_hash(abs_path)`` into ``skipped[rel_path]``.

        The shared hash-or-retry policy behind skip recording (#775/#802):
        an ``OSError`` is possibly transient, so nothing is recorded and the
        next scan retries the file. When the skip was already *surfaced*
        (a reason was recorded for it), the drop is logged at WARNING so
        the transient loss is observable rather than silent (#802);
        otherwise at DEBUG.

        Args:
            skipped: Target ``{rel_path: content_hash}`` map (mutated).
            rel_path: Vault-relative path of the skipped file.
            abs_path: Absolute path to hash.
            event: Log event prefix (``"build_index"`` / ``"reindex"``).
            surfaced: Whether a skip reason was already recorded for it.

        Returns:
            ``True`` when the hash was recorded, ``False`` on ``OSError``.
        """
        try:
            skipped[rel_path] = compute_file_hash(abs_path)
        except OSError as exc:
            if surfaced:
                logger.warning(
                    "skip_hash_dropped phase=%s path=%s err=%s", event, rel_path, exc
                )
            else:
                logger.debug(
                    "skip_hash_failed phase=%s path=%s err=%s", event, rel_path, exc
                )
            return False
        return True

    def _tombstone_skip(
        self,
        skip: SkippedFile,
        abs_path: Path,
        *,
        content_hash: str | None = None,
        retry_on_error: bool = False,
    ) -> bool:
        """Record a surfaced skip as an FTS tombstone row (#1129).

        The single skip-recording choke point shared by all three pipelines
        (:meth:`build_index`, :meth:`reindex`, :meth:`process_dirty_paths`),
        so the hash/mtime provenance is computed consistently with
        :meth:`_record_skip_hash`: a transient ``OSError`` while reading the
        file records nothing — the file retries on the next scan, matching
        the tracker's transient policy. Any pre-existing row for the path
        (a stale live row included) is replaced inside the upsert.

        Args:
            skip: The surfaced skip to record.
            abs_path: Absolute path of the skipped file, hashed/stat'ed when
                *content_hash* needs computing.
            content_hash: Hash of the exact bytes that were evaluated, when
                the caller already has it (avoids a second, raceable read).
            retry_on_error: Propagate read failures so dirty-path jobs retain
                their snapshot for retry instead of reporting stale rows as fresh.
        """
        try:
            if content_hash is None:
                content_hash = compute_file_hash(abs_path)
            modified_at = abs_path.stat().st_mtime
        except OSError as exc:
            logger.debug("tombstone_skip_read_failed path=%s err=%s", skip.path, exc)
            if retry_on_error:
                raise
            return False
        self._fts.upsert_tombstone(
            skip, content_hash=content_hash, modified_at=modified_at
        )
        return True

    @property
    def vault_root_empty(self) -> bool:
        """Whether the last non-forced build or reindex was refused for an empty vault folder (#1791).

        Every non-forced pass sets it afresh, so one that finds the folder
        populated again clears it; a forced build clears it too; a warm
        start, which never reaches this manager, leaves it as it was.
        """
        return self._vault_root_empty

    @property
    def skip_status_stale_since(self) -> str | None:
        """When :meth:`skipped_files` stopped being current, or ``None`` while it is (#2616).

        A UTC ISO 8601 timestamp, set by the first incremental refresh that
        could not read or save the tracker's skip status, or the first build
        or reindex that could not save tracker state (#2617), kept by later
        failures and cleared once a build or reindex that read every folder
        has saved tracker state.
        Held in memory only: a restart starts it at ``None``.
        """
        return self._skip_status_stale_since

    def _mark_skip_status_stale(self) -> None:
        """Record that skip status fell behind, keeping the first time it did."""
        if self._skip_status_stale_since is None:
            self._skip_status_stale_since = _utc_now().isoformat(timespec="seconds")

    def _refuse_empty_root(self) -> bool:
        """Whether this pass must change nothing because the vault folder is empty.

        A folder with no entries at all, while the keyword index holds
        documents (tombstones included), is what an unmounted volume or an
        empty bind mount looks like: the pass is *unavailable*, so nothing is
        removed and the tracker keeps its state (#1791, #1505). A forced
        rebuild, the deliberate "I emptied it", never asks: it wipes every row
        outside the directories its walk could not read, so a root it could
        not read at all keeps every row (#1929).

        Returns:
            ``True`` when the pass is refused, after one WARNING.
        """
        self._vault_root_empty = self._fts.has_documents() and not holds_entries(
            self._source_dir
        )
        if not self._vault_root_empty:
            return False
        logger.warning(
            "vault_root_empty_removals_refused indexed=%d",
            self._fts.count_documents(),
        )
        return True

    def _save_scan_state(
        self,
        scan: str,
        notes: list[ParsedNote],
        *,
        skipped: dict[str, str],
        skip_reasons: dict[str, dict[str, str]],
        walk_complete: bool,
    ) -> bool:
        """Save a completed scan's tracker state; a failed save keeps the scan (#2617).

        The index the scan built stays live either way. An ``OSError`` from
        the state file (disk full, permissions, a read-only filesystem) is
        logged at WARNING and marks skip status stale, so
        :meth:`skipped_files` keeps the last saved registry and the next
        scan compares the vault against the last saved baseline. Any other
        exception propagates.

        Args:
            scan: ``"build_index"`` or ``"reindex"``, for the log record.
            notes: The notes forming the new indexed state.
            skipped: The skipped paths this scan recorded.
            skip_reasons: The surfaced skip reasons this scan recorded.
            walk_complete: Whether the walk read every folder; only then does
                a successful save bring skip status current.

        Returns:
            Whether the state was saved; tombstones follow the registry only
            when it was.
        """
        try:
            self._tracker.update_state(
                notes, skipped=skipped, skip_reasons=skip_reasons
            )
        except OSError as exc:
            logger.warning(
                "tracker_state_save_failed scan=%s err=%s outcome=status_not_updated",
                scan,
                exc,
            )
            self._mark_skip_status_stale()
            return False
        # A folder the walk could not read keeps its old skip entries.
        if walk_complete:
            self._skip_status_stale_since = None
        return True

    def _sync_tombstones(self) -> list[str]:
        """Drop tombstone rows whose skip left the tracker registry (#1129).

        The tracker's ``skip_reasons`` map stays authoritative for what is
        currently skipped; tombstones mirror it in the FTS index. A skipped
        file that is deleted from disk (or newly excluded) leaves the
        registry silently on the next scan — it was never indexed, so no
        ``deleted`` event fires — and its tombstone must not linger as a
        phantom candidate. Called only after ``update_state`` saved, so the
        re-read registry reflects this pass; against an unsaved one it would
        drop the tombstones the pass just wrote (#2617).

        Returns:
            The dropped paths: their notes were deleted, renamed away or
            excluded, so the vectors a tombstone kept go too (#1505).
        """
        reasons = self._tracker.skip_reasons()
        dropped: list[str] = []
        for row in self._fts.list_tombstones():
            if row["path"] not in reasons:
                self._fts.delete_by_path(row["path"])
                dropped.append(row["path"])
        return dropped

    def _build_state_rows(self) -> list[dict[str, Any]]:
        """Read live notes' build state, frontmatter-free where the index can (#1938)."""
        if isinstance(self._fts, ListsNoteStates):
            return self._fts.list_note_states()
        return self._fts.list_notes()

    def _wipe_for_rebuild(
        self, keep: tuple[str, ...], *, spare: set[str], force: bool
    ) -> _KeptRows:
        """Delete every row the build did not rewrite, sparing unread folders (#1929).

        A directory the walk could not read is not an authoritative absence
        (#1625, #1785): the notes and tombstones under it keep their rows,
        and with them their vectors, until a walk can read them again.

        Args:
            keep: Prefixes from :func:`~markdown_vault_mcp.tracker.unread_prefixes`.
            spare: Parsed paths already attempted by this build. Their rows
                must survive this final sweep, including prior rows kept
                after a non-forced upsert failed (#1965).
            force: Whether excluded rows are deleted here too. Non-forced
                builds leave them to the purge that also removes vectors.

        Returns:
            The kept notes, as hash-less tracker-state notes, and the kept
            tombstones' skip reasons.
        """
        kept = _KeptRows()
        for row in self._build_state_rows():
            if self._spared(row["path"], spare, force=force):
                continue
            if is_under(row["path"], keep):
                kept.notes.append(_unhashed_state_note(row))
            else:
                self._fts.delete_by_path(row["path"])
        # The state rows are live-only, so tombstones need their own wipe;
        # the scan re-creates one per still-skipped candidate.
        for row in self._fts.list_tombstones():
            if is_under(row["path"], keep):
                kept.skip_reasons[row["path"]] = {
                    "category": row["skip_category"],
                    "detail": row["skip_detail"],
                }
            else:
                self._fts.delete_by_path(row["path"])
        if kept.notes or kept.skip_reasons:
            logger.warning(
                "build_index_kept_unread documents=%d tombstones=%d",
                len(kept.notes),
                len(kept.skip_reasons),
            )
        return kept

    def _spared(self, path: str, rewritten: set[str], *, force: bool) -> bool:
        """Whether the final build sweep leaves *path*'s row in place (#1965).

        Parsed paths have already been attempted. In a non-forced build an
        excluded note is left to the purge, which removes its vectors too.
        """
        return path in rewritten or (not force and self._is_path_excluded(path))

    def _state_notes_from_index(self) -> list[ParsedNote]:
        """Build tracker-state notes from the index's current contents.

        The FTS index is the ground truth for what has actually been
        persisted: per-document upserts each commit, so a note already
        re-indexed this pass carries its new hash while one not yet reached
        still carries its old one. Both the mid-pass checkpoint and the
        closing state write snapshot exactly that, which is what makes an
        interrupted pass resumable rather than restart-from-zero (#1535).

        Returns:
            One hash-carrying :class:`ParsedNote` per indexed document.
        """
        return [
            ParsedNote(
                path=r["path"],
                frontmatter={},
                title=r["title"],
                chunks=[],
                content_hash=r["content_hash"],
                modified_at=r["modified_at"],
            )
            for r in self._fts.list_notes()
        ]

    def _purge_stale_excluded(
        self,
        vectors: EmbeddingStore | None,
        *,
        keep_paths: set[str] | None = None,
    ) -> tuple[int, EmbeddingStore | None]:
        """Delete indexed rows that now match ``exclude_patterns`` (#255).

        Shared by :meth:`build_index` and :meth:`reindex`, carrying the
        embedding-leak invariant (#255/#257): a purged document leaves both
        the FTS index and the vector sidecar. Stale rows are identified
        BEFORE force-loading the vector sidecar — exclude_patterns is
        non-empty on every default-configured vault now (the derived
        conventions-file patterns), so an unconditional load would defeat
        lazy vector loading (and, on the reindex path, flip the per-note
        loop into inline embedding, changing provider-failure semantics
        from converge-and-skip to raise; see test_embedding_convergence).

        Persisting the vector index, logging, and FTS optimize accounting
        stay with the callers — they deliberately differ between the two
        pipelines.

        Args:
            vectors: The currently-loaded vector index handle, or ``None``.
            keep_paths: Paths (re)indexed this pass — never purged, even
                when they match a pattern (:meth:`build_index` passes the
                fresh scan result).

        Returns:
            Tuple ``(purged_count, vectors)``; *vectors* may have been
            lazily loaded, so callers must adopt the returned handle.
        """
        if not self._exclude_patterns:
            return 0, vectors
        stale_paths = [
            row["path"]
            for row in self._build_state_rows()
            if (keep_paths is None or row["path"] not in keep_paths)
            and self._is_path_excluded(row["path"])
        ]
        return self._purge_paths(stale_paths, vectors)

    def _purge_non_canonical(
        self, vectors: EmbeddingStore | None
    ) -> tuple[int, EmbeddingStore | None]:
        """Delete rows stored under a spelling no client can send any more (#2605).

        An earlier release indexed a client's write under the path as sent,
        so ``sub/../z.md`` held a row of its own beside the scan's ``z.md``.
        Such a row never enters tracker state, so no change detection ever
        reports it deleted; this pass is what removes it, with its vectors.

        Args:
            vectors: The currently-loaded vector index handle, or ``None``.

        Returns:
            Tuple ``(purged_count, vectors)``, as :meth:`_purge_stale_excluded`.
        """
        stale_paths = [
            row["path"]
            for row in self._build_state_rows()
            if not is_canonical_vault_path(row["path"])
        ]
        return self._purge_paths(stale_paths, vectors)

    def _purge_paths(
        self, stale_paths: list[str], vectors: EmbeddingStore | None
    ) -> tuple[int, EmbeddingStore | None]:
        """Delete *stale_paths* from the index and the vector store.

        Args:
            stale_paths: Indexed paths to remove.
            vectors: The currently-loaded vector index handle, or ``None``.

        Returns:
            Tuple ``(purged_count, vectors)``; *vectors* may have been
            lazily loaded, so callers must adopt the returned handle.
        """
        if stale_paths and vectors is None:
            # Opened if need be; None for a store never built, one of another
            # model (#1778) or while an import defers vectors (#1505).
            vectors = self._embeddings.store_for_purge()

        for stale_path in stale_paths:
            self._fts.delete_by_path(stale_path)
        if vectors is not None and stale_paths:
            # The reconciler removes each with the token it observes (#1785).
            self._embeddings.reconcile_paths(vectors, stale_paths, site="purge")
        return len(stale_paths), vectors

    # ------------------------------------------------------------------
    # Index building
    # ------------------------------------------------------------------

    def _index_build_note(
        self, note: ParsedNote, *, force: bool
    ) -> tuple[ParsedNote, int, bool]:
        """Write one parsed note, retaining only its thin tracker state."""
        state = _unhashed_state_note(
            {"path": note.path, "title": note.title, "modified_at": note.modified_at}
        )
        try:
            chunks = self._fts.upsert_note(note)
        except sqlite3.OperationalError:
            # Database-level failures must fail the build, not become a
            # successful-looking IndexStats after a per-note warning.
            raise
        except Exception:
            logger.warning("build_index_index_failed path=%s", note.path, exc_info=True)
            if force:
                # The failed upsert rolled back, leaving the prior row; a
                # forced build keeps no row it could not rewrite.
                self._fts.delete_by_path(note.path)
            return state, 0, True
        return replace(state, content_hash=note.content_hash), chunks, False

    def _scan_and_index(
        self,
        *,
        force: bool,
        on_skip: Callable[[SkippedFile], None],
        exempt: bool | None,
    ) -> _ScanResult:
        """Index each note as the scan yields it, keeping only its state (#1938)."""
        result = _ScanResult()
        for note in scan_directory(
            self._source_dir,
            required_frontmatter=self._required_frontmatter,
            chunk_strategy=self._chunk_strategy,
            exclude_patterns=self._exclude_patterns,
            on_skip=on_skip,
            title_field=self._title_field,
            attachment_extensions=self._attachment_extensions,
            on_walk_error=result.walk_errors.append,
            exempt_required_frontmatter=is_okf_reserved_file if exempt else None,
        ):
            state, chunks, failed = self._index_build_note(note, force=force)
            result.notes.append(state)
            result.chunks += chunks
            result.errored += failed
            del note
        for exc in result.walk_errors:
            # Not swallowed (#1785): an unreadable directory makes the scan
            # incomplete, and the build says so instead of claiming a full one.
            logger.warning(
                "build_index_walk_incomplete dir=%s err=%s", exc.filename, exc
            )
        return result

    def build_index(self, *, force: bool = False) -> IndexStats:
        """Scan source_dir and build the FTS index.

        ``force=True`` drops all existing data and rebuilds from scratch,
        except the rows under a directory the walk could not read, which it
        keeps until a walk can (#1929). Without it, the notes the walk finds
        are rewritten in place and every other row is dropped the same way,
        so a note deleted since the last build leaves the index (#1965).
        A note that fails to index keeps an empty tracker hash so the next
        reindex retries it, even if its file has not changed (#1982).
        A tracker state file that cannot be saved does not fail the build:
        the index it built stays, the failure is logged and skip status is
        marked stale (#2617).
        Whether a build runs at all is the coordinator's warm-restart check.

        Note: the caller is responsible for setting any ``_index_built``
        flag after this method returns.

        Args:
            force: When ``True``, keep no old row the build does not rewrite,
                a readable note that fails to index included, sparing what
                the walk could not read.

        Returns:
            :class:`~markdown_vault_mcp.types.IndexStats` describing what
            was indexed.
        """
        exempt = self._admission_snapshot()
        if exempt is not None:
            self._store_exempt(None)
        self._tracker.clear_carries()
        if force:
            logger.info("build_index_force_rebuild")
            self._vault_root_empty = False

        # Checked before the walk: an empty folder has nothing to scan (#1791).
        if not force and self._refuse_empty_root():
            return IndexStats(
                documents_indexed=0, chunks_indexed=0, skipped=0, vault_root_empty=True
            )

        logger.info("build_index_scanning path=%s", self._source_dir)

        skip_reasons: dict[str, dict[str, str]] = {}
        skip_files: dict[str, SkippedFile] = {}

        def _collect_skip(sf: SkippedFile) -> None:
            skip_reasons[sf.path] = {"category": sf.category, "detail": sf.detail}
            skip_files[sf.path] = sf

        scan = self._scan_and_index(force=force, on_skip=_collect_skip, exempt=exempt)
        notes, total_chunks, errored = scan.notes, scan.chunks, scan.errored
        walk_errors = scan.walk_errors
        # Wait for complete unread-prefix evidence before pruning old rows.
        # Parsed paths have already been attempted: spare their fresh rows
        # and, without force, the old row of a failed replacement (#1965).
        indexed_paths = {note.path for note in notes}
        kept = self._wipe_for_rebuild(
            unread_prefixes(walk_errors, self._source_dir),
            spare=indexed_paths,
            force=force,
        )

        # Purge stale excluded docs from a persistent index that was built
        # before exclude_patterns were configured (upgrade scenario, #255).
        docs_before_purge = self._fts.count_documents()
        purged, vectors = self._purge_stale_excluded(
            self._embeddings._loaded_store(), keep_paths=indexed_paths
        )
        if purged and vectors is not None:
            vectors.checkpoint()

        # A bulk purge (e.g. exclude patterns newly configured on an
        # existing index, issue #255) leaves dead FTS5 segments behind;
        # merge them away when the purge crossed the optimize threshold.
        if should_optimize(purged, docs_before_purge):
            self._fts.optimize()

        # Count how many files were skipped (e.g. for required_frontmatter).
        # Discovery prunes excluded *subtrees* and then drops any remaining
        # excluded file via the per-file filter, so excluded files are invisible
        # everywhere — never skip-counted or recorded in skipped_state — matching
        # detect_changes and the "excluded files are invisible" contract
        # (#257/#832).
        candidates = self._discover_indexable_candidates()
        skipped = len(candidates) - len(notes)

        # Resolve vault-wide wikilinks now that all documents are indexed.
        self._fts.resolve_vault_wikilinks()

        # Record the surfaced skips (missing frontmatter, unparseable) in
        # tracker state too, so the first reindex() — including the boot
        # reconciliation pass after a cold build (#665) — does not re-report
        # them as added and re-log every skip.
        skipped_state: dict[str, str] = {}
        failed_skip = False
        for abs_path, rel_str in candidates:
            # A candidate that produced neither a note nor a surfaced skip
            # failed to read, possibly transiently: it stays unrecorded, as
            # parse_note_categorized requires, so the next scan parses it
            # (#2604).
            if rel_str in indexed_paths or rel_str not in skip_files:
                continue
            # A failed hash is possibly transient — left unrecorded so the
            # next scan retries the file (#802; see _record_skip_hash).
            recorded = self._record_skip_hash(
                skipped_state,
                rel_str,
                abs_path,
                event="build_index",
                surfaced=True,
            )
            # Surfaced skips are also recorded as FTS tombstone rows (#1129),
            # reusing the hash just computed so both records cover the same
            # bytes. A transient (unrecorded) hash tombstones nothing —
            # tracker and tombstone stay in lockstep.
            if (
                recorded
                and rel_str in skip_files
                and not self._tombstone_skip(
                    skip_files[rel_str],
                    abs_path,
                    content_hash=skipped_state[rel_str],
                )
                and exempt is not None
                and is_okf_reserved_file(rel_str)
            ):
                skipped_state.pop(rel_str, None)
                skip_reasons.pop(rel_str, None)
                failed_skip = True

        # Update tracker state so reindex() knows the baseline. Kept rows go in
        # with an empty hash, so the first scan that reads them re-parses them.
        skipped_state.update(dict.fromkeys(kept.skip_reasons, ""))
        if self._save_scan_state(
            "build_index",
            [*kept.notes, *notes],
            skipped=skipped_state,
            skip_reasons={**kept.skip_reasons, **skip_reasons},
            walk_complete=not walk_errors,
        ):
            self._sync_tombstones()

        if errored:
            logger.warning(
                "build_index_complete documents=%d chunks=%d skipped=%d errors=%d",
                len(notes) - errored,
                total_chunks,
                skipped,
                errored,
            )
        else:
            logger.info(
                "build_index_complete documents=%d chunks=%d skipped=%d",
                len(notes),
                total_chunks,
                skipped,
            )

        # Record the build provenance (model, char-cap override, curated
        # fields) so a later warm restart can reject the short-circuit on a
        # genuine option change (#649, #927). Paired with the completeness
        # sentinel the coordinator sets after this returns.
        meta = self.chunking_meta
        self._fts.set_chunking_meta(
            model=meta.model,
            max_chunk_chars_override=meta.max_chunk_chars_override,
            title_field=meta.title_field,
            searchable_fields=meta.searchable_fields,
            indexed_frontmatter_fields=meta.indexed_frontmatter_fields,
            attachment_extensions=meta.attachment_extensions,
        )
        if exempt is not None and not walk_errors and not errored and not failed_skip:
            self._store_exempt(exempt)
        self._embeddings.finish_vector_recovery()
        return IndexStats(
            documents_indexed=len(notes) - errored,
            chunks_indexed=total_chunks,
            skipped=max(skipped, 0),
            walk_complete=not walk_errors,
        )

    # ------------------------------------------------------------------
    # Incremental reindex
    # ------------------------------------------------------------------

    def _admission_snapshot(self) -> bool | None:
        return self._scope_or_last_good(self._okf_admission_active)

    def _scope_or_last_good(
        self, probe: Callable[[], bool | None] | None
    ) -> bool | None:
        """Read the scope; if it fails, keep the last confirmed admission or raise."""
        try:
            return probe() if probe is not None else None
        except OSError:
            kept = self._memory_exempt
            kept = self._stored_exempt() if kept is None else kept
            if kept is None:
                raise
            logger.warning("okf_scope_probe_failed retained=%s", kept)
            return kept

    def _stored_exempt(self) -> bool | None:
        getter = getattr(self._fts, "get_okf_admission_meta", None)
        return getter() if callable(getter) else None

    def _store_exempt(self, value: bool | None) -> None:
        setter = getattr(self._fts, "set_okf_admission_meta", None)
        if callable(setter):
            setter(value)
        self._memory_exempt = value

    def _stale_reserved(self, exempt: bool | None) -> set[str]:
        if exempt is None or exempt == self._stored_exempt():
            return set()
        rows = [*self._build_state_rows(), *self._fts.list_tombstones()]
        return {row["path"] for row in rows if is_okf_reserved_file(row["path"])}

    def _begin_admission_reindex(self) -> tuple[bool | None, set[str]]:
        """Capture admission and invalidate stale provenance before changing rows."""
        exempt = self._admission_snapshot()
        stale = self._stale_reserved(exempt)
        if exempt is not None and exempt != self._stored_exempt():
            self._store_exempt(None)
        return exempt, stale

    def _finish_admission_reindex(
        self, exempt: bool | None, pending: set[str], *, walk_complete: bool
    ) -> None:
        """Publish the snapshot only when all affected rows were resolved."""
        if pending:
            logger.warning(
                "okf_admission_reconcile_incomplete remaining=%d", len(pending)
            )
        elif exempt is not None and walk_complete:
            self._store_exempt(exempt)

    def reindex(self) -> ReindexResult:
        """Incrementally update the index based on file changes.

        Uses :class:`~markdown_vault_mcp.tracker.ChangeTracker` to detect
        which files have been added, modified, or deleted since the last
        scan.  Only changed files are re-parsed and re-indexed.  Files
        matching ``exclude_patterns`` are skipped, and any previously indexed
        documents that now match the patterns are purged, as are rows an
        earlier release stored under a non-canonical spelling (#2605).
        A tracker state file that cannot be saved does not fail the pass:
        its index changes stay, the failure is logged, skip status is marked
        stale, and the next pass compares the vault against the last saved
        state (a mid-pass checkpoint, if one was saved), so it repeats the
        changes that state does not record (#2617).

        Thread-safety: this method runs on the single-owner
        :class:`~markdown_vault_mcp.indexing.IndexWriter` thread (#559), so
        no internal lock is required.  Concurrent
        document mutations route through the writer's
        FIFO queue and serialise against this job.

        Returns:
            :class:`~markdown_vault_mcp.types.ReindexResult` with counts
            of changes applied.
        """
        # Phase 1: scan filesystem (read-only walk + hashing). Excluded
        # subtrees are filtered before hashing so they neither churn the
        # tracker nor get reported as changes (#257).
        exempt, stale = self._begin_admission_reindex()
        prior_skipped = set(self._tracker.skip_reasons())
        changes = self._tracker.detect_changes(
            self._source_dir, exclude_patterns=self._exclude_patterns
        )
        logger.info(
            "reindex_changes_detected added=%d modified=%d deleted=%d "
            "unchanged=%d skipped=%d",
            len(changes.added),
            len(changes.modified),
            len(changes.deleted),
            changes.unchanged,
            changes.skipped_unchanged,
        )
        if self._refuse_empty_root():
            return ReindexResult(
                added=0, modified=0, deleted=0, unchanged=0, vault_root_empty=True
            )

        # Pre-parse notes outside the lock to minimise lock hold time.
        changed = set(changes.added + changes.modified)
        stale -= set(changes.deleted)
        maintenance = stale - changed
        resolved_skips: set[str] = set()
        parsed, newly_skipped, newly_skip_reasons = self._parse_changed_notes(
            changes.added + changes.modified + sorted(maintenance),
            exempt=exempt,
            resolved_skips=resolved_skips,
        )

        # Phase 2: apply mutations (writer is sole mutator; no lock needed).
        vectors = self._embeddings._loaded_store()

        # Corpus size before this purge pass, for the optimize threshold.
        docs_before_purge = self._fts.count_documents()

        # A row stored under a link into a closed folder (#2602) is reported
        # deleted once the walk skips the link, but its file is still there,
        # so the vector reconciler would keep its vectors; purge it with them.
        closed, vectors = self._purge_paths(
            [path for path in changes.deleted if self._closed_by_location(path)],
            vectors,
        )
        deleted_purged = closed
        for path in changes.deleted:
            deleted_purged += self._fts.delete_by_path(path)
        if vectors is not None and changes.deleted:
            self._embeddings.reconcile_paths(vectors, changes.deleted, site="purge")

        # Purge stale excluded docs (issue #255); the shared helper defers
        # the vector-sidecar load until stale rows are confirmed, keeping
        # the per-note loop below on its lazy-load (converge-and-skip)
        # semantics — see test_embedding_convergence.
        stale_excluded, vectors = self._purge_stale_excluded(vectors)
        if stale_excluded:
            logger.info(
                "reindex_purged_stale_excluded count=%d",
                stale_excluded,
            )
        non_canonical, vectors = self._purge_non_canonical(vectors)
        if non_canonical:
            logger.info("reindex_purged_non_canonical count=%d", non_canonical)
        stale_purged = stale_excluded + non_canonical

        # A bulk purge leaves dead FTS5 segments behind; merge them away
        # when this pass crossed the optimize threshold (issue #255
        # follow-up: the exclusion upgrade path can purge most of the
        # corpus at boot and bloat the index file with dead segments).
        if should_optimize(deleted_purged + stale_purged, docs_before_purge):
            self._fts.optimize()

        def _checkpoint() -> None:
            """Snapshot tracker state mid-pass; never abort the reindex.

            A checkpoint is an optimisation for the *next* boot, so a failure
            here (disk full, state file momentarily locked) must not lose the
            FTS work this pass has already committed — the closing
            update_state still attempts its own write.
            """
            try:
                self._tracker.checkpoint_state(
                    self._state_notes_from_index(),
                    skipped=newly_skipped,
                    skip_reasons=newly_skip_reasons,
                )
            except Exception:
                logger.warning(
                    "reindex_checkpoint_failed",
                    exc_info=True,
                )

        reconciled: set[str] = set()
        indexed_added, indexed_modified = self._upsert_parsed_notes(
            parsed,
            vectors,
            added_paths=set(changes.added),
            checkpoint=_checkpoint,
            maintenance=maintenance,
            reconciled=reconciled,
        )

        # Persist the vector index only when this pass actually mutated it.
        # An empty-diff reindex (0 added/modified/deleted) that purged no
        # stale-excluded entries touches no vectors, so re-serialising the
        # whole index to disk every run is pure churn — particularly under a
        # file watcher that may fire reindex repeatedly (#720). ``stale_excluded``
        # must be included: purging excluded docs removes their vectors
        # above, mutating the in-memory index even when the file diff is empty,
        # and so must the non-canonical rows purged with them (#2605).
        vector_index_changed = bool(
            indexed_added or indexed_modified or changes.deleted or stale_purged
        )
        if vectors is not None and vector_index_changed:
            vectors.checkpoint()

        # Re-resolve vault-wide wikilinks.
        self._fts.resolve_vault_wikilinks()

        # Rebuild tracker state from current FTS index contents.
        saved = self._save_scan_state(
            "reindex",
            self._state_notes_from_index(),
            skipped=newly_skipped,
            skip_reasons=newly_skip_reasons,
            walk_complete=changes.walk_complete,
        )
        dropped = self._sync_tombstones() if saved else []
        if vectors is not None and dropped:
            # A tombstone kept its note's vectors (#1505); with the note gone
            # they go too, now rather than at the next full converge.
            self._embeddings.reconcile_paths(vectors, dropped, site="purge")
            vectors.checkpoint()

        self._finish_admission_reindex(
            exempt,
            stale - reconciled - resolved_skips,
            walk_complete=changes.walk_complete,
        )

        admitted = maintenance & prior_skipped & reconciled
        rejected = (maintenance - prior_skipped) & resolved_skips
        new_skip_count = len(set(newly_skipped) - (prior_skipped - changed))
        self._embeddings.finish_vector_recovery()
        return ReindexResult(
            added=indexed_added,
            modified=indexed_modified,
            deleted=len(changes.deleted),
            unchanged=changes.unchanged + len(admitted) - len(rejected),
            skipped=changes.skipped_unchanged - len(admitted) + new_skip_count,
            walk_complete=changes.walk_complete,
        )

    def _parse_changed_notes(
        self,
        paths: list[str],
        *,
        exempt: bool | None = None,
        resolved_skips: set[str] | None = None,
    ) -> tuple[list[tuple[str, ParsedNote]], dict[str, str], dict[str, dict[str, str]]]:
        """Parse changed files for :meth:`reindex`, recording surfaced skips.

        Files seen this scan but deliberately not indexed (#665) have their
        content hash recorded in tracker state, so an unchanged skipped
        file is neither re-parsed nor re-reported (or re-logged) on the
        next scan; it is only re-evaluated when its content changes.
        Transient I/O errors are NOT recorded, so those files retry on
        every scan. Excluded paths are filtered inside ``detect_changes``
        (before hashing, #257), so they never reach this loop; the only
        skips recorded here are parse/decode/unexpected failures and
        missing frontmatter, categorized by
        :func:`~markdown_vault_mcp.scanner.parse_note_categorized`.

        Args:
            paths: Vault-relative paths of added + modified files.
            exempt: Effective OKF admission state for this pass.
            resolved_skips: Receives skips persisted during this pass.

        Returns:
            Tuple ``(parsed, newly_skipped, newly_skip_reasons)``:
            successfully parsed ``(path, note)`` pairs, the skipped-file
            hash map, and the skip-reason map for the tracker.
        """
        parsed: list[tuple[str, ParsedNote]] = []
        newly_skipped: dict[str, str] = {}
        newly_skip_reasons: dict[str, dict[str, str]] = {}

        for path in paths:
            abs_path = self._source_dir / path
            outcome = parse_note_categorized(
                abs_path,
                self._source_dir,
                self._chunk_strategy,
                rel_path=path,
                title_field=self._title_field,
                attachment_extensions=self._attachment_extensions,
                required_frontmatter=self._required_frontmatter,
                log_context="reindex",
                exempt_required_frontmatter=bool(exempt and is_okf_reserved_file(path)),
            )
            if outcome is None:
                # Possibly transient (already logged) — retry next scan.
                continue
            if isinstance(outcome, CategorizedSkip):
                sf = outcome.skip
                if sf.category == "missing_frontmatter":
                    logger.info(
                        "reindex_skip_missing_frontmatter path=%s detail=%s",
                        path,
                        sf.detail,
                    )
                if outcome.content_hash is not None:
                    # Parsing succeeded (missing frontmatter): record the
                    # hash of the exact bytes that were evaluated — a fresh
                    # disk read could capture newer, now-valid content and
                    # stick the file in the skip state.
                    newly_skipped[path] = outcome.content_hash
                    recorded = True
                else:
                    recorded = self._record_skip_hash(
                        newly_skipped, path, abs_path, event="reindex", surfaced=False
                    )
                if recorded:
                    newly_skip_reasons[path] = {
                        "category": sf.category,
                        "detail": sf.detail,
                    }
                    # Tombstone the skip in FTS (#1129). This *replaces* any
                    # stale live row: a file that becomes unparseable stops
                    # serving its last-good content from search/read instead
                    # of serving it indefinitely. Reuses the hash recorded
                    # above so tracker and tombstone cover the same bytes.
                    persisted = self._tombstone_skip(
                        sf, abs_path, content_hash=newly_skipped[path]
                    )
                    if persisted and resolved_skips is not None:
                        resolved_skips.add(path)
                    if (
                        not persisted
                        and exempt is not None
                        and is_okf_reserved_file(path)
                    ):
                        newly_skipped.pop(path, None)
                        newly_skip_reasons.pop(path, None)
                continue
            parsed.append((path, outcome))

        return parsed, newly_skipped, newly_skip_reasons

    def _upsert_parsed_notes(
        self,
        parsed: list[tuple[str, ParsedNote]],
        vectors: EmbeddingStore | None,
        *,
        added_paths: set[str],
        checkpoint: Callable[[], None] | None = None,
        maintenance: set[str] | None = None,
        reconciled: set[str] | None = None,
    ) -> tuple[int, int]:
        """Upsert parsed notes into FTS (and inline-embed when loaded).

        Inline embedding runs only when the vector sidecar is already
        loaded — :meth:`reindex` deliberately keeps provider failures on
        the converge-and-skip path otherwise (see the purge comments).
        When it does run, a provider failure for one note is logged and
        skipped rather than aborting the whole reindex (#930): the FTS
        refresh must commit for every changed note (so structured filters
        on freshly-edited frontmatter work immediately) even while the
        embedding backend is timing out, and the skipped note's vectors
        converge on the next ``build_embeddings`` pass.

        Args:
            parsed: ``(path, note)`` pairs from :meth:`_parse_changed_notes`.
            vectors: The (possibly lazily-loaded) vector index, or ``None``.
            added_paths: Paths counted as added rather than modified.
            maintenance: Paths reprocessed only for admission.
            reconciled: Receives paths successfully upserted.
            checkpoint: Called at most every ``_CHECKPOINT_INTERVAL_S``
                seconds after a successful upsert, to snapshot tracker state
                so an interrupted pass resumes rather than restarting
                (#1535). ``None`` disables mid-pass checkpointing.

        Returns:
            Tuple ``(indexed_added, indexed_modified)``.
        """
        indexed_added = 0
        indexed_modified = 0
        embed_kept = 0
        last_checkpoint = time.monotonic()
        for path, note in parsed:
            try:
                self._fts.upsert_note(note)
            except Exception:
                logger.warning("reindex_index_failed path=%s", path, exc_info=True)
                continue
            if reconciled is not None:
                reconciled.add(path)
            if maintenance and path in maintenance:
                pass
            elif path in added_paths:
                indexed_added += 1
            else:
                indexed_modified += 1

            if vectors is not None:
                outcome = self._embed_note_inline(vectors, note)
                if outcome == _EMBED_KEPT:
                    embed_kept += 1

            if checkpoint is not None and (
                time.monotonic() - last_checkpoint >= _CHECKPOINT_INTERVAL_S
            ):
                checkpoint()
                last_checkpoint = time.monotonic()
        if embed_kept:
            logger.warning(
                "reindex_inline_embed_failed_docs total=%d "
                "action=vectors_kept_retry_on_build",
                embed_kept,
            )
        return indexed_added, indexed_modified

    # ------------------------------------------------------------------
    # Embeddings
    # ------------------------------------------------------------------

    def take_embedding_retries(self) -> set[str]:
        """Return and forget the flushed paths the embedding provider failed for.

        Returns:
            The paths to keep dirty for the next flush.
        """
        return self._embeddings.take_embedding_retries()

    def take_embedding_conflicts(self) -> set[str]:
        """Return and forget the paths a conflicting vector write sent back (#1768).

        Returns:
            The paths to re-queue for another embedding flush.
        """
        return self._embeddings.take_embedding_conflicts()

    def build_embeddings(self, *, force: bool = False) -> int:
        """Build or converge the vector index against the FTS index.

        Thin delegation to
        :meth:`~markdown_vault_mcp.managers.embeddings.EmbeddingsManager.build_embeddings`
        (#1157); see there for the full convergence/cold-build contract.

        Args:
            force: If ``True``, rebuild from scratch even if a vector index
                already exists on disk (e.g. after changing the embedding
                model).

        Returns:
            Number of chunks successfully embedded (``0`` on an
            already-converged index).

        Raises:
            EmbeddingsNotConfiguredError: If ``embedding_provider`` is not
                configured.
        """
        return self._embeddings.build_embeddings(force=force)

    def rebuild_embeddings_after_fault(self) -> int:
        """Rebuild a vector store that would not open (#1505).

        Thin delegation to
        :meth:`~markdown_vault_mcp.managers.embeddings.EmbeddingsManager.rebuild_after_fault`.

        Returns:
            Number of chunks embedded.
        """
        return self._embeddings.rebuild_after_fault()

    def skipped_files(self) -> list[SkippedFile]:
        """Return files dropped from the index for a surfaced reason (#775).

        Reads the tracker's persisted ``skip_reasons`` map and returns one
        :class:`~markdown_vault_mcp.types.SkippedFile` per path, sorted by
        path. Covers the deterministic, non-excluded skips (parse / encoding /
        missing-frontmatter / internal-error); exclude-pattern and
        transient-``OSError`` skips are intentionally absent.

        Returns:
            Path-sorted list of :class:`SkippedFile`. Empty when nothing was
            skipped for a surfaced reason.
        """
        reasons = self._tracker.skip_reasons()
        return [
            SkippedFile(
                path=path,
                category=reason.get("category", ""),
                detail=reason.get("detail", ""),
            )
            for path, reason in sorted(reasons.items())
        ]

    def embeddings_status(self) -> dict[str, Any]:
        """Return status information about the vector index.

        Thin delegation to
        :meth:`~markdown_vault_mcp.managers.embeddings.EmbeddingsManager.embeddings_status`
        (#1157).

        Returns:
            The status dict described by
            :meth:`~markdown_vault_mcp.managers.embeddings.EmbeddingsManager.embeddings_status`.
        """
        return self._embeddings.embeddings_status()

    # ------------------------------------------------------------------
    # Deferred embedding flush
    # ------------------------------------------------------------------

    def process_dirty_paths(
        self, paths: set[str], *, on_refreshed: Callable[[str], None] | None = None
    ) -> None:
        """Re-parse each path and update FTS, skipping per-path failures (#559).

        After all paths are processed, ``resolve_vault_wikilinks()`` runs
        once over the whole vault so newly-added, edited, deleted, and
        renamed documents all leave the link graph consistent — this
        mirrors the behavior that the pre-#559 inline DocumentManager
        callsites delivered (every document mutation ended with
        ``resolve_vault_wikilinks()``).

        Per-path file-read failures (``OSError``, ``UnicodeDecodeError``),
        malformed-frontmatter errors (``yaml.YAMLError``), and chunker
        validation failures (``ValueError``) are caught, logged at
        WARNING, and collected so a single bad note does not starve the
        remaining FTS updates. After processing the other paths, the first
        read/validation error fails the job and retains its snapshot for retry.
        A ``yaml.YAMLError`` additionally replaces the note's stale row with
        a ``parse_error`` tombstone, and a note missing required frontmatter
        is tombstoned rather than deleted, so FTS absence keeps meaning
        "not a candidate" (#1129). Successful refreshes update skip status (#1606);
        a tracker state file that cannot be read or saved leaves that status
        unchanged, logs a WARNING and marks it stale, without failing the
        refresh or holding back *on_refreshed* (#2616).
        When the parse failure stems from the file disappearing between
        the existence check and ``parse_note()``, the stale FTS row
        is deleted so keyword/hybrid search results stay consistent with
        what :meth:`flush_dirty_embeddings` will do to the vector index.
        A file whose stat is refused has not disappeared, so its row stays
        and the job fails for a retry (#1625).
        Other exceptions — notably ``sqlite3.OperationalError``
        (classified by PR #555's ``IndexUnavailableReason`` discriminator
        at the caller boundary), ``sqlite3.DatabaseError``, ``MemoryError``,
        and programming bugs — propagate to the writer's Future so the
        caller learns instead of seeing a silent skip. The
        ``resolve_vault_wikilinks()`` call also runs on failure to repair the
        graph where possible. A graph error fails the job, preserving dirty
        paths for retry; if parsing already failed, that primary error wins.

        Args:
            paths: Vault-relative paths to refresh.
            on_refreshed: Optional callback for each successfully refreshed row,
                allowing the writer to advance its embeddings even if a sibling
                or the final graph refresh fails.
        """
        if not paths:
            return
        exempt = self._admission_snapshot()
        previous = self._memory_exempt
        if previous is None:
            previous = self._stored_exempt()
        stale = set() if exempt == previous else self._stale_reserved(exempt)
        if exempt is not None and exempt != previous:
            self._store_exempt(None)
        try:
            known_skips = self._skip_status_snapshot()
            first_error: Exception | None = None
            for path in [*paths, *sorted(stale - paths)]:
                try:
                    self._process_dirty_path(
                        path, known_skips=known_skips, exempt=exempt
                    )
                    if on_refreshed is not None:
                        on_refreshed(path)
                except (OSError, UnicodeDecodeError, ValueError) as exc:
                    # Refresh the other notes before failing the job. The
                    # writer restores the snapshot, including failed paths.
                    if first_error is None:
                        first_error = exc
            if first_error is not None:
                raise first_error
        except BaseException:
            # Preserve the primary failure if graph recovery fails as well.
            try:
                self._fts.resolve_vault_wikilinks()
            except Exception:
                logger.exception("process_dirty_paths_resolve_wikilinks_failed")
            raise
        else:
            # A graph failure must fail the job and retain its dirty paths;
            # otherwise a later mutation could trust an incomplete refresh.
            self._fts.resolve_vault_wikilinks()
            if exempt is not None:
                self._memory_exempt = exempt

    def _skip_status_snapshot(self) -> set[str] | None:
        """Read the batch's skip membership, or ``None`` when it is unreadable.

        Skip status is bookkeeping: an unreadable, malformed or
        unsupported-version state file must not stop the FTS refresh (#1606).
        The batch then leaves the registry alone and marks it stale
        (:attr:`skip_status_stale_since`) until the next full scan rewrites it.

        Returns:
            The paths with a recorded skip, or ``None`` to skip status updates.
        """
        try:
            return self._tracker.skipped_paths()
        except (OSError, ValueError) as exc:
            logger.warning(
                "skip_status_read_failed err=%s outcome=status_not_updated",
                exc,
            )
            self._mark_skip_status_stale()
            return None

    def _update_skip_status(
        self,
        path: str,
        known_skips: set[str] | None,
        skip: SkippedFile | None = None,
        content_hash: str | None = None,
    ) -> None:
        """Record or clear *path*'s skip unless the batch snapshot failed.

        Like a failed snapshot read, a failed read or save of the state file
        here never fails the refresh (#2616): it is logged at WARNING, the
        status is marked stale, and the next full scan records the path.

        Args:
            path: Vault-relative path just refreshed in FTS.
            known_skips: The batch snapshot, ``None`` when status is unavailable.
            skip: The recorded skip, or ``None`` to clear the path's entry.
            content_hash: Tracker hash for a recorded skip.
        """
        if known_skips is None:
            return
        reason = (
            None if skip is None else {"category": skip.category, "detail": skip.detail}
        )
        try:
            self._tracker.update_skip(
                path,
                content_hash=content_hash,
                reason=reason,
                known_skips=known_skips,
            )
        except (OSError, ValueError) as exc:
            logger.warning(
                "skip_status_update_failed path=%s err=%s outcome=status_not_updated",
                path,
                exc,
            )
            self._mark_skip_status_stale()

    def _process_dirty_path(
        self,
        path: str,
        *,
        known_skips: set[str] | None,
        exempt: bool | None = None,
    ) -> None:
        """Refresh one row, propagating any failure that leaves it stale."""
        abs_path = self._source_dir / path
        try:
            if self._is_path_excluded(path):
                # Excluded paths (e.g. convention files) never enter
                # the index, whichever producer marked them dirty —
                # this is the choke point every dirty path flows
                # through. Deleting is a no-op when the path was
                # never indexed and purges stale rows left from
                # before the exclusion existed.
                self._fts.delete_by_path(path)
                self._update_skip_status(path, known_skips)
                return
            path = abs_path.relative_to(self._source_dir).as_posix()
            if is_regular_file(abs_path) and is_note(path):
                note = parse_note(
                    abs_path,
                    self._source_dir,
                    self._chunk_strategy,
                    title_field=self._title_field,
                    attachment_extensions=self._attachment_extensions,
                )
                missing = [
                    k
                    for k in (self._required_frontmatter or [])
                    if k not in (note.frontmatter or {})
                ]
                if missing and not (exempt and is_okf_reserved_file(path)):
                    # Tombstone rather than delete (#1129): the file
                    # is still a candidate, so its row must stay
                    # present (invisibly) instead of becoming
                    # indistinguishable from a deletion. The parsed
                    # note's own hash/mtime cover the exact bytes
                    # that were evaluated (#888 pattern).
                    skip = SkippedFile(
                        path=path,
                        category="missing_frontmatter",
                        detail=f"missing: {missing}",
                    )
                    self._fts.upsert_tombstone(
                        skip,
                        content_hash=note.content_hash,
                        modified_at=note.modified_at,
                    )
                    self._update_skip_status(
                        path, known_skips, skip, content_hash=note.content_hash
                    )
                    return
                self._fts.upsert_note(note)
            else:
                self._fts.delete_by_path(path)
            self._update_skip_status(path, known_skips)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            logger.warning(
                "dirty_path_refresh_failed path=%s err=%s",
                path,
                exc,
            )
            # A vanished file is a successful deletion. A still-existing
            # unreadable file retains its old row, so fail and retry the job;
            # a refused stat is "still there", never "vanished" (#1625).
            try:
                vanished = not is_regular_file(abs_path)
            except OSError:
                vanished = False
            if vanished:
                self._fts.delete_by_path(path)
                self._update_skip_status(path, known_skips)
                return
            raise
        except yaml.YAMLError as exc:
            logger.warning(
                "dirty_path_parse_failed path=%s err=%s",
                path,
                exc,
            )
            # Tombstone instead of keeping the stale row (#1129): a
            # note edited into unparseable frontmatter must stop
            # serving its last-good content. A transient read failure
            # must propagate so the writer retains its dirty snapshot.
            skip = SkippedFile(path=path, category="parse_error", detail=str(exc))
            self._tombstone_skip(
                skip,
                abs_path,
                retry_on_error=True,
            )
            # The failed parse did not return its bytes. A later hash can
            # describe a concurrent repair; keep the existing retry marker.
            self._update_skip_status(path, known_skips, skip, content_hash="")
            return

    def flush_dirty_embeddings(
        self, paths: set[str], *, retrying: Collection[str] = ()
    ) -> None:
        """Reconcile each path's vectors with its keyword rows and checkpoint once.

        Called only by the IndexWriter's ``FlushDirtyEmbeddings`` runner.
        Thin delegation to
        :meth:`~markdown_vault_mcp.managers.embeddings.EmbeddingsManager.flush_dirty_embeddings`
        (#1157, #1768); see there for the contract.

        Args:
            paths: Paths to re-embed (relative to source_dir).
            retrying: The paths among *paths* an earlier pass failed for.
        """
        self._embeddings.flush_dirty_embeddings(paths, retrying=retrying)
