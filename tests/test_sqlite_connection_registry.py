"""The connection registry: its settings (#1497) and what a failure leaves (#519)."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core._fts_connection import SqliteConnectionRegistry

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@pytest.mark.medium
def test_the_defaults_keep_the_keyword_index_settings(tmp_path: Path) -> None:
    registry = SqliteConnectionRegistry(tmp_path / "a.db")
    try:
        conn = registry.conn()
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
        assert conn.isolation_level == ""
    finally:
        registry.close()


@pytest.mark.medium
def test_full_sync_and_autocommit(tmp_path: Path) -> None:
    registry = SqliteConnectionRegistry(
        tmp_path / "a.db", synchronous="FULL", autocommit=True
    )
    try:
        conn = registry.conn()
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
        assert conn.isolation_level is None
    finally:
        registry.close()


@pytest.mark.small
def test_an_unknown_sync_level_is_refused(absent_dir: Path) -> None:
    with pytest.raises(ValueError, match="synchronous"):
        SqliteConnectionRegistry(absent_dir / "a.db", synchronous="LOUD")


@pytest.mark.small
def test_the_memory_prefix_names_the_shared_database() -> None:
    registry = SqliteConnectionRegistry(":memory:", memory_prefix="vectors")
    assert registry.connect_uri.startswith("file:vectors_")
    registry.close()


def _no_setup(*_args: object) -> None:
    """A schema or probe callback with nothing to do."""


def _is_closed(conn: sqlite3.Connection) -> bool:
    try:
        conn.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        return True
    return False


@pytest.mark.small
class TestOpenPrimary:
    def test_the_schema_is_made_under_the_pragmas_and_then_probed(self) -> None:
        registry = SqliteConnectionRegistry(":memory:")
        order: list[str] = []

        def init_schema(conn: sqlite3.Connection) -> None:
            # A migration needs the busy timeout; the pragmas come as one step.
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            order.append("schema")

        registry.open_primary(init_schema, lambda: order.append("probe"))
        assert order == ["schema", "probe"]
        assert registry.conn() is registry.primary_conn
        registry.close()

    @pytest.mark.parametrize("step", ["schema", "probe"])
    def test_a_failure_leaves_no_connection(self, step: str) -> None:
        registry = SqliteConnectionRegistry(":memory:")
        opened: list[sqlite3.Connection] = []

        def init_schema(conn: sqlite3.Connection) -> None:
            opened.append(conn)
            if step == "schema":
                raise KeyboardInterrupt

        def probe() -> None:
            raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            registry.open_primary(init_schema, probe)
        assert _is_closed(opened[0])
        assert (registry.all_conns, registry.primary_conn) == ([], None)
        # The thread does not get the closed connection back.
        assert not _is_closed(registry.conn())
        registry.close()


class _Interrupted(SqliteConnectionRegistry):
    """A registry that something happens to while a thread's connection opens."""

    def __init__(self, interrupt: Callable[[_Interrupted], None] | None) -> None:
        super().__init__(":memory:")
        self.interrupt = interrupt
        self.opened: list[sqlite3.Connection] = []

    def apply_pragmas(self, conn: sqlite3.Connection) -> None:
        super().apply_pragmas(conn)
        self.opened.append(conn)
        if self.interrupt is not None:
            self.interrupt(self)


class _FullList(list[sqlite3.Connection]):
    """A list of connections that takes no more."""

    def append(self, _conn: sqlite3.Connection) -> None:
        raise KeyboardInterrupt


def _raise(_registry: _Interrupted) -> None:
    raise KeyboardInterrupt


def _fail_registration(registry: _Interrupted) -> None:
    registry.all_conns = _FullList()


@pytest.mark.small
class TestOpenPerThread:
    @pytest.mark.parametrize(
        "interrupt", [_raise, _fail_registration], ids=["pragmas", "registration"]
    )
    def test_an_interrupted_open_leaves_no_connection(
        self, interrupt: Callable[[_Interrupted], None]
    ) -> None:
        registry = _Interrupted(interrupt)
        with pytest.raises(KeyboardInterrupt):
            registry.conn()
        assert _is_closed(registry.opened[0])
        assert registry.all_conns == []
        registry.interrupt, registry.all_conns = None, []
        assert not _is_closed(registry.conn())
        registry.close()

    def test_an_open_that_a_close_overtakes_is_refused(self) -> None:
        registry = _Interrupted(SqliteConnectionRegistry.close)
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            registry.conn()
        assert _is_closed(registry.opened[0])
        assert registry.all_conns == []


@pytest.mark.small
class TestClose:
    def test_it_goes_past_a_connection_that_does_not_close(self) -> None:
        class Broken(sqlite3.Connection):
            def close(self) -> None:
                raise OSError("simulated close failure")

        registry = SqliteConnectionRegistry(":memory:")
        good = registry.conn()
        broken = Broken(":memory:")
        registry.all_conns.insert(0, broken)
        registry.close()
        assert _is_closed(good)
        sqlite3.Connection.close(broken)

    def test_a_second_close_does_nothing(self) -> None:
        registry = SqliteConnectionRegistry(":memory:")
        registry.open_primary(_no_setup, _no_setup)
        registry.close()
        registry.close()
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            registry.conn()
