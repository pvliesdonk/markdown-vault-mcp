"""The git command-line engine records the bytes it was handed (#2727, #2128)."""

from __future__ import annotations

import logging
import shutil
import subprocess
from typing import TYPE_CHECKING
from unittest import mock

import pytest

from markdown_vault_core.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git import _cli_engine as engine_module
from markdown_vault_core.git._cli_engine import GitCliEngine
from markdown_vault_core.git._engine import (
    EngineCommandError,
    EngineRefusal,
    PendingChange,
    Signatory,
)
from tests.fixtures.git import _git_commit, _git_head, _run_git

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.medium

_SERVER = Signatory("Server", "server@example.com")


def _record(repo: Path, *changes: PendingChange, message: str = "write") -> None:
    """Accept *changes* and record them as one revision."""
    engine = GitCliEngine(repo)
    receipts = [receipt for change in changes if (receipt := engine.accept(change))]
    assert engine.differs(receipts)
    engine.record(receipts, message, _SERVER)


def _changes(repo: Path) -> str:
    """Return the last commit's subject and what it changed."""
    return _run_git(repo, "log", "-1", "--name-status", "--format=%s")


def _status(repo: Path) -> str:
    return _run_git(repo, "status", "--porcelain")


def _private_indexes(repo: Path) -> list[str]:
    return sorted(path.name for path in (repo / ".git").glob("record-index-*"))


def _hook(repo: Path, name: str, body: str) -> None:
    hook = repo / ".git" / "hooks" / name
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\n{body}\n")
    hook.chmod(0o755)


class TestTheRevisionHoldsTheHandedBytes:
    """What is on disk when the engine gets there changes nothing."""

    def test_when_the_file_has_changed_since(self, git_repo: Path) -> None:
        note = git_repo / "note.md"
        note.write_bytes(b"later\n")
        _record(git_repo, PendingChange("put", note, content=b"written\n"))
        assert _run_git(git_repo, "show", "HEAD:note.md") == "written\n"
        # The later edit is left as an uncommitted change, like any other.
        assert _status(git_repo) == " M note.md\n"
        assert note.read_bytes() == b"later\n"

    def test_when_the_file_was_renamed_away(self, git_repo: Path) -> None:
        note = git_repo / "note.md"
        (git_repo / "elsewhere.md").write_bytes(b"written\n")
        _record(git_repo, PendingChange("put", note, content=b"written\n"))
        assert _changes(git_repo) == "write\n\nA\tnote.md\n"
        assert _run_git(git_repo, "show", "HEAD:note.md") == "written\n"

    def test_when_the_file_was_deleted(self, git_repo: Path) -> None:
        note = git_repo / "note.md"
        _record(git_repo, PendingChange("put", note, content=b"written\n"))
        assert _run_git(git_repo, "show", "HEAD:note.md") == "written\n"
        assert _status(git_repo) == " D note.md\n"

    def test_a_path_accepted_twice_holds_its_last_bytes(self, git_repo: Path) -> None:
        note = git_repo / "note.md"
        _record(
            git_repo,
            PendingChange("put", note, content=b"first\n"),
            PendingChange("put", note, content=b"second\n"),
        )
        assert _run_git(git_repo, "show", "HEAD:note.md") == "second\n"

    def test_an_empty_file_is_recorded_as_empty(self, git_repo: Path) -> None:
        note = git_repo / "note.md"
        note.write_bytes(b"not empty\n")
        _record(git_repo, PendingChange("put", note, content=b""))
        assert _run_git(git_repo, "cat-file", "-s", "HEAD:note.md") == "0\n"


def test_status_is_clean_after_a_write(git_repo: Path) -> None:
    note = git_repo / "note.md"
    note.write_bytes(b"written\n")
    _record(git_repo, PendingChange("put", note, content=b"written\n"))
    assert _status(git_repo) == ""
    assert _private_indexes(git_repo) == []


