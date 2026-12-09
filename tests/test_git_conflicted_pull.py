"""A diverged pull whose two sides conflict, against two real clones (#2742)."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

import frontmatter
import pytest

from markdown_vault_mcp.git import strategy as strategy_module
from markdown_vault_mcp.git._cli_engine import GitCliEngine
from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.git.types import (
    PULL_REASON_CONFLICT_RESOLUTION_FAILED,
    PULL_REASON_CONFLICTS_RESOLVED_WITH_SIBLINGS,
    PULL_REASON_MERGED,
)
from tests.fixtures.git import _git_clone, _git_commit, _git_head, _run_git

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair

_UNFINISHED = ("rebase-merge", "rebase-apply", "MERGE_HEAD")
_STAMP = "20261208-093015"
_WITH = "x-markdown-vault-mcp-conflict-with"
_PNG = b"\x89PNG\r\n\x1a\n\x00\xff"


@pytest.fixture
def local(git_repo_pair: GitRepoPair, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The served clone, with the files both copies start from."""
    when = datetime.datetime(2026, 12, 8, 9, 30, 15, tzinfo=datetime.UTC)
    monkeypatch.setattr(strategy_module, "_now", lambda: when)
    path = git_repo_pair.local_path
    _git_commit(path, "note.md", "base\n", "seed note")
    _git_commit(path, "image.png", _PNG + b"base", "seed image")
    _git_commit(path, "legacy.md", b"caf\xe9 base\n", "seed legacy")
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


def _snapshot(root: Path) -> dict[str, bytes]:
    """Return every served file's bytes, by path."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


def _assert_settled(repo: Path) -> None:
    """Assert no operation is unfinished, nothing is unrecorded, no marker is served."""
    assert [name for name in _UNFINISHED if (repo / ".git" / name).exists()] == []
    assert _run_git(repo, "status", "--porcelain") == ""
    assert [name for name, data in _snapshot(repo).items() if b"<<<<<<<" in data] == []


def _remove(repo: Path, name: str) -> str:
    _run_git(repo, "rm", "-q", "--", name)
    _run_git(repo, "commit", "-qm", f"remove {name}")
    return _git_head(repo)


def test_a_conflicted_note_becomes_one_merge_revision_with_both_sides(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """The remote's note stands, the local one is beside it, no revision changes."""
    _git_commit(other, "note.md", "---\ntitle: Theirs\n---\ntheirs\n", "theirs 1")
    remote = _git_commit(other, "elsewhere.md", "elsewhere\n", "theirs 2")
    _run_git(other, "push", "-q")
    ours = [
        _git_commit(local, "note.md", "first local\n", "ours 1"),
        _git_commit(local, "untouched.md", "untouched\n", "ours 2"),
        _git_commit(local, "note.md", "---\ntitle: Ours\n---\nlast local\n", "ours 3"),
    ]
    sibling = f"note.conflict-mcp-{_STAMP}.md"

    result = strategy.force_pull()

    assert (result.applied, result.fast_forward, result.reason) == (
        True,
        False,
        PULL_REASON_CONFLICTS_RESOLVED_WITH_SIBLINGS,
    )
    assert result.conflict_files == (sibling,)
    assert result.commits_pulled == 2
    assert (result.from_sha, result.to_sha) == (ours[-1], _git_head(local))
    # One revision, whose parents are the two lines as they were.
    assert _run_git(local, "log", "-1", "--format=%P").split() == [ours[-1], remote]
    assert _run_git(
        local, "rev-list", f"{ours[-1]}..HEAD", "--first-parent"
    ).split() == [result.to_sha]
    for revision in (*ours, remote):
        _run_git(local, "merge-base", "--is-ancestor", revision, "HEAD")
    assert _run_git(local, "log", "-1", "--format=%B").strip() == (
        f"conflict: saved 1 MCP version(s) for manual reconciliation\n\n{sibling}"
    )
    assert _run_git(local, "log", "-1", "--format=%an <%ae>|%cn <%ce>").strip() == (
        "|".join(
            [
                f"{GitWriteStrategy.DEFAULT_COMMIT_NAME} "
                f"<{GitWriteStrategy.DEFAULT_COMMIT_EMAIL}>"
            ]
            * 2
        )
    )
    # One sibling for the path, holding where the local line ended.
    assert [path.name for path in local.glob("*.conflict-mcp-*")] == [sibling]
    original = frontmatter.loads((local / "note.md").read_text())
    kept = frontmatter.loads((local / sibling).read_text())
    assert (original.content, original["title"], original[_WITH]) == (
        "theirs",
        "Theirs",
        sibling,
    )
    assert (kept.content, kept["title"], kept[_WITH]) == (
        "last local",
        "Ours",
        "note.md",
    )
    assert (local / "untouched.md").read_text() == "untouched\n"
    assert (local / "elsewhere.md").read_text() == "elsewhere\n"
    _assert_settled(local)


