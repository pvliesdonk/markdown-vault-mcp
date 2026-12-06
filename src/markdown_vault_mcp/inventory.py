"""The served content classified by role, bundle membership and state (#1442).

What exists comes from the content store's listing
(:class:`~markdown_vault_mcp.types.ContentListing`), never from the index.
Each entry is then classified from what the store gives (its path, kind and
a bounded read of its frontmatter) and from facts the index holds about it:

- **Role**, by OKF's rules alone: an attachment; ``index.md`` is navigation
  and ``log.md`` history (§3.1); another note is a concept when its
  frontmatter carries a non-empty ``type``, and untyped otherwise (§3.2,
  §11.2: a null, an empty string and an empty list are absent). A
  non-reserved note whose frontmatter could not be read has no role.
- **Membership** of the bundle rooted at ``bundle_root``: the dot prefix
  (§3.2 rule 4) relative to that root, on the path's spelling and on where
  the store says it really lies (:class:`~markdown_vault_mcp.okf.BundleMembership`,
  #2683). A folder ``index.md`` carrying
  frontmatter inside it is a bundle root inside a bundle, reported as a
  structural problem and never resolved one way.
- **Frontmatter state**: ``ok`` (no block, or a block that parses as a
  mapping), ``malformed``, or ``unreadable``.
- **Retrieval state**, read from the index as a fact: ``searchable``,
  ``index_excluded``, ``not_admitted`` (a required field is missing),
  ``tombstoned`` (another skip the index recorded) or ``not_indexed_yet``.

The classification is pure; :func:`classify_listing` takes the store's
bounded read as a callable.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Literal

import yaml

from markdown_vault_mcp.interfaces import ListsNoteStates
from markdown_vault_mcp.okf import (
    _block_is_mapping,
    _is_concept,
    is_okf_reserved_file,
)
from markdown_vault_mcp.scanner import (
    frontmatter_handler,
    parse_frontmatter,
    strip_frontmatter_block,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from markdown_vault_mcp.interfaces import KeywordIndex
    from markdown_vault_mcp.okf import BundleMembership
    from markdown_vault_mcp.types import ContentEntry, ContentKind, ContentListing

logger = logging.getLogger(__name__)

#: How much of a note is read for its frontmatter: as much as the conventions
#: resolver reads of a conventions file. A block that closes within it is
#: read whole, however long the body after it.
HEAD_READ_CHARS = 65536

Role = Literal["concept", "navigation", "history", "untyped", "attachment"]
FrontmatterState = Literal["ok", "malformed", "unreadable"]
RetrievalState = Literal[
    "searchable", "index_excluded", "not_admitted", "tombstoned", "not_indexed_yet"
]
StructuralProblem = Literal["nested_bundle_root"]

#: The tombstone categories that mean "not admitted": the note lacks a field
#: the vault requires. Every other recorded skip is a tombstone.
_NOT_ADMITTED = frozenset({"missing_frontmatter"})


@dataclass(frozen=True)
class IndexFacts:
    """What the keyword index holds, read once, as facts about retrieval.

    Attributes:
        live: The paths of the notes search can return.
        tombstones: The skip category the index recorded per skipped path.
    """

    live: frozenset[str]
    tombstones: Mapping[str, str]

    @classmethod
    def read(cls, index: KeywordIndex) -> IndexFacts:
        """Read the live paths and the tombstones from *index*.

        Args:
            index: The keyword index. One that lists note states
                (:class:`~markdown_vault_mcp.interfaces.ListsNoteStates`) is
                read without its frontmatter.

        Returns:
            The facts.
        """
        rows = (
            index.list_note_states()
            if isinstance(index, ListsNoteStates)
            else index.list_notes()
        )
        return cls(
            live=frozenset(row["path"] for row in rows),
            tombstones={
                row["path"]: row["skip_category"] for row in index.list_tombstones()
            },
        )


@dataclass(frozen=True)
class InventoryScope:
    """What a classification is relative to.

    Attributes:
        index: The index's facts about retrieval.
        is_index_excluded: Whether the index-exclude setting covers a path.
        membership: Judges a served path's bundle membership, by its spelling
            and by where the store says it really lies.
        bundle_root: The vault-relative root of the bundle membership is
            judged against (``""`` for the vault root), or ``None`` when no
            bundle is in scope.
    """

    index: IndexFacts
    is_index_excluded: Callable[[str], bool]
    membership: BundleMembership
    bundle_root: str | None = None


@dataclass(frozen=True)
class InventoryEntry:
    """One served content entry, classified.

    Attributes:
        path: Vault-relative path.
        kind: ``"note"`` or ``"attachment"``, as the store listed it.
        size: Size in bytes, ``None`` when the store could not read it.
        role: The entry's OKF role; ``None`` for a non-reserved note whose
            frontmatter could not be read.
        member: Whether the entry is a member of the bundle in scope.
        frontmatter: The note's frontmatter state; ``None`` for an attachment.
        retrieval: How the index treats the note; ``None`` for an attachment.
        problems: Structural problems the entry shows.
    """

    path: str
    kind: ContentKind
    size: int | None
    role: Role | None
    member: bool
    frontmatter: FrontmatterState | None
    retrieval: RetrievalState | None
    problems: tuple[StructuralProblem, ...] = ()


@dataclass(frozen=True)
class Inventory:
    """The classified listing.

    Attributes:
        entries: Every entry of the listing, in its order.
        complete: The listing's own completeness: an incomplete walk makes
            an incomplete inventory.
    """

    entries: tuple[InventoryEntry, ...]
    complete: bool


@dataclass(frozen=True)
class NoteFrontmatter:
    """What a bounded read of a note's text says about its frontmatter.

    Attributes:
        state: ``ok`` (no block, or a block that parses as a mapping),
            ``malformed`` or ``unreadable``.
        has_block: Whether the text opens a frontmatter block.
        metadata: The parsed keys; empty unless *state* is ``ok``.
        body: The text after the block (the whole text when there is
            none), within the bound; empty unless *state* is ``ok``.
    """

    state: FrontmatterState
    has_block: bool
    metadata: Mapping[str, Any]
    body: str = ""


def classify_listing(
    listing: ContentListing,
    read_head: Callable[[str, int], str | None],
    scope: InventoryScope,
) -> Inventory:
    """Classify every entry of *listing*.

    Args:
        listing: What the content store serves.
        read_head: The store's bounded read
            (:meth:`~markdown_vault_mcp.source_probe.FileContentEnumerator.read_head`),
            called for notes only, with one character past
            :data:`HEAD_READ_CHARS` so a block that outgrows it is seen.
        scope: The index's facts and the bundle in scope.

    Returns:
        The inventory, as complete as the listing.
    """
    return Inventory(
        entries=tuple(
            classify_entry(
                entry,
                read_head(entry.path, HEAD_READ_CHARS + 1)
                if entry.kind == "note"
                else None,
                scope,
            )
            for entry in listing.entries
        ),
        complete=listing.complete,
    )


def classify_entry(
    entry: ContentEntry, head: str | None, scope: InventoryScope
) -> InventoryEntry:
    """Classify one content entry.

    Args:
        entry: The entry as the store listed it.
        head: For a note, the start of its text as the store's bounded read
            returned it (``None`` when unreadable); ignored for an attachment.
        scope: The index's facts and the bundle in scope.

    Returns:
        The classified entry.
    """
    member = scope.bundle_root is not None and scope.membership.contains(
        entry.path, scope.bundle_root
    )
    if entry.kind == "attachment":
        return InventoryEntry(
            entry.path, entry.kind, entry.size, "attachment", member, None, None
        )
    frontmatter = read_frontmatter(head)
    nested = (
        member
        and frontmatter.has_block
        and PurePosixPath(entry.path).name == "index.md"
        and entry.path != _root_index(scope.bundle_root)
    )
    return InventoryEntry(
        path=entry.path,
        kind=entry.kind,
        size=entry.size,
        role=_role(entry.path, frontmatter),
        member=member,
        frontmatter=frontmatter.state,
        retrieval=_retrieval(entry.path, scope),
        problems=("nested_bundle_root",) if nested else (),
    )


def _root_index(bundle_root: str | None) -> str:
    """The path of the bundle root's ``index.md``."""
    return f"{bundle_root}/index.md" if bundle_root else "index.md"


