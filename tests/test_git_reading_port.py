"""The reading port: the git command-line engine, and the policy over any engine."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.git import query
from markdown_vault_core.git._cli_engine import _RENAME_THRESHOLD, GitCliEngine
from markdown_vault_core.git._engine import (
    RENAME_SIMILARITY_PERCENT,
    Change,
    EngineError,
    RevisionChanges,
    StoredEntry,
)
from tests.fixtures.git import _git_commit, _git_head, _run_git

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence


def _renamed_note(repo: Path) -> tuple[str, str, str]:
    """Commit ``old.md``, rename it to ``new.md``, edit it; return the three ids."""
    added = _git_commit(repo, "old.md", "body\n" * 20, "add")
    _run_git(repo, "mv", "old.md", "new.md")
    _run_git(repo, "commit", "-qm", "rename")
    renamed = _git_head(repo)
    edited = _git_commit(repo, "new.md", "body\n" * 20 + "more\n", "edit")
    return added, renamed, edited


class TestGitCliEngine:
    """Each operation, against a real repository."""

    @pytest.mark.medium
    def test_resolve_revision_returns_the_full_id(self, git_repo: Path) -> None:
        head = _git_head(git_repo)
        engine = GitCliEngine(git_repo)
        assert engine.root == git_repo
        assert engine.resolve_revision(head[:8]) == head

    @pytest.mark.medium
    def test_resolve_revision_is_none_for_no_commit(self, git_repo: Path) -> None:
        engine = GitCliEngine(git_repo)
        assert engine.resolve_revision("deadbeef") is None
        for other_object in ("HEAD:README.md", "HEAD^{tree}"):
            found = _run_git(git_repo, "rev-parse", other_object).strip()
            assert engine.resolve_revision(found) is None

    @pytest.mark.medium
    def test_resolve_revision_raises_outside_a_repository(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="rev-parse failed"):
            GitCliEngine(tmp_path).resolve_revision("HEAD")

    @pytest.mark.medium
    def test_has_history(self, git_repo: Path, tmp_path: Path) -> None:
        assert GitCliEngine(git_repo).has_history()
        unborn = tmp_path / "unborn"
        unborn.mkdir()
        _run_git(unborn, "init", "-q")
        assert not GitCliEngine(unborn).has_history()

    @pytest.mark.medium
    def test_is_ancestor(self, git_repo: Path) -> None:
        first = _git_head(git_repo)
        _git_commit(git_repo, "a.md", "a", "add a")
        _run_git(git_repo, "checkout", "-q", "-b", "side", first)
        side = _git_commit(git_repo, "b.md", "b", "add b")
        _run_git(git_repo, "checkout", "-q", "-")
        engine = GitCliEngine(git_repo)
        assert engine.is_ancestor(first)
        assert not engine.is_ancestor(side)

    @pytest.mark.medium
    def test_is_ancestor_raises_for_an_unknown_object(self, git_repo: Path) -> None:
        with pytest.raises(ValueError, match="merge-base failed"):
            GitCliEngine(git_repo).is_ancestor("0" * 40)

    @pytest.mark.medium
    def test_is_recorded(self, git_repo: Path, tmp_path: Path) -> None:
        (git_repo / "untracked.md").write_text("x")
        engine = GitCliEngine(git_repo)
        assert engine.is_recorded("README.md")
        assert not engine.is_recorded("untracked.md")
        with pytest.raises(ValueError, match="ls-files failed"):
            GitCliEngine(tmp_path).is_recorded("README.md")

    @pytest.mark.medium
    def test_changes_since_follows_a_rename(self, git_repo: Path) -> None:
        start = _git_commit(git_repo, "old.md", "body\n" * 20, "add")
        _run_git(git_repo, "mv", "old.md", "new.md")
        _run_git(git_repo, "commit", "-qm", "rename")
        _git_commit(git_repo, "new.md", "body\n" * 20 + "more\n", "edit")
        changes = list(GitCliEngine(git_repo).changes_since(start, "new.md"))
        assert [c.status[0] for c in changes] == ["M", "R"]
        assert changes[1].paths == ("old.md", "new.md")

    @pytest.mark.medium
    def test_changes_since_raises_on_call(self, git_repo: Path) -> None:
        with pytest.raises(ValueError, match="Could not read history"):
            GitCliEngine(git_repo).changes_since("0" * 40, "README.md")

    @pytest.mark.medium
    def test_revisions_changing_lists_each_revision(self, git_repo: Path) -> None:
        added, renamed, edited = _renamed_note(git_repo)
        engine = GitCliEngine(git_repo)
        found = engine.revisions_changing("new.md")
        assert [r.revision for r in found] == [edited, renamed, added]
        assert [c.status[0] for r in found for c in r.changes] == ["M", "R", "A"]
        assert found[1].changes[0].paths == ("old.md", "new.md")
        # An absolute path inside the worktree names the same note.
        assert engine.revisions_changing(str(git_repo / "new.md")) == found
        assert engine.revisions_changing("new.md", since=added) == found[:2]

    @pytest.mark.medium
    def test_revisions_changing_first_parent_from_a_start(self, git_repo: Path) -> None:
        added, renamed, _edited = _renamed_note(git_repo)
        engine = GitCliEngine(git_repo)
        found = engine.revisions_changing("new.md", start=renamed, first_parent=True)
        assert [r.revision for r in found] == [renamed, added]
        bounded = engine.revisions_changing(
            "new.md", start=renamed, since=added, first_parent=True
        )
        assert [r.revision for r in bounded] == [renamed]

    @pytest.mark.medium
    def test_revisions_changing_raises_on_failure(self, git_repo: Path) -> None:
        with pytest.raises(ValueError, match="Could not read the history"):
            GitCliEngine(git_repo).revisions_changing("README.md", since="0" * 40)

    @pytest.mark.medium
    def test_parents(self, git_repo: Path) -> None:
        root = _git_head(git_repo)
        second = _git_commit(git_repo, "a.md", "a", "add a")
        engine = GitCliEngine(git_repo)
        assert engine.parents(root) == []
        assert engine.parents(second) == [root]
        with pytest.raises(ValueError, match="rev-list failed"):
            engine.parents("0" * 40)

    @pytest.mark.medium
    def test_changes_between_pairs_a_rename(self, git_repo: Path) -> None:
        added, renamed, edited = _renamed_note(git_repo)
        engine = GitCliEngine(git_repo)
        (change,) = engine.changes_between(added, edited)
        assert (change.status[0], change.paths) == ("R", ("old.md", "new.md"))
        assert engine.changes_between(renamed, renamed) == ()
        with pytest.raises(ValueError, match="diff failed"):
            engine.changes_between("0" * 40, edited)

    @pytest.mark.small
    def test_the_rename_flag_comes_from_the_port(self) -> None:
        assert RENAME_SIMILARITY_PERCENT == 30
        assert _RENAME_THRESHOLD == "--find-renames=30"

    @pytest.mark.medium
    def test_entry_at_and_read_object(self, git_repo: Path) -> None:
        head = _git_head(git_repo)
        engine = GitCliEngine(git_repo)
        entry = engine.entry_at(head, "README.md")
        assert entry is not None
        assert (entry.kind, entry.is_symlink, entry.size) == ("blob", False, 7)
        assert engine.read_object(entry.object_id) == b"# Test\n"
        assert engine.entry_at(head, "absent.md") is None

    @pytest.mark.medium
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

    @pytest.mark.medium
    def test_entry_at_and_read_object_raise_on_failure(self, git_repo: Path) -> None:
        engine = GitCliEngine(git_repo)
        with pytest.raises(ValueError, match="ls-tree failed"):
            engine.entry_at("0" * 40, "README.md")
        with pytest.raises(ValueError, match="Could not read object"):
            engine.read_object("0" * 40)

    @pytest.mark.medium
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
            raise EngineError("engine down")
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

    @pytest.mark.medium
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

    @pytest.mark.small
    def test_an_unknown_revision_is_refused(self, absent_dir: Path) -> None:
        with pytest.raises(
            InvalidRequestError, match="is not a revision of this vault"
        ):
            query._require_ancestor(_MemoryEngine(absent_dir), "nope")

    @pytest.mark.small
    def test_an_entry_without_a_size_is_not_a_file(self, absent_dir: Path) -> None:
        engine = _MemoryEngine(absent_dir)
        engine.entry = StoredEntry("tree", False, "obj-2", None)
        with pytest.raises(InvalidRequestError, match="was not a file"):
            query._tree_entry(engine, "rev-1", "old.md", "r1")


def _rev(revision: str, *records: tuple[str, ...]) -> RevisionChanges:
    """Build one revision's records from ``(status, *paths)`` tuples."""
    return RevisionChanges(revision, tuple(Change(r[0], r[1:]) for r in records))


