"""Thread-safety contract of the keyword index (#519).

Every thread has its own connection to one database. The failures of opening
and closing one are in ``test_sqlite_connection_registry.py``.
"""

from __future__ import annotations

import gc
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import TYPE_CHECKING, TypeVar

import pytest

from markdown_vault_core._fts_connection import SqliteConnectionRegistry
from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.vault import Vault, VaultSettings
from tests.conftest import wait_for_writer_drain

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

T = TypeVar("T")


def _in_new_thread(call: Callable[[], T]) -> T:
    """Return what *call* returns, or raise what it raises, in a thread that ends."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(call).result(timeout=5)


def _make_vault(tmp_path: Path) -> Vault:
    """Build a writeable file-backed Vault."""
    vault = tmp_path / "vault"
    vault.mkdir(exist_ok=True)
    return Vault(
        source_dir=vault,
        settings=VaultSettings(
            index_path=tmp_path / "fts.sqlite",
            read_only=False,
        ),
    )


@pytest.mark.medium
class TestConnections:
    def test_each_thread_keeps_its_own(self) -> None:
        registry = SqliteConnectionRegistry(":memory:")
        main = registry.conn()
        first, again = _in_new_thread(lambda: (registry.conn(), registry.conn()))
        assert registry.conn() is main
        assert first is again
        assert first is not main
        registry.close()

    def test_the_schema_is_made_once(self) -> None:
        registry = SqliteConnectionRegistry(":memory:")
        made: list[sqlite3.Connection] = []
        registry.open_primary(made.append, lambda: None)
        _in_new_thread(registry.conn)
        assert made == [registry.primary_conn]
        registry.close()

    def test_every_thread_gets_the_pragmas(self) -> None:
        def pragmas() -> list[int]:
            conn = registry.conn()
            names = ("foreign_keys", "busy_timeout", "synchronous")
            return [conn.execute(f"PRAGMA {name}").fetchone()[0] for name in names]

        registry = SqliteConnectionRegistry(":memory:")
        registry.open_primary(lambda _conn: None, lambda: None)
        assert _in_new_thread(pragmas) == [1, 5000, 1]  # 1: ON and NORMAL
        registry.close()

    def test_close_reaches_the_connection_of_a_thread_that_ended(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Held by a weak reference, that connection would leak (#520).
        closed: list[int] = []

        class Tracked(sqlite3.Connection):
            def close(self) -> None:
                super().close()  # refuses another thread, unless opened for it
                closed.append(id(self))

        tracked_connect = partial(sqlite3.connect, factory=Tracked)
        monkeypatch.setattr(sqlite3, "connect", tracked_connect)
        registry = SqliteConnectionRegistry(":memory:")
        ids = [id(registry.conn()), _in_new_thread(lambda: id(registry.conn()))]
        gc.collect()
        assert closed == []
        registry.close()
        assert closed == ids

    def test_a_closed_index_refuses_a_new_thread(self) -> None:
        index = FTSIndex(db_path=":memory:")
        index.close()
        with pytest.raises(sqlite3.ProgrammingError, match="closed FTSIndex"):
            _in_new_thread(index.count_documents)

    def test_an_index_in_memory_is_shared(self) -> None:
        index = FTSIndex(db_path=":memory:")
        assert _in_new_thread(index.count_documents) == 0
        index.close()


@pytest.mark.small
def test_a_sqlite_without_a_shared_cache_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connect = SqliteConnectionRegistry.connect
    opened: list[sqlite3.Connection] = []

    def private_after_the_first(self: SqliteConnectionRegistry) -> sqlite3.Connection:
        opened.append(connect(self) if not opened else sqlite3.connect(":memory:"))
        return opened[-1]

    monkeypatch.setattr(SqliteConnectionRegistry, "connect", private_after_the_first)
    with pytest.raises(RuntimeError, match="shared-cache probe failed"):
        FTSIndex(db_path=":memory:")
    assert len(opened) == 2


@pytest.mark.medium
def test_concurrent_writers_serialize_via_vault_write_lock(
    tmp_path: Path,
) -> None:
    """Two writer threads each writing 20 distinct paths through Vault
    produce 40 docs with no SQLITE_BUSY / lost writes."""
    coll = _make_vault(tmp_path)
    coll.index.build_index()

    errors: list[BaseException] = []

    def writer(prefix: str) -> None:
        for i in range(20):
            try:
                coll.writer.write(f"{prefix}-{i}.md", f"# {prefix}{i}\n\nbody\n")
            except BaseException as exc:
                errors.append(exc)

    t1 = threading.Thread(target=writer, args=("a",))
    t2 = threading.Thread(target=writer, args=("b",))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    try:
        assert not errors, f"writer errors: {errors!r}"
        wait_for_writer_drain(coll)
        docs = coll.reader.list_documents()
        assert len(docs) == 40
    finally:
        coll.close()


@pytest.mark.medium
def test_concurrent_build_and_reads_pr518_pattern(tmp_path: Path) -> None:
    """The acceptance test for #519 (and prerequisite for #513).

    Background thread loops build_index(); main thread runs mixed read /
    search / write / edit concurrently. None of the cross-thread sqlite3
    errors that killed PRs #510/#515/#516/#518 must surface.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    # Seed a few notes so build_index has something to scan.
    for i in range(10):
        (vault / f"seed-{i}.md").write_text(f"# Seed {i}\n\ncontent {i}\n")

    coll = Vault(
        source_dir=vault,
        settings=VaultSettings(
            index_path=tmp_path / "fts.sqlite",
            read_only=False,
        ),
    )
    coll.index.build_index()

    errors: list[BaseException] = []
    stop = threading.Event()

    def background_build() -> None:
        for _ in range(5):
            if stop.is_set():
                return
            try:
                coll.index.build_index(force=True)
            except BaseException as exc:
                errors.append(exc)
                return

    def foreground_mix() -> None:
        try:
            for i in range(50):
                coll.reader.list_documents()
                coll.reader.search("content", limit=5)
                coll.writer.write(f"new-{i}.md", f"# New {i}\n\nbody\n")
                coll.reader.read(f"new-{i}.md")
                if i % 5 == 0:
                    coll.writer.edit(
                        f"new-{i}.md", f"# New {i}\n\nbody\n", f"# New {i}\n\nEDITED\n"
                    )
        except BaseException as exc:
            errors.append(exc)
        finally:
            stop.set()

    bg = threading.Thread(target=background_build)
    fg = threading.Thread(target=foreground_mix)
    bg.start()
    fg.start()
    fg.join(timeout=60)
    bg.join(timeout=10)
    # If either thread is still alive the join timed out — a deadlock would
    # otherwise leave errors empty and let the test silently pass.
    assert not fg.is_alive(), "foreground thread timed out — possible deadlock"
    assert not bg.is_alive(), "background thread timed out — possible deadlock"

    try:
        for exc in errors:
            assert not isinstance(
                exc,
                (
                    sqlite3.OperationalError,
                    sqlite3.InterfaceError,
                    sqlite3.ProgrammingError,
                ),
            ), f"cross-thread sqlite3 error: {exc!r}"
        assert not errors, f"unexpected errors: {errors!r}"
    finally:
        coll.close()
