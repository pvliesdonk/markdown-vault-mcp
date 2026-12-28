"""Tests for :class:`IndexWriter` and the runners of its jobs."""

from __future__ import annotations

import logging
import threading
from functools import partial
from typing import TYPE_CHECKING, Any
from unittest.mock import create_autospec

import pytest

from markdown_vault_mcp.exceptions import InvalidRequestError, StoreBusyError
from markdown_vault_mcp.indexing import (
    BuildEmbeddings,
    BuildIndex,
    FlushDirtyEmbeddings,
    IndexWriter,
    ProcessDirtyPaths,
    ReindexAll,
    WriterContext,
    run_build_embeddings,
    run_build_index,
    run_flush_dirty_embeddings,
    run_process_dirty_paths,
    run_reindex_all,
)
from markdown_vault_mcp.managers.index import IndexManager

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Future


def _return_job(job: object, _ctx: object) -> object:
    return job


@pytest.mark.small
class TestDirtySets:
    def test_marked_paths_add_up_until_drained(self) -> None:
        writer = IndexWriter(runners={}, ctx=None)
        writer.mark_dirty(["a.md", "b.md"])
        writer.mark_dirty(["b.md", "c.md"])
        assert writer.snapshot_dirty_paths() == {"a.md", "b.md", "c.md"}
        assert writer.drain_dirty_paths() == {"a.md", "b.md", "c.md"}
        assert writer.snapshot_dirty_paths() == set()

    def test_marked_embeddings_add_up_until_drained(self) -> None:
        writer = IndexWriter(runners={}, ctx=None)
        writer.mark_embedding_dirty(["a.md"])
        writer.mark_embedding_dirty(["b.md", "a.md"])
        assert writer.snapshot_dirty_embeddings() == {"a.md", "b.md"}
        assert writer.drain_dirty_embeddings() == ({"a.md", "b.md"}, set())
        assert writer.snapshot_dirty_embeddings() == set()

    def test_retries_are_drained_apart_and_are_no_pending_work(self) -> None:
        writer = IndexWriter(runners={}, ctx=None)
        writer.mark_embedding_dirty(["a.md"])
        writer.mark_embedding_retry(["r.md"])
        assert writer.get_status()["dirty_embeddings"] == 1
        assert writer.drain_dirty_embeddings() == ({"a.md"}, {"r.md"})
        assert writer.drain_dirty_embeddings() == (set(), set())

    def test_the_status_counts_them(self) -> None:
        writer = IndexWriter(runners={}, ctx=None)
        idle = {
            "queue_depth": 0,
            "in_flight": None,
            "dirty_paths": 0,
            "dirty_embeddings": 0,
            "write_generation": 0,
        }
        assert writer.get_status() == idle
        writer.mark_dirty(["a.md", "b.md", "c.md"])
        writer.mark_embedding_dirty(["a.md"])
        assert writer.get_status() == {**idle, "dirty_paths": 3, "dirty_embeddings": 1}


@pytest.fixture
def manager() -> Any:
    """An index manager with nothing to retry."""
    double = create_autospec(IndexManager, instance=True)
    double.take_embedding_retries.return_value = set()
    double.take_embedding_conflicts.return_value = set()
    return double


@pytest.fixture
def ctx(manager: Any) -> WriterContext:
    """What a runner gets; its writer never starts, so what it is sent stays queued."""
    context = WriterContext(index_manager=manager)
    context.writer = IndexWriter(runners={}, ctx=context)
    return context


def _refresh(*paths: str, error: Exception | None = None) -> Callable[..., None]:
    """A ``process_dirty_paths`` that refreshes *paths*, then raises *error*."""

    def process(_paths: set[str], *, on_refreshed: Callable[[str], None]) -> None:
        for path in paths:
            on_refreshed(path)
        if error is not None:
            raise error

    return process


