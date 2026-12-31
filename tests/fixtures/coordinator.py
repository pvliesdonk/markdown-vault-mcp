"""An :class:`IndexWriteCoordinator` over a folder, wired without a ``Vault``."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.indexing import IndexWriteCoordinator
from tests.fixtures.index_manager import make_index_manager

if TYPE_CHECKING:
    from pathlib import Path


def make_coordinator(
    vault: Path, *, db: Path | None = None, **settings: Any
) -> IndexWriteCoordinator:
    """Build a coordinator with a real index manager and an index file.

    The coordinator starts its writer thread, so a test using it is medium.

    Args:
        vault: The folder it indexes. Gets a note ``a.md`` when it has none.
        db: The index file; ``index.db`` in *vault* by default.
        **settings: Arguments of :class:`IndexManager`, such as
            ``title_field``. The coordinator compares the stored index with
            the provenance that the manager derives from them, as in ``Vault``.

    Returns:
        A running coordinator. Closing it leaves its index open.
    """
    if not (vault / "a.md").exists():
        (vault / "a.md").write_text("# A\n\nbody\n", encoding="utf-8")
    db = db or vault / "index.db"
    manager, fts, _store = make_index_manager(
        vault, vault, fts=FTSIndex(db_path=db), **settings
    )
    provenance = manager.chunking_meta._asdict()
    del provenance["semantics_version"]
    return IndexWriteCoordinator(
        fts=fts,
        index_mgr=manager,
        index_path=db,
        file_write_lock=threading.RLock(),
        embed_model_name=provenance.pop("model"),
        **provenance,
    )
