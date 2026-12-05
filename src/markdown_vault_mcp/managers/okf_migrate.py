"""OKF migration transforms (#963): in-place mechanical vault conversions.

Phase 4 of `docs/design/okf.md` §7. Three one-shot transforms an LLM should
not perform note-by-note, each built on the existing write path
(:meth:`DocumentManager.write` — atomic write, read-only gate, index
dirtying, and the git-commit callback all come for free):

- :meth:`convert_links` rewrites resolvable wikilinks as OKF's recommended
  bundle-root-absolute markdown links, reusing the *already-resolved*
  outlink targets so the link graph is preserved edge-for-edge.
- :meth:`generate_index` (re)writes a reserved ``index.md`` progressive-
  disclosure listing from the notes the content store serves, preserving any
  existing frontmatter (notably the root ``okf_version`` declaration).
- :meth:`seed_log` seeds a reserved ``log.md`` change history from git.

Both generators write through the vault's
:class:`~markdown_vault_mcp.okf.ReservedFrontmatterPolicy`, so the reserved
files they produce carry the frontmatter the vault's own index gate requires
(#1174, #1175).

These are write tools gated on read-only mode only, not on a future
``OKF_WRITE`` flag (design §7): they are deliberate migrations, not ongoing
enforcement. The index-dependent transforms refresh prior queued writes
before reading their inputs (#1464); a refresh error refuses the transform.

Every write they issue is entered under
:func:`~markdown_vault_mcp._okf_write.okf_write_suppressed`, so on a vault
that *does* run the enforced-write layer a mechanical rewrite neither stamps
``generated`` nor otherwise changes provenance. That belongs here rather than in the
MCP tool handlers, where it used to live: being mechanical is a property of
the transform, and a library caller of ``vault.writer.okf_*`` gets the same
rewrite the tool does (#1401).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from markdown_vault_mcp._okf_write import okf_write_suppressed
from markdown_vault_mcp.exceptions import (
    DocumentUnreadableError,
    InvalidRequestError,
    VaultUnavailableError,
)
from markdown_vault_mcp.okf import (
    OKF_LOG_TITLE,
    OKF_ROOT_INDEX_TITLE,
    OkfConvertResult,
    OkfIndexResult,
    OkfLogResult,
    ReservedFrontmatterPolicy,
    build_index_markdown,
    build_log_markdown,
    compose_regenerated_reserved,
    convert_wikilinks_to_markdown,
    is_bundle_member_path,
    is_okf_reserved_file,
)
from markdown_vault_mcp.utils import normalize_folder

if TYPE_CHECKING:
    from collections.abc import Callable

    from markdown_vault_mcp.managers.document import DocumentManager
    from markdown_vault_mcp.managers.git_query import GitQueryManager
    from markdown_vault_mcp.managers.link import LinkManager
    from markdown_vault_mcp.managers.search import SearchManager
    from markdown_vault_mcp.types import ListedNote

logger = logging.getLogger(__name__)


class OkfMigrationManager:
    """Orchestrate the OKF migration transforms over existing managers."""

    def __init__(
        self,
        *,
        doc_mgr: DocumentManager,
        link_mgr: LinkManager,
        search_mgr: SearchManager,
        git_query_mgr: GitQueryManager,
        require_built: Callable[[], None],
        reserved_frontmatter: ReservedFrontmatterPolicy | None = None,
    ) -> None:
        """Hold the collaborators the transforms delegate to.

        Args:
            doc_mgr: Reads (raw content, TOC, reserved-file existence) and
                writes (the shared write path); supplies the read-only gate
                and git-commit callback.
            link_mgr: Resolved outlinks for the link converter.
            search_mgr: The served notes a listing is built from, with their
                metadata, and the index's notes for the link converter.
            git_query_mgr: Vault-wide history for the log seeder.
            require_built: Index-readiness gate; the link/TOC-dependent
                transforms call it first.
            reserved_frontmatter: Frontmatter policy for the generated
                reserved files, so they satisfy the vault's own index gate
                (#1174, #1175). Defaults to the no-required-fields policy,
                which writes frontmatter only where one already exists.
        """
        self._doc_mgr = doc_mgr
        self._link_mgr = link_mgr
        self._search_mgr = search_mgr
        self._git_query_mgr = git_query_mgr
        self._require_built = require_built
        self._reserved_frontmatter = reserved_frontmatter or ReservedFrontmatterPolicy()

    def convert_links(self, *, folder: str | None = None) -> OkfConvertResult:
        """Rewrite resolvable wikilinks as root-absolute markdown links.

        Notes inside a git submodule are left out, since a write there would
        never be committed (#1564).

        Args:
            folder: Restrict to this folder subtree; ``None`` covers the
                whole vault, ``""`` the bundle root only.  Folded through
                :func:`~markdown_vault_mcp.utils.normalize_folder`.

        Returns:
            An :class:`~markdown_vault_mcp.okf.OkfConvertResult`.

        Raises:
            ReadOnlyError: If the vault is read-only.
            SubmodulePathError: If *folder* lies inside a git submodule.
            DocumentUnreadableError: If a note it rewrites exists but cannot be
                read (#1608). Notes converted before it keep their changes.
            IndexUnavailableError: If the index is not built.
            TimeoutError: If the queued index refresh exceeds its wait budget.
        """
        self._doc_mgr.ensure_writable()
        self._doc_mgr.ensure_index_current()
        self._require_built()
        folder = normalize_folder(folder)
        if folder:
            self._doc_mgr.refuse_folder_in_submodule(folder, "folder")
        files_changed = 0
        converted = 0
        skipped = 0
        scanned = 0
        in_submodules = 0
        # Every write a transform issues is mechanical: it must not re-stamp
        # provenance or clear a human attestation, whichever entry point
        # called it (#1401).
        with okf_write_suppressed():
            for note in self._search_mgr.list_indexed(folder=folder):
                if self._doc_mgr.in_submodule(note.path):
                    in_submodules += 1
                    continue
                scanned += 1
                outlinks = self._link_mgr.get_outlinks(note.path)
                if not any(link.link_type == "wikilink" for link in outlinks):
                    continue
                note_content = self._doc_mgr.read(note.path)
                if note_content is None:  # pragma: no cover - deleted mid-scan
                    continue
                new_content, n_conv, n_skip = convert_wikilinks_to_markdown(
                    note_content.content, outlinks
                )
                converted += n_conv
                skipped += n_skip
                if new_content != note_content.content:
                    self._doc_mgr.write(note.path, new_content, allow_overwrite=True)
                    files_changed += 1
        if in_submodules:
            logger.info(
                "okf_convert_links_submodule_notes_skipped notes=%d", in_submodules
            )
        return OkfConvertResult(
            files_changed=files_changed,
            links_converted=converted,
            links_skipped=skipped,
            notes_scanned=scanned,
        )

    def generate_index(
        self, *, folder: str = "", designated: Callable[[str], bool] | None = None
    ) -> OkfIndexResult:
        """Generate a reserved ``index.md`` listing for *folder*.

        The listing is built from the notes the content store serves, one
        walk of *folder*'s subtree, not from what the index admits (#1442):
        the exclude patterns narrow nothing here, a note the index holds no
        row for is listed with the title and description its own frontmatter
        gives, including a note missing a required field, which the index
        does not admit. A subtree the walk could not read in full is not
        regenerated at all.

        Progressive disclosure (OKF spec): the listing carries only the
        folder's *immediate* notes plus a pointer to each immediate
        subfolder's own ``index.md`` — it does not flatten the whole
        subtree, so each level defers depth to the level below. A subfolder
        without an ``index.md`` gets one generated the same way, down to the
        deepest level, so no pointer names a missing file (#1647), unless
        *designated* leaves that subfolder out (#2380); an existing
        subfolder index is pointed at and left as it is. Existing
        frontmatter is preserved (the root ``index.md``'s ``okf_version``
        declaration must survive regeneration), and any field the vault
        requires but the file lacks is seeded, so a freshly generated index
        is not itself excluded from the index that produced it (#1175). A
        subfolder inside a git submodule is never given an index, since a
        write there would never be committed (#1564); it gets a pointer only
        when it ships its own ``index.md``.

        Args:
            folder: Vault-relative folder (``""`` for the bundle root).
                Folded through
                :func:`~markdown_vault_mcp.utils.normalize_folder`, so the
                path arithmetic below is never handed a spelling with
                surrounding slashes.
            designated: Restricts the subfolders this call descends into to
                the operator's designation (#2380): a subfolder it does not
                designate gets no generated index, and a pointer only when it
                already has its own ``index.md``, which is left as it is.
                ``None``, for an explicit migration call, restricts nothing.
                Contributed by salmonumbrella in #2210.

        Returns:
            An :class:`~markdown_vault_mcp.okf.OkfIndexResult`.

        Raises:
            ReadOnlyError: If the vault is read-only.
            SubmodulePathError: If *folder* lies inside a git submodule.
            InvalidRequestError: If *folder* holds an entry whose name differs
                from ``index.md`` only by case (OKF 0.3 §6, #2454). A
                subfolder in that state gets no index and no pointer.
            DocumentUnreadableError: If the folder's ``index.md`` exists but
                cannot be read; it is left untouched (#1608).
            VaultUnavailableError: If the store could not read all of
                *folder*'s subtree; nothing is written (storage north star:
                "unavailable, never empty").
            IndexUnavailableError: If the index is not built.
            TimeoutError: If the queued index refresh exceeds its wait budget.
        """
        self._doc_mgr.ensure_writable()
        self._doc_mgr.ensure_index_current()
        self._require_built()
        folder = normalize_folder(folder) or ""
        self._doc_mgr.refuse_folder_in_submodule(folder, "folder")
        self._refuse_case_collision(f"{folder}/index.md" if folder else "index.md")
        # One walk for the whole subtree, before anything is written: every
        # subfolder index made below is listed from it (#1442).
        notes = self._search_mgr.list_served_notes(folder=folder)
        if notes is None:
            where = f"folder {folder!r}" if folder else "the vault root"
            raise VaultUnavailableError(
                f"Part of {where} could not be read, so its index.md was left as "
                "it is. The request was fine; retry later, and tell the user if "
                "it keeps failing."
            )
        return self._generate(folder, notes, designated)

    def _generate(
        self,
        folder: str,
        notes: list[ListedNote],
        designated: Callable[[str], bool] | None,
    ) -> OkfIndexResult:
        """Write *folder*'s listing from *notes*, its subtree's served notes.

        Args:
            folder: The normalized folder (``""`` for the bundle root).
            notes: The notes the store serves under *folder*, in path order.
            designated: As :meth:`generate_index` takes it.

        Returns:
            The result for *folder*, its created subfolder indexes included.
        """
        prefix = f"{folder}/" if folder else ""
        in_folder = [note for note in notes if note.path.startswith(prefix)]
        note_entries, subfolders = self._entries(prefix, in_folder)
        subfolders = {
            sub
            for sub in subfolders
            if not self._doc_mgr.in_submodule(prefix + sub)
            or self._has_index(prefix + sub)
        }
        if designated is not None:
            subfolders = {
                sub
                for sub in subfolders
                if designated(prefix + sub) or self._has_index(prefix + sub)
            }
        # Immediate notes first, then a pointer into each subfolder's index.
        entries = note_entries + [
            (f"{sub}/", f"/{prefix}{sub}/index.md", None) for sub in sorted(subfolders)
        ]
        created: list[str] = []
        for sub in sorted(subfolders):
            # A kept submodule subfolder has an index, so it is never generated.
            if self._has_index(f"{prefix}{sub}"):
                continue
            if self._case_collision(f"{prefix}{sub}/index.md") is not None:
                # No index can be made there, so no pointer may lead to one.
                entries.remove((f"{sub}/", f"/{prefix}{sub}/index.md", None))
                continue
            child = self._generate(f"{prefix}{sub}", in_folder, designated)
            created += [child.path, *child.created]

        index_path = f"{folder}/index.md" if folder else "index.md"
        existing = self._doc_mgr.read(index_path)
        existing_fm = existing.frontmatter if existing is not None else None
        preserved = bool(existing_fm)
        heading = folder.rsplit("/", 1)[-1] if folder else OKF_ROOT_INDEX_TITLE
        body = build_index_markdown(heading, entries)
        text = compose_regenerated_reserved(
            existing.content if existing is not None else None,
            self._reserved_frontmatter.build(
                existing_fm if preserved else None, title=heading
            ),
            body,
        )
        with okf_write_suppressed():
            self._doc_mgr.write(index_path, text, allow_overwrite=True)
        return OkfIndexResult(
            path=index_path,
            entries=len(entries),
            frontmatter_preserved=preserved,
            created=tuple(created),
        )

    @staticmethod
    def _entries(
        prefix: str, notes: list[ListedNote]
    ) -> tuple[list[tuple[str, str, str | None]], set[str]]:
        """The listing entries for the folder at *prefix*, and its subfolders.

        Only bundle members are listed or descended into (OKF 0.3 §3.2 rule
        4, #2451), and reserved files are not listed.

        Args:
            prefix: The folder's path with a trailing ``/``, ``""`` at the root.
            notes: The served notes under the folder.

        Returns:
            ``(title, link, description)`` per immediate note, and the names
            of the immediate subfolders holding a note.
        """
        note_entries: list[tuple[str, str, str | None]] = []
        subfolders: set[str] = set()
        for note in notes:
            rel = note.path[len(prefix) :]
            if not is_bundle_member_path(rel):
                continue
            if "/" in rel:
                # A deeper note: record its immediate subfolder, don't list it.
                subfolders.add(rel.split("/", 1)[0])
                continue
            if is_okf_reserved_file(rel):
                continue
            raw_desc = note.frontmatter.get("description")
            description = (
                raw_desc.strip()
                if isinstance(raw_desc, str) and raw_desc.strip()
                else None
            )
            note_entries.append((note.title, f"/{note.path}", description))
        return note_entries, subfolders

    def _case_collision(self, path: str) -> str | None:
        """The existing path that *path* would differ from only by case."""
        collision = self._doc_mgr.case_only_sibling(path)
        if collision is not None:
            logger.info(
                "okf_reserved_file_skipped path=%s reason=case_collision existing=%s",
                path,
                collision,
            )
        return collision

    def _refuse_case_collision(self, path: str) -> None:
        """Refuse to create *path* beside a name differing only by case (#2454).

        Raises:
            InvalidRequestError: If such an entry exists.
        """
        collision = self._case_collision(path)
        if collision is not None:
            raise InvalidRequestError(
                f"'{collision}' already exists and differs from '{path}' only "
                f"by case, so writing '{path}' would make two such paths. "
                f"Rename '{collision}' with rename first, or leave this folder "
                "without it."
            )

    def _has_index(self, folder: str) -> bool:
        """Whether *folder* has an ``index.md``; an unreadable one counts.

        An index that exists but cannot be read is a file the listing may
        point at, and one ``generate_index`` must not overwrite (#1608).
        """
        try:
            return self._doc_mgr.read(f"{folder}/index.md") is not None
        except DocumentUnreadableError:
            return True

    def seed_log(self, *, folder: str = "", limit: int = 100) -> OkfLogResult:
        """Seed a reserved ``log.md`` for *folder* from git history.

        Refuses to overwrite an existing ``log.md`` — a change history is
        hand-maintained after seeding, so clobbering it would destroy real
        content.

        *folder* both chooses where ``log.md`` is written and scopes its
        content: a folder seeds only the commits that touched that subtree,
        while the bundle root (``folder=""``) seeds the whole bundle's history
        (#974).

        The seeded file carries whatever frontmatter the vault requires, so
        the bundle's own change history is not excluded from ``search`` and
        ``list_documents`` by the gate this server enforces (#1174).

        Args:
            folder: Vault-relative folder (``""`` for the bundle root).
                Folded through
                :func:`~markdown_vault_mcp.utils.normalize_folder`.
            limit: Maximum commits to read (clamped to 100 by the git layer).

        Returns:
            An :class:`~markdown_vault_mcp.okf.OkfLogResult`.

        Raises:
            ReadOnlyError: If the vault is read-only.
            SubmodulePathError: If *folder* lies inside a git submodule.
            DocumentUnreadableError: If ``log.md`` exists but cannot be read;
                it is left untouched (#1608).
            FileExistsError: If ``log.md`` already exists in *folder*.
            InvalidRequestError: If *folder* holds an entry whose name differs
                from ``log.md`` only by case (OKF 0.3 §6, #2454).
        """
        self._doc_mgr.ensure_writable()
        folder = normalize_folder(folder) or ""
        self._doc_mgr.refuse_folder_in_submodule(folder, "folder")
        log_path = f"{folder}/log.md" if folder else "log.md"
        self._refuse_case_collision(log_path)
        if self._doc_mgr.read(log_path) is not None:
            raise FileExistsError(
                f"{log_path} already exists; seeding would overwrite the "
                "change history. Remove or rename it first."
            )
        # A folder scopes history to its subtree; the bundle root (folder="")
        # falls back to whole-vault history via path=None.
        history = self._git_query_mgr.get_history(path=folder or None, limit=limit)
        body, commits, dates = build_log_markdown(history)
        with okf_write_suppressed():
            self._doc_mgr.write(
                log_path,
                body,
                frontmatter=self._reserved_frontmatter.build(None, title=OKF_LOG_TITLE),
            )
        return OkfLogResult(path=log_path, commits=commits, dates=dates)
