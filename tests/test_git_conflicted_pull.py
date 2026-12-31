"""A diverged pull whose two sides conflict, against two real clones (#2742)."""

from __future__ import annotations

import contextlib
import datetime
from typing import TYPE_CHECKING

import frontmatter
import pytest

from markdown_vault_core.git import strategy as strategy_module
from markdown_vault_core.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git.types import (
    PULL_OUTCOME_CONFLICTS_KEPT,
    PULL_OUTCOME_MERGED,
    PULL_OUTCOME_NOT_COMBINED,
)
from markdown_vault_core.write_callback import WriteCallbackDispatcher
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

pytestmark = pytest.mark.medium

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


def _assert_settled(repo: Path) -> None:
    """Assert no operation is unfinished, nothing is unrecorded, no marker is served."""
    assert unfinished_operations(repo) == []
    assert _run_git(repo, "status", "--porcelain") == ""
    assert [
        name for name, data in served_bytes(repo).items() if b"<<<<<<<" in data
    ] == []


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

    assert (result.applied, result.outcome) == (True, PULL_OUTCOME_CONFLICTS_KEPT)
    assert result.conflict_files == (sibling,)
    assert result.revisions_received == 2
    assert (result.revision_before, result.revision_after) == (
        ours[-1],
        _git_head(local),
    )
    # One revision, whose parents are the two lines as they were.
    assert _run_git(local, "log", "-1", "--format=%P").split() == [ours[-1], remote]
    assert _run_git(
        local, "rev-list", f"{ours[-1]}..HEAD", "--first-parent"
    ).split() == [result.revision_after]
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


def test_a_write_still_in_the_queue_is_recorded_before_the_merge(
    local: Path, other: Path, strategy: GitWriteStrategy
) -> None:
    """The thread that records takes the lock the pull takes only after it (#571)."""
    _git_commit(other, "note.md", "theirs\n", "theirs")
    _run_git(other, "push", "-q")
    dispatcher = WriteCallbackDispatcher(strategy)
    strategy.set_write_quiescer(
        pause_writes=contextlib.nullcontext,
        drain_writes=lambda: dispatcher.drain(timeout=10.0),
    )
    note = local / "note.md"
    note.write_text("ours\n")
    try:
        dispatcher.fire(note, "ours\n", "write", written_bytes=b"ours\n")
        result = strategy.force_pull()
    finally:
        dispatcher.close()

    assert (result.applied, result.outcome) == (True, PULL_OUTCOME_CONFLICTS_KEPT)
    (sibling,) = result.conflict_files
    assert frontmatter.loads(note.read_text()).content == "theirs"
    assert frontmatter.loads((local / sibling).read_text()).content == "ours"
    assert "write: note.md" in _run_git(local, "log", "--format=%s")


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
    assert result.outcome == PULL_OUTCOME_CONFLICTS_KEPT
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

    assert (result.outcome, result.conflict_files) == (PULL_OUTCOME_MERGED, ())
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


def test_a_rename_on_both_sides_fails_the_pull_and_moves_nothing(
    local: Path,
    other: Path,
    strategy: GitWriteStrategy,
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
    before = served_bytes(local)

    result = strategy.force_pull()

    assert (result.applied, result.outcome, result.conflict_files) == (
        False,
        PULL_OUTCOME_NOT_COMBINED,
        (),
    )
    assert "rename" in why_not_integrated(caplog)
    assert result.revision_before == result.revision_after == ours
    assert _git_head(local) == ours
    assert served_bytes(local) == before
    health = strategy.sync_health()
    assert health is not None and health.reason == "not_combined"
    _assert_settled(local)
