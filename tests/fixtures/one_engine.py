"""An engine builder that always answers with the engine a test gives it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Generic, Protocol, TypeVar

if TYPE_CHECKING:
    from pathlib import Path


class _Rooted(Protocol):
    @property
    def root(self) -> Path: ...


_E = TypeVar("_E", bound=_Rooted)


class OneEngine(Generic[_E]):
    """An ``EngineBuilder`` whose every engine is the one it was given.

    Args:
        engine: The engine; its root is the history root of every folder.
    """

    no_history_reason = "fake"

    def __init__(self, engine: _E) -> None:
        self._engine = engine

    def history_root(self, directory: Path) -> Path:
        """Return the engine's root, whatever *directory* is."""
        del directory
        return self._engine.root

    def engine(self, root: Path | None, env: object = None) -> _E:
        """Return the engine."""
        del root, env
        return self._engine

    def origin_address(self, root: Path) -> None:
        """Name no address: the engine reaches nobody over a network."""
        del root

    def runtime_version(self) -> str:
        """Return a version no check refuses."""
        return "1000.0"
