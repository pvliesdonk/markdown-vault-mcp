"""What :class:`BuildLifecycle` publishes for each way a build can end.

The writer is a double that holds the job, and a test runs it where the
writer thread would, so every state in between can be read without a thread.
"""

from __future__ import annotations

from concurrent.futures import CancelledError, Future
from contextlib import nullcontext
from typing import Any
from unittest.mock import create_autospec

import pytest

from markdown_vault_mcp.exceptions import IndexUnavailableError
from markdown_vault_mcp.fts_index import FTSIndex
from markdown_vault_mcp.indexing import IndexWriter, WriterContext
from markdown_vault_mcp.indexing.build_lifecycle import BuildLifecycle
from markdown_vault_mcp.indexing.readiness import ReadinessState
from markdown_vault_mcp.managers.index import IndexManager
from markdown_vault_mcp.types import IndexStats
from tests.fixtures.signals import Signal

pytestmark = pytest.mark.small

STATS = IndexStats(documents_indexed=2, chunks_indexed=5, skipped=0)


class Bench:
    """A lifecycle between a store, a manager and a writer that are doubles."""

    def __init__(self) -> None:
        self.fts: Any = create_autospec(FTSIndex, instance=True)
        self.manager: Any = create_autospec(IndexManager, instance=True)
        self.manager.build_index.return_value = STATS
        self.state = ReadinessState()
        self.warm = False
        self.scans: list[Future[IndexStats]] = []
        self.builds = BuildLifecycle(
            self.fts, self.state, lambda: self.warm, on_scan=self.scans.append
        )
        self.queued: Future[Any] = Future()
        self.writer: Any = create_autospec(IndexWriter, instance=True)
        self.writer.submit.return_value = self.queued

    def submit(self, *, force: bool = False) -> Future[IndexStats]:
        return self.builds.submit(self.writer, force=force)

    def run_job(self) -> None:
        """Run the job as the writer does, and settle the future it gave out."""
        job = self.writer.submit.call_args.args[0]
        try:
            result = self.builds.run(job, WriterContext(index_manager=self.manager))
        except BaseException as exc:
            self.queued.set_exception(exc)
        else:
            self.queued.set_result(result)

    def unavailable(self) -> tuple[str, str]:
        """Why queries are refused: the reason and the message."""
        assert self.state.wait(timeout=0), "a waiter would hang"
        with pytest.raises(IndexUnavailableError) as refused:
            self.state.require_built()
        return refused.value.reason, str(refused.value)


@pytest.fixture
def bench() -> Bench:
    return Bench()


def test_a_build_marks_the_index_complete_and_then_publishes(bench: Bench) -> None:
    order: list[str] = []
    bench.fts.clear_build_completed.side_effect = lambda: order.append("clear")
    bench.manager.build_index.side_effect = lambda **_: order.append("scan") or STATS
    bench.fts.set_build_completed.side_effect = lambda **_: order.append("mark")
    build = bench.submit()
    build.add_done_callback(lambda _: order.append(f"built={bench.state.is_built}"))
    bench.run_job()
    assert order == ["clear", "scan", "mark", "built=True"]
    assert build.result(timeout=0) is STATS
    assert bench.scans == [build]


def test_a_queued_build_replaces_an_old_failure_and_holds_waiters(
    bench: Bench,
) -> None:
    # Before the job runs, a reader must not see the old failure (#587).
    bench.state.fail_build(RuntimeError("old failure"))
    bench.submit()
    assert bench.state.status_fields() == {"status": "building", "error": None}
    assert bench.state.wait(timeout=0) is False
    bench.run_job()
    assert bench.state.status_fields() == {"status": "queryable", "error": None}


@pytest.mark.parametrize("error", [RuntimeError("boom"), Signal("boom")])
@pytest.mark.parametrize("step", ["clear", "scan"])
def test_a_scan_that_raises_is_a_failed_build(
    bench: Bench, step: str, error: BaseException
) -> None:
    failing = {
        "clear": bench.fts.clear_build_completed,
        "scan": bench.manager.build_index,
    }[step]
    failing.side_effect = error
    build = bench.submit()
    bench.run_job()
    assert build.exception(timeout=0) is error
    assert bench.queued.exception(timeout=0) is error  # the writer sees it too
    assert bench.state.status_fields() == {"status": "failed", "error": "boom"}
    reason, message = bench.unavailable()
    assert (reason, "boom" in message) == ("build_failed", True)
    bench.fts.set_build_completed.assert_not_called()


