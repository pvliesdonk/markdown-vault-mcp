"""A diverged pull that does not conflict, against two real clones (#2741).

And the pull that only fast-forwards, where it is refused as a diverged one
is (#2744).
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git.types import (
    PULL_OUTCOME_MERGED,
    PULL_OUTCOME_NOT_COMBINED,
    RevisionQuery,
)
from tests.fixtures.git import (
    _git_clone,
    _git_commit,
    _git_head,
    _run_git,
    served_bytes,
    unfinished_operations,
    why_not_integrated,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair

_NOTE = "top\n" + "middle\n" * 8 + "bottom\n"

pytestmark = pytest.mark.medium


@pytest.fixture
def local(git_repo_pair: GitRepoPair) -> Path:
    """The served clone, with a note both copies start from."""
    path = git_repo_pair.local_path
    _git_commit(path, "note.md", _NOTE, "seed")
    _run_git(path, "push", "-q")
    return path


@pytest.fixture
def other(git_repo_pair: GitRepoPair, local: Path, tmp_path: Path) -> Path:
    """A second clone, standing in for whoever else records to the remote."""
    del local
    return _git_clone(git_repo_pair, tmp_path)


@pytest.fixture
def strategy(local: Path) -> Iterator[GitWriteStrategy]:
    """The sync policy over the served clone."""
    made = GitWriteStrategy(
        GitWriteSettings(enable_push=False, git_lfs=False), repo_path=local
    )
    yield made
    made.close()


def _diverge(local: Path, other: Path) -> tuple[list[str], str]:
    """Record two revisions here and one there, on different lines of the note.

    Returns:
        The local revisions, oldest first, and the remote one.
    """
    theirs = _git_commit(other, "note.md", _NOTE.replace("bottom", "theirs"), "theirs")
    _git_commit(other, "remote.md", "remote\n", "remote")
    remote = _git_head(other)
    _run_git(other, "push", "-q")
    assert theirs != remote
    ours = [
        _git_commit(local, "note.md", _NOTE.replace("top", "ours"), "ours"),
        _git_commit(local, "local.md", "local\n", "local"),
    ]
    return ours, remote


def _assert_no_unfinished_operation(repo: Path) -> None:
    assert unfinished_operations(repo) == []
    assert _run_git(repo, "status", "--porcelain") == ""


def test_a_clean_divergence_becomes_one_merge_revision(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """Both lines survive under one new revision, and no revision is rewritten."""
    ours, remote = _diverge(local, other)

    result = strategy.force_pull()

    assert (result.applied, result.outcome) == (True, PULL_OUTCOME_MERGED)
    assert (result.revision_before, result.revision_after) == (
        ours[-1],
        _git_head(local),
    )
    assert result.revisions_received == 2
    assert _run_git(local, "log", "-1", "--format=%P|%s").strip() == (
        f"{ours[-1]} {remote}|merge: 2 revisions from the other copy"
    )
    assert _run_git(
        local, "rev-list", f"{ours[-1]}..HEAD", "--first-parent"
    ).split() == [result.revision_after]
    for revision in (*ours, remote):
        _run_git(local, "merge-base", "--is-ancestor", revision, "HEAD")
    assert (local / "note.md").read_text() == _NOTE.replace("top", "ours").replace(
        "bottom", "theirs"
    )
    assert (local / "local.md").exists() and (local / "remote.md").exists()
    _assert_no_unfinished_operation(local)


def test_a_revision_held_before_the_pull_still_reads_back(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """A caller's revision stays valid, and the note's history has both lines."""
    ours, _remote = _diverge(local, other)
    theirs = _run_git(other, "rev-parse", "HEAD~1").strip()

    assert strategy.force_pull().outcome == PULL_OUTCOME_MERGED

    held = strategy.get_file_at_ref(
        RevisionQuery(repo_path=local, path=local / "note.md", ref=ours[0], max_bytes=0)
    )
    assert (held.revision, held.content) == (ours[0], _NOTE.replace("top", "ours"))
    history = strategy.get_file_history(local, local / "note.md", None, 10)
    assert {ours[0], theirs} <= {entry.revision for entry in history}


def test_a_write_is_recorded_right_after_a_merge(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """The merge revision is an ordinary base for the next recorded write."""
    _diverge(local, other)
    merged = strategy.force_pull().revision_after
    note = local / "after.md"
    note.write_text("after\n")

    strategy(note, "after\n", "write")

    assert _run_git(local, "rev-parse", "HEAD^").strip() == merged
    assert _run_git(local, "show", "HEAD:after.md") == "after\n"
    _assert_no_unfinished_operation(local)


def test_a_union_attribute_joins_a_file_both_sides_appended_to(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """A file the repository says to merge by union is no conflict."""
    _git_commit(local, ".gitattributes", "log.md merge=union\n", "attributes")
    _git_commit(local, "log.md", "first\n", "log")
    _run_git(local, "push", "-q")
    _run_git(other, "pull", "-q")
    _git_commit(other, "log.md", "first\ntheirs\n", "theirs")
    _run_git(other, "push", "-q")
    _git_commit(local, "log.md", "first\nours\n", "ours")

    result = strategy.force_pull()

    assert (result.outcome, result.conflict_files) == (PULL_OUTCOME_MERGED, ())
    assert sorted((local / "log.md").read_text().split()) == ["first", "ours", "theirs"]
    assert not list(local.glob("*.conflict-mcp-*"))


def test_a_vault_below_the_repository_root_is_merged(
    git_repo_pair: GitRepoPair, tmp_path: Path
) -> None:
    """The pull works from the repository root wherever the vault sits."""
    local = git_repo_pair.local_path
    vault = local / "vault"
    vault.mkdir()
    _git_commit(local, "vault/note.md", "base\n", "seed")
    _run_git(local, "push", "-q")
    other = _git_clone(git_repo_pair, tmp_path)
    ours = _git_commit(local, "vault/ours.md", "ours\n", "ours")
    remote = _git_commit(other, "vault/theirs.md", "theirs\n", "theirs")
    _run_git(other, "push", "-q")
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_push=False, git_lfs=False), repo_path=vault
    )
    try:
        result = strategy.force_pull()
    finally:
        strategy.close()

    assert result.outcome == PULL_OUTCOME_MERGED
    assert _run_git(local, "log", "-1", "--format=%P").split() == [ours, remote]
    assert (vault / "ours.md").exists() and (vault / "theirs.md").exists()


def test_an_unrecorded_change_the_merge_would_overwrite_moves_nothing(
    local: Path,
    other: Path,
    strategy: GitWriteStrategy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A dirty file in the way refuses the pull, and nothing is half-applied."""
    ours, _remote = _diverge(local, other)
    (local / "note.md").write_text("unrecorded\n")
    before = served_bytes(local)

    result = strategy.force_pull()

    assert (result.applied, result.outcome) == (False, PULL_OUTCOME_NOT_COMBINED)
    assert "note.md" in why_not_integrated(caplog)
    assert (
        result.revision_before == result.revision_after == _git_head(local) == ours[-1]
    )
    assert served_bytes(local) == before
    assert unfinished_operations(local) == []


