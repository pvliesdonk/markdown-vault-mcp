"""Reader facet: the read-only query surface (#604).

A thin view exposing search, document reads, listing, table-of-contents,
similarity, recent, context, stats, folder navigation, attachment reads, and
git history, diff and revision reads.
Queries delegate to :class:`SearchManager`, :class:`DocumentManager` or
:class:`GitQueryManager`; citation inspection analyzes one returned note-text
snapshot with the pure citation reader. OKF stats also include the vault's
write-state projection. The bucket-3 methods
(:meth:`ReaderFacet.get_toc`,
:meth:`ReaderFacet.get_similar`, :meth:`ReaderFacet.get_context`) gate on the index-readiness callback
first. Part of the ``vault.py`` facade decomposition (#576); reached via
the ``Vault.reader`` accessor.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

import yaml

from markdown_vault_core._path_policy import PathPolicy, canonical_vault_path
from markdown_vault_core.citations import CitationReport, inspect_citation_text
from markdown_vault_core.exceptions import (
    DocumentNotFoundError,
    DocumentUnreadableError,
    InvalidRequestError,
    VaultUnavailableError,
)
from markdown_vault_core.managers.document import require_frontmatter
from markdown_vault_core.okf_navigation import synthesize_navigation
from markdown_vault_core.types import FolderNavigation, SubtreeToc
from markdown_vault_core.utils import check_note_path, normalize_folder, reject_nul
from markdown_vault_core.utils.content_kind import is_note

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Any, Literal

    from markdown_vault_core.managers.citations import CitationManager
    from markdown_vault_core.managers.document import DocumentManager
    from markdown_vault_core.managers.git_query import GitQueryManager
    from markdown_vault_core.managers.search import SearchManager
    from markdown_vault_core.okf import OkfAuditReport
    from markdown_vault_core.query_types import (
        NoteAggregate,
        NoteCount,
        NoteGrouping,
        NoteQuery,
        NoteQueryPage,
        PathQuery,
        PathSearchResult,
    )
    from markdown_vault_core.types import (
        AttachmentContent,
        AttachmentInfo,
        ContentEntry,
        DocumentMeta,
        FileEtag,
        GroupedResult,
        HistoryEntry,
        NoteContent,
        NoteContext,
        NoteInfo,
        RevisionContent,
        RevisionDiff,
        TocEntry,
        VaultStats,
    )


class ReaderFacet:
    """Read-only queries over the shared managers.

    Every path argument is admitted through the vault's ``PathPolicy``
    first (#2605): one with a ``..`` segment raises
    :exc:`InvalidRequestError`, and the canonical spelling the policy returns
    is the path used from then on. A path the server does not serve
    (#2602), by default a dot path, gets the answer the route gives a missing
    path of the same spelling (#2684): the route's own refusals of that
    spelling, then its own not-found answer, such as ``None`` from
    :meth:`read` and :meth:`get_metadata`, an empty history, diff or folder
    outline, or :exc:`DocumentNotFoundError`.
    """

    def __init__(
        self,
        *,
        search_mgr: SearchManager,
        doc_mgr: DocumentManager,
        git_query_mgr: GitQueryManager,
        require_built: Callable[[], None],
        citation_mgr: CitationManager | None = None,
        okf_audit: Callable[[], OkfAuditReport] | None = None,
        okf_write_state: Callable[[], tuple[bool, bool]] | None = None,
        path_policy: PathPolicy | None = None,
        settle_history: Callable[[], object] | None = None,
    ) -> None:
        """Hold the managers the read methods delegate to.

        Args:
            search_mgr: Search / list / similarity / context / recent / stats
                queries.
            doc_mgr: Document and attachment reads, table-of-contents.
            git_query_mgr: Git history / diff / revision reads.
            require_built: Index-readiness gate for the bucket-3 methods.
            citation_mgr: Reverse citation lookup manager, when wired.
            okf_audit: Bound OKF conformance audit (#962), or ``None`` when
                the composition root does not provide one.
            okf_write_state: Configured and effective write-layer projection.
            path_policy: Admits every client path argument and returns its
                canonical spelling (#2605); ``None`` builds a default policy.
            settle_history: Blocks, bounded, until the revisions recorded for
                writes that already returned have landed, so a history read
                sees the caller's own writes (#2824); ``None`` when nothing
                records asynchronously.
        """
        self._citation_mgr = citation_mgr
        self._search_mgr = search_mgr
        self._doc_mgr = doc_mgr
        self._git_query_mgr = git_query_mgr
        self._require_built = require_built
        self._okf_audit = okf_audit
        self._okf_write_state = okf_write_state
        self._paths = path_policy or PathPolicy()
        self._settle_history = settle_history

    def okf_validate(self) -> OkfAuditReport:
        """Run the OKF bundle-conformance audit (design §4; #962).

        Disk-based and index-independent: usable before the index is
        built and before the vault declares itself a bundle (the audit is
        the "should I declare?" tool of the migration ratchet).

        Returns:
            The audit report.

        Raises:
            RuntimeError: If no audit callable was wired (direct facet
                construction without the composition root).
        """
        if self._okf_audit is None:
            raise RuntimeError("okf_validate requires a wired audit callable")
        return self._okf_audit()

    def search_paths(self, request: PathQuery) -> PathSearchResult:
        """Discover indexed paths with bounded optional typo matching.

        Args:
            request: Literal query, population predicates and output cap.

        Returns:
            Metadata matches with separate approximate coverage and truncation.
        """
        self._require_built()
        return self._search_mgr.search_paths(request)

    def query_documents(self, spec: NoteQuery) -> NoteQueryPage:
        """Return a bounded exact query page after index readiness.

        Args:
            spec: Indexed predicates and page presentation.

        Returns:
            Page items and the exhaustive matching-note total.
        """
        self._require_built()
        return self._search_mgr.query_documents(spec)

    def count_documents_matching(self, spec: NoteQuery) -> NoteCount:
        """Count all matching notes after index readiness.

        Args:
            spec: Indexed predicates.

        Returns:
            Exact matching-note total.
        """
        self._require_built()
        return self._search_mgr.count_documents_matching(spec)

    def aggregate_documents(
        self, spec: NoteQuery, grouping: NoteGrouping
    ) -> NoteAggregate:
        """Group all matching notes after index readiness.

        Args:
            spec: Indexed predicates.
            grouping: Grouping axis, field and bounded bucket presentation.

        Returns:
            Exact population total and bounded bucket counts.
        """
        self._require_built()
        return self._search_mgr.aggregate_documents(spec, grouping)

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
                similarity, or ``"hybrid"`` for Reciprocal Rank Fusion of both.
            filters: Dict of ``{frontmatter_key: value}`` pairs (AND semantics).
                Only works for fields in ``indexed_frontmatter_fields``. On an
                active OKF bundle, ``{"type": None}`` selects untyped notes.
            folder: If provided, restrict results to documents in this folder
                (and its sub-folders).
            chunks_per_file: Maximum number of sections returned per file.
                ``None`` uses the server default configured at startup.
            snippet_words: Width of the snippet window in words.  ``0`` returns
                the full chunk.  ``None`` uses the server default.

        Returns:
            List of :class:`~markdown_vault_core.types.GroupedResult` ordered
            by descending file score (max of section scores).  Each result
            wraps one document with up to ``chunks_per_file`` sections.

        Raises:
            EmbeddingsNotConfiguredError: If *mode* is ``"semantic"`` or
                ``"hybrid"`` but no embedding provider is configured.
        """
        return self._search_mgr.search(
            query,
            limit=limit,
            mode=mode,
            filters=filters,
            folder=folder,
            chunks_per_file=chunks_per_file,
            snippet_words=snippet_words,
        )

    def read(self, path: str, *, section: str | None = None) -> NoteContent | None:
        """Read the full content of a document from disk.

        Args:
            path: Relative document path (e.g. ``"Journal/note.md"``).
            section: When provided, return only the section whose heading
                matches *section* (case-sensitive; internal whitespace is
                collapsed before comparison). Pass the ``heading`` value from
                a ``search`` result unchanged for guaranteed match. ``None``
                (the default) returns the whole document. Raises
                :exc:`ValueError` if the section is not found.

        Returns:
            A :class:`~markdown_vault_core.types.NoteContent` instance, or ``None``
            if there is no file at *path* or *path* is closed to clients (#2602).
            A note whose frontmatter does not parse is text, block included:
            it has no ``frontmatter``, and the reason in ``frontmatter_error``
            (#3253).

        Raises:
            DocumentUnreadableError: If the file exists but cannot be read
                (#1608).
            DocumentNotFoundError: If *section* is given and there is no such
                note, or *path* is closed to clients.
            InvalidRequestError: If *path* holds a NUL byte (#1636) or a
                ``..`` segment, or *section* is empty or names no heading.
        """
        heading = (section or "").strip()
        try:
            path = self._paths.admit_read(
                path,
                check=lambda p: self._doc_mgr.check_read(p, section),
                missing=lambda p: self._doc_mgr.missing_section(p, heading),
            )
        except DocumentNotFoundError:
            if section is None:
                return None  # closed to clients, so answered as missing
            raise
        return self._doc_mgr.read(path, section=section)

    def find_citing_notes(self, resource: str) -> dict[str, Any]:
        """Find the served notes citing an exact resource (#1442).

        Args:
            resource: Exact source resource string.

        Returns:
            Citing notes and unresolved label diagnostics.
        """
        self._require_built()
        if self._citation_mgr is None:
            raise RuntimeError("Citation manager is not wired")
        return self._citation_mgr.find_citing(resource)

    def inspect_citations(self, path: str) -> CitationReport:
        """Inspect exact source attribution in one whole-note text snapshot.

        Args:
            path: Exact vault-relative .md note path.

        Returns:
            Literal sources, label joins and explicit syntax limits. This reads
            no source resources and makes no claim about evidentiary support.

        Raises:
            InvalidRequestError: If the path is not a .md note or exceeds the
                existing whole-note read limit.
            DocumentNotFoundError: If the existing reader finds no note.
            DocumentUnreadableError: If the existing reader cannot read it.
        """
        path = self._paths.admit_read(
            path, check=_check_citation_path, missing=DocumentNotFoundError.note
        )
        _check_citation_path(path)
        note = self.read(path)
        if note is None:
            raise DocumentNotFoundError.note(path)
        # read() may carry metadata/hash from an earlier disk read. Only this
        # one returned content string is allowed to supply the join and digest.
        try:
            return inspect_citation_text(path, note.content)
        except yaml.YAMLError as exc:
            raise DocumentUnreadableError(path, str(exc)) from exc

    def _settle(self) -> None:
        """Let the revisions of writes that already returned land first (#2824)."""
        if self._settle_history is not None:
            self._settle_history()

    def read_revision(
        self, path: str, revision: str, *, section: str | None = None
    ) -> RevisionContent:
        """Read a document's content as it stood at a git revision (#1137).

        Resolution is by note, not by path: pass the path the note has today,
        and git's own add/rename records are walked back to *revision*.  Where
        they do not connect the two — a name since reused by a different note,
        a delete-and-recreate, a rename git cannot detect — this raises rather
        than returning content that belongs to another note.

        A note that no longer exists on disk is still readable this way, which
        is how a deleted note is recovered.

        Args:
            path: Relative document path as it is named today.
            revision: A revision, from :meth:`get_history` or from an
                overwriting :meth:`WriterFacet.write`'s ``previous_revision``.
            section: When provided, return only that section of the historical
                content, matched as :meth:`read` matches it on disk.

        Returns:
            A :class:`~markdown_vault_core.types.RevisionContent`.  Unlike
            :meth:`read` it carries no ``etag``: that describes the note as it
            is now, and feeding one from a revision read back as ``if_match``
            would assert a read the caller never made.

        Raises:
            InvalidRequestError: If the vault is not git-backed, *revision* is
                unusable, *path* is not a note, the note's identity cannot be
                traced to that revision, the content is over the read cap, or
                *section* is empty or not found there.
            DocumentUnreadableError: If the content there is not valid UTF-8,
                or is a Git LFS pointer.
            ValueError: If git itself fails.
        """
        self._settle()
        path = self._paths.admit_read(
            path,
            check=lambda p: self._git_query_mgr.check_revision_read(p, revision),
            # Named as the read names a missing note: the vault's absolute
            # spelling by the part below the root (#2698).
            missing=lambda p: self._git_query_mgr.missing_at_revision(
                self._paths.vault_spelling(p), revision
            ),
        )
        return self._git_query_mgr.read_at_revision(path, revision, section=section)

    def get_metadata(self, path: str) -> DocumentMeta | None:
        """Return indexed metadata (title/folder/frontmatter) without a read.

        Unlike :meth:`read`, this hits only the index — no file I/O, no
        ``max_note_read_bytes`` cap — so it is the right call for consumers that
        need a label rather than the document body (e.g. graph node rendering).

        Args:
            path: Relative document path.

        Returns:
            A :class:`~markdown_vault_core.types.DocumentMeta`, or ``None`` if the
            document is not indexed or is closed to clients (#2602).
        """
        try:
            path = self._paths.admit_read(path, missing=DocumentNotFoundError.note)
        except DocumentNotFoundError:
            return None  # closed to clients, so answered as missing
        return self._search_mgr.get_metadata(path)

    def list_documents(
        self,
        *,
        folder: str | None = None,
        pattern: str | None = None,
        include_attachments: bool = False,
        filters: Mapping[str, str | None] | None = None,
    ) -> list[NoteInfo | AttachmentInfo]:
        """List the documents (and optionally attachments) the vault serves.

        Delegates to :meth:`SearchManager.list`, which lists the content
        store, not the index (#1442): each note carries a ``state`` saying
        whether search can return it.

        Args:
            folder: If provided, only return documents in this folder (and
                sub-folders).
            pattern: Unix glob matched against the relative path using
                :func:`fnmatch.fnmatch`.  Example: ``"Journal/*.md"``.
            include_attachments: When ``True``, also return non-.md files
                that match the attachment allowlist.  Each
                :class:`~markdown_vault_core.types.AttachmentInfo` entry
                includes ``kind="attachment"`` and ``mime_type``.
            filters: Optional ``{frontmatter_key: value}`` equality filters
                (AND semantics). On an active OKF bundle, ``status`` /
                ``stale`` / ``trust_tier`` carry OKF semantics, and
                ``{"type": None}`` selects untyped notes. Any filter
                excludes attachments (they carry no frontmatter) and notes
                whose frontmatter could not be read.

        Returns:
            :class:`~markdown_vault_core.types.ListedNote` objects (and
            optionally :class:`~markdown_vault_core.types.AttachmentInfo`
            objects), each kind in path order.
        """
        return self._search_mgr.list(
            folder=folder,
            pattern=pattern,
            include_attachments=include_attachments,
            filters=filters,
        )

    def list_served_content(
        self, *, folder: str | None = None
    ) -> tuple[ContentEntry, ...] | None:
        """List the notes and attachments the content store serves, from one walk.

        What exists, before any retrieval policy (#1442): unlike
        :meth:`list_documents`, the exclude patterns narrow nothing, and an
        entry whose facts the store could not read is kept. Delegates to
        :meth:`SearchManager.list_served_content`.

        Args:
            folder: A vault-relative folder, folded through
                :func:`~markdown_vault_core.utils.normalize_folder`;
                ``None`` or ``""`` for the whole vault. The listing covers the
                folder's whole subtree.

        Returns:
            The store's entries in path order, or ``None`` when part of the
            subtree could not be read: unavailable, never empty. A folder
            closed to clients lists nothing, as a missing one does.

        Raises:
            InvalidRequestError: If *folder* has a ``..`` segment.
        """
        if folder:
            try:
                folder = self._paths.admit_read(
                    self._paths.fold_folder(folder),
                    missing=DocumentNotFoundError.folder,
                    folded=True,
                )
            except DocumentNotFoundError:
                return ()
        return self._search_mgr.list_served_content(folder=normalize_folder(folder))

    def okf_navigation(self, folder: str = "") -> FolderNavigation:
        """Return a folder's navigation: its ``index.md`` as written, or a listing.

        An existing ``index.md`` is served as authored, frontmatter included.
        Where the folder has none, a listing is synthesized from the notes the
        content store serves under it, as a generated ``index.md`` lists them
        (:func:`~markdown_vault_core.okf_navigation.synthesize_navigation`),
        and nothing is written (#1442).

        Args:
            folder: A vault-relative folder; ``""`` for the vault root.

        Returns:
            The :class:`~markdown_vault_core.types.FolderNavigation`.

        Raises:
            InvalidRequestError: If *folder* has a ``..`` segment.
            DocumentNotFoundError: If no served note lies under *folder*, or
                it is closed to clients, and it has no ``index.md``.
            NoteTooLargeError: If the folder's ``index.md`` is over the
                whole-note read limit, which :meth:`read` refuses too; read
                it by section. It is never replaced by a synthesized listing.
            DocumentUnreadableError: If the folder's ``index.md`` exists but
                cannot be read or its frontmatter does not parse; it is never
                replaced by a synthesized listing.
            VaultUnavailableError: If a listing is needed and the store could
                not read all of the folder.
        """
        if folder:
            folder = self._paths.admit_read(
                self._paths.fold_folder(folder),
                # A missing folder's first refusal is its index.md read's.
                check=lambda p: self._doc_mgr.check_read(
                    f"{normalize_folder(p)}/index.md", None
                ),
                missing=lambda p: DocumentNotFoundError.folder(
                    normalize_folder(p) or ""
                ),
                folded=True,
            )
        folder = normalize_folder(folder) or ""
        authored = require_frontmatter(
            self.read(f"{folder}/index.md" if folder else "index.md")
        )
        if authored is not None:
            return FolderNavigation(folder, "authored", authored.content)
        notes = self._search_mgr.list_served_notes(folder=folder)
        if notes is None:
            where = f"folder {folder!r}" if folder else "the vault root"
            raise VaultUnavailableError(
                f"Part of {where} could not be read, so no listing of it can be "
                "built. The request was fine; retry later, and tell the user if "
                "it keeps failing."
            )
        if folder and not notes:
            raise DocumentNotFoundError.folder(folder)
        return synthesize_navigation(folder, notes)

    def list_folders(self) -> list[str]:
        """Return all distinct folder values across the indexed vault.

        Returns:
            Sorted list of folder strings (``""`` for the vault root).
        """
        return self._search_mgr.list_folders()

    def list_tags(self, field: str = "tags") -> list[str]:
        """Return all distinct values indexed for a given frontmatter field.

        Args:
            field: Frontmatter key to query (default: ``"tags"``).

        Returns:
            Sorted list of distinct value strings.

        Raises:
            InvalidRequestError: If *field* is not in
                ``indexed_frontmatter_fields``.
        """
        return self._search_mgr.list_tags(field)

    def get_toc(
        self,
        path: str,
        *,
        max_level: int | None = None,
        max_notes: int = 200,
    ) -> list[TocEntry] | SubtreeToc:
        """Return a table of contents for a note or a folder subtree.

        Note paths (ending in ``.md``) return a flat
        :class:`~markdown_vault_core.types.TocEntry` list with the title as a
        synthetic H1. Folder paths return a
        :class:`~markdown_vault_core.types.SubtreeToc`. The result
        depends on the FTS index, so cold-start callers must build the index
        first (bucket 3).

        Args:
            path: Note path or folder prefix.
            max_level: Drop headings with ``level`` above this (both modes).
            max_notes: Folder mode cap on distinct notes (default 200).

        Returns:
            Note path → ``list[TocEntry]`` with the document title prepended
            as a synthetic H1. Folder path → :class:`~markdown_vault_core.types.SubtreeToc`.

        Raises:
            IndexUnavailableError: If :meth:`IndexFacet.build_index` has not been called.
            DocumentNotFoundError: Note path with no document, or a closed
                note path (#2602). A closed folder gets the empty outline a missing
                folder gets.
            InvalidRequestError: Invalid folder path or argument.
        """
        try:
            path = self._paths.admit_read(
                path, check=reject_nul, missing=DocumentNotFoundError.note
            )
        except DocumentNotFoundError:
            if is_note(path):
                raise
            self._require_built()
            prefix = canonical_vault_path(path).rstrip("/")
            return SubtreeToc(path=prefix, notes=[], truncated=False)
        self._require_built()
        return self._doc_mgr.get_toc(path, max_level=max_level, max_notes=max_notes)

    def get_recent(
        self, *, limit: int = 20, folder: str | None = None
    ) -> list[NoteInfo]:
        """Return the most recently modified documents.

        Args:
            limit: Maximum number of documents to return.
            folder: If provided, restrict to documents in this folder
                (exact match or sub-folder prefix).

        Returns:
            List of :class:`~markdown_vault_core.types.NoteInfo` objects
            ordered by modification time (most recent first).
        """
        return self._search_mgr.get_recent(limit=limit, folder=folder)

    def get_similar(
        self,
        path: str,
        *,
        limit: int = 10,
        chunks_per_file: int | None = None,
        folder: str | None = None,
        filters: dict[str, str] | None = None,
    ) -> list[GroupedResult]:
        """Return semantically similar documents grouped by file.

        See :meth:`SearchManager.get_similar` for details.  Returns
        :class:`~markdown_vault_core.types.GroupedResult` objects ordered by
        descending file score; each result wraps one document with up to
        ``chunks_per_file`` sections.

        Args:
            path: Relative path of the reference document.
            limit: Maximum number of files to return.
            chunks_per_file: Maximum sections per result file.
            folder: Optional folder to restrict results to (exact match or
                sub-folder prefix).
            filters: Optional ``{frontmatter_key: value}`` equality filters,
                ANDed; applied post-hoc against full frontmatter.

        Returns:
            List of grouped results.

        Raises:
            IndexUnavailableError: If :meth:`IndexFacet.build_index` has not been called.
            EmbeddingsNotConfiguredError: If the vault has no embeddings.
        """
        path = self._paths.admit_read(
            path, check=check_note_path, missing=DocumentNotFoundError.note
        )
        self._require_built()
        return self._search_mgr.get_similar(
            path,
            limit=limit,
            chunks_per_file=chunks_per_file,
            folder=folder,
            filters=filters,
        )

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
            path: Relative path of the document (e.g. ``"notes/topic.md"``).
            similar_limit: Maximum number of similar notes to include.
            link_limit: Maximum number of backlinks and outlinks to include.

        Returns:
            A :class:`~markdown_vault_core.types.NoteContext` object.  Its
            ``similar`` field is a list of
            :class:`~markdown_vault_core.types.GroupedResult` entries, each
            with exactly one section (chunks_per_file=1) so the dossier
            stays compact.

        Raises:
            IndexUnavailableError: If :meth:`IndexFacet.build_index` has not been called.
            DocumentNotFoundError: If no document exists at the given path.
        """
        path = self._paths.admit_read(
            path, check=check_note_path, missing=DocumentNotFoundError.note
        )
        self._require_built()
        return self._search_mgr.get_context(
            path, similar_limit=similar_limit, link_limit=link_limit
        )

    def get_history(
        self,
        path: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 20,
    ) -> list[HistoryEntry]:
        """Return commits that touched a note, attachment, folder, or the whole vault.

        When *path* is ``None``, queries the full vault history.  Returns an
        empty list for vaults whose source directory is not inside a git
        repository.

        Args:
            path: A ``.md`` note or a configured attachment (e.g.
                ``assets/x.png``) scopes to that file; an existing directory
                (e.g. ``"guides"``) scopes to its subtree; ``None`` returns
                vault-wide history.
            since: ISO calendar date/time within 1970-2099, ``now``, ``today``,
                ``yesterday``, or integer second/minute/hour/day/week/month/year
                quantities ending in ``ago`` (e.g. ``"1 week ago"``). Quantities
                use at most eight digits without leading zeros and must stay
                after 1970. ``today`` means local midnight. Passed as
                ``--since``.
                ``None`` disables the filter.
            until: A supported date in the same forms as *since*, passed as
                ``--until`` to ``git log``.  ``None`` disables the filter.
                Both ``since`` and ``until`` boundaries are **inclusive**: a
                commit whose committer date equals either endpoint is included
                in the result.
            limit: Maximum number of commits to return.  Clamped to
                ``[1, 100]``.  Defaults to ``20``.

        Returns:
            List of :class:`~markdown_vault_core.types.HistoryEntry` ordered
            newest-first.  Empty list when the vault has no git history or
            the note has no commits in the given range.  The
            ``paths_changed`` field on each entry is populated for vault-wide
            queries (``path=None``) and directory queries (the subtree files
            the commit touched); it is always empty for single-note queries,
            since the path is already determined by the query arguments —
            callers know which file the commit touched without needing it
            echoed back. A closed path (#2602) is never listed in
            ``paths_changed``, and a closed *path* argument gets what a
            missing one gets: its spelling refusals, else no history.

        Raises:
            InvalidRequestError: If *path* is provided but fails path validation
                (a ``..`` segment, unsupported extension or path traversal), or
                a date is unsupported.
        """
        self._settle()
        if path is not None:
            try:
                path = self._paths.admit_read(path, missing=DocumentNotFoundError.note)
            except DocumentNotFoundError:
                # A closed path (#2602) has the history of a missing one.
                return self._git_query_mgr.history_of_missing(
                    canonical_vault_path(path), since=since, until=until
                )
        entries = self._git_query_mgr.get_history(
            path, since=since, until=until, limit=limit
        )
        # A commit's closed paths are not named (#2602); the commit and its
        # message still show, a documented limit.
        return [
            dataclasses.replace(
                entry,
                paths_changed=[
                    p for p in entry.paths_changed if not self._paths.closes(p)
                ],
            )
            for entry in entries
        ]

    def get_diff(
        self,
        path: str,
        since_revision: str | None = None,
        since_timestamp: str | None = None,
        per_revision: bool = False,
        limit: int | None = None,
    ) -> str | list[RevisionDiff]:
        """Return the diff of a note or attachment between a ref and HEAD.

        Exactly one of *since_revision* or *since_timestamp* must be supplied.

        Args:
            path: A ``.md`` note or a configured attachment (e.g.
                ``assets/x.png``) to diff.  Unsupported extensions raise
                ``ValueError``.
            since_revision: The revision to diff from, as :meth:`get_history`
                returns it (on a git-backed vault, 4-64 hex digits).  Mutually exclusive with
                *since_timestamp*.
            since_timestamp: A supported date in the same forms as ``since`` in
                :meth:`get_history`, resolved via
                ``git rev-list --before=<ts> -1 HEAD`` to the most recent
                commit at or before that instant.  Boundary is
                **inclusive**: a commit whose committer date equals
                *since_timestamp* IS the resolved ref.  Mutually exclusive
                with *since_revision*.
            per_revision: When ``False`` (default), return a single unified diff
                string from the reference point to HEAD.  When ``True``,
                return one :class:`~markdown_vault_core.types.RevisionDiff` per
                intervening commit.
            limit: When *per_revision* is ``True``, cap the number of
                intervening commits returned to the *limit* most recent ones.
                Clamped to ``[1, 100]``.  ``None`` (the default) means
                unbounded (still bounded by the underlying ``since..HEAD``
                range).  Silently ignored when *per_revision* is ``False``.

        Returns:
            A unified diff string when *per_revision* is ``False``, or a list of
            :class:`~markdown_vault_core.types.RevisionDiff` when *per_revision* is
            ``True``.  For an attachment that git reports as binary, a
            ``--stat`` summary is returned instead of a unified patch; a text
            attachment returns a full unified diff, and ``.md`` notes are
            unchanged.  Returns an empty string / empty list when the file has
            no changes in the given range, or when the vault's source
            directory is not inside a git repository.  Per-commit
            (``per_revision=True``) attachment diffs are rename-aware (a copied
            file renders as an add).

        Raises:
            InvalidRequestError: If not exactly one of *since_revision* /
                *since_timestamp* is supplied, *since_revision* is not 4-64
                lowercase hex digits or names no commit, or *path* has an
                extension that is neither ``.md`` nor a configured attachment
                type.
            ValueError: If a git subprocess fails for any other reason.
        """
        self._settle()
        try:
            path = self._paths.admit_read(path, missing=DocumentNotFoundError.note)
        except DocumentNotFoundError:
            # A closed path (#2602) gets a missing file's answer.
            return self._git_query_mgr.diff_of_missing(
                canonical_vault_path(path),
                since_revision=since_revision,
                since_timestamp=since_timestamp,
                per_revision=per_revision,
            )
        return self._git_query_mgr.get_diff(
            path,
            since_revision=since_revision,
            since_timestamp=since_timestamp,
            per_revision=per_revision,
            limit=limit,
        )

    def stats(self) -> VaultStats:
        """Return vault-wide statistics.

        Delegates to :meth:`SearchManager.stats`.

        Returns:
            :class:`~markdown_vault_core.types.VaultStats` snapshot.
        """
        return self._search_mgr.stats()

    def okf_stats(self) -> dict[str, Any] | None:
        """Return the OKF statistics section, or ``None`` when inactive.

        Adds the vault's write state to :meth:`SearchManager.okf_stats`.

        Returns:
            The OKF aggregate dict (mode, declared version, type histogram,
            status/trust breakdowns, stale count, and ``write_configured``
            and ``write_effective`` when wired), or ``None`` when OKF read
            semantics are not active.
        """
        section = self._search_mgr.okf_stats()
        if section is not None and self._okf_write_state is not None:
            configured, effective = self._okf_write_state()
            section["write_configured"] = configured
            section["write_effective"] = effective
        return section

    def read_etag(self, path: str) -> FileEtag:
        """Return a note's or attachment's etag without its body, at any size.

        The etag is the lowercase hex SHA-256 of the file's raw bytes, equal
        to a whole-file :meth:`read` or :meth:`read_attachment` etag. No read
        cap applies: a large file is hashed in full on this side and none of
        its bytes are returned. Delegates to :meth:`DocumentManager.read_etag`.

        Args:
            path: Relative note or allowed attachment path.

        Returns:
            A :class:`~markdown_vault_core.types.FileEtag`.
        """
        path = self._paths.admit_read(
            path,
            check=self._doc_mgr.check_file_path,
            missing=self._doc_mgr.missing_file,
        )
        return self._doc_mgr.read_etag(path)

    def check_file(self, path: str) -> str:
        """Check that a note or attachment is at *path* and could be read.

        For a caller that has work to do before it reads, such as handing out
        a link to the file. It looks at the path and reads nothing, so it
        costs the same for a file of any size. The counterpart for a write is
        :meth:`WriterFacet.check_target`.

        Args:
            path: Vault-relative path of a note or an attachment.

        Returns:
            The path in its canonical spelling.

        Raises:
            InvalidRequestError: If *path* leaves the vault or has an extension
                that is not allowed, for a symbolic link also that of its
                target. The extension is judged first, so the answer does not
                say whether such a file exists.
            DocumentNotFoundError: If no file is at *path*, or the vault does
                not serve it.
            OSError: If the file system refuses the check, so that whether
                the file exists is unknown.
        """
        path = self._paths.admit_read(
            path,
            check=self._doc_mgr.check_file_path,
            missing=self._doc_mgr.missing_file,
        )
        self._doc_mgr.require_file(path)
        return path

    def check_folder(self, folder: str) -> str:
        """Check that *folder* is a folder of the vault.

        An empty folder passes: nothing is said about what the folder holds.

        Args:
            folder: Vault-relative folder; ``""`` for the vault root, which
                always passes. That the root cannot be reached now is for the
                read that follows to say.

        Returns:
            The folder in its canonical spelling, without surrounding slashes.

        Raises:
            InvalidRequestError: If *folder* leaves the vault.
            DocumentNotFoundError: If no folder is at *folder*, or the vault
                does not serve it.
            OSError: If the file system refuses the check, so that whether
                the folder exists is unknown.
        """
        folder = self._paths.admit_read(
            self._paths.fold_folder(folder),
            check=reject_nul,
            missing=lambda p: DocumentNotFoundError.folder(normalize_folder(p) or ""),
            folded=True,
        )
        folder = normalize_folder(folder) or ""
        if folder:
            self._doc_mgr.require_folder(folder)
        return folder

    def _admit_attachment(self, path: str) -> str:
        """Admit an attachment path as the attachment reads answer it (#2684)."""
        return self._paths.admit_read(
            path,
            check=self._doc_mgr.check_attachment_path,
            missing=DocumentNotFoundError.attachment,
        )

    def attachment_size(self, path: str) -> int:
        """Return an attachment's on-disk byte size without reading it.

        Delegates to :meth:`DocumentManager.attachment_size`.
        """
        path = self._admit_attachment(path)
        return self._doc_mgr.attachment_size(path)

    def read_attachment(self, path: str) -> AttachmentContent:
        """Read the binary content of a non-.md attachment.

        Delegates to :meth:`DocumentManager.read_attachment`.
        """
        path = self._admit_attachment(path)
        return self._doc_mgr.read_attachment(path)

    def read_attachment_bytes(self, path: str) -> bytes:
        """Read a non-.md attachment's raw bytes.

        Unlike :meth:`read_attachment`, this returns the bytes alone, without
        base64 encoding, an etag or other metadata. Like it, it applies no
        size cap. Delegates to :meth:`DocumentManager.read_attachment_bytes`.

        Args:
            path: Relative attachment path.

        Returns:
            The attachment bytes.

        Raises:
            InvalidRequestError: If the path is invalid.
            DocumentNotFoundError: If no regular file is at the path.
            ValueError: If the file system refuses the stat or read.
        """
        path = self._admit_attachment(path)
        return self._doc_mgr.read_attachment_bytes(path)


def _check_citation_path(path: str) -> None:
    """Refuse what ``inspect_citations`` refuses from *path*'s spelling alone."""
    if not is_note(path):
        raise InvalidRequestError(
            f"path {path!r} is not a .md note. Call inspect_citations with "
            "a .md path from search or list_documents."
        )
    reject_nul(path)
