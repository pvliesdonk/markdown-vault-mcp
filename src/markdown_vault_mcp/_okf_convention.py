"""OKF reserved-file upkeep (#964, design §6 phase 5b).

The ``index.md`` / ``log.md`` shapes maintained here are the spec's §8 and §9,
recorded in ``docs/design/reference/okf-v0.2.md``.

After a successful content write (``write`` / ``edit``), the server keeps
the affected folder's reserved files current: it appends a dated bullet to
that folder's ``log.md`` and refreshes its ``index.md`` listing, each only
under its own operator grant (``OKF_MAINTAIN_LOG``, ``OKF_MAINTAIN_INDEX``;
#2380). These are
*secondary* writes riding the primary write — they flow through the same
single-writer index path and git-commit callback as any other write (they are
issued through :class:`DocumentManager`), and any failure degrades to a logged
``WARNING`` without disturbing the already-committed primary write.

The maintainer is built only when either upkeep grant is set, and it checks
``detector.state().server_actions_active`` on every call; a grant keeps that
on whatever the declaration says (#2487). ``OKF_WRITE`` stamps and grants no
upkeep.
The secondary writes are done under :func:`okf_write_suppressed` so the
reserved files are not themselves provenance-stamped.

The maintainer also answers which listings it keeps
(:meth:`ConventionMaintainer.generated_listing_folder`), so the writer facet
can refuse a client change to one (#1419).
"""

from __future__ import annotations

import logging
import os
from contextlib import nullcontext
from datetime import date
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TYPE_CHECKING

from markdown_vault_mcp._commit_scope import auxiliary_commit_writes
from markdown_vault_mcp._okf_write import current_okf_intent, okf_write_suppressed
from markdown_vault_mcp.config_sections.content import ContentConfig
from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.okf import (
    OKF_LOG_TITLE,
    ReservedFrontmatterPolicy,
    append_okf_log_entry,
    is_bundle_member_path,
    is_okf_reserved_file,
)
from markdown_vault_mcp.scanner import strip_frontmatter_block
from markdown_vault_mcp.utils import folder_of, normalize_folder, resolve_inside
from markdown_vault_mcp.utils.fs import is_regular_file

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from contextlib import AbstractContextManager

    from markdown_vault_mcp.managers.document import DocumentManager
    from markdown_vault_mcp.managers.okf_migrate import OkfMigrationManager
    from markdown_vault_mcp.okf import OkfDetector
    from markdown_vault_mcp.okf_capabilities import OkfCapabilities
    from markdown_vault_mcp.types import WriteOperation

logger = logging.getLogger(__name__)

#: Human-readable verb per maintained operation, for the ``log.md`` bullet.
_OPERATION_VERB: dict[str, str] = {"write": "wrote", "edit": "edited"}


def folder_is_designated(folder: str, patterns: tuple[str, ...]) -> bool:
    """Return whether a folder matches the operator's designation patterns.

    Patterns match whole path segments: ``*`` and ``?`` stay inside one
    segment and only ``**`` crosses separators, so ``a/**`` does not
    designate ``a`` itself. The empty folder is the vault root, matched by
    ``.`` (or ``/``, ``./``) and by ``**``. Leading ``./`` or ``/`` and a
    trailing ``/`` in a pattern are ignored. Matching is case-sensitive.
    Contributed by salmonumbrella in #2210.

    Args:
        folder: Vault-relative folder, or an empty string for the root.
        patterns: The designation patterns (``OKF_GENERATED_INDEXES``).

    Returns:
        Whether any pattern matches the folder.
    """

    def matches(parts: tuple[str, ...], glob: tuple[str, ...]) -> bool:
        if not glob:
            return not parts
        if glob[0] == "**":
            if not glob[1:]:
                return bool(parts)
            return matches(parts, glob[1:]) or (
                bool(parts) and matches(parts[1:], glob)
            )
        return (
            bool(parts)
            and fnmatchcase(parts[0], glob[0])
            and matches(parts[1:], glob[1:])
        )

    for pattern in patterns:
        glob = tuple(
            part
            for part in (normalize_folder(pattern) or "").split("/")
            if part and part != "."
        )
        if not folder:
            if not glob or glob == ("**",):
                return True
        elif matches(tuple(folder.split("/")), glob):
            return True
    return False


def _listing_place(folder: str) -> str:
    return f"folder '{folder}'" if folder else "the vault root"


