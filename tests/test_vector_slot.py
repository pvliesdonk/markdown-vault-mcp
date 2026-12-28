"""The vault's vector slot (#1777, #1778)."""

from __future__ import annotations

import logging
import sqlite3
import threading
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_mcp.exceptions import (
    ReadOnlyError,
    StoreIncompatibleError,
    StoreUnavailableError,
)
from markdown_vault_mcp.managers._vector_slot import VectorStoreSlot
from markdown_vault_mcp.stores.numpy_sidecar import NumpySidecarBackend
from markdown_vault_mcp.stores.sqlite_vectors import SqliteVectorBackend
from markdown_vault_mcp.types import ANY_TOKEN, EmbeddingIdentity
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.vector_slot import (
    IDENTITY,
    LOCATION,
    PROVIDER,
    ScriptedBackend,
    corrupt,
    incompatible,
    scripted_slot,
    stored,
    unavailable,
    unbuilt,
)
from tests.fixtures.vector_store_contract import doc

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_mcp.interfaces import VectorBackend


def _slot(location: Path | None, **kwargs: Any) -> VectorStoreSlot:
    """Return a slot over the real numpy backend."""
    return VectorStoreSlot(
        backend=NumpySidecarBackend(),
        location=location,
        provider=PROVIDER,
        text_format="v1",
        **kwargs,
    )


def _close_failures(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.msg.startswith("vector_store_close_failed ")]


@pytest.mark.small
class TestOpening:
    def test_opens_once_and_installs(self) -> None:
        backend = ScriptedBackend(stored())
        slot = scripted_slot(backend)
        store = slot.get(rebuild=None)
        assert slot.get(rebuild=None) is store
        assert slot.current() is store
        assert store.count == 1
        assert backend.events == ["open1"]

    def test_an_owned_incompatible_store_rebuilds(self) -> None:
        backend = ScriptedBackend(incompatible())
        slot = scripted_slot(backend)
        rebuilt: list[int] = []

        def rebuild() -> None:
            rebuilt.append(1)
            slot.fresh()

        store = slot.get(rebuild=rebuild)
        assert (rebuilt, store.count, store.identity) == ([1], 0, IDENTITY)
        assert slot.get(rebuild=rebuild) is store
        assert rebuilt == [1]
        assert backend.events == ["open1", "fresh1"]  # nothing moved aside

    def test_an_owned_corrupt_store_is_moved_aside_and_rebuilt(self) -> None:
        backend = ScriptedBackend(corrupt(), corrupt())
        slot = scripted_slot(backend)
        store = slot.get(rebuild=slot.fresh)
        assert store.count == 0
        # Opened again before the rename: another thread may have replaced it.
        assert backend.events == ["open1", "open2", "quarantine", "fresh1"]
        backend.quarantine.assert_called_once_with(LOCATION)

    def test_a_store_another_thread_recovered_is_neither_moved_nor_rebuilt(
        self,
    ) -> None:
        # Seen corrupt, then healthy: another thread moved the damaged files
        # aside in between. Its healthy store must not be renamed (#1505).
        backend = ScriptedBackend(corrupt(), stored())
        store = scripted_slot(backend).get(rebuild=lambda: pytest.fail("rebuilt"))
        assert store.count == 1
        assert backend.events == ["open1", "open2"]

    def test_a_store_another_thread_left_at_another_model_is_rebuilt_not_moved(
        self,
    ) -> None:
        backend = ScriptedBackend(corrupt(), incompatible())
        slot = scripted_slot(backend)
        assert slot.get(rebuild=slot.fresh).count == 0
        assert backend.events == ["open1", "open2", "fresh1"]

    def test_a_rebuild_that_installs_nothing_raises(self) -> None:
        slot = scripted_slot(ScriptedBackend(corrupt(), corrupt()))
        with pytest.raises(ValueError, match="rebuild"):
            slot.get(rebuild=lambda: None)

    def test_a_rebuild_that_raises_is_logged_then_propagates(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        slot = scripted_slot(ScriptedBackend(corrupt(), corrupt()))

        def rebuild() -> None:
            raise RuntimeError("provider down")

        with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError):
            slot.get(rebuild=rebuild)
        assert any(
            r.msg.startswith("vector_store_rebuild_failed") for r in caplog.records
        )

    @pytest.mark.parametrize("fault", [corrupt, incompatible])
    def test_without_a_rebuild_a_fault_is_unusable(
        self, fault: Callable[[], Exception]
    ) -> None:
        error = fault()
        backend = ScriptedBackend(error)
        slot = scripted_slot(backend, owns_files=False)
        with pytest.raises(type(error)):
            slot.get(rebuild=None)
        assert backend.events == ["open1"]

    def test_unavailable_propagates_and_never_rebuilds(self) -> None:
        backend = ScriptedBackend(unavailable())
        slot = scripted_slot(backend)
        with pytest.raises(StoreUnavailableError):
            slot.get(rebuild=lambda: pytest.fail("rebuilt"))
        assert backend.events == ["open1"]


