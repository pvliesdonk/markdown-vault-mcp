"""An index build that stays on its writer thread until a test lets it go."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING
from unittest.mock import patch

from markdown_vault_core.managers.index import IndexManager

if TYPE_CHECKING:
    from collections.abc import Iterator

    from markdown_vault_core.types import IndexStats


class HeldBuild:
    """The two events of a held build."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self._released = threading.Event()

    def release(self) -> None:
        """Let the build run. Call it before the vault or server closes."""
        self._released.set()

    def wait(self, timeout: float) -> bool:
        """Block until :meth:`release`; ``False`` when *timeout* ends first."""
        return self._released.wait(timeout)


@contextmanager
def held_build() -> Iterator[HeldBuild]:
    """Hold every index build that starts inside the block.

    ``Vault`` and the server make their own index manager, so this replaces
    the method on the class. A build that is not released within ten seconds
    fails, so that a caller that waits for it ends as well.

    Yields:
        The handle that tells when the build started and lets it run.
    """
    held = HeldBuild()
    build = IndexManager.build_index

    def wait_and_build(self: IndexManager, *, force: bool = False) -> IndexStats:
        held.started.set()
        assert held.wait(10), "the test did not release the build"
        return build(self, force=force)

    with patch.object(IndexManager, "build_index", wait_and_build):
        try:
            yield held
        finally:
            held.release()
