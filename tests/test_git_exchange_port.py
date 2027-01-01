"""The exchange port: the git command-line engine, and the sync policy over any engine."""

from __future__ import annotations

import datetime
import logging
import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.git import _cli_engine
from markdown_vault_core.git import strategy as strategy_module
from markdown_vault_core.git._cli_engine import GitCliEngine
from markdown_vault_core.git._engine import (
    Conflict,
    EngineCommandError,
    EngineError,
    EngineRefusal,
    Signatory,
    Standing,
    Stored,
    UnrelatedHistory,
)
from markdown_vault_core.git.health import push_failure_reason
from markdown_vault_core.git.types import PullResult
from tests.fixtures.exchange import (
    FakeExchange,
    exchanging_store,
    record_quiescing,
)
from tests.fixtures.exchange_contract import ExchangeContract, ExchangeUnderTest
from tests.fixtures.git import (
    _git_clone,
    _git_commit,
    _git_head,
    _run_git,
    why_not_integrated,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_core.git import GitWriteStrategy
    from markdown_vault_core.git._engine import Integration
    from markdown_vault_core.git.types import PullOutcome
    from tests.fixtures.git import GitRepoPair

_UNKNOWN = "0" * 40
_WHEN = datetime.datetime(2026, 12, 8, 9, 30, 15, tzinfo=datetime.UTC)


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


@pytest.mark.medium
class TestGitCliEngineKeepsTheContract(ExchangeContract):
    """The git command line, on two clones of one remote."""

    @pytest.fixture
    def subject(self, local: Path, other: Path) -> ExchangeUnderTest:
        base = _git_head(local)
        _publish_from(other, "theirs.md")
        return ExchangeUnderTest(
            GitCliEngine(local),
            base,
            record_here=lambda: _git_commit(local, "ours.md", "ours\n", "ours"),
            leave_unreachable=lambda: _run_git(
                local, "remote", "set-url", "origin", str(local / "gone.git")
            ),
            unlink=lambda: _run_git(local, "remote", "remove", "origin"),
        )


@pytest.mark.small
class TestFakeExchangeKeepsTheContract(ExchangeContract):
    """The double the policy is tested on."""

    @pytest.fixture
    def subject(self) -> ExchangeUnderTest:
        engine = FakeExchange({"a": (), "b": ("a",)}, here="a", there="b")

        def set_unreachable() -> None:
            engine.reachable = False

        def unlink() -> None:
            engine.linked = False

        return ExchangeUnderTest(
            engine,
            "a",
            record_here=engine.record_here,
            leave_unreachable=set_unreachable,
            unlink=unlink,
        )


@pytest.mark.medium
class TestCliEngine:
    """Each exchange operation of :class:`GitCliEngine`, against real repositories."""

    def test_current_revision_is_where_the_vault_is(self, local: Path) -> None:
        assert GitCliEngine(local).current_revision() == _git_head(local)

    def test_current_revision_is_none_before_anything_is_recorded(
        self, tmp_path: Path, isolated_git: None
    ) -> None:
        del isolated_git
        _run_git(tmp_path, "init", "-q")
        assert GitCliEngine(tmp_path).current_revision() is None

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

    def test_advance_refuses_on_a_detached_head(self, local: Path, other: Path) -> None:
        engine = GitCliEngine(local)
        before = _git_head(local)
        theirs = _publish_from(other, "theirs.md")
        engine.receive()
        _run_git(local, "checkout", "-q", "--detach")

        with pytest.raises(EngineRefusal, match="not advanced: HEAD is detached"):
            engine.advance(theirs)
        assert _git_head(local) == before
        assert not (local / "theirs.md").exists()

    @pytest.mark.parametrize(
        ("marker", "what"),
        [
            ("rebase-merge", "a rebase"),
            ("rebase-apply", "a rebase"),
            ("MERGE_HEAD", "a merge"),
        ],
    )
    def test_advance_refuses_inside_an_unfinished_operation(
        self, local: Path, other: Path, marker: str, what: str
    ) -> None:
        engine = GitCliEngine(local)
        before = _git_head(local)
        theirs = _publish_from(other, "theirs.md")
        engine.receive()
        (local / ".git" / marker).mkdir()

        with pytest.raises(EngineRefusal, match=f"not advanced: {what} is in progress"):
            engine.advance(theirs)
        assert _git_head(local) == before
        assert (local / ".git" / marker).is_dir()

    def test_advance_outside_a_repository_fails_with_the_engines_account(
        self, tmp_path: Path, isolated_git: None
    ) -> None:
        del isolated_git
        with pytest.raises(EngineCommandError) as failure:
            GitCliEngine(tmp_path).advance("a")
        assert not isinstance(failure.value, EngineRefusal)
        assert "not a git repository" in (failure.value.stderr or "")

    def test_has_unpublished_sees_a_revision_the_other_copy_lacks(
        self, local: Path
    ) -> None:
        engine = GitCliEngine(local)
        assert engine.has_unpublished("origin/main") is False
        _git_commit(local, "ours.md", "ours\n", "ours")
        assert engine.has_unpublished("origin/main") is True

    def test_a_line_with_no_revision_yet_lacks_every_revision(
        self, local: Path
    ) -> None:
        assert GitCliEngine(local).has_unpublished("origin/absent") is True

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
        assert push_failure_reason(failure.value.stderr or "") == "remote_has_newer"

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
        # The look for another process's unfinished operation reads the git
        # directory in the server's own environment, as it does for a
        # recording: it is no exchange command.
        monkeypatch.setattr(
            _cli_engine, "_recording_base", lambda *_a: (head, local, local)
        )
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


_SERVER = Signatory("The Server", "server@example.test")


def _diverge(local: Path, other: Path, change: Callable[[Path, str], None]) -> None:
    """Let *change* make its ``"theirs"`` in *other* and its ``"ours"`` in *local*."""
    change(other, "theirs")
    _run_git(other, "add", "-A")
    _run_git(other, "commit", "-qm", "theirs")
    _run_git(other, "push", "-q", "origin", "main")
    change(local, "ours")
    _run_git(local, "add", "-A")
    _run_git(local, "commit", "-qm", "ours")


def _integrate(local: Path) -> Integration:
    """Receive, and integrate what was received into where *local* is."""
    engine = GitCliEngine(local)
    engine.receive()
    theirs = engine.received_revision("origin/main")
    assert theirs is not None
    return engine.integrate(_git_head(local), theirs)


def _seed(local: Path, files: dict[str, bytes]) -> None:
    """Record *files* in *local* and publish them, as the common ancestor."""
    for name, data in files.items():
        (local / name).write_bytes(data)
    _run_git(local, "add", "-A")
    _run_git(local, "commit", "-qm", "seed", "--allow-empty")
    _run_git(local, "push", "-q", "origin", "main")


def _edit(name: str, binary: bool = False) -> Callable[[Path, str], None]:
    """Return a change that writes the side's own bytes to *name*."""

    def change(clone: Path, side: str) -> None:
        (clone / name).write_bytes((b"\x00" if binary else b"") + side.encode())

    return change


def _edit_or_remove(remover: str) -> Callable[[Path, str], None]:
    """Return a change in which *remover* removes ``note.md`` and the other edits it."""

    def change(clone: Path, side: str) -> None:
        if side == remover:
            (clone / "note.md").unlink()
        else:
            (clone / "note.md").write_text(f"{side}\n")

    return change


def _rename_apart(clone: Path, side: str) -> None:
    _run_git(clone, "mv", "note.md", f"{side}.md")


def _rename_or_remove(clone: Path, side: str) -> None:
    if side == "theirs":
        _run_git(clone, "mv", "note.md", "renamed.md")
    else:
        (clone / "note.md").unlink()


def _file_or_folder(clone: Path, side: str) -> None:
    if side == "theirs":
        (clone / "place").write_text("a file\n")
    else:
        (clone / "place").mkdir()
        (clone / "place" / "inside.md").write_text("in a folder\n")


def _link_or_file(clone: Path, side: str) -> None:
    if side == "theirs":
        (clone / "place").symlink_to("note.md")
    else:
        (clone / "place").write_text("a file\n")


def _present(conflict: Conflict) -> tuple[bool, bool, bool]:
    """Return which of the three sides *conflict* names."""
    return (
        conflict.ancestor is not None,
        conflict.here is not None,
        conflict.there is not None,
    )


@pytest.mark.medium
class TestCliIntegration:
    """Integrating two revisions and recording the result, against real repositories."""

    @pytest.fixture
    def diverged(self, local: Path, other: Path) -> Path:
        """*local*, with a line of its own beside one the other copy published."""
        _publish_from(other, "theirs.md")
        _git_commit(local, "ours.md", "ours\n", "ours")
        return local

    def test_a_clean_integration_has_no_conflicts_and_touches_nothing(
        self, diverged: Path
    ) -> None:
        GitCliEngine(diverged).receive()
        before = (_git_head(diverged), _run_git(diverged, "for-each-ref"))

        integration = _integrate(diverged)

        assert integration.conflicts == ()
        assert (_git_head(diverged), _run_git(diverged, "for-each-ref")) == before
        assert _run_git(diverged, "status", "--porcelain") == ""
        assert not (diverged / "theirs.md").exists()

    @pytest.mark.parametrize(
        ("seed", "change", "sides"),
        [
            ({"note.md": b"base\n"}, _edit("note.md"), (True, True, True)),
            ({"data.bin": b"\x00base"}, _edit("data.bin", True), (True, True, True)),
            ({}, _edit("new.md"), (False, True, True)),
        ],
        ids=["text", "binary", "both-added"],
    )
    def test_two_versions_of_one_file_conflict_as_contents(
        self,
        local: Path,
        other: Path,
        seed: dict[str, bytes],
        change: Callable[[Path, str], None],
        sides: tuple[bool, bool, bool],
    ) -> None:
        _seed(local, seed)
        _run_git(other, "pull", "-q")
        _diverge(local, other, change)

        (conflict,) = _integrate(local).conflicts

        assert conflict.kind == "contents"
        assert _present(conflict) == sides
        engine = GitCliEngine(local)
        assert conflict.here is not None and conflict.there is not None
        assert engine.read_object(conflict.here.object_id).endswith(b"ours")
        assert engine.read_object(conflict.there.object_id).endswith(b"theirs")
        assert conflict.here.mode == "100644"
        assert "CONFLICT" in conflict.description

    @pytest.mark.parametrize(
        ("remover", "sides"),
        [("theirs", (True, True, False)), ("ours", (True, False, True))],
    )
    def test_a_file_one_side_removed_conflicts_as_removed(
        self, local: Path, other: Path, remover: str, sides: tuple[bool, bool, bool]
    ) -> None:
        _seed(local, {"note.md": b"base\n"})
        _run_git(other, "pull", "-q")
        _diverge(local, other, _edit_or_remove(remover))

        (conflict,) = _integrate(local).conflicts

        assert (conflict.path, conflict.kind) == ("note.md", "removed")
        assert _present(conflict) == sides

    @pytest.mark.parametrize(
        ("change", "paths"),
        [
            (_rename_apart, {"note.md", "ours.md", "theirs.md"}),
            (_rename_or_remove, {"note.md", "renamed.md"}),
            (_file_or_folder, {"place"}),
            (_link_or_file, {"place"}),
        ],
        ids=["renamed-apart", "renamed-or-removed", "file-or-folder", "link-or-file"],
    )
    def test_every_other_conflict_is_other_with_the_engines_account(
        self,
        local: Path,
        other: Path,
        change: Callable[[Path, str], None],
        paths: set[str],
    ) -> None:
        _seed(local, {"note.md": b"one\ntwo\nthree\nfour\nfive\n"})
        _run_git(other, "pull", "-q")
        _diverge(local, other, change)

        conflicts = _integrate(local).conflicts

        assert {conflict.kind for conflict in conflicts} == {"other"}
        assert paths <= {conflict.path for conflict in conflicts}
        assert all("CONFLICT" in conflict.description for conflict in conflicts)

    def test_a_revision_it_does_not_hold_is_a_failure_not_a_conflict(
        self, local: Path
    ) -> None:
        with pytest.raises(EngineCommandError) as failure:
            GitCliEngine(local).integrate(_git_head(local), _UNKNOWN)
        assert not isinstance(failure.value, EngineRefusal)
        assert "not something we can merge" in (failure.value.stderr or "")

    def test_histories_with_nothing_in_common_are_refused_as_unrelated(
        self, local: Path
    ) -> None:
        """Told apart by exit status, not by what git says (#1313)."""
        here = _git_head(local)
        _run_git(local, "checkout", "-q", "--orphan", "apart")
        apart = _git_commit(local, "apart.md", "apart\n", "apart")
        _run_git(local, "checkout", "-q", "main")
        git = ["git", "-C", str(local)]
        merged = subprocess.run(
            [*git, "merge-tree", "--write-tree", "-z", here, apart],
            capture_output=True,
            check=False,
        )
        base = subprocess.run(
            [*git, "merge-base", here, apart], capture_output=True, check=False
        )
        assert (merged.returncode, merged.stdout) == (128, b"")
        assert (base.returncode, base.stdout, base.stderr) == (1, b"", b"")

        with pytest.raises(UnrelatedHistory, match="unrelated histories"):
            GitCliEngine(local).integrate(here, apart)
        assert _git_head(local) == here

    def test_a_git_too_old_to_integrate_names_the_version_it_needs(
        self, local: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = subprocess.run

        def run(cmd: list[str], **kwargs: object) -> object:
            if "merge-tree" not in cmd:
                return real(cmd, **kwargs)  # type: ignore[call-overload]
            usage = b"usage: git merge-tree <base-tree> <branch1> <branch2>\n"
            return subprocess.CompletedProcess(cmd, 129, b"", usage)

        monkeypatch.setattr(subprocess, "run", run)

        with pytest.raises(EngineRefusal, match=r"needs git 2\.38 or later"):
            GitCliEngine(local).integrate(_git_head(local), _git_head(local))

    def test_a_listing_it_cannot_read_is_a_failure(
        self, local: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = subprocess.run

        def run(cmd: list[str], **kwargs: object) -> object:
            if "merge-tree" not in cmd:
                return real(cmd, **kwargs)  # type: ignore[call-overload]
            return subprocess.CompletedProcess(cmd, 1, b"tree\0\0several\0", b"")

        monkeypatch.setattr(subprocess, "run", run)

        with pytest.raises(EngineError, match="unreadable merge listing"):
            GitCliEngine(local).integrate(_git_head(local), _git_head(local))

    def test_a_listing_cut_short_is_a_failure(
        self, local: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = subprocess.run

        def run(cmd: list[str], **kwargs: object) -> object:
            if "merge-tree" not in cmd:
                return real(cmd, **kwargs)  # type: ignore[call-overload]
            cut = b"tree\x00100644 abc 1\tnote.md"
            return subprocess.CompletedProcess(cmd, 1, cut, b"")

        monkeypatch.setattr(subprocess, "run", run)

        conflicts = GitCliEngine(local).integrate("a", "b").conflicts

        assert [(conflict.path, conflict.kind) for conflict in conflicts] == [
            ("note.md", "other")
        ]

    def test_outside_a_repository_it_fails_with_the_engines_account(
        self, tmp_path: Path, isolated_git: None
    ) -> None:
        del isolated_git
        with pytest.raises(EngineCommandError) as failure:
            GitCliEngine(tmp_path).integrate("a", "b")
        assert not isinstance(failure.value, EngineRefusal)
        assert "not a git repository" in (failure.value.stderr or "")

    def test_it_refuses_on_a_detached_head(self, diverged: Path) -> None:
        _run_git(diverged, "checkout", "-q", "--detach")
        with pytest.raises(EngineRefusal, match="not integrated: HEAD is detached"):
            _integrate(diverged)

    @pytest.mark.parametrize(
        ("marker", "what"), [("rebase-merge", "a rebase"), ("MERGE_HEAD", "a merge")]
    )
    def test_it_refuses_inside_an_unfinished_operation(
        self, diverged: Path, marker: str, what: str
    ) -> None:
        integration = _integrate(diverged)
        (diverged / ".git" / marker).mkdir()

        with pytest.raises(EngineRefusal, match=f"not integrated: {what}"):
            _integrate(diverged)
        with pytest.raises(EngineRefusal, match=f"not integrated: {what}"):
            GitCliEngine(diverged).record_integration(integration, "merge", _SERVER)

    def test_the_recorded_revision_keeps_both_lines_and_moves_nothing(
        self, diverged: Path
    ) -> None:
        ours = _git_head(diverged)
        integration = _integrate(diverged)
        theirs = _run_git(diverged, "rev-parse", "origin/main").strip()

        merged = GitCliEngine(diverged).record_integration(
            integration, "merge: both", _SERVER, Signatory("An Author", "a@x.test")
        )

        shown = _run_git(diverged, "log", "-1", "--format=%P|%an <%ae>|%cn <%ce>|%s")
        assert _git_head(diverged) == ours
        described = _run_git(
            diverged, "log", "-1", "--format=%P|%an <%ae>|%cn <%ce>|%s|%G?", merged
        )
        assert described.strip() == (
            f"{ours} {theirs}|An Author <a@x.test>|"
            "The Server <server@example.test>|merge: both|N"
        )
        assert shown != described
        assert _run_git(diverged, "ls-tree", "--name-only", merged).split() == [
            "README.md",
            "ours.md",
            "theirs.md",
        ]

    def test_the_committer_is_the_author_when_none_is_named(
        self, diverged: Path
    ) -> None:
        engine = GitCliEngine(diverged, {**os.environ, "GIT_AUTHOR_NAME": "Env"})

        merged = engine.record_integration(_integrate(diverged), "merge", _SERVER)

        names = _run_git(diverged, "log", "-1", "--format=%an|%cn", merged)
        assert names.strip() == "The Server|The Server"

    def test_it_signs_when_the_repository_signs_its_commits(
        self, diverged: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        integration = _integrate(diverged)
        _run_git(diverged, "config", "commit.gpgsign", "true")
        _run_git(diverged, "config", "gpg.program", "false")
        ran: list[list[str]] = []
        real = subprocess.run

        def run(cmd: list[str], **kwargs: object) -> object:
            ran.append(cmd)
            return real(cmd, **kwargs)  # type: ignore[call-overload]

        monkeypatch.setattr(subprocess, "run", run)

        with pytest.raises(EngineCommandError):
            GitCliEngine(diverged).record_integration(integration, "merge", _SERVER)

        (recording,) = [cmd for cmd in ran if "commit-tree" in cmd]
        assert "-S" in recording

    def test_no_commit_hook_runs(self, diverged: Path) -> None:
        hooks = diverged / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        for name in ("pre-commit", "commit-msg", "pre-merge-commit", "pre-rebase"):
            (hooks / name).write_text("#!/bin/sh\necho ran >> hook-ran\nexit 1\n")
            (hooks / name).chmod(0o755)
        # The one hook the advance does run shows hooks are live here.
        (hooks / "post-merge").write_text("#!/bin/sh\necho ran >> post-merge-ran\n")
        (hooks / "post-merge").chmod(0o755)
        engine = GitCliEngine(diverged)

        merged = engine.record_integration(_integrate(diverged), "merge", _SERVER)
        engine.advance(merged)

        assert _git_head(diverged) == merged
        assert not (diverged / "hook-ran").exists()
        assert (diverged / "post-merge-ran").read_text() == "ran\n"

    def test_a_conflict_needs_something_to_stand_at_its_path(
        self, local: Path, other: Path
    ) -> None:
        _diverge(local, other, _edit("README.md"))
        integration = _integrate(local)

        with pytest.raises(EngineRefusal, match=r"README\.md is in conflict"):
            GitCliEngine(local).record_integration(integration, "merge", _SERVER)

    def test_what_the_policy_decided_stands_in_the_recorded_revision(
        self, local: Path, other: Path
    ) -> None:
        _seed(local, {"note.md": b"base\n", "data.bin": b"\x00base", "gone.md": b"x\n"})
        _run_git(other, "pull", "-q")

        def change(clone: Path, side: str) -> None:
            _edit("note.md")(clone, side)
            _edit("data.bin", binary=True)(clone, side)
            if side == "theirs":
                (clone / "gone.md").unlink()
            else:
                (clone / "gone.md").write_text("ours\n")

        _diverge(local, other, change)
        integration = _integrate(local)
        before = _git_head(local)
        engine = GitCliEngine(local)
        by_path = {conflict.path: conflict for conflict in integration.conflicts}
        ours = by_path["data.bin"].here
        assert ours is not None

        merged = engine.record_integration(
            integration,
            "merge: resolved",
            _SERVER,
            resolved=[
                *(Standing(path, conflict.there) for path, conflict in by_path.items()),
                Standing("data.ours.bin", ours),
                Standing("note.ours.md", content=b"kept\n"),
            ],
        )

        def held(path: str) -> str:
            return _run_git(local, "show", f"{merged}:{path}")

        assert (held("note.md"), held("note.ours.md")) == ("theirs", "kept\n")
        assert (held("data.bin"), held("data.ours.bin")) == ("\x00theirs", "\x00ours")
        assert "gone.md" not in _run_git(local, "ls-tree", "--name-only", merged)
        assert _git_head(local) == before
        assert _run_git(local, "status", "--porcelain") == ""
        assert not list((local / ".git").glob("record-index-*"))

    def test_a_stored_object_keeps_its_mode(self) -> None:
        stored = Stored("0" * 40, "100755")
        assert _cli_engine._standing("unused", Standing("run.sh", stored)) == (
            f"100755 {'0' * 40}"
        )


# A line of three revisions, and one revision that left it at "b".
_LINE: dict[str, tuple[str, ...]] = {
    "a": (),
    "b": ("a",),
    "c": ("b",),
    "d": ("c",),
    "x": ("b",),
}


@pytest.mark.small
class TestPullPolicy:
    """The pull classification is policy: it runs over an engine that is not git."""

    @pytest.mark.parametrize("dry_run", [False, True])
    def test_up_to_date_brings_nothing_in(self, dry_run: bool) -> None:
        engine = FakeExchange(_LINE, here="c", there="c")

        result = exchanging_store(engine).force_pull(dry_run=dry_run)

        assert (result.applied, result.outcome, result.revisions_received) == (
            True,
            "up_to_date",
            0,
        )
        assert (result.revision_before, result.revision_after) == ("c", "c")
        assert engine.calls == ["receive"]

    @pytest.mark.parametrize("dry_run", [False, True])
    def test_only_ahead_stays_where_it_is(self, dry_run: bool) -> None:
        engine = FakeExchange(_LINE, here="d", there="b")

        result = exchanging_store(engine).force_pull(dry_run=dry_run)

        assert (result.applied, result.revisions_received) == (True, 0)
        assert result.outcome == "up_to_date"
        assert (result.revision_before, result.revision_after) == ("d", "d")
        assert engine.here == "d"

    def test_behind_advances_to_what_was_received(self) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")

        result = exchanging_store(engine).force_pull()

        assert (result.applied, result.outcome, result.revisions_received) == (
            True,
            "advanced",
            2,
        )
        assert (result.revision_before, result.revision_after) == ("b", "d")
        assert engine.calls == ["receive", "advance d"]

    @pytest.mark.parametrize(
        ("timer_driven", "level"),
        [(False, logging.WARNING), (True, logging.DEBUG)],
        ids=["caused", "timer"],
    )
    def test_behind_where_the_engine_refuses_to_advance_is_final(
        self,
        caplog: pytest.LogCaptureFixture,
        timer_driven: bool,
        level: int,
    ) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")
        engine.unfinished_operation = True

        with caplog.at_level("DEBUG", logger="markdown_vault_core.git"):
            advanced = exchanging_store(engine).sync_once(
                engine.root, timer_driven=timer_driven
            )

        assert not advanced
        assert engine.here == "b"
        # Refused is final for this pull: the two lines are not integrated.
        assert engine.calls == ["receive", "advance d"]
        (line,) = [r for r in caplog.records if "git_integration_failed" in r.msg]
        assert line.levelno == level
        assert "not advanced: a rebase is in progress" in line.getMessage()

    def test_a_refused_advance_is_told_to_the_one_who_asked(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")
        engine.unfinished_operation = True

        with caplog.at_level("WARNING", logger="markdown_vault_core.git"):
            result = exchanging_store(engine).force_pull()

        assert result == PullResult.head_unchanged_failure("b", "not_combined")
        assert why_not_integrated(caplog) == "not advanced: a rebase is in progress"

    @pytest.mark.parametrize(("here", "there"), [("c", "c"), ("d", "b")])
    def test_nothing_to_bring_in_asks_the_engine_to_move_nothing(
        self, here: str, there: str
    ) -> None:
        engine = FakeExchange(_LINE, here=here, there=there)
        engine.unfinished_operation = True

        result = exchanging_store(engine).force_pull()

        assert (result.applied, result.revisions_received) == (True, 0)
        assert engine.calls == ["receive"]

    def test_behind_in_a_dry_run_is_not_refused(self) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")
        engine.unfinished_operation = True

        result = exchanging_store(engine).force_pull(dry_run=True)

        assert (result.applied, result.outcome) == (False, "would_advance")
        assert engine.calls == ["receive"]

    def test_behind_in_a_dry_run_predicts_and_moves_nothing(self) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")

        result = exchanging_store(engine).force_pull(dry_run=True)

        assert (result.applied, result.revisions_received) == (False, 2)
        assert (result.revision_after, result.outcome) == ("d", "would_advance")
        assert engine.here == "b"

    def test_diverged_in_a_dry_run_says_so(self) -> None:
        engine = FakeExchange(_LINE, here="x", there="d")

        result = exchanging_store(engine).force_pull(dry_run=True)

        assert (result.applied, result.revisions_received) == (False, 2)
        assert (result.revision_after, result.outcome) == ("d", "would_merge")
        assert engine.calls == ["receive"]

    def test_an_engine_that_cannot_tell_is_not_promised_a_fast_forward(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")
        engine.comparable = False

        with caplog.at_level("WARNING", logger="markdown_vault_core.git"):
            result = exchanging_store(engine).force_pull(dry_run=True)

        assert result.outcome == "would_merge"
        lines = [r for r in caplog.records if "git_merge_base_failed" in r.msg]
        assert lines
        assert all(r.getMessage().endswith("stderr=cannot tell why") for r in lines)

    def test_a_count_that_is_no_number_is_logged_as_none(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")
        engine.count_failure = EngineError("not-a-number")

        with caplog.at_level("WARNING", logger="markdown_vault_core.git"):
            result = exchanging_store(engine).force_pull()

        assert (result.outcome, result.revisions_received) == ("advanced", 0)
        assert engine.here == "d"
        (line,) = caplog.records
        assert line.msg.startswith("git_rev_list_count_parse_failed")
        assert "raw_count='not-a-number'" in line.getMessage()

    def test_a_line_with_no_revision_yet_brings_nothing_in(self) -> None:
        engine = FakeExchange(_LINE, here="b", there=None)

        result = exchanging_store(engine).force_pull()

        # The other copy was reached and is empty, which is not no_remote (#2771).
        assert (result.applied, result.outcome, result.revisions_received) == (
            True,
            "up_to_date",
            0,
        )
        assert (result.revision_before, result.revision_after) == ("b", "b")
        assert engine.calls == ["receive"]

    def test_a_count_the_engine_fails_leaves_as_it_always_did(self) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")
        engine.count_failure = EngineCommandError(("count",), 128, "cannot count")

        with pytest.raises(subprocess.CalledProcessError) as failure:
            exchanging_store(engine).force_pull()
        assert (failure.value.returncode, failure.value.stderr) == (128, "cannot count")
        assert engine.here == "b"

    def test_an_unreachable_copy_is_a_failed_receive(self) -> None:
        engine = FakeExchange(_LINE, here="b", there="d")
        engine.reachable = False

        result = exchanging_store(engine).force_pull()

        assert (result.applied, result.outcome) == (False, "remote_unreachable")
        assert (result.revision_before, result.revision_after) == ("b", "b")

    def test_no_line_to_exchange_with_is_no_remote(self) -> None:
        engine = FakeExchange(_LINE, here="b", there=None, linked=False)

        result = exchanging_store(engine).force_pull()

        assert (result.applied, result.outcome) == (False, "no_remote")


@pytest.mark.small
class TestPullHoldsWritesBack:
    """A pull lets no write land between the last one recorded and the merge (#571)."""

    @pytest.mark.parametrize(
        "pull",
        [
            lambda store, _root: store.force_pull(),
            lambda store, root: store.sync_once(root),
        ],
        ids=["force_pull", "sync_once"],
    )
    def test_waiting_writes_are_recorded_before_anything_is_received(
        self, pull: Callable[[GitWriteStrategy, Path], object]
    ) -> None:
        engine = FakeExchange(_LINE, here="a", there="b")
        store = exchanging_store(engine)
        record_quiescing(store, engine.calls)

        pull(store, engine.root)

        assert engine.calls == ["pause", "drain", "receive", "advance b", "resume"]

    def test_a_dry_run_holds_no_write_back(self) -> None:
        engine = FakeExchange(_LINE, here="a", there="b")
        store = exchanging_store(engine)
        record_quiescing(store, engine.calls)

        store.force_pull(dry_run=True)

        assert engine.calls == ["receive"]

    def test_writes_that_will_not_drain_do_not_stop_the_pull(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        engine = FakeExchange(_LINE, here="a", there="b")
        store = exchanging_store(engine)
        record_quiescing(store, engine.calls, drained=False)

        with caplog.at_level("WARNING", logger="markdown_vault_core.git"):
            result = store.force_pull()

        assert (result.applied, engine.here) == (True, "b")
        assert caplog.messages == [
            "git_write_queue_drain_incomplete action=proceed_anyway"
        ]


@pytest.mark.small
class TestContentKeptApart:
    """Fetching large-file content never fails the pull that asked for it."""

    def test_a_fetch_is_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        engine = FakeExchange(_LINE, here="a", there="b")
        store = exchanging_store(engine, git_lfs=True)

        with caplog.at_level("INFO", logger="markdown_vault_core.git"):
            store.force_pull()

        assert "git_lfs_pull_succeeded" in caplog.messages

    @pytest.mark.parametrize(
        ("failure", "logged"),
        [
            (
                EngineCommandError(("receive_content",), 2, "error: no\n  object\n"),
                "git_lfs_pull_failed command=('receive_content',) returncode=2 "
                "error=error: no object",
            ),
            (
                FileNotFoundError("git"),
                "git_lfs_pull_failed reason=git_not_found_on_path",
            ),
        ],
        ids=["command-failed", "no-git"],
    )
    def test_a_failure_is_logged_and_the_pull_stands(
        self, caplog: pytest.LogCaptureFixture, failure: Exception, logged: str
    ) -> None:
        engine = FakeExchange(_LINE, here="a", there="b")
        engine.content_failure = failure
        store = exchanging_store(engine, git_lfs=True)

        with caplog.at_level("ERROR", logger="markdown_vault_core.git"):
            result = store.force_pull()

        assert (result.applied, result.outcome) == (True, "advanced")
        assert caplog.messages == [logged]


@pytest.mark.small
class TestPushPolicy:
    """What a push reports is policy too."""

    def test_ahead_publishes_and_counts(self) -> None:
        engine = FakeExchange(_LINE, here="d", there="b")

        result = exchanging_store(engine).force_push()

        assert (result.applied, result.revisions_published) == (True, 2)
        assert (result.remote_revision_before, result.remote_revision_after) == (
            "b",
            "d",
        )
        assert engine.there == "d"

    def test_a_count_the_engine_fails_leaves_as_it_always_did(self) -> None:
        engine = FakeExchange(_LINE, here="d", there="b")
        engine.count_failure = EngineCommandError(("count",), 128, "cannot count")

        with pytest.raises(subprocess.CalledProcessError) as failure:
            exchanging_store(engine).force_push()
        assert (failure.value.returncode, failure.value.stderr) == (128, "cannot count")
        assert engine.calls == []

    def test_a_count_that_is_no_number_is_logged_as_none(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        engine = FakeExchange(_LINE, here="d", there="b")
        engine.count_failure = EngineError("not-a-number")

        with caplog.at_level("WARNING", logger="markdown_vault_core.git"):
            result = exchanging_store(engine).force_push()

        assert (result.outcome, result.revisions_published) == ("published", 0)
        assert engine.there == "d"
        (line,) = caplog.records
        assert line.msg.startswith("git_rev_list_count_parse_failed")
        assert "raw_count='not-a-number'" in line.getMessage()

    @pytest.mark.parametrize(
        ("enable_push", "there"), [(True, "d"), (False, "b")], ids=["on", "off"]
    )
    def test_a_retry_publishes_what_is_pending_where_pushing_is_on(
        self, enable_push: bool, there: str
    ) -> None:
        """What the pull loop and a webhook delivery end with (#957, #2506)."""
        engine = FakeExchange(_LINE, here="d", there="b")
        store = exchanging_store(engine, enable_push=enable_push, push_delay_s=0)
        # A recorded write asks for this; the store has no public way to.
        store._push_scheduler.schedule_push()

        store.retry_pending_push()

        assert engine.there == there

    def test_a_retry_that_fails_says_so_at_debug_only(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """It runs without anybody asking, so a warning would repeat (#1330)."""
        engine = FakeExchange(_LINE, here="d", there="b")
        store = exchanging_store(engine, push_delay_s=0)
        store._push_scheduler.schedule_push()
        engine.reachable = False

        with caplog.at_level("DEBUG", logger="markdown_vault_core.git.push_scheduler"):
            store.retry_pending_push()

        (line,) = [r for r in caplog.records if r.msg.startswith("git_push_failed")]
        assert line.levelname == "DEBUG"
        assert engine.there == "b"

    def test_a_dry_run_is_not_previewable(self) -> None:
        engine = FakeExchange(_LINE, here="d", there="b")

        result = exchanging_store(engine).force_push(dry_run=True)

        assert (result.applied, result.outcome, result.revisions_published) == (
            False,
            "not_previewable",
            0,
        )
        assert (result.remote_revision_before, result.remote_revision_after) == (
            "b",
            "b",
        )
        assert "dry_run false" in (result.hint or "")
        assert engine.calls == []

    def test_a_push_the_other_copy_does_not_take_is_failed(self) -> None:
        engine = FakeExchange(_LINE, here="d", there="b")
        engine.publish_failure = EngineCommandError(("publish",), 128, "host away")

        result = exchanging_store(engine).force_push()

        assert (result.applied, result.outcome, result.revisions_published) == (
            False,
            "failed",
            0,
        )
        assert engine.there == "b"
        # The hint is the server's sentence; what the engine said is not in it.
        assert (result.hint or "").startswith("The remote did not accept the push")
        assert "host away" not in (result.hint or "")

    def test_what_the_other_copy_said_reaches_the_log_and_not_the_result(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An operator reads the words, on one line; a caller never does (#2502)."""
        engine = FakeExchange(_LINE, here="d", there="b")
        engine.publish_failure = EngineCommandError(
            ("publish",), 1, "remote: policy says no\nTo /srv/vault\n"
        )

        with caplog.at_level(logging.ERROR, logger="markdown_vault_core.git"):
            result = exchanging_store(engine).force_push()

        failed, unsynced = (record.getMessage() for record in caplog.records)
        words = "remote: policy says no To /srv/vault"
        assert failed == f"git_push_failed strategy=force_push error={words}"
        assert unsynced.startswith("git_remote_unsynced kind=push reason=push_failed ")
        assert unsynced.endswith(f"cause={words}")
        assert "policy" not in repr(result)

    def test_a_copy_that_has_more_is_explained_to_the_operator(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The cause says what will bring the revisions in, not what git said."""
        engine = FakeExchange(_LINE, here="x", there="d")

        with caplog.at_level(logging.ERROR, logger="markdown_vault_core.git"):
            exchanging_store(engine).force_push()

        (line,) = [record.getMessage() for record in caplog.records]
        assert line == (
            "git_remote_unsynced kind=push reason=non_fast_forward "
            "detail=writes_not_reaching_remote "
            "cause=The remote has commits this clone has not received, so it "
            "rejected the push. The periodic pull merges them in and then "
            "retries a push that a write left pending, and so does a webhook "
            "delivery; with neither, they arrive when a client calls the "
            "sync_now tool, and with pulling disabled only by a merge made "
            "in this clone by hand."
        )

    def test_nothing_to_publish_contacts_nobody(self) -> None:
        engine = FakeExchange(_LINE, here="c", there="c")

        result = exchanging_store(engine).force_push()

        assert (result.applied, result.outcome) == (True, "nothing_to_publish")
        assert result.revisions_published == 0
        assert (result.remote_revision_before, result.remote_revision_after) == (
            "c",
            "c",
        )
        assert engine.calls == []

    def test_a_copy_that_has_more_is_reported_as_remote_has_newer(self) -> None:
        engine = FakeExchange(_LINE, here="x", there="d")

        result = exchanging_store(engine).force_push()

        assert (result.applied, result.outcome) == (False, "remote_has_newer")
        assert engine.there == "d"

    def test_no_line_to_exchange_with_is_no_remote(self) -> None:
        engine = FakeExchange(_LINE, here="b", there=None, linked=False)

        result = exchanging_store(engine).force_push()

        assert (result.applied, result.outcome) == (False, "no_remote")
        assert "Tell the user" in (result.hint or "")
        assert engine.calls == []


@pytest.mark.small
class TestDivergedPullPolicy:
    """What a diverged pull does is policy: it runs over an engine that is not git."""

    def test_two_lines_without_conflict_are_merged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        engine = FakeExchange(_LINE, here="x", there="d")
        strategy = exchanging_store(
            engine, commit_name=_SERVER.name, commit_email=_SERVER.email
        )

        with caplog.at_level("INFO", logger="markdown_vault_core.git"):
            result = strategy.force_pull()

        assert result == PullResult(
            applied=True,
            revisions_received=2,
            revision_before="x",
            revision_after="x+d",
            outcome="merged",
        )
        assert engine.here == "x+d"
        assert engine.calls == [
            "receive",
            "integrate x d",
            "record_integration x+d",
            "advance x+d",
        ]
        assert engine.recorded == [
            (
                "merge: 2 revisions from the other copy",
                _SERVER,
            )
        ]
        assert any(r.msg.startswith("git_pull_merged") for r in caplog.records)

    def test_one_received_revision_is_counted_in_the_singular(self) -> None:
        engine = FakeExchange(_LINE, here="x", there="c")

        result = exchanging_store(engine).force_pull()

        assert (result.outcome, result.revisions_received) == ("merged", 1)
        assert engine.recorded[0][0] == "merge: 1 revision from the other copy"

    def test_the_content_kept_apart_is_fetched_after_the_vault_moved(self) -> None:
        engine = FakeExchange(_LINE, here="x", there="d")
        exchanging_store(engine, git_lfs=True).force_pull()

        assert engine.calls[-2:] == ["advance x+d", "receive_content"]

    def test_the_other_copy_stands_and_this_copy_is_kept(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr(strategy_module, "_now", lambda: _WHEN)
        ours, theirs = Stored("ours", "100644"), Stored("theirs", "100644")
        engine = FakeExchange(_LINE, here="x", there="d")
        engine.conflicts = (
            Conflict("img/a.png", "contents", None, ours, theirs),
            Conflict("gone.bin", "removed", ours, ours, None),
            Conflict("back.bin", "removed", ours, None, theirs),
        )
        engine.held = {("d", "img/a.conflict-mcp-20261208-093015.png")}
        strategy = exchanging_store(
            engine, commit_name=_SERVER.name, commit_email=_SERVER.email
        )

        with caplog.at_level("INFO", logger="markdown_vault_core.git"):
            result = strategy.force_pull()

        kept = ("img/a.conflict-mcp-20261208-093015-2.png",)
        kept += ("gone.conflict-mcp-20261208-093015.bin",)
        assert result == PullResult(
            applied=True,
            revisions_received=2,
            revision_before="x",
            revision_after="x+d",
            outcome="conflicts_kept",
            conflict_files=kept,
        )
        assert engine.resolved == [
            (
                Standing("img/a.png", theirs),
                Standing(kept[0], ours),
                Standing("gone.bin"),
                Standing(kept[1], ours),
                Standing("back.bin", theirs),
            )
        ]
        assert engine.recorded == [
            (
                "conflict: saved 2 MCP version(s) for manual reconciliation\n\n"
                + ", ".join(kept),
                _SERVER,
            )
        ]
        assert engine.here == "x+d"
        warned = [
            r for r in caplog.records if r.msg.startswith("git_conflict_resolved")
        ]
        assert [(r.levelno, r.args[1]) for r in warned] == [  # type: ignore[index]
            (logging.WARNING, kept[0]),
            (logging.WARNING, kept[1]),
        ]
        (summary,) = [
            r for r in caplog.records if r.msg.startswith("git_pull_conflicts_resolved")
        ]
        assert summary.getMessage().endswith("received=2 conflict_files=2")

    def test_a_conflict_that_keeps_nothing_is_a_plain_merge(self) -> None:
        theirs = Stored("theirs", "100644")
        engine = FakeExchange(_LINE, here="x", there="d")
        engine.conflicts = (Conflict("back.md", "removed", theirs, None, theirs),)

        result = exchanging_store(engine).force_pull()

        assert (result.outcome, result.conflict_files) == ("merged", ())
        assert engine.resolved == [(Standing("back.md", theirs),)]
        assert engine.recorded[0][0] == "merge: 2 revisions from the other copy"

    def test_a_conflict_the_policy_does_not_decide_records_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        ours, theirs = Stored("ours", "100644"), Stored("theirs", "100644")
        engine = FakeExchange(_LINE, here="x", there="d")
        engine.conflicts = (
            Conflict("note.png", "contents", None, ours, theirs),
            Conflict("a.md", "other", ours, None, None, "renamed on both sides"),
        )

        with caplog.at_level("DEBUG", logger="markdown_vault_core.git"):
            result = exchanging_store(engine).force_pull()

        assert result == PullResult.head_unchanged_failure("x", "not_combined")
        assert engine.calls == ["receive", "integrate x d"]
        assert (engine.here, engine.resolved) == ("x", [])
        (line,) = [r for r in caplog.records if "git_integration_failed" in r.msg]
        assert "renamed on both sides" in line.getMessage()

    def test_a_side_that_cannot_be_read_records_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        ours, theirs = Stored("ours", "100644"), Stored("theirs", "100644")
        engine = FakeExchange(_LINE, here="x", there="d")
        engine.conflicts = (Conflict("note.md", "contents", None, ours, theirs),)

        def unreadable(object_id: str) -> bytes:
            raise EngineError(f"no object {object_id}")

        engine.read_object = unreadable  # type: ignore[method-assign]

        with caplog.at_level("WARNING", logger="markdown_vault_core.git"):
            result = exchanging_store(engine).force_pull()

        assert result == PullResult.head_unchanged_failure("x", "not_combined")
        assert why_not_integrated(caplog) == "no object ours"
        assert engine.calls == ["receive", "integrate x d"]

    @pytest.mark.parametrize(
        ("failure", "detail", "outcome"),
        [
            (
                EngineRefusal("not integrated: HEAD is detached"),
                "not integrated: HEAD is detached",
                "not_combined",
            ),
            (
                EngineCommandError(("integrate",), 128, "fatal: broken\n"),
                "fatal: broken",
                "not_combined",
            ),
            (EngineError("no listing"), "no listing", "not_combined"),
            (
                UnrelatedHistory("fatal: refusing to merge unrelated histories"),
                "fatal: refusing to merge unrelated histories",
                "unrelated_history",
            ),
        ],
        ids=["refused", "command-failed", "failed", "unrelated"],
    )
    def test_an_engine_that_will_not_integrate_moves_nothing(
        self,
        caplog: pytest.LogCaptureFixture,
        failure: EngineError,
        detail: str,
        outcome: PullOutcome,
    ) -> None:
        engine = FakeExchange(_LINE, here="x", there="d")
        engine.integration_failure = failure
        strategy = exchanging_store(engine)

        with caplog.at_level("DEBUG", logger="markdown_vault_core.git"):
            result = strategy.force_pull()

        assert result == PullResult.head_unchanged_failure("x", outcome)
        assert engine.calls == ["receive", "integrate x d"]
        (line,) = [r for r in caplog.records if "git_integration_failed" in r.msg]
        assert line.levelno == logging.WARNING
        assert detail in line.getMessage()
        # Either refusal strands this copy: the caller is told the outcome,
        # and the one log line that says so carries the operator's word and
        # the engine's.
        health = strategy.sync_health()
        assert health is not None and health.reason == outcome
        (unsynced,) = [r for r in caplog.records if "git_remote_unsynced" in r.msg]
        assert "kind=pull reason=conflict_resolution_failed " in unsynced.getMessage()
        assert unsynced.getMessage().endswith(f"cause={detail}")

    def test_a_merge_that_cannot_be_recorded_moves_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Every sibling was decided by then, and the caller is told of none (#462)."""
        ours, theirs = Stored("ours", "100644"), Stored("theirs", "100644")
        engine = FakeExchange(_LINE, here="x", there="d")
        engine.conflicts = (Conflict("a.png", "contents", None, ours, theirs),)
        engine.recording_failure = EngineCommandError(
            ("record",), 128, "fatal: the store refused the revision\n"
        )

        with caplog.at_level("WARNING", logger="markdown_vault_core.git"):
            result = exchanging_store(engine).force_pull()

        assert result == PullResult.head_unchanged_failure("x", "not_combined")
        assert why_not_integrated(caplog) == "fatal: the store refused the revision"
        assert engine.calls == ["receive", "integrate x d", "record_integration x+d"]
        assert engine.here == "x"
        assert "git_conflict_resolved" not in caplog.text

    def test_an_advance_that_would_overwrite_a_change_moves_nothing(self) -> None:
        engine = FakeExchange(_LINE, here="x", there="d")
        engine.unrecorded_change = True

        result = exchanging_store(engine).force_pull()

        assert result == PullResult.head_unchanged_failure("x", "not_combined")
        assert engine.here == "x"

    def test_a_failure_on_a_timer_tick_stays_quiet(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        engine = FakeExchange(_LINE, here="x", there="d")
        engine.unrecorded_change = True

        store = exchanging_store(engine)

        with caplog.at_level("DEBUG", logger="markdown_vault_core.git"):
            assert store.sync_once(engine.root, timer_driven=True) is False

        # The tick's own line stays quiet; the outage it opens is announced
        # once, by the health tracker.
        loud = [r.msg for r in caplog.records if r.levelno > logging.DEBUG]
        assert [msg.split()[0] for msg in loud] == ["git_remote_unsynced"]
        assert any("git_integration_failed" in r.msg for r in caplog.records)

    def test_a_merged_pull_ends_an_outage(self) -> None:
        engine = FakeExchange(_LINE, here="x", there="d")
        strategy = exchanging_store(engine)
        engine.unrecorded_change = True
        strategy.force_pull()
        assert strategy.sync_health() is not None
        engine.unrecorded_change = False

        assert strategy.force_pull().applied

        assert strategy.sync_health() is None
