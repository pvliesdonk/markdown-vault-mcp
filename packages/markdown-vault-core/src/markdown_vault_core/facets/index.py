"""Index facet: the build / readiness / writer-status surface (#604).

A thin view over the
:class:`~markdown_vault_core.indexing.IndexWriteCoordinator` (build / reindex /
embeddings sync + async, plus the readiness and writer-status queries) and
:class:`~markdown_vault_core.managers.index.IndexManager`
(:meth:`IndexFacet.embeddings_status`, :meth:`IndexFacet.skipped_files`,
:meth:`IndexFacet.leaves_out_folder`). It
deliberately does NOT expose the coordinator's
internal surface (``close``, ``writer``, ``require_built``,
``mark_paths_dirty``, ``rebuild_embeddings``), which the root owns. Part of the
``vault.py`` facade decomposition (#576).
"""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from concurrent.futures import Future

    from markdown_vault_core.indexing import IndexWriteCoordinator
    from markdown_vault_core.managers.index import IndexManager
    from markdown_vault_core.types import IndexStats, ReindexResult, SkippedFile


class IndexFacet:
    """Index build, readiness, writer-status, and embeddings-status operations.

    Delegates 1:1 to the :class:`IndexWriteCoordinator` (build / readiness /
    writer status) and to :class:`IndexManager` (:meth:`IndexFacet.embeddings_status`).
    """

    def __init__(
        self,
        *,
        coordinator: IndexWriteCoordinator,
        index_mgr: IndexManager,
    ) -> None:
        """Hold the collaborators the index operations delegate to.

        Args:
            coordinator: The shared :class:`IndexWriteCoordinator` owned by the
                root. Only its public operations are surfaced here.
            index_mgr: The shared :class:`IndexManager`, queried by
                :meth:`IndexFacet.embeddings_status`.
        """
        self._coordinator = coordinator
        self._index_mgr = index_mgr

    def is_queryable(self) -> bool:
        """Return True when the FTS index is queryable (precondition snapshot).

        A captured build error does NOT demote queryability: it is
        diagnostic state surfaced via :meth:`IndexFacet.get_index_status`, not a gate.
        """
        return self._coordinator.is_queryable()

    def start_background_build_index(self) -> None:
        """Schedule a build once on the shared writer, without an extra thread.

        .. deprecated:: 1.28
           Superseded by :meth:`IndexFacet.build_index_async`. Retained for legacy tests.
        """
        self._coordinator.start_background_build_index()

    def should_use_background_build(self) -> bool:
        """Return True iff the lifespan should route to the background build.

        .. deprecated:: 1.28
           Retained for legacy tests; the lifespan no longer branches on it.
        """
        return self._coordinator.should_use_background_build()

    def is_drained(self) -> bool:
        """Return True iff the IndexWriter has no pending or in-flight work.

        Reflects the moment of call only; pair with :meth:`IndexFacet.write_generation`
        to detect a complete write cycle inside a read window.
        """
        return self._coordinator.is_drained()

    def write_generation(self) -> int:
        """Return the writer's monotonic completion counter.

        Increments once per completed job. Pair with :meth:`IndexFacet.is_drained` to
        detect a write cycle inside a read window.
        """
        return self._coordinator.write_generation()

    def wait_for_drain(self, timeout: float | None = None) -> bool:
        """Block until :meth:`IndexFacet.is_drained`; ``True`` if drained, ``False`` on timeout."""
        return self._coordinator.wait_for_drain(timeout)

    def get_index_status(self) -> dict[str, Any]:
        """Return a non-blocking fourteen-key snapshot of build + writer state.

        Keys: ``status`` (``"queryable"`` | ``"building"`` | ``"failed"``),
        ``offline_changes`` (``"reconciled"`` | ``"reconciling"`` |
        ``"not_reconciled"``: whether a build or reindex in this process has
        compared the index with every file, #1542), ``documents_indexed``, ``documents_indexed_error``, ``error``,
        ``last_reindex_error``, ``last_build_embeddings_error``, plus
        ``queue_depth``, ``in_flight``, ``dirty_paths``, ``dirty_embeddings``,
        ``write_generation`` merged from the writer, and ``skipped_files`` — a
        list of ``{path, category, detail}`` dicts for files dropped from the
        index for a surfaced deterministic reason (parse / encoding /
        missing-frontmatter / internal-error), read from tracker state
        (#775, #802), and ``skipped_files_stale_since``: ``None`` while
        ``skipped_files`` is current, else the UTC ISO 8601 time an
        incremental refresh first failed to read or save it, or a build or
        reindex failed to save tracker state, until a build or reindex that
        read every folder saves tracker state (#2616, #2617). A
        captured build error appears in ``error`` as diagnostic context
        without demoting a ``queryable`` status;
        ``documents_indexed_error`` carries a SQLite read failure
        (``documents_indexed`` stays ``0``) (#583).
        """
        status = self._coordinator.get_index_status()
        status["skipped_files"] = [asdict(sf) for sf in self._index_mgr.skipped_files()]
        status["skipped_files_stale_since"] = self._index_mgr.skip_status_stale_since
        return status

    def wait_until_queryable(self, timeout: float | None = None) -> None:
        """Block until the FTS index is queryable, or raise.

        A captured build error does NOT block here; it surfaces as
        ``IndexUnavailableError(reason="build_failed")`` and is also readable
        via :meth:`IndexFacet.get_index_status`. Library bucket-3/4 methods use the
        root's ``_require_built`` instead, which raises immediately.

        Raises:
            IndexUnavailableError: timeout expired (``reason="timeout"``), a
                build ran and failed (``reason="build_failed"``), or no build
                was ever scheduled (``reason="never_built"``).
        """
        self._coordinator.wait_until_queryable(timeout)

    def use_existing_index(self) -> None:
        """Adopt a completed shared index for reads without scanning or writing.

        Raises:
            IndexUnavailableError: The writer is active or no complete build exists.
        """
        self._coordinator.use_existing_index()

    def build_index(self, *, force: bool = False) -> IndexStats:
        """Scan source_dir and build the FTS index.

        A warm restart (a complete, populated index whose provenance still
        matches, ``force=False``) is an O(1) no-op keyed on FTS state. An
        index that cannot be reused (changed provenance, or no completion
        sentinel) gets a full build that drops the rows its walk did not find
        (#1965). ``force=True`` drops and rebuilds unconditionally.

        Returns:
            :class:`~markdown_vault_core.types.IndexStats` describing what was indexed.
        """
        return self._coordinator.build_index(force=force)

    def reindex(self) -> ReindexResult:
        """Incrementally update the index based on file changes.

        Returns:
            :class:`~markdown_vault_core.types.ReindexResult` with counts applied.

        Raises:
            IndexUnavailableError: If :meth:`IndexFacet.build_index` has not been called.
        """
        return self._coordinator.reindex()

    def build_embeddings(self, *, force: bool = False) -> int:
        """Build the vector index from all chunks currently in the FTS index.

        Args:
            force: If ``True``, rebuild from scratch even if a vector index
                already exists on disk.

        Returns:
            Total number of chunks embedded.

        Raises:
            IndexUnavailableError: If :meth:`IndexFacet.build_index` has not been called.
            EmbeddingsNotConfiguredError: If ``embedding_provider`` is unset
                (a ``ValueError`` subclass).
        """
        return self._coordinator.build_embeddings(force=force)

    def build_index_async(self, *, force: bool = False) -> Future[IndexStats]:
        """Submit a full FTS index build and return the Future.

        Caller may ``.result()`` to wait or fire-and-forget. Warm-restart
        short-circuit returns an already-resolved Future without queuing a
        job, mirroring :meth:`IndexFacet.build_index`. The Future includes the
        completion-marker write and readiness publication; failure in either
        fails the build. Pending work can be cancelled before execution begins.

        Args:
            force: When ``True``, drop and rebuild the index unconditionally.

        Returns:
            ``concurrent.futures.Future`` carrying the :class:`IndexStats`.
        """
        return self._coordinator.build_index_async(force=force)

    def reindex_async(self) -> Future[ReindexResult]:
        """Submit an incremental FTS reindex and return the Future.

        Does not require :meth:`IndexFacet.build_index` first — the writer's FIFO queue
        orders any earlier :class:`BuildIndex` before this job. Writer-thread
        failures are surfaced via :meth:`IndexFacet.get_index_status` (#561).
        """
        return self._coordinator.reindex_async()

    def build_embeddings_async(self, *, force: bool = False) -> Future[int]:
        """Submit a vector index build and return the Future.

        Does not require :meth:`IndexFacet.build_index` first — FIFO ordering runs any
        earlier :class:`BuildIndex` first. Writer-thread failures are surfaced
        via :meth:`IndexFacet.get_index_status` (#561).
        """
        return self._coordinator.build_embeddings_async(force=force)

    def embeddings_status(self) -> dict[str, Any]:
        """Return status information about the vector index.

        Returns:
            The status dict described by
            :meth:`~markdown_vault_core.managers.embeddings.EmbeddingsManager.embeddings_status`.
        """
        return self._index_mgr.embeddings_status()

    def skipped_files(self) -> list[SkippedFile]:
        """Return files dropped from the index for a surfaced reason (#775).

        Delegates to :meth:`IndexManager.skipped_files`; also merged, as
        plain dicts, into :meth:`IndexFacet.get_index_status`'s
        ``skipped_files`` key.

        Returns:
            Path-sorted list of :class:`~markdown_vault_core.types.SkippedFile`.
        """
        return self._index_mgr.skipped_files()

    def leaves_out_folder(self, folder: str) -> bool:
        """Return whether the index leaves out everything below a folder.

        For a program that watches the vault's folders for changes: nothing
        that happens below such a folder changes what the vault finds. It goes
        by the settings and by where a linked folder leads, so it answers
        before the index is built.

        Args:
            folder: Vault-relative folder; it does not have to exist.

        Returns:
            ``True`` for a folder the vault does not serve, for a link into
            one, and for a folder excluded as a whole, by a pattern such as
            ``drafts/**``. ``False`` does not promise that a note below it is
            indexed: patterns of other shapes, such as ``drafts/*.md``, are
            matched against each note only.

        Raises:
            InvalidRequestError: If *folder* has a ``..`` segment.
        """
        return self._index_mgr.leaves_out_folder(folder)
