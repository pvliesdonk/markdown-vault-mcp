"""Tests for IndexWriter and Job dataclasses."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from concurrent.futures import Future

from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.indexing import (
    BuildEmbeddings,
    BuildIndex,
    FlushDirtyEmbeddings,
    IndexWriter,
    ProcessDirtyPaths,
    ReindexAll,
)


def test_job_kinds_are_distinct():
    assert BuildIndex.kind == "build_index"
    assert ReindexAll.kind == "reindex_all"
    assert BuildEmbeddings.kind == "build_embeddings"
    assert ProcessDirtyPaths.kind == "process_dirty_paths"
    assert FlushDirtyEmbeddings.kind == "flush_dirty_embeddings"


def test_build_index_carries_force_flag():
    assert BuildIndex(force=False).force is False
    assert BuildIndex(force=True).force is True


def test_build_embeddings_carries_force_flag():
    assert BuildEmbeddings(force=False).force is False
    assert BuildEmbeddings(force=True).force is True


def _identity_runner(job, ctx):  # noqa: ARG001
    return job


def test_submit_returns_future_with_result():
    writer = IndexWriter(runners={"build_index": _identity_runner}, ctx=None)
    writer.start()
    try:
        future = writer.submit(BuildIndex(force=True))
        result = future.result(timeout=5)
        assert isinstance(result, BuildIndex)
        assert result.force is True
    finally:
        writer.close(timeout=5)


def test_jobs_execute_in_fifo_order():
    executed: list[str] = []

    def append_runner(job, ctx):  # noqa: ARG001
        executed.append(job.kind)
        return None

    writer = IndexWriter(
        runners={
            "build_index": append_runner,
            "reindex_all": append_runner,
            "build_embeddings": append_runner,
        },
        ctx=None,
    )
    writer.start()
    try:
        f1 = writer.submit(BuildIndex())
        f2 = writer.submit(ReindexAll())
        f3 = writer.submit(BuildEmbeddings())
        f1.result(timeout=5)
        f2.result(timeout=5)
        f3.result(timeout=5)
    finally:
        writer.close(timeout=5)

    assert executed == ["build_index", "reindex_all", "build_embeddings"]


def test_submit_after_close_raises():
    writer = IndexWriter(runners={"build_index": _identity_runner}, ctx=None)
    writer.start()
    writer.close(timeout=5)

    with pytest.raises(RuntimeError, match="closed"):
        writer.submit(BuildIndex())


def test_start_failure_leaves_thread_unset(monkeypatch):
    """If thread.start() raises, IndexWriter.start() re-raises and leaves
    _thread None so a subsequent start() can retry (#559 / replays #528).

    This test also exercises the lock-protected check-create-assign path
    in :meth:`IndexWriter.start` — the failure path must release
    ``_submit_lock`` cleanly so a retry can re-acquire it.
    """
    import threading as _threading

    real_thread_cls = _threading.Thread
    # Shared across all Thread() constructions so only the first start()
    # call fails; the retry succeeds.
    construction_count = [0]

    def _broken_thread(*args, **kwargs):
        thread = real_thread_cls(*args, **kwargs)
        original_start = thread.start
        my_index = construction_count[0]
        construction_count[0] += 1

        def _maybe_failing_start():
            if my_index == 0:
                raise RuntimeError("can't start new thread")
            return original_start()

        thread.start = _maybe_failing_start
        return thread

    monkeypatch.setattr(
        "markdown_vault_mcp.indexing.index_writer.threading.Thread", _broken_thread
    )

    writer = IndexWriter(runners={}, ctx=None)
    with pytest.raises(RuntimeError, match="can't start"):
        writer.start()
    # Failed thread was NOT latched — retry must be possible.
    assert writer._thread is None
    # Second start succeeds (the second Thread construction's start works).
    writer.start()
    assert writer._thread is not None
    writer.close(timeout=5)


def test_worker_survives_job_exception():
    runs: list[str] = []

    def raising_runner(job, ctx):  # noqa: ARG001
        raise ValueError("boom")

    def recording_runner(job, ctx):  # noqa: ARG001
        runs.append(job.kind)
        return None

    writer = IndexWriter(
        runners={
            "build_index": raising_runner,
            "reindex_all": recording_runner,
        },
        ctx=None,
    )
    writer.start()
    try:
        f1 = writer.submit(BuildIndex())
        f2 = writer.submit(ReindexAll())

        with pytest.raises(ValueError, match="boom"):
            f1.result(timeout=5)
        f2.result(timeout=5)
        assert runs == ["reindex_all"]
    finally:
        writer.close(timeout=5)


def test_close_drains_pending_jobs():
    """Pending queued jobs run to completion before close() returns (#559)."""
    started = threading.Event()
    can_finish = threading.Event()
    runs: list[str] = []

    def slow_runner(job, ctx):  # noqa: ARG001
        started.set()
        can_finish.wait(timeout=5)
        runs.append("build_index")
        return None

    def fast_runner(job, ctx):  # noqa: ARG001
        runs.append("reindex_all")
        return None

    writer = IndexWriter(
        runners={
            "build_index": slow_runner,
            "reindex_all": fast_runner,
        },
        ctx=None,
    )
    writer.start()
    slow_future = writer.submit(BuildIndex())
    pending_future = writer.submit(ReindexAll())

    started.wait(timeout=5)
    # Slow job is in-flight; pending_future is queued.

    # Calling close() while slow is in-flight enqueues the shutdown
    # sentinel.  The worker drains FIFO: finishes slow, runs pending,
    # then pops the sentinel and exits.  Setting can_finish lets
    # slow_runner return so close() can join.
    close_thread = threading.Thread(target=writer.close, kwargs={"timeout": 5})
    close_thread.start()
    time.sleep(0.05)
    can_finish.set()
    close_thread.join(timeout=5)

    slow_future.result(timeout=5)  # completes normally
    pending_future.result(timeout=5)  # also completes normally
    assert runs == ["build_index", "reindex_all"]


def test_mark_dirty_adds_paths():
    writer = IndexWriter(runners={}, ctx=None)
    writer.mark_dirty(["a.md", "b.md"])
    writer.mark_dirty(["c.md"])
    assert writer.snapshot_dirty_paths() == {"a.md", "b.md", "c.md"}


def test_drain_dirty_paths_clears_and_returns():
    writer = IndexWriter(runners={}, ctx=None)
    writer.mark_dirty(["a.md", "b.md"])
    drained = writer.drain_dirty_paths()
    assert drained == {"a.md", "b.md"}
    assert writer.snapshot_dirty_paths() == set()


def test_mark_embedding_dirty_adds_paths():
    writer = IndexWriter(runners={}, ctx=None)
    writer.mark_embedding_dirty(["a.md"])
    writer.mark_embedding_dirty(["b.md", "a.md"])
    assert writer.snapshot_dirty_embeddings() == {"a.md", "b.md"}


def test_drain_dirty_embeddings_clears_and_returns():
    writer = IndexWriter(runners={}, ctx=None)
    writer.mark_embedding_dirty(["a.md", "b.md"])
    drained = writer.drain_dirty_embeddings()
    assert drained == ({"a.md", "b.md"}, set())
    assert writer.snapshot_dirty_embeddings() == set()


def test_drain_dirty_embeddings_keeps_retries_apart():
    writer = IndexWriter(runners={}, ctx=None)
    writer.mark_embedding_dirty(["a.md"])
    writer.mark_embedding_retry(["r.md"])
    assert writer.drain_dirty_embeddings() == ({"a.md"}, {"r.md"})
    assert writer.drain_dirty_embeddings() == (set(), set())


def test_get_status_empty_writer():
    writer = IndexWriter(runners={}, ctx=None)
    status = writer.get_status()
    assert status == {
        "queue_depth": 0,
        "in_flight": None,
        "dirty_paths": 0,
        "dirty_embeddings": 0,
        "write_generation": 0,
    }


def test_write_generation_advances_per_completed_job():
    def runner(job, ctx):  # noqa: ARG001
        return None

    writer = IndexWriter(runners={"build_index": runner}, ctx=None)
    writer.start()
    try:
        assert writer.get_status()["write_generation"] == 0
        writer.submit(BuildIndex()).result(timeout=5)
        assert writer.get_status()["write_generation"] == 1
        writer.submit(BuildIndex()).result(timeout=5)
        assert writer.get_status()["write_generation"] == 2
    finally:
        writer.close(timeout=5)


def test_write_generation_advances_when_runner_raises():
    def raising_runner(job, ctx):  # noqa: ARG001
        raise RuntimeError("boom")

    writer = IndexWriter(runners={"build_index": raising_runner}, ctx=None)
    writer.start()
    future = writer.submit(BuildIndex())
    with pytest.raises(RuntimeError, match="boom"):
        future.result(timeout=5)
    # close() joins the worker, ensuring the finally block (which
    # increments _write_generation) has completed before we observe it.
    writer.close(timeout=5)
    assert writer.get_status()["write_generation"] == 1


def test_get_status_reports_dirty_counts():
    writer = IndexWriter(runners={}, ctx=None)
    writer.mark_dirty(["a.md", "b.md", "c.md"])
    writer.mark_embedding_dirty(["a.md"])
    status = writer.get_status()
    assert status["dirty_paths"] == 3
    assert status["dirty_embeddings"] == 1


def test_get_status_reports_in_flight():
    started = threading.Event()
    can_finish = threading.Event()

    def slow_runner(job, ctx):  # noqa: ARG001
        started.set()
        can_finish.wait(timeout=5)
        return None

    writer = IndexWriter(
        runners={"build_index": slow_runner},
        ctx=None,
    )
    writer.start()
    try:
        future = writer.submit(BuildIndex())
        started.wait(timeout=5)
        status = writer.get_status()
        assert status["in_flight"] == "build_index"
        can_finish.set()
        future.result(timeout=5)
    finally:
        writer.close(timeout=5)


@dataclass
class _FakeIndexManager:
    build_index_calls: list[bool] = field(default_factory=list)
    reindex_calls: int = 0
    build_embeddings_calls: list[bool] = field(default_factory=list)
    process_paths_calls: list[set[str]] = field(default_factory=list)
    flush_paths_calls: list[set[str]] = field(default_factory=list)

    def build_index(self, *, force: bool):
        self.build_index_calls.append(force)
        return "index_stats"

    def reindex(self):
        self.reindex_calls += 1
        return "reindex_result"

    def build_embeddings(self, *, force: bool):
        self.build_embeddings_calls.append(force)
        return 42

    def rebuild_embeddings_after_fault(self):
        self.build_embeddings_calls.append("after_fault")
        return 7

    def process_dirty_paths(
        self, paths: set[str], *, on_refreshed: Callable[[str], None]
    ) -> None:
        self.process_paths_calls.append(paths)
        for path in paths:
            on_refreshed(path)

    def flush_dirty_embeddings(
        self,
        paths: set[str],
        *,
        retrying: Collection[str] = (),  # noqa: ARG002 - writer contract
    ) -> None:
        self.flush_paths_calls.append(paths)


def _make_real_writer(im: _FakeIndexManager) -> IndexWriter:
    from markdown_vault_mcp.indexing import (
        WriterContext,
        run_build_embeddings,
        run_build_index,
        run_flush_dirty_embeddings,
        run_process_dirty_paths,
        run_reindex_all,
    )

    ctx = WriterContext(index_manager=im)
    writer = IndexWriter(
        runners={
            "build_index": run_build_index,
            "reindex_all": run_reindex_all,
            "build_embeddings": run_build_embeddings,
            "process_dirty_paths": run_process_dirty_paths,
            "flush_dirty_embeddings": run_flush_dirty_embeddings,
        },
        ctx=ctx,
    )
    ctx.writer = writer
    return writer


def test_build_index_job_calls_index_manager():
    im = _FakeIndexManager()
    writer = _make_real_writer(im)
    writer.start()
    try:
        result = writer.submit(BuildIndex(force=True)).result(timeout=5)
        assert result == "index_stats"
        assert im.build_index_calls == [True]
    finally:
        writer.close(timeout=5)


def test_reindex_all_job_calls_index_manager():
    im = _FakeIndexManager()
    writer = _make_real_writer(im)
    writer.start()
    try:
        result = writer.submit(ReindexAll()).result(timeout=5)
        assert result == "reindex_result"
        assert im.reindex_calls == 1
    finally:
        writer.close(timeout=5)


def test_build_embeddings_job_calls_index_manager():
    im = _FakeIndexManager()
    writer = _make_real_writer(im)
    writer.start()
    try:
        result = writer.submit(BuildEmbeddings(force=True)).result(timeout=5)
        assert result == 42
        assert im.build_embeddings_calls == [True]
    finally:
        writer.close(timeout=5)


def test_an_after_fault_job_rebuilds_through_the_fault_path():
    # A search that met a store that would not open rebuilds through the
    # manager, which tells corrupt from another identity (#1505).
    im = _FakeIndexManager()
    writer = _make_real_writer(im)
    writer.start()
    try:
        result = writer.submit(BuildEmbeddings(after_fault=True)).result(timeout=5)
        assert result == 7
        assert im.build_embeddings_calls == ["after_fault"]
    finally:
        writer.close(timeout=5)


def test_process_dirty_paths_drains_and_submits_flush():
    im = _FakeIndexManager()
    writer = _make_real_writer(im)
    writer.mark_dirty(["a.md", "b.md"])
    writer.start()
    try:
        writer.submit(ProcessDirtyPaths()).result(timeout=5)
        # Flush is auto-submitted; wait for queue drain.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and writer.get_status()["queue_depth"] > 0:
            time.sleep(0.01)
        # Give the worker a brief moment to finish processing the
        # auto-submitted FlushDirtyEmbeddings after the queue drains.
        deadline = time.monotonic() + 5
        while (
            time.monotonic() < deadline and writer.get_status()["in_flight"] is not None
        ):
            time.sleep(0.01)
        assert im.process_paths_calls == [{"a.md", "b.md"}]
        # ProcessDirtyPaths now propagates the FTS-dirty snapshot to the
        # writer's vector-dirty set so the auto-submitted
        # FlushDirtyEmbeddings re-embeds the same paths (#559).
        assert im.flush_paths_calls == [{"a.md", "b.md"}]
    finally:
        writer.close(timeout=5)


def test_process_dirty_paths_empty_set_is_noop():
    im = _FakeIndexManager()
    writer = _make_real_writer(im)
    writer.start()
    try:
        writer.submit(ProcessDirtyPaths()).result(timeout=5)
        # Wait for any follow-up work to finish before asserting.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and (
            writer.get_status()["queue_depth"] > 0
            or writer.get_status()["in_flight"] is not None
        ):
            time.sleep(0.01)
        # process_dirty_paths is called with an empty set;
        # FlushDirtyEmbeddings is NOT submitted because
        # run_process_dirty_paths queues only successfully refreshed paths.
        assert im.process_paths_calls == [set()]
        assert im.flush_paths_calls == []
    finally:
        writer.close(timeout=5)


def test_flush_dirty_embeddings_drains():
    im = _FakeIndexManager()
    writer = _make_real_writer(im)
    writer.mark_embedding_dirty(["x.md"])
    writer.start()
    try:
        writer.submit(FlushDirtyEmbeddings()).result(timeout=5)
        assert im.flush_paths_calls == [{"x.md"}]
    finally:
        writer.close(timeout=5)


@dataclass
class _FailingProcessIM:
    """IndexManager whose process_dirty_paths always raises."""

    process_paths_calls: list[set[str]] = field(default_factory=list)
    flush_paths_calls: list[set[str]] = field(default_factory=list)

    def process_dirty_paths(
        self,
        paths: set[str],
        *,
        on_refreshed: Callable[[str], None],  # noqa: ARG002 - fails before progress
    ) -> None:
        self.process_paths_calls.append(paths)
        raise RuntimeError("boom_process")

    def flush_dirty_embeddings(
        self,
        paths: set[str],
        *,
        retrying: Collection[str] = (),  # noqa: ARG002 - writer contract
    ) -> None:
        self.flush_paths_calls.append(paths)


@dataclass
class _FailingFlushIM:
    """IndexManager whose flush_dirty_embeddings always raises."""

    flush_paths_calls: list[set[str]] = field(default_factory=list)

    def flush_dirty_embeddings(
        self,
        paths: set[str],
        *,
        retrying: Collection[str] = (),  # noqa: ARG002 - writer contract
    ) -> None:
        self.flush_paths_calls.append(paths)
        raise RuntimeError("boom_flush")


def test_run_process_dirty_paths_recovers_snapshot_on_failure():
    """If process_dirty_paths raises, the drained snapshot is re-added
    to the dirty set so a future ProcessDirtyPaths job can retry the
    paths (#559 review feedback).
    """
    from markdown_vault_mcp.indexing import (
        WriterContext,
        run_process_dirty_paths,
    )

    im = _FailingProcessIM()
    ctx = WriterContext(index_manager=im)
    writer = IndexWriter(
        runners={"process_dirty_paths": run_process_dirty_paths},
        ctx=ctx,
    )
    ctx.writer = writer
    writer.mark_dirty(["a.md", "b.md"])
    writer.start()
    try:
        fut = writer.submit(ProcessDirtyPaths())
        with pytest.raises(RuntimeError, match="boom_process"):
            fut.result(timeout=5)
        # Snapshot was re-added on failure.
        assert writer.snapshot_dirty_paths() == {"a.md", "b.md"}
        # And the index manager saw the failed call.
        assert im.process_paths_calls == [{"a.md", "b.md"}]
    finally:
        writer.close(timeout=5)


def test_run_flush_dirty_embeddings_recovers_snapshot_on_failure():
    """If flush_dirty_embeddings raises, the drained snapshot is re-added
    to the vector-dirty set so a future FlushDirtyEmbeddings job can
    retry the paths (#559 review feedback).
    """
    from markdown_vault_mcp.indexing import (
        WriterContext,
        run_flush_dirty_embeddings,
    )

    im = _FailingFlushIM()
    ctx = WriterContext(index_manager=im)
    writer = IndexWriter(
        runners={"flush_dirty_embeddings": run_flush_dirty_embeddings},
        ctx=ctx,
    )
    ctx.writer = writer
    writer.mark_embedding_dirty(["x.md", "y.md"])
    writer.start()
    try:
        fut = writer.submit(FlushDirtyEmbeddings())
        with pytest.raises(RuntimeError, match="boom_flush"):
            fut.result(timeout=5)
        # Snapshot was re-added on failure.
        assert writer.snapshot_dirty_embeddings() == {"x.md", "y.md"}
        assert im.flush_paths_calls == [{"x.md", "y.md"}]
    finally:
        writer.close(timeout=5)


def test_a_busy_store_is_a_warning_not_a_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    from markdown_vault_mcp.exceptions import StoreBusyError

    def busy_runner(job, ctx):  # noqa: ARG001
        raise StoreBusyError(
            "Vector store at /v/emb is being written by another process.",
            backend="numpy",
            location="/v/emb",
        )

    writer = IndexWriter(runners={"build_index": busy_runner}, ctx=None)
    writer.start()
    try:
        pending = writer.submit(BuildIndex())
        with (
            caplog.at_level(logging.INFO, logger="markdown_vault_mcp.indexing"),
            pytest.raises(StoreBusyError),
        ):
            pending.result(timeout=5)
    finally:
        writer.close(timeout=5)
    # It heals itself once the other process exits: a WARNING, no traceback (#1505).
    (record,) = [r for r in caplog.records if r.msg.startswith("writer_job_")]
    assert record.msg.startswith("writer_job_unavailable ")
    assert (record.levelname, record.exc_info) == ("WARNING", None)


def test_a_refused_job_is_the_callers_to_report_not_a_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    from markdown_vault_mcp.exceptions import EmbeddingsNotConfiguredError

    def refusing_runner(job, ctx):  # noqa: ARG001
        raise EmbeddingsNotConfiguredError("Embeddings are not enabled.")

    writer = IndexWriter(runners={"build_index": refusing_runner}, ctx=None)
    writer.start()
    with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp.indexing"):
        try:
            pending = writer.submit(BuildIndex())
            with pytest.raises(EmbeddingsNotConfiguredError):
                pending.result(timeout=5)
        finally:
            writer.close(timeout=5)
    # A request the vault cannot serve is the caller's outcome to report
    # (#1733): the writer logs it at DEBUG, without a traceback.
    (record,) = [r for r in caplog.records if r.msg.startswith("writer_job_")]
    assert record.msg.startswith("writer_job_refused ")
    assert (record.levelname, record.exc_info) == ("DEBUG", None)


def test_close_reports_a_never_started_writer_stopped():
    writer = IndexWriter(runners={"build_index": _identity_runner}, ctx=None)
    assert writer.close(timeout=5) is True


def test_close_reports_an_idle_writer_stopped():
    writer = IndexWriter(runners={"build_index": _identity_runner}, ctx=None)
    writer.start()
    assert writer.close(timeout=5) is True


def test_close_reports_a_job_past_the_timeout_running():
    entered = threading.Event()
    release = threading.Event()

    def blocking_runner(job, ctx):  # noqa: ARG001
        entered.set()
        release.wait(timeout=30)

    writer = IndexWriter(runners={"build_index": blocking_runner}, ctx=None)
    writer.start()
    future = writer.submit(BuildIndex())
    assert entered.wait(timeout=5)
    try:
        assert writer.close(timeout=0.1) is False
    finally:
        release.set()
    future.result(timeout=5)
    assert writer.close(timeout=5) is True


def test_close_from_the_worker_reports_it_running():
    def closing_runner(job, ctx):  # noqa: ARG001
        return writer.close(timeout=5)

    writer = IndexWriter(runners={"build_index": closing_runner}, ctx=None)
    writer.start()
    assert writer.submit(BuildIndex()).result(timeout=5) is False
    assert writer.close(timeout=5) is True


class _StopWorker(BaseException):
    """A BaseException that ends the writer thread, as KeyboardInterrupt would."""


class _DoneAtLogProbe(logging.Handler):
    """Record whether a Future was already resolved when an event was logged."""

    def __init__(self, event: str, future_box: list[Future[Any]]) -> None:
        super().__init__(level=logging.DEBUG)
        self.event = event
        self.future_box = future_box
        self.done_when_logged: list[bool] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage().startswith(self.event):
            self.done_when_logged.append(self.future_box[0].done())


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
@pytest.mark.parametrize(
    ("error", "event"),
    [
        (InvalidRequestError("not served"), "writer_job_refused"),
        (_StopWorker(), "writer_job_basexception"),
    ],
    ids=["refused", "base-exception"],
)
def test_a_failed_job_is_logged_before_its_future_resolves(
    error: BaseException, event: str
) -> None:
    # A waiter that sees the failure and then stops capturing logs must not
    # miss the worker's record of it (#2823).
    future_box: list[Future[Any]] = []
    held = threading.Event()

    def failing(_job: object, _ctx: object) -> None:
        assert held.wait(5)
        raise error

    probe = _DoneAtLogProbe(event, future_box)
    writer_logger = logging.getLogger("markdown_vault_mcp.indexing.index_writer")
    previous_level = writer_logger.level
    writer_logger.addHandler(probe)
    writer_logger.setLevel(logging.DEBUG)
    writer = IndexWriter(runners={"build_index": failing}, ctx=None)
    writer.start()
    try:
        future_box.append(writer.submit(BuildIndex()))
        held.set()
        with pytest.raises(type(error)):
            future_box[0].result(timeout=5)
        assert probe.done_when_logged == [False]
    finally:
        held.set()
        writer.close(timeout=5)
        writer_logger.removeHandler(probe)
        writer_logger.setLevel(previous_level)
