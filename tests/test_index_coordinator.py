"""What :class:`IndexWriteCoordinator` adds to the units it drives.

The build outcomes, the readiness state, the offline changes and the writer
have tests of their own. The coordinator starts a writer thread, so its tests
are medium; most give it an index in memory and an index manager that is a
double.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from typing import TYPE_CHECKING, Any
from unittest.mock import DEFAULT, create_autospec

import pytest

from markdown_vault_core._clock import SystemClock
from markdown_vault_core.exceptions import IndexUnavailableError, StoreBusyError
from markdown_vault_core.indexing import FlushDirtyEmbeddings, IndexWriteCoordinator
from markdown_vault_core.managers.index import IndexManager
from markdown_vault_core.types import IndexStats
from markdown_vault_core.vault import Vault, VaultSettings
from tests.fixtures.clock import FakeClock
from tests.fixtures.coordinator import make_coordinator
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.link_index import link_index
from tests.fixtures.signals import Signal

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from markdown_vault_core.fts_index import FTSIndex
    from markdown_vault_core.indexing.index_writer import IndexWriter

pytestmark = pytest.mark.medium

SETTINGS: dict[str, Any] = {
    "embed_model_name": "model-a",
    "max_chunk_chars_override": 100,
    "title_field": "name",
    "searchable_fields": "summary",
    "indexed_frontmatter_fields": "tags",
    "attachment_extensions": '["png"]',
}


@pytest.fixture
def fts() -> Iterator[FTSIndex]:
    """The index of one note that a complete build with :data:`SETTINGS` left."""
    index = link_index({"a.md": "# A\n\nbody\n"})
    stored = dict(SETTINGS)
    index.set_chunking_meta(model=stored.pop("embed_model_name"), **stored)
    index.set_build_completed()
    yield index
    index.close()


@pytest.fixture
def manager() -> Any:
    double = create_autospec(IndexManager, instance=True)
    double.build_index.return_value = IndexStats(
        documents_indexed=1, chunks_indexed=1, skipped=0
    )
    double.take_embedding_retries.return_value = set()
    double.take_embedding_conflicts.return_value = set()
    return double


def _coordinator(
    fts: FTSIndex, manager: Any, *, index_path: Any = None, **changed: Any
) -> IndexWriteCoordinator:
    return IndexWriteCoordinator(
        fts=fts,
        index_mgr=manager,
        index_path=index_path,
        file_write_lock=threading.RLock(),
        **{**SETTINGS, **changed},
    )


@pytest.fixture
def coord(fts: FTSIndex, manager: Any) -> Iterator[IndexWriteCoordinator]:
    """A coordinator that finds the index of :func:`fts` and has not built."""
    coordinator = _coordinator(fts, manager)
    yield coordinator
    coordinator.close(timeout=5)


class TestWarmStart:
    def test_an_index_built_with_the_same_settings_is_reused(
        self, coord: IndexWriteCoordinator, manager: Any
    ) -> None:
        stats = coord.build_index()
        assert (stats.documents_indexed, stats.chunks_indexed) == (1, 0)
        manager.build_index.assert_not_called()
        assert coord.is_queryable()

    # The index holds what these settings derived from each note, and an
    # unchanged note is not parsed again (#649, #927, #1333).
    @pytest.mark.parametrize(
        ("setting", "value"),
        [
            ("embed_model_name", "model-b"),
            ("max_chunk_chars_override", None),
            ("title_field", "title"),
            ("searchable_fields", ""),
            ("indexed_frontmatter_fields", "tags,type"),
            ("attachment_extensions", "[]"),
        ],
    )
    def test_a_changed_setting_rebuilds_and_the_log_names_it(
        self,
        fts: FTSIndex,
        manager: Any,
        caplog: pytest.LogCaptureFixture,
        setting: str,
        value: str | None,
    ) -> None:
        coordinator = _coordinator(fts, manager, **{setting: value})
        try:
            with caplog.at_level(logging.INFO, logger="markdown_vault_core.indexing"):
                assert coordinator.build_index().chunks_indexed == 1
        finally:
            coordinator.close(timeout=5)
        assert (
            f"index_provenance_changed key={setting} stored={SETTINGS[setting]} "
            f"current={value} action=rebuild" in caplog.text
        )

    @pytest.mark.parametrize("lacks", ["completed build", "documents"])
    def test_an_index_that_holds_nothing_to_reuse_is_rebuilt(
        self, coord: IndexWriteCoordinator, fts: FTSIndex, manager: Any, lacks: str
    ) -> None:
        if lacks == "documents":
            fts.delete_by_path("a.md")
        else:
            fts.clear_build_completed()
        coord.build_index()
        manager.build_index.assert_called_once_with(force=False)

    def test_an_index_from_before_the_settings_were_recorded_is_reused(
        self, tmp_path: Path
    ) -> None:
        # Under the defaults, or every upgrade would scan the whole vault.
        first = make_coordinator(tmp_path)
        first.build_index()
        first.close(timeout=5)
        first._fts.close()
        with closing(sqlite3.connect(tmp_path / "index.db")) as old, old:
            old.execute(
                "DELETE FROM meta WHERE key IN ('title_field', 'searchable_fields', "
                "'indexed_frontmatter_fields', 'attachment_extensions')"
            )
        restarted = make_coordinator(tmp_path)
        try:
            assert restarted.build_index().chunks_indexed == 0
        finally:
            restarted.close(timeout=5)
            restarted._fts.close()

    @pytest.mark.parametrize(
        "dropped",
        [
            None,
            "embedding_provider",
            "max_chunk_chars_override",
            "title_field",
            "searchable_frontmatter_fields",
            "indexed_frontmatter_fields",
            "attachment_extensions",
        ],
    )
    def test_a_vault_rebuilds_only_for_another_setting(
        self, tmp_path: Path, dropped: str | None
    ) -> None:
        # A setting that Vault does not hand to the build and to the check
        # alike either rebuilds on every start or never when it changes.
        source = tmp_path / "vault"
        source.mkdir()
        (source / "a.md").write_text("# A\n\nbody\n", encoding="utf-8")
        configured: dict[str, Any] = {
            "embedding_provider": MockEmbeddingProvider(),
            "max_chunk_chars_override": 500,
            "title_field": "name",
            "searchable_frontmatter_fields": ["summary"],
            "indexed_frontmatter_fields": ["cluster"],
            "attachment_extensions": ["png", ".PDF"],
        }

        def start(settings: dict[str, Any]) -> int:
            provider = settings.pop("embedding_provider", None)
            vault = Vault(
                source_dir=source,
                settings=VaultSettings(index_path=tmp_path / "fts.db", **settings),
                embedding_provider=provider,
            )
            try:
                return vault.index.build_index().chunks_indexed
            finally:
                vault.close()

        assert start(dict(configured)) == 1
        configured.pop(dropped, None)
        assert start(configured) == (0 if dropped is None else 1)


class TestReadiness:
    def test_an_existing_index_is_adopted_without_a_scan(
        self, fts: FTSIndex, manager: Any
    ) -> None:
        # The settings that built it need not be those of this process.
        coordinator = _coordinator(fts, manager, title_field="title")
        coordinator.use_existing_index()
        assert coordinator.is_queryable()
        coordinator.close(timeout=5)
        manager.build_index.assert_not_called()

    def test_an_existing_index_is_refused_while_the_writer_has_work(
        self, coord: IndexWriteCoordinator
    ) -> None:
        coord.writer.mark_dirty(["a.md"])
        with pytest.raises(IndexUnavailableError) as refused:
            coord.use_existing_index()
        assert refused.value.reason == "busy"

    def test_an_index_without_a_completed_build_is_not_adopted(
        self, coord: IndexWriteCoordinator, fts: FTSIndex
    ) -> None:
        fts.clear_build_completed()
        with pytest.raises(IndexUnavailableError) as refused:
            coord.use_existing_index()
        assert refused.value.reason == "never_built"

    @pytest.mark.parametrize("method", ["reindex", "build_embeddings"])
    def test_an_update_before_any_build_is_refused(
        self, coord: IndexWriteCoordinator, manager: Any, method: str
    ) -> None:
        with pytest.raises(IndexUnavailableError) as refused:
            getattr(coord, method)()
        assert refused.value.reason == "never_built"
        coord.close(timeout=5)
        getattr(manager, method).assert_not_called()

    def test_vectors_are_rebuilt_after_a_fault_without_a_build(
        self, coord: IndexWriteCoordinator, manager: Any
    ) -> None:
        # A search asks for it, and it read the index already.
        coord.rebuild_embeddings()
        manager.rebuild_embeddings_after_fault.assert_called_once_with()

    def test_waiting_ends_with_the_build(
        self, coord: IndexWriteCoordinator, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        queued: Future[Any] = Future()
        monkeypatch.setattr(coord.writer, "submit", lambda _job: queued)
        coord.build_index_async(force=True)
        with pytest.raises(IndexUnavailableError) as refused:
            coord.wait_until_queryable(timeout=0)
        assert refused.value.reason == "timeout"
        queued.set_exception(RuntimeError("scan exploded"))
        with pytest.raises(IndexUnavailableError, match="scan exploded") as refused:
            coord.wait_until_queryable(timeout=0)
        assert refused.value.reason == "build_failed"

    def test_a_reader_waits_until_the_build_ends(
        self, coord: IndexWriteCoordinator, manager: Any
    ) -> None:
        waiting, release = threading.Event(), threading.Event()
        built = manager.build_index.return_value

        def held(**_: object) -> IndexStats:
            assert release.wait(10)
            return built

        def read() -> None:
            waiting.set()
            coord.wait_until_queryable(timeout=10)

        manager.build_index.side_effect = held
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                coord.build_index_async(force=True)
                reader = pool.submit(read)
                assert waiting.wait(10)
                assert not reader.done()
            finally:
                release.set()
            reader.result(timeout=10)
        assert coord.is_queryable()

    @pytest.mark.parametrize(
        ("index_path", "completed", "expected"),
        [
            (None, False, False),
            (":memory:", False, False),
            ("index.db", False, True),
            ("index.db", True, False),
        ],
    )
    def test_only_a_cold_index_file_asks_for_a_background_build(
        self,
        fts: FTSIndex,
        manager: Any,
        index_path: str | None,
        completed: bool,
        expected: bool,
    ) -> None:
        if not completed:
            fts.clear_build_completed()
        coordinator = _coordinator(fts, manager, index_path=index_path)
        try:
            assert coordinator.should_use_background_build() is expected
        finally:
            coordinator.close(timeout=5)


class TestRefreshBeforeAMutation:
    """What a change that reads the index waits for (#1464).

    None of these coordinators has built, and none of them needs a build.
    """

    def test_it_waits_for_the_writes_before_it(
        self, coord: IndexWriteCoordinator, manager: Any
    ) -> None:
        started, release = threading.Event(), threading.Event()
        refreshed: list[set[str]] = []

        def held(paths: set[str], **_: object) -> None:
            started.set()
            assert release.wait(10)
            refreshed.append(paths)

        manager.process_dirty_paths.side_effect = held
        try:
            coord.mark_paths_dirty(["a.md"])
            assert started.wait(10)
            coord.writer.mark_dirty(["b.md"])
            with pytest.raises(TimeoutError, match="mutation was not started"):
                coord.prepare_index_read(timeout=0)
        finally:
            release.set()
        # The refresh that nobody waits for any more does not run.
        coord.writer.submit(FlushDirtyEmbeddings()).result(timeout=10)
        assert refreshed == [{"a.md"}]
        coord.prepare_index_read()
        assert refreshed == [{"a.md"}, {"b.md"}]

    def test_a_failed_refresh_reaches_the_caller_and_is_retried(
        self, coord: IndexWriteCoordinator, manager: Any
    ) -> None:
        manager.process_dirty_paths.side_effect = [OSError("unreadable"), None]
        coord.writer.mark_dirty(["a.md"])
        with pytest.raises(OSError, match="unreadable"):
            coord.prepare_index_read()
        coord.prepare_index_read()
        assert [call.args for call in manager.process_dirty_paths.call_args_list] == [
            ({"a.md"},),
            ({"a.md"},),
        ]
        assert coord.writer.snapshot_dirty_paths() == set()

    def test_it_does_not_wait_for_the_embeddings(
        self, coord: IndexWriteCoordinator, manager: Any
    ) -> None:
        release = threading.Event()

        def refresh(paths: set[str], *, on_refreshed: Callable[[str], None]) -> None:
            for path in paths:
                on_refreshed(path)

        def held(*_: object, **__: object) -> None:
            assert release.wait(10)

        manager.process_dirty_paths.side_effect = refresh
        manager.flush_dirty_embeddings.side_effect = held
        coord.writer.mark_dirty(["a.md"])
        try:
            coord.prepare_index_read(timeout=5)
            assert not coord.is_drained()
        finally:
            release.set()

    @pytest.mark.parametrize(
        ("held", "readings"),
        [("build_index", [0.0, 60.0]), ("process_dirty_paths", [0.0, 0.0, 60.0])],
        ids=["build", "refresh"],
    )
    def test_the_build_and_the_refresh_share_one_budget(
        self, fts: FTSIndex, manager: Any, held: str, readings: list[float]
    ) -> None:
        """The clock is read at the start, before the build and before the refresh."""
        release = threading.Event()

        def slow(*_: object, **__: object) -> object:
            # Ends within a budget of its own, so only a shared one runs out.
            release.wait(5)
            return DEFAULT

        getattr(manager, held).side_effect = slow
        fts.clear_build_completed()
        clock = create_autospec(SystemClock, instance=True)
        clock.monotonic.side_effect = readings
        coordinator = _coordinator(fts, manager, clock=clock)
        try:
            coordinator.build_index_async()
            coordinator.writer.mark_dirty(["a.md"])
            with pytest.raises(TimeoutError, match="mutation was not started"):
                coordinator.prepare_index_read(timeout=60)
        finally:
            release.set()
            coordinator.close(timeout=5)
        assert clock.monotonic.call_count == len(readings)


@pytest.mark.parametrize(
    ("work", "drained"),
    [
        ({}, True),
        ({"queue_depth": 1}, False),
        ({"in_flight": "build_index"}, False),
        ({"dirty_paths": 1}, False),
        ({"dirty_embeddings": 1}, False),
    ],
    ids=["none", "queued", "running", "unread notes", "unembedded notes"],
)
def test_any_work_that_is_left_keeps_the_writer_from_being_drained(
    coord: IndexWriteCoordinator,
    monkeypatch: pytest.MonkeyPatch,
    work: dict[str, Any],
    drained: bool,
) -> None:
    status = {**coord.writer.get_status(), **work, "write_generation": 7}
    monkeypatch.setattr(coord.writer, "get_status", lambda: status)
    assert coord.is_drained() is drained
    assert coord.write_generation() == 7


class _DrainsAtThirdSleep(FakeClock):
    """The writer's last work ends during the third wait."""

    writer: IndexWriter

    def sleep(self, seconds: float) -> None:
        super().sleep(seconds)
        if len(self.sleeps) == 3:
            self.writer.drain_dirty_paths()


class TestWaitForDrain:
    def test_a_drained_writer_is_not_waited_for(
        self, fts: FTSIndex, manager: Any
    ) -> None:
        clock = FakeClock()
        coordinator = _coordinator(fts, manager, clock=clock)
        try:
            assert coordinator.wait_for_drain(timeout=0)
        finally:
            coordinator.close(timeout=5)
        assert clock.sleeps == []

    @pytest.mark.parametrize("timeout", [None, 1.0])
    def test_it_looks_again_until_the_work_is_done(
        self, fts: FTSIndex, manager: Any, timeout: float | None
    ) -> None:
        clock = _DrainsAtThirdSleep()
        coordinator = _coordinator(fts, manager, clock=clock)
        clock.writer = coordinator.writer
        try:
            coordinator.writer.mark_dirty(["a.md"])
            assert coordinator.wait_for_drain(timeout)
        finally:
            coordinator.close(timeout=5)
        assert clock.sleeps == [0.05] * 3

    def test_it_gives_up_when_the_time_is_over(
        self, fts: FTSIndex, manager: Any
    ) -> None:
        clock = FakeClock()
        coordinator = _coordinator(fts, manager, clock=clock)
        try:
            coordinator.writer.mark_dirty(["a.md"])
            assert not coordinator.wait_for_drain(timeout=1.0)
        finally:
            coordinator.close(timeout=5)
        assert 1.0 <= clock.monotonic() < 1.1


def test_marks_that_arrive_after_the_close_are_kept(
    coord: IndexWriteCoordinator,
) -> None:
    coord.close(timeout=5)
    coord.mark_paths_dirty(["a.md"])
    assert coord.writer.snapshot_dirty_paths() == {"a.md"}


class TestStatus:
    def test_it_joins_the_build_the_index_and_the_writer(
        self, coord: IndexWriteCoordinator
    ) -> None:
        coord.build_index()
        coord.writer.mark_dirty(["b.md"])
        assert coord.get_index_status() == {
            "status": "queryable",
            "offline_changes": "not_reconciled",
            "documents_indexed": 1,
            "documents_indexed_error": None,
            "error": None,
            "last_reindex_error": None,
            "last_build_embeddings_error": None,
            "queue_depth": 0,
            "in_flight": None,
            "dirty_paths": 1,
            "dirty_embeddings": 0,
            "write_generation": 0,
        }

    def test_an_index_that_cannot_be_read_is_told_from_an_empty_one(
        self,
        coord: IndexWriteCoordinator,
        fts: FTSIndex,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        def locked() -> None:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(fts, "list_notes", locked)
        status = coord.get_index_status()
        assert status["documents_indexed"] == 0
        assert status["documents_indexed_error"] == "database is locked"
        assert [(r.levelname, r.message) for r in caplog.records] == [
            ("WARNING", "get_index_status_list_notes_failed")
        ]

    def test_another_error_of_the_index_is_a_bug_and_propagates(
        self,
        coord: IndexWriteCoordinator,
        fts: FTSIndex,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def broken() -> None:
            raise ValueError("unexpected bug")

        monkeypatch.setattr(fts, "list_notes", broken)
        with pytest.raises(ValueError, match="unexpected bug"):
            coord.get_index_status()

    @pytest.mark.parametrize("job", ["reindex", "build_embeddings"])
    def test_an_async_job_reports_its_last_error(
        self,
        coord: IndexWriteCoordinator,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        job: str,
    ) -> None:
        def end(error: BaseException | None, *, cancel: bool = False) -> object:
            """End one more job, and return the error the status then shows."""
            future: Future[Any] = Future()
            with monkeypatch.context() as patch:
                patch.setattr(coord.writer, "submit", lambda _job: future)
                getattr(coord, f"{job}_async")()
            if cancel:
                future.cancel()
            elif error is None:
                future.set_result(None)
            else:
                # An error that left the callback would come out here, and
                # stop the writer before it settles its queue (#584).
                future.set_exception(error)
            return coord.get_index_status()[f"last_{job}_error"]

        assert end(RuntimeError("boom")) == "boom"
        assert end(None) is None
        assert end(None, cancel=True) is None  # a shutdown is no failure
        assert end(Signal("signal")) == "signal"
        assert [r.message for r in caplog.records if r.levelname == "ERROR"] == [
            f"async_{job}_job_failed"
        ] * 2

    def test_a_busy_vector_store_is_left_to_the_log_of_the_writer(
        self,
        coord: IndexWriteCoordinator,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        future: Future[Any] = Future()
        monkeypatch.setattr(coord.writer, "submit", lambda _job: future)
        coord.build_embeddings_async()
        with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.indexing"):
            future.set_exception(StoreBusyError("busy", backend="numpy", location="v"))
        assert coord.get_index_status()["last_build_embeddings_error"] == "busy"
        assert [r.levelname for r in caplog.records] == ["DEBUG"]
