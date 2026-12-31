"""Shared real-repository scenarios for versioned stores (#1307).

Each runs once for every registered engine that keeps a history (#2517):
``tests/fixtures/git_engines.py`` builds the store, and no scenario names an
engine.
"""

from __future__ import annotations

import os
import subprocess
import threading
from typing import TYPE_CHECKING

import frontmatter
import pytest

from markdown_vault_core._commit_scope import bound_commit_scope
from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.git import _engines
from markdown_vault_core.git import strategy as strategy_module
from markdown_vault_core.git.types import (
    PULL_OUTCOME_CONFLICTS_KEPT,
    RevisionQuery,
)
from markdown_vault_core.vault import Vault, VaultSettings
from markdown_vault_mcp.config_sections.git import VERSION_CONTROL_VALUES
from tests.fixtures.git import (
    GitRepoPair,
    _git_clone,
    _git_commit,
    _git_head,
    _run_git,
    served_bytes,
    unfinished_operations,
)
from tests.fixtures.git_engines import StoreMaker, keeps_history, scenario_store
from tests.fixtures.git_engines import make_store as make_store
from tests.fixtures.git_engines import store as store
from tests.fixtures.git_engines import version_control as version_control

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_core.facets.writer import WriterFacet
    from markdown_vault_core.git._engine import Engine
    from markdown_vault_core.git.strategy import GitWriteStrategy


pytestmark = pytest.mark.medium


def test_which_registered_engines_keep_a_history(
    tmp_path: Path,
    isolated_git: None,  # noqa: ARG001
) -> None:
    """Every registered value is stated here: the scenarios run for the ``True`` ones."""
    kept = {}
    for value in VERSION_CONTROL_VALUES:
        (tmp_path / value).mkdir()
        kept[value] = keeps_history(value, tmp_path / value)
    assert kept == {"git": True, "none": False}


def _paths(repo: Path, *args: str) -> set[str]:
    raw = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True
    ).stdout
    return {os.fsdecode(path) for path in raw.split(b"\0") if path}


def _bounded(repo: Path, expected: set[str]) -> None:
    assert (
        _paths(
            repo,
            "diff-tree",
            "--no-commit-id",
            "--name-only",
            "--no-renames",
            "-r",
            "-z",
            "HEAD",
        )
        == expected
    )
    assert _paths(repo, "diff", "--cached", "--name-only", "-z") == {"unrelated.md"}
    assert _run_git(repo, "show", ":unrelated.md") == "staged change\n"
    assert _run_git(repo, "show", "HEAD:unrelated.md") == "original\n"


_NAMES = [
    "star*.md",
    ":name.md",
    "question?.md",
    "bracket[1].md",
    "close].md",
    "return\r.md",
    "newline\n.md",
    'quote".md',
    "tab\t.md",
    "café.md",
    "-dash.md",
    "trailing.md ",
]


@pytest.mark.parametrize("name", _NAMES)
def test_literal_lifecycle_keeps_unrelated_index_entry(
    git_repo: Path, store: GitWriteStrategy, name: str
) -> None:
    """Writes, reads and renames retain exact names and never commit other work."""
    if os.name == "nt" and (name.endswith(" ") or any(c in name for c in '*?\r\n"\t')):
        pytest.skip("Windows cannot create these filename characters")
    repo = git_repo
    matching = {
        "star*.md": "starX.md",
        "question?.md": "questionX.md",
        "bracket[1].md": "bracket1.md",
    }
    sibling_name = matching.get(name)
    if sibling_name is not None:
        _git_commit(repo, sibling_name, "sibling original\n", "seed sibling")
        _git_commit(
            repo,
            sibling_name.replace(".md", "-renamed.md"),
            "other original\n",
            "seed other sibling",
        )
    unrelated = repo / "unrelated.md"
    unrelated.write_bytes(b"original\n")
    _run_git(repo, "add", "unrelated.md")
    _run_git(repo, "commit", "-qm", "seed unrelated")
    unrelated.write_bytes(b"staged change\n")
    _run_git(repo, "add", "unrelated.md")

    note = repo / name
    body = "".join(f"line {i}\n" for i in range(30))
    note.write_bytes(body.encode("utf-8"))
    store(note, body, "write")
    first = _git_head(repo)
    _bounded(repo, {name})
    if sibling_name is not None:
        (repo / sibling_name).write_bytes(b"sibling-only change\n")
        _run_git(repo, "commit", "-qm", "sibling edit", "--only", "--", sibling_name)
    note.write_bytes((body + "updated\n").encode("utf-8"))
    store(note, body + "updated\n", "edit")
    _bounded(repo, {name})
    renamed = repo / name.replace(".md", "-renamed.md")
    note.rename(renamed)
    store(renamed, body + "updated\n", "rename", old_path=note)
    _bounded(repo, {name, renamed.name})
    if sibling_name is not None:
        other_name = sibling_name.replace(".md", "-renamed.md")
        (repo / other_name).write_bytes(b"other-only change\n")
        _run_git(
            repo, "commit", "-qm", "other sibling edit", "--only", "--", other_name
        )

    _assert_history(repo, store, (note, renamed), first, body)

    renamed.unlink()
    store(renamed, "", "delete")
    _bounded(repo, {renamed.name})
    assert not renamed.exists()
    deleted_revision = store.get_file_at_ref(
        RevisionQuery(repo_path=repo, path=renamed, ref=first, max_bytes=0)
    )
    assert deleted_revision.historical_path == name
    assert deleted_revision.content == body