def test_a_conflicted_attachment_is_kept_byte_for_byte(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """Neither side of a binary conflict is decoded, rewritten or re-stored."""
    theirs = _git_commit(other, "image.png", _PNG + b"theirs", "theirs")
    _run_git(other, "push", "-q")
    ours = _git_commit(local, "image.png", _PNG + b"ours", "ours")
    sibling = f"image.conflict-mcp-{_STAMP}.png"

    result = strategy.force_pull()

    assert result.conflict_files == (sibling,)
    assert (local / "image.png").read_bytes() == _PNG + b"theirs"
    assert (local / sibling).read_bytes() == _PNG + b"ours"
    assert _run_git(local, "rev-parse", f"HEAD:{sibling}", "HEAD:image.png") == (
        _run_git(local, "rev-parse", f"{ours}:image.png", f"{theirs}:image.png")
    )
    _assert_settled(local)


def test_a_note_that_is_not_utf8_is_kept_byte_for_byte(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """A note in another encoding gets no frontmatter on either side."""
    _git_commit(other, "legacy.md", b"caf\xe9 theirs\n", "theirs")
    _run_git(other, "push", "-q")
    _git_commit(local, "legacy.md", "café ours, now UTF-8\n", "ours")

    result = strategy.force_pull()

    (sibling,) = result.conflict_files
    assert (local / "legacy.md").read_bytes() == b"caf\xe9 theirs\n"
    assert (local / sibling).read_bytes() == "café ours, now UTF-8\n".encode()
    _assert_settled(local)


def test_a_note_with_crlf_endings_keeps_them(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """The local side is read as bytes, so its line endings survive."""
    _git_commit(other, "note.md", b"their one\r\ntheir two\r\n", "theirs")
    _run_git(other, "push", "-q")
    _git_commit(local, "note.md", b"our one\r\nour two\r\n", "ours")

    (sibling,) = strategy.force_pull().conflict_files

    for name, body in (("note.md", b"their one\r\ntheir two"), (sibling, b"our one")):
        data = (local / name).read_bytes()
        assert body in data
        assert data.count(b"\n") == data.count(b"\r\n") > 0
    _assert_settled(local)


def test_a_file_the_remote_removed_is_gone_and_the_local_one_is_kept(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """The remote's removal stands; what was changed here is beside it."""
    _remove(other, "note.md")
    _remove(other, "image.png")
    _run_git(other, "push", "-q")
    _git_commit(local, "note.md", "ours\n", "ours note")
    _git_commit(local, "image.png", _PNG + b"ours", "ours image")

    result = strategy.force_pull()

    note, image = (
        f"note.conflict-mcp-{_STAMP}.md",
        f"image.conflict-mcp-{_STAMP}.png",
    )
    assert result.reason == PULL_REASON_CONFLICTS_RESOLVED_WITH_SIBLINGS
    assert sorted(result.conflict_files) == sorted([note, image])
    assert not (local / "note.md").exists() and not (local / "image.png").exists()
    kept = frontmatter.loads((local / note).read_text())
    assert (kept.content, kept[_WITH]) == ("ours", "note.md")
    assert (local / image).read_bytes() == _PNG + b"ours"
    _assert_settled(local)


def test_a_file_removed_here_stands_as_the_remote_has_it(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """The remote's change stands, and there is no local version to keep."""
    remote = _git_commit(other, "note.md", "theirs\n", "theirs")
    _run_git(other, "push", "-q")
    ours = _remove(local, "note.md")

    result = strategy.force_pull()

    assert (result.reason, result.conflict_files) == (PULL_REASON_MERGED, ())
    assert _run_git(local, "log", "-1", "--format=%P|%s").strip() == (
        f"{ours} {remote}|merge: 1 revision from the other copy"
    )
    assert (local / "note.md").read_text() == "theirs\n"
    assert not list(local.glob("*.conflict-mcp-*"))
    _assert_settled(local)


def test_a_file_both_sides_added_keeps_both(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """Two new files under one name are a conflict like any other."""
    _git_commit(other, "new.md", "theirs\n", "theirs")
    _git_commit(other, "new.bin", b"\x00theirs", "theirs bin")
    _run_git(other, "push", "-q")
    _git_commit(local, "new.md", "ours\n", "ours")
    _git_commit(local, "new.bin", b"\x00ours", "ours bin")

    result = strategy.force_pull()

    assert sorted(result.conflict_files) == [
        f"new.conflict-mcp-{_STAMP}.bin",
        f"new.conflict-mcp-{_STAMP}.md",
    ]
    assert frontmatter.loads((local / "new.md").read_text()).content == "theirs"
    assert (local / "new.bin").read_bytes() == b"\x00theirs"
    assert (local / f"new.conflict-mcp-{_STAMP}.bin").read_bytes() == b"\x00ours"
    _assert_settled(local)


def test_a_sibling_name_already_in_use_is_not_overwritten(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """A file that already has the sibling's name stays; the sibling is numbered."""
    in_use = f"image.conflict-mcp-{_STAMP}.png"
    _git_commit(other, "image.png", _PNG + b"theirs", "theirs")
    _run_git(other, "push", "-q")
    _git_commit(local, in_use, b"an earlier file", "earlier")
    _git_commit(local, "image.png", _PNG + b"ours", "ours")

    result = strategy.force_pull()

    numbered = f"image.conflict-mcp-{_STAMP}-2.png"
    assert result.conflict_files == (numbered,)
    assert (local / in_use).read_bytes() == b"an earlier file"
    assert (local / numbered).read_bytes() == _PNG + b"ours"
    _assert_settled(local)


def test_nothing_reaches_the_served_folder_before_the_step_that_moves_it(
    local: Path,
    other: Path,
    strategy: GitWriteStrategy,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Until the one step that moves the vault, the folder is as it was."""
    _git_commit(other, "note.md", "theirs\n", "theirs")
    _run_git(other, "push", "-q")
    _git_commit(local, "note.md", "ours\n", "ours")
    before = _snapshot(local)
    seen: list[dict[str, bytes]] = []
    advance = GitCliEngine.advance

    def watched(engine: GitCliEngine, revision: str) -> None:
        seen.append(_snapshot(local))
        seen.append({"status": _run_git(local, "status", "--porcelain").encode()})
        advance(engine, revision)

    monkeypatch.setattr(GitCliEngine, "advance", watched)

    result = strategy.force_pull()

    assert result.reason == PULL_REASON_CONFLICTS_RESOLVED_WITH_SIBLINGS
    assert seen == [before, {"status": b""}]
    assert _snapshot(local) != before
    _assert_settled(local)


def test_a_write_is_recorded_right_after_a_conflicted_pull(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """The merge revision is an ordinary base for the next recorded write."""
    _git_commit(other, "note.md", "theirs\n", "theirs")
    _run_git(other, "push", "-q")
    _git_commit(local, "note.md", "ours\n", "ours")
    merged = strategy.force_pull().to_sha
    note = local / "after.md"
    note.write_text("after\n")

    strategy(note, "after\n", "write")

    assert _run_git(local, "rev-parse", "HEAD^").strip() == merged
    assert _run_git(local, "show", "HEAD:after.md") == "after\n"
    _assert_settled(local)


@pytest.mark.parametrize("entry", ["force_pull", "sync_once"])
def test_a_rename_on_both_sides_fails_the_pull_and_moves_nothing(
    local: Path,
    other: Path,
    strategy: GitWriteStrategy,
    entry: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A conflict that is not two versions of one file is left to the operator."""
    _run_git(other, "mv", "note.md", "theirs.md")
    _run_git(other, "commit", "-qm", "rename there")
    _git_commit(other, "image.png", _PNG + b"theirs", "theirs image")
    _run_git(other, "push", "-q")
    _run_git(local, "mv", "note.md", "ours.md")
    _run_git(local, "commit", "-qm", "rename here")
    ours = _git_commit(local, "image.png", _PNG + b"ours", "ours image")
    before = _snapshot(local)

    with caplog.at_level("WARNING", logger="markdown_vault_mcp.git"):
        if entry == "sync_once":
            assert strategy.sync_once(local) is False
        else:
            result = strategy.force_pull()
            assert (result.applied, result.reason, result.conflict_files) == (
                False,
                PULL_REASON_CONFLICT_RESOLUTION_FAILED,
                (),
            )
            assert result.detail is not None and "rename" in result.detail
            assert result.from_sha == result.to_sha == ours

    assert _git_head(local) == ours
    assert _snapshot(local) == before
    assert "git_integration_failed" in caplog.text
    health = strategy.sync_health()
    assert (
        health is not None and health.reason == PULL_REASON_CONFLICT_RESOLUTION_FAILED
    )
    _assert_settled(local)


def test_an_unrecorded_change_in_a_conflicted_file_moves_nothing(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """A dirty file in the way refuses the pull, and nothing is half-applied."""
    _git_commit(other, "note.md", "theirs\n", "theirs")
    _run_git(other, "push", "-q")
    ours = _git_commit(local, "note.md", "ours\n", "ours")
    (local / "note.md").write_text("unrecorded\n")
    before = _snapshot(local)

    result = strategy.force_pull()

    assert (result.applied, result.reason) == (
        False,
        PULL_REASON_CONFLICT_RESOLUTION_FAILED,
    )
    assert result.detail is not None and "note.md" in result.detail
    assert result.from_sha == result.to_sha == _git_head(local) == ours
    assert _snapshot(local) == before
    assert [name for name in _UNFINISHED if (local / ".git" / name).exists()] == []
