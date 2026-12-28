"""Pytest fixtures for tests that need a real git repository.

Provides:
- :func:`isolated_git`: Git environment isolation for synthetic repositories.
- :func:`git_repo`: a function-scoped local repository with one initial commit.
- :class:`GitRepoPair`: a small named tuple bundling the bare-remote and
  local-clone paths produced by :func:`git_repo_pair`.
- :func:`empty_repo_pair`: a bare remote with no revision and a clone of it.
- :func:`git_repo_pair`: a function-scoped fixture creating a fresh bare
  "remote" + local clone with one initial commit on ``main``.

These fixtures are intentionally minimal so they can be reused for any future
git-tool tests (force-pull, force-push, conflict resolution, etc.).  Every
invocation gets its own ``tmp_path`` so tests do not pollute each other.
"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING, NamedTuple

import pytest

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def isolated_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep operator Git configuration and identity out of synthetic repos."""
    # Remove all Git overrides, including repository selectors and config
    # injection; preserve the caller's ceiling so fixture discovery cannot
    # escape into the enclosing worktree when the caller sets that ceiling.
    for key in list(os.environ):
        if key.startswith("GIT_") and key != "GIT_CEILING_DIRECTORIES":
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")


class GitRepoPair(NamedTuple):
    """A bare 'remote' repo plus a local clone of it.

    Attributes:
        remote_path: Filesystem path to the bare repository acting as the
            upstream.  Pass this as ``origin`` when constructing additional
            clones in tests.
        local_path: Filesystem path to the local working clone.  Has one
            initial commit on ``main`` already pushed to ``origin``.
    """

    remote_path: Path
    local_path: Path


def _run_git(cwd: Path, *args: str) -> str:
    """Run a git command synchronously and return stdout.

    Args:
        cwd: Working directory for the git command.
        *args: Arguments passed to ``git`` (do not include the ``git``
            executable itself).

    Returns:
        Captured stdout from the git command.

    Raises:
        subprocess.CalledProcessError: If the command exits non-zero.
    """
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def _git_head(repo: Path) -> str:
    return _run_git(repo, "rev-parse", "HEAD").strip()


def why_not_integrated(caplog: pytest.LogCaptureFixture) -> str:
    """Return what the log says of the latest pull that integrated nothing.

    The engine's words stay in the log: a pull result carries its outcome
    and none of them.
    """
    record = [r for r in caplog.records if r.msg.startswith("git_integration_failed")][
        -1
    ]
    return record.getMessage().partition(" error=")[2]


