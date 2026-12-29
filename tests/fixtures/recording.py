"""An in-memory recording engine, for recording a write with no git behind it.

It passes the contract in ``tests/fixtures/recording_contract.py``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.git._engine import Accepted, EngineError

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from markdown_vault_mcp.git._engine import PendingChange, Signatory
    from markdown_vault_mcp.git._engines import EngineBuilder

#: The history root of every :class:`FakeRecorder`; nothing is read from it.
ROOT = Path("/vault")


class Revision(NamedTuple):
    """What a :class:`FakeRecorder` was told to record.

    Attributes:
        names: The file name of each accepted change, in order.
        message: The revision's message.
        committer: Who recorded it.
        author: Who made the change, when that is someone else.
    """

    names: tuple[str, ...]
    message: str
    committer: Signatory
    author: Signatory | None


class FakeRecorder:
    """A ``RecordingPort`` that keeps what it is handed.

    Args:
        refuses: Names of files it cannot take on.
        empty: Names of files it has nothing to record for.
        differs: Whether accepted changes differ from the last revision.
        failure: Raised instead of recording a revision.
    """

    def __init__(
        self,
        *,
        refuses: Collection[str] = (),
        empty: Collection[str] = (),
        differs: bool = True,
        failure: EngineError | None = None,
    ) -> None:
        self.root = ROOT
        self._refuses = refuses
        self._empty = empty
        self._differs = differs
        self._failure = failure
        self.changes: list[PendingChange] = []
        self.revisions: list[Revision] = []

    def keeps_history(self) -> bool:
        """Return ``True``: it records."""
        return True

    def has_unrecorded_changes(self, timeout: float) -> bool:
        """Return ``False``: nothing changes outside what it is handed."""
        del timeout
        return False

    def accept(self, change: PendingChange) -> Accepted | None:
        """Take *change* on, unless told to refuse it or to find it empty."""
        self.changes.append(change)
        if change.path.name in self._refuses:
            raise EngineError(f"cannot take on {change.path.name}")
        if change.path.name in self._empty:
            return None
        return Accepted((change.path.name,))

    def differs(self, accepted: Sequence[Accepted]) -> bool:
        """Answer as told; asking about nothing is an error."""
        assert accepted
        return self._differs

    def record(
        self,
        accepted: Sequence[Accepted],
        message: str,
        committer: Signatory,
        author: Signatory | None = None,
    ) -> None:
        """Keep the revision, or fail when told to."""
        if self._failure is not None:
            raise self._failure
        names = tuple(name for receipt in accepted for name in receipt.handle)
        self.revisions.append(Revision(names, message, committer, author))


class _OneEngine:
    """An ``EngineBuilder`` whose every engine is the one it was given."""

    no_history_reason = "fake"

    def __init__(self, recorder: FakeRecorder) -> None:
        self._recorder = recorder

    def history_root(self, directory: Path) -> Path:
        del directory
        return self._recorder.root

    def engine(self, root: Path | None, env: object = None) -> FakeRecorder:
        del root, env
        return self._recorder

    def origin_address(self, root: Path) -> None:
        del root


def recording_settings(recorder: FakeRecorder, **settings: Any) -> GitWriteSettings:
    """Return settings of a store that records in *recorder* and exchanges nothing.

    Args:
        recorder: The engine the store uses.
        **settings: Fields of :class:`GitWriteSettings` to set.
    """
    return GitWriteSettings(
        engines=cast("EngineBuilder", _OneEngine(recorder)),
        enable_pull=False,
        enable_push=False,
        **settings,
    )


def recording_store(recorder: FakeRecorder, **settings: Any) -> GitWriteStrategy:
    """Return a store that records in *recorder*; see :func:`recording_settings`."""
    return GitWriteStrategy(recording_settings(recorder, **settings))