@pytest.mark.small
class TestRunners:
    @pytest.mark.parametrize("force", [False, True])
    def test_a_build_passes_force_on(
        self, manager: Any, ctx: WriterContext, force: bool
    ) -> None:
        stats = run_build_index(BuildIndex(force=force), ctx)
        assert stats is manager.build_index.return_value
        manager.build_index.assert_called_once_with(force=force)

    def test_a_reindex_returns_its_result(
        self, manager: Any, ctx: WriterContext
    ) -> None:
        assert run_reindex_all(ReindexAll(), ctx) is manager.reindex.return_value

    @pytest.mark.parametrize("force", [False, True])
    def test_a_vector_build_passes_force_on(
        self, manager: Any, ctx: WriterContext, force: bool
    ) -> None:
        manager.build_embeddings.return_value = 42
        assert run_build_embeddings(BuildEmbeddings(force=force), ctx) == 42
        manager.build_embeddings.assert_called_once_with(force=force)

    def test_an_after_fault_job_rebuilds_through_the_fault_path(
        self, manager: Any, ctx: WriterContext
    ) -> None:
        # That path tells a corrupt store from one of another model (#1505).
        manager.rebuild_embeddings_after_fault.return_value = 7
        assert run_build_embeddings(BuildEmbeddings(after_fault=True), ctx) == 7
        manager.build_embeddings.assert_not_called()

    def test_refreshed_paths_are_queued_for_embedding(
        self, manager: Any, ctx: WriterContext
    ) -> None:
        assert ctx.writer is not None
        manager.process_dirty_paths.side_effect = _refresh("a.md", "b.md")
        ctx.writer.mark_dirty(["a.md", "b.md"])
        run_process_dirty_paths(ProcessDirtyPaths(), ctx)
        assert manager.process_dirty_paths.call_args.args == ({"a.md", "b.md"},)
        assert ctx.writer.snapshot_dirty_paths() == set()
        assert ctx.writer.snapshot_dirty_embeddings() == {"a.md", "b.md"}
        assert ctx.writer.get_status()["queue_depth"] == 1

    def test_without_dirty_paths_no_flush_is_queued(self, ctx: WriterContext) -> None:
        assert ctx.writer is not None
        run_process_dirty_paths(ProcessDirtyPaths(), ctx)
        assert ctx.writer.get_status()["queue_depth"] == 0

    def test_a_failed_refresh_keeps_every_path_and_embeds_the_refreshed(
        self, manager: Any, ctx: WriterContext
    ) -> None:
        assert ctx.writer is not None
        manager.process_dirty_paths.side_effect = _refresh(
            "a.md", error=RuntimeError("boom")
        )
        ctx.writer.mark_dirty(["a.md", "b.md"])
        with pytest.raises(RuntimeError, match="boom"):
            run_process_dirty_paths(ProcessDirtyPaths(), ctx)
        assert ctx.writer.snapshot_dirty_paths() == {"a.md", "b.md"}
        assert ctx.writer.snapshot_dirty_embeddings() == {"a.md"}
        assert ctx.writer.get_status()["queue_depth"] == 1

    def test_a_flush_embeds_the_dirty_paths_and_the_retries(
        self, manager: Any, ctx: WriterContext
    ) -> None:
        assert ctx.writer is not None
        ctx.writer.mark_embedding_dirty(["a.md"])
        ctx.writer.mark_embedding_retry(["r.md"])
        run_flush_dirty_embeddings(FlushDirtyEmbeddings(), ctx)
        manager.flush_dirty_embeddings.assert_called_once_with(
            {"a.md", "r.md"}, retrying={"r.md"}
        )
        assert ctx.writer.drain_dirty_embeddings() == (set(), set())

    def test_a_failed_flush_keeps_every_path(
        self, manager: Any, ctx: WriterContext
    ) -> None:
        assert ctx.writer is not None
        manager.flush_dirty_embeddings.side_effect = RuntimeError("boom")
        ctx.writer.mark_embedding_dirty(["a.md"])
        ctx.writer.mark_embedding_retry(["r.md"])
        with pytest.raises(RuntimeError, match="boom"):
            run_flush_dirty_embeddings(FlushDirtyEmbeddings(), ctx)
        assert ctx.writer.snapshot_dirty_embeddings() == {"a.md", "r.md"}

    @pytest.mark.parametrize("fails", [False, True])
    @pytest.mark.parametrize(
        ("run", "method"),
        [
            (partial(run_reindex_all, ReindexAll()), "reindex"),
            (partial(run_build_embeddings, BuildEmbeddings()), "build_embeddings"),
            (
                partial(run_flush_dirty_embeddings, FlushDirtyEmbeddings()),
                "flush_dirty_embeddings",
            ),
        ],
        ids=["reindex", "build", "flush"],
    )
    def test_what_a_vector_write_left_behind_is_sent_back(
        self, ctx: WriterContext, run: Callable[..., Any], method: str, fails: bool
    ) -> None:
        # Each runner has its own ``finally``, so each is run with and without
        # an error (#1768).
        assert ctx.writer is not None
        manager: Any = ctx.index_manager
        manager.take_embedding_retries.return_value = {"retry.md"}
        manager.take_embedding_conflicts.return_value = {"conflict.md"}
        if fails:
            getattr(manager, method).side_effect = RuntimeError("boom")
            with pytest.raises(RuntimeError, match="boom"):
                run(ctx)
        else:
            run(ctx)
        assert ctx.writer.get_status()["queue_depth"] == 1
        assert ctx.writer.drain_dirty_embeddings() == ({"conflict.md"}, {"retry.md"})

    def test_a_retry_alone_queues_no_flush(
        self, manager: Any, ctx: WriterContext
    ) -> None:
        # A provider that is down would otherwise keep the writer spinning.
        assert ctx.writer is not None
        manager.take_embedding_retries.return_value = {"retry.md"}
        run_flush_dirty_embeddings(FlushDirtyEmbeddings(), ctx)
        assert ctx.writer.get_status()["queue_depth"] == 0

    @pytest.mark.parametrize(
        ("run", "job"),
        [
            (run_process_dirty_paths, ProcessDirtyPaths()),
            (run_flush_dirty_embeddings, FlushDirtyEmbeddings()),
        ],
    )
    def test_a_drain_without_a_writer_is_refused(
        self, manager: Any, run: Callable[..., Any], job: object
    ) -> None:
        with pytest.raises(RuntimeError, match="must be set"):
            run(job, WriterContext(index_manager=manager))


