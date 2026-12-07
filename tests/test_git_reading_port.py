"""The reading port: the git command-line engine, and the policy over any engine."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.git import query
from markdown_vault_mcp.git._cli_engine import GitCliEngine
from markdown_vault_mcp.git._engine import Change, StoredEntry
from tests.fixtures.git import _git_commit, _git_head, _run_git

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


class TestGitCliEngine:
    """Each operation, against a real repository."""

    def test_resolve_revision_returns_the_full_id(self, git_repo: Path) -> None:
        head = _git_head(git_repo)
        engine = GitCliEngine(git_repo)
        assert engine.root == git_repo
        assert engine.resolve_revision(head[:8]) == head

    def test_resolve_revision_is_none_for_no_commit(self, git_repo: Path) -> None:
        engine = GitCliEngine(git_repo)
        assert engine.resolve_revision("deadbeef") is None
        blob = _run_git(git_repo, "rev-parse", "HEAD:README.md").strip()
        assert engine.resolve_revision(blob) is None

    def test_resolve_revision_raises_outside_a_repository(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="rev-parse failed"):
            GitCliEngine(tmp_path).resolve_revision("HEAD")

    def test_has_history(self, git_repo: Path, tmp_path: Path) -> None:
        assert GitCliEngine(git_repo).has_history()
        unborn = tmp_path / "unborn"
        unborn.mkdir()
        _run_git(unborn, "init", "-q")
        assert not GitCliEngine(unborn).has_history()

    def test_is_ancestor(self, git_repo: Path) -> None:
        first = _git_head(git_repo)
        _git_commit(git_repo, "a.md", "a", "add a")
        _run_git(git_repo, "checkout", "-q", "-b", "side", first)
        side = _git_commit(git_repo, "b.md", "b", "add b")
        _run_git(git_repo, "checkout", "-q", "-")
        engine = GitCliEngine(git_repo)
        assert engine.is_ancestor(first)
        assert not engine.is_ancestor(side)

    def test_is_ancestor_raises_for_an_unknown_object(self, git_repo: Path) -> None:
        with pytest.raises(ValueError, match="merge-base failed"):
            GitCliEngine(git_repo).is_ancestor("0" * 40)

    def test_is_recorded(self, git_repo: Path, tmp_path: Path) -> None:
        (git_repo / "untracked.md").write_text("x")
        engine = GitCliEngine(git_repo)
        assert engine.is_recorded("README.md")
        assert not engine.is_recorded("untracked.md")
        with pytest.raises(ValueError, match="ls-files failed"):
            GitCliEngine(tmp_path).is_recorded("README.md")

    def test_changes_since_follows_a_rename(self, git_repo: Path) -> None:
        start = _git_commit(git_repo, "old.md", "body\n" * 20, "add")
        _run_git(git_repo, "mv", "old.md", "new.md")
        _run_git(git_repo, "commit", "-qm", "rename")
        _git_commit(git_repo, "new.md", "body\n" * 20 + "more\n", "edit")
        changes = list(GitCliEngine(git_repo).changes_since(start, "new.md"))
        assert [c.status[0] for c in changes] == ["M", "R"]
        assert changes[1].paths == ("old.md", "new.md")

    def test_changes_since_raises_on_call(self, git_repo: Path) -> None:
        with pytest.raises(ValueError, match="Could not read history"):
            GitCliEngine(git_repo).changes_since("0" * 40, "README.md")

    def test_entry_at_and_read_object(self, git_repo: Path) -> None:
        head = _git_head(git_repo)
        engine = GitCliEngine(git_repo)
        entry = engine.entry_at(head, "README.md")
        assert entry is not None
        assert (entry.kind, entry.is_symlink, entry.size) == ("blob", False, 7)
        assert engine.read_object(entry.object_id) == b"# Test\n"
        assert engine.entry_at(head, "absent.md") is None

    def test_entry_at_reports_a_symlink_and_a_directory(self, git_repo: Path) -> None:
        (git_repo / "dir").mkdir()
        (git_repo / "link.md").symlink_to("README.md")
        head = _git_commit(git_repo, "dir/n.md", "n", "add")
        _run_git(git_repo, "add", "link.md")
        _run_git(git_repo, "commit", "-qm", "link")
        head = _git_head(git_repo)
        engine = GitCliEngine(git_repo)
        link = engine.entry_at(head, "link.md")
        assert link is not None
        assert link.is_symlink
        folder = engine.entry_at(head, "dir")
        assert folder is not None
        assert (folder.kind, folder.size) == ("tree", None)

    def test_entry_at_and_read_object_raise_on_failure(self, git_repo: Path) -> None:
        engine = GitCliEngine(git_repo)
        with pytest.raises(ValueError, match="ls-tree failed"):
            engine.entry_at("0" * 40, "README.md")
        with pytest.raises(ValueError, match="Could not read object"):
            engine.read_object("0" * 40)

    def test_latest_revision_and_matches_revision(self, git_repo: Path) -> None:
        sha = _git_commit(git_repo, "note.md", "one", "add note")
        engine = GitCliEngine(git_repo)
        assert engine.latest_revision("note.md") == sha
        assert engine.latest_revision("absent.md") is None
        assert engine.matches_revision(sha, "note.md")
        (git_repo / "note.md").write_text("two")
        assert not engine.matches_revision(sha, "note.md")


class _MemoryEngine:
    """A reading port with no git behind it: one revision, one note."""

    def __init__(self, root: Path, *, recorded: bool = True) -> None:
        self._root = root
        self._recorded = recorded
        self.entry: StoredEntry | None = StoredEntry("blob", False, "obj-1", 5)

    @property
    def root(self) -> Path:
        return self._root

    def resolve_revision(self, ref: str) -> str | None:
        return "rev-1" if ref == "r1" else None

    def has_history(self) -> bool:
        return True

    def is_ancestor(self, revision: str) -> bool:
        return revision == "rev-1"

    def is_recorded(self, path: str) -> bool:
        if not self._recorded:
            raise ValueError("engine down")
        return path == "new.md"

    def changes_since(self, revision: str, path: str) -> Iterator[Change]:
        assert (revision, path) == ("rev-1", "new.md")
        return iter([Change("R100", ("old.md", "new.md"))])

    def entry_at(self, revision: str, path: str) -> StoredEntry | None:
        return self.entry if (revision, path) == ("rev-1", "old.md") else None

    def read_object(self, object_id: str) -> bytes:
        assert object_id == "obj-1"
        return b"hello"

    def latest_revision(self, path: str) -> str | None:
        return "rev-1" if path == "new.md" else None

    def matches_revision(self, revision: str, path: str) -> bool:
        return (revision, path) == ("rev-1", "new.md")


class TestPolicyOverAnotherEngine:
    """The revision-read policy needs the port, not git."""

    def test_a_note_is_followed_back_and_read(self, tmp_path: Path) -> None:
        engine = _MemoryEngine(tmp_path)
        commit = query._require_ancestor(engine, "r1")
        (tmp_path / "new.md").write_text("now")
        query._require_tracked(engine, tmp_path / "new.md", "new.md")
        historical = query._path_at_ref(
            engine.changes_since(commit, "new.md"), "new.md", "r1"
        )
        object_id, size = query._tree_entry(engine, commit, historical, "r1")
        assert historical == "old.md"
        assert query._blob_bytes(engine, object_id, 0, size) == b"hello"

    def test_an_unknown_revision_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(InvalidRequestError, match="is not a commit"):
            query._require_ancestor(_MemoryEngine(tmp_path), "nope")

    def test_an_entry_without_a_size_is_not_a_file(self, tmp_path: Path) -> None:
        engine = _MemoryEngine(tmp_path)
        engine.entry = StoredEntry("tree", False, "obj-2", None)
        with pytest.raises(InvalidRequestError, match="was not a file"):
            query._tree_entry(engine, "rev-1", "old.md", "r1")


def test_committed_revision_is_none_when_the_engine_cannot_say(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing tracked-file check yields no breadcrumb, not an error."""

    def fail(*_: object) -> bool:
        raise ValueError("git ls-files failed")

    monkeypatch.setattr(GitCliEngine, "is_recorded", fail)
    assert (
        query.committed_revision(
            git_repo, git_repo / "README.md", token=None, username=""
        )
        is None
    )
