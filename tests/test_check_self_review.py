"""The self-review pre-push check covers every branch a push sends (#2937).

pre-commit tells the hooks of its configuration about the first ref of a push
only; the refs reach ``scripts/check_self_review.py`` through the legacy hook
it installs (``docs/design/reference/pre-commit-pre-push.md``).
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml
from scripts.check_self_review import (
    HOOK_ID,
    LEGACY_HOOK,
    SKIP_HINT,
    SKIP_SECTION,
    legacy_hook_path,
    main,
    pushed_commits,
    skipped,
)

from tests.fixtures.git import _run_git

if TYPE_CHECKING:
    from tests.fixtures.git import GitRepoPair

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "check_self_review.py"
PRE_COMMIT_CONFIG = REPO_ROOT / ".pre-commit-config.yaml"
SKILL = REPO_ROOT / ".agents" / "skills" / "self-reviewing" / "SKILL.md"

HEAD = "1a2b3c4d5e6f" + "0" * 27 + "9"
OTHER = "f" * 40
ZERO = "0" * 40
REPORT = "## Self-review abcdef0..1234567\n\nCharters: rules.\n"


def line(local_sha: str, remote_ref: str = "refs/heads/topic") -> str:
    """One line as git writes it to a pre-push hook."""
    return f"refs/heads/topic {local_sha} {remote_ref} {OTHER}"


# pushed_commits: what git's lines say needs a review


@pytest.mark.small
def test_every_branch_of_a_push_is_read() -> None:
    pushed = pushed_commits(f"{line(HEAD)}\n{line(OTHER, 'refs/heads/upper')}\n")

    assert pushed == [("refs/heads/topic", HEAD), ("refs/heads/upper", OTHER)]


@pytest.mark.small
def test_deleting_a_branch_needs_no_review() -> None:
    assert pushed_commits(f"(delete) {ZERO} refs/heads/topic {OTHER}") == []


@pytest.mark.small
@pytest.mark.parametrize("remote_ref", ["refs/tags/v1.0.0", "refs/notes/commits"])
def test_a_ref_that_is_not_a_branch_needs_no_review(remote_ref: str) -> None:
    assert pushed_commits(line(HEAD, remote_ref)) == []


@pytest.mark.small
def test_sha256_object_names_are_read() -> None:
    sha256 = "a" * 64

    pushed = pushed_commits(f"refs/heads/topic {sha256} refs/heads/topic {'0' * 64}")

    assert pushed == [("refs/heads/topic", sha256)]


@pytest.mark.small
def test_a_local_ref_with_a_space_is_read() -> None:
    pushed = pushed_commits(f"HEAD~1 extra {HEAD} refs/heads/topic {OTHER}")

    assert pushed == [("refs/heads/topic", HEAD)]


@pytest.mark.small
@pytest.mark.parametrize(
    "text",
    [
        pytest.param(f"refs/heads/topic {HEAD} refs/heads/topic", id="three-fields"),
        pytest.param(f"refs/heads/topic main refs/heads/topic {OTHER}", id="not-a-sha"),
    ],
)
def test_a_malformed_line_is_an_error(text: str) -> None:
    with pytest.raises(ValueError, match="not a pre-push line"):
        pushed_commits(text)


@pytest.mark.small
def test_malformed_hook_input_refuses_the_push(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--hook"], stdin=io.StringIO("garbage\n")) == 1
    assert "not a pre-push line" in capsys.readouterr().err


@pytest.mark.small
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(HOOK_ID, True, id="alone"),
        pytest.param(f"vale, {HOOK_ID}", True, id="in-a-list"),
        pytest.param("vale", False, id="another-hook"),
        pytest.param("", False, id="empty"),
    ],
)
def test_skip_names_the_hook_as_pre_commit_reads_it(value: str, expected: bool) -> None:
    assert skipped({"SKIP": value}) is expected


# main: against a real repository


@pytest.fixture
def repo(git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A repository as the working directory; returns its one commit."""
    monkeypatch.chdir(git_repo)
    monkeypatch.delenv("SKIP", raising=False)
    return _run_git(git_repo, "rev-parse", "HEAD").strip()