def test_other_staged_work_stays_staged_and_out_of_the_revision(
    git_repo: Path,
) -> None:
    _git_commit(git_repo, "operator.md", "one\n", "operator")
    (git_repo / "operator.md").write_text("staged\n")
    (git_repo / "added.md").write_text("added\n")
    _run_git(git_repo, "add", "operator.md", "added.md")
    note = git_repo / "note.md"
    note.write_bytes(b"written\n")
    _record(git_repo, PendingChange("put", note, content=b"written\n"))
    assert _changes(git_repo) == "write\n\nA\tnote.md\n"
    assert _status(git_repo) == "A  added.md\nM  operator.md\n"
    assert _run_git(git_repo, "show", ":operator.md") == "staged\n"


def test_a_staged_version_of_the_same_path_is_replaced(git_repo: Path) -> None:
    note = git_repo / "note.md"
    note.write_bytes(b"staged by the operator\n")
    _run_git(git_repo, "add", "note.md")
    note.write_bytes(b"written\n")
    _record(git_repo, PendingChange("put", note, content=b"written\n"))
    assert _run_git(git_repo, "show", "HEAD:note.md") == "written\n"
    assert _run_git(git_repo, "show", ":note.md") == "written\n"
    assert _status(git_repo) == ""


def test_the_first_revision_is_recorded_on_an_unborn_head(
    tmp_path: Path,
    isolated_git: None,  # noqa: ARG001
) -> None:
    repo = tmp_path / "fresh"
    repo.mkdir()
    _run_git(repo, "init", "-q", "-b", "main")
    (repo / "staged.md").write_text("operator\n")
    _run_git(repo, "add", "staged.md")
    note = repo / "note.md"
    note.write_bytes(b"written\n")
    _record(repo, PendingChange("put", note, content=b"written\n"))
    assert _changes(repo) == "write\n\nA\tnote.md\n"
    assert _run_git(repo, "rev-list", "--count", "HEAD") == "1\n"
    assert _status(repo) == "A  staged.md\n"


def test_a_vault_below_the_repository_root(git_repo: Path) -> None:
    vault = git_repo / "vault" / "notes"
    vault.mkdir(parents=True)
    note = vault / "note.md"
    note.write_bytes(b"written\n")
    _record(git_repo, PendingChange("put", note, content=b"written\n"))
    assert _changes(git_repo) == "write\n\nA\tvault/notes/note.md\n"
    assert _status(git_repo) == ""


def test_a_repository_reached_through_a_symbolic_link(
    git_repo: Path, tmp_path: Path
) -> None:
    link = tmp_path / "link"
    link.symlink_to(git_repo, target_is_directory=True)
    (git_repo / "note.md").write_bytes(b"written\n")
    _record(git_repo, PendingChange("put", link / "note.md", content=b"written\n"))
    assert _changes(git_repo) == "write\n\nA\tnote.md\n"


