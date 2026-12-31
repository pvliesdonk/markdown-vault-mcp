"""What an ``ExchangePort`` promises the sync policy, as a suite (#2863).

Subclass :class:`ExchangeContract` and provide ``subject``: an
:class:`ExchangeUnderTest`. ``tests/test_git_exchange_port.py`` runs it
against the git command line on real repositories and against the in-memory
:class:`~tests.fixtures.exchange.FakeExchange`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.git._engine import EngineError, Signatory
from markdown_vault_core.git.health import push_failure_reason

if TYPE_CHECKING:
    from collections.abc import Callable

    from markdown_vault_core.git._engine import ExchangePort

_SERVER = Signatory("Server", "server@example.com")


@dataclass(frozen=True)
class ExchangeUnderTest:
    """One engine, ready for the contract.

    Attributes:
        engine: The implementation.
        base: The one revision this copy holds. The other copy holds one
            more, on top of it.
        record_here: Records a revision in this copy and returns it. It
            conflicts with nothing the other copy holds.
        leave_unreachable: Puts the other copy out of reach.
        unlink: Takes the other copy's line away.
    """

    engine: ExchangePort
    base: str
    record_here: Callable[[], str]
    leave_unreachable: Callable[[], None]
    unlink: Callable[[], None]


def _received(engine: ExchangePort) -> str:
    """Receive, and return where the other copy is."""
    engine.receive()
    return _line(engine)[1]


def _line(engine: ExchangePort) -> tuple[str, str]:
    """Return the other copy's line and the revision last received from it."""
    counterpart = engine.counterpart()
    assert counterpart is not None
    revision = engine.received_revision(counterpart)
    assert revision is not None
    return counterpart, revision


class ExchangeContract:
    """The behaviour behind ``ExchangePort``."""

    def test_receiving_leaves_the_vault_where_it_is(
        self, subject: ExchangeUnderTest
    ) -> None:
        engine = subject.engine
        theirs = _received(engine)
        assert theirs != subject.base
        assert engine.current_revision() == subject.base

    def test_an_unreachable_copy_fails_the_receive(
        self, subject: ExchangeUnderTest
    ) -> None:
        subject.leave_unreachable()
        with pytest.raises(EngineError):
            subject.engine.receive()

    def test_an_unreachable_copy_fails_the_publish(
        self, subject: ExchangeUnderTest
    ) -> None:
        subject.record_here()
        subject.leave_unreachable()
        with pytest.raises(EngineError) as failure:
            subject.engine.publish()
        said = getattr(failure.value, "stderr", None) or ""
        assert push_failure_reason(said) == "failed"

    def test_no_line_has_no_name(self, subject: ExchangeUnderTest) -> None:
        subject.unlink()
        assert subject.engine.counterpart() is None

    def test_descent_and_count_agree_on_two_lines(
        self, subject: ExchangeUnderTest
    ) -> None:
        engine = subject.engine
        ours, theirs = subject.record_here(), _received(engine)
        assert engine.descends(ours, ours)
        assert engine.descends(theirs, subject.base)
        assert not engine.descends(subject.base, theirs)
        assert not engine.descends(ours, theirs)
        assert engine.revisions_beyond(ours, theirs) == 1
        assert engine.revisions_beyond(subject.base, theirs) == 0
        assert engine.revisions_beyond(ours, None) == 2

    def test_a_revision_it_does_not_hold_is_a_failure(
        self, subject: ExchangeUnderTest
    ) -> None:
        unknown = "0" * 40
        for ask in (
            lambda: subject.engine.descends(unknown, subject.base),
            lambda: subject.engine.revisions_beyond(unknown, subject.base),
        ):
            with pytest.raises(EngineError):
                ask()

    def test_the_vault_advances_to_what_descends_from_it(
        self, subject: ExchangeUnderTest
    ) -> None:
        engine = subject.engine
        theirs = _received(engine)
        engine.advance(theirs)
        assert engine.current_revision() == theirs

    def test_the_vault_does_not_advance_to_another_line(
        self, subject: ExchangeUnderTest
    ) -> None:
        engine = subject.engine
        ours, theirs = subject.record_here(), _received(engine)
        with pytest.raises(EngineError):
            engine.advance(theirs)
        assert engine.current_revision() == ours

    def test_an_integration_keeps_both_lines_and_moves_nothing(
        self, subject: ExchangeUnderTest
    ) -> None:
        engine = subject.engine
        ours, theirs = subject.record_here(), _received(engine)
        integration = engine.integrate(ours, theirs)
        assert not integration.conflicts
        merged = engine.record_integration(integration, "merge", _SERVER)
        assert engine.current_revision() == ours
        assert engine.descends(merged, ours)
        assert engine.descends(merged, theirs)
        engine.advance(merged)
        assert engine.current_revision() == merged

    def test_publishing_leaves_nothing_unpublished(
        self, subject: ExchangeUnderTest
    ) -> None:
        engine = subject.engine
        engine.advance(_received(engine))
        assert not engine.has_unpublished(_line(engine)[0])
        ours = subject.record_here()
        assert engine.has_unpublished(_line(engine)[0])
        engine.publish()
        assert _line(engine)[1] == ours
        assert not engine.has_unpublished(_line(engine)[0])

    def test_a_copy_that_has_more_does_not_take_a_publish(
        self, subject: ExchangeUnderTest
    ) -> None:
        engine = subject.engine
        subject.record_here()
        theirs = _received(engine)
        with pytest.raises(EngineError) as refused:
            engine.publish()
        said = getattr(refused.value, "stderr", None) or ""
        assert push_failure_reason(said) == "remote_has_newer"
        assert _received(engine) == theirs
