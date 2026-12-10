"""End-to-end tests for the ``sync_now`` MCP tool (added in #444).

The tool composes :meth:`GitWriteStrategy.force_pull` and
:meth:`GitWriteStrategy.force_push` behind a single MCP call.  These
tests drive the tool through the in-memory :class:`fastmcp.Client` so we
verify both the registered shape and the wire-level response.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from markdown_vault_mcp import domain
from tests.fixtures.git import _run_git
from tests.server_factory import make_server


async def _wait_for_boot_reconcile(vault: Any, timeout_s: float = 10.0) -> None:
    """Wait until the boot reindex has recorded the HEAD it covered (#1532)."""
    import asyncio

    deadline = asyncio.get_running_loop().time() + timeout_s
    while vault._head_reconciler.indexed_head is None:
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("boot reindex never recorded its HEAD")
        await asyncio.sleep(0.02)


if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_mcp.git import PushResult
    from tests.fixtures.git import GitRepoPair


_CLEAR_VARS = (
    "MARKDOWN_VAULT_MCP_INDEX_PATH",
    "MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH",
    "MARKDOWN_VAULT_MCP_STATE_PATH",
    "MARKDOWN_VAULT_MCP_INDEXED_FIELDS",
    "MARKDOWN_VAULT_MCP_REQUIRED_FIELDS",
    "MARKDOWN_VAULT_MCP_INDEX_EXCLUDE",
    "MARKDOWN_VAULT_MCP_EXCLUDE",
    "MARKDOWN_VAULT_MCP_GIT_TOKEN",
    "MARKDOWN_VAULT_MCP_GIT_REPO_URL",
    "MARKDOWN_VAULT_MCP_TEMPLATES_FOLDER",
    "MARKDOWN_VAULT_MCP_SERVER_NAME",
    "MARKDOWN_VAULT_MCP_INSTRUCTIONS",
    "MARKDOWN_VAULT_MCP_INSTRUCTIONS_EXTRA",
    "MARKDOWN_VAULT_MCP_BEARER_TOKEN",
    "MARKDOWN_VAULT_MCP_AUTH_MODE",
    "MARKDOWN_VAULT_MCP_BASE_URL",
    "MARKDOWN_VAULT_MCP_OIDC_CONFIG_URL",
    "MARKDOWN_VAULT_MCP_OIDC_CLIENT_ID",
    "MARKDOWN_VAULT_MCP_OIDC_CLIENT_SECRET",
    "MARKDOWN_VAULT_MCP_OIDC_JWT_SIGNING_KEY",
    "MARKDOWN_VAULT_MCP_OIDC_AUDIENCE",
    "MARKDOWN_VAULT_MCP_OIDC_REQUIRED_SCOPES",
)


@pytest.fixture
def _git_managed_env(
    git_repo_pair: GitRepoPair, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Wire ``make_server`` to the bare-remote + local-clone fixture in managed mode.

    Sets ``READ_ONLY=false`` (write tools must be visible) and disables
    the periodic pull loop (the test drives sync explicitly via the
    tool).  Returns the local clone path so tests can stage commits
    against the working tree.
    """
    for var in _CLEAR_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(git_repo_pair.local_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
    monkeypatch.setenv(
        "MARKDOWN_VAULT_MCP_GIT_REPO_URL", str(git_repo_pair.remote_path)
    )
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_GIT_PULL_INTERVAL_S", "0")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_GIT_PUSH_DELAY_S", "0")
    return git_repo_pair.local_path


def _seed_remote_commit(
    pair: GitRepoPair, *, clone_name: str, file_name: str, body: str
) -> None:
    """Push one new commit to the bare remote from a sibling clone.

    Mirrors the helper in ``test_git_force_methods.py`` so this module is
    self-contained — both modules use the same bare-remote fixture but
    test different layers (strategy unit tests vs. MCP tool integration).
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


def _parse_tool_data(result: Any) -> Any:
    """Extract the tool's structured payload from a ``CallToolResult``.

    FastMCP v2 returns dicts directly via ``result.data``; this helper
    falls back to parsing the raw text content when the typed accessor
    cannot resolve the shape.
    """
    data = result.data
    if isinstance(data, dict):
        return data
    raw = result.content[0].text if result.content else "{}"
    return json.loads(raw)


class TestGitSync:
    """:tool:`sync_now` integration tests through the in-memory MCP client."""

    async def test_clean_both_direction_pulls_and_pushes(
        self, git_repo_pair: GitRepoPair, _git_managed_env: Path
    ) -> None:
        """direction='both' on a clean clone runs both legs and reports applied=True."""
        # Stage one local commit so the push leg has something to send.
        (git_repo_pair.local_path / "local.md").write_text("local\n")
        _run_git(git_repo_pair.local_path, "add", "local.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "local commit")

        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("sync_now", {"direction": "both"})

        payload = _parse_tool_data(result)

        assert payload["direction"] == "both"
        assert len(payload["revision"]) == 40
        assert "head_sha" not in payload
        assert "branch" not in payload
        assert payload["pull"] is not None
        assert payload["pull"]["applied"] is True
        assert payload["push"] is not None
        assert payload["push"]["applied"] is True
        assert payload["push"]["revisions_published"] == 1
        # dry_run key is only present when the caller passed dry_run=True.
        assert "dry_run" not in payload

    async def test_revision_is_the_one_history_lists_first(
        self, git_repo_pair: GitRepoPair, _git_managed_env: Path
    ) -> None:
        """``revision`` names the vault's state after the call, as history does."""
        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_revision",
            file_name="seeded.md",
            body="seeded\n",
        )

        server = make_server()
        async with Client(server) as client:
            synced = _parse_tool_data(
                await client.call_tool("sync_now", {"direction": "pull"})
            )
            history = _parse_tool_data(
                await client.call_tool("get_history", {"limit": 1})
            )

        assert synced["pull"]["outcome"] == "advanced"
        assert synced["revision"] == synced["pull"]["revision_after"]
        assert synced["revision"] == history["revisions"][0]["revision"]
        assert set(synced) == {"direction", "revision", "pull", "push"}

    async def test_pull_only_direction_skips_push(
        self, git_repo_pair: GitRepoPair, _git_managed_env: Path
    ) -> None:
        """direction='pull' fast-forwards the local clone and leaves push untouched."""
        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_pull_only",
            file_name="seeded.md",
            body="seeded\n",
        )

        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("sync_now", {"direction": "pull"})

        payload = _parse_tool_data(result)

        assert payload["direction"] == "pull"
        assert payload["pull"] is not None
        assert payload["pull"]["applied"] is True
        assert payload["pull"]["outcome"] == "advanced"
        assert payload["pull"]["revisions_received"] == 1
        assert payload["push"] is None  # push leg not invoked

    async def test_dry_run_pull_does_not_modify_head(
        self, git_repo_pair: GitRepoPair, _git_managed_env: Path
    ) -> None:
        """dry_run=True predicts the would-be pull without moving HEAD."""
        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_dry",
            file_name="dryseed.md",
            body="dry\n",
        )

        head_before = _run_git(git_repo_pair.local_path, "rev-parse", "HEAD").strip()

        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "sync_now", {"direction": "pull", "dry_run": True}
            )

        head_after = _run_git(git_repo_pair.local_path, "rev-parse", "HEAD").strip()
        payload = _parse_tool_data(result)

        assert head_before == head_after  # HEAD did not move
        assert payload["dry_run"] is True
        assert payload["pull"] is not None
        # In dry-run mode the response carries the projection, not actual.
        assert payload["pull"]["applied"] is False
        assert payload["pull"]["outcome"] == "would_advance"
        assert payload["pull"]["would_change"] is True
        assert payload["pull"]["revisions_received"] == 1
        assert not (git_repo_pair.local_path / "dryseed.md").exists()

    async def test_dry_run_pull_already_up_to_date_would_change_false(
        self, _git_managed_env: Path
    ) -> None:
        """Refs #467: dry-run pull on an up-to-date clone reports would_change=False."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "sync_now", {"direction": "pull", "dry_run": True}
            )

        payload = _parse_tool_data(result)

        assert payload["dry_run"] is True
        assert payload["pull"] is not None
        # force_pull early-returns applied=True for an already-up-to-date
        # clone regardless of dry_run; would_change must be False because
        # the revision stays (no revisions to apply).
        assert payload["pull"]["applied"] is True
        assert payload["pull"]["outcome"] == "up_to_date"
        assert payload["pull"]["would_change"] is False
        assert payload["pull"]["revisions_received"] == 0
        assert payload["pull"]["revision_before"] == payload["pull"]["revision_after"]

    async def test_dry_run_both_reports_push_not_previewable(
        self, git_repo_pair: GitRepoPair, _git_managed_env: Path
    ) -> None:
        """direction='both' + dry_run=True reports push.outcome='not_previewable'.

        Regression for the local-circus finding: in dry-run mode the pull
        leg returns ``applied=False`` (HEAD didn't move) which used to fire
        the "skip push when pull failed" short-circuit and return
        ``push: null``.  That made a healthy dry-run preview indistinguishable
        from a real-pull-failed-push-skipped result.  The fix excludes
        dry-run from the short-circuit so the push leg's
        ``not_previewable`` outcome is preserved in the response.
        """
        # Seed one remote commit so the dry-run pull projection produces
        # ``applied=False`` for a non-trivial reason (HEAD would move on a
        # real pull, but doesn't move in dry-run mode).  Without a seeded
        # commit ``force_pull`` short-circuits with "already up to date"
        # and ``applied=True``, which doesn't exercise the regression path.
        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_dry_both",
            file_name="dry_both_seed.md",
            body="dry-both\n",
        )

        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "sync_now", {"direction": "both", "dry_run": True}
            )

        payload = _parse_tool_data(result)

        assert payload["dry_run"] is True
        assert payload["pull"] is not None
        # Pull leg ran; ``applied`` is False because dry-run never moves HEAD
        # (even though ``would_change=True``).
        assert payload["pull"]["applied"] is False
        assert payload["pull"]["would_change"] is True
        # Push leg MUST surface even though the pull leg "failed" by the
        # applied=False signal — dry-run is special-cased.
        assert payload["push"] is not None, payload
        assert payload["push"]["applied"] is False
        assert payload["push"]["outcome"] == "not_previewable", payload["push"]

    async def test_dry_run_pull_on_a_diverged_clone_reports_diverged(
        self, git_repo_pair: GitRepoPair, _git_managed_env: Path
    ) -> None:
        """#1292: the preview names the divergence the real pull would meet.

        It previously answered a fast-forward for a clone the real
        pull could not fast-forward, so the reporter's stranded writes read
        as a healthy clone on first inspection.
        """
        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_dry_diverged",
            file_name="shared.md",
            body="from remote\n",
        )
        (git_repo_pair.local_path / "shared.md").write_text("from local\n")
        _run_git(git_repo_pair.local_path, "add", "shared.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "local edit")

        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "sync_now", {"direction": "pull", "dry_run": True}
            )

        payload = _parse_tool_data(result)

        assert payload["pull"]["outcome"] == "would_merge"
        # The pull would still do work — it is the *kind* of work that the
        # outcome names.
        assert payload["pull"]["would_change"] is True

    async def test_dry_run_pull_with_only_unpushed_commits_would_change_false(
        self, git_repo_pair: GitRepoPair, _git_managed_env: Path
    ) -> None:
        """A clone that is only ahead has nothing to pull (#1292)."""
        (git_repo_pair.local_path / "unpushed.md").write_text("local\n")
        _run_git(git_repo_pair.local_path, "add", "unpushed.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "unpushed local commit")

        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "sync_now", {"direction": "pull", "dry_run": True}
            )

        payload = _parse_tool_data(result)

        assert payload["pull"]["would_change"] is False
        assert payload["pull"]["revisions_received"] == 0
        assert payload["pull"]["revision_before"] == payload["pull"]["revision_after"]

    async def test_pull_with_only_unpushed_commits_does_not_reindex(
        self,
        git_repo_pair: GitRepoPair,
        _git_managed_env: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A pull that moves nothing must not trigger a reindex (#1292).

        Naming the remote tip as the revision after on a clone that is only ahead
        made every such pull pause writes and rebuild the index for no new
        content.  The reconcile after the pull (#1532) compares HEAD with the
        head the boot reindex recorded, so it must find nothing to do.
        """
        (git_repo_pair.local_path / "unpushed.md").write_text("local\n")
        _run_git(git_repo_pair.local_path, "add", "unpushed.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "unpushed local commit")

        server = make_server()
        async with Client(server) as client:
            vault = domain.get_vault_singleton()
            await _wait_for_boot_reconcile(vault)
            calls: list[str] = []
            monkeypatch.setattr(vault.index, "reindex", lambda: calls.append("x"))

            result = await client.call_tool("sync_now", {"direction": "pull"})

        payload = _parse_tool_data(result)

        assert payload["pull"]["applied"] is True
        assert payload["pull"]["revision_before"] == payload["pull"]["revision_after"]
        assert calls == []

    async def test_pull_conflict_returns_conflict_files(
        self, git_repo_pair: GitRepoPair, _git_managed_env: Path
    ) -> None:
        """Real two-clone conflict surfaces Syncthing-style sibling paths.

        Edits ``README.md`` differently on the local clone and on a sibling
        clone (which pushes first), then drives ``sync_now`` and asserts
        the tool reports the #232 conflict-resolution outcome:

        * ``applied=True``  — HEAD did move (to a merge of both histories)
        * ``outcome="conflicts_kept"`` — divergent history required a
          merge, and the local MCP version
          was preserved as a ``.conflict-mcp-<timestamp>.md`` sibling
          rather than discarded.
        * ``conflict_files`` — non-empty, contains the README-derived sibling
          path the conflict policy named.
        """
        # --- Remote side: seed one commit via a sibling clone. ---
        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_conflict_remote",
            file_name="README.md",
            body="# remote-edited\n",
        )

        # --- Local side: edit the same file differently and commit. ---
        (git_repo_pair.local_path / "README.md").write_text("# local-edited\n")
        _run_git(git_repo_pair.local_path, "add", "README.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "local edit")

        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("sync_now", {"direction": "pull"})

        payload = _parse_tool_data(result)

        assert payload["pull"] is not None, payload
        # Per #232 Syncthing-style resolution: the remote's version stands,
        # and the local version is saved as a sibling — so the pull
        # IS applied, just not as a fast-forward.
        assert payload["pull"]["applied"] is True, payload["pull"]
        assert payload["pull"]["outcome"] == "conflicts_kept", payload["pull"]

        conflict_files = payload["pull"].get("conflict_files", [])
        # Sibling format is ``<stem>.conflict-mcp-<timestamp><ext>`` per
        # ``conflict.resolve_conflicts`` — match either the original name or the
        # Syncthing-style ``.conflict-mcp-`` marker.
        assert any("README" in f or "conflict-mcp-" in f for f in conflict_files), (
            conflict_files
        )
        # Sibling file actually exists on disk (rebase landed, files written).
        for rel in conflict_files:
            assert (git_repo_pair.local_path / rel).exists(), rel

    async def test_pull_reindex_failure_surfaces_on_payload(
        self,
        git_repo_pair: GitRepoPair,
        _git_managed_env: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Failed reindex after a successful pull surfaces ``reindex_failed=True``.

        Regression for ``fb524e8``: when ``IndexFacet.reindex()`` raises
        after the pull leg has already moved HEAD, the tool must not fail —
        the side-effect on disk is real and the agent needs to see it.
        Instead, the bookkeeping failure is surfaced on the pull payload as
        ``reindex_failed=True`` + ``reindex_hint`` so the caller knows the
        FTS index is stale and can recover via the standalone ``reindex``
        tool.

        The reindex callable is monkey-patched on the singleton Vault
        AFTER the lifespan has constructed it (the singleton accessor is
        the only seam that exposes the live instance to tests; FastMCP's
        ``Depends(get_vault)`` resolves through the lifespan context).
        """
        # Seed a remote commit so ``force_pull`` actually moves HEAD —
        # without it the pull short-circuits as "already up to date" and
        # the post-pull reindex branch never fires.
        _seed_remote_commit(
            git_repo_pair,
            clone_name="clone_reindex_fail",
            file_name="reindex_seed.md",
            body="seed\n",
        )

        server = make_server()
        async with Client(server) as client:
            # Lifespan has set the singleton; monkey-patch reindex BEFORE
            # the tool call so the post-pull bookkeeping path raises.
            vault = domain.get_vault_singleton()

            def _failing_reindex() -> None:
                raise RuntimeError("simulated reindex failure")

            monkeypatch.setattr(vault.index, "reindex", _failing_reindex)

            result = await client.call_tool("sync_now", {"direction": "pull"})

        payload = _parse_tool_data(result)

        # Pull side-effect is real — HEAD moved, files on disk.
        assert payload["pull"] is not None, payload
        assert payload["pull"]["applied"] is True, payload["pull"]
        assert payload["pull"]["revisions_received"] == 1, payload["pull"]
        # And the bookkeeping failure surfaces on the same payload.
        assert payload["pull"]["reindex_failed"] is True, payload["pull"]
        assert "reindex_hint" in payload["pull"], payload["pull"]
        assert "stale" in payload["pull"]["reindex_hint"].lower()
        # The seeded file landed on disk despite the reindex blow-up.
        assert (git_repo_pair.local_path / "reindex_seed.md").exists()

    async def test_both_direction_skips_push_when_pull_fails(
        self,
        git_repo_pair: GitRepoPair,
        _git_managed_env: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """direction='both' with a real (non-dry-run) pull failure short-circuits push.

        Monkey-patches ``force_pull`` after lifespan startup to return a
        ``PullResult`` with ``applied=False`` (the strategy's managed-mode
        startup probe rejects mismatched remote URLs, so we cannot break
        ``origin`` ahead of time).  The tool must then:

        * skip the push leg entirely (``payload["push"] is None``) — pushing
          on top of an unreconciled clone would risk overwriting upstream;
        * still refresh ``revision`` on the response so the caller sees the
          post-sync state.

        This exercises the ``direction == 'both' and not pull_result.applied
        and not dry_run`` short-circuit in the ``sync_now`` tool
        (``markdown_vault_mcp._tools.git``).
        """
        from markdown_vault_mcp.git import PullResult

        # Stage a local commit so push has *something* it could send if the
        # short-circuit didn't fire — makes the assertion meaningful.
        (git_repo_pair.local_path / "would_push.md").write_text("x\n")
        _run_git(git_repo_pair.local_path, "add", "would_push.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "would push")

        server = make_server()
        async with Client(server) as client:
            vault = domain.get_vault_singleton()
            strategy = vault._git_strategy

            push_called = {"count": 0}

            def _failing_pull(*_args: object, **_kwargs: object) -> PullResult:
                head = strategy.current_revision(strategy.resolve_force_repo())
                return PullResult(
                    applied=False,
                    revisions_received=0,
                    revision_before=head,
                    revision_after=head,
                    outcome="remote_unreachable",
                )

            def _spy_push(*_args: object, **_kwargs: object) -> object:
                push_called["count"] += 1
                raise AssertionError("push leg must be short-circuited")

            monkeypatch.setattr(strategy, "force_pull", _failing_pull)
            monkeypatch.setattr(strategy, "force_push", _spy_push)

            result = await client.call_tool("sync_now", {"direction": "both"})

        payload = _parse_tool_data(result)

        # Pull leg ran and failed.
        assert payload["pull"] is not None, payload
        assert payload["pull"]["applied"] is False, payload["pull"]
        assert payload["pull"]["outcome"] == "remote_unreachable", payload["pull"]
        # Push leg short-circuited — never reached the strategy.force_push call.
        assert payload["push"] is None, payload
        assert push_called["count"] == 0
        # revision refreshed at the short-circuit, not at the function tail.
        assert len(payload["revision"]) == 40


#: What the remote's hook prints when it turns a push away.
_HOOK_WORDS = "policy-7f3a says no"


class TestGitSyncOnAnEmptyRemote:
    """:tool:`sync_now` on a vault cloned from a remote with no revision (#2771)."""

    @pytest.fixture
    def git_repo_pair(self, empty_repo_pair: GitRepoPair) -> GitRepoPair:
        """Hand ``_git_managed_env`` the pair that holds no revision."""
        return empty_repo_pair

    async def test_it_answers_with_outcomes_before_and_after_the_first_write(
        self, git_repo_pair: GitRepoPair, _git_managed_env: Path
    ) -> None:
        """Nothing to bring in or publish, then the first write is published."""
        async with Client(make_server()) as client:
            previewed = _parse_tool_data(
                await client.call_tool("sync_now", {"dry_run": True})
            )
            before = _parse_tool_data(await client.call_tool("sync_now", {}))
            await client.call_tool("write", {"path": "note.md", "content": "first\n"})
            after = _parse_tool_data(await client.call_tool("sync_now", {}))
            history = _parse_tool_data(await client.call_tool("get_history", {}))

        assert previewed["revision"] == before["revision"] == ""
        assert previewed["pull"]["outcome"] == before["pull"]["outcome"] == "up_to_date"
        assert previewed["push"]["outcome"] == "not_previewable"
        assert before["push"]["outcome"] == "nothing_to_publish"
        assert (before["pull"]["applied"], before["push"]["applied"]) == (True, True)
        assert after["pull"]["outcome"] == "up_to_date"
        assert after["push"]["outcome"] in {"published", "nothing_to_publish"}
        published = _run_git(git_repo_pair.remote_path, "rev-parse", "main").strip()
        assert after["revision"] == published == history["revisions"][0]["revision"]

    async def test_it_brings_in_the_first_revision_and_indexes_it(
        self, git_repo_pair: GitRepoPair, _git_managed_env: Path
    ) -> None:
        """A revision published elsewhere arrives, and its note can be read."""
        async with Client(make_server()) as client:
            other = git_repo_pair.remote_path.parent / "other"
            _run_git(
                other.parent, "clone", "-q", str(git_repo_pair.remote_path), "other"
            )
            _run_git(other, "config", "user.email", "other@example.com")
            _run_git(other, "config", "user.name", "Other")
            (other / "remote.md").write_text("# Remote\n\nfrom the other copy\n")
            _run_git(other, "add", "remote.md")
            _run_git(other, "commit", "-qm", "remote")
            _run_git(other, "push", "-q")

            payload = _parse_tool_data(
                await client.call_tool("sync_now", {"direction": "pull"})
            )
            note = _parse_tool_data(
                await client.call_tool("read", {"path": "remote.md"})
            )

        assert payload["pull"]["outcome"] == "advanced"
        assert payload["pull"]["revision_before"] == ""
        assert payload["revision"] == payload["pull"]["revision_after"] != ""
        assert "from the other copy" in note["content"]


class TestAPushHintIsTheServersOwn:
    """What the remote said about a push reaches the log, never the caller (#2502)."""

    async def test_a_hook_that_rejects_is_quoted_in_the_log_only(
        self,
        git_repo_pair: GitRepoPair,
        _git_managed_env: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        hook = git_repo_pair.remote_path / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\necho '{_HOOK_WORDS}' >&2\nexit 1\n")
        hook.chmod(0o755)
        (git_repo_pair.local_path / "local.md").write_text("# local\n")
        _run_git(git_repo_pair.local_path, "add", "local.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "local")

        server = make_server()
        async with Client(server) as client:
            store = domain.get_vault_singleton()._git_strategy
            pushed: list[PushResult] = []
            force_push = store.force_push

            def recording(*, dry_run: bool = False) -> PushResult:
                pushed.append(force_push(dry_run=dry_run))
                return pushed[-1]

            store.force_push = recording  # type: ignore[method-assign]
            with caplog.at_level(logging.ERROR, logger="markdown_vault_mcp.git"):
                result = await client.call_tool("sync_now", {"direction": "push"})

        logged = [r.getMessage() for r in caplog.records]
        failed = next(m for m in logged if m.startswith("git_push_failed "))
        unsynced = next(m for m in logged if m.startswith("git_remote_unsynced "))
        assert f"error=remote: {_HOOK_WORDS} To " in failed
        assert (
            f"reason=push_failed {_UNSYNCED} cause=remote: {_HOOK_WORDS} " in unsynced
        )

        payload = _parse_tool_data(result)
        assert payload["push"] == {
            "applied": False,
            "outcome": "failed",
            "revisions_published": 0,
            "remote_revision_before": payload["push"]["remote_revision_before"],
            "remote_revision_after": payload["push"]["remote_revision_before"],
            "hint": (
                "The remote did not accept the push, so this vault's new "
                "revisions are recorded here only. The request was fine: call "
                "sync_now again later, and tell the user if it keeps failing."
            ),
        }
        said = [
            json.dumps(payload),
            json.dumps(result.structured_content),
            *(getattr(block, "text", "") for block in result.content),
            json.dumps(asdict(pushed[0])),
        ]
        for words in (_HOOK_WORDS, "pre-receive", str(git_repo_pair.remote_path)):
            assert [text for text in said if words in text] == []

    async def test_a_rejected_push_keeps_the_operators_cause(
        self,
        git_repo_pair: GitRepoPair,
        _git_managed_env: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _seed_remote_commit(
            git_repo_pair, clone_name="ahead", file_name="theirs.md", body="t\n"
        )
        (git_repo_pair.local_path / "local.md").write_text("# local\n")
        _run_git(git_repo_pair.local_path, "add", "local.md")
        _run_git(git_repo_pair.local_path, "commit", "-m", "local")

        server = make_server()
        async with Client(server) as client:
            with caplog.at_level(logging.ERROR, logger="markdown_vault_mcp.git"):
                result = await client.call_tool("sync_now", {"direction": "push"})

        assert [
            r.getMessage()
            for r in caplog.records
            if r.msg.startswith("git_remote_unsynced")
        ] == [
            f"git_remote_unsynced kind=push reason=non_fast_forward {_UNSYNCED} "
            "cause=The remote has commits this clone has not received, so it "
            "rejected the push. The periodic pull merges them in and then "
            "retries a push that a write left pending, and so does a webhook "
            "delivery; with neither, they arrive when a client calls the "
            "sync_now tool, and with pulling disabled only by a merge made "
            "in this clone by hand."
        ]
        push = _parse_tool_data(result)["push"]
        assert (push["applied"], push["outcome"]) == (False, "remote_has_newer")
        assert push["hint"] == (
            "The remote holds revisions this vault has not received, so "
            "nothing was published. Call sync_now with direction 'both' to "
            "bring them in and then publish."
        )


#: The fixed middle of the sync-health transition line.
_UNSYNCED = "detail=writes_not_reaching_remote"


class TestGitSyncVisibility:
    """Verify the ``sync_now`` tool is hidden when the deployment isn't managed.

    Composition contract: the tool is tagged ``{"write", "git-managed"}``.
    ``make_server`` disables ``"write"`` on a read-only vault and withdraws
    the ``"git-managed"`` tools where a caller is not how the vault
    synchronises (``tests/test_sync_tool_offered.py`` has every case).  The
    tool surfaces only when neither applies.
    """

    async def test_visible_in_managed_mode(self, _git_managed_env: Path) -> None:
        """sync_now IS listed in managed git + read-write mode."""
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
        names = [t.name for t in tools]
        assert "sync_now" in names
        assert "git_sync" not in names

    async def test_the_old_name_fails_as_an_unknown_tool(
        self, _git_managed_env: Path
    ) -> None:
        """``git_sync`` is gone: calling it ends as calling any unknown name does."""
        server = make_server()
        messages = {}
        async with Client(server) as client:
            for name in ("git_sync", "never_a_tool"):
                with pytest.raises(ToolError) as excinfo:
                    await client.call_tool(name, {"direction": "pull"})
                messages[name] = str(excinfo.value)
        assert messages["git_sync"] == "Unknown tool: 'git_sync'"
        assert messages["never_a_tool"] == "Unknown tool: 'never_a_tool'"

    async def test_hidden_when_no_git_repo_url(
        self, vault_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """sync_now is NOT listed when no GIT_REPO_URL is wired (unmanaged mode)."""
        for var in _CLEAR_VARS:
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
        # No GIT_REPO_URL → to_vault_instances() falls into the unmanaged
        # commit-only branch, which builds a strategy with managed=False.

        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
        names = [t.name for t in tools]
        assert "sync_now" not in names

    async def test_hidden_in_read_only_mode(
        self, git_repo_pair: GitRepoPair, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """sync_now is NOT listed in managed mode when READ_ONLY=true.

        The ``"write"`` tag alone already hides the tool; this confirms
        the two disable passes compose without one masking the other.
        """
        for var in _CLEAR_VARS:
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_SOURCE_DIR", str(git_repo_pair.local_path)
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GIT_REPO_URL", str(git_repo_pair.remote_path)
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GIT_PULL_INTERVAL_S", "0")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GIT_PUSH_DELAY_S", "0")

        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
        names = [t.name for t in tools]
        assert "sync_now" not in names
