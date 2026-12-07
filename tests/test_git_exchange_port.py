"""The exchange port: the git command-line engine, and the sync policy over any engine."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.git import GitWriteStrategy, _cli_engine
from markdown_vault_mcp.git._cli_engine import GitCliEngine
from markdown_vault_mcp.git._engine import EngineCommandError, EngineError
from markdown_vault_mcp.git.health import push_failure_reason
from tests.fixtures.exchange import FakeExchange
from tests.fixtures.git import _git_clone, _git_commit, _git_head, _run_git

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair

_UNKNOWN = "0" * 40


@pytest.fixture
def local(git_repo_pair: GitRepoPair) -> Path:
    """The clone whose engine is under test."""
    return git_repo_pair.local_path


@pytest.fixture
def other(git_repo_pair: GitRepoPair, tmp_path: Path) -> Path:
    """A second clone, standing in for whoever else records to the other copy."""
    return _git_clone(git_repo_pair, tmp_path)


def _publish_from(clone: Path, name: str) -> str:
    """Record *name* in *clone*, publish it, and return the new revision."""
    revision = _git_commit(clone, name, f"{name}\n", f"add {name}")
    _run_git(clone, "push", "-q", "origin", "main")
    return revision


class TestCliEngine:
    """Each exchange operation of :class:`GitCliEngine`, against real repositories."""

    def test_current_revision_is_where_the_vault_is(self, local: Path) -> None:
        assert GitCliEngine(local).current_revision() == _git_head(local)

    def test_current_revision_fails_before_anything_is_recorded(
        self, tmp_path: Path, isolated_git: None
    ) -> None:
        del isolated_git
        _run_git(tmp_path, "init", "-q")
        with pytest.raises(EngineCommandError) as failure:
            GitCliEngine(tmp_path).current_revision()
        assert failure.value.returncode != 0

    def test_receive_brings_in_what_the_other_copy_recorded(
        self, local: Path, other: Path
    ) -> None:
        engine = GitCliEngine(local)
        theirs = _publish_from(other, "theirs.md")
        before = _git_head(local)

        engine.receive()

        assert engine.received_revision("origin/main") == theirs
        assert engine.current_revision() == before

    def test_receive_fails_with_the_engines_own_account(
        self, local: Path, tmp_path: Path
    ) -> None:
        _run_git(local, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
        with pytest.raises(EngineCommandError) as failure:
            GitCliEngine(local).receive()
        assert "gone.git" in (failure.value.stderr or "")

    def test_counterpart_names_the_line_this_vault_exchanges_with(
        self, local: Path
    ) -> None:
        assert GitCliEngine(local).counterpart() == "origin/main"

    def test_counterpart_is_none_without_another_copy(self, git_repo: Path) -> None:
        assert GitCliEngine(git_repo).counterpart() is None

    def test_received_revision_is_none_for_a_line_it_cannot_name(
        self, local: Path
    ) -> None:
        assert GitCliEngine(local).received_revision("origin/absent") is None

    def test_descends_answers_both_ways(self, local: Path) -> None:
        engine = GitCliEngine(local)
        first = _git_head(local)
        second = _git_commit(local, "second.md", "second\n", "second")

        assert engine.descends(second, first) is True
        assert engine.descends(first, second) is False
        assert engine.descends(first, first) is True

    def test_descends_fails_when_it_cannot_tell(self, local: Path) -> None:
        with pytest.raises(EngineCommandError) as failure:
            GitCliEngine(local).descends(_git_head(local), _UNKNOWN)
        assert failure.value.returncode not in (0, 1)

    def test_revisions_beyond_counts_one_side_of_a_divergence(
        self, local: Path, other: Path
    ) -> None:
        engine = GitCliEngine(local)
        theirs = _publish_from(other, "theirs.md")
        _git_commit(local, "ours-1.md", "ours\n", "ours 1")
        ours = _git_commit(local, "ours-2.md", "ours\n", "ours 2")
        engine.receive()

        assert engine.revisions_beyond(ours, theirs) == 2
        assert engine.revisions_beyond(theirs, ours) == 1

    def test_revisions_beyond_fails_for_a_revision_it_does_not_hold(
        self, local: Path
    ) -> None:
        with pytest.raises(EngineCommandError):
            GitCliEngine(local).revisions_beyond(_UNKNOWN, _git_head(local))

    def test_revisions_beyond_hands_back_an_answer_that_is_no_number(
        self, local: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(_cli_engine, "run_git", lambda *_a, **_k: "several\n")
        with pytest.raises(EngineError) as failure:
            GitCliEngine(local).revisions_beyond("a", "b")
        assert str(failure.value) == "several"
        assert not isinstance(failure.value, EngineCommandError)

    def test_advance_moves_the_vault_to_a_received_revision(
        self, local: Path, other: Path
    ) -> None:
        engine = GitCliEngine(local)
        theirs = _publish_from(other, "theirs.md")
        engine.receive()

        engine.advance(theirs)

        assert _git_head(local) == theirs
        assert (local / "theirs.md").exists()

    def test_advance_refuses_a_revision_on_another_line(
        self, local: Path, other: Path
    ) -> None:
        engine = GitCliEngine(local)
        theirs = _publish_from(other, "theirs.md")
        ours = _git_commit(local, "ours.md", "ours\n", "ours")
        engine.receive()

        with pytest.raises(EngineCommandError):
            engine.advance(theirs)
        assert _git_head(local) == ours

    def test_advance_refuses_to_overwrite_an_unrecorded_change(
        self, local: Path, other: Path
    ) -> None:
        engine = GitCliEngine(local)
        before = _git_head(local)
        theirs = _git_commit(other, "README.md", "theirs\n", "theirs")
        _run_git(other, "push", "-q", "origin", "main")
        (local / "README.md").write_text("unrecorded\n")
        engine.receive()

        with pytest.raises(EngineCommandError):
            engine.advance(theirs)
        assert _git_head(local) == before
        assert (local / "README.md").read_text() == "unrecorded\n"

    def test_has_unpublished_sees_a_revision_the_other_copy_lacks(
        self, local: Path
    ) -> None:
        engine = GitCliEngine(local)
        assert engine.has_unpublished("origin/main") is False
        _git_commit(local, "ours.md", "ours\n", "ours")
        assert engine.has_unpublished("origin/main") is True

    def test_has_unpublished_fails_for_a_line_it_cannot_name(self, local: Path) -> None:
        with pytest.raises(EngineCommandError):
            GitCliEngine(local).has_unpublished("origin/absent")

    def test_publish_sends_this_copys_revisions(
        self, local: Path, git_repo_pair: GitRepoPair
    ) -> None:
        ours = _git_commit(local, "ours.md", "ours\n", "ours")

        GitCliEngine(local).publish()

        assert _run_git(git_repo_pair.remote_path, "rev-parse", "main").strip() == ours

    def test_publish_fails_with_what_the_policy_classifies(
        self, local: Path, other: Path
    ) -> None:
        _publish_from(other, "theirs.md")
        _git_commit(local, "ours.md", "ours\n", "ours")

        with pytest.raises(EngineCommandError) as failure:
            GitCliEngine(local).publish()
        assert push_failure_reason(failure.value.stderr or "") == "non_fast_forward"

    def test_receive_content_returns_what_the_engine_said(
        self, local: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ran: list[tuple[str, ...]] = []

        def run_git(_root: Path, *args: str, **_env: object) -> str:
            ran.append(args)
            return "fetched 2 files\n"

        monkeypatch.setattr(_cli_engine, "run_git", run_git)

        assert GitCliEngine(local).receive_content() == "fetched 2 files\n"
        assert ran == [("lfs", "pull")]

    def test_receive_content_fails_when_the_command_does(
        self, local: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def run_git(_root: Path, *args: str, **_env: object) -> str:
            raise subprocess.CalledProcessError(2, ["git", *args], stderr="no lfs")

        monkeypatch.setattr(_cli_engine, "run_git", run_git)

        with pytest.raises(EngineCommandError) as failure:
            GitCliEngine(local).receive_content()
        assert (failure.value.returncode, failure.value.stderr) == (2, "no lfs")

    def test_every_exchange_command_runs_in_the_engines_environment(
        self, local: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import os

        env = {**os.environ, "MARKER": "1"}
        seen: list[object] = []
        real = subprocess.run

        def run(cmd: list[str], **kwargs: object) -> object:
            seen.append(kwargs.get("env"))
            return real(cmd, **kwargs)  # type: ignore[call-overload]

        engine = GitCliEngine(local, env)
        head = _git_head(local)
        monkeypatch.setattr(subprocess, "run", run)

        engine.current_revision()
        engine.receive()
        engine.counterpart()
        engine.received_revision("origin/main")
        engine.descends(head, head)
        engine.revisions_beyond(head, head)
        engine.advance(head)
        engine.has_unpublished("origin/main")
        engine.publish()

        assert len(seen) >= 9
        assert all(used is env for used in seen)


# A line of three revisions, and one revision that left it at "b".
_LINE: dict[str, tuple[str, ...]] = {
    "a": (),
    "b": ("a",),
    "c": ("b",),
    "d": ("c",),
    "x": ("b",),
}


@pytest.fixture
def no_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any attempt to run a command."""

    def refuse(*args: object, **_kwargs: object) -> None:
        raise AssertionError(f"the policy ran a command: {args}")

    monkeypatch.setattr(subprocess, "run", refuse)


