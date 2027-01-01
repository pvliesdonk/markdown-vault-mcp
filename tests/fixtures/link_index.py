"""An in-memory link index built from note text, for small link tests.

Each note's markdown goes through the production parser
(:func:`markdown_vault_core.scanner.parse_note_content`), so frontmatter
aliases, wikilinks and reference definitions follow the real path; the rows
land in an in-memory :class:`~markdown_vault_core.fts_index.FTSIndex`, and
vault-wide wikilinks are resolved as a build resolves them. No file is read
and no thread is started, so a test using it can be small.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.scanner import parse_note_content

if TYPE_CHECKING:
    from collections.abc import Mapping


def link_index(notes: Mapping[str, str]) -> FTSIndex:
    """Build an in-memory index from vault-relative paths and their markdown.

    Args:
        notes: Each note's vault-relative path mapped to its full text,
            frontmatter included.

    Returns:
        An open in-memory index holding the notes, with wikilinks resolved.
        The caller closes it.
    """
    idx = FTSIndex(":memory:")
    idx.build_from_notes(
        parse_note_content(text.encode("utf-8"), path, 0.0)
        for path, text in notes.items()
    )
    idx.resolve_vault_wikilinks()
    return idx


def targets(idx: FTSIndex, source: str) -> list[str]:
    """Return the resolved target paths of a note's outlinks, in index order.

    Args:
        idx: The index to read.
        source: The linking note's vault-relative path.

    Returns:
        The ``target_path`` of each outlink row.
    """
    return [row["target_path"] for row in idx.get_outlinks(source)]
