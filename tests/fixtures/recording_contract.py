"""What a ``RecordingPort`` promises the recording policy, as a suite (#2863).

Subclass :class:`RecordingContract` and provide ``subject``: a
:class:`RecorderUnderTest`. ``tests/test_git_recording_port.py`` runs it
against the git command line on a real repository and against the in-memory
:class:`~tests.fixtures.recording.FakeRecorder`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.git._engine import EngineError, PendingChange, Signatory

if TYPE_CHECKING:
    from collections.abc import Callable

    from markdown_vault_core.git._engine import RecordingPort
    from tests.fixtures.recording import Revision

_SERVER = Signatory("Server", "server@example.com")
_ANN = Signatory("Ann", "ann@example.com")


@dataclass(frozen=True)
class RecorderUnderTest:
    """One engine, ready for the contract.

    Attributes:
        engine: The implementation. It cannot take on ``refused.md`` and has
            nothing to record for removing ``never-there.md``.
        revisions: Returns what was recorded through it, oldest first.
    """

    engine: RecordingPort
    revisions: Callable[[], list[Revision]]


class RecordingContract:
    """The behaviour behind ``RecordingPort``."""

    def test_accepted_changes_become_one_revision(
        self, subject: RecorderUnderTest
    ) -> None:
        engine = subject.engine
        receipts = [
            engine.accept(PendingChange("put", engine.root / name, content=b"text\n"))
            for name in ("a.md", "b.md")
        ]
        accepted = [receipt for receipt in receipts if receipt is not None]
        assert len(accepted) == 2
        assert engine.differs(accepted)
        assert subject.revisions() == []
        engine.record(accepted, "tool: 2 files", _SERVER, _ANN)
        assert subject.revisions() == [
            (("a.md", "b.md"), "tool: 2 files", _SERVER, _ANN)
        ]

    def test_a_change_with_nothing_to_record_has_no_receipt(
        self, subject: RecorderUnderTest
    ) -> None:
        gone = subject.engine.root / "never-there.md"
        assert subject.engine.accept(PendingChange("remove", gone)) is None

    def test_a_refused_change_leaves_the_accepted_ones(
        self, subject: RecorderUnderTest
    ) -> None:
        engine = subject.engine
        kept = engine.accept(PendingChange("put", engine.root / "a.md", content=b"a\n"))
        assert kept is not None
        with pytest.raises(EngineError):
            engine.accept(PendingChange("put", engine.root / "refused.md"))
        engine.record([kept], "tool: 1 file", _SERVER, _ANN)
        assert subject.revisions() == [(("a.md",), "tool: 1 file", _SERVER, _ANN)]
