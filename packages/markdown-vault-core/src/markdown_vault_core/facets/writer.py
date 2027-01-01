"""Writer facet: the document-mutation surface (#604).

A thin view over :class:`~markdown_vault_core.managers.document.DocumentManager`
exposing the vault's write / edit / append / delete / rename / attachment
operations, and one text replacement across many notes, previewed then
applied.
Part of the ``vault.py`` facade decomposition (#576); reached via the
``Vault.writer`` accessor.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import logging
from typing import TYPE_CHECKING, TypeVar

from markdown_vault_core._okf_convention import listing_move_refusal, listing_refusal
from markdown_vault_core._okf_write import okf_write_suppressed
from markdown_vault_core._path_policy import PathPolicy
from markdown_vault_core.exceptions import (
    ConcurrentModificationError,
    DocumentNotFoundError,
    InvalidRequestError,
    ReadOnlyError,
)
from markdown_vault_core.managers.document import (
    check_log_repair_path,
    require_frontmatter,
)
from markdown_vault_core.managers.text_replace import TextReplacer
from markdown_vault_core.okf import (
    _HUMAN_ACTOR_PREFIX,
    OkfReviewResult,
    append_okf_verification,
    is_okf_reserved_file,
    verified_entries,
)
from markdown_vault_core.utils import folder_of, is_note

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from markdown_vault_core._okf_convention import ConventionMaintainer
    from markdown_vault_core._okf_log_repair import (
        OkfLogRepairPreview,
        OkfLogRepairResult,
    )
    from markdown_vault_core.managers.document import DocumentManager
    from markdown_vault_core.managers.link_report import UnresolvedLinkReporter
    from markdown_vault_core.managers.okf_migrate import OkfMigrationManager
    from markdown_vault_core.managers.text_replace import (
        ReplacePreview,
        ReplaceRequest,
        ReplaceResult,
    )
    from markdown_vault_core.okf import (
        OkfConvertResult,
        OkfIndexResult,
        OkfLogResult,
    )
    from markdown_vault_core.types import (
        DeleteResult,
        EditResult,
        MoveFolderResult,
        RenameResult,
        WriteResult,
    )

_R = TypeVar("_R", "WriteResult", "EditResult")

logger = logging.getLogger(__name__)

#: Why replace_text leaves a generated listing alone (#1419).
_REASON_GENERATED_LISTING = (
    "the index.md listing this server generates for its folder; change the "
    "notes there instead and the server regenerates it"
)


class WriterFacet:
    """Document-mutation operations, backed by :class:`DocumentManager`.

    Every path argument is admitted through the vault's ``PathPolicy``
    first (#2605): one with a ``..`` segment raises
    :exc:`InvalidRequestError`, and the canonical spelling the policy returns
    is the path used from then on. A path the server does not serve
    (#2602), by default a dot path, is refused the same way.
    :meth:`move_folder` carries along unchanged the files in a folder that
    the server does not serve, and refuses a move that would land a file in
    a closed path through a link. A client change to an ``index.md`` the
    server generates is then refused (#1419, :meth:`refuse_generated_listing`);
    the ``okf_*`` migration methods and the server's own upkeep write through
    the document manager and are not.
    """

    def __init__(
        self,
        doc_mgr: DocumentManager,
        *,
        okf_migrate: OkfMigrationManager | None = None,
        convention_maintainer: ConventionMaintainer | None = None,
        previous_revision: Callable[[str], str | None] | None = None,
        link_reporter: UnresolvedLinkReporter | None = None,
        path_policy: PathPolicy | None = None,
    ) -> None:
        """Hold the managers the write operations delegate to.

        Args:
            doc_mgr: The shared :class:`DocumentManager` owned by the root.
            okf_migrate: The OKF migration manager (#963); ``None`` leaves
                the ``okf_*`` migration methods unavailable.
            convention_maintainer: The OKF reserved-file upkeep maintainer
                (#964); ``None`` (the default, and whenever neither
                ``OKF_MAINTAIN_INDEX`` nor ``OKF_MAINTAIN_LOG`` is on, #2380)
                disables ``log.md`` / ``index.md`` upkeep on ``write`` /
                ``edit`` and on each note :meth:`apply_replace` writes. It
                also decides which listings refuse client changes (#1419);
                ``None`` refuses none.
            previous_revision: Resolves the revision holding a note's current
                content, for the overwrite breadcrumb (#1137).  ``None`` (the
                default, and on a vault without git) omits the breadcrumb.
                Wired here rather than inside
                :class:`~markdown_vault_core.managers.document.DocumentManager`
                deliberately: that class is also the server's own maintenance
                write path (OKF link conversion rewrites thousands of notes in
                one call), and a git probe per file there would spend several
                subprocesses each on a result nobody reads.
            link_reporter: Answers ``report_unresolved_links=True`` on
                :meth:`write`, :meth:`edit` and :meth:`append` (#1725).
                ``None`` (the default) makes such a call raise
                :exc:`RuntimeError`.
            path_policy: Admits every client path argument and returns its
                canonical spelling (#2605); ``None`` builds a default policy.
        """
        self._doc_mgr = doc_mgr
        self._paths = path_policy or PathPolicy()
        self._okf_migrate = okf_migrate
        self._convention_maintainer = convention_maintainer
        self._previous_revision = previous_revision
        self._link_reporter = link_reporter
        self._replacer = TextReplacer(
            doc_mgr, after_write=self._after_edit, refusal=self._replace_refusal
        )

    def check_target(self, path: str, argument: str = "path") -> str:
        """Check that a note or attachment could be written at *path*.

        For a caller that has work to do before it writes, such as a download.
        It writes nothing, and it does not say whether *path* exists or
        whether the vault is read-only: the write itself answers those.

        Args:
            path: Vault-relative path of a note or an attachment.
            argument: The caller's name for *path*, used in the error text.

        Returns:
            The path in its canonical spelling.

        Raises:
            InvalidRequestError: If the vault does not serve *path*, or a
                write there would be refused: the path leaves the vault, has an
                extension that is not allowed, for a symbolic link also that
                of its target, lies inside a git submodule or nested
                repository, or names an ``index.md`` the server generates.
        """
        path = self._paths.admit_write(path)
        self._doc_mgr.check_write_target(path, argument)
        self.refuse_generated_listing(path, argument)
        return path

    def refuse_generated_listing(self, path: str, argument: str = "path") -> None:
        """Refuse a client change to an ``index.md`` the server generates (#1419).

        OKF north star, principle 3: "A client write to a reserved file is
        refused only while the server maintains it". The server maintains a
        listing while index upkeep is granted, its own OKF actions are on, the
        vault is writable and the operator designates the listing's resolved
        folder. A read-only vault is left to refuse the write itself.

        Args:
            path: A path already admitted by the vault's ``PathPolicy``.
            argument: The parameter that named it, for the error text.

        Raises:
            InvalidRequestError: If *path* resolves to such a listing.
        """
        maintainer = self._convention_maintainer
        if maintainer is None:
            return
        folder = maintainer.generated_listing_folder(path)
        if folder is None:
            return
        try:
            self._doc_mgr.ensure_writable()
        except ReadOnlyError:
            return
        logger.info("okf_generated_listing_refused path=%s folder=%s", path, folder)
        raise listing_refusal(argument, path, folder)

    def _admit(self, path: str, argument: str = "path") -> str:
        """Admit a client path for a change and refuse a generated listing."""
        path = self._paths.admit_write(path)
        self.refuse_generated_listing(path, argument)
        return path

    def _replace_refusal(self, path: str) -> str | None:
        """Why replace_text must not write *path*, or ``None`` (#1419)."""
        maintainer = self._convention_maintainer
        if maintainer is None or maintainer.generated_listing_folder(path) is None:
            return None
        return _REASON_GENERATED_LISTING

    def _after_edit(self, path: str) -> None:
        """Run the upkeep :meth:`edit` runs after writing *path*."""
        if self._convention_maintainer is not None:
            self._convention_maintainer.maintain(path, "edit")

    def preview_replace(self, request: ReplaceRequest) -> ReplacePreview:
        """Preview one text replacement across many notes, writing nothing (#2031).

        Matches cover each note's body; the frontmatter is never matched.

        Args:
            request: The pattern, its replacement, and the paths and folders
                whose notes it covers.

        Returns:
            :class:`~markdown_vault_core.managers.text_replace.ReplacePreview`:
            the plan token, the notes it would change with their match
            counts and diffs for the first ten, and the notes it matches but
            would not write.

        Raises:
            DocumentNotFoundError: A named note or folder does not exist.
            InvalidRequestError: The request is malformed, names a path that
                is not a note, or exceeds one of the fixed bounds.
        """
        return self._replacer.preview(self._admit_request(request))

    def apply_replace(self, request: ReplaceRequest, plan: str) -> ReplaceResult:
        """Apply a previewed text replacement, note by note (#2031).

        Refuses, writing nothing, when *plan* is not one a preview of
        *request* returned. Otherwise writes each previewed note still as the
        preview read it, as :meth:`edit` writes it, with the same upkeep after
        each write, and reports every note as applied, skipped (it changed
        since the preview, or the preview did not list it) or refused (#2592).

        Args:
            request: The request :meth:`preview_replace` was given.
            plan: The ``plan`` that preview returned.

        Returns:
            :class:`~markdown_vault_core.managers.text_replace.ReplaceResult`.

        Raises:
            ReadOnlyError: If the vault is read-only.
            DocumentNotFoundError: A named folder does not exist, or a named
                path is no longer a file; a named note deleted since the
                preview is reported instead.
            InvalidRequestError: The request is malformed or exceeds a bound.
            StalePlanError: *plan* is not one a preview of *request*
                returned; preview again.
        """
        return self._replacer.apply(self._admit_request(request), plan)

    def _admit_request(self, request: ReplaceRequest) -> ReplaceRequest:
        """Return *request* with every path and folder in its canonical spelling."""
        return dataclasses.replace(
            request,
            paths=tuple(self._paths.admit_write(path) for path in request.paths),
            folders=tuple(
                self._paths.admit_write(self._paths.fold_folder(f))
                for f in request.folders
            ),
        )

    def _with_link_report(
        self, path: str, report: bool, mutate: Callable[[], _R]
    ) -> _R:
        """Run *mutate*, then set the links it added that do not resolve.

        The note's links are read before and after *mutate* under one hold of
        the write lock, so neither snapshot can see another writer's change.
        The index refresh the report needs runs after the lock is released.
        """
        if not report:
            return mutate()
        if self._link_reporter is None:
            raise RuntimeError("Unresolved-link reporter is not configured")
        reporter = self._link_reporter
        # Refuse a read-only vault before reading the note, as the write would.
        self._doc_mgr.ensure_writable()
        with self._doc_mgr.write_scope():
            before = reporter.note_links(path)
            result = mutate()
            after = reporter.note_links(path)
        result.unresolved_links = reporter.introduced(path, before, after)
        return result

    def _migrate(self) -> OkfMigrationManager:
        """Return the migration manager or raise if it was not wired."""
        if self._okf_migrate is None:
            raise RuntimeError("OKF migration manager is not configured")
        return self._okf_migrate

    def okf_preview_log_repair(self, path: str) -> OkfLogRepairPreview:
        """Show what repairing a ``log.md`` would remove; write nothing (#1403).

        Versions 4.1.0 and 4.2.0-rc.0 could repeat the frontmatter block at the
        start of a log. Only identical copies directly after the first block
        are proposed.

        Args:
            path: Vault-relative path ending in ``log.md``.

        Returns:
            The exact text it would remove and the ``etag`` that applying it
            takes, or an explanation that there is nothing to remove.

        Raises:
            InvalidRequestError: If *path* does not name a ``log.md`` in the
                vault.
            DocumentNotFoundError: If there is no such log. A path the vault
                keeps closed gets the same answer (#2686).
            DocumentUnreadableError: If the log cannot be read as UTF-8 text.
            NoteTooLargeError: If it is larger than the note read limit.
        """
        path = self._paths.admit_read(
            path, check=check_log_repair_path, missing=DocumentNotFoundError.note
        )
        return self._doc_mgr.okf_preview_log_repair(path)

    def okf_apply_log_repair(self, path: str, *, etag: str) -> OkfLogRepairResult:
        """Remove what a preview showed, keeping the complete original beside the log.

        Matching blocks can have been written on purpose, so apply only a
        preview that a person has reviewed. The rest of the log stays byte
        for byte.

        Args:
            path: The path that was previewed.
            etag: The ``etag`` of the reviewed preview.

        Returns:
            The etag of the repaired log and where the original is kept.

        Raises:
            ConcurrentModificationError: If the log changed since the preview.
            InvalidRequestError: If there is nothing to remove, a copy of an
                original is already in the way, or *path* does not name a
                ``log.md`` or is one the vault keeps closed.
            OkfLogRepairInterruptedError: If the repair stopped part-way.
            ReadOnlyError: If the vault is read-only.
            DocumentNotFoundError: If there is no such log.
            DocumentUnreadableError: If the log cannot be read as UTF-8 text.
            NoteTooLargeError: If it is larger than the note read limit.
            SubmodulePathError: If the log is in a git submodule.
        """
        path = self._paths.admit_write(path)
        return self._doc_mgr.okf_apply_log_repair(path, etag=etag)

    def okf_record_review(
        self, path: str, *, etag: str | None, reviewer: str
    ) -> OkfReviewResult:
        """Record that a person reviewed a note, in its ``verified`` list.

        The caller vouches for the review: the vault asks nobody, and the
        record says that a person looked, not that the note is correct. The
        rest of the note stays as it is. Recording a review is not a change of
        content, so ``generated`` is not stamped, and no ``log.md`` or
        ``index.md`` is updated.

        Args:
            path: Vault-relative path of the reviewed note.
            etag: The ``etag`` of the text the person reviewed, as
                :meth:`ReaderFacet.read` returned it for the whole note. A
                section read has none.
            reviewer: Who reviewed it, without the ``human:`` prefix. Surrounding
                spaces are dropped.

        Returns:
            The actor recorded and how many entries the note now has.

        Raises:
            ConcurrentModificationError: If the note is no longer the text
                *etag* names; nothing is written.
            InvalidRequestError: If *etag* or *reviewer* is empty, or *path* has
                a ``..`` segment, is closed to clients, does not name a note or
                names an ``index.md`` the server generates.
            DocumentNotFoundError: If there is no such note.
            DocumentUnreadableError: If the note cannot be read or its
                frontmatter does not parse.
            NoteTooLargeError: If it is larger than the note read limit.
            ReadOnlyError: If the vault is read-only.
            SubmodulePathError: If the note is in a git submodule or nested
                repository.
        """
        reviewer = reviewer.strip()
        if not reviewer:
            raise InvalidRequestError("reviewer must name the person who reviewed")
        if not etag:
            raise InvalidRequestError(
                "etag must come from a read of the whole note that was reviewed"
            )
        path = self._admit(path)
        self._doc_mgr.ensure_writable()
        note = require_frontmatter(self._doc_mgr.read(path))
        if note is None:
            raise DocumentNotFoundError.note(path)
        if note.etag != etag:
            raise ConcurrentModificationError(
                path, expected=etag, actual=note.etag or ""
            )
        content = append_okf_verification(
            note.content, subject=reviewer, now=_dt.datetime.now(_dt.UTC)
        )
        # A write or delete since the read must fail the review, not be undone.
        with okf_write_suppressed():
            self._doc_mgr.write(path, content, if_match=note.etag)
        return OkfReviewResult(
            path=path,
            verifier=f"{_HUMAN_ACTOR_PREFIX}{reviewer}",
            verified_count=len(verified_entries(note.frontmatter)) + 1,
        )

    def okf_convert_links(self, *, folder: str | None = None) -> OkfConvertResult:
        """Rewrite resolvable wikilinks as root-absolute markdown links (#963).

        Args:
            folder: Restrict to this folder subtree; ``None`` covers the
                whole vault.

        Returns:
            An :class:`~markdown_vault_core.okf.OkfConvertResult`.
        """
        if folder is not None:
            folder = self._paths.admit_write(self._paths.fold_folder(folder))
        return self._migrate().convert_links(folder=folder)

    def okf_generate_index(self, *, folder: str = "") -> OkfIndexResult:
        """Generate a reserved ``index.md`` listing from the served notes (#963, #1442).

        Args:
            folder: Vault-relative folder (``""`` for the bundle root).

        Returns:
            An :class:`~markdown_vault_core.okf.OkfIndexResult`.

        Raises:
            VaultUnavailableError: If the store could not read all of the
                folder's subtree; nothing is written.
        """
        folder = self._paths.admit_write(self._paths.fold_folder(folder))
        return self._migrate().generate_index(folder=folder)

    def okf_seed_log(self, *, folder: str = "") -> OkfLogResult:
        """Seed a reserved ``log.md`` from git history (#963).

        Args:
            folder: Vault-relative folder (``""`` for the bundle root).

        Returns:
            An :class:`~markdown_vault_core.okf.OkfLogResult`.
        """
        folder = self._paths.admit_write(self._paths.fold_folder(folder))
        return self._migrate().seed_log(folder=folder)

    def write(
        self,
        path: str,
        content: str,
        frontmatter: dict[str, Any] | None = None,
        if_match: str | None = None,
        *,
        report_unresolved_links: bool = False,
    ) -> WriteResult:
        """Create or overwrite a document.

        Creates intermediate directories as needed.  If *frontmatter* is
        provided, it is serialised as a YAML header at the top of the file.

        Args:
            path: Relative document path (e.g. ``"notes/topic.md"``).
            content: Markdown body (excluding frontmatter).
            frontmatter: Optional frontmatter dict serialised as a YAML header.
            if_match: Optional etag from a previous :meth:`ReaderFacet.read` call.  When
                provided, the write is only performed if the current file hash
                matches this value, preventing overwrites of concurrent
                modifications.  Pass ``None`` (default) to skip the check.
            report_unresolved_links: When ``True``, wait for the index to take
                in the write and set the result's ``unresolved_links`` (#1725).

        Returns:
            :class:`~markdown_vault_core.types.WriteResult`.  On an overwrite of
            a committed note in a git-backed vault, its ``previous_revision``
            names the commit holding the replaced content, readable back with
            :meth:`~markdown_vault_core.facets.reader.ReaderFacet.read_revision`.

        Raises:
            SubmodulePathError: If *path* lies inside a git submodule or
                nested repository (#1564, #1949).
            ReadOnlyError: If the vault is read-only.
            ConcurrentModificationError: If *if_match* is provided and does
                not match the current file hash, or *if_match* is supplied
                for a file that does not yet exist.
            DocumentExistsError: If write protection is enabled and *path*
                already exists while no *if_match* is supplied.
            InvalidRequestError: If *path* has a ``..`` segment, is closed to
                clients, escapes the source directory or names an
                ``index.md`` the server generates (#1419).
        """
        path = self._admit(path)

        # Read before writing: the auto-commit is asynchronous, so afterwards
        # the note's newest commit may already be this write's own.  Both steps
        # hold the vault's (re-entrant) write lock, so no other writer can
        # change which note occupies the path in between — otherwise the
        # breadcrumb could name a commit belonging to a note this write did
        # not replace.
        def mutate() -> WriteResult:
            with self._doc_mgr.write_scope():
                breadcrumb = self._breadcrumb_for(path)
                result = self._doc_mgr.write(
                    path, content, frontmatter=frontmatter, if_match=if_match
                )
                if not result.created:
                    result.previous_revision = breadcrumb
            return result

        result = self._with_link_report(path, report_unresolved_links, mutate)
        if self._convention_maintainer is not None:
            self._convention_maintainer.maintain(path, "write")
        return result

    def _breadcrumb_for(self, path: str) -> str | None:
        """Return the revision holding *path*'s current content, if one does.

        Probed before the overwrite; the resolver skips a path that is not on
        disk, so a create costs no git calls and the result is discarded
        anyway when the write turns out to have created the note.

        The read-only check comes first so a vault that is going to refuse the
        write refuses it without spending git subprocesses on a breadcrumb for
        a write that will not happen.  It raises the same
        :exc:`~markdown_vault_core.exceptions.ReadOnlyError` the write itself
        would, just sooner.
        """
        if self._previous_revision is None:
            return None
        self._doc_mgr.ensure_writable()
        return self._previous_revision(path)

    def edit(
        self,
        path: str,
        old_text: str | None = None,
        new_text: str = "",
        if_match: str | None = None,
        line_start: int | None = None,
        line_end: int | None = None,
        *,
        report_unresolved_links: bool = False,
    ) -> EditResult:
        """Patch a section of a document.

        Replaces the first occurrence of *old_text* with *new_text*, or
        replaces the line range [*line_start*, *line_end*] when line numbers
        are given instead.

        Args:
            path: Relative document path.
            old_text: Exact text to replace (must occur exactly once).
                Mutually exclusive with *line_start* / *line_end*.
            new_text: Replacement text (may be empty to delete *old_text*).
            if_match: Optional etag for optimistic concurrency; see
                :meth:`WriterFacet.write`.
            line_start: 1-based start line for line-range mode.
            line_end: 1-based end line (inclusive) for line-range mode.
            report_unresolved_links: When ``True``, wait for the index to take
                in the edit and set the result's ``unresolved_links`` (#1725).

        Returns:
            :class:`~markdown_vault_core.types.EditResult`.

        Raises:
            SubmodulePathError: If *path* lies inside a git submodule or
                nested repository (#1564, #1949).
            EditConflictError: If *old_text* is not found or appears more than
                once.
            ReadOnlyError: If the vault is read-only.
            ConcurrentModificationError: If *if_match* is provided and does
                not match.
            DocumentNotFoundError: If the file does not exist.
            InvalidRequestError: If *path* has a ``..`` segment, is closed to
                clients, escapes the source directory or names an
                ``index.md`` the server generates (#1419).
        """
        path = self._admit(path)
        result = self._with_link_report(
            path,
            report_unresolved_links,
            lambda: self._doc_mgr.edit(
                path,
                old_text=old_text,
                new_text=new_text,
                if_match=if_match,
                line_start=line_start,
                line_end=line_end,
            ),
        )
        if self._convention_maintainer is not None:
            self._convention_maintainer.maintain(path, "edit")
        return result

    def append(
        self,
        path: str,
        content: str,
        if_match: str | None = None,
        *,
        create_if_missing: bool = False,
        report_unresolved_links: bool = False,
    ) -> WriteResult:
        """Append text to the end of a document without reading it first (#980).

        A newline is inserted between the existing content and *content*
        when the file does not already end with one.

        Args:
            path: Relative document path.
            content: Text to append (must be non-empty).
            if_match: Optional etag for optimistic concurrency; see
                :meth:`WriterFacet.write`.
            create_if_missing: When ``True``, create a missing document with
                *content* as its body instead of raising.
            report_unresolved_links: When ``True``, wait for the index to take
                in the append and set the result's ``unresolved_links``
                (#1725).

        Returns:
            :class:`~markdown_vault_core.types.WriteResult`.

        Raises:
            SubmodulePathError: If *path* lies inside a git submodule or
                nested repository (#1564, #1949).
            ReadOnlyError: If the vault is read-only.
            DocumentNotFoundError: If the file does not exist and
                *create_if_missing* is ``False``.
            ConcurrentModificationError: If *if_match* is provided and does
                not match.
            InvalidRequestError: If *content* is empty, or *path* has a ``..``
                segment, is closed to clients, escapes the source directory
                or names an ``index.md`` the server generates (#1419).
        """
        path = self._admit(path)
        result = self._with_link_report(
            path,
            report_unresolved_links,
            lambda: self._doc_mgr.append(
                path,
                content,
                if_match=if_match,
                create_if_missing=create_if_missing,
            ),
        )
        if self._convention_maintainer is not None:
            self._convention_maintainer.maintain(path, "edit")
        return result

    def delete(self, path: str, if_match: str | None = None) -> DeleteResult:
        """Delete a document or attachment.

        Removes the file from disk and purges its entries from the FTS and
        vector indices.

        Args:
            path: Relative path of the document or attachment to remove.
            if_match: Optional etag for optimistic concurrency; see
                :meth:`WriterFacet.write`.

        Returns:
            :class:`~markdown_vault_core.types.DeleteResult`.

        Raises:
            SubmodulePathError: If *path* lies inside a git submodule or
                nested repository (#1564, #1949).
            ReadOnlyError: If the vault is read-only.
            ConcurrentModificationError: If *if_match* is provided and does
                not match.
            DocumentNotFoundError: If *path* does not exist.
            InvalidRequestError: If *path* has a ``..`` segment, is closed to
                clients, escapes the source directory or names an
                ``index.md`` the server generates (#1419).
        """
        path = self._admit(path)
        result = self._doc_mgr.delete(path, if_match=if_match)
        if self._convention_maintainer is not None and is_note(path):
            # The folder's listing still names the deleted note (#1609).
            self._convention_maintainer.refresh_indexes(
                [folder_of(path)], trigger_paths=[path]
            )
        return result

    def rename(
        self,
        old_path: str,
        new_path: str,
        if_match: str | None = None,
        *,
        update_links: bool = False,
        tolerate_link_rewrites: bool = False,
    ) -> RenameResult:
        """Rename or move a document or attachment.

        Moves the file on disk and updates the FTS / vector indices.  When
        *update_links* is ``True``, all wikilinks and markdown links in other
        documents that pointed to *old_path* are rewritten to *new_path*.
        For an attachment the flag does not apply (its references are not
        tracked as links) and the result's ``hint`` says so.

        Args:
            old_path: Current relative path of the document or attachment.
            new_path: Desired relative path after the move.
            if_match: Optional etag for optimistic concurrency; see
                :meth:`WriterFacet.write`.
            update_links: When ``True``, rewrite internal links across the
                vault to reflect the new path.  Defaults to ``False``.
            tolerate_link_rewrites: When ``True``, accept a note's stale
                *if_match* when every change since it is a link rewrite
                this vault made (#1492); the result's
                ``link_rewrites_since_etag`` counts them.  Defaults to
                ``False``, the strict whole-file check.

        Returns:
            :class:`~markdown_vault_core.types.RenameResult`.

        Raises:
            SubmodulePathError: If either path lies inside a git submodule
                or nested repository (#1564, #1949).
            ReadOnlyError: If the vault is read-only.
            ConcurrentModificationError: If *if_match* is provided and does
                not match, and *tolerate_link_rewrites* does not accept it.
            DocumentNotFoundError: If *old_path* does not exist.
            DocumentExistsError: If *new_path* already exists.
            InvalidRequestError: If *old_path* or *new_path* has a ``..``
                segment, is closed to clients, escapes the source directory
                or names an ``index.md`` the server generates (#1419).
        """
        old_path = self._admit(old_path, "old_path")
        new_path = self._admit(new_path, "new_path")
        result = self._doc_mgr.rename(
            old_path,
            new_path,
            if_match=if_match,
            update_links=update_links,
            tolerate_link_rewrites=tolerate_link_rewrites,
        )
        if (
            self._convention_maintainer is not None
            and is_note(new_path)
            and not is_okf_reserved_file(old_path)
            and not is_okf_reserved_file(new_path)
        ):
            # The old folder still lists the note; the new one does not yet
            # (#1609). Regenerating the nearest indexed level at or above the
            # new folder lists it there and indexes every missing level below
            # (#1647). A rename to or from a reserved name triggers nothing:
            # regenerating would overwrite the file just placed, and a
            # reserved-file change never triggers itself (#1414).
            maintainer = self._convention_maintainer
            maintainer.refresh_indexes(
                [folder_of(old_path)],
                trigger_paths=[old_path, new_path],
                create=[maintainer.indexed_anchor(folder_of(new_path))],
            )
        return result

    def move_folder(self, old_dir: str, new_dir: str) -> MoveFolderResult:
        """Move a folder subtree to a new prefix, rewriting links vault-wide.

        Moves every file under *old_dir* (notes, attachments, and other
        files) to the matching path under *new_dir* and rewrites all links
        across the vault that point into the moved subtree, including links
        between documents inside it.

        The move is atomic at the gate (a destination-file collision aborts
        before anything moves); link rewrites are best-effort.

        Args:
            old_dir: Relative source folder prefix (e.g. ``"drafts"``).
            new_dir: Relative target folder prefix (e.g. ``"archive/2026"``).

        Returns:
            :class:`~markdown_vault_core.types.MoveFolderResult`.

        Raises:
            SubmodulePathError: If *old_dir* lies in or holds a git submodule
                or nested repository,
                or a moved file would land inside one (#1564).
            ReadOnlyError: If the vault is read-only.
            DocumentNotFoundError: If *old_dir* is missing, not a directory,
                or empty.
            DocumentExistsError: If any destination file already exists.
            InvalidRequestError: If either path has a ``..`` segment, is
                closed to clients or escapes the vault, the two paths are
                nested, a moved file would land in a closed path through a
                link, or a moved ``index.md`` the server does not generate
                would land on one it does (#1419).
            OSError: If the OS raises during the move phase (e.g. a permission
                error or full disk). The collision gate prevents pre-existing
                destination clashes, but a mid-move OS error leaves the subtree
                partially moved with the index unchanged; reindex recovers.
        """
        old_dir, new_dir = self._paths.admit_folder_move(old_dir, new_dir)
        self._refuse_listing_landing(old_dir, new_dir)
        result = self._doc_mgr.move_folder(old_dir, new_dir)
        if self._convention_maintainer is not None:
            # The moved index.md files still list the old paths, and the old
            # parent still points at a subfolder that is gone (#1609). The
            # nearest indexed level above the destination gets it listed, with
            # every missing level between indexed (#1647).
            maintainer = self._convention_maintainer
            new_root = new_dir.strip("/")
            maintainer.refresh_indexes(
                [
                    *maintainer.subtree_folders(new_root),
                    folder_of(old_dir.strip("/")),
                ],
                trigger_paths=[old_dir, new_dir],
                create=[maintainer.indexed_anchor(folder_of(new_root))],
            )
        return result

    def _refuse_listing_landing(self, old_dir: str, new_dir: str) -> None:
        """Refuse a move that would put an authored ``index.md`` on a kept listing.

        A moved listing the server generates may go anywhere (#1419).
        """
        maintainer = self._convention_maintainer
        if maintainer is None:
            return
        found = maintainer.authored_listing_landing(old_dir, new_dir)
        if found is None:
            return
        try:
            self._doc_mgr.ensure_writable()
        except ReadOnlyError:
            return
        source, landing = found
        logger.info("okf_generated_listing_refused path=%s source=%s", landing, source)
        raise listing_move_refusal(new_dir, source, landing)

    def write_attachment(
        self,
        path: str,
        content: bytes,
        if_match: str | None = None,
    ) -> WriteResult:
        """Create or overwrite a non-.md attachment.

        Delegates to :meth:`DocumentManager.write_attachment`.

        Returns:
            :class:`~markdown_vault_core.types.WriteResult`.

        Raises:
            SubmodulePathError: If *path* lies inside a git submodule or
                nested repository (#1564, #1949).
            ReadOnlyError: If the vault is read-only.
            ConcurrentModificationError: If *if_match* is provided and does
                not match the current file hash, or *if_match* is supplied
                for a file that does not yet exist.
            DocumentExistsError: If write protection is enabled and *path*
                already exists while no *if_match* is supplied.
            InvalidRequestError: If the path has a ``..`` segment, is closed
                to clients, escapes the source directory, has an extension not
                in the allowlist or resolves to an ``index.md`` the server
                generates (#1419).
        """
        path = self._admit(path)
        return self._doc_mgr.write_attachment(path, content, if_match=if_match)
