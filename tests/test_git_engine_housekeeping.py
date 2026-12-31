"""The engine operations startup, the worktree check and the nesting guard ask (#1310).

The first half runs :class:`GitCliEngine` against real repositories.  The
second runs :class:`SubmoduleGuard` over an engine that is no git at all,
which is what shows its refusals are policy.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.exceptions import SubmodulePathError
from markdown_vault_core.git._cli_engine import GitCliEngine
from markdown_vault_core.git._engine import EngineCommandError, EngineError
from markdown_vault_core.git._engines import GIT_COMMAND_LINE
from markdown_vault_core.git.submodules import SubmoduleGuard
from tests.fixtures.git import _run_git, make_nested_repository, make_superproject
from tests.fixtures.nesting import FakeNesting
from tests.fixtures.nesting_contract import NestingContract, NestingUnderTest

if TYPE_CHECKING:
    from markdown_vault_core.git._engine import NestingPort
    from tests.fixtures.git import GitRepoPair

_RUN = "markdown_vault_core.git._cli_engine.subprocess.run"


def _raising(exc: BaseException) -> Any:
    def run(*_args: Any, **_kw: Any) -> Any:
        raise exc

    return run


# ---------------------------------------------------------------------------
# Startup: no port, the git engine's own
# ---------------------------------------------------------------------------


@pytest.mark.medium
def test_runtime_version_needs_no_repository() -> None:
    assert GitCliEngine.runtime_version().startswith("git version ")


@pytest.mark.small
@pytest.mark.parametrize(
    "failure",
    [
        subprocess.TimeoutExpired(["git", "--version"], 5),
        subprocess.CalledProcessError(1, ["git", "--version"]),
    ],
)
def test_a_version_probe_that_fails_is_the_engines_error(
    monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    monkeypatch.setattr(_RUN, _raising(failure))
    with pytest.raises(EngineError) as raised:
        GitCliEngine.runtime_version()
    assert raised.value.__cause__ is failure


@pytest.mark.small
def test_a_missing_git_is_not_dressed_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_RUN, _raising(FileNotFoundError("git")))
    with pytest.raises(FileNotFoundError):
        GitCliEngine.runtime_version()
    with pytest.raises(FileNotFoundError):
        GitCliEngine.clone("anywhere", Path("/nowhere"))


@pytest.mark.medium
def test_clone_creates_the_repository(
    git_repo_pair: GitRepoPair, tmp_path: Path
) -> None:
    target = tmp_path / "cloned"
    GitCliEngine.clone(str(git_repo_pair.remote_path), target)
    assert GitCliEngine(target).origin_address() == str(git_repo_pair.remote_path)


@pytest.mark.medium
def test_a_failed_clone_carries_gits_own_account(tmp_path: Path) -> None:
    with pytest.raises(EngineCommandError) as raised:
        GitCliEngine.clone(str(tmp_path / "absent.git"), tmp_path / "cloned")
    assert raised.value.returncode != 0
    assert "absent.git" in (raised.value.stderr or "")


@pytest.mark.medium
def test_the_root_is_found_from_anywhere_inside_and_nowhere_else(
    git_repo_pair: GitRepoPair, tmp_path: Path
) -> None:
    repo = git_repo_pair.local_path
    folder = repo / "deep" / "er"
    folder.mkdir(parents=True)
    note = folder / "note.md"
    note.touch()
    for inside in (repo, folder, note):
        assert GIT_COMMAND_LINE.history_root(inside) == repo
    assert GIT_COMMAND_LINE.history_root(tmp_path) is None


@pytest.mark.medium
def test_origin_address_is_none_without_an_origin(tmp_path: Path) -> None:
    _run_git(tmp_path, "init", "-q")
    assert GitCliEngine(tmp_path).origin_address() is None


# ---------------------------------------------------------------------------
# Recording and exchange additions
# ---------------------------------------------------------------------------


@pytest.mark.medium
def test_unrecorded_changes_are_seen_and_nested_repositories_are_not(
    git_repo_pair: GitRepoPair,
) -> None:
    repo = git_repo_pair.local_path
    engine = GitCliEngine(repo)
    assert engine.has_unrecorded_changes(10) is False
    (repo / "nested").mkdir()
    _run_git(repo / "nested", "init", "-q")
    (repo / "nested" / "note.md").write_text("theirs\n")
    assert engine.has_unrecorded_changes(10) is False
    (repo / "new.md").write_text("untracked\n")
    assert engine.has_unrecorded_changes(10) is True
    (repo / "new.md").unlink()
    (repo / "README.md").write_text("changed\n")
    assert engine.has_unrecorded_changes(10) is True


@pytest.mark.medium
def test_a_dirty_submodule_is_not_the_vaults_unrecorded_change(tmp_path: Path) -> None:
    source = make_superproject(tmp_path)
    (source / "sub" / "note.md").write_text("# Changed\n")
    assert GitCliEngine(source).has_unrecorded_changes(10) is False


@pytest.mark.medium
def test_the_unrecorded_check_is_bounded_and_lets_its_failure_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(subprocess.CalledProcessError):
        GitCliEngine(tmp_path).has_unrecorded_changes(10)
    seen: dict[str, Any] = {}

    def slow(argv: list[str], **kw: Any) -> Any:
        seen.update(kw)
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(_RUN, slow)
    with pytest.raises(subprocess.TimeoutExpired):
        GitCliEngine(tmp_path).has_unrecorded_changes(3)
    assert seen["timeout"] == 3


# ---------------------------------------------------------------------------
# The nesting port
# ---------------------------------------------------------------------------


@pytest.mark.medium
def test_nested_histories_are_the_recorded_ones(tmp_path: Path) -> None:
    source = make_superproject(tmp_path, vault="notes")
    repo = source.parent
    assert sorted(GitCliEngine(repo).nested_histories()) == ["notes/sub", "other"]
    _run_git(repo, "submodule", "deinit", "--force", "--quiet", "other")
    assert sorted(GitCliEngine(repo).nested_histories()) == ["notes/sub", "other"]


@pytest.mark.medium
def test_an_unrecorded_nested_repository_is_not_listed(tmp_path: Path) -> None:
    source = make_nested_repository(tmp_path)
    assert GitCliEngine(source).nested_histories() == []
    assert GitCliEngine(source).is_history_root(source / "sub") is True


@pytest.mark.medium
def test_nesting_questions_outside_a_repository_fail(tmp_path: Path) -> None:
    engine = GitCliEngine(tmp_path)
    with pytest.raises(EngineCommandError):
        engine.nested_histories()
    with pytest.raises(EngineCommandError):
        engine.nesting_record()


@pytest.mark.medium
def test_the_nesting_record_is_the_one_git_names(tmp_path: Path) -> None:
    source = make_superproject(tmp_path)
    assert GitCliEngine(source).nesting_record() == source / ".git" / "index"
    worktree = tmp_path / "wt"
    _run_git(source, "worktree", "add", "-q", str(worktree))
    record = GitCliEngine(worktree).nesting_record()
    assert record == source / ".git" / "worktrees" / "wt" / "index"
    assert record.is_file()


@pytest.mark.medium
def test_a_history_root_is_resolved_by_its_structure(tmp_path: Path) -> None:
    source = make_superproject(tmp_path)
    engine = GitCliEngine(source)
    assert engine.is_history_root(source) is True
    assert engine.is_history_root(source / "sub") is True  # a gitfile
    assert engine.is_history_root(source / "top.md") is False
    assert engine.is_history_root(source / "absent") is False
    plain = source / "plain"
    plain.mkdir()
    assert engine.is_history_root(plain) is False
    (plain / ".git").write_text("gitdir: /nonexistent/nowhere\n")
    assert engine.is_history_root(plain) is False
    (plain / ".git").write_bytes(b"gitdir: ../.git\n" + b"#" * (1 << 20))
    assert engine.is_history_root(plain) is False
    (plain / ".git").unlink()
    (plain / ".git").symlink_to("/nonexistent")
    assert engine.is_history_root(plain) is False


@pytest.mark.medium
def test_a_history_root_check_that_cannot_run_git_is_a_fault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run_git(tmp_path, "init", "-q")
    monkeypatch.setattr(_RUN, _raising(FileNotFoundError("git")))
    with pytest.raises(FileNotFoundError):
        GitCliEngine(tmp_path).is_history_root(tmp_path)


# ---------------------------------------------------------------------------
# The guard over an engine that is not git
# ---------------------------------------------------------------------------


@pytest.mark.medium
class TestGitCliEngineKeepsTheNestingContract(NestingContract):
    """The git command line, on a repository with a submodule."""

    @pytest.fixture
    def subject(self, tmp_path: Path) -> NestingUnderTest:
        source = make_superproject(tmp_path)
        (source / "plain").mkdir()

        def record_another() -> None:
            upstream = str(tmp_path / "upstream")
            add = ["-c", "protocol.file.allow=always", "submodule", "add", "-q"]
            _run_git(source, *add, upstream, "second")

        return NestingUnderTest(GitCliEngine(source), record_another)


@pytest.mark.medium
class TestFakeNestingKeepsTheContract(NestingContract):
    """The double the guard is tested on."""

    @pytest.fixture
    def subject(self, tmp_path: Path) -> NestingUnderTest:
        engine = FakeNesting(tmp_path, ["sub"], {tmp_path / "sub"})
        return NestingUnderTest(engine, lambda: engine.set_nested(["sub", "second"]))


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A vault folder below the history's root, where no process may be run."""
    source = tmp_path / "history" / "vault"
    for folder in ("deep/sub", "holder/plain", "ordinary"):
        (source / folder).mkdir(parents=True)

    def no_process(*args: Any, **_kw: Any) -> Any:
        pytest.fail(f"the guard ran a process: {args}")

    monkeypatch.setattr(subprocess, "run", no_process)
    return source


