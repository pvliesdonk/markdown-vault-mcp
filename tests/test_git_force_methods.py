"""Unit tests for :meth:`GitWriteStrategy.force_pull` and
:meth:`GitWriteStrategy.force_push` (added in #444).

The bare-remote + local-clone fixture lives in :mod:`tests.fixtures.git`
so the same setup can be reused by future tests for the higher-level
``sync_now`` MCP tool.
"""

from __future__ import annotations

import logging
import subprocess
from typing import TYPE_CHECKING, get_args

import pytest

from markdown_vault_mcp.git import (
    GitWriteSettings,
    GitWriteStrategy,
    PullOutcome,
    PullResult,
    PushOutcome,
    PushResult,
)
from tests.fixtures.git import _run_git, _seed_remote_commit, why_not_integrated

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair


@pytest.mark.small
class TestPullOutcomes:
    """What a pull did is one of a closed set, and always said."""

    def test_the_set_is_closed(self) -> None:
        from markdown_vault_mcp.git import types

        named = {
            value
            for name, value in vars(types).items()
            if name.startswith("PULL_OUTCOME_")
        }
        assert named == set(get_args(PullOutcome))
        assert sorted(named) == [
            "advanced",
            "blocked_by_unrecorded_changes",
            "conflicts_kept",
            "merged",
            "no_history",
            "no_remote",
            "not_combined",
            "pull_disabled",
            "remote_unreachable",
            "unrelated_history",
            "up_to_date",
            "would_advance",
            "would_merge",
        ]

    @pytest.mark.parametrize("outcome", get_args(PullOutcome))
    def test_every_outcome_makes_a_result(self, outcome: PullOutcome) -> None:
        assert PullResult.head_unchanged_failure("a", outcome).outcome == outcome

    @pytest.mark.parametrize("outcome", ["conflict_resolution_failed", "", None])
    def test_a_word_outside_the_set_is_refused(self, outcome: object) -> None:
        with pytest.raises(ValueError, match="not a pull outcome"):
            PullResult.head_unchanged_failure("a", outcome)  # type: ignore[arg-type]

    def test_an_outcome_is_required(self) -> None:
        with pytest.raises(TypeError, match="outcome"):
            PullResult(  # type: ignore[call-arg]
                applied=True,
                revisions_received=0,
                revision_before="a",
                revision_after="a",
            )


def _pushed(outcome: object) -> PushResult:
    """Return a push result that says *outcome*."""
    return PushResult(
        applied=False,
        revisions_published=0,
        remote_revision_before="a",
        remote_revision_after="a",
        outcome=outcome,  # type: ignore[arg-type]
    )


@pytest.mark.small
class TestPushOutcomes:
    """What a push did is one of a closed set, and always said."""

    def test_the_set_is_closed(self) -> None:
        from markdown_vault_mcp.git import types

        named = {
            value
            for name, value in vars(types).items()
            if name.startswith("PUSH_OUTCOME_")
        }
        assert named == set(get_args(PushOutcome))
        assert sorted(named) == [
            "failed",
            "no_history",
            "no_remote",
            "not_previewable",
            "nothing_to_publish",
            "published",
            "remote_has_newer",
        ]

    @pytest.mark.parametrize("outcome", get_args(PushOutcome))
    def test_every_outcome_makes_a_result(self, outcome: PushOutcome) -> None:
        assert _pushed(outcome).outcome == outcome

    @pytest.mark.parametrize("outcome", ["push_failed", "non_fast_forward", "", None])
    def test_a_word_outside_the_set_is_refused(self, outcome: object) -> None:
        with pytest.raises(ValueError, match="not a push outcome"):
            _pushed(outcome)

    def test_an_outcome_is_required(self) -> None:
        with pytest.raises(TypeError, match="outcome"):
            PushResult(  # type: ignore[call-arg]
                applied=True,
                revisions_published=0,
                remote_revision_before="a",
                remote_revision_after="a",
            )

    def test_the_old_names_are_gone(self) -> None:
        import markdown_vault_mcp.git as git

        assert not [name for name in vars(git) if name.startswith("PUSH_REASON_")]


