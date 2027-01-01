"""Sync-health tracking for a managed-git clone (#1287).

A clone that cannot reach its remote keeps accepting writes: the commit
lands locally, ``read`` serves it back, and nothing in the write path says
the content is going nowhere.  These tests pin the state machine that makes
that visible — what marks the clone unsynced, what clears it, and that the
transition is logged once rather than every cycle.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.git._engine import EngineCommandError
from markdown_vault_core.git.health import SyncHealthTracker
from markdown_vault_core.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git.types import (
    PULL_OUTCOME_NOT_COMBINED,
    PULL_OUTCOME_REMOTE_UNREACHABLE,
    PULL_OUTCOME_UNRELATED_HISTORY,
    PUSH_OUTCOME_FAILED,
    PUSH_OUTCOME_REMOTE_HAS_NEWER,
    REMOTE_STATE_UNSYNCED,
)
from tests.fixtures.clock import FakeClock
from tests.fixtures.exchange import FakeExchange, exchanging_store, scheduler_over
from tests.fixtures.git import (
    _git_head,
    _run_git,
    _seed_remote_commit,
    why_not_integrated,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.fixtures.git import GitRepoPair


def _diverge_behind_a_refusing_signer(pair: GitRepoPair) -> None:
    """Diverge the clone from its remote, then make recording a merge fail.

    The clone is told to sign what it records, with a signing program that
    exits non-zero.  The merge revision of the two lines is then never
    recorded, so the pull fails with **no conflict left to resolve** — the
    shape a missing committer identity produced in #1362 — without depending
    on the machine's own configuration.
    """
    _seed_remote_commit(
        pair, clone_name="clone_signer", file_name="README.md", body="remote\n"
    )
    (pair.local_path / "README.md").write_text("local\n")
    _run_git(pair.local_path, "add", "README.md")
    _run_git(pair.local_path, "commit", "-m", "local divergent")
    signer = pair.local_path.parent / "refusing_signer"
    signer.write_text("#!/bin/sh\necho 'signer: the operator said no' >&2\nexit 1\n")
    signer.chmod(0o755)
    _run_git(pair.local_path, "config", "commit.gpgsign", "true")
    _run_git(pair.local_path, "config", "gpg.program", str(signer))


@pytest.mark.small
class TestTrackerState:
    """What marks the clone unsynced, and what clears it again."""

    def test_a_fresh_tracker_reports_nothing(self) -> None:
        """No observation yet means no claim either way."""
        assert SyncHealthTracker().snapshot() is None

    def test_a_failed_push_marks_the_clone_unsynced(self) -> None:
        """The push failure is what strands the commits, so it is the signal."""
        tracker = SyncHealthTracker()

        tracker.push_failed(PUSH_OUTCOME_FAILED)

        health = tracker.snapshot()
        assert health is not None
        assert health.state == REMOTE_STATE_UNSYNCED
        assert health.reason == "failed"
        assert health.since.tzinfo is not None

    def test_a_successful_push_clears_the_state(self) -> None:
        """The commits reached origin, so there is nothing left to warn about."""
        tracker = SyncHealthTracker()
        tracker.push_failed(PUSH_OUTCOME_REMOTE_HAS_NEWER)

        tracker.push_succeeded()

        assert tracker.snapshot() is None

    def test_an_unresolvable_pull_marks_the_clone_unsynced(self) -> None:
        """Divergence the resolver gave up on is what pushes then break against."""
        tracker = SyncHealthTracker()

        tracker.pull_failed(PULL_OUTCOME_NOT_COMBINED)

        health = tracker.snapshot()
        assert health is not None
        assert health.reason == "not_combined"

    def test_a_successful_pull_clears_an_unresolvable_pull(self) -> None:
        """The divergence is reconciled; the condition it raised is over."""
        tracker = SyncHealthTracker()
        tracker.pull_failed(PULL_OUTCOME_UNRELATED_HISTORY)
        assert tracker.snapshot() is not None

        tracker.pull_succeeded()

        assert tracker.snapshot() is None

    def test_a_successful_pull_does_not_clear_a_failed_push(self) -> None:
        """Reading from origin is not evidence that anything reached it.

        This is the incident shape in #1287: pulls recover while pushes keep
        being rejected, and every write still lands only on the host.
        """
        tracker = SyncHealthTracker()
        tracker.push_failed(PUSH_OUTCOME_REMOTE_HAS_NEWER)

        tracker.pull_succeeded()

        health = tracker.snapshot()
        assert health is not None
        assert health.reason == "remote_has_newer"

    def test_the_start_of_the_outage_is_kept_across_repeats(self) -> None:
        """``since`` dates the outage, not the most recent failed attempt."""
        tracker = SyncHealthTracker()
        tracker.push_failed(PUSH_OUTCOME_FAILED)
        first = tracker.snapshot()
        assert first is not None

        tracker.push_failed(PUSH_OUTCOME_FAILED)

        second = tracker.snapshot()
        assert second is not None
        assert second.since == first.since

    def test_a_push_failure_outranks_a_pull_failure_in_the_reason(self) -> None:
        """A caller's writes are stranded by the push; that is the actionable half."""
        tracker = SyncHealthTracker()
        tracker.pull_failed(PULL_OUTCOME_NOT_COMBINED)

        tracker.push_failed(PUSH_OUTCOME_REMOTE_HAS_NEWER)

        health = tracker.snapshot()
        assert health is not None
        assert health.reason == "remote_has_newer"

    def test_both_conditions_must_clear_before_the_state_does(self) -> None:
        """Either condition alone is enough to keep the clone unsynced."""
        tracker = SyncHealthTracker()
        tracker.pull_failed(PULL_OUTCOME_NOT_COMBINED)
        tracker.push_failed(PUSH_OUTCOME_REMOTE_HAS_NEWER)

        tracker.push_succeeded()

        health = tracker.snapshot()
        assert health is not None
        assert health.reason == "not_combined"

    def test_a_pull_that_could_not_reach_the_remote_changes_nothing(self) -> None:
        """A failed fetch is not evidence that commits are stranded.

        The deferred push may still be reaching origin fine; only outcomes
        that prove the clone cannot reconcile or cannot send are recorded.
        """
        tracker = SyncHealthTracker()

        tracker.pull_failed(PULL_OUTCOME_REMOTE_UNREACHABLE)

        assert tracker.snapshot() is None


