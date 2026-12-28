"""A vector store found damaged after it opened is moved aside, never rebuilt over (#1881).

A SQLite store's open reads its rows but not every page, and a streamed
store keeps no rows resident, so damage can first show at a later read or
not at all until a rebuild writes into it. Either way the store is
renamed to ``.corrupt-<time>`` and rebuilt from the notes, as a store that
fails its open is.
"""

from __future__ import annotations

import contextlib
import sqlite3
import threading
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest

from markdown_vault_mcp.config_sections import VaultSettings
from markdown_vault_mcp.exceptions import StoreCorruptError, StoreUnavailableError
from markdown_vault_mcp.indexing.index_writer import BuildIndex, FlushDirtyEmbeddings
from markdown_vault_mcp.stores.sqlite_vectors import SqliteVectorBackend
from markdown_vault_mcp.types import ANY_TOKEN, EmbeddingIdentity
from markdown_vault_mcp.vault import Vault
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.vector_slot import (
    IDENTITY,
    LOCATION,
    ScriptedBackend,
    corrupt,
    scripted_slot,
    stored,
    unbuilt,
)
from tests.fixtures.vector_store_contract import doc
from tests.fixtures.vectors import damage_sqlite_page, metadata_by_path

if TYPE_CHECKING:
    from pathlib import Path

_UNDECODABLE = "UPDATE chunks SET metadata = CAST(x'ff' AS TEXT)"


