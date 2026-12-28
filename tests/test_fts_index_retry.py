"""Tests for SQLITE_LOCKED retry wrapper in FTSIndex (#560)."""

from __future__ import annotations

import sqlite3
from functools import partial
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from markdown_vault_mcp import _fts_connection, fts_index
from markdown_vault_mcp.fts_index import (
    FTSIndex,
    _retry_on_sqlite_locked,
)
from markdown_vault_mcp.scanner import parse_note_content
from tests.fixtures.clock import FakeClock

if TYPE_CHECKING:
    from markdown_vault_mcp.types import ParsedNote


def _note(path: str) -> ParsedNote:
    text = f"---\ntitle: {path}\n---\n# {path}\n\nbody\n"
    return parse_note_content(text.encode("utf-8"), path, 0.0)


def _locked() -> None:
    raise sqlite3.OperationalError("database table is locked: documents")


@pytest.mark.small
class TestRetryOnSqliteLocked:
    """Unit tests for the retry helper, on the fake clock (#2860)."""

    def test_passthrough_on_success(self) -> None:
        """No locked error → operation runs once and returns, without waiting."""
        clock = FakeClock()
        assert _retry_on_sqlite_locked(lambda: "ok", timeout=1.0, clock=clock) == "ok"
        assert clock.sleeps == []

    def test_retries_on_locked_then_succeeds(self) -> None:
        """Operation fails twice with 'locked', third call succeeds."""
        calls = [0]

        def op() -> str:
            calls[0] += 1
            if calls[0] < 3:
                _locked()
            return "ok"

        clock = FakeClock()
        assert _retry_on_sqlite_locked(op, timeout=1.0, clock=clock) == "ok"
        assert calls[0] == 3
        # Exponential backoff from the initial wait.
        assert clock.sleeps == [0.01, 0.02]

    def test_passes_through_non_locked_operational_error(self) -> None:
        """Other OperationalErrors propagate immediately without retry."""

        def op() -> None:
            raise sqlite3.OperationalError("syntax error")

        clock = FakeClock()
        with pytest.raises(sqlite3.OperationalError, match="syntax error"):
            _retry_on_sqlite_locked(op, timeout=1.0, clock=clock)
        assert clock.sleeps == []

    def test_raises_once_the_budget_is_spent(self) -> None:
        """Waits double, are capped at the maximum, and stop at the budget."""
        clock = FakeClock()
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            _retry_on_sqlite_locked(_locked, timeout=2.0, clock=clock)
        assert clock.sleeps[:7] == [0.01, 0.02, 0.04, 0.08, 0.16, 0.32, 0.5]
        assert clock.monotonic() == pytest.approx(2.0)

    def test_does_not_overshoot_timeout(self) -> None:
        """The last wait is cut to what is left of the budget.

        Without the cap, the wait due at 0.07 s into a 0.1 s budget is 0.08 s,
        which would end the retries at 0.15 s.
        """
        clock = FakeClock()
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            _retry_on_sqlite_locked(_locked, timeout=0.1, clock=clock)
        assert clock.sleeps == pytest.approx([0.01, 0.02, 0.04, 0.03])
        assert clock.monotonic() == pytest.approx(0.1)


class _FailingCursor:
    """Wrap a real sqlite3.Cursor, raising SQLITE_LOCKED once per matched SQL."""

    def __init__(self, real_cursor, call_state: dict, match: str) -> None:
        self._real = real_cursor
        self._state = call_state
        self._match = match.upper()

    def execute(self, sql: str, *params):  # type: ignore[no-untyped-def]
        if not self._state["failed"] and self._match in sql.upper():
            self._state["failed"] = True
            raise sqlite3.OperationalError("database table is locked: documents")
        return self._real.execute(sql, *params)

    def executemany(self, sql, seq):  # type: ignore[no-untyped-def]
        return self._real.executemany(sql, seq)

    def fetchone(self):  # type: ignore[no-untyped-def]
        return self._real.fetchone()

    def fetchall(self):  # type: ignore[no-untyped-def]
        return self._real.fetchall()

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self._real)

    def __getattr__(self, name):  # type: ignore[no-untyped-def]
        return getattr(self._real, name)


class _WrappedConnection:
    """Wrap a real sqlite3.Connection so cursor()/execute() can be intercepted."""

    def __init__(self, real_conn, call_state: dict, match: str) -> None:
        self._real = real_conn
        self._state = call_state
        self._match = match.upper()

    def cursor(self):  # type: ignore[no-untyped-def]
        return _FailingCursor(self._real.cursor(), self._state, self._match)

    def execute(self, sql, *params):  # type: ignore[no-untyped-def]
        # Mirror the cursor.execute() interception path for code that uses
        # Connection.execute() directly (e.g. is_build_completed,
        # set_build_completed, get_note, list_notes, search, ...).
        if not self._state["failed"] and self._match in sql.upper():
            self._state["failed"] = True
            raise sqlite3.OperationalError("database table is locked: documents")
        return self._real.execute(sql, *params)

    def executemany(self, sql, seq):  # type: ignore[no-untyped-def]
        return self._real.executemany(sql, seq)

    def __enter__(self):  # type: ignore[no-untyped-def]
        self._real.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):  # type: ignore[no-untyped-def]
        return self._real.__exit__(exc_type, exc, tb)

    def __getattr__(self, name):  # type: ignore[no-untyped-def]
        return getattr(self._real, name)