def test_a_marker_that_is_not_written_is_a_failed_build(bench: Bench) -> None:
    bench.fts.set_build_completed.side_effect = RuntimeError("no marker")
    build = bench.submit()
    bench.run_job()
    assert str(build.exception(timeout=0)) == "no marker"
    assert bench.unavailable()[0] == "build_failed"


@pytest.mark.parametrize("step", ["scan-cancelled", "marker-interrupted"])
def test_an_interrupted_build_is_no_failure_and_frees_waiters(
    bench: Bench, step: str
) -> None:
    # The scan did not fail, so there is no error to report (#585, #591).
    error: BaseException = Signal("stop")
    if step == "scan-cancelled":
        error = bench.manager.build_index.side_effect = CancelledError()
    else:
        bench.fts.set_build_completed.side_effect = error
    build = bench.submit()
    bench.run_job()
    assert build.exception(timeout=0) is error
    assert bench.state.status_fields() == {"status": "building", "error": None}
    assert bench.unavailable()[0] == "never_built"


@pytest.mark.parametrize("raised", [False, True], ids=["cancelled", "raised"])
def test_a_job_the_writer_drops_cancels_the_build(bench: Bench, raised: bool) -> None:
    # A writer that shuts down cancels what is still queued (#590).
    build = bench.submit()
    if raised:
        bench.queued.set_exception(CancelledError())
    else:
        bench.queued.cancel()
        bench.queued.set_running_or_notify_cancel()
    assert build.cancelled()
    assert bench.state.error is None
    assert bench.unavailable()[0] == "never_built"


@pytest.mark.parametrize("error", [RuntimeError("boom"), Signal("boom")])
def test_a_job_that_never_ran_fails_the_build(
    bench: Bench, error: BaseException
) -> None:
    build = bench.submit()
    seen: list[BaseException | None] = []
    build.add_done_callback(lambda _: seen.append(bench.state.error))
    bench.queued.set_exception(error)
    assert build.exception(timeout=0) is error
    assert seen == [error]  # published before the future


def test_a_build_cancelled_in_the_queue_leaves_the_index_alone(bench: Bench) -> None:
    build = bench.submit()
    assert build.cancel()
    bench.run_job()
    bench.fts.clear_build_completed.assert_not_called()
    bench.manager.build_index.assert_not_called()
    assert bench.unavailable()[0] == "never_built"


def test_a_writer_that_refuses_the_job_fails_the_build(bench: Bench) -> None:
    bench.writer.submit.side_effect = RuntimeError("writer closed")
    with pytest.raises(RuntimeError, match="writer closed"):
        bench.submit()
    assert bench.unavailable()[0] == "build_failed"
    assert bench.scans[0].done()


def test_a_warm_index_is_reused_without_a_job(bench: Bench) -> None:
    bench.warm = True
    bench.fts.count_documents.return_value = 3
    build = bench.submit()
    assert build.result(timeout=0) == IndexStats(
        documents_indexed=3, chunks_indexed=0, skipped=0
    )
    assert bench.state.is_queryable()
    bench.writer.submit.assert_not_called()
    assert bench.scans == []


def test_a_forced_build_scans_a_warm_index(bench: Bench) -> None:
    bench.warm = True
    assert not bench.submit(force=True).done()
    assert bench.writer.submit.call_args.args[0].force is True


@pytest.mark.parametrize("refused", [False, True])
def test_the_legacy_build_is_scheduled_once(bench: Bench, refused: bool) -> None:
    # A caller that starts it again after a refusal does not retry it either.
    if refused:
        bench.writer.submit.side_effect = RuntimeError("writer closed")
    with pytest.raises(RuntimeError) if refused else nullcontext():
        bench.builds.start_once(bench.writer)
    bench.writer.submit.side_effect = None
    bench.builds.start_once(bench.writer)
    assert bench.writer.submit.call_count == 1
    assert bench.state.status_fields()["status"] == (
        "failed" if refused else "building"
    )