def _guard(engine: NestingPort | None, vault: Path) -> SubmoduleGuard:
    return SubmoduleGuard(vault, history_of=lambda _source: engine)


@pytest.mark.medium
def test_the_guard_asks_the_default_engine_when_given_none(tmp_path: Path) -> None:
    source = make_superproject(tmp_path)
    assert SubmoduleGuard(source).submodule_of(source / "sub" / "x.md") == ("sub", True)


@pytest.mark.medium
def test_recorded_nested_histories_bound_writes(vault: Path) -> None:
    engine = FakeNesting(vault.parent, ["vault/deep/sub", "outside"])
    guard = _guard(engine, vault)
    assert guard.submodule_of(vault / "deep" / "sub" / "note.md") == ("deep/sub", True)
    assert guard.submodule_of(vault / "deep" / "sub") == ("deep/sub", True)
    assert guard.submodule_of(vault / "deep") == ("deep/sub", False)
    assert guard.submodule_of(vault / "deep", holding=False) is None
    assert guard.submodule_of(vault / "ordinary" / "note.md") is None
    # A nested history outside the vault is never a write target.
    assert guard.submodule_of(vault) == ("deep/sub", False)


@pytest.mark.medium
def test_unrecorded_history_roots_bound_writes_too(vault: Path) -> None:
    plain = vault / "holder" / "plain"
    engine = FakeNesting(vault.parent, [], {plain})
    guard = _guard(engine, vault)
    assert guard.submodule_of(plain / "new" / "note.md") == ("holder/plain", True)
    assert guard.submodule_of(vault / "holder") == ("holder/plain", False)
    assert guard.submodule_of(vault / "holder", holding=False) is None
    assert guard.submodule_of(vault / "ordinary") is None