class _HistoryEngine:
    """A scripted history with no git behind it.

    ``trunk`` is renamed ``old.md`` to ``new.md`` by the merge ``m``, whose
    other parent ``b`` had renamed it to ``branch.md``; ``a`` created it.
    """

    walks: dict[tuple[str, str | None, bool], list[RevisionChanges]]

    def __init__(self, failure: Exception | None = None) -> None:
        self._failure = failure
        self.walks = {
            ("new.md", None, True): [
                _rev("e", ("M", "new.md")),
                _rev("m", ("R096", "old.md", "new.md")),
                _rev("a", ("A", "old.md")),
            ],
            ("branch.md", "b", True): [
                _rev("b", ("R100", "old.md", "branch.md")),
                _rev("a", ("A", "old.md")),
            ],
            ("/vault/new.md", None, False): [
                _rev("e", ("M", "new.md")),
                _rev("b", ("M", "old.md")),
                _rev("a", ("A", "old.md")),
                _rev("stranger", ("D", "old.md")),
            ],
        }

    def revisions_changing(
        self,
        path: str,
        *,
        start: str | None = None,
        since: str | None = None,
        first_parent: bool = False,
    ) -> Sequence[RevisionChanges]:
        if self._failure is not None:
            raise self._failure
        assert since is None
        return self.walks[path, start, first_parent]

    def parents(self, revision: str) -> Sequence[str]:
        if self._failure is not None:
            raise self._failure
        return {"e": ["m"], "m": ["t", "b"], "b": ["a"], "a": []}[revision]

    def changes_between(self, earlier: str, later: str) -> Sequence[Change]:
        if self._failure is not None:
            raise self._failure
        assert (earlier, later) == ("b", "m")
        return [
            Change("C100", ("x.md", "new.md")),
            Change("R090", ("branch.md", "new.md")),
        ]