def served_bytes(root: Path) -> dict[str, bytes]:
    """Return the bytes of every file under *root* outside ``.git``, by path."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


def unfinished_operations(repo: Path) -> list[str]:
    """Return what under ``.git`` marks a rebase or a merge as not concluded."""
    markers = ("rebase-merge", "rebase-apply", "MERGE_HEAD")
    return [name for name in markers if (repo / ".git" / name).exists()]


def _git_clone(pair: GitRepoPair, tmp_path: Path) -> Path:
    other = tmp_path / "other"
    _run_git(tmp_path, "clone", "-q", str(pair.remote_path), str(other))
    _run_git(other, "config", "user.name", "Test")
    _run_git(other, "config", "user.email", "test@example.com")
    return other


def _git_commit(repo: Path, name: str, content: str | bytes, message: str) -> str:
    data = content.encode("utf-8") if isinstance(content, str) else content
    (repo / name).write_bytes(data)
    _run_git(repo, "add", "--", name)
    _run_git(repo, "commit", "-qm", message)
    return _git_head(repo)


def _seed_remote_commit(
    pair: GitRepoPair, *, clone_name: str, file_name: str, body: str
) -> None:
    """Push one new commit to the bare remote from a sibling clone.

    This simulates an out-of-band update to the upstream that the local
    clone in *pair* has not yet seen.
    """
    sibling = pair.remote_path.parent / clone_name
    sibling.mkdir()
    _run_git(sibling, "init", "--initial-branch=main")
    _run_git(sibling, "config", "user.email", "other@example.com")
    _run_git(sibling, "config", "user.name", "Other")
    _run_git(sibling, "remote", "add", "origin", str(pair.remote_path))
    _run_git(sibling, "pull", "origin", "main")
    (sibling / file_name).write_text(body)
    _run_git(sibling, "add", file_name)
    _run_git(sibling, "commit", "-m", f"remote commit: {file_name}")
    _run_git(sibling, "push", "origin", "main")


@pytest.fixture
def git_repo(tmp_path: Path, isolated_git: None) -> Path:  # noqa: ARG001
    """Create a minimal git repository for testing."""
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(
        ["git", "-C", str(repo), "init"],
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.email", "test@test.com"],
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.name", "Test"],
        capture_output=True,
        check=True,
    )
    # Create an initial commit so HEAD exists.
    (repo / "README.md").write_text("# Test\n")
    subprocess.run(
        ["git", "-C", str(repo), "add", "."],
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "init"],
        capture_output=True,
        check=True,
    )
    return repo


@pytest.fixture
def git_repo_pair(tmp_path: Path, isolated_git: None) -> GitRepoPair:  # noqa: ARG001
    """Set up a bare 'remote' + local clone with one initial commit on main.

    The local clone has ``origin`` pointing at the bare remote and an
    upstream tracking branch (``main`` → ``origin/main``) established via
    ``git push -u``.

    Returns:
        :class:`GitRepoPair` with both paths populated.
    """
    remote = tmp_path / "remote.git"
    local = tmp_path / "local"
    remote.mkdir()
    _run_git(remote, "init", "--bare", "--initial-branch=main")

    local.mkdir()
    _run_git(local, "init", "--initial-branch=main")
    _run_git(local, "config", "user.email", "test@example.com")
    _run_git(local, "config", "user.name", "Test User")
    _run_git(local, "remote", "add", "origin", str(remote))

    # Initial commit so HEAD exists on both sides.
    (local / "README.md").write_text("# Test\n")
    _run_git(local, "add", "README.md")
    _run_git(local, "commit", "-m", "initial")
    _run_git(local, "push", "-u", "origin", "main")

    return GitRepoPair(remote_path=remote, local_path=local)


@pytest.fixture
def empty_repo_pair(tmp_path: Path, isolated_git: None) -> GitRepoPair:  # noqa: ARG001
    """Set up a bare 'remote' that holds no revision, and a clone of it.

    The clone is on a branch with no commit yet, as ``git clone`` leaves it,
    which is how a managed vault starts against a newly created remote.
    :func:`_git_clone` makes a second such clone, or an ordinary one once the
    remote holds a revision.
    """
    remote = tmp_path / "remote.git"
    local = tmp_path / "local"
    remote.mkdir()
    _run_git(remote, "init", "--bare", "--initial-branch=main")
    _run_git(tmp_path, "clone", "-q", str(remote), str(local))
    _run_git(local, "config", "user.email", "test@example.com")
    _run_git(local, "config", "user.name", "Test User")
    return GitRepoPair(remote_path=remote, local_path=local)


def _make_outer_repository(tmp_path: Path, vault: str) -> tuple[Path, Path]:
    """Create and stage the common outer fixture before layout-specific commits."""
    repo = tmp_path / "repo"
    source = repo / vault
    source.mkdir(parents=True)
    _run_git(repo, "init", "-q", "--initial-branch=main")
    _run_git(repo, "config", "user.email", "test@example.com")
    _run_git(repo, "config", "user.name", "Test User")
    (source / "top.md").write_text("# Top\n")
    _run_git(repo, "add", ".")
    return repo, source


def make_superproject(
    tmp_path: Path,
    *,
    vault: str = "",
    sub: str = "sub",
    note: str = "# Upstream\n",
    extra: dict[str, str] | None = None,
) -> Path:
    """Build a superproject holding a submodule at ``<vault>/<sub>`` (#1564).

    The layout ``docs/design/reference/git-submodules.md`` was observed on:
    the submodule holds ``note.md``, added with ``git submodule add`` from a
    local repository and committed. With *vault* set, the vault is that
    subfolder of the repository and a second submodule sits at ``other``,
    outside it.

    Args:
        tmp_path: A fresh directory to build under.
        vault: The vault's folder inside the repository, ``""`` for its root.
        sub: The submodule's path inside the vault.
        note: The text of the submodule's ``note.md``.
        extra: More files for the submodule, by path inside it.

    Returns:
        The vault directory: the repository root, or its *vault* subfolder.
    """
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    _run_git(upstream, "init", "-q", "--initial-branch=main")
    _run_git(upstream, "config", "user.email", "test@example.com")
    _run_git(upstream, "config", "user.name", "Test User")
    (upstream / "note.md").write_text(note)
    for name, text in (extra or {}).items():
        (upstream / name).write_text(text)
    _run_git(upstream, "add", ".")
    _run_git(upstream, "commit", "-qm", "initial")

    repo, source = _make_outer_repository(tmp_path, vault)
    add = ["-c", "protocol.file.allow=always", "submodule", "add", "-q"]
    _run_git(repo, *add, str(upstream), f"{vault}/{sub}" if vault else sub)
    if vault:
        _run_git(repo, *add, str(upstream), "other")
    _run_git(repo, "commit", "-qm", "add submodule")
    return source


def make_nested_repository(
    tmp_path: Path,
    *,
    vault: str = "",
    sub: str = "sub",
) -> Path:
    """Build a vault holding a plain repository with no gitlink (#1949).

    Args:
        tmp_path: A fresh directory to build under.
        vault: The vault's folder within the enclosing repository.
        sub: The plain repository's path within the vault.

    Returns:
        The vault directory, with top.md committed in its enclosing repository.
    """
    repo, source = _make_outer_repository(tmp_path, vault)
    _run_git(repo, "commit", "-qm", "initial")
    nested = source / sub
    nested.mkdir(parents=True)
    _run_git(nested, "init", "-q", "--initial-branch=main")
    (nested / "note.md").write_text("# Upstream\n")
    return source