def _assert_history(
    repo: Path,
    store: GitWriteStrategy,
    paths: tuple[Path, Path],
    first: str,
    body: str,
) -> None:
    note, renamed = paths
    history = store.get_file_history(repo, renamed, None, 10)
    assert len(history) == 3
    assert history[-1].revision == first
    combined = store.get_file_diff(repo, renamed, first, False)
    per_revision = store.get_file_diff(repo, renamed, first, True)
    assert isinstance(combined, str) and "+updated" in combined
    assert "sibling-only" not in combined and "other-only" not in combined
    assert isinstance(per_revision, list) and len(per_revision) == 2
    assert any("+updated" in entry.diff for entry in per_revision)
    assert all(
        "sibling-only" not in entry.diff and "other-only" not in entry.diff
        for entry in per_revision
    )
    revision = store.get_file_at_ref(
        RevisionQuery(repo_path=repo, path=renamed, ref=first, max_bytes=0)
    )
    assert revision.historical_path == note.name
    assert revision.content == body


def test_sync_ahead_keeps_local_commit(
    git_repo_pair: GitRepoPair, store: GitWriteStrategy
) -> None:
    """An ahead clone is preserved when there is nothing to pull."""
    local = git_repo_pair.local_path
    original_remote = _git_head(local)
    published = _git_commit(local, "published.md", "published\n", "published")
    _run_git(local, "push")
    local_head = _git_commit(local, "local.md", "local\n", "local")
    # A stale tracking ref lets the test observe the fetch even when ahead.
    _run_git(local, "update-ref", "refs/remotes/origin/main", original_remote)
    assert store.sync_once(local) is False
    assert _git_head(local) == local_head
    assert _run_git(local, "rev-parse", "origin/main").strip() == published
    assert _run_git(local, "rev-list", "--count", "origin/main..HEAD").strip() == "1"
    assert (local / "local.md").read_bytes() == b"local\n"


def _publish_from_other(pair: GitRepoPair, tmp_path: Path, name: str) -> str:
    """Record *name* in a second clone, publish it, and return the revision."""
    other = _git_clone(pair, tmp_path)
    remote = _git_commit(other, name, "remote\n", "remote")
    _run_git(other, "push")
    return remote