def _strategy(engine: FakeExchange) -> GitWriteStrategy:
    """Return a sync policy that exchanges through *engine*."""
    strategy = GitWriteStrategy(enable_pull=True, enable_push=True, git_lfs=False)
    strategy._exchange = lambda _root, _env=None: engine  # type: ignore[method-assign]
    return strategy


@pytest.mark.usefixtures("no_git")
class TestPullPolicy:
    """The pull classification is policy: it runs over an engine that is not git."""

    @pytest.mark.parametrize("dry_run", [False, True])
    def test_up_to_date_brings_nothing_in(self, tmp_path: Path, dry_run: bool) -> None:
        engine = FakeExchange(_LINE, here="c", there="c")

        result = _strategy(engine)._pull_locked(tmp_path, None, dry_run=dry_run)

        assert (result.applied, result.fast_forward, result.commits_pulled) == (
            True,
            True,
            0,
        )
        assert (result.from_sha, result.to_sha, result.reason) == ("c", "c", None)
        assert engine.calls == ["receive"]

    @pytest.mark.parametrize("dry_run", [False, True])
    def test_only_ahead_stays_where_it_is(self, tmp_path: Path, dry_run: bool) -> None:
        engine = FakeExchange(_LINE, here="d", there="b")

        result = _strategy(engine)._pull_locked(tmp_path, None, dry_run=dry_run)

        assert (result.applied, result.commits_pulled) == (True, 0)
        assert (result.from_sha, result.to_sha) == ("d", "d")
        assert engine.here == "d"

    def test_behind_advances_to_what_was_received(self, tmp_path: Path) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")

        result = _strategy(engine)._pull_locked(tmp_path, None)

        assert (result.applied, result.fast_forward, result.commits_pulled) == (
            True,
            True,
            2,
        )
        assert (result.from_sha, result.to_sha, result.reason) == ("b", "d", None)
        assert engine.calls == ["receive", "advance d"]

    def test_behind_in_a_dry_run_predicts_and_moves_nothing(
        self, tmp_path: Path
    ) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")

        result = _strategy(engine)._pull_locked(tmp_path, None, dry_run=True)

        assert (result.applied, result.fast_forward, result.commits_pulled) == (
            False,
            True,
            2,
        )
        assert (result.to_sha, result.reason) == ("d", None)
        assert engine.here == "b"

    def test_diverged_in_a_dry_run_says_so(self, tmp_path: Path) -> None:
        engine = FakeExchange(_LINE, here="x", there="d")

        result = _strategy(engine)._pull_locked(tmp_path, None, dry_run=True)

        assert (result.applied, result.fast_forward, result.commits_pulled) == (
            False,
            False,
            2,
        )
        assert (result.to_sha, result.reason) == ("d", "diverged")
        assert engine.calls == ["receive"]

    def test_an_engine_that_cannot_tell_is_not_promised_a_fast_forward(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")
        engine.comparable = False

        with caplog.at_level("WARNING", logger="markdown_vault_mcp.git"):
            result = _strategy(engine)._pull_locked(tmp_path, None, dry_run=True)

        assert (result.fast_forward, result.reason) == (False, "diverged")
        assert any(r.msg.startswith("git_merge_base_failed") for r in caplog.records)

    def test_a_count_the_engine_fails_leaves_as_it_always_did(
        self, tmp_path: Path
    ) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")
        engine.countable = False

        with pytest.raises(subprocess.CalledProcessError) as failure:
            _strategy(engine)._pull_locked(tmp_path, None)
        assert (failure.value.returncode, failure.value.stderr) == (128, "cannot count")
        assert engine.here == "b"

    def test_an_unreachable_copy_is_a_failed_receive(self, tmp_path: Path) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")
        engine.reachable = False

        result = _strategy(engine)._pull_locked(tmp_path, None)

        assert (result.applied, result.reason) == (False, "fetch_failed")
        assert (result.from_sha, result.to_sha) == ("b", "b")

    def test_no_line_to_exchange_with_is_no_remote(self, tmp_path: Path) -> None:
        engine = FakeExchange(_LINE, here="b", there=None)

        result = _strategy(engine)._pull_locked(tmp_path, None)

        assert (result.applied, result.reason) == (False, "no_remote")


@pytest.mark.usefixtures("no_git")
class TestPushPolicy:
    """What a push reports is policy too."""

    def test_ahead_publishes_and_counts(self, tmp_path: Path) -> None:
        engine = FakeExchange(_LINE, here="d", there="b")

        result = _strategy(engine)._push_locked(tmp_path)

        assert (result.applied, result.commits_pushed) == (True, 2)
        assert (result.remote_sha_before, result.remote_sha_after) == ("b", "d")
        assert engine.there == "d"

    def test_a_count_the_engine_fails_leaves_as_it_always_did(
        self, tmp_path: Path
    ) -> None:
        engine = FakeExchange(_LINE, here="d", there="b")
        engine.countable = False

        with pytest.raises(subprocess.CalledProcessError) as failure:
            _strategy(engine)._push_locked(tmp_path)
        assert (failure.value.returncode, failure.value.stderr) == (128, "cannot count")
        assert engine.calls == []

    def test_nothing_to_publish_contacts_nobody(self, tmp_path: Path) -> None:
        engine = FakeExchange(_LINE, here="c", there="c")

        result = _strategy(engine)._push_locked(tmp_path)

        assert (result.applied, result.commits_pushed) == (True, 0)
        assert engine.calls == []

    def test_a_copy_that_has_more_is_reported_as_non_fast_forward(
        self, tmp_path: Path
    ) -> None:
        engine = FakeExchange(_LINE, here="x", there="d")

        result = _strategy(engine)._push_locked(tmp_path)

        assert (result.applied, result.reason) == (False, "non_fast_forward")
        assert engine.there == "d"

    def test_no_line_to_exchange_with_is_no_remote(self, tmp_path: Path) -> None:
        engine = FakeExchange(_LINE, here="b", there=None)

        result = _strategy(engine)._push_locked(tmp_path)

        assert (result.applied, result.reason) == (False, "no_remote")
