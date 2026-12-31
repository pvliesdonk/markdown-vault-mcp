"""A scripted backend for tests of ``VectorStoreSlot``.

The slot decides what happens when a store opens, does not open, or turns out
damaged later. :class:`ScriptedBackend` gives it each of those answers on
demand, so the decision is tested without the files that would cause it. The
stores it hands out are real ones, in memory.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

from markdown_vault_core.exceptions import (
    StoreCorruptError,
    StoreIncompatibleError,
    StoreUnavailableError,
)
from markdown_vault_core.managers._vector_slot import VectorStoreSlot
from markdown_vault_core.stores.numpy_sidecar import NumpySidecarBackend
from markdown_vault_core.types import ANY_TOKEN, EmbeddingIdentity
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.paths import ABSENT_DIR
from tests.fixtures.vector_store_contract import doc

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_core.interfaces import EmbeddingStore

PROVIDER = MockEmbeddingProvider(dim=3)
IDENTITY = EmbeddingIdentity.of(PROVIDER, "v1")
LOCATION = ABSENT_DIR / "vec"


def stored(identity: EmbeddingIdentity = IDENTITY) -> EmbeddingStore:
    """Return an in-memory store at *identity* that holds one document, ``a.md``."""
    store = NumpySidecarBackend().open(None, identity)
    store.replace_document(
        doc("a.md", [[1.0] * identity.dimension]), expected_token=ANY_TOKEN
    )
    return store


def unbuilt() -> EmbeddingStore:
    """Return the store a read finds before the first build: empty, no dimension."""
    return NumpySidecarBackend().open(
        None, EmbeddingIdentity("mock", "mock-dim-3", "", "v1", 0)
    )


def damaged() -> Any:
    """Return a store like :func:`stored` whose ``verify`` mock finds damage."""
    store = stored()
    store.verify = Mock(side_effect=corrupt())  # type: ignore[attr-defined]
    return store


def corrupt() -> StoreCorruptError:
    """Return the error of a store that will not decode."""
    return StoreCorruptError("cut short", backend="numpy", location="vec")


def incompatible() -> StoreIncompatibleError:
    """Return the error of a store that holds another identity."""
    return StoreIncompatibleError("another model", backend="numpy", location="vec")


def unavailable() -> StoreUnavailableError:
    """Return the error of a store that cannot be reached."""
    return StoreUnavailableError("down", backend="numpy", location="vec")


class WatchedLock:
    """A slot's lock that says when a thread finds it held.

    A test that needs a second thread to be waiting on the slot has no other
    sign of it: the slot offers none, and a pause only hopes for it.

    Attributes:
        contended: Set once a thread comes for the lock while another holds it.
    """

    def __init__(self, slot: VectorStoreSlot) -> None:
        """Take the place of *slot*'s lock."""
        self._lock = threading.Lock()
        self.contended = threading.Event()
        slot._lock = self  # type: ignore[assignment]

    def __enter__(self) -> None:
        """Take the lock, reporting first that it is held."""
        if not self._lock.acquire(blocking=False):
            self.contended.set()
            self._lock.acquire()

    def __exit__(self, *_exc: object) -> None:
        """Let go of the lock."""
        self._lock.release()


class ScriptedBackend:
    """Answers each open with the next store or error it was given.

    Attributes:
        events: What the slot did, in order: ``open1``, ``fresh1``,
            ``quarantine``, and ``close <name>`` for a store it closed.
        opened_with: The identity of each open.
        quarantine: A mock; it records what the slot asked to move aside.
    """

    name = "numpy"

    def __init__(
        self,
        *answers: EmbeddingStore | Exception,
        fail_close: bool = False,
        fail_fresh: bool = False,
    ) -> None:
        """Script the answers.

        Args:
            *answers: One per open. An open past the last one fails the test.
            fail_close: Every close raises, after closing the store.
            fail_fresh: Every fresh open is refused as unavailable.
        """
        self._answers = list(answers)
        self._fail_close, self._fail_fresh = fail_close, fail_fresh
        self._fresh = 0
        self.events: list[str] = []
        self.opened_with: list[EmbeddingIdentity] = []
        self.quarantine = Mock(
            side_effect=lambda _location: self.events.append("quarantine")
        )

    def open(
        self,
        location: Path | str | None,
        identity: EmbeddingIdentity,
        *,
        owns_files: bool = True,
    ) -> EmbeddingStore:
        """Return the next scripted store, or raise the next scripted error."""
        del location, owns_files
        self.opened_with.append(identity)
        name = f"open{len(self.opened_with)}"
        self.events.append(name)
        assert self._answers, f"no answer was scripted for {name}"
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return self._watched(answer, name)

    def open_fresh(
        self, location: Path | str | None, identity: EmbeddingIdentity
    ) -> EmbeddingStore:
        """Return an empty in-memory store at *identity*."""
        del location
        self._fresh += 1
        name = f"fresh{self._fresh}"
        self.events.append(name)
        if self._fail_fresh:
            raise unavailable()
        return self._watched(NumpySidecarBackend().open(None, identity), name)

    def _watched(self, store: EmbeddingStore, name: str) -> EmbeddingStore:
        """Record *store*'s close, on the store itself so it keeps its type."""
        real = store.close

        def close() -> None:
            self.events.append(f"close {name}")
            real()
            if self._fail_close:
                raise OSError("No space left on device")

        store.close = close  # type: ignore[method-assign]
        return store


def scripted_slot(backend: ScriptedBackend, **options: Any) -> VectorStoreSlot:
    """Return a slot over *backend*, at a location no test creates.

    Args:
        backend: The scripted backend.
        **options: Passed to :class:`VectorStoreSlot`, over the defaults.
    """
    defaults: dict[str, Any] = {
        "location": LOCATION,
        "provider": PROVIDER,
        "text_format": "v1",
    }
    return VectorStoreSlot(backend=backend, **{**defaults, **options})
