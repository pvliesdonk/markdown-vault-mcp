"""Folder navigation listings built from the served notes (#1442).

OKF north star: "An automatically generated directory listing can be a
deterministic projection of current bundle inventory and metadata", and
"For navigation, the default should be to serve an existing index as
authored, and synthesize useful navigation when necessary."

:func:`listing_entries` is the one rule for what a folder's listing names,
shared by the ``index.md`` the server writes
(:meth:`~markdown_vault_mcp.managers.okf_migrate.OkfMigrationManager.generate_index`)
and the listing it synthesizes without writing (:func:`synthesize_navigation`):
the folder's non-reserved member notes, then a pointer per subfolder holding
a member note. Membership is OKF's dot-prefix rule (§3.2 rule 4), on each
note's spelling and on where the store says it really lies
(:class:`~markdown_vault_mcp.okf.BundleMembership`, #2683); no exclude
setting plays a part.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from markdown_vault_mcp.okf import (
    OKF_ROOT_INDEX_TITLE,
    build_index_markdown,
    is_okf_reserved_file,
)
from markdown_vault_mcp.types import FolderNavigation, NavigationEntry

if TYPE_CHECKING:
    from markdown_vault_mcp.okf import BundleMembership
    from markdown_vault_mcp.types import ListedNote


def listing_entries(
    prefix: str, notes: list[ListedNote], membership: BundleMembership
) -> tuple[list[tuple[str, str, str | None]], set[str]]:
    """The listing entries for the folder at *prefix*, and its subfolders.

    Only bundle members are listed or descended into (OKF 0.3 §3.2 rule
    4, #2451), and reserved files are not listed. A note is judged by its
    whole path, so a link into a dot folder is no member (#2683).

    Args:
        prefix: The folder's path with a trailing ``/``, ``""`` at the root.
        notes: The served notes under the folder.
        membership: Judges which served notes are bundle members.

    Returns:
        ``(title, link, description)`` per immediate note, and the names
        of the immediate subfolders holding a note.
    """
    note_entries: list[tuple[str, str, str | None]] = []
    subfolders: set[str] = set()
    for note in notes:
        rel = note.path[len(prefix) :]
        if not membership.contains(note.path):
            continue
        if "/" in rel:
            # A deeper note: record its immediate subfolder, don't list it.
            subfolders.add(rel.split("/", 1)[0])
            continue
        if is_okf_reserved_file(rel):
            continue
        raw_desc = note.frontmatter.get("description")
        description = (
            raw_desc.strip() if isinstance(raw_desc, str) and raw_desc.strip() else None
        )
        note_entries.append((note.title, f"/{note.path}", description))
    return note_entries, subfolders


def synthesize_navigation(
    folder: str, notes: list[ListedNote], membership: BundleMembership
) -> FolderNavigation:
    """Build *folder*'s navigation listing from its served notes, without writing it.

    The listing names what :func:`listing_entries` names. A subfolder links
    to its own ``index.md`` where the notes hold one, and to the folder
    otherwise, since no index is created for it.

    Args:
        folder: The normalized folder, ``""`` for the vault root.
        notes: The notes the store serves under *folder*, in path order.
        membership: Judges which served notes are bundle members.

    Returns:
        A ``synthesized`` :class:`~markdown_vault_mcp.types.FolderNavigation`.
    """
    prefix = f"{folder}/" if folder else ""
    note_entries, subfolders = listing_entries(prefix, notes, membership)
    served = {note.path for note in notes}
    listing = list(note_entries)
    entries = [
        NavigationEntry(link[1:], "note", title, description)
        for title, link, description in note_entries
    ]
    for sub in sorted(subfolders):
        path = f"{prefix}{sub}"
        index = f"{path}/index.md"
        listing.append(
            (f"{sub}/", f"/{index}" if index in served else f"/{path}/", None)
        )
        entries.append(NavigationEntry(path, "folder", sub, None))
    heading = folder.rsplit("/", 1)[-1] if folder else OKF_ROOT_INDEX_TITLE
    return FolderNavigation(
        folder=folder,
        source="synthesized",
        content=build_index_markdown(heading, listing),
        entries=tuple(entries),
    )
