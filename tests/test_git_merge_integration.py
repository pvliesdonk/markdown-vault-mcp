"""A diverged pull that does not conflict, against two real clones (#2741)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.git import _cli_engine
from markdown_vault_mcp.git._cli_engine import GitCliEngine
from markdown_vault_mcp.git.strategy import GitWriteStrategy
from markdown_vault_mcp.git.types import (
    PULL_REASON_CONFLICT_RESOLUTION_FAILED,
    PULL_REASON_MERGED,
    RevisionQuery,
)
from tests.fixtures.git import _git_clone, _git_commit, _git_head, _run_git

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair

_NOTE = "top\n" + "middle\n" * 8 + "bottom\n"
_UNFINISHED = ("rebase-merge", "rebase-apply", "MERGE_HEAD")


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
    made = GitWriteStrategy(enable_push=False, git_lfs=False, repo_path=local)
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


def _snapshot(root: Path) -> dict[str, bytes]:
    """Return every served file's bytes, by path."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


def _assert_no_unfinished_operation(repo: Path) -> None:
    assert [name for name in _UNFINISHED if (repo / ".git" / name).exists()] == []
    assert _run_git(repo, "status", "--porcelain") == ""


def test_a_clean_divergence_becomes_one_merge_revision(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """Both lines survive under one new revision, and no revision is rewritten."""
    ours, remote = _diverge(local, other)

    result = strategy.force_pull()

    assert (result.applied, result.fast_forward, result.reason) == (
        True,
        False,
        PULL_REASON_MERGED,
    )
    assert (result.from_sha, result.to_sha) == (ours[-1], _git_head(local))
    assert result.commits_pulled == 2
    assert _run_git(local, "log", "-1", "--format=%P|%s").strip() == (
        f"{ours[-1]} {remote}|merge: 2 revisions from the other copy"
    )
    assert _run_git(
        local, "rev-list", f"{ours[-1]}..HEAD", "--first-parent"
    ).split() == [result.to_sha]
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

    assert strategy.force_pull().reason == PULL_REASON_MERGED

    held = strategy.get_file_at_ref(
        RevisionQuery(repo_path=local, path=local / "note.md", ref=ours[0], max_bytes=0)
    )
    assert (held.revision, held.content) == (ours[0], _NOTE.replace("top", "ours"))
    history = strategy.get_file_history(local, local / "note.md", None, 10)
    assert {ours[0], theirs} <= {entry.sha for entry in history}


def test_nothing_reaches_the_served_folder_before_the_step_that_moves_it(
    local: Path,
    other: Path,
    strategy: GitWriteStrategy,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Until the one step that moves the vault, the folder is as it was."""
    _diverge(local, other)
    before = _snapshot(local)
    seen: list[dict[str, bytes]] = []
    advance = GitCliEngine.advance

    def watched(engine: GitCliEngine, revision: str) -> None:
        seen.append(_snapshot(local))
        seen.append({"status": _run_git(local, "status", "--porcelain").encode()})
        advance(engine, revision)

    monkeypatch.setattr(GitCliEngine, "advance", watched)

    assert strategy.force_pull().reason == PULL_REASON_MERGED

    assert seen == [before, {"status": b""}]
    assert _snapshot(local) != before


def test_a_write_is_recorded_right_after_a_merge(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """The merge revision is an ordinary base for the next recorded write."""
    _diverge(local, other)
    merged = strategy.force_pull().to_sha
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

    assert (result.reason, result.conflict_files) == (PULL_REASON_MERGED, ())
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
    strategy = GitWriteStrategy(enable_push=False, git_lfs=False, repo_path=vault)
    try:
        result = strategy.force_pull()
    finally:
        strategy.close()

    assert result.reason == PULL_REASON_MERGED
    assert _run_git(local, "log", "-1", "--format=%P").split() == [ours, remote]
    assert (vault / "ours.md").exists() and (vault / "theirs.md").exists()


def test_an_unrecorded_change_the_merge_would_overwrite_moves_nothing(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """A dirty file in the way refuses the pull, and nothing is half-applied."""
    ours, _remote = _diverge(local, other)
    (local / "note.md").write_text("unrecorded\n")
    before = _snapshot(local)

    result = strategy.force_pull()

    assert (result.applied, result.reason) == (
        False,
        PULL_REASON_CONFLICT_RESOLUTION_FAILED,
    )
    assert result.detail is not None and "note.md" in result.detail
    assert result.from_sha == result.to_sha == _git_head(local) == ours[-1]
    assert _snapshot(local) == before
    assert [name for name in _UNFINISHED if (local / ".git" / name).exists()] == []


@pytest.mark.parametrize("entry", ["force_pull", "sync_once"])
def test_a_detached_head_is_refused(
    local: Path, other: Path, strategy: GitWriteStrategy, entry: str
) -> None:
    """A copy that is on no line of its own is not integrated into."""
    ours, remote = _diverge(local, other)
    # Without a branch the pull exchanges with the remote's default line,
    # which a clone knows and this fixture's hand-made remote does not.
    _run_git(local, "remote", "set-head", "origin", "main")
    _run_git(local, "checkout", "-q", "--detach")
    before = _snapshot(local)

    if entry == "sync_once":
        assert strategy.sync_once(local) is False
    else:
        result = strategy.force_pull()
        assert result.reason == PULL_REASON_CONFLICT_RESOLUTION_FAILED
        assert result.detail is not None and "HEAD is detached" in result.detail

    # The pull got as far as the other copy's revision: it was not for want
    # of a line to pull from that nothing moved.
    assert _run_git(local, "rev-parse", "origin/main").strip() == remote
    assert _git_head(local) == ours[-1]
    assert _snapshot(local) == before
    health = strategy.sync_health()
    assert (
        health is not None and health.reason == PULL_REASON_CONFLICT_RESOLUTION_FAILED
    )


@pytest.mark.parametrize("entry", ["force_pull", "sync_once"])
def test_a_git_directory_that_cannot_be_inspected_refuses_the_pull(
    local: Path,
    other: Path,
    strategy: GitWriteStrategy,
    caplog: pytest.LogCaptureFixture,
    entry: str,
) -> None:
    """Cannot tell whether an operation is unfinished is a refusal, not a fault."""
    ours, _remote = _diverge(local, other)
    before = _snapshot(local)

    def refused(_path: Path) -> bool:
        raise PermissionError("refused")

    with (
        pytest.MonkeyPatch.context() as patched,
        caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp.git.strategy"),
    ):
        patched.setattr(_cli_engine, "path_exists", refused)
        if entry == "sync_once":
            assert strategy.sync_once(local) is False
        else:
            result = strategy.force_pull()
            assert (result.applied, result.reason) == (
                False,
                PULL_REASON_CONFLICT_RESOLUTION_FAILED,
            )
            assert result.detail is not None
            assert "not integrated: cannot tell" in result.detail
            assert result.from_sha == result.to_sha == ours[-1]

    failures = [r for r in caplog.records if r.msg.startswith("git_integration_failed")]
    assert len(failures) == 1 and "cannot tell" in failures[0].getMessage()
    assert _git_head(local) == ours[-1]
    assert _snapshot(local) == before
    health = strategy.sync_health()
    assert (
        health is not None and health.reason == PULL_REASON_CONFLICT_RESOLUTION_FAILED
    )


def test_a_ref_a_finished_rebase_left_behind_does_not_stop_a_pull(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """``REBASE_HEAD`` outlives the rebase that wrote it (#466)."""
    ours, _remote = _diverge(local, other)
    (local / ".git" / "REBASE_HEAD").write_text(ours[0] + "\n")

    result = strategy.force_pull()

    assert (result.applied, result.reason) == (True, PULL_REASON_MERGED)


def test_an_unfinished_rebase_is_left_alone(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """Another process's stopped rebase is neither continued nor aborted."""
    ours, _remote = _diverge(local, other)
    (local / ".git" / "rebase-merge").mkdir()

    result = strategy.force_pull()

    assert result.reason == PULL_REASON_CONFLICT_RESOLUTION_FAILED
    assert result.detail is not None and "a rebase is in progress" in result.detail
    assert _git_head(local) == ours[-1]
    assert (local / ".git" / "rebase-merge").is_dir()