def listing_refusal(argument: str, path: str, folder: str) -> InvalidRequestError:
    """Build the refusal of a client change to a generated listing (#1419).

    Args:
        argument: The tool parameter that named *path*.
        path: The path as admitted.
        folder: The listing's folder, from
            :meth:`ConventionMaintainer.generated_listing_folder`.

    Returns:
        The error to raise: the request must change, so tools report it at
        INFO.
    """
    place = _listing_place(folder)
    return InvalidRequestError(
        f"{argument} {path!r} is the index.md listing this server generates "
        f"for {place}, so it takes no changes from a client. Write, edit, "
        f"rename or delete the notes in {place} instead; the server "
        "regenerates the listing from them."
    )


def listing_move_refusal(
    new_dir: str, source: str, landing: str
) -> InvalidRequestError:
    """Build the refusal of a folder move onto a generated listing (#1419).

    Args:
        new_dir: The destination folder as admitted.
        source: The authored ``index.md`` the move would carry.
        landing: Where it would land: a listing the server generates.

    Returns:
        The error to raise, reported at INFO.
    """
    return InvalidRequestError(
        f"new_dir {new_dir!r} would move {source!r} to {landing!r}, the "
        "index.md listing this server generates for "
        f"{_listing_place(folder_of(landing))}, which would replace it. Pass "
        f"another new_dir, or rename {source!r} first."
    )


