"""How a token reaches git: a helper script, and the values in the environment."""

from __future__ import annotations

import errno
import io
import os
import subprocess
import tempfile
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.git._run import cleanup_git_env, git_env
from tests.fixtures.git import _run_git

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair

# The helper is a script on the disk that git runs.
pytestmark = pytest.mark.medium


@pytest.fixture
def helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return the folder the helper scripts are written to."""
    folder = tmp_path / "helpers"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.mark.parametrize(
    ("prompt", "answer"),
    [
        ("Username for 'https://example.com': ", "oauth2\n"),
        ("Password for 'https://oauth2@example.com': ", "t0k\n"),
    ],
)
def test_the_helper_answers_each_prompt_of_git(
    helpers: Path, prompt: str, answer: str
) -> None:
    env = git_env("t0k", "oauth2")
    assert env is not None
    (helper,) = helpers.iterdir()
    assert env["GIT_ASKPASS"] == str(helper)
    said = subprocess.run(
        [helper, prompt], capture_output=True, text=True, check=True, env=env
    )
    assert said.stdout == answer
    assert "t0k" not in helper.read_text()


@pytest.mark.parametrize("absent", [(), ("fchmod",)], ids=["posix", "no-fchmod"])
def test_the_helper_is_the_owners_to_run_and_gone_after_cleanup(
    helpers: Path, monkeypatch: pytest.MonkeyPatch, absent: tuple[str, ...]
) -> None:
    """Also where the platform has no ``os.fchmod``, as on Windows."""
    for name in absent:
        monkeypatch.delattr(os, name)
    env = git_env("t0k", "oauth2")
    assert env is not None
    (helper,) = helpers.iterdir()
    assert helper.stat().st_mode & 0o777 == 0o700
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    cleanup_git_env(env)
    assert list(helpers.iterdir()) == []
    left = {"GIT_ASKPASS", "MVMCP_GIT_USERNAME", "MVMCP_GIT_TOKEN"} & env.keys()
    assert left == set()


class _FullDisk(io.TextIOWrapper):
    """A text file whose disk has no room."""

    def write(self, _text: str) -> int:
        raise OSError(errno.ENOSPC, "no space")


def _no_room(fd: int, _mode: str) -> io.TextIOWrapper:
    return _FullDisk(io.BufferedWriter(io.FileIO(fd, "w")))


def _refused(_fd: int, _mode: int) -> None:
    raise OSError(errno.EPERM, "not permitted")


@pytest.mark.parametrize(
    ("step", "failure", "code"),
    [("fchmod", _refused, errno.EPERM), ("fdopen", _no_room, errno.ENOSPC)],
)
def test_a_helper_that_cannot_be_written_leaves_nothing_behind(
    helpers: Path,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
    failure: Any,
    code: int,
) -> None:
    """The first error is the one raised, not one of closing the file again (#659)."""
    monkeypatch.setattr(os, step, failure)
    with pytest.raises(OSError) as raised:
        git_env("t0k", "oauth2")
    assert raised.value.errno == code
    assert list(helpers.iterdir()) == []


def test_a_published_write_gives_git_the_token_in_the_environment_only(
    git_repo_pair: GitRepoPair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No command line holds it: any user of the machine can list those."""
    real = subprocess.run
    commands: list[list[str]] = []
    given: list[tuple[str, str]] = []

    def record(argv: list[str], **kwargs: Any) -> Any:
        commands.append([str(arg) for arg in argv])
        env = kwargs.get("env") or {}
        if "push" in argv:
            given.append((env["MVMCP_GIT_USERNAME"], env["MVMCP_GIT_TOKEN"]))
        return real(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", record)
    note = git_repo_pair.local_path / "note.md"
    note.write_text("# Note\n")
    store = GitWriteStrategy(
        GitWriteSettings(
            token="s3cret-t0k", username="oauth2", push_delay_s=0, git_lfs=False
        )
    )
    try:
        store(note, "# Note\n", "write")
        store.flush()
    finally:
        store.close()
    assert given == [("oauth2", "s3cret-t0k")]
    assert not [argv for argv in commands if "s3cret-t0k" in " ".join(argv)]
    published = _run_git(git_repo_pair.remote_path, "log", "-1", "--format=%s", "main")
    assert published.strip() == "write: note.md"
