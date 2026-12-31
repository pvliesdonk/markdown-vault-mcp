"""Real-repository scenarios for exchanging history with another copy (#2517).

Like ``tests/test_git_scenarios.py``, each runs once for every registered
engine that keeps a history, on the store ``tests/fixtures/git_engines.py``
builds.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

import frontmatter
import pytest

from markdown_vault_core.git.types import (
    PULL_OUTCOME_CONFLICTS_KEPT,
    PullResult,
    PushResult,
)
from tests.fixtures.git import (
    GitRepoPair,
    _git_clone,
    _git_commit,
    _git_head,
    _run_git,
    unfinished_operations,
)
from tests.fixtures.git_engines import make_store as make_store
from tests.fixtures.git_engines import store as store
from tests.fixtures.git_engines import version_control as version_control

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_core.git.strategy import GitWriteStrategy
    from tests.fixtures.git_engines import StoreMaker

_NOTE = "".join(f"line {number}\n" for number in range(10))

pytestmark = pytest.mark.medium


def _seeded(pair: GitRepoPair, tmp_path: Path, name: str, content: str | bytes) -> Path:
    """Publish *name* from the served clone and return a second clone holding it."""
    _git_commit(pair.local_path, name, content, "seed")
    _run_git(pair.local_path, "push")
    return _git_clone(pair, tmp_path)


def _body(path: Path) -> str:
    return str(frontmatter.loads(path.read_text()).content)


@pytest.mark.parametrize("diverged", [False, True], ids=["behind", "diverged"])
def test_pull_leaves_unrecorded_work_it_does_not_touch(
    git_repo_pair: GitRepoPair, tmp_path: Path, store: GitWriteStrategy, diverged: bool
) -> None:
    """Edited, staged and untracked files the incoming revision does not name stay."""
    local = git_repo_pair.local_path
    _git_commit(local, "note1.md", "recorded\n", "twin")
    other = _seeded(git_repo_pair, tmp_path, "note[1].md", "original\n")
    remote = _git_commit(other, "note[1].md", "remote\n", "remote")
    _run_git(other, "push")
    if diverged:
        _git_commit(local, "local.md", "local\n", "local")
    (local / "note1.md").write_bytes(b"edited\n")
    (local / "staged.md").write_bytes(b"staged\n")
    _run_git(local, "add", "staged.md")
    (local / "untracked.md").write_bytes(b"untracked\n")

    assert store.sync_once(local)

    _run_git(local, "merge-base", "--is-ancestor", remote, "HEAD")
    assert (local / "note[1].md").read_bytes() == b"remote\n"
    assert (local / "note1.md").read_bytes() == b"edited\n"
    assert (local / "untracked.md").read_bytes() == b"untracked\n"
    assert _run_git(local, "show", ":staged.md") == "staged\n"
    assert (
        _run_git(local, "status", "--porcelain")
        == " M note1.md\nA  staged.md\n?? untracked.md\n"
    )


@pytest.mark.parametrize("diverged", [False, True], ids=["behind", "diverged"])
@pytest.mark.parametrize("shape", ["file", "file_for_a_folder", "folder_for_a_file"])
def test_pull_moves_nothing_over_an_untracked_file(
    git_repo_pair: GitRepoPair,
    tmp_path: Path,
    make_store: StoreMaker,
    shape: str,
    diverged: bool,
) -> None:
    """An untracked file that is not ignored stops a pull that brings its path.

    A pull that only had to advance says a file blocked it; one that had two
    sides to combine says they were not combined (#2502).
    """
    local = git_repo_pair.local_path
    other = _git_clone(git_repo_pair, tmp_path)
    kept = local / ("clash/keep.md" if shape == "folder_for_a_file" else "clash")
    kept.parent.mkdir(exist_ok=True)
    kept.write_bytes(b"keep\n")
    if shape == "file_for_a_folder":
        (other / "clash").mkdir()
        _git_commit(other, "clash/note.md", "remote\n", "remote")
    else:
        _git_commit(other, "clash", "remote\n", "remote")
    _run_git(other, "push")
    if diverged:
        _git_commit(local, "local.md", "local\n", "local")
    before = _git_head(local)
    status = _run_git(local, "status", "--porcelain")

    strategy = make_store(local)
    result = strategy.force_pull()

    outcome = "not_combined" if diverged else "blocked_by_unrecorded_changes"
    assert (result.applied, result.outcome) == (False, outcome)
    # The file in the way is itself an unrecorded change, which outranks
    # what the pull reported.
    health = strategy.sync_health()
    assert health is not None and health.reason == "unrecorded_changes"
    assert _git_head(local) == before
    assert kept.read_bytes() == b"keep\n"
    assert _run_git(local, "status", "--porcelain") == status
    assert unfinished_operations(local) == []


def test_a_rename_there_takes_the_edit_made_here(
    git_repo_pair: GitRepoPair, tmp_path: Path, store: GitWriteStrategy
) -> None:
    """A note renamed in the other copy and edited in this one is one note, merged."""
    local = git_repo_pair.local_path
    other = _seeded(git_repo_pair, tmp_path, "note.md", _NOTE)
    edited = _NOTE.replace("line 3", "edited here")
    edit = _git_commit(local, "note.md", edited, "edit")
    _run_git(other, "mv", "note.md", "renamed.md")
    _run_git(other, "commit", "-qm", "rename")
    remote = _git_head(other)
    _run_git(other, "push")

    assert store.sync_once(local)

    _run_git(local, "merge-base", "--is-ancestor", remote, "HEAD")
    assert (local / "renamed.md").read_text() == edited
    assert not (local / "note.md").exists()
    assert not list(local.glob("*.conflict-mcp-*"))
    history = store.get_file_history(local, local / "renamed.md", None, 10)
    assert {edit, remote} <= {entry.revision for entry in history}
    assert _run_git(local, "status", "--porcelain") == ""


def test_an_unrelated_remote_history_is_refused_and_nothing_moves(
    git_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker
) -> None:
    """A remote that shares no revision with this copy is not merged into it."""
    local = git_repo_pair.local_path
    apart = tmp_path / "apart"
    apart.mkdir()
    _run_git(apart, "init", "-q", "--initial-branch=main")
    _run_git(apart, "config", "user.name", "Test")
    _run_git(apart, "config", "user.email", "test@example.com")
    theirs = _git_commit(apart, "theirs.md", "theirs\n", "theirs")
    _run_git(apart, "push", "-q", "--force", str(git_repo_pair.remote_path), "main")
    before = _git_head(local)
    status = _run_git(local, "status", "--porcelain")
    files = sorted(path.name for path in local.iterdir())
    strategy = make_store(local)

    predicted = strategy.force_pull(dry_run=True)
    result = strategy.force_pull()

    # A dry run does not attempt the merge, so it cannot tell.
    assert (predicted.outcome, predicted.revision_after) == ("would_merge", theirs)
    assert (result.applied, result.outcome) == (False, "unrelated_history")
    assert result.revision_before == result.revision_after == before
    assert (result.revisions_received, result.conflict_files) == (0, ())
    assert _git_head(local) == before
    assert sorted(path.name for path in local.iterdir()) == files
    assert _run_git(local, "status", "--porcelain") == status
    assert unfinished_operations(local) == []
    health = strategy.sync_health()
    assert health is not None and health.reason == "unrelated_history"
    assert strategy.sync_once(local) is False
    assert _git_head(local) == before


@pytest.mark.parametrize("renamed", ["there", "here"])
def test_a_conflict_across_a_rename_keeps_both_sides(
    git_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker, renamed: str
) -> None:
    """The other copy's version stands under the new name, this copy's beside it."""
    local = git_repo_pair.local_path
    other = _seeded(git_repo_pair, tmp_path, "note.md", _NOTE)
    texts = {
        local: _NOTE.replace("line 3", "edited here"),
        other: _NOTE.replace("line 3", "edited there"),
    }
    mover = other if renamed == "there" else local
    for clone, text in texts.items():
        if clone == mover:
            _run_git(clone, "mv", "note.md", "renamed.md")
        _git_commit(clone, "renamed.md" if clone == mover else "note.md", text, "edit")
    _run_git(other, "push")

    result = make_store(local).force_pull()

    assert result.outcome == PULL_OUTCOME_CONFLICTS_KEPT
    siblings = list(local.glob("renamed.conflict-mcp-*.md"))
    assert result.conflict_files == tuple(path.name for path in siblings)
    assert len(siblings) == 1
    assert _body(local / "renamed.md") == texts[other].strip()
    assert _body(siblings[0]) == texts[local].strip()
    assert not (local / "note.md").exists()
    assert _run_git(local, "status", "--porcelain") == ""


_BOTH_EDITED = {
    "note.md": (b"base\n", b"here\n", b"there\n"),
    "data.csv": (b"value\nbase\n", b"value\nhere\n", b"value\nthere\n"),
}


@pytest.mark.parametrize("name", list(_BOTH_EDITED))
def test_a_conflicted_pull_is_published_with_both_sides(
    git_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker, name: str
) -> None:
    """What a conflicted pull left here is what the other copy receives."""
    base, ours, theirs = _BOTH_EDITED[name]
    local = git_repo_pair.local_path
    other = _seeded(git_repo_pair, tmp_path, name, base)
    _git_commit(local, name, ours, "here")
    _git_commit(other, name, theirs, "there")
    _run_git(other, "push")
    strategy = make_store(local, enable_push=True)

    pulled = strategy.force_pull()
    assert pulled.outcome == PULL_OUTCOME_CONFLICTS_KEPT
    (kept,) = pulled.conflict_files
    assert strategy.force_push().applied
    _run_git(other, "pull", "-q", "--ff-only")

    assert _git_head(other) == _git_head(local)
    assert (other / kept).read_bytes() == (local / kept).read_bytes()
    assert (other / name).read_bytes() == (local / name).read_bytes()
    if name.endswith(".md"):
        assert _body(other / name) == "there"
        assert _body(other / kept) == "here"
    else:
        assert (other / name).read_bytes() == theirs
        assert (other / kept).read_bytes() == ours


def test_the_kept_side_is_this_copys_latest_revision(
    git_repo_pair: GitRepoPair, tmp_path: Path, store: GitWriteStrategy
) -> None:
    """Every revision recorded here is in the kept file; the other copy's stands whole."""
    local = git_repo_pair.local_path
    other = _seeded(git_repo_pair, tmp_path, "note.md", _NOTE)
    _git_commit(local, "note.md", _NOTE.replace("line 0", "here"), "conflicting")
    latest = _NOTE.replace("line 0", "here") + "appended later\n"
    _git_commit(local, "note.md", latest, "later, and clear of the other edit")
    theirs = _NOTE.replace("line 0", "there")
    _git_commit(other, "note.md", theirs, "there")
    _run_git(other, "push")

    assert store.sync_once(local)

    (kept,) = local.glob("note.conflict-mcp-*.md")
    assert _body(kept) == latest.strip()
    assert _body(local / "note.md") == theirs.strip()


def test_a_pull_is_not_reported_as_a_recording(
    git_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker
) -> None:
    """The commit observer hears of a write, and of no fast-forward or merge."""
    local = git_repo_pair.local_path
    other = _git_clone(git_repo_pair, tmp_path)
    strategy = make_store(local)
    seen: list[tuple[str, str]] = []
    strategy.set_commit_observer(lambda parent, new: seen.append((parent, new)))

    _git_commit(other, "first.md", "first\n", "first")
    _run_git(other, "push")
    assert strategy.force_pull().outcome == "advanced"
    _git_commit(local, "local.md", "local\n", "local")
    _git_commit(other, "second.md", "second\n", "second")
    _run_git(other, "push")
    merged = strategy.force_pull()
    assert merged.outcome == "merged"
    assert seen == []

    note = local / "written.md"
    note.write_bytes(b"written\n")
    strategy(note, "written\n", "write")
    assert seen == [(merged.revision_after, _git_head(local))]


def test_a_merge_recorded_here_survives_a_pull(
    git_repo_pair: GitRepoPair, tmp_path: Path, store: GitWriteStrategy
) -> None:
    """A merge made by hand in this copy keeps its outcome and both its parents."""
    local = git_repo_pair.local_path
    other = _seeded(git_repo_pair, tmp_path, "note.md", "base\n")
    _run_git(local, "checkout", "-q", "-b", "side")
    side = _git_commit(local, "note.md", "side\n", "side")
    _run_git(local, "checkout", "-q", "main")
    _git_commit(local, "note.md", "main\n", "main")
    _run_git(local, "merge", "-q", "-s", "ours", "--no-commit", side)
    resolution = _git_commit(local, "note.md", "resolved by hand\n", "resolution")
    remote = _git_commit(other, "remote.md", "remote\n", "remote")
    _run_git(other, "push")

    assert store.sync_once(local)

    assert _run_git(local, "rev-parse", "HEAD^1", "HEAD^2").split() == [
        resolution,
        remote,
    ]
    assert _run_git(local, "rev-parse", f"{resolution}^2").strip() == side
    assert (local / "note.md").read_bytes() == b"resolved by hand\n"
    assert (local / "remote.md").read_bytes() == b"remote\n"
    assert _run_git(local, "status", "--porcelain") == ""


# A copy cloned from a remote that holds no revision yet (#2771).


def _has_no_revision(repo: Path) -> bool:
    return _run_git(repo, "for-each-ref", "refs/heads") == ""


def _write(strategy: GitWriteStrategy, repo: Path, name: str, text: str) -> str:
    """Write *name* through the store, and return the revision it recorded."""
    (repo / name).write_text(text)
    strategy(repo / name, text, "write")
    return _git_head(repo)


def test_a_pull_between_two_empty_copies_brings_nothing(
    empty_repo_pair: GitRepoPair,
    make_store: StoreMaker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Neither copy holds a revision: the pull answers, and says nothing came."""
    local = empty_repo_pair.local_path
    strategy = make_store(local)
    nothing = PullResult(
        applied=True,
        revisions_received=0,
        revision_before="",
        revision_after="",
        outcome="up_to_date",
    )

    with caplog.at_level(logging.WARNING):
        assert strategy.force_pull(dry_run=True) == nothing
        assert strategy.force_pull() == nothing
        assert strategy.sync_once(local) is False

    assert strategy.current_revision(local) == ""
    assert strategy.sync_health() is None
    assert [record.getMessage() for record in caplog.records] == []
    assert _has_no_revision(local)


def test_an_empty_copy_receives_the_first_revisions(
    empty_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker
) -> None:
    """What the other copy published arrives; a file it does not name stays."""
    local = empty_repo_pair.local_path
    other = _git_clone(empty_repo_pair, tmp_path)
    _git_commit(other, "first.md", "first\n", "first")
    remote = _git_commit(other, "second.md", "second\n", "second")
    _run_git(other, "push")
    (local / "loose.md").write_bytes(b"loose\n")
    strategy = make_store(local)

    predicted = strategy.force_pull(dry_run=True)
    assert _has_no_revision(local)
    assert predicted == PullResult(
        applied=False,
        revisions_received=2,
        revision_before="",
        revision_after=remote,
        outcome="would_advance",
    )
    assert strategy.force_pull() == PullResult(
        applied=True,
        revisions_received=2,
        revision_before="",
        revision_after=remote,
        outcome="advanced",
    )

    assert _git_head(local) == strategy.current_revision(local) == remote
    assert (local / "first.md").read_bytes() == b"first\n"
    assert (local / "second.md").read_bytes() == b"second\n"
    assert _run_git(local, "status", "--porcelain") == "?? loose.md\n"
    assert strategy.force_pull().outcome == "up_to_date"


@pytest.mark.parametrize("staged", [False, True], ids=["untracked", "staged"])
def test_an_empty_copy_moves_nothing_over_an_unrecorded_file(
    empty_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker, staged: bool
) -> None:
    """A file in the way of the first revision stops the pull, as on any copy."""
    local = empty_repo_pair.local_path
    other = _git_clone(empty_repo_pair, tmp_path)
    _git_commit(other, "clash.md", "remote\n", "remote")
    _run_git(other, "push")
    (local / "clash.md").write_bytes(b"keep\n")
    if staged:
        _run_git(local, "add", "clash.md")
    status = _run_git(local, "status", "--porcelain")

    result = make_store(local).force_pull()

    assert (result.applied, result.outcome) == (
        False,
        "blocked_by_unrecorded_changes",
    )
    assert result.revision_before == result.revision_after == ""
    assert _has_no_revision(local)
    assert (local / "clash.md").read_bytes() == b"keep\n"
    assert _run_git(local, "status", "--porcelain") == status
    assert unfinished_operations(local) == []


def test_first_revisions_recorded_apart_share_no_history(
    empty_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker
) -> None:
    """A first write here and a first revision there are not merged."""
    local = empty_repo_pair.local_path
    other = _git_clone(empty_repo_pair, tmp_path)
    theirs = _git_commit(other, "theirs.md", "theirs\n", "theirs")
    _run_git(other, "push")
    strategy = make_store(local)
    before = _write(strategy, local, "mine.md", "mine\n")
    status = _run_git(local, "status", "--porcelain")

    predicted = strategy.force_pull(dry_run=True)
    result = strategy.force_pull()

    assert (predicted.outcome, predicted.revision_after) == ("would_merge", theirs)
    assert (result.applied, result.outcome) == (False, "unrelated_history")
    assert result.revision_before == result.revision_after == before
    assert _git_head(local) == before
    assert not (local / "theirs.md").exists()
    assert _run_git(local, "status", "--porcelain") == status
    assert unfinished_operations(local) == []


@pytest.mark.parametrize("publish", ["force_push", "flush"])
def test_the_first_revision_is_published_to_an_empty_remote(
    empty_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker, publish: str
) -> None:
    """A forced push and a flush both publish it, and an empty copy receives it."""
    local = empty_repo_pair.local_path
    other = _git_clone(empty_repo_pair, tmp_path)
    strategy = make_store(local, enable_push=True, push_delay_s=3600.0)
    nothing = PushResult(
        applied=True,
        revisions_published=0,
        remote_revision_before="",
        remote_revision_after="",
        outcome="nothing_to_publish",
    )
    assert strategy.force_push() == nothing
    head = _write(strategy, local, "note.md", "first\n")

    pulled = strategy.force_pull()
    assert (pulled.applied, pulled.outcome) == (True, "up_to_date")
    assert pulled.revision_before == pulled.revision_after == head
    previewed = strategy.force_push(dry_run=True)
    assert (previewed.outcome, previewed.remote_revision_before) == (
        "not_previewable",
        "",
    )
    if publish == "flush":
        strategy.flush()
    else:
        assert strategy.force_push() == PushResult(
            applied=True,
            revisions_published=1,
            remote_revision_before="",
            remote_revision_after=head,
            outcome="published",
        )

    assert _git_head(empty_repo_pair.remote_path) == head
    assert strategy.force_push().outcome == "nothing_to_publish"
    assert strategy.sync_health() is None
    received = make_store(other).force_pull()
    assert (received.outcome, received.revision_after) == ("advanced", head)
    assert (other / "note.md").read_bytes() == b"first\n"


def test_closing_the_store_publishes_what_is_waiting(
    git_repo_pair: GitRepoPair, make_store: StoreMaker
) -> None:
    """A write whose push still waits for the timer is not left behind."""
    local, remote = git_repo_pair.local_path, git_repo_pair.remote_path
    strategy = make_store(local, enable_push=True, push_delay_s=3600.0)
    published = _git_head(remote)
    head = _write(strategy, local, "note.md", "first\n")
    assert _git_head(remote) == published

    strategy.close()

    assert _git_head(remote) == head


def test_the_pull_loop_publishes_a_push_the_remote_had_rejected(
    git_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker
) -> None:
    """The tick merges what the remote had first, so its push goes through (#957)."""
    local, remote = git_repo_pair.local_path, git_repo_pair.remote_path
    other = _git_clone(git_repo_pair, tmp_path)
    strategy = make_store(local, enable_push=True, push_delay_s=3600.0)
    _write(strategy, local, "mine.md", "mine\n")
    theirs = _git_commit(other, "theirs.md", "theirs\n", "theirs")
    _run_git(other, "push", "-q")
    strategy.flush()
    assert _git_head(remote) == theirs
    ticked = threading.Event()

    strategy.start(repo_path=local, pull_interval_s=3600, on_tick=ticked.set)
    assert ticked.wait(timeout=10)
    # The tick pushes after on_tick; stopping waits for it to end.
    strategy.stop()

    assert _git_head(remote) == _git_head(local)
    assert (local / "theirs.md").exists()
    assert strategy.sync_health() is None


def test_revisions_recorded_before_startup_reach_an_empty_remote(
    empty_repo_pair: GitRepoPair, make_store: StoreMaker
) -> None:
    """The push a first write starts with publishes what was recorded by hand."""
    local = empty_repo_pair.local_path
    by_hand = _git_commit(local, "by-hand.md", "by hand\n", "by hand")
    strategy = make_store(local, enable_push=True, push_delay_s=3600.0)

    _write(strategy, local, "note.md", "first\n")

    assert _git_head(empty_repo_pair.remote_path) == by_hand


def test_the_pull_loop_runs_on_an_empty_copy(
    empty_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker
) -> None:
    """A copy with no revision is still pulled into on the timer."""
    local = empty_repo_pair.local_path
    other = _git_clone(empty_repo_pair, tmp_path)
    remote = _git_commit(other, "first.md", "first\n", "first")
    _run_git(other, "push")
    strategy = make_store(local)
    pulled = threading.Event()

    strategy.start(repo_path=local, pull_interval_s=3600, on_pull=pulled.set)

    assert pulled.wait(timeout=10)
    strategy.stop()
    assert _git_head(local) == remote
