"""``get_index_status`` reports whether offline changes were reconciled (#1542)."""

from __future__ import annotations

import os
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import patch

import pytest

from markdown_vault_core.indexing.offline_changes import OfflineChanges
from markdown_vault_core.types import IndexStats, ReindexResult
from tests.fixtures.coordinator import make_coordinator
from tests.fixtures.index_manager import make_index_manager

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_core.fts_index import FTSIndex
    from markdown_vault_core.indexing import IndexWriteCoordinator


def _stats(**kwargs: bool) -> IndexStats:
    return IndexStats(documents_indexed=1, chunks_indexed=1, skipped=0, **kwargs)


def _reindexed(**kwargs: bool) -> ReindexResult:
    return ReindexResult(added=0, modified=0, deleted=0, unchanged=1, **kwargs)


def _warm_coordinator(tmp_path: Path) -> IndexWriteCoordinator:
    """A coordinator over an index an earlier one built and closed."""
    first = make_coordinator(tmp_path)
    first.build_index()
    _close(first)
    return make_coordinator(tmp_path)


def _close(coord: IndexWriteCoordinator) -> None:
    """Stop the writer, then close the index the coordinator does not own."""
    coord.close(timeout=5)
    cast("FTSIndex", coord._fts).close()


class _LateCallbacks(Future[Any]):
    """A future whose done-callbacks have not run yet.

    CPython wakes the waiters of ``result()`` before it runs the callbacks
    (docs/design/reference/python-futures.md).
    """

    def __init__(self) -> None:
        super().__init__()
        self.late: list[Callable[[Future[Any]], object]] = []

    def add_done_callback(self, fn: Callable[[Future[Any]], object]) -> None:
        self.late.append(fn)


@pytest.mark.small
class TestOfflineChanges:
    def test_nothing_run_is_not_reconciled(self) -> None:
        assert OfflineChanges().state() == "not_reconciled"

    @pytest.mark.parametrize(
        ("result", "state"),
        [
            (_reindexed(), "reconciled"),
            (_stats(), "reconciled"),
            # The index is kept as it was when the folder is empty (#1791).
            (_reindexed(vault_root_empty=True), "not_reconciled"),
            (_reindexed(walk_complete=False), "not_reconciled"),
            (_stats(walk_complete=False), "not_reconciled"),
            (3, "not_reconciled"),
        ],
        ids=["reindex", "build", "empty", "reindex-gap", "build-gap", "other"],
    )
    def test_a_finished_scan_counts_when_it_saw_the_whole_vault(
        self, result: object, state: str
    ) -> None:
        tracker = OfflineChanges()
        scan: Future[object] = Future()
        tracker.track(scan)
        assert tracker.state() == "reconciling"
        scan.set_result(result)
        assert tracker.state() == state

    @pytest.mark.parametrize("cancelled", [False, True])
    def test_a_scan_without_a_result_does_not_count(self, cancelled: bool) -> None:
        tracker = OfflineChanges()
        scan: Future[ReindexResult] = Future()
        tracker.track(scan)
        if cancelled:
            scan.cancel()
        else:
            scan.set_exception(OSError("disk gone"))
        assert tracker.state() == "not_reconciled"

    def test_a_done_scan_counts_before_its_callbacks_run(self) -> None:
        # A caller that just waited on its reindex reads its outcome.
        tracker = OfflineChanges()
        scan = _LateCallbacks()
        tracker.track(scan)
        scan.set_result(_reindexed())
        assert tracker.state() == "reconciled"
        for callback in scan.late:
            callback(scan)  # finds the scan settled already
        assert tracker.state() == "reconciled"

    @pytest.mark.parametrize("fails", [True, False], ids=["fails", "has-a-gap"])
    def test_reconciled_stays_reconciled_through_a_later_scan(
        self, fails: bool
    ) -> None:
        tracker = OfflineChanges()
        first: Future[ReindexResult] = Future()
        tracker.track(first)
        first.set_result(_reindexed())
        later: Future[ReindexResult] = Future()
        tracker.track(later)
        assert tracker.state() == "reconciled"
        if fails:
            later.set_exception(OSError("disk gone"))
        else:
            later.set_result(_reindexed(walk_complete=False))
        assert tracker.state() == "reconciled"


@pytest.mark.medium
class TestCoordinatorReportsIt:
    def test_a_cold_build_reconciles(self, tmp_path: Path) -> None:
        coord = make_coordinator(tmp_path)
        try:
            coord.build_index()
            assert coord.get_index_status()["offline_changes"] == "reconciled"
        finally:
            _close(coord)

    def test_a_warm_start_is_not_reconciled_until_a_reindex(
        self, tmp_path: Path
    ) -> None:
        warm = _warm_coordinator(tmp_path)
        try:
            warm.build_index()
            assert warm.get_index_status()["offline_changes"] == "not_reconciled"
            warm.reindex()
            assert warm.get_index_status()["offline_changes"] == "reconciled"
        finally:
            _close(warm)

    def test_an_async_reindex_reconciles_a_warm_start(self, tmp_path: Path) -> None:
        warm = _warm_coordinator(tmp_path)
        try:
            warm.build_index()
            warm.reindex_async().result(timeout=10)
            assert warm.get_index_status()["offline_changes"] == "reconciled"
        finally:
            _close(warm)

    def test_a_forced_build_reconciles_a_warm_start(self, tmp_path: Path) -> None:
        warm = _warm_coordinator(tmp_path)
        try:
            warm.build_index(force=True)
            assert warm.get_index_status()["offline_changes"] == "reconciled"
        finally:
            _close(warm)

    def test_a_build_whose_submission_fails_is_not_reconciled(
        self, tmp_path: Path
    ) -> None:
        coord = make_coordinator(tmp_path)
        try:
            with (
                patch.object(
                    coord.writer, "submit", side_effect=RuntimeError("writer closed")
                ),
                pytest.raises(RuntimeError),
            ):
                coord.build_index_async()
            assert coord.get_index_status()["offline_changes"] == "not_reconciled"
        finally:
            _close(coord)

    def test_a_queued_build_cancelled_before_it_runs_is_not_reconciled(
        self, tmp_path: Path
    ) -> None:
        coord = make_coordinator(tmp_path)
        queued: Future[object] = Future()
        try:
            with patch.object(coord.writer, "submit", return_value=queued):
                build = coord.build_index_async()
            assert coord.get_index_status()["offline_changes"] == "reconciling"
            queued.cancel()
            assert build.cancelled()
            assert coord.get_index_status()["offline_changes"] == "not_reconciled"
        finally:
            _close(coord)


@pytest.mark.medium
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root ignores permission bits",
)
def test_a_reindex_reports_an_unreadable_folder(tmp_path: Path) -> None:
    sub = tmp_path / "vault" / "sub"
    sub.mkdir(parents=True)
    (sub / "c.md").write_text("# C\n\ncharlie\n", encoding="utf-8")
    mgr, _, _ = make_index_manager(tmp_path / "vault", tmp_path)
    mgr.build_index()
    sub.chmod(0)
    try:
        result = mgr.reindex()
    finally:
        sub.chmod(0o755)
    assert result.walk_complete is False
