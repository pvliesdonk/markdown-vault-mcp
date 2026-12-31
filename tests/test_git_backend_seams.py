"""Backend-independent push and optional batch versioning seams."""

from __future__ import annotations

import subprocess
import threading
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest

from markdown_vault_core.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git.bootstrap import RepoBootstrap
from markdown_vault_core.git.health import SyncHealthTracker
from markdown_vault_core.git.push_scheduler import PushBackendError, PushScheduler
from markdown_vault_core.git.types import PUSH_OUTCOME_FAILED
from tests.fixtures.scheduler import FakeScheduler

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def make_scheduler(
    root: Path,
    *,
    push: Callable[[Path], None] | None = None,
    has_unpushed: Callable[[Path], bool] | None = None,
    token: str | None = None,
    **settings: Any,
) -> tuple[PushScheduler, SyncHealthTracker]:
    lock = threading.Lock()
    bootstrap = RepoBootstrap(lock=lock, token=token, username="user", repo_url=None)
    bootstrap.git_root = root
    health = SyncHealthTracker()
    scheduler = PushScheduler(
        lock=lock,
        bootstrap=bootstrap,
        health=health,
        push=push,
        has_unpushed=has_unpushed,
        **{"enable_push": True, "push_delay_s": 0, **settings},
    )
    return scheduler, health


@pytest.mark.small
def test_injected_push_and_flush(absent_dir: Path) -> None:
    calls: list[Path] = []
    scheduler, health = make_scheduler(absent_dir, push=calls.append)
    health.push_failed(PUSH_OUTCOME_FAILED)
    scheduler.schedule_push()
    scheduler.do_push()
    assert calls == [absent_dir]
    assert health.snapshot() is None
    scheduler.flush()
    assert calls == [absent_dir]
    scheduler.schedule_push()
    scheduler.flush()
    assert calls == [absent_dir, absent_dir]


@pytest.mark.small
def test_a_store_that_does_not_publish_pushes_at_no_moment(absent_dir: Path) -> None:
    calls: list[Path] = []
    scheduler, _ = make_scheduler(
        absent_dir,
        push=calls.append,
        has_unpushed=lambda _root: True,
        enable_push=False,
    )
    scheduler.push_if_unpushed()
    scheduler.schedule_push()
    scheduler.do_push()
    scheduler.flush()
    assert calls == []


@pytest.mark.small
def test_a_retry_with_nothing_pending_does_not_push(absent_dir: Path) -> None:
    calls: list[Path] = []
    scheduler, _ = make_scheduler(absent_dir, push=calls.append)
    scheduler.do_push_safe(retry=True)
    assert calls == []


@pytest.mark.medium  # The scheduler a store gets by default runs on a thread.
def test_a_push_runs_by_itself_after_the_delay(absent_dir: Path) -> None:
    pushed = threading.Event()
    scheduler, _ = make_scheduler(
        absent_dir, push=lambda _root: pushed.set(), push_delay_s=0.01
    )
    scheduler.schedule_push()
    assert pushed.wait(timeout=10)