@pytest.mark.small
class TestNamingPolicyOverAnotherEngine:
    """Working out a note's names needs the port, not git."""

    def test_names_are_recovered_through_a_merge_and_its_branch(self) -> None:
        segment = query._NameSegment
        assert query._name_segments(_HistoryEngine(), "new.md") == [
            segment("new.md", "m", "t", None),
            segment("old.md", "a", None, "m"),
            segment("branch.md", "b", "a", "b"),
            segment("old.md", "a", None, "b"),
        ]

    def test_the_lineage_stops_at_the_notes_creation(self) -> None:
        lineage = query._lineage(_HistoryEngine(), Path("/vault/new.md"), "new.md")
        assert lineage == query._Lineage({"e", "b", "a"}, True)

    def test_a_failing_engine_leaves_each_answer_unknown(self) -> None:
        engine = _HistoryEngine(EngineError("engine down"))
        assert query._lineage(engine, Path("/vault/new.md"), "new.md") == (
            query._Lineage(None, False)
        )
        assert query._name_segments(engine, "new.md") == []
        assert query._parents(engine, "m") == []
        assert query._renamed_from(engine, "b", "new.md", "m") is None

    def test_undecodable_output_is_a_fault_not_a_fallback(self) -> None:
        engine = _HistoryEngine(UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"))
        with pytest.raises(UnicodeDecodeError):
            query._lineage(engine, Path("/vault/new.md"), "new.md")
        with pytest.raises(UnicodeDecodeError):
            query._name_segments(engine, "new.md")
        with pytest.raises(UnicodeDecodeError):
            query._renamed_from(engine, "b", "new.md", "m")


@pytest.mark.medium
def test_committed_revision_is_none_when_the_engine_cannot_say(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing tracked-file check yields no breadcrumb, not an error."""

    def fail(*_: object) -> bool:
        raise EngineError("git ls-files failed")

    monkeypatch.setattr(GitCliEngine, "is_recorded", fail)
    assert (
        query.committed_revision(
            git_repo, git_repo / "README.md", token=None, username=""
        )
        is None
    )