@pytest.mark.medium
class TestForcePull:
    """:meth:`GitWriteStrategy.force_pull` pulls from origin synchronously."""

    def test_clean_fast_forward_returns_applied(
        self, git_repo_pair: GitRepoPair
    ) -> None:
        """A simple ff-only pull reports applied=True with the new commit count."""
        from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy

        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone2",
            file_name="new.md",
            body="from remote\n",
        )

        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=True, enable_push=False),
            repo_path=git_repo_pair.local_path,
        )
        result = strategy.force_pull()

        assert result.applied is True
        assert result.outcome == "advanced"
        assert result.revisions_received == 1
        assert (git_repo_pair.local_path / "new.md").exists()
        assert result.revision_before != result.revision_after


@pytest.mark.medium
class TestPullDivergenceClassification:
    """#1292: the pipeline classifies the clone before merging or predicting.

    The reported incident: a dry-run pull answered ``fast_forward=True`` for a
    divergence the real pull then refused, so an operator watching writes
    strand locally read the clone as healthy.
    """

    @staticmethod
    def _local_commit(repo: Path, file_name: str, body: str) -> None:
        """Commit one file on the local clone without pushing it."""
        (repo / file_name).write_text(body)
        _run_git(repo, "add", file_name)
        _run_git(repo, "commit", "-m", f"local commit: {file_name}")

    def test_a_clone_that_is_only_ahead_pulls_nothing(
        self, git_repo_pair: GitRepoPair
    ) -> None:
        """Unpushed local commits leave HEAD alone — and are reported that way.

        The remote tip is an ancestor of HEAD, so ``merge --ff-only`` is a
        no-op success.  Reporting the remote tip as ``to_sha`` made a pull
        that moved nothing look like a pull that moved HEAD backwards, which
        is also what made ``sync_now`` reindex for it.
        """
        self._local_commit(git_repo_pair.local_path, "unpushed.md", "local\n")
        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=True, enable_push=False),
            repo_path=git_repo_pair.local_path,
        )
        head = _run_git(git_repo_pair.local_path, "rev-parse", "HEAD").strip()

        result = strategy.force_pull()

        assert result.applied is True
        assert result.outcome == "up_to_date"
        assert result.revisions_received == 0
        assert result.revision_before == head
        assert result.revision_after == head
        assert _run_git(git_repo_pair.local_path, "rev-parse", "HEAD").strip() == head

    def test_an_available_fast_forward_can_still_fail_on_a_dirty_tree(
        self, git_repo_pair: GitRepoPair, caplog: pytest.LogCaptureFixture
    ) -> None:
        """History says fast-forward; the working tree can still refuse it.

        The classification only reads history, so the ``merge --ff-only``
        attempt stays wrapped: an uncommitted edit to a file the incoming
        commit also touches makes git refuse, and the pull fails with HEAD
        where it was.  Nothing was being combined, so the outcome says what
        blocked it (#2502); the operator's log word is the one it was.
        """
        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_dirty_tree",
            file_name="README.md",
            body="remote edit\n",
        )
        (git_repo_pair.local_path / "README.md").write_text("uncommitted local\n")
        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=True, enable_push=False),
            repo_path=git_repo_pair.local_path,
        )
        head = _run_git(git_repo_pair.local_path, "rev-parse", "HEAD").strip()

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp.git"):
            result = strategy.force_pull()

        assert result.applied is False
        assert result.outcome == "blocked_by_unrecorded_changes"
        assert result.revision_before == result.revision_after == head
        line = next(
            r for r in caplog.records if r.msg.startswith("git_integration_failed")
        )
        assert "local changes" in line.getMessage()
        assert "\n" not in line.getMessage()
        # The edit in the way is itself an unrecorded change, which outranks
        # the pull's own condition as the reason a caller reads.
        health = strategy.sync_health()
        assert health is not None and health.reason == "unrecorded_changes"
        opened = next(
            r for r in caplog.records if r.msg.startswith("git_remote_unsynced")
        )
        assert opened.getMessage().startswith(
            "git_remote_unsynced kind=pull reason=conflict_resolution_failed "
        )
        # The uncommitted edit is still on disk — nothing was thrown away.
        assert (
            git_repo_pair.local_path / "README.md"
        ).read_text() == "uncommitted local\n"