def test_a_path_outside_the_repository_is_refused(
    git_repo: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.md"
    with pytest.raises(EngineRefusal, match="outside the repository"):
        GitCliEngine(git_repo).accept(PendingChange("put", outside, content=b"x"))


class TestMoves:
    """A moved file keeps its recorded object unless it carries bytes."""

    def test_a_tracked_move_without_bytes_keeps_the_recorded_object(
        self, git_repo: Path
    ) -> None:
        old, new = git_repo / "README.md", git_repo / "moved.md"
        recorded = _run_git(git_repo, "rev-parse", "HEAD:README.md")
        old.rename(new)
        # What is on disk at the new path is not read.
        new.write_bytes(b"edited after the move\n")
        _record(git_repo, PendingChange("move", new, old), message="rename")
        assert _changes(git_repo) == "rename\n\nR100\tREADME.md\tmoved.md\n"
        assert _run_git(git_repo, "rev-parse", "HEAD:moved.md") == recorded
        assert _status(git_repo) == " M moved.md\n"

    def test_a_move_with_bytes_records_them(self, git_repo: Path) -> None:
        old, new = git_repo / "README.md", git_repo / "moved.md"
        old.rename(new)
        change = PendingChange("move", new, old, b"rewritten\n")
        _record(git_repo, change, message="rename")
        assert _run_git(git_repo, "show", "HEAD:moved.md") == "rewritten\n"
        assert "README.md" not in _run_git(git_repo, "ls-tree", "--name-only", "HEAD")

    def test_a_never_tracked_move_reads_the_working_tree(self, git_repo: Path) -> None:
        old, new = git_repo / "draft.md", git_repo / "moved.md"
        new.write_bytes(b"never recorded\n")
        _record(git_repo, PendingChange("move", new, old), message="rename")
        assert _changes(git_repo) == "rename\n\nA\tmoved.md\n"
        assert _run_git(git_repo, "show", "HEAD:moved.md") == "never recorded\n"
        assert _status(git_repo) == ""

    def test_a_move_leaves_other_work_as_it_was(self, git_repo: Path) -> None:
        """An edit made outside the server is not the server's to record (#894)."""
        for name in ("staged.md", "edited.md"):
            _git_commit(git_repo, name, "one\n", name)
            (git_repo / name).write_text("two\n")
        _run_git(git_repo, "add", "staged.md")
        (git_repo / "staged.md").write_text("three\n")
        old, new = git_repo / "README.md", git_repo / "archive" / "moved.md"
        new.parent.mkdir()
        old.rename(new)
        _record(git_repo, PendingChange("move", new, old), message="rename")
        assert _changes(git_repo) == "rename\n\nR100\tREADME.md\tarchive/moved.md\n"
        assert _status(git_repo) == " M edited.md\nMM staged.md\n"
        assert _run_git(git_repo, "show", ":staged.md") == "two\n"

    def test_a_name_like_a_pattern_is_one_path(self, git_repo: Path) -> None:
        """``b[1].md`` read as a pattern is ``b1.md`` (#1304)."""
        old, new = git_repo / "b[1].md", git_repo / "b[2].md"
        for name in ("b1.md", "b2.md", old.name):
            _git_commit(git_repo, name, f"{name}\n", name)
        for name in ("b1.md", "b2.md"):
            (git_repo / name).write_text("still being written\n")
        old.rename(new)
        _record(git_repo, PendingChange("move", new, old), message="rename")
        assert _changes(git_repo) == "rename\n\nR100\tb[1].md\tb[2].md\n"
        new.unlink()
        _record(git_repo, PendingChange("remove", new), message="delete")
        assert _changes(git_repo) == "delete\n\nD\tb[2].md\n"
        assert _status(git_repo) == " M b1.md\n M b2.md\n"

    def test_a_move_keeps_the_recorded_mode(self, git_repo: Path) -> None:
        script = git_repo / "run.sh"
        script.write_bytes(b"#!/bin/sh\n")
        script.chmod(0o755)
        _record(git_repo, PendingChange("put", script, content=b"#!/bin/sh\n"))
        assert _run_git(git_repo, "ls-tree", "HEAD", "run.sh").startswith("100755 ")
        moved = git_repo / "moved.sh"
        script.rename(moved)
        moved.write_bytes(b"#!/bin/sh\n:\n")
        _record(git_repo, PendingChange("move", moved, script, b"#!/bin/sh\n:\n"))
        assert _run_git(git_repo, "ls-tree", "HEAD", "moved.sh").startswith("100755 ")
        assert _status(git_repo) == ""

    def test_an_executable_bit_git_is_told_not_to_trust_is_not_recorded(
        self, git_repo: Path
    ) -> None:
        _run_git(git_repo, "config", "core.fileMode", "false")
        script = git_repo / "run.sh"
        script.write_bytes(b"#!/bin/sh\n")
        script.chmod(0o755)
        _record(git_repo, PendingChange("put", script, content=b"#!/bin/sh\n"))
        assert _run_git(git_repo, "ls-tree", "HEAD", "run.sh").startswith("100644 ")


def test_a_remove_is_recorded_with_the_file_back_on_disk(git_repo: Path) -> None:
    readme = git_repo / "README.md"
    _record(git_repo, PendingChange("remove", readme), message="delete")
    assert _changes(git_repo) == "delete\n\nD\tREADME.md\n"
    # The file was recreated since: it is untracked now, not swept in.
    assert _status(git_repo) == "?? README.md\n"


def test_a_remove_of_a_file_never_recorded_is_nothing_to_record(
    git_repo: Path,
) -> None:
    change = PendingChange("remove", git_repo / "never.md")
    assert GitCliEngine(git_repo).accept(change) is None


def test_a_symbolic_link_is_recorded_as_its_target(git_repo: Path) -> None:
    link = git_repo / "link.md"
    link.symlink_to("README.md")
    _record(git_repo, PendingChange("put", link, content=b"through the link\n"))
    assert _run_git(git_repo, "ls-tree", "HEAD", "link.md").startswith("120000 ")
    assert _run_git(git_repo, "show", "HEAD:link.md") == "README.md"
    assert _status(git_repo) == ""


def test_a_clean_filter_applies_to_the_handed_bytes(git_repo: Path) -> None:
    _run_git(git_repo, "config", "filter.upper.clean", "tr a-z A-Z")
    # Anchored below the root, so a path that is not repository-relative
    # would miss the rule and store the bytes unfiltered.
    sub = git_repo / "sub"
    sub.mkdir()
    (sub / ".gitattributes").write_text("/loud.md filter=upper\n")
    for name in ("loud.md", "quiet.md"):
        (sub / name).write_bytes(b"shout\n")
    _record(
        git_repo,
        PendingChange("put", sub / "loud.md", content=b"shout\n"),
        PendingChange("put", sub / "quiet.md", content=b"shout\n"),
    )
    assert _run_git(git_repo, "show", "HEAD:sub/loud.md") == "SHOUT\n"
    assert _run_git(git_repo, "show", "HEAD:sub/quiet.md") == "shout\n"
    # The filter makes the file on disk read as what was recorded.
    assert _status(git_repo) == "?? sub/.gitattributes\n"


@pytest.mark.skipif(shutil.which("git-lfs") is None, reason="git-lfs not installed")
def test_an_lfs_tracked_path_is_recorded_as_a_pointer(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    _run_git(git_repo, "lfs", "install", "--local")
    (git_repo / ".gitattributes").write_text("*.bin filter=lfs diff=lfs merge=lfs\n")
    payload = bytes(range(256)) * 8
    asset = git_repo / "asset.bin"
    asset.write_bytes(payload)
    _record(git_repo, PendingChange("put", asset, content=payload))
    pointer = _run_git(git_repo, "show", "HEAD:asset.bin")
    assert pointer.startswith("version https://git-lfs.github.com/spec/v1\n")
    assert f"size {len(payload)}\n" in pointer
    assert any((git_repo / ".git" / "lfs" / "objects").rglob("*"))
    assert _status(git_repo) == "?? .gitattributes\n"


def test_a_put_without_bytes_reads_the_working_tree(git_repo: Path) -> None:
    note = git_repo / "note.md"
    note.write_bytes(b"on disk\n")
    _record(git_repo, PendingChange("put", note))
    assert _run_git(git_repo, "show", "HEAD:note.md") == "on disk\n"
    assert _status(git_repo) == ""


def test_a_put_without_bytes_for_a_file_that_is_gone_is_refused(
    git_repo: Path,
) -> None:
    with pytest.raises(EngineRefusal, match="cannot read"):
        GitCliEngine(git_repo).accept(PendingChange("put", git_repo / "gone.md"))


class TestExcludedPaths:
    """Plumbing asks no exclude rule, so the engine asks for it."""

    @pytest.fixture
    def cache(self, git_repo: Path) -> Path:
        cache = git_repo / "cache"
        cache.mkdir()
        (cache / "tracked.md").write_text("tracked\n")
        _run_git(git_repo, "add", "cache/tracked.md")
        _run_git(git_repo, "commit", "-qm", "tracked")
        _git_commit(git_repo, ".gitignore", "cache/\n", "ignore")
        return cache

    def test_an_ignored_untracked_path_is_nothing_to_record(self, cache: Path) -> None:
        note = cache / "note.md"
        note.write_bytes(b"x\n")
        engine = GitCliEngine(cache.parent)
        assert engine.accept(PendingChange("put", note, content=b"x\n")) is None

    def test_an_ignored_tracked_path_is_recorded(self, cache: Path) -> None:
        note = cache / "tracked.md"
        note.write_bytes(b"changed\n")
        _record(cache.parent, PendingChange("put", note, content=b"changed\n"))
        assert _changes(cache.parent) == "write\n\nM\tcache/tracked.md\n"
        assert _status(cache.parent) == ""

    def test_an_ignored_path_staged_by_force_is_recorded(self, cache: Path) -> None:
        note = cache / "forced.md"
        note.write_bytes(b"forced\n")
        _run_git(cache.parent, "add", "-f", "cache/forced.md")
        _record(cache.parent, PendingChange("put", note, content=b"forced\n"))
        assert _changes(cache.parent) == "write\n\nA\tcache/forced.md\n"

    @pytest.mark.parametrize("name", ["README.md", "cache/tracked.md"])
    def test_a_move_to_an_ignored_path_records_the_departure(
        self, cache: Path, name: str
    ) -> None:
        """An exclude rule over the previous path does not hide its deletion."""
        old, new = cache.parent / name, cache / "moved.md"
        old.rename(new)
        _record(cache.parent, PendingChange("move", new, old), message="rename")
        assert _changes(cache.parent) == f"rename\n\nD\t{name}\n"
        assert _status(cache.parent) == ""
        assert new.exists()

    def test_a_move_out_of_an_ignored_folder_records_both_sides(
        self, cache: Path
    ) -> None:
        old, new = cache / "tracked.md", cache.parent / "kept.md"
        old.rename(new)
        _record(cache.parent, PendingChange("move", new, old), message="rename")
        assert _changes(cache.parent) == "rename\n\nR100\tcache/tracked.md\tkept.md\n"
        assert _status(cache.parent) == ""

    def test_a_move_asks_the_exclude_rules_once(self, cache: Path) -> None:
        """A folder move accepts every file, so a second call doubles its cost (#1250)."""
        old, new = cache / "tracked.md", cache / "moved.md"
        old.rename(new)
        with mock.patch.object(subprocess, "run", wraps=subprocess.run) as run:
            GitCliEngine(cache.parent).accept(PendingChange("move", new, old))
        asked = [call for call in run.call_args_list if "check-ignore" in call.args[0]]
        assert len(asked) == 1


class TestTheExcludeProbe:
    """``_ignored_paths`` reports a subset, keyed by the strings it was given."""

    @pytest.mark.parametrize("marker", ["\r", "\r\n", "\n", "\t", "é", "plain"])
    def test_it_reports_only_the_excluded_paths(
        self, git_repo: Path, marker: str
    ) -> None:
        """A mixed batch comes back as the excluded subset, verbatim."""
        (git_repo / ".gitignore").write_text("cache/\n")
        excluded = git_repo / "cache" / f"{marker}note.md"
        kept = git_repo / "\nnote.md"
        assert engine_module._ignored_paths(str(git_repo), (excluded, kept)) == {
            str(excluded)
        }

    def test_a_tracked_file_under_an_ignored_directory_still_counts(
        self, git_repo: Path
    ) -> None:
        """The answer comes from the rules alone; tracking is asked separately."""
        (git_repo / ".gitignore").write_text("cache/\n")
        tracked = git_repo / "cache" / "tracked.md"
        tracked.parent.mkdir()
        tracked.write_text("tracked\n")
        _run_git(git_repo, "add", "-f", "cache/tracked.md")
        assert engine_module._ignored_paths(str(git_repo), (tracked,)) == {str(tracked)}

    def test_no_paths_asks_git_nothing(self, git_repo: Path) -> None:
        with mock.patch.object(subprocess, "run") as run:
            assert engine_module._ignored_paths(str(git_repo), ()) == set()
        run.assert_not_called()

    def test_a_failing_probe_reports_no_exclusions(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Exit 1 means "none"; above that is a failure, answered the same way.

        An exclusion nobody asked for would leave a real path out of the
        revision.
        """
        with caplog.at_level(logging.WARNING):
            found = engine_module._ignored_paths(str(tmp_path), (tmp_path / "x.md",))
        assert found == set()
        assert "git_check_ignore_failed" in caplog.text

    def test_a_signalled_probe_is_a_failure_too(
        self, git_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A killed probe reports a negative code, which no ``> 1`` test catches."""
        killed = subprocess.CompletedProcess(
            ["git", "check-ignore"], -9, stdout=b"", stderr=b"partial\n error\n"
        )
        with (
            mock.patch.object(subprocess, "run", return_value=killed),
            caplog.at_level(logging.WARNING),
        ):
            found = engine_module._ignored_paths(str(git_repo), (git_repo / "x.md",))
        assert found == set()
        (line,) = caplog.messages
        assert line.startswith("git_check_ignore_failed")
        assert line.endswith("stderr=partial error")


class TestHooks:
    """The commit is still ``git commit``, so the repository's hooks apply."""

    def test_a_pre_commit_hook_runs_and_can_veto(
        self, git_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _git_commit(git_repo, "operator.md", "one\n", "operator")
        (git_repo / "operator.md").write_text("staged\n")
        _run_git(git_repo, "add", "operator.md")
        _hook(git_repo, "pre-commit", 'git diff --cached --name-only > "$SEEN"; exit 1')
        head, index = _git_head(git_repo), (git_repo / ".git" / "index").read_bytes()
        note = git_repo / "note.md"
        note.write_bytes(b"written\n")
        seen = git_repo.parent / "seen"
        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=False, enable_push=False)
        )
        try:
            with pytest.MonkeyPatch.context() as patch:
                patch.setenv("SEEN", str(seen))
                with caplog.at_level(logging.ERROR):
                    strategy(note, "written\n", "write", written_bytes=b"written\n")
        finally:
            strategy.close()
        # The hook saw the revision's own change and nothing the operator staged.
        assert seen.read_text() == "note.md\n"
        assert "git_operation_failed" in caplog.text
        assert _git_head(git_repo) == head
        assert (git_repo / ".git" / "index").read_bytes() == index
        assert _private_indexes(git_repo) == []
        assert note.read_bytes() == b"written\n"

    def test_a_passing_hook_lets_the_revision_through(self, git_repo: Path) -> None:
        _hook(git_repo, "commit-msg", 'echo "Reviewed-by: hook" >> "$1"')
        note = git_repo / "note.md"
        note.write_bytes(b"written\n")
        _record(git_repo, PendingChange("put", note, content=b"written\n"))
        assert "Reviewed-by: hook" in _run_git(git_repo, "log", "-1", "--format=%B")


class TestRefusals:
    """Nothing is recorded into another process's unfinished operation."""

    @staticmethod
    def _refused(repo: Path, reason: str) -> None:
        head, status = _git_head(repo), _status(repo)
        engine = GitCliEngine(repo)
        note = repo / "note.md"
        note.write_bytes(b"written\n")
        receipt = engine.accept(PendingChange("put", note, content=b"written\n"))
        assert receipt is not None
        with pytest.raises(EngineRefusal, match=reason) as raised:
            engine.record([receipt], "write", _SERVER)
        # The handler that logs a failed command logs a refusal too.
        assert isinstance(raised.value, EngineCommandError)
        assert raised.value.stderr == str(raised.value)
        assert _git_head(repo) == head
        assert _status(repo) == status + "?? note.md\n"
        assert _private_indexes(repo) == []

    @staticmethod
    def _diverge(repo: Path) -> None:
        _git_commit(repo, "shared.md", "base\n", "base")
        _run_git(repo, "checkout", "-q", "-b", "side")
        _git_commit(repo, "shared.md", "side\n", "side")
        _run_git(repo, "checkout", "-q", "-")
        _git_commit(repo, "shared.md", "main\n", "main")

    def test_recording_is_refused_during_a_rebase(self, git_repo: Path) -> None:
        self._diverge(git_repo)
        with pytest.raises(subprocess.CalledProcessError):
            _run_git(git_repo, "rebase", "side")
        assert (git_repo / ".git" / "rebase-merge").is_dir()
        self._refused(git_repo, "a rebase is in progress")

    def test_recording_is_refused_while_patches_are_being_applied(
        self, git_repo: Path
    ) -> None:
        (git_repo / ".git" / "rebase-apply").mkdir()
        self._refused(git_repo, "a rebase is in progress")

    def test_recording_is_refused_on_a_detached_head(self, git_repo: Path) -> None:
        _run_git(git_repo, "checkout", "-q", "--detach")
        self._refused(git_repo, "HEAD is detached")

    def test_recording_is_refused_during_a_merge(self, git_repo: Path) -> None:
        self._diverge(git_repo)
        _run_git(git_repo, "checkout", "-q", "side")
        _git_commit(git_repo, "other.md", "other\n", "other")
        _run_git(git_repo, "checkout", "-q", "-")
        _run_git(git_repo, "merge", "-q", "--no-commit", "-X", "ours", "side")
        self._refused(git_repo, "a merge is in progress")
        # The merge is still the operator's to conclude.
        assert (git_repo / ".git" / "MERGE_HEAD").exists()

    def test_a_refusal_is_logged_and_the_write_stays_on_disk(
        self, git_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _run_git(git_repo, "checkout", "-q", "--detach")
        head = _git_head(git_repo)
        note = git_repo / "note.md"
        note.write_bytes(b"written\n")
        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=False, enable_push=False)
        )
        try:
            with caplog.at_level(logging.ERROR):
                strategy.on_write_batch(
                    [(note, "write", None, None)], "write", written_bytes=[b"written\n"]
                )
        finally:
            strategy.close()
        assert "git_batch_failed" in caplog.text
        assert "HEAD is detached" in caplog.text
        assert _git_head(git_repo) == head
        assert note.read_bytes() == b"written\n"


def test_a_base_that_moved_is_logged(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    base = _git_head(git_repo)
    update_index = engine_module._update_index
    outside: list[str] = []

    def commit_from_outside(root: str, info: bytes, index: Path | None = None) -> None:
        update_index(root, info, index)
        if index is not None:
            # Another process commits after the private index was built.
            outside.append(_git_commit(git_repo, "outside.md", "x\n", "outside"))

    monkeypatch.setattr(engine_module, "_update_index", commit_from_outside)
    note = git_repo / "note.md"
    note.write_bytes(b"written\n")
    with caplog.at_level(logging.ERROR):
        _record(git_repo, PendingChange("put", note, content=b"written\n"))
    revision = _git_head(git_repo)
    moved = [r for r in caplog.records if r.msg.startswith("git_record_base_moved ")]
    assert [record.args for record in moved] == [
        (base, _git_head_parent(git_repo), revision)
    ]
    assert _git_head_parent(git_repo) == outside[0]


def test_a_recording_whose_base_cannot_be_checked_still_stands(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A failing check after the commit is logged; the write is recorded."""
    head = _git_head(git_repo)
    plumb = engine_module._plumb

    def failing_log(root: str, *args: str, **kwargs: object) -> str:
        if args[:2] == ("log", "-1"):
            raise subprocess.CalledProcessError(128, args, stderr=b"fatal: no")
        return plumb(root, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(engine_module, "_plumb", failing_log)
    note = git_repo / "note.md"
    note.write_bytes(b"written\n")
    with caplog.at_level(logging.ERROR):
        _record(git_repo, PendingChange("put", note, content=b"written\n"))
    assert _git_head_parent(git_repo) == head
    assert _run_git(git_repo, "status", "--porcelain") == ""
    unverified = [r for r in caplog.records if r.msg.startswith("git_record_un")]
    assert [record.args for record in unverified] == [(head, "fatal: no")]


def _git_head_parent(repo: Path) -> str:
    return _run_git(repo, "rev-parse", "HEAD^").strip()


def test_a_base_that_held_is_not_logged(
    git_repo: Path, caplog: pytest.LogCaptureFixture
) -> None:
    note = git_repo / "note.md"
    with caplog.at_level(logging.ERROR):
        _record(git_repo, PendingChange("put", note, content=b"written\n"))
    assert "git_record_base_moved" not in caplog.text


def test_a_live_index_that_cannot_be_updated_is_logged(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    update_index = engine_module._update_index

    def locked(root: str, info: bytes, index: Path | None = None) -> None:
        if index is None:
            (git_repo / ".git" / "index.lock").touch()
        update_index(root, info, index)

    monkeypatch.setattr(engine_module, "_update_index", locked)
    note = git_repo / "note.md"
    note.write_bytes(b"written\n")
    with caplog.at_level(logging.ERROR):
        _record(git_repo, PendingChange("put", note, content=b"written\n"))
    # The revision exists; only the live index is behind it.
    assert _changes(git_repo) == "write\n\nA\tnote.md\n"
    assert "git_record_index_stale" in caplog.text
    assert "index.lock" in caplog.text


def test_the_private_index_is_removed_when_the_commit_fails(git_repo: Path) -> None:
    _hook(git_repo, "pre-commit", "exit 1")
    engine = GitCliEngine(git_repo)
    receipt = engine.accept(PendingChange("put", git_repo / "note.md", content=b"x\n"))
    assert receipt is not None
    with pytest.raises(EngineCommandError) as raised:
        engine.record([receipt], "write", _SERVER)
    assert raised.value.returncode == 1
    assert isinstance(raised.value.stderr, str)
    assert _private_indexes(git_repo) == []


def test_committed_revision_answers_the_new_commit(git_repo: Path) -> None:
    note = git_repo / "note.md"
    note.write_bytes(b"written\n")
    strategy = GitWriteStrategy(GitWriteSettings(enable_pull=False, enable_push=False))
    try:
        strategy(note, "written\n", "write", written_bytes=b"written\n")
        assert strategy.committed_revision(git_repo, note) == _git_head(git_repo)
    finally:
        strategy.close()


def test_a_folder_move_larger_than_one_command(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine_module, "_PATHS_PER_COMMAND", 2)
    changes = []
    for number in range(5):
        _git_commit(git_repo, f"a{number}.md", f"{number}\n", f"seed {number}")
        (git_repo / f"a{number}.md").rename(git_repo / f"b{number}.md")
        changes.append(
            PendingChange(
                "move", git_repo / f"b{number}.md", git_repo / f"a{number}.md"
            )
        )
    _record(git_repo, *changes, message="move")
    assert _changes(git_repo).count("R100\t") == 5
    assert _status(git_repo) == ""
    engine = GitCliEngine(git_repo)
    receipts = [
        engine.accept(PendingChange("put", git_repo / f"b{n}.md")) for n in range(5)
    ]
    assert not engine.differs([receipt for receipt in receipts if receipt])


def test_a_live_index_that_cannot_be_copied_is_a_refusal(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(*_args: object) -> None:
        raise PermissionError("index is not readable")

    monkeypatch.setattr(engine_module.shutil, "copyfile", unreadable)
    head = _git_head(git_repo)
    engine = GitCliEngine(git_repo)
    receipt = engine.accept(PendingChange("put", git_repo / "note.md", content=b"x\n"))
    assert receipt is not None
    with pytest.raises(EngineRefusal, match="not recorded: index is not readable"):
        engine.record([receipt], "write", _SERVER)
    assert _git_head(git_repo) == head
    assert _private_indexes(git_repo) == []


def test_a_move_from_an_unknown_path_carries_the_other_changes_with_it(
    git_repo: Path,
) -> None:
    """The earlier mechanism commits the live index, so the entries join it."""
    (git_repo / "README.md").rename(git_repo / "moved.md")
    note = git_repo / "note.md"
    _record(
        git_repo,
        PendingChange("put", note, content=b"written\n"),
        PendingChange("move", git_repo / "moved.md"),
        message="rename",
    )
    assert _changes(git_repo) == "rename\n\nR100\tREADME.md\tmoved.md\nA\tnote.md\n"
    assert _run_git(git_repo, "show", "HEAD:note.md") == "written\n"


def test_recorded_entries_are_stamped_and_keep_their_objects(git_repo: Path) -> None:
    """Unstamped entries would be compared with their files by every later commit."""
    kept, changed, gone = (
        git_repo / name for name in ("kept.md", "changed.md", "gone.md")
    )
    kept.write_bytes(b"written\n")
    changed.write_bytes(b"edited since\n")
    _record(
        git_repo,
        *(
            PendingChange("put", path, content=b"written\n")
            for path in (kept, changed, gone)
        ),
    )
    entries = _run_git(git_repo, "ls-files", "--debug").split("\n")
    stamps = {
        line: entries[number + 2].strip()
        for number, line in enumerate(entries)
        if line.endswith(".md")
    }
    assert stamps["kept.md"] != "mtime: 0:0"
    assert stamps["changed.md"] == stamps["gone.md"] == "mtime: 0:0"
    recorded = _run_git(git_repo, "rev-parse", "HEAD:kept.md")
    for name in ("kept.md", "changed.md", "gone.md"):
        assert _run_git(git_repo, "rev-parse", f":{name}") == recorded
    assert _status(git_repo) == " M changed.md\n D gone.md\n"