def read_frontmatter(head: str | None) -> NoteFrontmatter:
    """Read a note's frontmatter from the start of its text, as the audit does.

    A block opens on the first line only and an unclosed one is no block
    (``scanner.strip_frontmatter_block``). A block still open where the
    bounded read stopped cannot be told from an unclosed one, so it is
    unreadable, as is a note the store could not read. The text is parsed
    once; a caller that needs the keys or the body reads them here.

    Args:
        head: The start of the note's text as the store's bounded read
            returned it, one character past :data:`HEAD_READ_CHARS` so a
            block that outgrows the bound is seen; ``None`` when unreadable.

    Returns:
        The frontmatter's state, keys and the body after it.
    """
    if head is None:
        return NoteFrontmatter("unreadable", False, {})
    truncated = len(head) > HEAD_READ_CHARS
    text = head[:HEAD_READ_CHARS]
    has_block = strip_frontmatter_block(text) != text
    if not has_block:
        if truncated and frontmatter_handler(text) is not None:
            return NoteFrontmatter("unreadable", False, {})
        return NoteFrontmatter("ok", False, {}, text)
    try:
        post = parse_frontmatter(text)
    except yaml.YAMLError:
        return NoteFrontmatter("malformed", True, {})
    if not _block_is_mapping(text):
        return NoteFrontmatter("malformed", True, {})
    return NoteFrontmatter("ok", True, dict(post.metadata), post.content)


def _role(path: str, frontmatter: NoteFrontmatter) -> Role | None:
    """The note's role (§3.1, §3.2), or ``None`` when its text was unreadable."""
    if is_okf_reserved_file(path):
        return "navigation" if PurePosixPath(path).name == "index.md" else "history"
    if frontmatter.state == "unreadable":
        return None
    return "concept" if _is_concept(dict(frontmatter.metadata)) else "untyped"


def _retrieval(path: str, scope: InventoryScope) -> RetrievalState:
    """How the index treats *path*, read from its facts."""
    if path in scope.index.live:
        return "searchable"
    category = scope.index.tombstones.get(path)
    if category is not None:
        return "not_admitted" if category in _NOT_ADMITTED else "tombstoned"
    return "index_excluded" if scope.is_index_excluded(path) else "not_indexed_yet"