def test_divergence_without_a_conflict_keeps_both_files(
    git_repo_pair: GitRepoPair,
    tmp_path: Path,
    store: GitWriteStrategy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Two lines that touch different files are merged into one."""
    local = git_repo_pair.local_path
    remote = _publish_from_other(git_repo_pair, tmp_path, "remote.md")
    _git_commit(local, "local.md", "local\n", "local")

    with caplog.at_level("INFO", logger="markdown_vault_core.git"):
        assert store.sync_once(local)

    _run_git(local, "merge-base", "--is-ancestor", remote, "HEAD")
    assert "git_pull_merged" in caplog.text
    assert (local / "local.md").read_text() == "local\n"
    assert (local / "remote.md").read_text() == "remote\n"
    assert unfinished_operations(local) == []


def test_divergence_in_one_note_keeps_both_versions(
    git_repo_pair: GitRepoPair,
    tmp_path: Path,
    store: GitWriteStrategy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The remote's note stands, and the local one is beside it, each naming the other."""
    local = git_repo_pair.local_path
    remote = _publish_from_other(git_repo_pair, tmp_path, "README.md")
    _git_commit(local, "README.md", "local\n", "local")

    with caplog.at_level("INFO", logger="markdown_vault_core.git"):
        assert store.sync_once(local)

    _run_git(local, "merge-base", "--is-ancestor", remote, "HEAD")
    assert "git_conflict_resolved" in caplog.text
    (kept,) = local.glob("README.conflict-mcp-*.md")
    original = frontmatter.loads((local / "README.md").read_text())
    sibling = frontmatter.loads(kept.read_text())
    assert (original.content, sibling.content) == ("remote", "local")
    assert original.metadata["x-markdown-vault-mcp-conflict-with"] == kept.name
    assert sibling.metadata["x-markdown-vault-mcp-conflict-with"] == "README.md"
    assert "x-markdown-vault-mcp-conflict-date" in original.metadata
    assert "x-markdown-vault-mcp-conflict-date" in sibling.metadata
    assert unfinished_operations(local) == []


def test_divergence_in_a_union_file_joins_both_sides(
    git_repo_pair: GitRepoPair, tmp_path: Path, store: GitWriteStrategy
) -> None:
    """A file the repository says to merge by union has no conflict to keep."""
    local = git_repo_pair.local_path
    _git_commit(local, ".gitattributes", "README.md merge=union\n", "attributes")
    _run_git(local, "push")
    remote = _publish_from_other(git_repo_pair, tmp_path, "README.md")
    _git_commit(local, "README.md", "local\n", "local")

    assert store.sync_once(local)

    _run_git(local, "merge-base", "--is-ancestor", remote, "HEAD")
    text = (local / "README.md").read_text()
    assert "local\n" in text and "remote\n" in text
    assert not list(local.glob("*.conflict-mcp-*.md"))
    assert unfinished_operations(local) == []


@pytest.mark.parametrize("diverged", [False, True], ids=["behind", "diverged"])
def test_a_note_with_an_unrecorded_edit_is_pulled_once_the_edit_is_put_aside(
    git_repo_pair: GitRepoPair,
    tmp_path: Path,
    store: GitWriteStrategy,
    caplog: pytest.LogCaptureFixture,
    diverged: bool,
) -> None:
    """The edit stops the pull with nothing moved, and the next pull goes through."""
    local = git_repo_pair.local_path
    remote = _publish_from_other(git_repo_pair, tmp_path, "README.md")
    if diverged:
        _git_commit(local, "local.md", "committed local\n", "local")
    (local / "README.md").write_bytes(b"uncommitted local\n")
    before = _git_head(local)
    files = served_bytes(local)

    with caplog.at_level("INFO", logger="markdown_vault_core.git"):
        assert not store.sync_once(local)

    assert _git_head(local) == before
    assert served_bytes(local) == files
    assert "git_worktree_dirty" in caplog.text
    assert _run_git(local, "rev-parse", "origin/main").strip() == remote
    assert unfinished_operations(local) == []

    _run_git(local, "stash", "push", "-qm", "preserve dirty edit")
    assert store.sync_once(local) is True

    _run_git(local, "merge-base", "--is-ancestor", remote, "HEAD")
    assert (local / "README.md").read_bytes() == b"remote\n"
    assert _run_git(local, "show", "stash@{0}:README.md") == "uncommitted local\n"
    assert unfinished_operations(local) == []


@pytest.mark.parametrize(
    ("name", "sibling"),
    [
        ("star*.md", "starX.md"),
        ("question?.md", "questionX.md"),
        ("bracket[1].md", "bracket1.md"),
    ],
)
def test_glob_name_does_not_commit_matching_sibling(
    git_repo: Path, store: GitWriteStrategy, name: str, sibling: str
) -> None:
    """An unstaged matching sibling is not selected as a pathspec pattern."""
    if os.name == "nt" and any(c in name for c in "*?"):
        pytest.skip("Windows cannot create these filename characters")
    _git_commit(git_repo, sibling, "original\n", "seed sibling")
    (git_repo / sibling).write_bytes(b"pending\n")
    note = git_repo / name
    note.write_bytes(b"note\n")
    store(note, "note\n", "write")
    assert _paths(
        git_repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "HEAD"
    ) == {name}
    assert _run_git(git_repo, "show", f"HEAD:{sibling}") == "original\n"
    assert (git_repo / sibling).read_text() == "pending\n"
    assert _paths(git_repo, "diff", "--cached", "--name-only", "-z") == set()
    assert _paths(git_repo, "diff", "--name-only", "-z") == {sibling}


def _conflict_below_the_root(pair: GitRepoPair, tmp_path: Path) -> tuple[Path, str]:
    """Diverge in one note of a vault one level below the git root.

    Returns:
        The vault folder, and the revision the other copy published.
    """
    local = pair.local_path
    vault = local / "vault"
    vault.mkdir()
    _git_commit(local, "vault/note.md", "base\n", "seed")
    _run_git(local, "push")
    remote = _publish_from_other(pair, tmp_path, "vault/note.md")
    _git_commit(local, "vault/note.md", "local\n", "local")
    return vault, remote


def _assert_both_sides_in(vault: Path, remote: str) -> Path:
    """Assert *vault* holds both versions of its note, and return the kept one."""
    (kept,) = vault.glob("note.conflict-mcp-*.md")
    assert (vault / "note.md").read_text().endswith("remote")
    assert kept.read_text().endswith("local")
    assert not (vault / "vault").exists()
    _run_git(vault, "merge-base", "--is-ancestor", remote, "HEAD")
    assert unfinished_operations(vault.parent) == []
    return kept


def test_a_forced_pull_below_the_git_root_reports_the_kept_side_from_the_vault(
    git_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker
) -> None:
    """A vault one level below the git root resolves a conflict like a root vault."""
    vault, remote = _conflict_below_the_root(git_repo_pair, tmp_path)

    result = make_store(vault).force_pull()

    kept = _assert_both_sides_in(vault, remote)
    assert result.outcome == PULL_OUTCOME_CONFLICTS_KEPT
    assert result.conflict_files == (kept.name,)


def test_a_sync_below_the_git_root_works_from_that_root(
    git_repo_pair: GitRepoPair, tmp_path: Path, make_store: StoreMaker
) -> None:
    """A sync is given the vault folder, and finds the repository above it."""
    vault, remote = _conflict_below_the_root(git_repo_pair, tmp_path)

    assert make_store(vault).sync_once(vault)

    _assert_both_sides_in(vault, remote)


def test_binary_conflict_keeps_both_sides(
    git_repo_pair: GitRepoPair, tmp_path: Path, store: GitWriteStrategy
) -> None:
    """Both sides of a conflicting attachment survive the pull, byte for byte."""
    local = git_repo_pair.local_path
    header = b"\x89PNG\r\n\x1a\n\x00\xff"
    _git_commit(local, "image.png", header + b"base", "seed")
    _run_git(local, "push")
    other = _git_clone(git_repo_pair, tmp_path)
    _git_commit(local, "image.png", header + b"local", "local")
    remote = _git_commit(other, "image.png", header + b"remote", "remote")
    _run_git(other, "push")
    assert store.sync_once(local)
    kept = {path.read_bytes() for path in local.glob("image*")}
    assert kept >= {header + b"local", header + b"remote"}
    _run_git(local, "merge-base", "--is-ancestor", remote, "HEAD")
    assert not (local / ".git/rebase-merge").exists()


class _Held:
    """Park a function's first call until released, then pass every call on."""

    def __init__(self, real: Callable[..., None]) -> None:
        self._real = real
        self.reached = threading.Event()
        self.release = threading.Event()

    def __call__(self, *args: object, **kwargs: object) -> None:
        if not self.reached.is_set():
            self.reached.set()
            self.release.wait(10)
        self._real(*args, **kwargs)


_FOLLOW_UPS: dict[str, Callable[[WriterFacet], object]] = {
    "move_folder": lambda writer: writer.move_folder("proj/a", "proj/b"),
    "rename": lambda writer: writer.rename("proj/a/second.md", "proj/a/third.md"),
    "delete": lambda writer: writer.delete("proj/a/second.md"),
}


@pytest.mark.parametrize("held", ["staging", "commit"])
@pytest.mark.parametrize("follow_up", [None, *_FOLLOW_UPS])
def test_write_commit_holds_the_note_when_the_next_call_lands_first(  # noqa: PLR0913, RUF100 -- one fixture for each thing the race needs
    git_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_store: StoreMaker,
    held: str,
    follow_up: str | None,
) -> None:
    """A write's commit adds its note, whatever the next call does before it lands."""
    (git_repo / "proj/a").mkdir(parents=True)
    _git_commit(git_repo, "index.md", '---\nokf_version: "0.3"\n---\n# Bundle\n', "okf")
    _git_commit(git_repo, "proj/a/note.md", "---\ntitle: Note\n---\nnote\n", "seed")
    strategy = make_store(git_repo, enable_pull=False)
    if held == "staging":
        hold = _Held(strategy.on_write_batch)
        monkeypatch.setattr(strategy, "on_write_batch", hold)
    else:
        hold = _Held(strategy_module._record_accepted)
        monkeypatch.setattr(strategy_module, "_record_accepted", hold)
    vault = Vault(
        source_dir=git_repo,
        settings=VaultSettings(
            read_only=False,
            index_path=tmp_path / "index.db",
            state_path=tmp_path / "state",
            required_frontmatter=("title",),
            okf_write=True,
            okf_maintain_log=True,
        ),
        git_strategy=strategy,
        on_write=strategy,
    )
    try:
        with bound_commit_scope("write") as scope:
            vault.writer.write("proj/a/second.md", "second", {"title": "Second"})
        vault.end_commit_scope(scope)
        assert hold.reached.wait(10)
        if follow_up is not None:
            with bound_commit_scope(follow_up) as scope:
                _FOLLOW_UPS[follow_up](vault.writer)
            vault.end_commit_scope(scope)
    finally:
        hold.release.set()
        vault.close()
        strategy.close()
    added = _run_git(
        git_repo, "log", "--diff-filter=A", "--format=%s", "--", "proj/a/second.md"
    )
    assert added == "write: proj/a/second.md\n"
    assert _run_git(git_repo, "status", "--porcelain") == ""


def test_forced_pull_leaves_out_a_conflict_sibling_outside_the_vault(
    git_repo_pair: GitRepoPair,
    tmp_path: Path,
    make_store: StoreMaker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A sibling written outside the vault is logged, not reported as a vault path."""
    local = git_repo_pair.local_path
    vault = local / "vault"
    vault.mkdir()
    _git_commit(local, "vault/note.md", "note\n", "seed vault")
    _git_commit(local, "outside.md", "base\n", "seed")
    _run_git(local, "push")
    other = _git_clone(git_repo_pair, tmp_path)
    _git_commit(local, "outside.md", "local\n", "local")
    _git_commit(other, "outside.md", "remote\n", "remote")
    _run_git(other, "push")
    with caplog.at_level("WARNING"):
        result = make_store(vault).force_pull()
    assert result.outcome == PULL_OUTCOME_CONFLICTS_KEPT
    assert result.conflict_files == ()
    assert len(list(local.glob("outside.conflict-mcp-*.md"))) == 1
    assert "git_conflict_siblings_outside_vault files=1" in caplog.text


def test_a_note_does_not_inherit_a_removed_symbolic_link(
    git_repo: Path, store: GitWriteStrategy
) -> None:
    """A link removed in the revision that adds a note of its bytes is another file."""
    if os.name == "nt":
        pytest.skip("Windows needs a privilege to create a symbolic link")
    (git_repo / "link.md").symlink_to("same bytes")
    _run_git(git_repo, "add", "link.md")
    _run_git(git_repo, "commit", "-qm", "link")
    before = _git_head(git_repo)
    (git_repo / "link.md").unlink()
    note = git_repo / "note.md"
    note.write_bytes(b"same bytes")
    _run_git(git_repo, "add", "-A", "--", "link.md", "note.md")
    _run_git(git_repo, "commit", "-qm", "a note in place of the link")
    born = _git_head(git_repo)

    history = store.get_file_history(git_repo, note, None, 10)
    assert [entry.revision for entry in history] == [born]
    with pytest.raises(InvalidRequestError, match="created after"):
        store.get_file_at_ref(
            RevisionQuery(repo_path=git_repo, path=note, ref=before, max_bytes=0)
        )


class _Counted:
    """An engine that notes each operation asked of it, then answers as it would."""

    def __init__(self, engine: Engine, asked: set[str]) -> None:
        self._engine = engine
        self._asked = asked

    def __getattr__(self, name: str) -> object:
        self._asked.add(name)
        return getattr(self._engine, name)


class _CountedBuilder:
    """The default builder, handing out counted engines."""

    def __init__(self) -> None:
        self.asked: set[str] = set()

    def engine(self, root: Path | None, env: dict[str, str] | None = None) -> object:
        return _Counted(_engines.GIT_COMMAND_LINE.engine(root, env), self.asked)

    def __getattr__(self, name: str) -> object:
        return getattr(_engines.GIT_COMMAND_LINE, name)


def test_a_newly_registered_engine_is_the_one_the_scenarios_run_on(
    git_repo: Path,
    git_repo_pair: GitRepoPair,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A third value in the registry gets the scenarios, through its own engine."""
    builder = _CountedBuilder()
    monkeypatch.setitem(_engines._BUILDERS, "counted", builder)
    (tmp_path / "probe").mkdir()
    assert keeps_history("counted", tmp_path / "probe")
    recording, exchanging = scenario_store("counted"), scenario_store("counted")
    try:
        test_glob_name_does_not_commit_matching_sibling(
            git_repo, recording, "star*.md", "starX.md"
        )
        assert {"accept", "record"} <= builder.asked
        test_binary_conflict_keeps_both_sides(git_repo_pair, tmp_path, exchanging)
    finally:
        recording.close()
        exchanging.close()
    assert {"receive", "integrate", "record_integration", "advance"} <= builder.asked