@pytest.mark.small
class TestTrackerPayload:
    """The shape the MCP write path hands to a caller."""

    def test_the_payload_carries_state_reason_since_and_advice(self) -> None:
        """A caller reacts to ``state``; a human reads ``detail``."""
        tracker = SyncHealthTracker()
        tracker.push_failed(PUSH_OUTCOME_FAILED)
        health = tracker.snapshot()
        assert health is not None

        payload = health.as_payload()

        assert payload["state"] == REMOTE_STATE_UNSYNCED
        assert payload["reason"] == "failed"
        assert payload["since"].endswith("+00:00")
        assert "recorded in this copy only" in payload["detail"]


@pytest.mark.small
class TestTransitionLogging:
    """One line per state change, not one per failed cycle (#1287, item 3)."""

    def test_entering_the_unsynced_state_logs_once_at_error(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The transition is the event an operator needs to catch."""
        tracker = SyncHealthTracker()

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.git.health"):
            tracker.push_failed(PUSH_OUTCOME_FAILED)

        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(errors) == 1
        assert "git_remote_unsynced" in errors[0].message

    def test_staying_unsynced_does_not_log_again(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The repeating per-cycle warning is what hid the incident for hours."""
        tracker = SyncHealthTracker()
        tracker.push_failed(PUSH_OUTCOME_FAILED)
        caplog.clear()

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.git.health"):
            tracker.push_failed(PUSH_OUTCOME_FAILED)
            tracker.push_failed(PUSH_OUTCOME_REMOTE_HAS_NEWER)

        assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []

    def test_recovery_logs_once_at_info(self, caplog: pytest.LogCaptureFixture) -> None:
        """The clone reaching origin again closes the incident in the log."""
        tracker = SyncHealthTracker()
        tracker.push_failed(PUSH_OUTCOME_FAILED)
        caplog.clear()

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.git.health"):
            tracker.push_succeeded()

        infos = [r for r in caplog.records if r.levelno == logging.INFO]
        assert len(infos) == 1
        assert "git_remote_resynced" in infos[0].message

    def test_a_healthy_clone_stays_silent(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Every successful push must not narrate itself."""
        tracker = SyncHealthTracker()

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.git.health"):
            tracker.push_succeeded()
            tracker.pull_succeeded()

        assert [r for r in caplog.records if r.levelno >= logging.INFO] == []


#: ``b`` and ``x`` are two lines that both start at ``a``.
_LINE: dict[str, tuple[str, ...]] = {"a": (), "b": ("a",), "x": ("a",)}


def _rejected(stderr: str) -> EngineCommandError:
    """Return the error of a push the remote answered with *stderr*."""
    return EngineCommandError(("git", "push", "origin"), 1, stderr)


@pytest.mark.small
class TestStrategyRecordsPushOutcomes:
    """The push paths feed the tracker (#1287)."""

    def test_a_fresh_strategy_reports_nothing(self) -> None:
        """A strategy that has not pushed makes no claim about the remote."""
        assert GitWriteStrategy().sync_health() is None

    @pytest.mark.parametrize(
        ("failure", "reason"),
        [
            (
                _rejected("! [rejected] main -> main (non-fast-forward)"),
                "remote_has_newer",
            ),
            (_rejected("fatal: authentication failed"), "failed"),
            (OSError("boom"), "failed"),
        ],
        ids=["remote-has-newer", "refused", "not-run"],
    )
    def test_a_failed_deferred_push_marks_the_clone_unsynced(
        self, failure: Exception, reason: str
    ) -> None:
        """The deferred push is the path that strands ordinary MCP writes."""
        engine = FakeExchange(_LINE, here="b", there="a")
        engine.publish_failure = failure
        tracker = SyncHealthTracker()
        scheduler = scheduler_over(engine, tracker)

        scheduler.schedule_push()
        scheduler.flush()

        health = tracker.snapshot()
        assert health is not None
        assert health.reason == reason

    def test_a_later_successful_push_clears_the_state(self) -> None:
        """Recovery is observable, so a caller stops being warned."""
        engine = FakeExchange(_LINE, here="b", there="a")
        engine.publish_failure = _rejected("failed")
        tracker = SyncHealthTracker()
        scheduler = scheduler_over(engine, tracker)
        scheduler.schedule_push()
        scheduler.flush()
        assert tracker.snapshot() is not None

        engine.publish_failure = None
        scheduler.flush()

        assert tracker.snapshot() is None
        assert engine.there == "b"

    def test_a_failed_startup_push_marks_the_clone_unsynced(self) -> None:
        """Commits left over from a previous run are stranded the same way."""
        engine = FakeExchange(_LINE, here="b", there="a")
        engine.publish_failure = _rejected("fetch first")
        tracker = SyncHealthTracker()

        scheduler_over(engine, tracker).push_if_unpushed()

        health = tracker.snapshot()
        assert health is not None
        assert health.reason == "remote_has_newer"

    def test_a_force_push_marks_the_clone_unsynced_until_one_succeeds(self) -> None:
        """The interactive push observes the same remote as the deferred one."""
        engine = FakeExchange(_LINE, here="b", there="a")
        engine.publish_failure = _rejected("fetch first")
        strategy = exchanging_store(engine)

        assert strategy.force_push().outcome == PUSH_OUTCOME_REMOTE_HAS_NEWER
        health = strategy.sync_health()
        assert health is not None
        assert health.reason == "remote_has_newer"

        engine.publish_failure = None
        assert strategy.force_push().applied is True
        assert strategy.sync_health() is None


@pytest.mark.small
class TestLastSynchronized:
    """When this copy last held all the other copies had published (#3246)."""

    def test_a_new_store_has_not_synchronized(self) -> None:
        store = exchanging_store(FakeExchange(_LINE, here="a", there="a"))

        assert store.last_synchronized is None

    @pytest.mark.parametrize(
        ("here", "there", "synchronize"),
        [
            ("a", "a", GitWriteStrategy.force_pull),
            ("a", None, GitWriteStrategy.force_pull),
            ("a", "b", GitWriteStrategy.force_pull),
            ("b", "x", GitWriteStrategy.force_pull),
            ("b", "a", GitWriteStrategy.force_push),
        ],
        ids=["nothing new", "other copy empty", "advanced", "merged", "published"],
    )
    def test_an_exchange_that_leaves_nothing_out_is_dated(
        self,
        here: str,
        there: str | None,
        synchronize: Callable[[GitWriteStrategy], object],
    ) -> None:
        clock = FakeClock()
        store = exchanging_store(
            FakeExchange(_LINE, here=here, there=there), clock=clock
        )
        clock.advance(60)

        synchronize(store)

        assert store.last_synchronized == clock.now()

    def test_a_deferred_push_the_other_copy_takes_is_dated(self) -> None:
        """It takes only what builds on all it holds, so nothing was missing."""
        clock = FakeClock()
        tracker = SyncHealthTracker(clock)
        scheduler = scheduler_over(FakeExchange(_LINE, here="b", there="a"), tracker)

        scheduler.schedule_push()
        scheduler.flush()

        assert tracker.last_synchronized == clock.now()

    @pytest.mark.parametrize(
        ("here", "there", "reachable", "attempt"),
        [
            ("a", "b", False, GitWriteStrategy.force_pull),
            ("a", "b", True, lambda store: store.force_pull(dry_run=True)),
            ("b", "x", True, GitWriteStrategy.force_push),
            ("a", "a", False, GitWriteStrategy.force_push),
        ],
        ids=["out of reach", "dry run", "rejected", "nothing to publish"],
    )
    def test_an_attempt_that_proves_nothing_leaves_the_date(
        self,
        here: str,
        there: str,
        reachable: bool,
        attempt: Callable[[GitWriteStrategy], object],
    ) -> None:
        """A push with nothing to publish does not ask the other copy at all."""
        clock = FakeClock()
        engine = FakeExchange(_LINE, here="a", there="a")
        store = exchanging_store(engine, clock=clock)
        store.force_pull()
        before = store.last_synchronized
        assert before is not None
        clock.advance(60)
        engine.here, engine.there, engine.reachable = here, there, reachable

        attempt(store)

        assert store.last_synchronized == before

    @pytest.mark.parametrize(
        ("pull", "push", "expected"),
        [(True, True, True), (True, False, True), (False, False, False)],
        ids=["both ways", "receives only", "commit-only"],
    )
    def test_a_store_synchronizes_when_it_pulls_or_pushes(
        self, pull: bool, push: bool, expected: bool
    ) -> None:
        settings = GitWriteSettings(enable_pull=pull, enable_push=push)

        assert GitWriteStrategy(settings).synchronizes is expected


class TestStrategyRecordsPullOutcomes:
    """The pull pipeline feeds the tracker from both entry points (#1287)."""

    @pytest.mark.medium
    def test_an_unresolvable_pull_marks_the_clone_unsynced(
        self, git_repo_pair: GitRepoPair, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Divergence that cannot be recorded is what pushes break against.

        Git stops here on its own signer and not on a conflict, and its
        words reach the one line that announces the outage (#1362).
        """
        _diverge_behind_a_refusing_signer(git_repo_pair)
        head = _git_head(git_repo_pair.local_path)
        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=True, enable_push=False),
            repo_path=git_repo_pair.local_path,
        )

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.git"):
            result = strategy.force_pull()

        assert result.outcome == PULL_OUTCOME_NOT_COMBINED
        assert result.revision_before == result.revision_after == head
        assert _git_head(git_repo_pair.local_path) == head
        health = strategy.sync_health()
        assert health is not None
        assert health.reason == "not_combined"
        assert "the operator said no" in why_not_integrated(caplog)
        (transition,) = [
            r for r in caplog.records if "git_remote_unsynced" in r.message
        ]
        assert "kind=pull" in transition.getMessage()
        assert "the operator said no" in transition.getMessage()

    @pytest.mark.small
    def test_a_clean_pull_clears_the_state_and_a_dry_run_does_not(self) -> None:
        """Reconciling ends the condition; a prediction observes nothing."""
        engine = FakeExchange(_LINE, here="a", there="b")
        engine.unrecorded_change = True
        strategy = exchanging_store(engine)
        strategy.force_pull()
        stranded = strategy.sync_health()
        assert stranded is not None
        engine.unrecorded_change = False

        engine.there = "a"
        assert strategy.force_pull(dry_run=True).outcome == "up_to_date"
        assert strategy.sync_health() == stranded

        engine.there = "b"
        assert strategy.force_pull().outcome == "advanced"
        assert strategy.sync_health() is None


@pytest.mark.small
class TestOutageStartSurvivesPartialRecovery:
    """``since`` dates the outage, not the condition that outlived it."""

    def test_clearing_the_older_condition_keeps_the_outage_start(self) -> None:
        """The clone never became healthy, so the outage never restarted.

        Reported on PR #1300: with both conditions open, closing whichever
        opened first recomputed ``since`` from the survivor, so a payload
        understated how long the writes had been stranded.
        """
        tracker = SyncHealthTracker()
        tracker.pull_failed(PULL_OUTCOME_NOT_COMBINED)
        first = tracker.snapshot()
        assert first is not None
        tracker.push_failed(PUSH_OUTCOME_REMOTE_HAS_NEWER)

        tracker.pull_succeeded()

        health = tracker.snapshot()
        assert health is not None
        assert health.since == first.since

    def test_a_new_outage_after_recovery_gets_a_new_start(self) -> None:
        """A clone that recovered and broke again is a second outage."""
        tracker = SyncHealthTracker()
        tracker.push_failed(PUSH_OUTCOME_REMOTE_HAS_NEWER)
        first = tracker.snapshot()
        assert first is not None
        tracker.push_succeeded()

        tracker.push_failed(PUSH_OUTCOME_REMOTE_HAS_NEWER)

        health = tracker.snapshot()
        assert health is not None
        assert health.since > first.since


class _LockObservingTracker(SyncHealthTracker):
    """Records whether a lock was held at the moment each outcome landed."""

    def __init__(self, lock: threading.Lock) -> None:
        super().__init__()
        self._observed_lock = lock
        self.held: list[bool] = []

    def push_failed(self, outcome: str, detail: str | None = None) -> None:
        self.held.append(self._observed_lock.locked())
        super().push_failed(outcome, detail)

    def push_succeeded(self, *, exchanged: bool = True) -> None:
        self.held.append(self._observed_lock.locked())
        super().push_succeeded(exchanged=exchanged)

    def pull_failed(self, outcome: str, detail: str | None = None) -> None:
        self.held.append(self._observed_lock.locked())
        super().pull_failed(outcome, detail)

    def pull_succeeded(self) -> None:
        self.held.append(self._observed_lock.locked())
        super().pull_succeeded()


@pytest.mark.small
class TestOutcomesAreRecordedUnderTheStrategyLock:
    """Concurrent operations must not record their outcomes out of order.

    Pushes and pulls are serialised by the strategy-wide lock, so recording
    an outcome after releasing it lets an older operation publish over a
    newer one — an earlier push's success clearing the failure of the push
    that ran after it, which puts the caller back to being told nothing
    while its commits are stranded. Reported on PR #1300.
    """

    @pytest.mark.parametrize("failure", [None, _rejected("fetch first")])
    def test_a_deferred_push_records_before_releasing_the_lock(
        self, failure: Exception | None
    ) -> None:
        """The path ordinary MCP writes take."""
        engine = FakeExchange(_LINE, here="b", there="a")
        engine.publish_failure = failure
        lock = threading.Lock()
        tracker = _LockObservingTracker(lock)
        scheduler = scheduler_over(engine, tracker, lock=lock)

        scheduler.schedule_push()
        scheduler.flush()

        assert tracker.held == [True]

    @pytest.mark.parametrize("failure", [None, _rejected("fetch first")])
    def test_an_interactive_push_records_before_releasing_the_lock(
        self, failure: Exception | None
    ) -> None:
        """``sync_now(direction="push")`` observes the same remote."""
        engine = FakeExchange(_LINE, here="b", there="a")
        engine.publish_failure = failure
        strategy = exchanging_store(engine)
        tracker = _observe_health(strategy)

        strategy.force_push()

        assert tracker.held == [True]

    @pytest.mark.parametrize("blocked", [False, True])
    def test_a_pull_records_before_releasing_the_lock(self, blocked: bool) -> None:
        """Two pulls are ordered by the lock; their outcomes must be too."""
        engine = FakeExchange(_LINE, here="a", there="b")
        engine.unrecorded_change = blocked
        strategy = exchanging_store(engine)
        tracker = _observe_health(strategy)

        strategy.force_pull()

        assert tracker.held == [True]


def _observe_health(strategy: GitWriteStrategy) -> _LockObservingTracker:
    """Swap in a tracker that reports the strategy lock's state per record.

    The strategy makes its own lock and tracker and takes neither as an
    argument, so this reaches into it.
    """
    tracker = _LockObservingTracker(strategy._lock)
    strategy._health = tracker
    return tracker


# ---------------------------------------------------------------------------
# A stranded clone says why, at the level deployments run at (#1330)
# ---------------------------------------------------------------------------


def _lines(caplog: pytest.LogCaptureFixture, event: str) -> list[logging.LogRecord]:
    """Return the records of *event*."""
    return [r for r in caplog.records if r.msg.startswith(f"{event} ")]


@pytest.mark.small
class TestPushFailureIsDiagnosable:
    """What an operator can learn from the log when pushes stop landing.

    Observed on a live vault: the only push-related line in the whole
    container log was the transition into the unsynced state, naming the
    generic ``push_failed`` bucket. Git's own words sat at DEBUG, and the
    deployment ran at INFO.
    """

    #: As git prints it: several lines, padded with spaces.
    _STDERR = (
        "remote: You are not allowed to push to protected branches.        \n"
        "To https://example.invalid/v.git\n"
        " ! [remote rejected] main -> main (pre-receive hook declined)"
    )
    _ONE_LINE = (
        "remote: You are not allowed to push to protected branches. "
        "To https://example.invalid/v.git "
        "! [remote rejected] main -> main (pre-receive hook declined)"
    )

    def _engine(self, failure: Exception | None = None) -> FakeExchange:
        """Return an engine with a revision to push and a remote that refuses it."""
        engine = FakeExchange(_LINE, here="b", there="a")
        engine.publish_failure = failure or _rejected(self._STDERR)
        return engine

    def test_a_deferred_push_says_why_at_warning_on_one_line(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A line-oriented collector must not see continuation lines."""
        scheduler = scheduler_over(self._engine(), SyncHealthTracker())
        scheduler.schedule_push()

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.git"):
            scheduler.flush()

        (line,) = _lines(caplog, "git_push_failed")
        assert line.levelno == logging.WARNING
        assert line.getMessage().endswith(f"returncode=1 stderr={self._ONE_LINE}")
        # ``push_failed`` is the bucket every unrecognised stderr lands in,
        # so the line announcing the outage names the cause as well.
        (transition,) = _lines(caplog, "git_remote_unsynced")
        assert transition.levelno == logging.ERROR
        assert "reason=push_failed" in transition.getMessage()
        assert transition.getMessage().endswith(f"cause={self._ONE_LINE}")

    def test_every_retry_logs_so_retrying_is_distinguishable_from_stopped(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The transition line fires once; the attempts are what repeat."""
        scheduler = scheduler_over(self._engine(), SyncHealthTracker())
        scheduler.schedule_push()

        with caplog.at_level(logging.WARNING, logger="markdown_vault_core.git"):
            for _ in range(3):
                scheduler.flush()

        assert len(_lines(caplog, "git_push_failed")) == 3
        assert len(_lines(caplog, "git_remote_unsynced")) == 1

    def test_the_pull_loop_retry_of_a_pending_push_stays_at_debug(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A retry fires on the pull timer, so warning per tick is #1287 again."""
        scheduler = scheduler_over(self._engine(), SyncHealthTracker())
        scheduler.schedule_push()

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.git"):
            scheduler.do_push_safe(retry=True)

        (line,) = _lines(caplog, "git_push_failed")
        assert line.levelno == logging.DEBUG
        assert "protected branches" in line.getMessage()

    def test_the_cause_is_one_line_however_git_wrapped_it(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Git's stderr spans lines and pads them; a key=value line cannot."""
        with caplog.at_level(logging.ERROR, logger="markdown_vault_core.git"):
            SyncHealthTracker().push_failed(PUSH_OUTCOME_FAILED, self._STDERR)

        (line,) = _lines(caplog, "git_remote_unsynced")
        assert line.getMessage().endswith(f"cause={self._ONE_LINE}")

    @pytest.mark.parametrize("detail", [None, "", "  \n "])
    def test_a_cause_that_says_nothing_reads_as_unavailable(
        self, caplog: pytest.LogCaptureFixture, detail: str | None
    ) -> None:
        """A caller with nothing to quote still produces a readable line."""
        with caplog.at_level(logging.ERROR, logger="markdown_vault_core.git"):
            SyncHealthTracker().push_failed(PUSH_OUTCOME_FAILED, detail)

        (line,) = _lines(caplog, "git_remote_unsynced")
        assert line.getMessage().endswith("cause=unavailable")

    def test_a_push_error_without_words_reads_as_unavailable_not_none(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """``OSError()`` with no message makes ``str(exc)`` empty."""
        scheduler = scheduler_over(self._engine(OSError()), SyncHealthTracker())
        scheduler.schedule_push()

        with caplog.at_level(logging.ERROR, logger="markdown_vault_core.git"):
            scheduler.flush()

        (line,) = _lines(caplog, "git_remote_unsynced")
        assert line.getMessage().endswith("cause=unavailable")

    def test_a_failure_no_engine_reports_is_logged_with_its_traceback(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """It means a bug on the push path, and still does not reach the caller."""
        scheduler = scheduler_over(self._engine(OSError("boom")), SyncHealthTracker())
        scheduler.schedule_push()

        with caplog.at_level(logging.ERROR, logger="markdown_vault_core.git"):
            scheduler.flush()

        (line,) = [r for r in caplog.records if r.msg == "git_push_unexpected_error"]
        assert line.levelno == logging.ERROR
        assert line.exc_info

    def test_the_startup_push_logs_its_rejection_at_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """On a restart with unpushed commits, nothing was logged at INFO."""
        scheduler = scheduler_over(self._engine(), SyncHealthTracker())

        with caplog.at_level(logging.WARNING, logger="markdown_vault_core.git"):
            scheduler.push_if_unpushed()

        (line,) = _lines(caplog, "git_startup_push_failed")
        assert line.levelno == logging.WARNING
        assert line.getMessage().endswith(f"stderr={self._ONE_LINE}")
        (transition,) = _lines(caplog, "git_remote_unsynced")
        assert transition.getMessage().endswith(f"cause={self._ONE_LINE}")


@pytest.mark.medium
class TestPushFailureKeepsTheToken:
    """What the log may not say when a push fails."""

    def test_the_token_is_still_redacted_at_the_new_level(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Raising the level must not raise a secret with it.

        A push with a token writes its askpass script to the disk.
        """
        secret = "glpat_secret_abc123"
        engine = FakeExchange(_LINE, here="b", there="a")
        engine.publish_failure = _rejected(f"fatal: refused, token={secret}")
        scheduler = scheduler_over(engine, SyncHealthTracker(), token=secret)
        scheduler.schedule_push()

        with caplog.at_level(logging.WARNING, logger="markdown_vault_core.git"):
            scheduler.flush()

        for event in ("git_push_failed", "git_remote_unsynced"):
            (line,) = _lines(caplog, event)
            assert secret not in line.getMessage()
            assert "token=***" in line.getMessage()

    def test_the_startup_push_redacts_the_token_too(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """It has its own line in the log, so its own chance to leak."""
        secret = "glpat_secret_abc123"
        engine = FakeExchange(_LINE, here="b", there="a")
        engine.publish_failure = _rejected(f"fatal: refused, token={secret}")
        scheduler = scheduler_over(engine, SyncHealthTracker(), token=secret)

        with caplog.at_level(logging.WARNING, logger="markdown_vault_core.git"):
            scheduler.push_if_unpushed()

        for event in ("git_startup_push_failed", "git_remote_unsynced"):
            (line,) = _lines(caplog, event)
            assert secret not in line.getMessage()
            assert "token=***" in line.getMessage()


@pytest.mark.small
class TestPullFailureIsDiagnosable:
    """What an operator can learn from the log when a pull cannot reconcile.

    Observed on a live vault (#1362): the pull stopped with ``Committer
    identity unknown`` and nothing in conflict, and the only lines in the log
    named a conflict-resolution loop that had nothing to resolve.
    """

    def test_the_transition_line_names_the_cause(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """``pull_failed`` carries what git said, as ``push_failed`` does."""
        tracker = SyncHealthTracker()
        stderr = "The pre-rebase hook refused to rebase.   \nhook says no"
        with caplog.at_level(logging.ERROR, logger="markdown_vault_core.git"):
            tracker.pull_failed(PULL_OUTCOME_NOT_COMBINED, stderr)

        line = next(r for r in caplog.records if "git_remote_unsynced" in r.message)
        message = line.getMessage()
        assert "kind=pull" in message
        assert "\n" not in message
        assert message.endswith(
            "cause=The pre-rebase hook refused to rebase. hook says no"
        )

    def test_a_pull_without_a_detail_reads_as_unavailable(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Outcomes that quote nothing still produce a readable line."""
        tracker = SyncHealthTracker()
        with caplog.at_level(logging.ERROR, logger="markdown_vault_core.git"):
            tracker.pull_failed(PULL_OUTCOME_NOT_COMBINED)

        line = next(r for r in caplog.records if "git_remote_unsynced" in r.message)
        assert line.getMessage().endswith("cause=unavailable")

    @pytest.mark.parametrize(
        ("timer_driven", "level"),
        [(False, logging.WARNING), (True, logging.DEBUG)],
        ids=["caused", "timer"],
    )
    def test_the_attempt_line_follows_what_caused_the_pull(
        self, caplog: pytest.LogCaptureFixture, timer_driven: bool, level: int
    ) -> None:
        """A caused pull may warn; a tick repeats while the divergence stands.

        That is the per-cycle line #1287 removed, so once the outage is
        announced nothing on a tick reaches WARNING.
        """
        engine = FakeExchange(_LINE, here="b", there="x")
        engine.integration_failure = _rejected("signer: \nthe operator said no\n")
        strategy = exchanging_store(engine)
        strategy.sync_once(engine.root)

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_core.git"):
            caplog.clear()
            strategy.sync_once(engine.root, timer_driven=timer_driven)

        (line,) = _lines(caplog, "git_integration_failed")
        assert line.levelno == level
        assert line.getMessage().endswith("error=signer: the operator said no")
        assert max(r.levelno for r in caplog.records) == level