@pytest.mark.small
class TestInjectedStore:
    def test_an_injected_store_is_used_never_rebuilt_never_closed(self) -> None:
        injected = stored()
        slot = _slot(None, store=injected)
        assert slot.get(rebuild=lambda: pytest.fail("rebuilt")) is injected
        slot.close()
        assert injected.count == 1  # still open

    def test_a_forced_rebuild_empties_an_injected_store_first(self) -> None:
        injected = stored()
        slot = _slot(None, store=injected)
        assert slot.fresh() is injected
        assert (injected.count, injected.generation) == (0, 1)


@pytest.mark.small
class TestLifecycleAndDescription:
    def test_close_closes_what_the_slot_opened(self) -> None:
        slot = scripted_slot(ScriptedBackend(stored()))
        store = slot.get(rebuild=None)
        slot.close()
        with pytest.raises(RuntimeError, match="closed"):
            store.count  # noqa: B018
        assert slot.current() is None

    def test_describe(self) -> None:
        slot = scripted_slot(ScriptedBackend(unbuilt()))
        assert slot.describe() == {
            "backend": "numpy",
            "identity": None,
            "generation": None,
            "search_mode": None,
            "search_workspace_bytes": None,
            "stored_bytes": None,
            "resident_vector_bytes": None,
            "store_details": None,
        }
        slot.writable(rebuild=None)
        assert slot.describe() == {
            "backend": "numpy",
            "identity": {
                "provider": "mock",
                "model": "mock-dim-3",
                "variant": "",
                "text_format": "v1",
                "dimension": 3,
            },
            "generation": 0,
            "search_mode": "resident",
            "search_workspace_bytes": None,
            "stored_bytes": None,  # in memory; a store on disk measures its files
            "resident_vector_bytes": 0,
            "store_details": None,
        }

    def test_describe_includes_store_details_only_from_a_store_that_gives_them(
        self,
    ) -> None:
        injected = NumpySidecarBackend().open(None, IDENTITY)

        class _Describing:
            def __getattr__(self, name: str) -> Any:
                return getattr(injected, name)

            def describe(self) -> dict[str, Any]:
                return {"host": "db", "schema": "vault_a"}

        slot = _slot(None, store=_Describing())
        slot.get(rebuild=None)
        assert slot.describe()["store_details"] == {"host": "db", "schema": "vault_a"}
        plain = _slot(None, store=injected)
        plain.get(rebuild=None)
        assert plain.describe()["store_details"] is None
        injected.close()

    def test_describe_a_store_that_reports_no_resources(self) -> None:
        injected = NumpySidecarBackend().open(None, IDENTITY)

        class _Opaque:
            """A store that does not report its resources."""

            def __getattr__(self, name: str) -> Any:
                if name == "resources":
                    raise AttributeError(name)
                return getattr(injected, name)

        slot = _slot(None, store=_Opaque())
        slot.get(rebuild=None)
        described = slot.describe()
        assert described["generation"] == 0
        costs = (
            "search_mode",
            "search_workspace_bytes",
            "stored_bytes",
            "resident_vector_bytes",
        )
        assert {k: described[k] for k in costs} == dict.fromkeys(costs)
        injected.close()


class _SameNameProvider(MockEmbeddingProvider):
    """One model name at any dimension, as an endpoint swap can produce."""

    @property
    def model_name(self) -> str:
        return "same-name"


SAME_NAME = EmbeddingIdentity("mock", "same-name", "", "v1", 3)


