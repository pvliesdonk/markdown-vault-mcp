"""An :class:`IndexManager` over a folder, wired without a ``Vault``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.managers.index import IndexManager
from markdown_vault_core.scanner import HeadingChunker
from markdown_vault_core.tracker import ChangeTracker

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_core.interfaces import EmbeddingStore


class LoadedStore:
    """The manager's open vector store, read as ``store["vectors"]``.

    It reads a private method: the manager offers its callers no way to reach
    the store, and the tests of what a build stores have to look inside it.
    """

    def __init__(self, mgr: IndexManager) -> None:
        self._mgr = mgr

    def __getitem__(self, key: str) -> EmbeddingStore | None:
        assert key == "vectors"
        return self._mgr._embeddings._loaded_store()


def make_index_manager(
    vault: Path, state_dir: Path, **overrides: Any
) -> tuple[IndexManager, FTSIndex, LoadedStore]:
    """Build an :class:`IndexManager` with default wiring.

    Args:
        vault: The folder it indexes.
        state_dir: Where the tracker keeps its state, in ``.state/``.
        **overrides: Arguments of :class:`IndexManager` to replace. Without
            ``fts`` the keyword index is in memory. ``write_lock`` is
            accepted and ignored: the manager takes no lock.

    Returns:
        The manager, its keyword index and its open vector store.
    """
    overrides.pop("write_lock", None)
    fts = overrides.pop("fts", None) or FTSIndex(db_path=":memory:")
    tracker = overrides.pop("tracker", None) or ChangeTracker(
        state_dir / ".state" / "state.json"
    )
    wiring: dict[str, Any] = {
        "fts": fts,
        "tracker": tracker,
        "source_dir": vault,
        "chunk_strategy": HeadingChunker(),
        **overrides,
    }
    mgr = IndexManager(**wiring)
    return mgr, fts, LoadedStore(mgr)