@pytest.mark.medium
def test_a_push_of_an_unreviewed_commit_is_refused(
    repo: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--hook"], stdin=io.StringIO(line(repo))) == 1

    err = capsys.readouterr().err
    assert f"no recorded self-review of {repo[:12]}" in err
    assert "refs/heads/topic" in err
    assert SKIP_HINT in err
    assert SKIP_SECTION in err
    assert "Only a person pushing without an agent" in err


@pytest.mark.medium
def test_the_refusal_names_a_section_the_skill_has() -> None:
    skill = SKILL.read_text()

    assert f"## {SKIP_SECTION}\n" in skill
    assert SKIP_HINT in skill


@pytest.mark.medium
def test_a_push_passes_once_the_review_is_recorded(repo: str, git_repo: Path) -> None:
    assert main(["--record"], stdin=io.StringIO(REPORT)) == 0

    assert (git_repo / ".git" / "self-review" / f"{repo}.md").read_text() == REPORT
    assert main(["--hook"], stdin=io.StringIO(line(repo))) == 0


@pytest.mark.medium
def test_a_report_without_the_heading_is_not_recorded(
    repo: str, git_repo: Path
) -> None:
    assert main(["--record"], stdin=io.StringIO("looks fine\n")) == 1

    assert not (git_repo / ".git" / "self-review" / f"{repo}.md").exists()


@pytest.mark.medium
def test_one_unreviewed_branch_refuses_the_whole_push(
    repo: str, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["--record"], stdin=io.StringIO(REPORT))
    pushed = f"{line(repo)}\n{line(OTHER, 'refs/heads/upper')}\n"

    assert main(["--hook"], stdin=io.StringIO(pushed)) == 1

    err = capsys.readouterr().err
    assert f"{OTHER[:12]}, the commit this push sends to refs/heads/upper" in err
    assert repo[:12] not in err


@pytest.mark.medium
def test_skip_lets_an_unreviewed_push_through(
    repo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SKIP", HOOK_ID)

    assert main(["--hook"], stdin=io.StringIO(line(repo))) == 0


@pytest.mark.medium
@pytest.mark.parametrize(
    ("remote", "status"),
    [("origin", 0), ("elsewhere", 1), (None, 1)],
    ids=["the-remote-holds-it", "another-remote", "no-remote-named"],
)
def test_a_tip_the_remote_holds_needs_no_review(
    remote: str | None,
    status: int,
    git_repo_pair: GitRepoPair,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A branch cut at a commit of the remote's sends that remote no commit."""
    local = git_repo_pair.local_path
    monkeypatch.chdir(local)
    monkeypatch.delenv("SKIP", raising=False)
    held = _run_git(local, "rev-parse", "origin/main").strip()
    cut = f"refs/heads/cut {held} refs/heads/cut {ZERO}"
    args = ["--hook"] if remote is None else ["--hook", remote, "file:///url"]

    assert main(args, stdin=io.StringIO(cut)) == status


@pytest.mark.medium
def test_a_tip_ahead_of_the_remote_needs_a_review(
    git_repo_pair: GitRepoPair, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = git_repo_pair.local_path
    monkeypatch.chdir(local)
    monkeypatch.delenv("SKIP", raising=False)
    _run_git(local, "commit", "-q", "--allow-empty", "-m", "test: ahead")
    ahead = _run_git(local, "rev-parse", "HEAD").strip()

    assert (
        main(["--hook", "origin", "file:///url"], stdin=io.StringIO(line(ahead))) == 1
    )


# The legacy hook: where pre-commit hands over every ref


@pytest.mark.medium
@pytest.mark.usefixtures("repo")
@pytest.mark.parametrize("terminal", [False, True], ids=["empty", "terminal"])
def test_without_refs_the_check_installs_its_legacy_hook_and_refuses_once(
    terminal: bool,
    git_repo: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hook = git_repo / ".git" / "hooks" / "pre-push.legacy"
    stdin = io.StringIO("unread" if terminal else "")
    monkeypatch.setattr(stdin, "isatty", lambda: terminal, raising=False)

    assert main(["--hook"], stdin=stdin) == 1

    assert hook.read_text() == LEGACY_HOOK
    assert os.access(hook, os.X_OK)
    assert "push again" in capsys.readouterr().err
    assert main(["--hook"], stdin=io.StringIO("")) == 0


@pytest.mark.medium
@pytest.mark.usefixtures("repo")
@pytest.mark.parametrize(
    "other_hook", [b"#!/bin/sh\nexit 0\n", b"\x7fELF\xff\xfe"], ids=["script", "binary"]
)
def test_another_legacy_hook_is_left_alone(
    other_hook: bytes, git_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    hook = git_repo / ".git" / "hooks" / "pre-push.legacy"
    hook.write_bytes(other_hook)

    assert main(["--hook"], stdin=io.StringIO("")) == 1

    assert hook.read_bytes() == other_hook
    assert "holds another hook" in capsys.readouterr().err


@pytest.mark.medium
@pytest.mark.usefixtures("repo")
def test_an_older_legacy_hook_of_this_script_is_rewritten(git_repo: Path) -> None:
    hook = git_repo / ".git" / "hooks" / "pre-push.legacy"
    hook.write_text(LEGACY_HOOK.replace("exec ", ""))
    hook.chmod(0o755)

    assert main(["--hook"], stdin=io.StringIO("")) == 1

    assert hook.read_text() == LEGACY_HOOK


@pytest.mark.medium
@pytest.mark.usefixtures("repo")
def test_a_linked_worktree_shares_the_legacy_hook(
    git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = tmp_path / "linked"
    _run_git(git_repo, "worktree", "add", "-q", str(worktree), "-b", "linked")
    monkeypatch.chdir(worktree)

    assert main(["--hook"], stdin=io.StringIO("")) == 1

    assert legacy_hook_path() == git_repo / ".git" / "hooks" / "pre-push.legacy"
    assert legacy_hook_path().read_text() == LEGACY_HOOK


@pytest.mark.medium
@pytest.mark.parametrize(
    "older_script",
    [None, "import sys\nsys.exit(1)\n"],
    ids=["no-script", "script-that-reads-no-refs"],
)
def test_the_legacy_hook_leaves_an_older_checkout_to_its_own_hook(
    older_script: str | None, tmp_path: Path
) -> None:
    """The hooks directory is shared by worktrees on commits before #2937."""
    hook = tmp_path / "pre-push.legacy"
    hook.write_text(LEGACY_HOOK)
    hook.chmod(0o755)
    if older_script is not None:
        (tmp_path / "scripts").mkdir()
        (tmp_path / "scripts" / SCRIPT.name).write_text(older_script)

    ran = subprocess.run(
        [str(hook), "origin", "url"],
        cwd=tmp_path,
        input=f"{line(HEAD)}\n",
        capture_output=True,
        text=True,
        check=False,
    )

    assert (ran.returncode, ran.stdout, ran.stderr) == (0, "", "")


# Through pre-commit itself, with the hook this repository configures


def _push(local: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Push to ``origin``; pre-commit's report and the hooks' words are in stdout."""
    return subprocess.run(
        ["git", "push", "origin", *args],
        cwd=local,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )


def _legacy_hook_of(local: Path) -> Path:
    """Where the legacy hook of the clone ``local`` is."""
    return local / ".git" / "hooks" / "pre-push.legacy"


def _branch(local: Path, name: str, *, recorded: bool) -> str:
    """A new branch with one commit, reviewed or not; returns the commit."""
    _run_git(local, "switch", "-q", "-c", name)
    _run_git(local, "commit", "-q", "--allow-empty", "-m", f"test: {name}")
    if recorded:
        subprocess.run(
            [sys.executable, "scripts/check_self_review.py", "--record"],
            cwd=local,
            input=REPORT,
            capture_output=True,
            text=True,
            check=True,
        )
    return _run_git(local, "rev-parse", "HEAD").strip()


@pytest.fixture
def clone_with_the_hook(
    git_repo_pair: GitRepoPair, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A clone that runs this repository's ``self-review`` hook under pre-commit."""
    local = git_repo_pair.local_path
    hooks = [
        hook
        for repo in yaml.safe_load(PRE_COMMIT_CONFIG.read_text())["repos"]
        for hook in repo["hooks"]
        if hook["id"] == HOOK_ID
    ]
    config = {"repos": [{"repo": "local", "hooks": hooks}]}
    (local / ".pre-commit-config.yaml").write_text(yaml.safe_dump(config))
    (local / "scripts").mkdir()
    (local / "scripts" / SCRIPT.name).write_text(SCRIPT.read_text())
    _run_git(local, "add", "-A")
    _run_git(local, "commit", "-q", "-m", "chore: the hook")
    _run_git(local, "push", "-q", "origin", "main")
    monkeypatch.setenv("PRE_COMMIT_HOME", str(tmp_path / "pre-commit-home"))
    monkeypatch.delenv("SKIP", raising=False)
    subprocess.run(
        [sys.executable, "-m", "pre_commit", "install", "--hook-type", "pre-push"],
        cwd=local,
        capture_output=True,
        check=True,
    )
    return local


@pytest.mark.medium
def test_a_push_of_several_branches_has_each_of_them_checked(
    clone_with_the_hook: Path,
) -> None:
    local = clone_with_the_hook
    _branch(local, "reviewed", recorded=True)
    unreviewed = _branch(local, "unreviewed", recorded=False)

    first = _push(local, "reviewed", "unreviewed")
    second = _push(local, "reviewed", "unreviewed")

    assert first.returncode != 0
    assert "push again" in first.stdout
    assert second.returncode != 0
    assert f"no recorded self-review of {unreviewed[:12]}" in second.stdout
    assert _run_git(local, "ls-remote", "--heads", "origin").split()[1::2] == [
        "refs/heads/main"
    ]


@pytest.mark.medium
def test_a_push_of_reviewed_branches_passes(clone_with_the_hook: Path) -> None:
    local = clone_with_the_hook
    _branch(local, "lower", recorded=True)
    _branch(local, "upper", recorded=True)
    _push(local, "lower", "upper")

    pushed = _push(local, "lower", "upper")

    assert pushed.returncode == 0, pushed.stdout
    assert _run_git(local, "ls-remote", "--heads", "origin").split()[1::2] == [
        "refs/heads/lower",
        "refs/heads/main",
        "refs/heads/upper",
    ]


@pytest.mark.medium
def test_skip_reaches_the_check_through_pre_commit(
    clone_with_the_hook: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = clone_with_the_hook
    _branch(local, "unreviewed", recorded=False)
    _push(local, "unreviewed")
    monkeypatch.setenv("SKIP", HOOK_ID)

    assert _push(local, "unreviewed").returncode == 0


@pytest.mark.medium
def test_the_name_of_the_remote_reaches_the_check_through_pre_commit(
    clone_with_the_hook: Path,
) -> None:
    """``main`` has no recorded review, and the remote holds its tip."""
    local = clone_with_the_hook
    # pre-commit runs none of its own hooks for a push without new commits,
    # so that push installs nothing: an earlier one did.
    _branch(local, "unreviewed", recorded=False)
    _push(local, "unreviewed")
    assert _legacy_hook_of(local).is_file()

    pushed = _push(local, "main:refs/heads/cut")

    assert pushed.returncode == 0, pushed.stdout
    assert "refs/heads/cut" in _run_git(local, "ls-remote", "--heads", "origin")