@pytest.mark.small
class TestDimensionOnTheWritePath:
    def test_reads_open_without_asking_the_provider_for_its_dimension(self) -> None:
        class Down(_SameNameProvider):
            @property
            def dimension(self) -> int:
                raise ConnectionError("down")

        backend = ScriptedBackend(stored(SAME_NAME))
        store = scripted_slot(backend, provider=Down()).get(rebuild=None)
        assert (store.count, store.identity.dimension) == (1, 3)
        # 0 asks the store for the dimension it holds.
        assert backend.opened_with == [
            EmbeddingIdentity("mock", "same-name", "", "v1", 0)
        ]

    def test_a_dimension_change_under_the_same_model_rebuilds_before_writing(
        self,
    ) -> None:
        slot = scripted_slot(
            ScriptedBackend(stored(SAME_NAME)), provider=_SameNameProvider(dim=4)
        )
        rebuilt: list[int] = []

        def rebuild() -> None:
            rebuilt.append(1)
            slot.fresh()

        writes = slot.writable(rebuild=rebuild)
        assert rebuilt == [1]
        assert writes.identity.dimension == 4

    def test_without_ownership_a_dimension_change_is_unusable_for_writes(self) -> None:
        slot = scripted_slot(
            ScriptedBackend(stored(SAME_NAME)),
            provider=_SameNameProvider(dim=4),
            owns_files=False,
        )
        with pytest.raises(StoreIncompatibleError, match="dimension"):
            slot.writable(rebuild=None)

    def test_a_dimension_rebuild_does_not_publish_into_the_old_store(self) -> None:
        slot = scripted_slot(
            ScriptedBackend(stored(SAME_NAME)), provider=_SameNameProvider(dim=4)
        )
        old = slot.get(rebuild=None)
        targets: list[object] = []
        slot.writable(rebuild=lambda: targets.append(slot.rebuild_target()))
        assert targets
        assert targets[0] is not old

    def test_an_empty_injected_store_takes_the_provider_dimension(self) -> None:
        injected = unbuilt()
        slot = _slot(None, store=injected)
        writes = slot.writable(rebuild=None)
        assert writes is injected
        assert injected.identity.dimension == 3

    def test_a_populated_injected_store_of_another_dimension_is_refused(
        self,
    ) -> None:
        injected = stored(SAME_NAME)
        slot = scripted_slot(
            ScriptedBackend(),
            location=None,
            provider=_SameNameProvider(dim=4),
            store=injected,
        )
        with pytest.raises(StoreIncompatibleError, match="dimension"):
            slot.writable(rebuild=lambda: pytest.fail("rebuilt"))
        assert injected.count == 1


@pytest.mark.small
class TestWritingThroughTheSlot:
    def test_writable_returns_the_installed_store(self) -> None:
        slot = scripted_slot(ScriptedBackend(unbuilt()))
        store = slot.writable(rebuild=None)
        assert slot.current() is store
        assert store.identity == IDENTITY

    def test_ownership_is_visible(self) -> None:
        assert _slot(None).owns_files
        assert not _slot(None, owns_files=False).owns_files

    def test_an_open_owned_store_is_its_own_rebuild_target(self) -> None:
        slot = scripted_slot(ScriptedBackend(stored()))
        store = slot.get(rebuild=None)
        assert slot.rebuild_target() is store
        assert store.count == 1

    def test_an_unopened_owned_store_is_opened_as_the_rebuild_target(self) -> None:
        slot = scripted_slot(ScriptedBackend(stored()))
        target = slot.rebuild_target()
        assert target.count == 1
        assert slot.current() is target

    def test_a_corrupt_store_is_moved_aside_for_a_fresh_rebuild_target(self) -> None:
        backend = ScriptedBackend(corrupt(), corrupt())
        slot = scripted_slot(backend)
        target = slot.rebuild_target()
        assert target.count == 0
        assert slot.current() is target
        # Moved aside, not rebuilt over (#1505 child 9).
        assert backend.events == ["open1", "open2", "quarantine", "fresh1"]

    def test_a_store_of_another_model_gives_way_to_a_fresh_rebuild_target(
        self,
    ) -> None:
        backend = ScriptedBackend(incompatible())
        assert scripted_slot(backend).rebuild_target().count == 0
        assert backend.events == ["open1", "fresh1"]

    def test_a_process_that_does_not_own_the_files_may_not_rebuild(self) -> None:
        backend = ScriptedBackend()
        slot = scripted_slot(backend, owns_files=False)
        with pytest.raises(ReadOnlyError):
            slot.rebuild_target()
        with pytest.raises(ReadOnlyError):
            slot.fresh()
        assert backend.events == []

    def test_writable_current_skips_a_store_of_another_model(self) -> None:
        other = stored(EmbeddingIdentity("mock", "other-model", "", "v1", 3))
        assert _slot(None, store=other).writable_current() is None
        same = stored()
        assert _slot(None, store=same).writable_current() is same
        assert _slot(None).writable_current() is None

    def test_an_injected_store_of_another_model_is_refused_for_writing(self) -> None:
        other = EmbeddingIdentity("mock", "other-model", "", "v1", 3)
        injected = stored(other)
        slot = _slot(None, store=injected)
        with pytest.raises(StoreIncompatibleError, match="other-model"):
            slot.writable(rebuild=lambda: pytest.fail("rebuilt"))
        assert (injected.count, injected.identity) == (1, other)

    def test_an_empty_injected_store_of_another_model_takes_the_provider_identity(
        self,
    ) -> None:
        injected = NumpySidecarBackend().open(
            None, EmbeddingIdentity("mock", "other-model", "", "v1", 3)
        )
        slot = _slot(None, store=injected)
        assert slot.writable(rebuild=None) is injected
        assert injected.identity == IDENTITY

    def test_an_injected_store_of_another_model_is_emptied_before_a_rebuild(
        self,
    ) -> None:
        injected = stored(EmbeddingIdentity("mock", "other-model", "", "v1", 3))
        slot = _slot(None, store=injected)
        assert slot.rebuild_target() is injected
        assert (injected.count, injected.identity) == (0, IDENTITY)

    def test_an_injected_rebuild_target_keeps_its_rows(self) -> None:
        injected = stored()
        slot = _slot(None, store=injected)
        assert slot.rebuild_target() is injected
        assert (injected.count, injected.generation) == (1, 0)