def _source(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    if not root.exists():
        root.mkdir()
        (root / "alpha.md").write_text("# Alpha\n\nApples and pears.\n")
        (root / "beta.md").write_text("# Beta\n\nBoats and harbours.\n")
    return root


def _vault(tmp_path: Path, **kw: object) -> Vault:
    return Vault(
        source_dir=_source(tmp_path),
        settings=VaultSettings(
            index_path=tmp_path / "index.db",
            read_only=False,
            embedding_store="sqlite",
            **kw,  # type: ignore[arg-type]
        ),
        embedding_provider=MockEmbeddingProvider(),
    )


def _db(tmp_path: Path) -> Path:
    return tmp_path / "index-db-embeddings.sqlite3"


def _damage(tmp_path: Path, statement: str = _UNDECODABLE) -> None:
    """Damage the store's rows from outside, as a disk or another tool would."""
    conn = sqlite3.connect(_db(tmp_path))
    try:
        conn.execute(statement)
        conn.commit()
    finally:
        conn.close()


def _aside(tmp_path: Path) -> list[Path]:
    return sorted(tmp_path.glob("index-db-embeddings.sqlite3.corrupt-*"))


def _built(tmp_path: Path, **kw: object) -> Vault:
    vault = _vault(tmp_path, **kw)
    vault.index.build_index()
    vault.index.build_embeddings()
    return vault


@pytest.mark.medium
class TestAForcedRebuild:
    def test_moves_a_store_damaged_after_it_opened_aside_first(
        self, tmp_path: Path
    ) -> None:
        vault = _built(tmp_path)
        try:
            _damage(tmp_path)

            vault.index.build_embeddings(force=True)

            (copy,) = _aside(tmp_path)
            assert copy.stat().st_size > 0
            store = vault._vectors
            assert store is not None
            assert sorted(metadata_by_path(store)) == ["alpha.md", "beta.md"]
        finally:
            vault.close()

    def test_keeps_a_healthy_store_in_place(self, tmp_path: Path) -> None:
        vault = _built(tmp_path)
        try:
            vault.index.build_embeddings(force=True)
            assert _aside(tmp_path) == []
        finally:
            vault.close()


@pytest.mark.medium
class TestASearch:
    # Only a streamed store reads the database at a search; a resident one
    # serves from memory and meets the damage at a full rebuild instead.

    def test_moves_a_damaged_store_aside_rebuilds_it_and_answers(
        self, tmp_path: Path
    ) -> None:
        vault = _built(tmp_path, embedding_search="streamed")
        try:
            _damage(tmp_path)

            results = vault.reader.search("apples", mode="semantic")

            assert {r.path for r in results} >= {"alpha.md"}
            assert len(_aside(tmp_path)) == 1
        finally:
            vault.close()

    def test_get_similar_recovers_the_same_way(self, tmp_path: Path) -> None:
        vault = _built(tmp_path, embedding_search="streamed")
        try:
            _damage(tmp_path)

            similar = vault.reader.get_similar("alpha.md")

            assert [r.path for r in similar] == ["beta.md"]
            assert len(_aside(tmp_path)) == 1
        finally:
            vault.close()

    def test_a_process_that_does_not_own_the_files_raises_and_renames_nothing(
        self, tmp_path: Path
    ) -> None:
        _built(tmp_path).close()
        reader = _vault(tmp_path, owns_index_files=False, embedding_search="streamed")
        try:
            reader.index.build_index()
            reader.reader.search("apples", mode="semantic")  # opens the store
            _damage(tmp_path)
            with pytest.raises(StoreCorruptError):
                reader.reader.search("apples", mode="semantic")
        finally:
            reader.close()
        assert _aside(tmp_path) == []


@pytest.mark.medium
class TestAWriterJob:
    @pytest.mark.parametrize(
        ("job", "physical"),
        [
            ("reindex", False),
            ("reindex", True),
            ("flush", False),
            ("converge", False),
            ("build_index", False),
        ],
    )
    # One matrix verifies all writer boundaries and physical corruption.
    def test_writer_job_recovers_damaged_store(  # noqa: C901, PLR0915, RUF100
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        job: str,
        physical: bool,
    ) -> None:
        root = _source(tmp_path)
        if physical:
            for i in range(6):
                (root / f"note-{i}.md").write_text(f"# Note {i}\n\nOriginal.\n")
        vault = _built(tmp_path, embedding_search="streamed", embedding_batch_size=1)
        slot = vault._vector_slot
        reconciler = vault._index_mgr._embeddings._reconciler
        provider = vault._embedding_provider
        assert reconciler is not None and provider is not None
        condemn, reconcile, embed = slot.condemn, reconciler.reconcile, provider.embed
        observed: list[set[str]] = []
        calls = 0
        wasted = 0

        def observe_condemn(store: Any) -> bool:
            observed.append({row.path for row in vault._fts.search("sailboats")})
            return condemn(store)

        def observe_reconcile(*args: Any, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            return reconcile(*args, **kwargs)

        def observe_embed(texts: list[str]) -> list[list[float]]:
            nonlocal wasted
            if slot.has_suspect():
                wasted += len(texts)
            return embed(texts)

        try:
            if physical:
                damage_sqlite_page(_db(tmp_path), "sqlite_autoindex_documents_1")
                monkeypatch.setattr(provider, "embed", observe_embed)
                for path in root.glob("*.md"):
                    path.write_text(path.read_text() + "\nFresh sailboats.\n")
            else:
                _damage(tmp_path)
                if job in ("reindex", "build_index"):
                    (root / "alpha.md").write_text("# Alpha\n\nFresh kumquats.\n")
                    (root / "beta.md").write_text("# Beta\n\nFresh sailboats.\n")
            if job == "reindex":
                monkeypatch.setattr(slot, "condemn", observe_condemn)
                monkeypatch.setattr(reconciler, "reconcile", observe_reconcile)
                assert vault.index.reindex().modified == (8 if physical else 2)
                assert observed == [
                    {p.name for p in root.glob("*.md")} if physical else {"beta.md"}
                ]
                assert calls == 1
                assert wasted == 0
                if not physical:
                    assert {
                        r.path for r in vault.reader.search("kumquats", mode="keyword")
                    } == {"alpha.md"}
            elif job == "flush":
                writer = vault._coordinator.writer
                writer.mark_embedding_dirty(["alpha.md"])
                writer.submit(FlushDirtyEmbeddings()).result(timeout=5)
            elif job == "converge":
                assert vault.index.build_embeddings() == 2
            else:
                assert slot.mark_suspect(vault._vectors)
                vault.index.build_index(force=True)
                assert {
                    r.path for r in vault.reader.search("sailboats", mode="keyword")
                } == {"beta.md"}
            assert vault._coordinator.wait_for_drain(timeout=5)
            assert len(_aside(tmp_path)) == 1
            assert set(metadata_by_path(vault._vectors)) == {
                p.name for p in root.glob("*.md")
            }
            assert "writer_job_failed" not in caplog.text
        finally:
            vault.close()

    def test_deferred_vectors_do_not_rebuild_suspect(self, tmp_path: Path) -> None:
        vault = _built(tmp_path, embedding_search="streamed")
        try:
            _damage(tmp_path)
            assert vault._vector_slot.mark_suspect(vault._vectors)
            manager = vault._index_mgr._embeddings
            with manager.vectors_deferred():
                vault.index.reindex()
                assert not _aside(tmp_path)
            vault.index.reindex()
            assert len(_aside(tmp_path)) == 1
        finally:
            vault.close()

    @pytest.mark.parametrize("job", ["reindex", "flush"])
    def test_failed_quarantine_propagates_and_later_recovers(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, job: str
    ) -> None:
        vault = _built(tmp_path, embedding_search="streamed")
        backend = vault._vector_slot._backend
        original = backend.quarantine
        writer = vault._coordinator.writer

        def unavailable(_location: Any) -> None:
            raise StoreUnavailableError(
                "rename unavailable", backend="sqlite", location="fixture"
            )

        try:
            _damage(tmp_path)
            monkeypatch.setattr(backend, "quarantine", unavailable)
            if job == "reindex":
                (_source(tmp_path) / "alpha.md").write_text(
                    "# Alpha\n\nFresh kumquats.\n"
                )
                with pytest.raises(StoreUnavailableError, match="rename unavailable"):
                    vault.index.reindex()
                assert {
                    r.path for r in vault.reader.search("kumquats", mode="keyword")
                } == {"alpha.md"}
            else:
                writer.mark_embedding_dirty(["alpha.md"])
                with pytest.raises(StoreUnavailableError, match="rename unavailable"):
                    writer.submit(FlushDirtyEmbeddings()).result(timeout=5)
            monkeypatch.setattr(backend, "quarantine", original)
            if job == "reindex":
                vault.index.build_embeddings()
            else:
                writer.submit(FlushDirtyEmbeddings()).result(timeout=5)
            assert len(_aside(tmp_path)) == 1
            assert set(metadata_by_path(vault._vectors)) == {"alpha.md", "beta.md"}
        finally:
            vault.close()

    @pytest.mark.parametrize("job", ["purge", "build"])
    def test_count_corruption_recovers(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, job: str
    ) -> None:
        from markdown_vault_mcp.stores.sqlite_vectors import SqliteVectorStore

        _built(tmp_path, embedding_search="streamed").close()
        vault = _vault(
            tmp_path,
            embedding_search="streamed",
            owns_index_files=True,
            exclude_patterns=["alpha.md"] if job == "purge" else [],
        )
        try:
            vault.index.build_index()
            if job == "build":
                vault.reader.search("apples", mode="semantic")
            else:
                assert vault._index_mgr._embeddings._loaded_store() is None
            original = SqliteVectorStore.count
            raised = False

            def count(instance: Any) -> int:
                nonlocal raised
                if not raised:
                    raised = True
                    raise StoreCorruptError(
                        "damaged", backend="sqlite", location="fixture"
                    )
                return original.__get__(instance, SqliteVectorStore)

            monkeypatch.setattr(SqliteVectorStore, "count", property(count))
            if job == "purge":
                (_source(tmp_path) / "beta.md").write_text(
                    "# Beta\n\nFresh sailboats.\n"
                )
                vault.index.reindex()
                assert len(_aside(tmp_path)) == 1
                assert {
                    r.path for r in vault.reader.search("sailboats", mode="keyword")
                } == {"beta.md"}
                assert set(metadata_by_path(vault._vectors)) == {"beta.md"}
            else:
                assert vault.index.build_embeddings() == 2
                assert len(_aside(tmp_path)) == 1
        finally:
            vault.close()

    @pytest.mark.parametrize(
        "case", ["read_unowned", "read_injected", "purge_count", "build_count"]
    )
    def test_unrecoverable_store_read_raises(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
    ) -> None:
        if case == "read_injected":
            provider = MockEmbeddingProvider()
            base = tmp_path / "injected"
            store = SqliteVectorBackend(search="streamed").open(
                base, EmbeddingIdentity.of(provider, "v1")
            )
            vault = Vault(
                source_dir=_source(tmp_path),
                settings=VaultSettings(
                    index_path=tmp_path / "index.db", read_only=False
                ),
                embedding_provider=provider,
                vector_store=store,
            )
            vault.index.build_index()
            vault.index.build_embeddings()
            path = base.with_suffix(".sqlite3")
        else:
            _built(tmp_path).close()
            vault = _vault(
                tmp_path,
                owns_index_files=False,
                embedding_search="streamed",
                exclude_patterns=["alpha.md"] if case == "purge_count" else [],
            )
            vault.index.build_index()
            if case != "purge_count":
                vault.reader.search("apples", mode="semantic")
            store = None
            path = _db(tmp_path)
        try:
            if case.endswith("_count"):
                from markdown_vault_mcp.stores.sqlite_vectors import SqliteVectorStore

                def bad_count(_instance: Any) -> int:
                    raise StoreCorruptError(
                        "damaged", backend="sqlite", location="fixture"
                    )

                monkeypatch.setattr(SqliteVectorStore, "count", property(bad_count))
                with pytest.raises(StoreCorruptError):
                    vault.index.reindex() if case == "purge_count" else vault.index.build_embeddings()
                assert not _aside(tmp_path)
                return
            with contextlib.closing(sqlite3.connect(path)) as conn:
                conn.execute(_UNDECODABLE)
                conn.commit()
            writer = vault._coordinator.writer
            writer.mark_embedding_dirty(["alpha.md"])
            with pytest.raises(StoreCorruptError):
                writer.submit(FlushDirtyEmbeddings()).result(timeout=5)
            assert not list(tmp_path.glob("*.corrupt-*"))
        finally:
            vault.close()
            if store is not None:
                store.close()

    @pytest.mark.parametrize("partial", [False, True])
    @pytest.mark.parametrize("trigger", ["writer", "read", "public"])
    def test_failed_recovery_can_be_rebuilt_explicitly(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        partial: bool,
        trigger: str,
    ) -> None:
        root = _source(tmp_path)
        (root / "gamma.md").write_text("# Gamma\n\nUnchanged blueberries.\n")
        vault = _built(tmp_path, embedding_search="streamed", embedding_batch_size=1)
        provider = vault._embedding_provider
        assert provider is not None
        original = provider.embed
        calls = 0
        failed = threading.Event()

        def failing(texts: list[str]) -> list[list[float]]:
            nonlocal calls
            if trigger == "read" and texts == ["apples"]:
                return original(texts)
            calls += 1
            if partial and calls != 2:
                return original(texts)
            failed.set()
            raise RuntimeError("provider unavailable")

        try:
            _damage(tmp_path)
            monkeypatch.setattr(provider, "embed", failing)
            if trigger == "writer":
                (root / "alpha.md").write_text("# Alpha\n\nFresh kumquats.\n")
                with pytest.raises(RuntimeError, match="build_embeddings"):
                    vault.index.reindex()
            elif trigger == "read":
                vault.reader.search("apples", mode="semantic")
            else:
                vault.writer.write("alpha.md", "# Alpha\n\nFresh kumquats.\n")
                assert failed.wait(5)
                vault._coordinator.writer.submit(FlushDirtyEmbeddings()).result(
                    timeout=5
                )
            assert len(_aside(tmp_path)) == 1
            if trigger != "public":
                assert len(metadata_by_path(vault._vectors)) == (2 if partial else 0)
            monkeypatch.setattr(provider, "embed", original)
            if trigger == "public":
                vault.writer.write("alpha.md", "# Alpha\n\nFresh lemons.\n")
                assert vault._coordinator.wait_for_drain(timeout=5)
                vault._coordinator.writer.submit(FlushDirtyEmbeddings()).result(
                    timeout=5
                )
            else:
                vault.index.build_embeddings()
            assert set(metadata_by_path(vault._vectors)) == {
                "alpha.md",
                "beta.md",
                "gamma.md",
            }
        finally:
            vault.close()

    def test_recovery_publish_failure_retries_unchanged_notes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from markdown_vault_mcp.stores.sqlite_vectors import SqliteVectorStore

        vault = _built(tmp_path, embedding_search="streamed")
        publish = SqliteVectorStore.publish_generation
        failed = False

        def fail_once(store: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal failed
            if not failed:
                failed = True
                raise OSError("synthetic disk full")
            return publish(store, *args, **kwargs)

        try:
            _damage(tmp_path)
            monkeypatch.setattr(SqliteVectorStore, "publish_generation", fail_once)
            (_source(tmp_path) / "alpha.md").write_text("# Alpha\n\nFresh kumquats.\n")
            with pytest.raises(OSError, match="disk full"):
                vault.index.reindex()
            assert len(_aside(tmp_path)) == 1
            vault.writer.write("alpha.md", "# Alpha\n\nFresh lemons.\n")
            assert vault._coordinator.wait_for_drain(timeout=5)
            assert set(metadata_by_path(vault._vectors)) == {"alpha.md", "beta.md"}
        finally:
            vault.close()

    def test_build_index_purge_recovery_retries_unchanged_notes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _source(tmp_path)
        (root / "gamma.md").write_text("# Gamma\n\nBlueberries.\n")
        vault = _built(tmp_path, embedding_search="streamed", embedding_batch_size=1)
        provider = vault._embedding_provider
        assert provider is not None
        embed = provider.embed
        calls = 0

        def fail_second(texts: list[str]) -> list[list[float]]:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("synthetic provider outage")
            return embed(texts)

        try:
            _damage(tmp_path)
            vault._index_mgr._exclude_patterns = ["alpha.md"]
            monkeypatch.setattr(provider, "embed", fail_second)
            with pytest.raises(RuntimeError, match="build_embeddings"):
                vault._coordinator.writer.submit(BuildIndex()).result(timeout=5)
            assert len(_aside(tmp_path)) == 1
            assert "alpha.md" not in {row["path"] for row in vault._fts.list_notes()}
            monkeypatch.setattr(provider, "embed", embed)
            vault.writer.write("beta.md", "# Beta\n\nFresh lemons.\n")
            assert vault._coordinator.wait_for_drain(timeout=5)
            assert set(metadata_by_path(vault._vectors)) == {"beta.md", "gamma.md"}
        finally:
            vault.close()

    @pytest.mark.parametrize("complete", [False, True])
    def test_recovery_preserves_empty_build_behavior(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, complete: bool
    ) -> None:
        vault = _built(tmp_path, embedding_search="streamed")
        try:
            root = _source(tmp_path)
            (root / "keep.txt").write_text("Keep the vault nonempty.")
            (root / "alpha.md").unlink()
            (root / "beta.md").unlink()
            vault.index.reindex()
            assert vault._vector_slot.mark_suspect(vault._vectors)
            monkeypatch.setattr(vault._fts, "is_build_walk_complete", lambda: complete)
            assert vault._index_mgr._embeddings.rebuild_after_fault(_strict=True) == 0
        finally:
            vault.close()


def _damaged() -> Any:
    """Return an in-memory store whose check finds damage."""
    store = stored()
    store.verify = Mock(side_effect=corrupt())  # type: ignore[attr-defined]
    return store


@pytest.mark.small
class TestCondemn:
    def test_closes_the_installed_store_and_moves_it_aside(self) -> None:
        backend = ScriptedBackend(stored())
        slot = scripted_slot(backend)
        store = slot.get(rebuild=None)

        assert slot.condemn(store) is True

        assert slot.current() is None
        # Closed first: no handle stays on a renamed file.
        assert backend.events == ["open1", "close open1", "quarantine"]
        backend.quarantine.assert_called_once_with(LOCATION)

    def test_a_suspect_store_condemned_directly_is_not_condemned_again(self) -> None:
        # A full rebuild's verify can condemn a store a search marked first.
        slot = scripted_slot(ScriptedBackend(stored()))
        store = slot.get(rebuild=None)
        assert slot.mark_suspect(store)

        assert slot.condemn(store) is True

        assert slot.condemn_suspect() is False

    def test_a_store_already_replaced_is_left_alone(self) -> None:
        backend = ScriptedBackend(stored())
        slot = scripted_slot(backend)
        installed = slot.get(rebuild=None)

        assert slot.condemn(stored()) is False

        assert slot.current() is installed
        assert backend.events == ["open1"]

    def test_stale_suspect_does_not_block_replacement(self) -> None:
        slot = scripted_slot(ScriptedBackend(stored()))
        store = slot.get(rebuild=None)
        assert slot.mark_suspect(store)
        slot.fresh()
        assert not slot.has_suspect()

    @pytest.mark.parametrize(
        "options", [{"location": None}, {"owns_files": False}], ids=["memory", "reader"]
    )
    def test_a_slot_without_files_of_its_own_condemns_nothing(
        self, options: dict[str, Any]
    ) -> None:
        backend = ScriptedBackend(stored())
        slot = scripted_slot(backend, **options)
        store = slot.get(rebuild=None)

        assert slot.condemn(store) is False

        assert slot.current() is store
        assert backend.events == ["open1"]


@pytest.mark.medium
def test_no_thread_reopens_the_damaged_files_before_they_move() -> None:
    backend = ScriptedBackend(stored(), unbuilt())
    slot = scripted_slot(backend)
    store = slot.get(rebuild=None)
    opened: list[Any] = []
    rival = threading.Thread(target=lambda: opened.append(slot.get(rebuild=None)))

    def quarantine(_location: Any) -> None:
        # Another thread asks for the store while the files still exist: it
        # must wait for the rename, not reopen them.
        rival.start()
        rival.join(timeout=0.1)
        assert rival.is_alive()
        backend.events.append("quarantine")

    backend.quarantine.side_effect = quarantine

    assert slot.condemn(store) is True

    rival.join(timeout=5)
    assert backend.events == ["open1", "close open1", "quarantine", "open2"]
    (reopened,) = opened
    assert reopened.count == 0


@pytest.mark.small
class TestRebuiltAfterRead:
    def test_condemns_on_the_rebuild_and_returns_the_rebuilt_store(self) -> None:
        backend = ScriptedBackend(stored())
        slot = scripted_slot(backend)
        store = slot.get(rebuild=None)

        def rebuild() -> None:
            assert slot.condemn_suspect() is True
            slot.fresh()

        rebuilt = slot.rebuilt_after_read(store, rebuild)

        assert rebuilt is slot.current()
        assert rebuilt is not store
        assert backend.events == ["open1", "close open1", "quarantine", "fresh1"]

    def test_returns_the_store_another_thread_installed(self) -> None:
        slot = scripted_slot(ScriptedBackend(stored()))
        stale = slot.get(rebuild=None)
        replacement = slot.fresh()

        assert slot.rebuilt_after_read(stale, lambda: pytest.fail("rebuilt")) is (
            replacement
        )

    def test_a_slot_that_does_not_own_the_files_returns_nothing(self) -> None:
        slot = scripted_slot(ScriptedBackend(stored()), owns_files=False)
        store = slot.get(rebuild=None)

        assert slot.rebuilt_after_read(store, lambda: pytest.fail("rebuilt")) is None

    def test_a_rebuild_that_replaces_nothing_raises(self) -> None:
        slot = scripted_slot(ScriptedBackend(stored()))
        store = slot.get(rebuild=None)

        with pytest.raises(ValueError, match="damaged"):
            slot.rebuilt_after_read(store, lambda: None)


@pytest.mark.small
class TestRebuildTarget:
    def test_a_damaged_store_is_condemned_and_a_fresh_one_returned(self) -> None:
        backend = ScriptedBackend(_damaged())
        slot = scripted_slot(backend)
        store = slot.get(rebuild=None)

        target = slot.rebuild_target()

        assert target is not store
        assert target.count == 0
        assert backend.events == ["open1", "close open1", "quarantine", "fresh1"]

    def test_a_damaged_store_replaced_meanwhile_still_gets_a_fresh_one(self) -> None:
        damaged, replacement = _damaged(), stored()
        backend = ScriptedBackend(damaged)
        slot = scripted_slot(backend)
        slot.get(rebuild=None)

        def replaced_meanwhile() -> None:
            slot.replace(replacement)
            raise corrupt()

        damaged.verify.side_effect = replaced_meanwhile

        target = slot.rebuild_target()

        assert target.count == 0
        assert target not in (damaged, replacement)
        assert "quarantine" not in backend.events


def _seeded(base: Path) -> None:
    store = SqliteVectorBackend().open(base, IDENTITY)
    store.replace_document(doc("a.md", [[1.0, 0.0, 0.0]]), expected_token=ANY_TOKEN)
    store.close()


class TestVerify:
    @pytest.mark.medium
    def test_a_fresh_store_has_nothing_to_check(self, tmp_path: Path) -> None:
        base = tmp_path / "vec"
        _seeded(base)
        store = SqliteVectorBackend().open_fresh(base, IDENTITY)
        try:
            store.verify()
        finally:
            store.close()

    @pytest.mark.small
    def test_a_closed_store_refuses(self) -> None:
        store = SqliteVectorBackend().open(None, IDENTITY)
        store.close()
        with pytest.raises(RuntimeError, match="closed"):
            store.verify()

    @pytest.mark.medium
    def test_a_healthy_store_passes(self, tmp_path: Path) -> None:
        base = tmp_path / "vec"
        _seeded(base)
        store = SqliteVectorBackend().open(base, IDENTITY)
        try:
            store.verify()
        finally:
            store.close()

    @pytest.mark.medium
    @pytest.mark.parametrize(
        "statement",
        [
            "UPDATE chunks SET metadata = CAST(x'ff' AS TEXT)",
            "UPDATE chunks SET vector = x'00000000'",
            "UPDATE documents SET token = CAST(x'ff' AS TEXT)",
        ],
        ids=["undecodable-metadata", "short-vector", "undecodable-token"],
    )
    def test_rows_damaged_after_the_open_are_corrupt(
        self, tmp_path: Path, statement: str
    ) -> None:
        base = tmp_path / "vec"
        _seeded(base)
        store = SqliteVectorBackend(search="streamed").open(base, IDENTITY)
        conn = sqlite3.connect(base.with_suffix(".sqlite3"))
        conn.execute(statement)
        conn.commit()
        conn.close()
        try:
            with pytest.raises(StoreCorruptError):
                store.verify()
        finally:
            store.close()

    @pytest.mark.medium
    def test_pages_damaged_after_the_open_are_corrupt(self, tmp_path: Path) -> None:
        base = tmp_path / "vec"
        store = SqliteVectorBackend(search="streamed").open(base, IDENTITY)
        store.publish_generation(
            IDENTITY,
            [doc(f"n{i}.md", [[1.0, 0.0, 0.0]], pad="x" * 400) for i in range(2000)],
        )
        path = base.with_suffix(".sqlite3")
        store.checkpoint()
        size = path.stat().st_size
        with path.open("r+b") as fh:
            fh.seek(size // 2)
            fh.write(b"\xff" * 32 * 1024)
        try:
            with pytest.raises(StoreCorruptError):
                store.verify()
        finally:
            store.close()
