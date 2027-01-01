"""Git stderr is safe for line-oriented logs without changing results."""

import logging
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from markdown_vault_core.git import GitWriteSettings, GitWriteStrategy, _cli_engine
from markdown_vault_core.git._engine import EngineCommandError
from markdown_vault_core.git.types import PullResult
from tests.fixtures.git import (
    GitRepoPair,
    _git_clone,
    _git_commit,
    _git_head,
    _run_git,
)

pytestmark = pytest.mark.medium


def test_force_push_logs_one_line_but_preserves_hint(
    git_repo_pair: GitRepoPair, caplog: pytest.LogCaptureFixture
) -> None:
    repo = git_repo_pair.local_path
    (repo / "pending.md").write_text("pending")
    _run_git(repo, "add", "pending.md")
    _run_git(repo, "commit", "-m", "pending")
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_push=True, token="secret-token"), repo_path=repo
    )
    original_git = _cli_engine.run_git

    def failing_push(root: Path, *args: str, **kwargs: object) -> str:
        if args[0] == "push":
            raise subprocess.CalledProcessError(
                1, args, stderr="remote: secret-token  \n  denied\taccess\n"
            )
        return original_git(root, *args, **kwargs)  # type: ignore[arg-type]

    with (
        patch.object(_cli_engine, "run_git", side_effect=failing_push),
        caplog.at_level(logging.ERROR, logger="markdown_vault_core.git"),
    ):
        result = strategy.force_push()

    # The scheduler logs the same event name for a deferred push; another
    # test's timer can still fire here, so take this strategy's own record.
    record = next(
        r
        for r in caplog.records
        if r.msg.startswith("git_push_failed strategy=force_push")
    )
    assert "remote: *** denied access" in record.getMessage()
    assert "\n" not in record.getMessage()
    assert "secret-token" not in record.getMessage()
    cause = next(r for r in caplog.records if "git_remote_unsynced" in r.msg)
    assert "cause=remote: *** denied access" in cause.getMessage()
    assert result.outcome == "failed"
    assert result.hint is not None and "denied" not in result.hint


def test_failed_integration_logs_one_redacted_line(
    git_repo_pair: GitRepoPair, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    repo = git_repo_pair.local_path
    other = _git_clone(git_repo_pair, tmp_path)
    _git_commit(other, "theirs.md", "theirs\n", "theirs")
    _run_git(other, "push", "-q")
    _git_commit(repo, "ours.md", "ours\n", "ours")
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_push=False, token="secret-token"), repo_path=repo
    )
    failure = EngineCommandError(
        ("merge-tree",), 128, "fatal: secret-token\n  merge failed\t now\n"
    )

    with (
        patch.object(_cli_engine.GitCliEngine, "integrate", side_effect=failure),
        caplog.at_level(logging.WARNING, logger="markdown_vault_core.git"),
    ):
        result = strategy.force_pull()

    record = next(
        r for r in caplog.records if r.msg.startswith("git_integration_failed")
    )
    assert record.getMessage().endswith("error=fatal: *** merge failed now")
    # The engine's words stay in the log: the result carries the outcome.
    assert result == PullResult.head_unchanged_failure(_git_head(repo), "not_combined")
