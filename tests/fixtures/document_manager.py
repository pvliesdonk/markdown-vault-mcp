"""A ``DocumentManager`` over real files and an empty in-memory index."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from markdown_vault_mcp.managers.document import DocumentManager
from markdown_vault_mcp.scanner import WholeDocumentChunker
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
        A manager with an empty index; read-only unless *options* say otherwise.
    """
    for path, text in notes.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        raw = text.encode() if isinstance(text, str) else text
        (root / path).write_bytes(raw)
    options.setdefault("chunk_strategy", WholeDocumentChunker())
    options.setdefault("write_lock", threading.RLock())
    return DocumentManager(fts=link_index({}), source_dir=root, **options)
