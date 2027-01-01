"""The reading port's comparison operations, and the diff policy over any engine."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.git import query
from markdown_vault_core.git._cli_engine import _EMPTY_TREE_SHA, GitCliEngine
from markdown_vault_core.git._engine import (
    Change,
    Comparison,
    EngineError,
    RevisionChanges,
    RevisionInfo,
)
from markdown_vault_core.git.strategy import GitWriteSettings, GitWriteStrategy
from tests.fixtures.git import _git_commit, _git_head, _run_git
from tests.fixtures.one_engine import OneEngine

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path

    from markdown_vault_core.types import RevisionDiff

_BINARY = bytes(range(256)) * 4


def _history(monkeypatch: pytest.MonkeyPatch, repo: Path) -> dict[str, str]:
    """Add a note, rename it, edit it, add a binary; a day apart each."""
    made: dict[str, str] = {"root": _git_head(repo)}

    def on_day(day: int) -> None:
        when = f"2026-01-{day:02d}T12:00:00+01:00"
        monkeypatch.setenv("GIT_AUTHOR_DATE", when)
        monkeypatch.setenv("GIT_COMMITTER_DATE", when)

    on_day(10)
    made["added"] = _git_commit(repo, "old.md", "body\n" * 20, "add")
    on_day(11)
    _run_git(repo, "mv", "old.md", "ü new.md")
    _run_git(repo, "commit", "-qm", "rename")
    made["renamed"] = _git_head(repo)
    on_day(12)
    made["edited"] = _git_commit(repo, "ü new.md", "body\n" * 20 + "more\n", "edit")
    on_day(13)
    made["binary"] = _git_commit(repo, "b.bin", _BINARY, "binary")
    return made


@pytest.mark.medium
class TestGitCliEngineComparison:
    """Each comparison operation, against a real repository."""

    def test_revisions_since_names_the_path_at_each(
        self, git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        made = _history(monkeypatch, git_repo)
        engine = GitCliEngine(git_repo)
        note = str(git_repo / "ü new.md")
        found = engine.revisions_since(note, made["root"], None)
        assert [(r.revision, r.paths) for r in found] == [
            (made["edited"], ("ü new.md",)),
            (made["renamed"], ("ü new.md",)),
            (made["added"], ("old.md",)),
        ]
        assert found[0] == RevisionInfo(
            made["edited"],
            "2026-01-12T12:00:00+01:00",
            "",
            "edit",
            ("ü new.md",),
        )
        assert engine.revisions_since(note, made["root"], 1) == found[:1]
        assert engine.revisions_since(note, made["edited"], None) == []
        with pytest.raises(EngineError, match="git log failed listing commits since"):
            GitCliEngine(tmp_path).revisions_since("a.md", "HEAD", None)

    def test_outline_and_order_take_exactly_what_they_are_given(
        self, git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        made = _history(monkeypatch, git_repo)
        engine = GitCliEngine(git_repo)
        wanted = {made["added"], made["edited"]}
        assert engine.order_revisions(wanted) == [made["edited"], made["added"]]
        outlined = engine.outline_revisions(wanted)
        assert [(r.revision, r.author, r.subject, r.paths) for r in outlined] == [
            (made["edited"], "", "edit", ()),
            (made["added"], "", "add", ()),
        ]
        with pytest.raises(EngineError, match="Could not order"):
            GitCliEngine(tmp_path).order_revisions(wanted)
        with pytest.raises(EngineError, match="Could not outline"):
            GitCliEngine(tmp_path).outline_revisions(wanted)

    def test_has_parent(self, git_repo: Path, tmp_path: Path) -> None:
        root = _git_head(git_repo)
        child = _git_commit(git_repo, "a.md", "a", "add")
        engine = GitCliEngine(git_repo)
        assert engine.has_parent(child)
        assert not engine.has_parent(root)
        assert not GitCliEngine(tmp_path).has_parent(root)

    def test_empty_state(self, git_repo: Path, tmp_path: Path) -> None:
        assert GitCliEngine(git_repo).empty_state() == _EMPTY_TREE_SHA
        assert GitCliEngine(tmp_path).empty_state() == _EMPTY_TREE_SHA

    def test_empty_state_follows_the_repositorys_object_format(
        self, tmp_path: Path
    ) -> None:
        """The SHA-1 id is no object of a SHA-256 repository (#1286)."""
        init = subprocess.run(
            ["git", "-C", str(tmp_path), "init", "--object-format=sha256"],
            capture_output=True,
            text=True,
        )
        if init.returncode != 0:
            pytest.skip(f"git has no SHA-256 repositories here: {init.stderr.strip()}")
        empty = GitCliEngine(tmp_path).empty_state()
        assert len(empty) == 64
        assert _run_git(tmp_path, "cat-file", "-t", empty).strip() == "tree"

    def test_is_binary(
        self, git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        made = _history(monkeypatch, git_repo)
        engine = GitCliEngine(git_repo)
        binary = Comparison("b.bin", None, made["binary"])
        assert engine.is_binary(binary)
        assert engine.is_binary(
            Comparison("b.bin", engine.empty_state(), None, from_empty=True)
        )
        assert not engine.is_binary(Comparison("ü new.md", None, made["edited"]))
        assert not GitCliEngine(tmp_path).is_binary(binary)

    def test_render_compares_revisions_and_names(
        self, git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        made = _history(monkeypatch, git_repo)
        engine = GitCliEngine(git_repo)
        own = engine.render(Comparison("ü new.md", None, made["edited"]))
        assert "+more" in own
        assert "b/ü new.md" in own
        # The current state, by an absolute path, shows the same change.
        ranged = engine.render(
            Comparison(str(git_repo / "ü new.md"), made["renamed"], None)
        )
        assert ranged == own
        paired = engine.render(
            Comparison("ü new.md", made["added"], None, earlier_path="old.md")
        )
        assert "+more" in paired
        assert "-body" not in paired
        created = engine.render(
            Comparison("old.md", engine.empty_state(), made["added"], from_empty=True)
        )
        assert "new file mode" in created
        summary = engine.render(Comparison("b.bin", None, made["binary"]), summary=True)
        assert "b.bin | Bin 0 -> 1024 bytes" in summary

    def test_a_comparison_without_a_change_renders_nothing(
        self, git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        made = _history(monkeypatch, git_repo)
        engine = GitCliEngine(git_repo)
        unchanged = Comparison("b.bin", made["binary"], None)
        assert not engine.is_binary(unchanged)
        assert engine.render(unchanged) == ""

    def test_a_renamed_binary_is_compared_with_what_it_was(
        self, git_repo: Path
    ) -> None:
        """Only the pair shows a binary whose new version git reads as text (#342)."""
        common = b"\x89PNG\r\n\x1a\n" + b"\xaa" * 200
        (git_repo / "x.png").write_bytes(common + b"\x00" + b"\xbb" * 50)
        _run_git(git_repo, "add", "x.png")
        _run_git(git_repo, "commit", "-qm", "add")
        before = _git_head(git_repo)
        _run_git(git_repo, "mv", "x.png", "y.png")
        (git_repo / "y.png").write_bytes(common + b"\x11" + b"\xcc" * 50)
        _run_git(git_repo, "commit", "-qam", "rename")
        engine = GitCliEngine(git_repo)
        plain = Comparison("y.png", before, None)
        paired = plain._replace(earlier_path="x.png")
        assert not engine.is_binary(plain)
        assert engine.is_binary(paired)
        summary = engine.render(paired, summary=True)
        assert "x.png => y.png" in summary
        assert "Bin 259 -> 259 bytes" in summary

    def test_a_failed_render_carries_gits_own_account(
        self, git_repo: Path, tmp_path: Path
    ) -> None:
        root = _git_head(git_repo)
        with pytest.raises(EngineError, match=r"^fatal: "):
            GitCliEngine(git_repo).render(Comparison("README.md", None, root))
        with pytest.raises(EngineError, match=r"^fatal: "):
            GitCliEngine(tmp_path).render_first(root, "README.md")

    def test_render_first_shows_what_a_root_introduced(self, git_repo: Path) -> None:
        root = _git_head(git_repo)
        engine = GitCliEngine(git_repo)
        assert "+# Test" in engine.render_first(root, "README.md")
        assert "README.md | 1 +" in engine.render_first(root, "README.md", summary=True)

    def test_changes_between_reads_none_as_parent_and_now(
        self, git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        made = _history(monkeypatch, git_repo)
        engine = GitCliEngine(git_repo)
        rename = Change("R100", ("old.md", "ü new.md"))
        assert engine.changes_between(None, made["renamed"]) == (rename,)
        assert rename.paths in [
            c.paths for c in engine.changes_between(made["added"], None)
        ]


class _DiffEngine:
    """A scripted history with no git behind it.

    ``a`` created ``old.md`` and has no parent, ``r`` renamed it to ``new.md``
    without changing it, ``e`` edited it.
    """

    def __init__(self, root: Path, *, creation_listed: bool = True) -> None:
        self._root = root
        self._creation_listed = creation_listed
        self.binary_at: set[str | None] = set()
        self.asked: list[Comparison] = []
        self.limits: list[int | None] = []
        self.named = {"base": "base", "ba": "base"}
        self.dated = {"day 0": "base"}
        self.failure: Exception | None = None
        self.rendered: list[tuple[Comparison, bool]] = []
        self.patch = "patch\n"

    @property
    def root(self) -> Path:
        return self._root

    def keeps_history(self) -> bool:
        return True

    def has_history(self) -> bool:
        return True

    def resolve_revision(self, ref: str) -> str | None:
        return self.named.get(ref)

    def revision_before(self, when: str) -> str | None:
        return self.dated.get(when)

    def revisions_since(
        self, path: str, revision: str, limit: int | None
    ) -> Sequence[RevisionInfo]:
        assert (path, revision) == (str(self._root / "new.md"), "base")
        self.limits.append(limit)
        listed = [
            RevisionInfo("e", "day 3", "", "edit", ("new.md",)),
            RevisionInfo("r", "day 2", "", "rename", ("new.md",)),
            RevisionInfo("a", "day 1", "", "add", ("old.md",)),
        ]
        return listed[:limit]

    def revisions_changing(
        self,
        path: str,
        *,
        start: str | None = None,
        since: str | None = None,
        first_parent: bool = False,
    ) -> Sequence[RevisionChanges]:
        if first_parent:
            raise EngineError("no first-parent walk")
        assert (path, start, since) == (str(self._root / "new.md"), None, "base")
        walk = [
            RevisionChanges("e", (Change("M", ("new.md",)),)),
            RevisionChanges("r", (Change("R100", ("old.md", "new.md")),)),
        ]
        if self._creation_listed:
            walk.append(RevisionChanges("a", (Change("A", ("old.md",)),)))
        return walk

    def changes_between(
        self, earlier: str | None, later: str | None
    ) -> Sequence[Change]:
        if (earlier, later) in ((None, "r"), ("a", "r"), ("base", None)):
            return [Change("R100", ("old.md", "new.md"))]
        return []

    def empty_state(self) -> str:
        return "nothing"

    def has_parent(self, revision: str) -> bool:
        return revision != "a"

    def is_binary(self, comparison: Comparison) -> bool:
        self.asked.append(comparison)
        return comparison.later in self.binary_at

    def render(self, comparison: Comparison, *, summary: bool = False) -> str:
        self.rendered.append((comparison, summary))
        if self.failure is not None:
            raise self.failure
        if comparison.later == "a":
            raise EngineError("no parent")
        return "" if comparison.later == "r" and not summary else self.patch

    def render_first(self, revision: str, path: str, *, summary: bool = False) -> str:
        if path != "old.md":
            raise EngineError("nothing there")
        return f"\nfirst {revision} summary={summary}\n"

    def order_revisions(self, revisions: Iterable[str]) -> Sequence[str]:
        raise self.failure or EngineError(f"cannot order {revisions}")

    def outline_revisions(self, revisions: Iterable[str]) -> Sequence[RevisionInfo]:
        raise self.failure or EngineError(f"cannot outline {revisions}")

    def parents(self, revision: str) -> Sequence[str]:
        raise self.failure or EngineError(f"no parents of {revision}")


@pytest.mark.small
class TestComparisonPolicyOverAnotherEngine:
    """Choosing what to compare needs the port, not git."""

    def test_each_revision_is_compared_under_the_name_it_had(
        self, absent_dir: Path
    ) -> None:
        engine = _DiffEngine(absent_dir)
        diffs = query._per_revision_diffs(
            engine, absent_dir / "new.md", "base", None, summarize_binary=True
        )
        assert [(d.revision, d.timestamp, d.message) for d in diffs] == [
            ("e", "day 3", "edit"),
            ("r", "day 2", "rename"),
            ("a", "day 1", "add"),
        ]
        assert [d.diff for d in diffs] == [
            "patch\n",
            "old.md => new.md (renamed, no content change)\n",
            "first a summary=False\n",
        ]
        assert engine.rendered == [
            (Comparison("new.md", None, "e"), False),
            (Comparison("new.md", None, "r", earlier_path="old.md"), False),
            (Comparison("old.md", None, "a"), False),
        ]

    def test_the_limit_is_clamped_and_a_binary_summarized(
        self, absent_dir: Path
    ) -> None:
        engine = _DiffEngine(absent_dir)
        engine.binary_at = {"e"}
        (diff,) = query._per_revision_diffs(
            engine, absent_dir / "new.md", "base", 0, summarize_binary=True
        )
        assert diff.revision == "e"
        assert engine.rendered == [(Comparison("new.md", None, "e"), True)]
        for asked in (500, None):
            query._per_revision_diffs(
                engine, absent_dir / "new.md", "base", asked, summarize_binary=True
            )
        assert engine.limits == [1, 100, None]

    def test_each_revision_is_summarized_by_what_it_held_itself(
        self, absent_dir: Path
    ) -> None:
        """Text at ``e``, a binary when it was renamed and when it was created."""
        engine = _DiffEngine(absent_dir)
        engine.binary_at = {"r", "a"}
        diffs = query._per_revision_diffs(
            engine, absent_dir / "new.md", "base", None, summarize_binary=True
        )
        assert [d.diff for d in diffs] == [
            "patch\n",
            "patch\n",
            "first a summary=True\n",
        ]
        edit = Comparison("new.md", None, "e")
        rename = Comparison("new.md", None, "r", earlier_path="old.md")
        creation = Comparison("old.md", None, "a")
        assert engine.rendered == [(edit, False), (rename, True), (creation, True)]
        assert engine.asked == [
            edit,
            rename,
            creation,
            Comparison("old.md", "nothing", "a", from_empty=True),
        ]

    def test_an_oversized_revision_is_capped(self, absent_dir: Path) -> None:
        engine = _DiffEngine(absent_dir)
        engine.patch = "x" * (query._DIFF_MAX_BYTES + 7)
        (diff,) = query._per_revision_diffs(
            engine, absent_dir / "new.md", "base", 1, summarize_binary=False
        )
        assert diff.diff == (
            "x" * query._DIFF_MAX_BYTES + "\n[diff truncated: 7 bytes omitted]"
        )

    def test_a_range_is_compared_across_the_rename(self, absent_dir: Path) -> None:
        engine = _DiffEngine(absent_dir, creation_listed=False)
        engine.patch = "x" * (query._DIFF_MAX_BYTES + 7)
        diff = query._range_diff(
            engine, absent_dir / "new.md", "base", summarize_binary=False
        )
        assert diff.endswith("\n[diff truncated: 7 bytes omitted]")
        assert engine.rendered == [
            (Comparison("new.md", "base", None, earlier_path="old.md"), False)
        ]

    def test_a_note_born_in_the_range_is_compared_with_nothing(
        self, absent_dir: Path
    ) -> None:
        engine = _DiffEngine(absent_dir)
        engine.binary_at = {None}
        note = absent_dir / "new.md"
        assert query._range_diff(engine, note, "base", summarize_binary=True) == (
            "patch\n"
        )
        assert engine.rendered == [
            (Comparison(str(note), "nothing", None, from_empty=True), True)
        ]

    @pytest.mark.parametrize("binary", [False, True])
    def test_a_failed_comparison_is_the_callers_error(
        self, absent_dir: Path, binary: bool
    ) -> None:
        engine = _DiffEngine(absent_dir)
        engine.binary_at = {None, "a"} if binary else set()
        engine.failure = EngineError("boom")
        note = absent_dir / "new.md"
        summary = " summary" if binary else ""
        with pytest.raises(
            ValueError, match=f"^Could not compute diff{summary} against 'base': boom$"
        ) as ranged:
            query._range_diff(engine, note, "base", summarize_binary=True)
        with pytest.raises(
            ValueError, match=r"^Could not retrieve diff for commit 'e': boom$"
        ) as single:
            query._per_revision_diffs(
                engine, note, "base", None, summarize_binary=False
            )
        with pytest.raises(
            ValueError, match=r"^Could not retrieve diff for commit 'a': nothing there$"
        ):
            query._root_commit_diff(engine, "a", "x.md", summarize_binary=binary)
        # The revision was found, so neither is a refusal of the request (#1608).
        for raised in (ranged, single):
            assert not isinstance(raised.value, InvalidRequestError)

    def test_a_failed_supplement_costs_nothing(self, absent_dir: Path) -> None:
        engine = _DiffEngine(absent_dir)
        assert query._canonical_order(engine, {"e"}) == []
        assert query._commit_rows_for(engine, {"e"}, "new.md") == []
        assert query._parents(engine, "e") == []

    def test_undecodable_output_is_a_fault(self, absent_dir: Path) -> None:
        engine = _DiffEngine(absent_dir)
        engine.failure = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")
        with pytest.raises(UnicodeDecodeError):
            query._canonical_order(engine, {"e"})
        with pytest.raises(UnicodeDecodeError):
            query._commit_rows_for(engine, {"e"}, "new.md")
        with pytest.raises(UnicodeDecodeError):
            query._parents(engine, "e")
        with pytest.raises(UnicodeDecodeError):
            query._range_diff(
                engine, absent_dir / "new.md", "base", summarize_binary=False
            )


def _diff(
    engine: _DiffEngine,
    ref: str | None,
    since: str | None = None,
    *,
    per_revision: bool = False,
) -> str | list[RevisionDiff]:
    """Ask for the diff of ``new.md``, as the store does."""
    return query.get_file_diff(
        engine.root,
        engine.root / "new.md",
        ref,
        per_revision,
        since,
        token=None,
        username="",
        engines=OneEngine(engine),  # type: ignore[arg-type]
    )


@pytest.mark.small
class TestTheRevisionToCompareWith:
    """Settling the base of a diff, before anything is compared."""

    def test_a_date_stands_for_the_revision_it_names(self, absent_dir: Path) -> None:
        engine = _DiffEngine(absent_dir, creation_listed=False)
        assert _diff(engine, None, "day 0") == "patch\n"
        assert engine.rendered == [
            (Comparison("new.md", "base", None, earlier_path="old.md"), False)
        ]
        diffs = _diff(engine, None, "day 0", per_revision=True)
        assert [d.revision for d in diffs if not isinstance(d, str)] == ["e", "r"]

    def test_a_date_before_every_revision_has_nothing_to_compare(
        self, absent_dir: Path
    ) -> None:
        engine = _DiffEngine(absent_dir)
        assert _diff(engine, None, "day -1") == ""
        assert _diff(engine, None, "day -1", per_revision=True) == []
        assert engine.rendered == []

    def test_a_short_id_is_compared_by_the_full_one(self, absent_dir: Path) -> None:
        engine = _DiffEngine(absent_dir, creation_listed=False)
        assert _diff(engine, "ba") == "patch\n"
        assert engine.rendered[0][0].earlier == "base"

    def test_an_unknown_revision_is_the_callers_to_correct(
        self, absent_dir: Path
    ) -> None:
        engine = _DiffEngine(absent_dir)
        with pytest.raises(InvalidRequestError, match=r"^'deadbeef' is not a revision"):
            _diff(engine, "deadbeef")
        assert engine.rendered == []

    def test_a_name_is_resolved_across_one_revision(self, absent_dir: Path) -> None:
        engines = OneEngine(_DiffEngine(absent_dir))  # type: ignore[arg-type]
        resolved = query.resolve_path_at_ref(
            absent_dir, "a", "new.md", None, to_ref="r", engines=engines
        )
        assert resolved == "old.md"


@pytest.mark.small
def test_the_store_passes_on_what_it_is_asked(absent_dir: Path) -> None:
    engine = _DiffEngine(absent_dir)
    engine.binary_at = {"e", None}
    store = GitWriteStrategy(
        GitWriteSettings(
            engines=OneEngine(engine),  # type: ignore[arg-type]
            enable_pull=False,
            enable_push=False,
            git_lfs=False,
        )
    )
    note = absent_dir / "new.md"
    edit = Comparison("new.md", None, "e")
    try:
        diffs = store.get_file_diff(
            absent_dir, note, None, True, "day 0", 1, summarize_binary=True
        )
        assert [d.revision for d in diffs if not isinstance(d, str)] == ["e"]
        assert engine.rendered == [(edit, True)]
        store.get_file_diff(absent_dir, note, "base", True, limit=1)
        assert engine.rendered[1:] == [(edit, False)]
        assert store.get_file_diff(absent_dir, note, "base", False) == "patch\n"
    finally:
        store.close()