@pytest.mark.small
def test_closing_a_writer_that_never_started_reports_it_stopped() -> None:
    assert IndexWriter(runners={}, ctx=None).close(timeout=5) is True


class _StopWorker(BaseException):
    """A BaseException that ends the writer thread, as KeyboardInterrupt would."""


@pytest.mark.medium
class TestWorker:
    def test_jobs_run_in_order_past_a_failure(self) -> None:
        def run(job: Any, _ctx: object) -> str:
            ran.append(job.kind)
            if job.kind == "reindex_all":
                raise ValueError("boom")
            return f"did {job.kind}"

        ran: list[str] = []
        jobs = [BuildIndex(), ReindexAll(), BuildEmbeddings()]
        writer = IndexWriter(
            runners=dict.fromkeys([j.kind for j in jobs], run), ctx=None
        )
        futures = [writer.submit(job) for job in jobs]
        writer.start()
        assert futures[0].result(timeout=5) == "did build_index"
        with pytest.raises(ValueError, match="boom"):
            futures[1].result(timeout=5)
        assert futures[2].result(timeout=5) == "did build_embeddings"
        assert ran == ["build_index", "reindex_all", "build_embeddings"]
        # A result wakes its waiter before the worker counts the job; close joins.
        assert writer.close(timeout=5) is True
        assert writer.get_status()["write_generation"] == 3

    def test_close_waits_for_queued_jobs_and_what_they_submit(self) -> None:
        entered, release = threading.Event(), threading.Event()
        ran: list[str] = []

        def held(job: Any, _ctx: object) -> None:
            entered.set()
            assert release.wait(5)
            ran.append(job.kind)

        def submitting(job: Any, _ctx: object) -> None:
            ran.append(job.kind)
            writer.submit(FlushDirtyEmbeddings())

        writer = IndexWriter(
            runners={
                "build_index": held,
                "process_dirty_paths": submitting,
                "flush_dirty_embeddings": lambda job, _ctx: ran.append(job.kind),
            },
            ctx=None,
        )
        writer.start()
        try:
            writer.submit(BuildIndex())
            writer.submit(ProcessDirtyPaths())
            assert entered.wait(5)
            assert writer.get_status()["in_flight"] == "build_index"
            assert writer.close(timeout=0) is False
            with pytest.raises(RuntimeError, match="closed"):
                writer.submit(ReindexAll())
        finally:
            release.set()
        assert writer.close(timeout=5) is True
        assert ran == ["build_index", "process_dirty_paths", "flush_dirty_embeddings"]
        assert writer.get_status()["in_flight"] is None

    def test_a_close_from_the_worker_reports_it_running(self) -> None:
        writer = IndexWriter(
            runners={"build_index": lambda _job, _ctx: writer.close(timeout=5)},
            ctx=None,
        )
        writer.start()
        assert writer.submit(BuildIndex()).result(timeout=5) is False
        assert writer.close(timeout=5) is True

    def test_a_thread_that_did_not_start_can_be_started_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The failed thread must not count as the worker (#528).
        def no_thread(_self: threading.Thread) -> None:
            raise RuntimeError("can't start new thread")

        writer = IndexWriter(runners={"build_index": _return_job}, ctx=None)
        with monkeypatch.context() as patch:
            patch.setattr(threading.Thread, "start", no_thread)
            with pytest.raises(RuntimeError, match="can't start"):
                writer.start()
        writer.start()
        assert writer.submit(BuildIndex()).result(timeout=5) == BuildIndex()
        assert writer.close(timeout=5) is True


class _FailureLog(logging.Handler):
    """Each ``writer_job_`` record, and whether its future was resolved by then."""

    def __init__(self, futures: list[Future[Any]]) -> None:
        super().__init__(level=logging.DEBUG)
        self.futures = futures
        self.seen: list[tuple[str, str, bool, bool]] = []

    def emit(self, record: logging.LogRecord) -> None:
        event = record.getMessage().split(" ")[0]
        if event.startswith("writer_job_"):
            traceback = record.exc_info is not None
            done = self.futures[0].done()
            self.seen.append((event, record.levelname, traceback, done))


@pytest.mark.medium
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
@pytest.mark.parametrize(
    ("error", "event", "level", "traceback"),
    [
        # The caller reports what the vault cannot serve (#1733).
        (InvalidRequestError("no"), "writer_job_refused", "DEBUG", False),
        # It heals itself once the other process exits (#1505).
        (
            StoreBusyError("busy", backend="numpy", location="/v/emb"),
            "writer_job_unavailable",
            "WARNING",
            False,
        ),
        (OSError("fault"), "writer_job_failed", "ERROR", True),
        (_StopWorker(), "writer_job_basexception", "ERROR", True),
    ],
    ids=["refused", "unavailable", "fault", "base-exception"],
)
def test_a_failed_job_is_logged_before_its_future_resolves(
    error: BaseException, event: str, level: str, traceback: bool
) -> None:
    # A waiter that sees the failure and then stops capturing logs must not
    # miss the worker's record of it (#2823).
    def failing(_job: object, _ctx: object) -> None:
        raise error

    writer = IndexWriter(runners={"build_index": failing}, ctx=None)
    futures = [writer.submit(BuildIndex())]
    log = _FailureLog(futures)
    writer_logger = logging.getLogger("markdown_vault_mcp.indexing.index_writer")
    previous_level = writer_logger.level
    writer_logger.addHandler(log)
    writer_logger.setLevel(logging.DEBUG)
    try:
        writer.start()
        with pytest.raises(type(error)):
            futures[0].result(timeout=5)
        assert log.seen == [(event, level, traceback, False)]
    finally:
        writer.close(timeout=5)
        writer_logger.removeHandler(log)
        writer_logger.setLevel(previous_level)