@pytest.mark.medium
def test_the_refusal_is_the_guards_own(vault: Path) -> None:
    engine = FakeNesting(vault.parent, ["vault/deep/sub"])
    guard = _guard(engine, vault)
    with pytest.raises(SubmodulePathError, match="is inside"):
        guard.refuse(vault / "deep" / "sub" / "x.md", "path", "deep/sub/x.md")
    with pytest.raises(SubmodulePathError, match="holds"):
        guard.refuse(vault / "deep", "old_dir", "deep")
    guard.refuse(vault / "deep", "new_dir", "deep", holding=False)
    guard.refuse(vault / "ordinary" / "x.md", "path", "ordinary/x.md")


@pytest.mark.medium
def test_the_listing_is_asked_again_only_when_its_record_changes(vault: Path) -> None:
    engine = FakeNesting(vault.parent, [])
    guard = _guard(engine, vault)
    for _ in range(3):
        assert guard.submodule_of(vault / "deep" / "sub" / "x.md") is None
    assert engine.listings == 1
    engine.set_nested(["vault/deep/sub"])
    assert guard.submodule_of(vault / "deep" / "sub" / "x.md") == ("deep/sub", True)
    assert engine.listings == 2


@pytest.mark.medium
def test_a_failed_listing_keeps_the_last_and_is_asked_again(
    vault: Path, caplog: pytest.LogCaptureFixture
) -> None:
    engine = FakeNesting(vault.parent, ["vault/deep/sub"])
    guard = _guard(engine, vault)
    target = vault / "deep" / "sub" / "x.md"
    assert guard.submodule_of(target) == ("deep/sub", True)
    engine.list_failure = EngineError("store unavailable")
    engine.set_nested(["vault/deep/sub", "outside"])
    with caplog.at_level(logging.WARNING, logger="markdown_vault_core.git.submodules"):
        assert guard.submodule_of(target) == ("deep/sub", True)
        assert guard.submodule_of(target) == ("deep/sub", True)
    assert [r.msg.split()[0] for r in caplog.records] == ["submodule_list_failed"] * 2
    assert "store unavailable" in caplog.records[0].getMessage()
    engine.list_failure = None
    engine.set_nested([])
    assert guard.submodule_of(target) is None