@pytest.mark.medium
class TestForcePush:
    """:meth:`GitWriteStrategy.force_push` pushes to origin synchronously."""

    def test_clean_push_returns_applied(self, git_repo_pair: GitRepoPair) -> None:
        """One local commit ahead → push → applied=True, revisions_published=1."""
        from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy

        # Create a local commit not yet on origin.
        (git_repo_pair.local_path / "local.md").write_text("local change\n")
        _run_git(git_repo_pair.local_path, "add", "local.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "local commit")

        local_head = _run_git(git_repo_pair.local_path, "rev-parse", "HEAD").strip()
        remote_before = _run_git(
            git_repo_pair.local_path, "rev-parse", "@{upstream}"
        ).strip()
        assert local_head != remote_before

        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=False, enable_push=True),
            repo_path=git_repo_pair.local_path,
        )
        result = strategy.force_push()

        assert result.applied is True
        assert result.revisions_published == 1
        assert result.remote_revision_before == remote_before
        assert result.remote_revision_after == local_head

    def test_remote_has_newer_returns_hint(self, git_repo_pair: GitRepoPair) -> None:
        """Remote moves ahead + local diverges → the push is rejected as behind."""
        from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy

        # Sibling clone advances the remote so origin/main has a commit
        # the local clone has never seen.
        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone2nff",
            file_name="remote_only.md",
            body="remote\n",
        )

        # Local makes a divergent commit (not based on the new remote tip).
        (git_repo_pair.local_path / "local_only.md").write_text("local\n")
        _run_git(git_repo_pair.local_path, "add", "local_only.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "local divergent")

        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=False, enable_push=True),
            repo_path=git_repo_pair.local_path,
        )
        result = strategy.force_push()

        assert result.applied is False
        assert result.outcome == "remote_has_newer"
        assert result.hint is not None
        assert "sync_now with direction 'both'" in result.hint
        # HEAD on remote did not move.
        assert result.remote_revision_before == result.remote_revision_after