@pytest.mark.small
class TestTheIdleTimer:
    """When a push that waits runs, on the fake scheduler."""

    @staticmethod
    def _scheduler(
        root: Path, push: Callable[[Path], None], *, push_delay_s: float = 30.0
    ) -> tuple[PushScheduler, FakeScheduler]:
        timers = FakeScheduler()
        scheduler, _ = make_scheduler(
            root, push=push, push_delay_s=push_delay_s, scheduler=timers
        )
        return scheduler, timers

    def test_a_push_waits_for_the_whole_delay(self, absent_dir: Path) -> None:
        calls: list[Path] = []
        scheduler, timers = self._scheduler(absent_dir, calls.append)
        scheduler.schedule_push()
        timers.advance(29.9)
        assert calls == []
        timers.advance(0.1)
        assert calls == [absent_dir]

    def test_writes_in_a_row_share_one_push(self, absent_dir: Path) -> None:
        """Each write restarts the wait (#430)."""
        calls: list[Path] = []
        scheduler, timers = self._scheduler(absent_dir, calls.append)
        for _ in range(3):
            scheduler.schedule_push()
            timers.advance(20.0)
        assert calls == []
        timers.advance(10.0)
        assert calls == [absent_dir]
        timers.advance(3600.0)
        assert calls == [absent_dir]

    def test_a_flush_ends_the_wait(self, absent_dir: Path) -> None:
        """No timer is left to act for a store that closed."""
        calls: list[Path] = []
        scheduler, timers = self._scheduler(absent_dir, calls.append)
        scheduler.schedule_push()
        scheduler.flush()
        assert calls == [absent_dir]
        assert timers.pending == 0

    def test_a_delay_of_zero_leaves_the_push_to_a_flush(self, absent_dir: Path) -> None:
        calls: list[Path] = []
        scheduler, timers = self._scheduler(absent_dir, calls.append, push_delay_s=0)
        scheduler.schedule_push()
        assert timers.pending == 0
        scheduler.flush()
        assert calls == [absent_dir]

    def test_a_rejected_push_is_logged_and_the_next_write_waits_again(
        self, absent_dir: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        push = Mock(side_effect=ConnectionError("offline"))
        scheduler, timers = self._scheduler(absent_dir, push)
        scheduler.schedule_push()
        timers.advance(30.0)
        assert [
            r.getMessage() for r in caplog.records if r.name.endswith("push_scheduler")
        ] == ["git_push_failed error=ConnectionError: offline"]
        push.side_effect = None
        timers.advance(3600.0)
        assert push.call_count == 1
        scheduler.schedule_push()
        timers.advance(30.0)
        assert push.call_count == 2


@pytest.mark.small
def test_failed_injected_push_remains_pending(absent_dir: Path) -> None:
    push = Mock(side_effect=RuntimeError("failure"))
    scheduler, health = make_scheduler(absent_dir, push=push)
    scheduler.schedule_push()
    with pytest.raises(PushBackendError, match="failure"):
        scheduler.do_push()
    assert health.snapshot() is not None
    assert health.snapshot().reason == "failed"  # type: ignore[union-attr]
    push.side_effect = None
    scheduler.flush()
    assert push.call_count == 2
    assert health.snapshot() is None


@pytest.mark.small
@pytest.mark.parametrize("unpushed", [False, True])
def test_injected_startup_probe_avoids_git(
    absent_dir: Path, monkeypatch: pytest.MonkeyPatch, unpushed: bool
) -> None:
    monkeypatch.setattr(
        subprocess, "run", Mock(side_effect=AssertionError("git called"))
    )
    calls: list[Path] = []
    scheduler, _ = make_scheduler(
        absent_dir, push=calls.append, has_unpushed=lambda _: unpushed
    )
    scheduler.push_if_unpushed()
    assert calls == ([absent_dir] if unpushed else [])


@pytest.mark.small
@pytest.mark.parametrize("case", ["missing", "no_ref", "failed", "empty", "ahead"])
def test_default_probe(
    absent_dir: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    from markdown_vault_core.git import _cli_engine, push_scheduler

    if case == "missing":
        monkeypatch.setattr(
            _cli_engine, "resolve_tracking_ref", Mock(side_effect=FileNotFoundError)
        )
    else:
        monkeypatch.setattr(
            _cli_engine,
            "resolve_tracking_ref",
            lambda *_: None if case == "no_ref" else "origin/main",
        )
        monkeypatch.setattr(
            subprocess,
            "run",
            Mock(
                return_value=subprocess.CompletedProcess(
                    [],
                    1 if case == "failed" else 0,
                    stdout="commit\n" if case == "ahead" else "",
                )
            ),
        )
    assert push_scheduler._has_unpushed_commits(absent_dir) is (case == "ahead")


@pytest.mark.small
@pytest.mark.parametrize("site", ["probe", "push"])
def test_startup_failure_does_not_schedule_push(
    absent_dir: Path, caplog: pytest.LogCaptureFixture, site: str
) -> None:
    secret = "fixture-secret"

    def fail(_path: Path) -> None:
        raise ConnectionError(f"offline {secret}")

    push = Mock(side_effect=fail if site == "push" else None)
    scheduler, health = make_scheduler(
        absent_dir,
        token=secret,
        push=push,
        has_unpushed=fail if site == "probe" else lambda _: True,
    )
    scheduler.push_if_unpushed()
    snapshot = health.snapshot()
    if site == "probe":
        assert snapshot is None
    else:
        assert snapshot is not None and snapshot.reason == "failed"
    assert secret not in caplog.text and "***" in caplog.text
    before = push.call_count
    push.side_effect = None
    scheduler.flush()
    assert push.call_count == before
    scheduler.schedule_push()
    scheduler.flush()
    assert push.call_count == before + 1
    assert health.snapshot() is None


@pytest.mark.small
@pytest.mark.parametrize("unhealthy", [False, True])
def test_probe_failure_preserves_existing_pending_work(
    absent_dir: Path, unhealthy: bool
) -> None:
    def fail(_path: Path) -> None:
        raise ConnectionError("offline")

    push = Mock()
    scheduler, health = make_scheduler(absent_dir, push=push, has_unpushed=fail)
    scheduler.schedule_push()
    if unhealthy:
        health.push_failed(PUSH_OUTCOME_FAILED)
    before = health.snapshot()
    scheduler.push_if_unpushed()
    assert health.snapshot() == before
    scheduler.flush()
    push.assert_called_once_with(absent_dir)


@pytest.mark.medium
def test_startup_failure_preserves_scoped_write(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from functools import partial

    from markdown_vault_core._commit_scope import bound_commit_scope
    from markdown_vault_core.write_callback import WriteCallbackDispatcher

    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(git_repo.parent))
    push = Mock(side_effect=ConnectionError("offline"))
    monkeypatch.setattr(
        "markdown_vault_core.git.strategy.PushScheduler",
        partial(PushScheduler, push=push, has_unpushed=lambda _: True),
    )
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_push=True, push_delay_s=0, git_lfs=False)
    )
    dispatcher = WriteCallbackDispatcher(strategy)
    try:
        note = git_repo / "new.md"
        note.write_text("saved")
        with bound_commit_scope("write") as scope:
            dispatcher.fire(note, "saved", "write")
            dispatcher.end_scope(scope)
        dispatcher.close()
        result = subprocess.run(
            ["git", "-C", str(git_repo), "show", "--pretty=", "--name-only", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "new.md" in result.stdout.splitlines()
        assert strategy.sync_health() is not None
        push.side_effect = None
        strategy.flush()
        assert strategy.sync_health() is None
        assert push.call_count == 2
    finally:
        dispatcher.close()
        strategy.close()


@pytest.mark.small
def test_default_cli_startup_failure_does_not_set_pending(
    absent_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scheduler, _ = make_scheduler(absent_dir, has_unpushed=lambda _: True)
    monkeypatch.setattr(
        "markdown_vault_core.git.push_scheduler._push",
        Mock(side_effect=subprocess.CalledProcessError(1, "git", stderr="rejected")),
    )
    scheduler.push_if_unpushed()
    push = Mock()
    monkeypatch.setattr("markdown_vault_core.git.push_scheduler._push", push)
    scheduler.flush()
    push.assert_not_called()


@pytest.mark.small
@pytest.mark.parametrize("site", ["probe", "push"])
def test_default_startup_oserror_propagates(
    absent_dir: Path, monkeypatch: pytest.MonkeyPatch, site: str
) -> None:
    scheduler, _ = make_scheduler(absent_dir)
    monkeypatch.setattr(
        "markdown_vault_core.git.push_scheduler._has_unpushed_commits",
        Mock(side_effect=OSError("probe"))
        if site == "probe"
        else Mock(return_value=True),
    )
    if site == "push":
        monkeypatch.setattr(
            "markdown_vault_core.git.push_scheduler._push",
            Mock(side_effect=OSError("push")),
        )
    with pytest.raises(OSError, match=site):
        scheduler.push_if_unpushed()


@pytest.mark.small
@pytest.mark.parametrize("failure", ["connection", "process"])
def test_injected_exception_has_no_original_context(
    absent_dir: Path, failure: str
) -> None:
    secret = "fixture-secret"

    def fail(_path: Path) -> None:
        if failure == "process":
            raise subprocess.CalledProcessError(
                1, [secret], output=secret, stderr=secret
            )
        raise ConnectionError(secret)

    scheduler, _ = make_scheduler(absent_dir, token=secret, push=fail)
    scheduler.schedule_push()
    with pytest.raises(PushBackendError) as caught:
        scheduler.do_push()
    assert caught.value.__context__ is None
    assert caught.value.__cause__ is None
    assert secret not in str(caught.value)
    assert "***" in str(caught.value)


@pytest.mark.small
@pytest.mark.parametrize(
    "site,stderr,reason",
    [
        (site, stderr, reason)
        for site in ("startup_probe", "startup_push", "deferred", "retry", "flush")
        for stderr, reason in (
            ("non-fast-forward", "remote_has_newer"),
            ("permission denied", "failed"),
        )
    ]
    + [(site, "connection", "failed") for site in ("deferred", "retry", "flush")],
)
def test_backend_process_rejection_preserves_sanitized_diagnostics(
    absent_dir: Path,
    caplog: pytest.LogCaptureFixture,
    site: str,
    stderr: str,
    reason: str,
) -> None:
    import logging

    secret = "fixture-secret"

    def fail(_path: Path) -> None:
        if stderr == "connection":
            raise ConnectionError(f"offline {secret}")
        raise subprocess.CalledProcessError(
            1,
            ["/repos/non-fast-forward/hooks/push", secret],
            output=secret,
            stderr=f"rejected {stderr} for {secret}",
        )

    scheduler, health = make_scheduler(
        absent_dir,
        token=secret,
        push=fail,
        has_unpushed=fail if site == "startup_probe" else lambda _: True,
    )
    with caplog.at_level(logging.DEBUG):
        if site.startswith("startup"):
            scheduler.push_if_unpushed()
        else:
            scheduler.schedule_push()
            if site == "flush":
                scheduler.flush()
            else:
                scheduler.do_push_safe(retry=site == "retry")
    snapshot = health.snapshot()
    if site == "startup_probe":
        assert snapshot is None
    else:
        assert snapshot is not None
        assert snapshot.reason == reason
    if stderr != "connection":
        assert stderr in caplog.text
        assert "exit status 1" in caplog.text
    assert secret not in caplog.text
    assert "***" in caplog.text
    assert "Traceback" not in caplog.text


@pytest.mark.small
def test_sanitized_backend_exception_inside_exception_handler(
    absent_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    import traceback

    secret = "fixture-secret"

    def fail(_path: Path) -> None:
        raise ConnectionError(f"backend failed {secret}")

    scheduler, _ = make_scheduler(
        absent_dir, token=secret, push=fail, has_unpushed=lambda _: True
    )
    scheduler.schedule_push()
    startup, health = make_scheduler(
        absent_dir, token=secret, push=fail, has_unpushed=lambda _: True
    )
    try:
        raise ValueError(secret)
    except ValueError:
        with pytest.raises(PushBackendError) as caught:
            scheduler.do_push()
        formatted = "".join(traceback.format_exception(caught.value))
        caplog.clear()
        startup.push_if_unpushed()
    assert secret not in formatted
    assert "***" in formatted
    assert secret not in caplog.text
    assert "***" in caplog.text
    assert "git_remote_unsynced" in caplog.text
    snapshot = health.snapshot()
    assert snapshot is not None and snapshot.reason == "failed"