def test_a_detached_head_is_refused(
    local: Path,
    other: Path,
    strategy: GitWriteStrategy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A copy that is on no line of its own is not integrated into."""
    ours, remote = _diverge(local, other)
    # Without a branch the pull exchanges with the remote's default line,
    # which a clone knows and this fixture's hand-made remote does not.
    _run_git(local, "remote", "set-head", "origin", "main")
    _run_git(local, "checkout", "-q", "--detach")
    before = served_bytes(local)

    result = strategy.force_pull()

    assert result.outcome == PULL_OUTCOME_NOT_COMBINED
    assert "HEAD is detached" in why_not_integrated(caplog)
    # The pull got as far as the other copy's revision: it was not for want
    # of a line to pull from that nothing moved.
    assert _run_git(local, "rev-parse", "origin/main").strip() == remote
    assert _git_head(local) == ours[-1]
    assert served_bytes(local) == before
    health = strategy.sync_health()
    assert health is not None and health.reason == "not_combined"


def test_a_ref_a_finished_rebase_left_behind_does_not_stop_a_pull(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """``REBASE_HEAD`` outlives the rebase that wrote it (#466)."""
    ours, _remote = _diverge(local, other)
    (local / ".git" / "REBASE_HEAD").write_text(ours[0] + "\n")

    result = strategy.force_pull()

    assert (result.applied, result.outcome) == (True, PULL_OUTCOME_MERGED)


def test_an_unfinished_rebase_is_left_alone(
    local: Path,
    other: Path,
    strategy: GitWriteStrategy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Another process's stopped rebase is neither continued nor aborted."""
    ours, _remote = _diverge(local, other)
    (local / ".git" / "rebase-merge").mkdir()

    result = strategy.force_pull()

    assert result.outcome == PULL_OUTCOME_NOT_COMBINED
    assert "a rebase is in progress" in why_not_integrated(caplog)
    assert _git_head(local) == ours[-1]
    assert (local / ".git" / "rebase-merge").is_dir()


def _fall_behind(local: Path, other: Path) -> tuple[str, str]:
    """Record one revision there and none here, so a pull only fast-forwards.

    Returns:
        The revision this copy is at, and the one the other copy published.
    """
    remote = _git_commit(other, "remote.md", "remote\n", "remote")
    _run_git(other, "push", "-q")
    # A copy on no branch exchanges with the remote's default line, which a
    # clone knows and this fixture's hand-made remote does not.
    _run_git(local, "remote", "set-head", "origin", "main")
    return _git_head(local), remote


def _refused_pull(
    strategy: GitWriteStrategy, here: str, caplog: pytest.LogCaptureFixture
) -> str:
    """Pull, assert the copy was refused and stays *here*, and return what the log says."""
    result = strategy.force_pull()
    assert (result.applied, result.outcome) == (False, PULL_OUTCOME_NOT_COMBINED)
    assert result.revision_before == result.revision_after == here
    return why_not_integrated(caplog)


def test_a_fast_forward_is_refused_on_a_detached_head(
    local: Path,
    other: Path,
    strategy: GitWriteStrategy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A copy on no line of its own is not moved, even straight forward."""
    here, remote = _fall_behind(local, other)
    _run_git(local, "checkout", "-q", "--detach")
    before = served_bytes(local)

    detail = _refused_pull(strategy, here, caplog)

    assert "not advanced: HEAD is detached" in detail
    failures = [r for r in caplog.records if r.msg.startswith("git_integration_failed")]
    assert len(failures) == 1 and "HEAD is detached" in failures[0].getMessage()
    # The pull got as far as the other copy's revision, and knew it only
    # had to move forward.
    assert _run_git(local, "rev-parse", "origin/main").strip() == remote
    assert _git_head(local) == here
    assert served_bytes(local) == before
    health = strategy.sync_health()
    assert health is not None and health.reason == "not_combined"


def test_a_fast_forward_is_refused_inside_a_stopped_rebase(
    local: Path,
    other: Path,
    strategy: GitWriteStrategy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An operator's rebase that stopped on a conflict is left exactly as it was."""
    _git_commit(local, "note.md", _NOTE.replace("top", "ours"), "ours")
    _git_commit(other, "note.md", _NOTE.replace("top", "theirs"), "theirs")
    _run_git(other, "push", "-q")
    _run_git(local, "fetch", "-q")
    halted = subprocess.run(
        ["git", "-C", str(local), "rebase", "origin/main"], capture_output=True
    )
    assert halted.returncode != 0 and (local / ".git" / "rebase-merge").is_dir()
    # The rebase stands on the revision it fetched; one more over there puts
    # this copy straight behind.
    here, _remote = _fall_behind(local, other)
    unmerged = _run_git(local, "ls-files", "-u")
    assert unmerged
    before = served_bytes(local)

    detail = _refused_pull(strategy, here, caplog)

    assert "not advanced: a rebase is in progress" in detail
    assert (local / ".git" / "rebase-merge").is_dir()
    assert _git_head(local) == here
    assert _run_git(local, "ls-files", "-u") == unmerged
    assert served_bytes(local) == before
    assert not (local / "remote.md").exists()


def test_a_fast_forward_is_refused_inside_a_pending_merge(
    local: Path,
    other: Path,
    strategy: GitWriteStrategy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A merge someone started and has not concluded is not moved under them."""
    _run_git(local, "checkout", "-q", "-b", "side")
    _git_commit(local, "side.md", "side\n", "side")
    _run_git(local, "checkout", "-q", "main")
    _run_git(local, "merge", "-q", "--no-ff", "--no-commit", "side")
    pending = (local / ".git" / "MERGE_HEAD").read_text()
    here, _remote = _fall_behind(local, other)
    staged = _run_git(local, "status", "--porcelain")
    before = served_bytes(local)

    detail = _refused_pull(strategy, here, caplog)

    assert "not advanced: a merge is in progress" in detail
    assert (local / ".git" / "MERGE_HEAD").read_text() == pending
    assert _git_head(local) == here
    assert _run_git(local, "status", "--porcelain") == staged
    assert served_bytes(local) == before