@pytest.mark.medium
def test_a_record_the_engine_cannot_name_means_listing_every_time(
    vault: Path, caplog: pytest.LogCaptureFixture
) -> None:
    engine = FakeNesting(vault.parent, ["vault/deep/sub"])
    engine.record_failure = EngineError("no record")
    guard = _guard(engine, vault)
    with caplog.at_level(logging.WARNING, logger="markdown_vault_core.git.submodules"):
        for _ in range(2):
            assert guard.submodule_of(vault / "deep" / "sub") == ("deep/sub", True)
    assert [r.msg.split()[0] for r in caplog.records] == ["submodule_index_unknown"]
    assert engine.listings == 2


@pytest.mark.medium
def test_a_vault_with_no_history_refuses_nothing_and_asks_once(
    vault: Path, caplog: pytest.LogCaptureFixture
) -> None:
    asked: list[Path] = []

    def none(source: Path) -> None:
        asked.append(source)

    guard = SubmoduleGuard(vault, history_of=none)
    with caplog.at_level(logging.INFO, logger="markdown_vault_core.git.submodules"):
        assert guard.submodule_of(vault / "deep" / "sub") is None
        guard.refuse(vault / "deep", "path", "deep")
    assert asked == [vault.resolve()]
    assert [r.msg.split()[0] for r in caplog.records] == ["submodule_guard_inactive"]


@pytest.mark.medium
def test_a_refused_look_is_never_read_as_no_nested_history(vault: Path) -> None:
    engine = FakeNesting(vault.parent, [])
    engine.root_failure = PermissionError("refused")
    guard = _guard(engine, vault)
    with pytest.raises(PermissionError):
        guard.submodule_of(vault / "ordinary" / "x.md")
    with pytest.raises(PermissionError):
        guard.refuse(vault / "holder", "path", "holder")