class TestFTSIndexMethodRetry:
    """End-to-end: FTSIndex methods recover from one SQLITE_LOCKED error."""

    @pytest.fixture(autouse=True)
    def _fake_wait(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # FTSIndex takes no clock, so the wait is replaced where its decorator
        # and its methods look the retry helper up.
        waitless = partial(_retry_on_sqlite_locked, clock=FakeClock())
        monkeypatch.setattr(_fts_connection, "retry_on_sqlite_locked", waitless)
        monkeypatch.setattr(fts_index, "_retry_on_sqlite_locked", waitless)

    @pytest.mark.small
    def test_upsert_note_retries(self) -> None:
        """upsert_note recovers transparently from a single SQLITE_LOCKED."""
        fts = FTSIndex(db_path=":memory:")
        try:
            note = _note("a.md")

            # Index the note once unwrapped, so the second call is an update
            # (not a brand-new insert). _delete_document's SELECT will then
            # find an existing document row and execute the DELETE, which the
            # wrapper can intercept (#1535).
            fts.upsert_note(note)

            # Wrap _conn() so the FIRST DELETE call inside upsert_note's
            # transaction raises SQLITE_LOCKED. The retry decorator
            # rolls back the with-block and re-invokes upsert_note,
            # which then proceeds to completion (call_state["failed"]
            # is now True so subsequent DELETEs pass through).
            call_state = {"failed": False}
            real_conn_method = fts._conn

            def wrapped_conn():  # type: ignore[no-untyped-def]
                return _WrappedConnection(real_conn_method(), call_state, "DELETE")

            with patch.object(fts, "_conn", wrapped_conn):
                fts.upsert_note(note)
            assert call_state["failed"], "patched DELETE should have fired"

            # Verify the row landed.
            row = fts.get_note("a.md")
            assert row is not None
            assert row["title"] == "a.md"
        finally:
            fts.close()

    @pytest.mark.small
    def test_get_note_retries(self) -> None:
        """Read path retries on SQLITE_LOCKED too."""
        fts = FTSIndex(db_path=":memory:")
        try:
            note = _note("a.md")
            fts.upsert_note(note)

            call_state = {"failed": False}
            real_conn_method = fts._conn

            def wrapped_conn():  # type: ignore[no-untyped-def]
                return _WrappedConnection(real_conn_method(), call_state, "SELECT")

            with patch.object(fts, "_conn", wrapped_conn):
                row = fts.get_note("a.md")
            assert call_state["failed"], "patched SELECT should have fired"
            assert row is not None
            assert row["title"] == "a.md"
        finally:
            fts.close()

    @pytest.mark.medium
    def test_build_from_notes_retries_with_generator_input(self) -> None:
        """build_from_notes must materialise the iterable so the
        @_retry_on_locked decorator can re-invoke the method body on a
        SQLITE_LOCKED without seeing an exhausted generator (#560)."""
        # Two notes; pass them as a single-use generator.
        fts = FTSIndex(db_path=":memory:")
        try:
            notes = [
                _note("a.md"),
                _note("b.md"),
            ]

            # Index the notes once unwrapped, so the second call is an update
            # (not a brand-new insert). _delete_document's SELECT will then
            # find existing document rows and execute the DELETE, which the
            # wrapper can intercept (#1535).
            fts.build_from_notes(notes)

            def _gen():  # type: ignore[no-untyped-def]
                yield notes[0]
                yield notes[1]

            call_state = {"failed": False}
            real_conn_method = fts._conn

            def wrapped_conn():  # type: ignore[no-untyped-def]
                return _WrappedConnection(real_conn_method(), call_state, "DELETE")

            with patch.object(fts, "_conn", wrapped_conn):
                total = fts.build_from_notes(_gen())

            assert call_state["failed"], "patched DELETE should have fired"
            # Both notes must be present after retry; if the generator
            # had been re-consumed empty on retry, build_from_notes
            # would silently return 0 / 1 instead of indexing both.
            assert total >= 2
            assert fts.get_note("a.md") is not None
            assert fts.get_note("b.md") is not None
        finally:
            fts.close()

    @pytest.mark.medium
    def test_get_chunk_counts_retries_with_generator_input(self) -> None:
        """get_chunk_counts must materialise the iterable before the retry
        window so a one-shot generator survives a SQLITE_LOCKED retry (#560).

        Same class of bug as build_from_notes: the @_retry_on_locked
        decorator captures the original argument tuple and re-invokes
        with the now-exhausted generator. The inner-function pattern
        materialises the list once and closes over it.
        """
        fts = FTSIndex(db_path=":memory:")
        try:
            fts.upsert_note(_note("a.md"))
            fts.upsert_note(_note("b.md"))

            def _gen():
                yield "a.md"
                yield "b.md"

            call_state = {"failed": False}
            real_conn_method = fts._conn

            def wrapped_conn():  # type: ignore[no-untyped-def]
                return _WrappedConnection(real_conn_method(), call_state, "SELECT")

            with patch.object(fts, "_conn", wrapped_conn):
                result = fts.get_chunk_counts(_gen())

            assert call_state["failed"], "patched SELECT should have fired"
            # If the generator had been exhausted on retry, result would
            # be {} (paths_list==[] in inner method → early return).
            assert set(result.keys()) == {"a.md", "b.md"}
        finally:
            fts.close()