class TestForceMethodsErrorBranches:
    """Error-path coverage for ``force_pull`` / ``force_push``.

    What each answer of the engine makes the store report is tested without
    a repository in ``tests/test_git_exchange_port.py``. These tests keep the
    cases git itself has to produce.
    """

    @pytest.mark.small
    def test_force_pull_without_repo_path_raises_runtime_error(self) -> None:
        """``force_pull`` requires ``repo_path`` set at construction time."""
        from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy

        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=True, enable_push=False)
        )
        with pytest.raises(RuntimeError, match="repo_path"):
            strategy.force_pull()

    @pytest.mark.small
    def test_force_push_without_repo_path_raises_runtime_error(self) -> None:
        """``force_push`` requires ``repo_path`` set at construction time."""
        from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy

        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=False, enable_push=True)
        )
        with pytest.raises(RuntimeError, match="repo_path"):
            strategy.force_push()

    @pytest.mark.medium
    def test_force_pull_fetch_failed_when_remote_unreachable(
        self, tmp_path: Path
    ) -> None:
        """Unreachable origin URL → ``applied=False``, ``remote_unreachable``."""
        from markdown_vault_mcp.git import (
            PULL_OUTCOME_REMOTE_UNREACHABLE,
            GitWriteSettings,
            GitWriteStrategy,
        )

        repo = tmp_path / "repo"
        repo.mkdir()
        _run_git(repo, "init", "--initial-branch=main")
        _run_git(repo, "config", "user.email", "x@example.com")
        _run_git(repo, "config", "user.name", "X")
        # Point origin at a path that does not exist — ``git fetch`` exits non-zero.
        _run_git(
            repo, "remote", "add", "origin", str(tmp_path / "definitely-not-a-repo")
        )
        (repo / "f.md").write_text("hi\n")
        _run_git(repo, "add", "f.md")
        _run_git(repo, "commit", "-m", "initial")

        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=True, enable_push=False), repo_path=repo
        )
        head_before = _run_git(repo, "rev-parse", "HEAD").strip()
        result = strategy.force_pull()

        assert result.applied is False
        assert result.outcome == PULL_OUTCOME_REMOTE_UNREACHABLE
        assert result.revisions_received == 0
        # HEAD did not move on the failed fetch.
        assert result.revision_before == head_before
        assert result.revision_after == head_before

    @pytest.mark.medium
    def test_force_pull_no_remote_when_upstream_and_origin_head_missing(
        self, tmp_path: Path
    ) -> None:
        """No tracking branch and no ``origin/HEAD`` → ``no_remote``.

        Builds a clone where:

        * ``git fetch origin`` succeeds (the bare remote exists, just has
          no commits to fetch),
        * ``rev-parse @{upstream}`` fails (no upstream set — we never ran
          ``git push -u``),
        * ``rev-parse origin/HEAD`` fails (the empty bare remote has no
          ``HEAD`` symbolic ref to populate ``origin/HEAD``).
        """
        from markdown_vault_mcp.git import (
            PULL_OUTCOME_NO_REMOTE,
            GitWriteSettings,
            GitWriteStrategy,
        )

        # Empty bare remote — fetch will succeed but produce no refs.
        empty_remote = tmp_path / "empty.git"
        empty_remote.mkdir()
        _run_git(empty_remote, "init", "--bare", "--initial-branch=main")

        repo = tmp_path / "repo"
        repo.mkdir()
        _run_git(repo, "init", "--initial-branch=main")
        _run_git(repo, "config", "user.email", "x@example.com")
        _run_git(repo, "config", "user.name", "X")
        _run_git(repo, "remote", "add", "origin", str(empty_remote))
        (repo / "f.md").write_text("hi\n")
        _run_git(repo, "add", "f.md")
        _run_git(repo, "commit", "-m", "initial")
        # Note: no ``git push -u`` — upstream tracking is intentionally absent.

        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=True, enable_push=False), repo_path=repo
        )
        result = strategy.force_pull()

        assert result.applied is False
        assert result.outcome == PULL_OUTCOME_NO_REMOTE
        assert result.revisions_received == 0

    @pytest.mark.medium
    def test_force_pull_merged_when_divergent_on_different_files(
        self, git_repo_pair: GitRepoPair
    ) -> None:
        """Divergent commits touching different files → one merge revision.

        Edits to the same file on both sides are kept apart instead;
        ``tests/test_git_conflicted_pull.py`` has those.
        """
        from markdown_vault_mcp.git import (
            PULL_OUTCOME_MERGED,
            GitWriteSettings,
            GitWriteStrategy,
        )

        # Remote advances on file A.
        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_rebased",
            file_name="remote_only.md",
            body="remote\n",
        )

        # Local commits a different file B — divergent histories, no overlap.
        (git_repo_pair.local_path / "local_only.md").write_text("local\n")
        _run_git(git_repo_pair.local_path, "add", "local_only.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "local divergent")

        head_before = _run_git(git_repo_pair.local_path, "rev-parse", "HEAD").strip()
        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=True, enable_push=False),
            repo_path=git_repo_pair.local_path,
        )
        result = strategy.force_pull()

        assert result.applied is True
        assert result.outcome == PULL_OUTCOME_MERGED
        # HEAD has moved past the original local commit, which is its parent.
        assert result.revision_before == head_before
        assert result.revision_after != head_before
        assert _run_git(
            git_repo_pair.local_path, "rev-parse", "HEAD", "HEAD^1"
        ).split() == [result.revision_after, head_before]
        # Both files exist after the merge.
        assert (git_repo_pair.local_path / "remote_only.md").exists()
        assert (git_repo_pair.local_path / "local_only.md").exists()

    @pytest.mark.medium
    @pytest.mark.parametrize(
        ("remote_file", "local_edits", "outcome"),
        [
            ("remote_only.md", [("local_only.md", "local\n")], "merged"),
            (
                "README.md",
                [("README.md", "remote\n"), ("README.md", "local\n")],
                "conflicts_kept",
            ),
        ],
        ids=["merged", "conflicted"],
    )
    def test_force_pull_integrates_without_any_repo_or_global_identity(  # noqa: PLR0913, RUF100 -- one divergence per row, beside the fixtures
        self,
        git_repo_pair: GitRepoPair,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        remote_file: str,
        local_edits: list[tuple[str, str]],
        outcome: str,
    ) -> None:
        """A divergent pull must integrate in a checkout with no git identity at all.

        Regression for the production shape: the container has no
        ``~/.gitconfig`` and the served clone has no ``user.name`` /
        ``user.email``.  Per-write commits pass the identity with ``-c`` and
        succeed, but integrating a divergence also commits, and ``git
        rebase`` used to stop at the first replayed commit with ``Committer
        identity unknown`` — zero unmerged paths, so the conflict resolver
        had nothing to do, the ``force_pull`` reported a conflict-resolution
        failure, and every later push was non-fast-forward while ``write``
        kept returning success.

        Both outcomes of integrating are covered.  Edits to different
        files are joined by a merge revision.  In the other row the local
        line makes the remote's own change and then another on top: the two
        end states conflict, so the merge revision holds the remote's file
        and keeps the local one beside it.
        """
        from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy

        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_no_identity",
            file_name=remote_file,
            body="remote\n",
        )
        for name, body in local_edits:
            (git_repo_pair.local_path / name).write_text(body)
            _run_git(git_repo_pair.local_path, "add", name)
            _run_git(git_repo_pair.local_path, "commit", "-m", f"local {body!r}")

        # Strip every identity source git consults: repo config, global
        # config, system config, and the env overrides.
        _run_git(git_repo_pair.local_path, "config", "--unset", "user.name")
        _run_git(git_repo_pair.local_path, "config", "--unset", "user.email")
        # On a developer Mac git happily auto-detects "user@host"; the
        # container (hostname with no domain) does not.  Disable
        # auto-detection so the test means the same thing everywhere.  An
        # identity given explicitly via env or ``-c`` still counts.
        _run_git(git_repo_pair.local_path, "config", "user.useConfigOnly", "true")
        bare_home = tmp_path / "bare_home"
        bare_home.mkdir()
        monkeypatch.setenv("HOME", str(bare_home))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(bare_home / "xdg"))
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(bare_home / "no-such-gitconfig"))
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        for var in (
            "GIT_AUTHOR_NAME",
            "GIT_AUTHOR_EMAIL",
            "GIT_COMMITTER_NAME",
            "GIT_COMMITTER_EMAIL",
            "EMAIL",
        ):
            monkeypatch.delenv(var, raising=False)
        # Sanity: a bare commit in this clone would now fail for want of an identity.
        probe = subprocess.run(
            [
                "git",
                "-C",
                str(git_repo_pair.local_path),
                "commit",
                "--allow-empty",
                "-m",
                "probe",
            ],
            capture_output=True,
            text=True,
        )
        assert probe.returncode != 0
        assert "identity" in (probe.stderr + probe.stdout).lower()

        head_before = _run_git(git_repo_pair.local_path, "rev-parse", "HEAD").strip()
        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=True, enable_push=False),
            repo_path=git_repo_pair.local_path,
        )
        result = strategy.force_pull()

        assert result.outcome == outcome, result
        assert result.applied is True
        assert result.revision_after != head_before
        assert (git_repo_pair.local_path / remote_file).exists()
        name, body = local_edits[-1]
        kept = [git_repo_pair.local_path / kept for kept in result.conflict_files]
        (holder,) = kept or [git_repo_pair.local_path / name]
        assert holder.read_text().strip().endswith(body.strip())
        # The merge revision carries the strategy's configured identity, the
        # same one a per-write commit would have used.
        committer = _run_git(
            git_repo_pair.local_path, "log", "-1", "--format=%cn <%ce>"
        ).strip()
        assert committer == (
            f"{GitWriteStrategy.DEFAULT_COMMIT_NAME} <{GitWriteStrategy.DEFAULT_COMMIT_EMAIL}>"
        )

    @pytest.mark.medium
    def test_git_env_carries_the_commit_identity(self) -> None:
        """``git_env`` puts the identity in the env with or without a token."""
        from markdown_vault_mcp.git._run import cleanup_git_env, git_env

        assert git_env(None, "x-access-token") is None

        no_token = git_env(
            None, "x-access-token", identity=("Door", "door@example.com")
        )
        assert no_token is not None
        assert no_token["GIT_COMMITTER_NAME"] == "Door"
        assert no_token["GIT_COMMITTER_EMAIL"] == "door@example.com"
        assert no_token["GIT_AUTHOR_NAME"] == "Door"
        assert no_token["GIT_AUTHOR_EMAIL"] == "door@example.com"
        assert "GIT_ASKPASS" not in no_token
        assert "PATH" in no_token  # inherits the parent environment

        with_token = git_env(
            "secret", "x-access-token", identity=("Door", "door@example.com")
        )
        try:
            assert with_token is not None
            assert with_token["GIT_COMMITTER_EMAIL"] == "door@example.com"
            assert "GIT_ASKPASS" in with_token
        finally:
            cleanup_git_env(with_token)

    @pytest.mark.medium
    def test_cleanup_leaves_an_inherited_askpass_alone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cleanup unlinks only the askpass script ``git_env`` itself wrote.

        Without a token the env is a copy of the parent environment, so a
        ``GIT_ASKPASS`` the operator set there (a VS Code terminal sets one for
        every child) is not this module's to delete.
        """
        from pathlib import Path as RuntimePath

        from markdown_vault_mcp.git._run import cleanup_git_env, git_env

        operator_askpass = tmp_path / "operator_askpass.sh"
        operator_askpass.write_text("#!/bin/sh\n")
        monkeypatch.setenv("GIT_ASKPASS", str(operator_askpass))

        inherited = git_env(
            None, "x-access-token", identity=("Door", "door@example.com")
        )
        assert inherited is not None
        assert inherited["GIT_ASKPASS"] == str(operator_askpass)
        cleanup_git_env(inherited)
        assert operator_askpass.exists()

        own = git_env("secret", "x-access-token", identity=("Door", "door@example.com"))
        assert own is not None
        own_script = RuntimePath(own["GIT_ASKPASS"])
        assert own_script != operator_askpass
        assert own_script.exists()
        cleanup_git_env(own)
        assert not own_script.exists()
        assert operator_askpass.exists()

    @pytest.mark.medium
    def test_force_pull_conflict_commit_failure_surfaces_resolution_failed(
        self,
        git_repo_pair: GitRepoPair,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A merge revision that cannot be recorded fails the pull, nothing moved (#462)."""
        from markdown_vault_mcp.git import (
            PULL_OUTCOME_NOT_COMBINED,
            GitWriteSettings,
            GitWriteStrategy,
        )

        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_commit_fail",
            file_name="README.md",
            body="# remote\n",
        )
        (git_repo_pair.local_path / "README.md").write_text("# local\n")
        _run_git(git_repo_pair.local_path, "add", "README.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "local edit")

        strategy = GitWriteStrategy(
            GitWriteSettings(enable_pull=True, enable_push=False),
            repo_path=git_repo_pair.local_path,
        )

        real_run = subprocess.run

        def _patched_run(args: list[str], **kwargs: object) -> object:
            if isinstance(args, list) and "commit-tree" in args:
                raise subprocess.CalledProcessError(
                    128, args, "", "fatal: the store refused the revision"
                )
            return real_run(args, **kwargs)  # type: ignore[call-overload]

        monkeypatch.setattr(subprocess, "run", _patched_run)

        head_before = _run_git(git_repo_pair.local_path, "rev-parse", "HEAD").strip()
        result = strategy.force_pull()
        monkeypatch.undo()
        head_after = _run_git(git_repo_pair.local_path, "rev-parse", "HEAD").strip()

        assert result.applied is False
        assert result.outcome == PULL_OUTCOME_NOT_COMBINED
        assert why_not_integrated(caplog) == "fatal: the store refused the revision"
        assert (
            result.revision_before == result.revision_after == head_before == head_after
        )
        assert result.conflict_files == ()
        assert (git_repo_pair.local_path / "README.md").read_text() == "# local\n"
        assert not list(git_repo_pair.local_path.glob("*.conflict-mcp-*"))
        assert _run_git(git_repo_pair.local_path, "status", "--porcelain") == ""