class ConventionMaintainer:
    """Keep a written note's folder ``log.md`` / ``index.md`` current (#964)."""

    def __init__(
        self,
        *,
        doc_mgr: DocumentManager,
        okf_migrate: OkfMigrationManager,
        detector: OkfDetector,
        maintain_index: bool = False,
        maintain_log: bool = False,
        generated_indexes: tuple[str, ...] = (),
        sync_index: Callable[[], object] | None = None,
        write_lock: AbstractContextManager[object] | None = None,
        today: Callable[[], date] = date.today,
        reserved_frontmatter: ReservedFrontmatterPolicy | None = None,
        source_dir: Path | None = None,
        capabilities: OkfCapabilities | None = None,
    ) -> None:
        """Hold the collaborators the secondary writes delegate to.

        Args:
            doc_mgr: Reads the current ``log.md`` and issues the secondary
                writes (the shared write path → single-writer index +
                git-commit callback).
            okf_migrate: Supplies :meth:`OkfMigrationManager.generate_index`
                for the ``index.md`` refresh.
            detector: OKF detector; ``server_actions_active`` is probed per write.
            maintain_index: The ``OKF_MAINTAIN_INDEX`` grant: refresh
                ``index.md`` listings. Off by default.
            maintain_log: The ``OKF_MAINTAIN_LOG`` grant: append to
                ``log.md``. Off by default.
            generated_indexes: The ``OKF_GENERATED_INDEXES`` patterns: the
                folders whose ``index.md`` the index grant may regenerate.
                Empty (the default) designates nothing, so no listing is
                regenerated; it never limits the log.
            sync_index: Optional preflight hook for existing integrations.
                Its return value is ignored. Vault leaves it unset because
                ``generate_index`` owns the required index refresh (#1464).
            write_lock: The vault's shared (re-entrant) write lock. The
                ``log.md`` read-modify-write is held under it so concurrent
                writes into the same folder cannot lost-update the log;
                :class:`DocumentManager.write` re-enters the same lock safely.
                ``None`` (tests) serialises nothing.
            today: Date provider (injectable for tests); defaults to
                :meth:`datetime.date.today`.
            reserved_frontmatter: Frontmatter policy for the maintained
                ``log.md``, so the log this maintainer rewrites on every
                write under the log grant satisfies the vault's own index
                gate (#1174).
                Defaults to the no-required-fields policy.
            source_dir: The vault root, used after a delete, rename or folder
                move to find which folders already carry an ``index.md``
                (#1609). ``None`` (tests) treats every folder as having one.
            capabilities: Resolved maintenance authority and folder scope.
                ``None`` preserves the legacy all-folders behavior.
        """
        self._doc_mgr = doc_mgr
        self._okf_migrate = okf_migrate
        self._detector = detector
        self._maintain_index_enabled = maintain_index
        self._maintain_log = maintain_log
        self._generated_indexes = generated_indexes
        self._sync_index = sync_index
        self._write_lock: AbstractContextManager[object] = (
            write_lock if write_lock is not None else nullcontext()
        )
        self._today = today
        self._reserved_frontmatter = reserved_frontmatter or ReservedFrontmatterPolicy()
        self._source_dir = source_dir
        self._capabilities = (
            capabilities or ContentConfig(okf_write=True).okf_capabilities
        )

    def _canonical(self, path: str) -> str:
        """Return the vault-relative identity of *path* after validation's resolution.

        Reuses the shared traversal guard, so ``.``/``..`` segments and symlink
        aliases fold to the same note or folder every write already targets.
        Designation, anchor choice and generated writes decide on this identity,
        never on the caller's spelling. The vault root is ``""``.
        """
        rel = Path(path)
        if self._source_dir is not None:
            rel = resolve_inside(path, self._source_dir)
            rel = rel.relative_to(self._source_dir.resolve())
        return "" if rel == Path() else rel.as_posix()

    def _designated(self, folder: str) -> bool:
        return folder_is_designated(self._canonical(folder), self._capabilities.folders)

    def _is_reserved(self, path: str) -> bool:
        """Whether *path* is a reserved file by its own spelling or its target's."""
        return is_okf_reserved_file(Path(path).as_posix()) or is_okf_reserved_file(
            self._canonical(path)
        )

    def is_reserved_path(self, path: str) -> bool:
        """Whether *path* names a reserved file, following an existing alias.

        Args:
            path: Vault-relative path to classify before a mutation moves it.

        Returns:
            Whether the path's spelling or resolved target is ``index.md`` or
            ``log.md``.
        """
        return self._is_reserved(path)

    def _destination_ok(self, folder: str, name: str) -> bool:
        """Whether *folder*'s generated reserved file *name* lands where it says.

        The resolved destination must be *name* in the folder's own canonical
        identity, so a leaf alias to a concept, another reserved file or
        another folder's file is never written through, existing or not.
        A folder reached through a directory alias still resolves to itself.
        """
        home = self._canonical(folder)
        try:
            return self._canonical(f"{folder}/{name}" if folder else name) == (
                f"{home}/{name}" if home else name
            )
        except InvalidRequestError:
            return False

    def _may_index(self, folder: str) -> bool:
        """Whether *folder*'s ``index.md`` may be generated automatically."""
        return self._designated(folder) and self._destination_ok(folder, "index.md")

    def generated_index(self, path: Path) -> bool:
        """Return whether this vault may regenerate the given index path.

        Args:
            path: Absolute candidate path.

        Returns:
            Whether this active vault designates the index for generation.
        """
        if (
            self._source_dir is None
            or path.name != "index.md"
            or not self._capabilities.index
        ):
            return False
        try:
            folder = self._canonical(str(path.parent))
            return self._detector.state().active and self._may_index(folder)
        except (ValueError, InvalidRequestError):
            return False

    def refresh_generated(self, paths: list[Path]) -> None:
        """Regenerate still-designated, existing pending index paths.

        Args:
            paths: Absolute paths awaiting regeneration.
        """
        with okf_write_suppressed(), auxiliary_commit_writes():
            for path in paths:
                if not self.generated_index(path):
                    continue
                folder = self._canonical(str(path.parent))
                if self._has_index(folder):
                    self._refresh_index(folder)

    def _may_log(self, folder: str) -> bool:
        """Whether a write into *folder* may append to its ``log.md``."""
        return self._capabilities.log == "writes" and self._destination_ok(
            folder, "log.md"
        )

    def _maintain_index(self, folder: str) -> None:
        """Refresh the nearest indexed level at or above *folder* if allowed."""
        anchor = self.indexed_anchor(folder)
        if self._may_index(anchor):
            self._refresh_index(anchor)

    def maintain(self, path: str, operation: WriteOperation) -> None:
        """Refresh the written note's folder ``log.md`` and its listing.

        The listing refreshed is the folder's ``index.md``, or, when the
        folder has none, the nearest indexed designated ancestor's, which
        creates an ``index.md`` at each missing designated level down to the
        note (#1647, #2380).

        A no-op unless *operation* is a content write (``write`` / ``edit``)
        while the server's own OKF actions are on, and never for a write whose
        target is itself a reserved file (that would recurse and is not a
        maintenance trigger). The log is appended only under the log grant, in
        any folder, and the listing refreshed only under the index grant and
        only when the operator designates it as generated (#2380).
        Never raises — each secondary write is isolated so one failure neither
        blocks the other nor rolls back the primary write.

        Args:
            path: Vault-relative path of the note the primary write landed on.
            operation: The primary write operation.
        """
        if operation not in ("write", "edit"):
            return
        intent = current_okf_intent()
        if intent is not None and intent.suppress:
            # A suppressed write (okf_verify's attestation, a mechanical
            # transform) gets neither provenance stamping nor maintenance.
            return
        if self._is_reserved(path):
            return
        if not is_bundle_member_path(Path(path).as_posix()):
            # Not part of the bundle (OKF 0.3 §3.2 rule 4): the server keeps
            # no log or listing for it on its own (#2451).
            return
        if not self._detector.state().server_actions_active:
            return
        spelled = Path(path).as_posix()
        path = self._canonical(path)
        folder = folder_of(path)
        # A symlink alias may resolve into an undesignated folder. The log
        # grant is independent of index designation for ordinary paths, but
        # following an alias must not let a designated spelling write the
        # target folder's reserved files (#2221).
        if spelled != path and not self._designated(folder):
            return
        with okf_write_suppressed(), auxiliary_commit_writes():
            if self._maintain_log and self._may_log(folder):
                self._append_log(folder, path, operation)
            if self._maintain_index_enabled:
                # A note in a folder without an index is listed from the
                # nearest indexed level, which indexes every missing
                # designated level below (#1647); an undesignated anchor's
                # listing is left as it is (#2380).
                self._maintain_index(folder)

    def refresh_indexes(
        self,
        folders: Iterable[str],
        *,
        trigger_paths: Iterable[str],
        create: Iterable[str] = (),
    ) -> None:
        """Refresh folder ``index.md`` files after a delete, rename or move.

        A designated folder in *folders* is refreshed only if it already has an
        ``index.md``: the change can only have made that listing stale. A
        folder in *create* is refreshed regardless, as a folder a note was
        written into is (#1609). Only designated folders are refreshed, and
        nothing without the index grant (#2380). The
        same guards as :meth:`maintain` apply: nothing while the server's OKF
        actions are off or under a suppressed
        intent, and nothing when every *trigger_paths* entry is a reserved
        file, whose change never triggers its own regeneration (#1414), or is
        not part of the bundle (a dot path, OKF 0.3 §3.2 rule 4, #2451). A dot
        folder's listing is never refreshed. ``log.md`` is left to the log
        design; only the listings are kept current here. Never raises.

        Args:
            folders: Folders whose existing listing may be stale.
            trigger_paths: The vault-relative paths the change touched.
            create: Folders a note arrived in, refreshed even without an
                ``index.md`` yet when designated.
        """
        if not self._maintain_index_enabled or not self._maintains_after(trigger_paths):
            return
        wanted = [f for f in folders if self.is_designated(f) and self._has_index(f)]
        made = [f for f in create if self.is_designated(f)]
        with okf_write_suppressed(), auxiliary_commit_writes():
            for folder in dict.fromkeys([*wanted, *made]):
                # A folder outside the bundle keeps no server listing (#2451).
                if is_bundle_member_path(folder):
                    self._refresh_index(folder)

    def subtree_folders(self, root: str) -> list[str]:
        """Return vault-owned non-hidden folders under *root*, vault-relative.

        After a folder move these are the folders whose ``index.md`` moved
        along, still listing the old paths (#1609).

        Args:
            root: Vault-relative folder (``""`` for the vault root).

        Returns:
            *root* first, then its descendants in walk order, omitting git
            submodules and their descendants. Empty when *root* is inside a
            submodule; only *root* when no vault directory is known.
        """
        if self._doc_mgr.in_submodule(root):
            return []
        if self._source_dir is None:
            return [root]
        base = self._source_dir / root if root else self._source_dir
        found = [root]
        for dirpath, dirnames, _files in os.walk(base):
            dirnames[:] = sorted(
                d
                for d in dirnames
                if not d.startswith(".")
                and not self._doc_mgr.in_submodule(
                    Path(dirpath, d).relative_to(self._source_dir).as_posix()
                )
            )
            for name in dirnames:
                found.append(
                    Path(dirpath, name).relative_to(self._source_dir).as_posix()
                )
        return found

    def is_designated(self, folder: str) -> bool:
        """Whether the operator designates *folder*'s ``index.md`` as generated.

        Decided on the folder's resolved vault-relative path, so a directory
        symlink cannot reach an undesignated listing under a designated
        spelling. The folder's ``index.md`` must also resolve to that folder's
        own ``index.md``, so a leaf symlink cannot carry the regeneration to
        another listing or a note. Both are the path guards of #2210, by
        salmonumbrella. A folder or listing that cannot be resolved inside the
        vault is not designated, so it is preserved.

        Args:
            folder: Vault-relative folder (``""`` for the vault root).

        Returns:
            Whether a ``OKF_GENERATED_INDEXES`` pattern matches it and its
            ``index.md`` lands in it.
        """
        if not self._generated_indexes:
            return False
        canonical = self._canonical_folder(folder)
        if canonical is None or not folder_is_designated(
            canonical, self._generated_indexes
        ):
            return False
        listing = self._canonical_folder(f"{folder}/index.md" if folder else "index.md")
        return listing == (f"{canonical}/index.md" if canonical else "index.md")

    def generated_listing_folder(self, path: str) -> str | None:
        """Return the folder whose generated listing *path* is, while kept (#1419).

        The server keeps a folder's listing while the index grant is on, the
        server's own OKF actions are on and the operator designates the folder
        (:meth:`is_designated`). The path is resolved first, so a directory or
        leaf symlink that reaches such a listing is one too, and a designated
        ``index.md`` that is a symlink to another file is not. The check also
        covers a listing that does not exist yet, since the server would
        create it.

        Args:
            path: Vault-relative path a client asks to change.

        Returns:
            The listing's resolved folder (``""`` for the vault root), or
            ``None`` when *path* is not a listing the server keeps.
        """
        if not (self._maintain_index_enabled and self._generated_indexes):
            return None
        if Path(path).name != "index.md":
            return None
        return self.generated_listing_target_folder(path)

    def generated_listing_target_folder(self, path: str) -> str | None:
        """Return the generated-listing folder reached by *path*.

        This variant follows a symlink whose client spelling is an authored
        name.  Writer admission uses it after a rename so moving an alias to a
        generated ``index.md`` does not trigger a refresh of the listing that
        was moved away.

        Args:
            path: Vault-relative path to resolve.

        Returns:
            The resolved generated-listing folder, or ``None``.
        """
        canonical = self._canonical_folder(path)
        if canonical is None or Path(canonical).name != "index.md":
            return None
        folder = folder_of(canonical)
        if not is_bundle_member_path(canonical) or not self.is_designated(folder):
            return None
        if not self._detector.state().server_actions_active:
            return None
        return folder

    def authored_listing_landing(
        self, old_dir: str, new_dir: str
    ) -> tuple[str, str] | None:
        """Return an ``index.md`` a folder move would put onto a kept listing.

        A moved listing the server generates may land anywhere: where the
        destination is designated the server regenerates it there. One it
        does not generate may not land where it keeps a listing, since the
        next regeneration would replace it (#1419). The move's collision gate
        already refuses landing on an existing file.

        Args:
            old_dir: The admitted source folder of the move.
            new_dir: The admitted destination folder.

        Returns:
            ``(source, landing)`` for the first such ``index.md``, or ``None``.
        """
        if not (self._maintain_index_enabled and self._generated_indexes):
            return None
        old_root, new_root = old_dir.strip("/"), new_dir.strip("/")
        for folder in self.subtree_folders(old_root):
            source = f"{folder}/index.md" if folder else "index.md"
            if not self._has_index(folder) or (
                self.generated_listing_folder(source) is not None
            ):
                continue
            landing = (new_root + folder[len(old_root) :]).strip("/")
            target = f"{landing}/index.md" if landing else "index.md"
            if self.generated_listing_folder(target) is not None:
                return source, target
        return None

    def _canonical_folder(self, folder: str) -> str | None:
        """Return *folder*'s resolved vault-relative path, or ``None``.

        Works for a file path too: the ``index.md`` destination check above
        resolves one.
        """
        if self._source_dir is None:
            return folder
        try:
            resolved = resolve_inside(folder or ".", self._source_dir)
            rel = resolved.relative_to(self._source_dir.resolve())
        except (InvalidRequestError, OSError, RuntimeError, ValueError):
            # RuntimeError: a symlink loop on Python before 3.13.
            return None
        return "" if rel == Path() else rel.as_posix()

    def indexed_anchor(self, folder: str) -> str:
        """Return the nearest folder at or above *folder* with an ``index.md``.

        Regenerating that listing reaches *folder*: ``generate_index`` creates
        each missing designated subfolder index below it (#1647), so a note or
        folder arriving under unindexed levels is listed at every designated
        level (#1609). The climb stops below an undesignated parent (#2380),
        so the anchor may itself be undesignated; callers then leave it alone.

        Args:
            folder: Vault-relative folder (``""`` for the vault root).

        Returns:
            The anchor folder, or ``""`` when every level up to the root has
            no index and is designated.
        """
        current = self._canonical(folder)
        while current != "" and not self._has_index(current):
            parent = folder_of(current)
            if not self.is_designated(parent):
                # The climb never passes through a listing the operator did
                # not designate, since regenerating it is not allowed (#2380).
                break
            current = parent
        return current

    def _maintains_after(self, trigger_paths: Iterable[str]) -> bool:
        """Whether a structural change should refresh listings at all."""
        intent = current_okf_intent()
        if intent is not None and intent.suppress:
            return False
        if all(
            self._is_reserved(p) or not is_bundle_member_path(Path(p).as_posix())
            for p in trigger_paths
        ):
            return False
        return self._detector.state().server_actions_active

    def _has_index(self, folder: str) -> bool:
        """Whether *folder* already carries an ``index.md`` to keep current.

        A refused stat counts as "has one", so the refresh is attempted and
        its own handling logs any failure (#1625).
        """
        if self._source_dir is None:
            return True
        index = (
            self._source_dir / folder / "index.md"
            if folder
            else (self._source_dir / "index.md")
        )
        try:
            return is_regular_file(index)
        except OSError:
            return True

    def _append_log(self, folder: str, path: str, operation: WriteOperation) -> None:
        """Append a dated ``**Update**`` bullet to the folder's ``log.md``.

        The read-modify-write splits frontmatter from body itself. ``read()``
        hands back the *whole file*, block included, while ``write()`` puts a
        ``frontmatter=`` mapping above the body it is given — so the block has
        to come off the text before the append and be carried across as the
        mapping, or the log grows one more identical block per write (#1391).
        Carrying it across at all is #1174: frontmatter an operator seeded by
        hand to satisfy ``required_frontmatter`` must survive the rewrite, or
        the vault's own change history stops being indexed.
        """
        log_path = f"{folder}/log.md" if folder else "log.md"
        if self._skips_case_collision(log_path):
            return
        verb = _OPERATION_VERB.get(operation, operation)
        summary = f"**Update**: {verb} `{path}`"
        try:
            # Hold the shared write lock across the read-modify-write so two
            # concurrent writes into the same folder cannot both read the same
            # log and clobber each other's bullet (lost update). write()
            # re-enters this same re-entrant lock.
            with self._write_lock:
                existing = self._doc_mgr.read(log_path)
                body = (
                    strip_frontmatter_block(existing.content)
                    if existing is not None
                    else None
                )
                new_text = append_okf_log_entry(
                    body, date=self._today().isoformat(), summary=summary
                )
                self._doc_mgr.write(
                    log_path,
                    new_text,
                    frontmatter=self._reserved_frontmatter.build(
                        existing.frontmatter if existing is not None else None,
                        title=OKF_LOG_TITLE,
                    ),
                    allow_overwrite=True,
                )
        except Exception:
            logger.warning("okf_convention_log_failed path=%s", log_path, exc_info=True)

    def _skips_case_collision(self, path: str) -> bool:
        """Whether upkeep must not create *path*: a name differs only by case."""
        collision = self._doc_mgr.case_only_sibling(path)
        if collision is None:
            return False
        logger.info(
            "okf_convention_skipped path=%s reason=case_collision existing=%s",
            path,
            collision,
        )
        return True

    def _refresh_index(self, folder: str) -> None:
        """Regenerate the folder's ``index.md`` from the (drained) listing.

        Skipped, with an INFO line, when the folder holds a name differing
        from ``index.md`` only by case (OKF 0.3 §6, #2454).
        """
        index_path = f"{folder}/index.md" if folder else "index.md"
        if self._skips_case_collision(index_path):
            return
        try:
            if self._sync_index is not None:
                self._sync_index()
            self._okf_migrate.generate_index(
                folder=folder, designated=self.is_designated
            )
        except Exception:
            logger.warning(
                "okf_convention_index_failed path=%s", index_path, exc_info=True
            )
