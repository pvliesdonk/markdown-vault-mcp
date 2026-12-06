"""Reverse lookup of literal citation attribution over the served notes (#1442).

The keyword index answers for the notes it holds: their citation rows are
stored. A served note the index holds no live row for (index-excluded, not
indexed yet) is read from the content store at lookup time and its rows are
derived by the same rule the index applies (:func:`citation_edges`), so it
reports what it will report once indexed. No row is stored for it.
"""

from __future__ import annotations

import logging
import sys
from typing import TYPE_CHECKING, Any, NamedTuple

from markdown_vault_mcp.citations import (
    CITATION_MARKER_SCOPE,
    CITATION_SYNTAX,
    citation_edges,
)
from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.okf import (
    BundleMembership,
    is_okf_reserved_file,
    source_entries,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from markdown_vault_mcp.fts_index import FTSIndex
    from markdown_vault_mcp.interfaces import ContentEnumerator
    from markdown_vault_mcp.types import ListedNote

logger = logging.getLogger(__name__)

#: The index reads a note whole to derive its citation rows; so does the lookup.
_WHOLE_NOTE = sys.maxsize


class _CitationRow(NamedTuple):
    """One citation row of one note, as ``FTSIndex.get_citation_rows`` gives it."""

    path: str
    title: str
    label: str
    status: str
    occurrences: int


class CitationManager:
    """Find the served notes citing an exact source resource."""

    def __init__(
        self,
        fts: FTSIndex,
        okf_active: Callable[[], bool],
        *,
        content: ContentEnumerator,
        unindexed_notes: Callable[[], tuple[list[ListedNote], bool]],
        membership: BundleMembership | None = None,
    ) -> None:
        """Store the index, the content store and the notes outside the index.

        Args:
            fts: Index containing citation rows.
            okf_active: Whether OKF reserved-file rules currently apply.
            content: The content store: what it serves, and each note's text.
            unindexed_notes: The served notes the index holds no live row
                for, and whether the walk that found them was complete
                (:meth:`~markdown_vault_mcp.managers.search.SearchManager.list_unindexed_notes`).
            membership: Judges which notes are bundle members under OKF;
                ``None`` judges them where *content* locates them (#2683).
        """
        self._fts = fts
        self._okf_active = okf_active
        self._content = content
        self._unindexed_notes = unindexed_notes
        self._membership = membership or BundleMembership(content.locate)

    def find_citing(self, resource: str) -> dict[str, Any]:
        """Find attribution and unresolved labels for a resource.

        Args:
            resource: Exact source resource string.

        Returns:
            Citing notes and diagnostics for notes declaring the resource,
            and ``complete``: whether every folder of the vault was read, and
            every note outside the index whose frontmatter declares the
            resource could be read whole.

        Raises:
            InvalidRequestError: If *resource* is blank.
        """
        if not resource.strip():
            raise InvalidRequestError(
                "resource is blank. Call find_citing_notes with the resource "
                "string of a source record, as inspect_citations reports it."
            )
        # The notes outside the index are read first, so a note indexed in
        # between is answered from its index row rather than missed.
        unindexed, complete = self._unindexed_notes()
        indexed, unconverted = self._fts.get_citation_rows(resource)
        rows = [_CitationRow(*row) for row in indexed]
        have = {row.path for row in rows}
        derived, complete_reads = self._derived_rows(
            resource, (note for note in unindexed if note.path not in have)
        )
        rows += derived
        rows.sort(key=lambda row: (row.path, row.label))
        citing, diagnostics = self._group(self._in_scope(rows))
        return {
            "resource": resource,
            "citing": citing,
            "diagnostics": diagnostics,
            "unconverted_notes": unconverted,
            "complete": complete and complete_reads,
            "syntax": CITATION_SYNTAX,
            "scope": (
                "Exact resource string; every served note, excluding reserved files when OKF is active. Diagnostics cover only notes declaring the resource. Unconverted indexed notes are omitted; reindex with force=true converts them. Results are unbounded. No resources fetched. A label match is attribution, not support. "
                + CITATION_MARKER_SCOPE
            ),
        }

    def _derived_rows(
        self, resource: str, notes: Iterable[ListedNote]
    ) -> tuple[list[_CitationRow], bool]:
        """Derive *resource*'s rows for notes the index holds no row for.

        A note whose frontmatter declares no source with exactly *resource* is
        not read further. A declaring note is read whole and its rows derived
        as the index derives them.

        Returns:
            The rows, and whether every declaring note could be read.
        """
        rows: list[_CitationRow] = []
        complete = True
        for note in notes:
            if not _declares(note.frontmatter, resource):
                continue
            text = self._content.read_head(note.path, _WHOLE_NOTE)
            if text is None:
                logger.warning(
                    "citation_note_unread path=%s reason=unreadable", note.path
                )
                complete = False
                continue
            rows += _rows_for(note, text, resource)
        return rows, complete

    def _in_scope(self, rows: list[_CitationRow]) -> list[_CitationRow]:
        """The rows of notes the vault serves, and of bundle members under OKF."""
        okf_active = self._okf_active()
        return [
            row
            for row in rows
            if self._content.serves(row.path)
            and not (
                okf_active
                and (
                    is_okf_reserved_file(row.path)
                    or not self._membership.contains(row.path)
                )
            )
        ]

    @staticmethod
    def _group(
        rows: list[_CitationRow],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Group matched rows by note; every other status is a diagnostic."""
        citing: dict[str, dict[str, Any]] = {}
        diagnostics = []
        for row in rows:
            if row.status != "matched":
                diagnostics.append(
                    {
                        "path": row.path,
                        "label": row.label,
                        "status": row.status,
                        "occurrences": row.occurrences,
                    }
                )
                continue
            entry = citing.setdefault(
                row.path, {"path": row.path, "title": row.title, "labels": []}
            )
            entry["labels"].append({"label": row.label, "occurrences": row.occurrences})
        return list(citing.values()), diagnostics


def _declares(frontmatter: dict[str, Any], resource: str) -> bool:
    """Whether *frontmatter*'s ``sources`` hold an entry with exactly *resource*."""
    return any(
        isinstance(source, dict) and source.get("resource") == resource
        for source in source_entries(dict(frontmatter))
    )


def _rows_for(note: ListedNote, text: str, resource: str) -> list[_CitationRow]:
    """*resource*'s rows for one note, as the index's citation query selects them.

    The note's ``declared`` edge for *resource* selects it; it then gives
    every label edge under *resource* or under ``""`` (an unresolved label).
    """
    edges = citation_edges(text)
    if not any(e.status == "declared" and e.resource == resource for e in edges):
        return []
    return sorted(
        (
            _CitationRow(note.path, note.title, e.label, e.status, e.occurrences)
            for e in edges
            if e.status != "declared" and e.resource in (resource, "")
        ),
        key=lambda row: row.label,
    )
