"""What a ``NestingPort`` promises the submodule guard, as a suite (#2863).

Subclass :class:`NestingContract` and provide ``subject``: a
:class:`NestingUnderTest`. ``tests/test_git_engine_housekeeping.py`` runs it
against the git command line on a real superproject and against the
:class:`~tests.fixtures.nesting.FakeNesting`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from markdown_vault_core.git._engine import NestingPort


@dataclass(frozen=True)
class NestingUnderTest:
    """One engine, ready for the contract.

    Attributes:
        engine: The implementation. It records one nested history, ``sub``,
            whose content is present. ``plain`` is a folder of its own.
        record_another: Makes it record a second one, ``second``.
    """

    engine: NestingPort
    record_another: Callable[[], None]


class NestingContract:
    """The behaviour behind ``NestingPort``."""

    def test_the_record_changes_when_the_listing_does(
        self, subject: NestingUnderTest
    ) -> None:
        engine = subject.engine
        assert list(engine.nested_histories()) == ["sub"]
        before = engine.nesting_record().read_bytes()
        assert list(engine.nested_histories()) == ["sub"]
        assert engine.nesting_record().read_bytes() == before
        subject.record_another()
        assert sorted(engine.nested_histories()) == ["second", "sub"]
        assert engine.nesting_record().read_bytes() != before

    def test_a_nested_history_is_a_root_and_a_plain_folder_is_not(
        self, subject: NestingUnderTest
    ) -> None:
        engine = subject.engine
        assert engine.is_history_root(engine.root / "sub")
        assert not engine.is_history_root(engine.root / "plain")
