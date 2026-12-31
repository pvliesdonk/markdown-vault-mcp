"""The reading port's listing operations, and the history listing over any engine."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.git import query
from markdown_vault_core.git._cli_engine import GitCliEngine
from markdown_vault_core.git._engine import (
    Change,
    EngineError,
    RevisionChanges,
    RevisionInfo,
    Window,
)
from markdown_vault_core.git._engines import GitCommandLine
from tests.fixtures.git import _git_commit, _git_head, _run_git

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path


def _dated_commit(
    monkeypatch: pytest.MonkeyPatch, repo: Path, name: str, content: str, day: int
) -> str:
    """Commit *name* with both dates set to ``2026-01-<day>`` at noon, UTC+1."""
    when = f"2026-01-{day:02d}T12:00:00+01:00"
    monkeypatch.setenv("GIT_AUTHOR_DATE", when)
    monkeypatch.setenv("GIT_COMMITTER_DATE", when)
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    return _git_commit(repo, name, content, f"day {day}")


def _renamed_note(repo: Path) -> tuple[str, str, str]:
    """Commit ``old.md``, rename it to ``new.md``, edit it; return the three ids."""
    added = _git_commit(repo, "old.md", "body\n" * 20, "add")
    _run_git(repo, "mv", "old.md", "new.md")
    _run_git(repo, "commit", "-qm", "rename")
    renamed = _git_head(repo)
    edited = _git_commit(repo, "new.md", "body\n" * 20 + "more\n", "edit")
    return added, renamed, edited


@pytest.mark.medium
class TestGitCliEngineListing:
    """Each listing operation, against a real repository."""

    def test_revision_before(
        self, git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = _dated_commit(monkeypatch, git_repo, "a.md", "a", 10)
        _dated_commit(monkeypatch, git_repo, "b.md", "b", 20)
        engine = GitCliEngine(git_repo)
        assert engine.revision_before("2026-01-10T12:00:00+01:00") == first
        assert engine.revision_before("2026-01-15T00:00:00+01:00") == first
        assert engine.revision_before("2001-01-01T00:00:00+01:00") is None
        with pytest.raises(ValueError, match="rev-list failed while resolving"):
            GitCliEngine(tmp_path).revision_before("2026-01-15T00:00:00+01:00")

    def test_revisions_under_reports_the_paths_changed(
        self, git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = _dated_commit(monkeypatch, git_repo, "dir/a b.md", "a", 10)
        second = _dated_commit(monkeypatch, git_repo, "dir/ü.md", "u", 20)
        _dated_commit(monkeypatch, git_repo, "elsewhere.md", "e", 25)
        engine = GitCliEngine(git_repo)
        found = engine.revisions_under("dir", Window(10))
        assert [(r.revision, r.paths) for r in found] == [
            (second, ("dir/ü.md",)),
            (first, ("dir/a b.md",)),
        ]
        assert found[0] == RevisionInfo(
            second,
            "2026-01-20T12:00:00+01:00",
            "Test <test@test.com>",
            "day 20",
            ("dir/ü.md",),
        )
        # An absolute path inside the worktree names the same directory.
        assert engine.revisions_under(str(git_repo / "dir"), Window(10)) == found
        assert engine.revisions_under("dir", Window(1)) == found[:1]

    def test_revisions_under_bounds_by_date(
        self, git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = _dated_commit(monkeypatch, git_repo, "dir/a.md", "a", 10)
        second = _dated_commit(monkeypatch, git_repo, "dir/b.md", "b", 20)
        engine = GitCliEngine(git_repo)

        def listed(**bounds: str) -> list[str]:
            return [
                r.revision for r in engine.revisions_under("dir", Window(9, **bounds))
            ]

        assert listed(from_date="2026-01-15T00:00:00+01:00") == [second]
        assert listed(to_date="2026-01-15T00:00:00+01:00") == [first]
        # A bound that is exactly a revision's date includes it; "" is no bound.
        assert listed(from_date="2026-01-20T12:00:00+01:00", to_date="") == [second]
        assert listed(from_date="", to_date="2026-01-10T12:00:00+01:00") == [first]
        between = ("2026-01-15T00:00:00+01:00", "2026-01-17T00:00:00+01:00")
        assert listed(from_date=between[0], to_date=between[1]) == []

    def test_revisions_under_names_only_what_changed_inside(
        self, git_repo: Path
    ) -> None:
        (git_repo / "dir").mkdir()
        (git_repo / "dir" / "a.md").write_text("a")
        (git_repo / "beside.md").write_text("b")
        _run_git(git_repo, "add", "-A")
        _run_git(git_repo, "commit", "-qm", "both")
        (found,) = GitCliEngine(git_repo).revisions_under("dir", Window(10))
        assert found.paths == ("dir/a.md",)

    def test_revisions_under_names_what_was_removed_too(self, git_repo: Path) -> None:
        _git_commit(git_repo, "café.md", "one\n", "add")
        _run_git(git_repo, "rm", "-q", "café.md")
        _git_commit(git_repo, "résumé.md", "quite another text\n", "replace")
        (found,) = GitCliEngine(git_repo).revisions_under(str(git_repo), Window(1))
        assert found.paths == ("café.md", "résumé.md")

    def test_revisions_under_keeps_names_git_would_quote(self, git_repo: Path) -> None:
        """NUL framing and raw capture keep CR and CRLF distinct from LF (#1290)."""
        (git_repo / "dir").mkdir()
        markers = ('quo"te', "ta\tb", "new\nline", "\r", "\r\n", "\n", "\t", "é")
        names = [f"dir/{marker}note.md" for marker in markers]
        for name in names:
            (git_repo / name).write_text("x\n")
        _run_git(git_repo, "add", "--", *names)
        _run_git(git_repo, "commit", "-qm", "add")
        (found,) = GitCliEngine(git_repo).revisions_under("dir", Window(10))
        assert sorted(found.paths) == sorted(names)

    def test_revisions_following_crosses_a_rename(self, git_repo: Path) -> None:
        added, renamed, edited = _renamed_note(git_repo)
        engine = GitCliEngine(git_repo)
        found = engine.revisions_following("new.md", Window(10))
        assert [r.revision for r in found] == [edited, renamed, added]
        assert [r.subject for r in found] == ["edit", "rename", "add"]
        assert all(r.paths == () for r in found)
        assert engine.revisions_following("new.md", Window(2)) == found[:2]

    def test_a_failed_listing_raises(self, tmp_path: Path) -> None:
        engine = GitCliEngine(tmp_path)
        with pytest.raises(ValueError, match="git log failed"):
            engine.revisions_under("dir", Window(1))
        with pytest.raises(ValueError, match="git log failed"):
            engine.revisions_following("note.md", Window(1))

    def test_revisions_touching_stays_with_one_name(self, git_repo: Path) -> None:
        added, renamed, edited = _renamed_note(git_repo)
        engine = GitCliEngine(git_repo)
        every = Window()

        def touching(path: str, window: Window = every, **bounds: Any) -> list[str]:
            return engine.revisions_touching(path, window=window, **bounds)

        assert touching("new.md") == [edited, renamed]
        assert touching("old.md") == [renamed, added]
        assert touching("old.md", start=added) == [added]
        assert touching("new.md", exclude=[renamed]) == [edited]
        assert touching("new.md", Window(1)) == [edited]
        assert touching("new.md", Window(to_date="2001-01-01")) == []
        with pytest.raises(ValueError, match="Could not list the revisions"):
            touching("new.md", start="0" * 40)

    def test_describe_revisions_orders_what_it_is_given(
        self, git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = _dated_commit(monkeypatch, git_repo, "a.md", "a", 10)
        _dated_commit(monkeypatch, git_repo, "b.md", "b", 15)
        third = _dated_commit(monkeypatch, git_repo, "c.md", "c", 20)
        engine = GitCliEngine(git_repo)
        for given in ([first, third], [third, first]):
            found = engine.describe_revisions(given)
            assert [(r.revision, r.subject, r.paths) for r in found] == [
                (third, "day 20", ()),
                (first, "day 10", ()),
            ]
        with pytest.raises(ValueError, match="Could not describe"):
            engine.describe_revisions(["0" * 40])

    def test_a_first_parent_walk_starts_at_the_current_state(
        self, git_repo: Path
    ) -> None:
        _renamed_note(git_repo)
        engine = GitCliEngine(git_repo)
        walked = engine.revisions_changing("new.md", first_parent=True)
        assert len(walked) == 3
        assert walked == engine.revisions_changing(
            "new.md", start="HEAD", first_parent=True
        )


def _info(revision: str, *paths: str) -> RevisionInfo:
    return RevisionInfo(
        revision, f"date-{revision}", "A <a@b>", f"msg {revision}", paths
    )


def _rev(revision: str, *records: tuple[str, ...]) -> RevisionChanges:
    return RevisionChanges(revision, tuple(Change(r[0], r[1:]) for r in records))


class _ListingEngine:
    """A scripted history with no git behind it.

    ``a`` created ``old.md``, ``m`` renamed it to ``new.md`` and ``e`` edited
    it; ``stranger`` held the name ``old.md`` before.  The following walk
    stops short at ``e`` and runs on into ``stranger``.
    """

    def __init__(self, root: Path, failing: dict[str, Exception] | None = None) -> None:
        self.root = root
        self.failing = failing or {}
        self.calls: list[tuple[Any, ...]] = []

    def _called(self, name: str, *args: object) -> None:
        self.calls.append((name, *args))
        if name in self.failing:
            raise self.failing[name]

    def has_history(self) -> bool:
        return True

    def revisions_under(
        self,
        path: str,
        window: Window,
    ) -> Sequence[RevisionInfo]:
        self._called("under", path, *window)
        return [_info("e", "vault/new.md", "outside.md"), _info("a", "vault/old.md")]

    def revisions_following(
        self,
        path: str,
        window: Window,
    ) -> Sequence[RevisionInfo]:
        self._called("following", path, *window)
        return [_info("e", "ignored.md"), _info("stranger")]

    def revisions_changing(
        self,
        path: str,
        *,
        start: str | None = None,
        since: str | None = None,
        first_parent: bool = False,
    ) -> Sequence[RevisionChanges]:
        assert path.endswith("new.md")
        assert (start, since) == (None, None)
        walk = [
            _rev("e", ("M", "vault/new.md")),
            _rev("m", ("R090", "vault/old.md", "vault/new.md")),
            _rev("a", ("A", "vault/old.md")),
        ]
        return walk if first_parent else [*walk, _rev("stranger", ("D", "x"))]

    def parents(self, revision: str) -> Sequence[str]:
        return {"m": ["t"], "a": []}[revision]

    def revisions_touching(
        self,
        path: str,
        *,
        start: str | None = None,
        exclude: Sequence[str] = (),
        window: Window,
    ) -> Sequence[str]:
        self._called("touching", path, start, list(exclude), *window)
        return {"vault/new.md": ["e", "m"], "vault/old.md": ["m", "a"]}[path]

    def describe_revisions(self, revisions: Iterable[str]) -> Sequence[RevisionInfo]:
        self._called("describe", sorted(revisions))
        return [_info("e"), _info("m"), _info("a")]


@pytest.fixture
def listing(absent_dir: Path, monkeypatch: pytest.MonkeyPatch) -> _ListingEngine:
    """Serve :func:`query.get_file_history` from a :class:`_ListingEngine`."""
    engine = _ListingEngine(absent_dir.resolve())
    monkeypatch.setattr(GitCommandLine, "engine", lambda _self, _root, _env: engine)
    return engine


def _history(engine: _ListingEngine, name: str | None, **kwargs: Any) -> list[Any]:
    vault = engine.root / "vault"
    kwargs.setdefault("limit", 10)
    return query.get_file_history(
        engine.root,
        vault,
        None if name is None else vault / name,
        kwargs.pop("since", None),
        token=None,
        username="",
        **kwargs,
    )


@pytest.mark.small
class TestListingPolicyOverAnotherEngine:
    """Listing a document's history needs the port, not git."""

    def test_a_note_is_listed_under_every_name_it_carried(
        self, listing: _ListingEngine
    ) -> None:
        entries = _history(listing, "new.md", since="s", until="u", limit=500)
        assert [e.revision for e in entries] == ["e", "m", "a"]
        first = entries[0]
        assert (first.timestamp, first.author, first.message) == (
            "date-e",
            "A <a@b>",
            "msg e",
        )
        assert all(e.paths_changed == [] for e in entries)
        note = str(listing.root / "vault" / "new.md")
        assert listing.calls == [
            ("following", note, 100, "s", "u"),
            ("touching", "vault/new.md", None, ["t"], 100, "s", "u"),
            ("touching", "vault/old.md", "m", [], 100, "s", "u"),
            ("describe", ["a", "e", "m"]),
        ]

    def test_the_limit_caps_the_supplemented_listing(
        self, listing: _ListingEngine
    ) -> None:
        assert [e.revision for e in _history(listing, "new.md", limit=2)] == ["e", "m"]
        assert [e.revision for e in _history(listing, "new.md", limit=0)] == ["e"]

    def test_a_directory_is_listed_with_vault_relative_paths(
        self, listing: _ListingEngine
    ) -> None:
        entries = _history(listing, "sub", is_dir=True)
        assert [(e.revision, e.paths_changed) for e in entries] == [
            ("e", ["new.md", "outside.md"]),
            ("a", ["old.md"]),
        ]
        assert _history(listing, None) == entries
        vault = listing.root / "vault"
        assert listing.calls == [
            ("under", str(vault / "sub"), 10, None, None),
            ("under", str(vault), 10, None, None),
        ]

    @pytest.mark.parametrize("operation", ["touching", "describe"])
    def test_a_failed_supplement_costs_nothing(
        self, listing: _ListingEngine, operation: str
    ) -> None:
        listing.failing[operation] = EngineError("engine down")
        assert [e.revision for e in _history(listing, "new.md")] == ["e"]

    @pytest.mark.parametrize("operation", ["following", "touching", "describe"])
    def test_undecodable_output_is_a_fault(
        self, listing: _ListingEngine, operation: str
    ) -> None:
        listing.failing[operation] = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")
        with pytest.raises(UnicodeDecodeError):
            _history(listing, "new.md")

    def test_a_failed_listing_is_the_callers_error(
        self, listing: _ListingEngine
    ) -> None:
        listing.failing["following"] = ValueError("git log failed: boom")
        with pytest.raises(ValueError, match="git log failed: boom"):
            _history(listing, "new.md")
