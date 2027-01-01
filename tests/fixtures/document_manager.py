"""A ``DocumentManager`` over real files and an in-memory index."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from markdown_vault_core.managers.document import DocumentManager
from markdown_vault_core.scanner import WholeDocumentChunker, scan_directory
from tests.fixtures.link_index import link_index

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


def document_manager(
    root: Path, notes: Mapping[str, str | bytes], **options: Any
) -> DocumentManager:
    """Write *notes* under *root* and build a manager there.

    Args:
        root: The vault folder. With no notes, nothing is written to it.
        notes: Each file's vault-relative path mapped to its text or bytes.
        options: Passed to :class:`DocumentManager`.

    Returns:
        A manager, read-only and with an empty index unless *options* say
        otherwise.
    """
    for path, text in notes.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        raw = text.encode() if isinstance(text, str) else text
        (root / path).write_bytes(raw)
    options.setdefault("chunk_strategy", WholeDocumentChunker())
    options.setdefault("write_lock", threading.RLock())
    options.setdefault("fts", link_index({}))
    return DocumentManager(source_dir=root, **options)


def indexed_document_manager(
    root: Path, notes: Mapping[str, str | bytes], **options: Any
) -> DocumentManager:
    """Build a writable manager whose index holds *notes* and their links.

    The index is read from the files at once, and again each time the manager
    asks for a current index, as a vault's own index is.

    Args:
        root: The vault folder.
        notes: Each file's vault-relative path mapped to its text or bytes.
        options: Passed to :class:`DocumentManager`. A ``sync_index`` here
            takes the place of the second and later readings.

    Returns:
        A writable manager over the files and their index.
    """
    fts = link_index({})

    def refresh() -> None:
        for row in fts.list_notes():
            if not (root / row["path"]).is_file():
                fts.delete_by_path(row["path"])
        fts.build_from_notes(scan_directory(root))
        fts.resolve_vault_wikilinks()

    options.setdefault("sync_index", refresh)
    manager = document_manager(root, notes, fts=fts, read_only=False, **options)
    refresh()
    return manager