@pytest.mark.small
class TestTheSlotClosesWhatItStopsUsing:
    def test_reads_before_the_first_build_reuse_one_provisional_store(self) -> None:
        backend = ScriptedBackend(unbuilt())
        slot = scripted_slot(backend)
        first = slot.get(rebuild=None)
        assert slot.get(rebuild=None) is first  # reused, not reopened
        assert backend.events == ["open1"]
        # Still not installed: the writer learns the dimension.
        assert slot.current() is None

    def test_the_build_closes_the_provisional_store_it_replaces(self) -> None:
        backend = ScriptedBackend(unbuilt())
        slot = scripted_slot(backend)
        slot.get(rebuild=None)
        slot.writable(rebuild=None)  # an empty store of dimension 0 → fresh()
        assert backend.events == ["open1", "close open1", "fresh1"]

    def test_closing_the_slot_closes_a_provisional_store(self) -> None:
        backend = ScriptedBackend(unbuilt())
        slot = scripted_slot(backend)
        slot.get(rebuild=None)
        slot.close()
        assert backend.events == ["open1", "close open1"]

    def test_replace_closes_a_provisional_store(self) -> None:
        backend = ScriptedBackend(unbuilt())
        slot = scripted_slot(backend)
        slot.get(rebuild=None)
        other = stored()
        slot.replace(other)
        assert backend.events == ["open1", "close open1"]
        assert slot.current() is other

    def test_fresh_closes_the_old_store_before_it_opens_another(self) -> None:
        # A numpy store writes its pending rows on close: after the rebuild's
        # own persist, that would undo the rebuild.
        backend = ScriptedBackend(stored())
        slot = scripted_slot(backend)
        slot.writable(rebuild=None)
        slot.fresh()
        assert backend.events == ["open1", "close open1", "fresh1"]

    def test_a_provisional_store_that_fails_to_close_is_logged_and_dropped(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        slot = scripted_slot(ScriptedBackend(unbuilt(), fail_close=True))
        slot.get(rebuild=None)
        with caplog.at_level(logging.WARNING):
            store = slot.writable(rebuild=None)
        assert slot.current() is store  # installed anyway
        (event,) = _close_failures(caplog)
        assert event.exc_info is not None

    def test_an_installed_store_that_fails_to_close_is_logged_and_dropped(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        slot = scripted_slot(ScriptedBackend(stored(), fail_close=True))
        old = slot.writable(rebuild=None)
        with caplog.at_level(logging.WARNING):
            rebuilt = slot.fresh()
        assert rebuilt is not old
        assert slot.current() is rebuilt
        assert len(_close_failures(caplog)) == 1

    def test_a_failed_fresh_open_leaves_the_slot_empty(self) -> None:
        backend = ScriptedBackend(unbuilt(), unbuilt(), fail_fresh=True)
        slot = scripted_slot(backend)
        slot.get(rebuild=None)
        with pytest.raises(StoreUnavailableError):
            slot.fresh()
        assert slot.current() is None
        assert slot.get(rebuild=None) is not None  # opens again
        assert backend.events == ["open1", "close open1", "fresh1", "open2"]

    def test_a_closed_slot_opens_nothing_more(self) -> None:
        backend = ScriptedBackend(unbuilt())
        slot = scripted_slot(backend)
        slot.get(rebuild=None)
        slot.close()
        with pytest.raises(RuntimeError, match="closed"):
            slot.get(rebuild=None)
        with pytest.raises(RuntimeError, match="closed"):
            slot.fresh()
        assert backend.events == ["open1", "close open1"]

    def test_an_injected_store_is_never_closed_by_fresh(self) -> None:
        injected = NumpySidecarBackend().open(None, IDENTITY)
        slot = _slot(None, store=injected)
        slot.get(rebuild=None)
        assert slot.fresh() is injected
        injected.count  # noqa: B018 - still open
        injected.close()

    def test_a_schema_name_is_a_location(self) -> None:
        slot = scripted_slot(ScriptedBackend(), location="vault_a")
        assert slot.location == "vault_a"


@pytest.mark.small
class TestDiscardFailedRebuild:
    def test_discard_closes_the_target_and_reopens_the_preserved_store(self) -> None:
        slot = scripted_slot(ScriptedBackend(stored()))
        target = slot.fresh()
        slot.discard_failed_rebuild(target)
        assert slot.current() is None
        with pytest.raises(RuntimeError, match="closed"):
            target.count  # noqa: B018
        assert slot.get(rebuild=None).count == 1

    def test_a_different_installed_store_is_left_open(self) -> None:
        slot = scripted_slot(ScriptedBackend())
        failed = slot.fresh()
        replacement = slot.fresh()
        slot.discard_failed_rebuild(failed)
        assert slot.current() is replacement
        assert replacement.count == 0

    @pytest.mark.parametrize("injected", [False, True])
    def test_discard_leaves_caller_owned_or_unowned_stores_alone(
        self, injected: bool
    ) -> None:
        store = NumpySidecarBackend().open(None, IDENTITY)
        slot = _slot(None, store=store) if injected else _slot(None, owns_files=False)
        target = slot.get(rebuild=None)
        slot.discard_failed_rebuild(target)
        assert slot.current() is target
        assert target.count == 0
        slot.close()
        store.close()


@pytest.mark.medium
class TestTheSlotUnderContention:
    """Threads that meet in the slot, so these are medium."""

    def test_concurrent_first_reads_open_one_provisional_store(self) -> None:
        backend = ScriptedBackend(unbuilt())
        slot = scripted_slot(backend)
        barrier = threading.Barrier(8)
        got: list[Any] = []

        def read() -> None:
            barrier.wait()
            got.append(slot.get(rebuild=None))

        threads = [threading.Thread(target=read) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert backend.events == ["open1"]
        assert len({id(s) for s in got}) == 1

    def test_a_reader_waiting_on_an_open_gets_the_store_it_installed(self) -> None:
        opening, arrived = threading.Event(), threading.Event()

        class SlowlyOpening(ScriptedBackend):
            def open(self, *args: Any, **kwargs: Any) -> Any:
                opening.set()
                assert arrived.wait(5)
                return super().open(*args, **kwargs)

        backend = SlowlyOpening(stored())  # a sized store: installed on open
        slot = scripted_slot(backend)
        lock = slot._lock

        class Announcing:
            """The slot's lock; it says when a second thread comes for it."""

            def __enter__(self) -> None:
                if opening.is_set():
                    arrived.set()
                lock.acquire()

            def __exit__(self, *_exc: object) -> None:
                lock.release()

        slot._lock = Announcing()  # type: ignore[assignment]
        got: list[Any] = []

        def read() -> None:
            got.append(slot.get(rebuild=None))

        first, second = threading.Thread(target=read), threading.Thread(target=read)
        first.start()
        assert opening.wait(5)
        second.start()
        first.join(5)
        second.join(5)
        assert backend.events == ["open1"]
        assert len(got) == 2
        assert got[0] is got[1] is slot.current()

    def test_concurrent_recoveries_move_the_store_aside_once(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "vec.v2.json").write_text("{not json")
        (tmp_path / "vec.v2.m1.npy").write_bytes(b"x")
        slot = _slot(tmp_path / "vec")
        barrier = threading.Barrier(4)
        errors: list[BaseException] = []

        def recover() -> None:
            barrier.wait()
            try:
                slot.get(rebuild=slot.fresh)
            except BaseException as exc:  # collected for the assert below
                errors.append(exc)

        threads = [threading.Thread(target=recover) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []
        assert len(list(tmp_path.glob("vec.v2.json.corrupt-*"))) == 1
        assert not (tmp_path / "vec.v2.json").exists()  # nothing put back


def _backend(name: str) -> VectorBackend:
    if name == "numpy":
        return NumpySidecarBackend()
    return SqliteVectorBackend(search=name.removeprefix("sqlite-"))


@pytest.mark.medium
class TestOnTheRealStores:
    """What the slot's order of closing and opening leaves in the files."""

    def test_describe_raises_when_a_streamed_store_cannot_be_read(
        self, tmp_path: Path
    ) -> None:
        slot = VectorStoreSlot(
            backend=SqliteVectorBackend(search="streamed"),
            location=tmp_path / "vec",
            provider=PROVIDER,
            text_format="v1",
        )
        store = slot.writable(rebuild=None)
        store.replace_document(doc("a.md", [[1, 0, 0]]), expected_token=ANY_TOKEN)

        class _Refusing:
            def execute(self, *_args: object) -> None:
                raise sqlite3.OperationalError("disk I/O error")

        real = store._registry.conn
        store._registry.conn = _Refusing  # type: ignore[method-assign]
        with pytest.raises(StoreUnavailableError):
            slot.describe()  # the generation is a database read when streamed
        store._registry.conn = real  # type: ignore[method-assign]
        slot.close()

    def test_a_rebuild_that_persists_nothing_keeps_the_previous_rows(
        self, tmp_path: Path
    ) -> None:
        seeded = _slot(tmp_path / "vec")
        seeded.writable(rebuild=None).replace_document(
            doc("old.md", [[1, 0, 0]]), expected_token=ANY_TOKEN
        )
        seeded.close()
        slot = _slot(tmp_path / "vec")
        slot.writable(rebuild=None).replace_document(
            doc("pending.md", [[0, 1, 0]]), expected_token=ANY_TOKEN
        )
        slot.fresh()  # the rebuild then writes nothing
        slot.close()
        reopened = NumpySidecarBackend().open(tmp_path / "vec", IDENTITY)
        assert set(reopened.tokens()) == {"old.md", "pending.md"}  # flushed, not lost
        reopened.close()


@pytest.mark.medium
class TestASupersededStore:
    """A store ``fresh()`` replaces is closed, so it writes nothing more (#1802)."""

    @pytest.mark.parametrize("backend", ["numpy", "sqlite-resident", "sqlite-streamed"])
    def test_a_write_through_the_old_reference_is_refused(
        self, tmp_path: Path, backend: str
    ) -> None:
        slot = VectorStoreSlot(
            backend=_backend(backend),
            location=tmp_path / "vec",
            provider=PROVIDER,
            text_format="v1",
        )
        old = slot.writable(rebuild=None)
        # A write first, so a SQLite store holds open connections when
        # replaced and a numpy store has rows its close still writes.
        old.replace_document(doc("early.md", [[0, 1, 0]]), expected_token=None)
        rebuilt = slot.fresh()
        # Published before the refused write: a publish afterwards would
        # overwrite a late row that had reached the file, hiding it.
        rebuilt.publish_generation(IDENTITY, [doc("new.md", [[0, 0, 1]])])
        late = doc("late.md", [[1, 0, 0]])
        with pytest.raises(RuntimeError, match="closed"):
            old.replace_document(late, expected_token=None)
        slot.close()
        # The file holds only the rebuild. For numpy this cannot see a late
        # write either way (an old store that wrote would never persist it);
        # the raise above is what pins it there.
        reopened = _backend(backend).open(tmp_path / "vec", IDENTITY)
        try:
            assert set(reopened.tokens()) == {"new.md"}
        finally:
            reopened.close()
