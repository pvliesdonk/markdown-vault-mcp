"""The ``sync_now`` tool: which legs run, and what a caller is told of each.

What a pull or a push does is the store's policy, and is tested in
``test_git_exchange_port.py``.  Here the tool runs over a store on the
in-memory exchange engine, and in the last class on a whole server with real
repositories.  Where the tool is offered is in ``test_sync_tool_offered.py``.
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from subprocess import CalledProcessError
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import create_autospec

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from markdown_vault_core.git import PullResult, PushResult, Syncer
from markdown_vault_core.git._engine import EngineCommandError
from markdown_vault_core.vault import Vault
from markdown_vault_mcp._tools.git import (
    _format_pull_dict,
    _format_push_dict,
    register,
)
from tests.conftest import wait_for_mcp_writer_drain
from tests.fixtures.exchange import FakeExchange, exchanging_store
from tests.fixtures.git import _git_commit, _run_git, _seed_remote_commit
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from tests.fixtures.git import GitRepoPair

_PREFIX = "MARKDOWN_VAULT_MCP_"
#: Logs one line for each reindex that follows a pull.
_RECONCILER = "markdown_vault_core.indexing.head_reconciler"

#: Two copies that both recorded something after ``a``: ``x`` here, and ``b``
#: and ``c`` in the other copy.
_APART: dict[str, tuple[str, ...]] = {"a": (), "b": ("a",), "c": ("b",), "x": ("a",)}


# ---------------------------------------------------------------------------
# One leg's result, as the payload shows it
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestALegsPayload:
    """Each result field is under its own name; optional ones only when they apply."""

    _PULLED = PullResult(
        applied=True,
        revisions_received=2,
        revision_before="old",
        revision_after="new",
        outcome="advanced",
    )

    def test_a_pull_has_the_fields_every_pull_has(self) -> None:
        assert _format_pull_dict(self._PULLED, dry_run=False) == {
            "applied": True,
            "outcome": "advanced",
            "revisions_received": 2,
            "revision_before": "old",
            "revision_after": "new",
        }

    def test_a_pull_that_kept_local_versions_lists_them(self) -> None:
        kept = PullResult(
            applied=True,
            revisions_received=1,
            revision_before="old",
            revision_after="new",
            outcome="conflicts_kept",
            conflict_files=["note.conflict-mcp-1.md"],
        )

        payload = _format_pull_dict(kept, dry_run=False)

        assert payload["conflict_files"] == ["note.conflict-mcp-1.md"]

    @pytest.mark.parametrize(("after", "moves"), [("new", True), ("old", False)])
    def test_a_previewed_pull_says_whether_a_real_one_would_move(
        self, after: str, moves: bool
    ) -> None:
        """Only another revision counts, not ``applied`` (#467, #1292)."""
        previewed = PullResult(
            applied=not moves,
            revisions_received=0,
            revision_before="old",
            revision_after=after,
            outcome="would_merge" if moves else "up_to_date",
        )

        assert _format_pull_dict(previewed, dry_run=True)["would_change"] is moves

    @pytest.mark.parametrize("hint", [None, "Ask again later."])
    def test_a_push_has_a_hint_only_when_the_store_gave_one(
        self, hint: str | None
    ) -> None:
        result = PushResult(
            applied=hint is None,
            revisions_published=3,
            remote_revision_before="old",
            remote_revision_after="new",
            outcome="published",
            hint=hint,
        )

        assert _format_push_dict(result) == {
            "applied": hint is None,
            "outcome": "published",
            "revisions_published": 3,
            "remote_revision_before": "old",
            "remote_revision_after": "new",
        } | ({} if hint is None else {"hint": hint})


# ---------------------------------------------------------------------------
# The tool, over a store with no git behind it
# ---------------------------------------------------------------------------


def _vault_on(store: Any, *, managed: bool = True) -> Any:
    """Return a stub vault that synchronises through *store*.

    A store built as managed sets up its clone on disk, so the vault says so
    in its place.
    """

    def current_revision(*, strict: bool = False) -> str | None:
        try:
            return store.current_revision(store.resolve_force_repo()) or None
        except CalledProcessError:
            if strict:
                raise
            return None

    vault = create_autospec(Vault, instance=True, is_managed=managed)
    vault.current_revision.side_effect = current_revision
    vault.force_pull.side_effect = store.force_pull
    vault.force_push.side_effect = store.force_push
    vault.reconcile_index_with_revision.return_value = "reindexed"
    return vault


async def _sync(vault: Any, **arguments: Any) -> Any:
    """Call the tool on *vault* as a client does, and return the whole result."""

    @asynccontextmanager
    async def lifespan(_server: FastMCP) -> AsyncIterator[dict[str, Any]]:
        yield {"service": SimpleNamespace(vault=vault)}

    server = FastMCP("sync", lifespan=lifespan)
    register(server)
    async with Client(server) as client:
        return await client.call_tool("sync_now", arguments)


#: What pulling ``c`` into ``x`` answers.
_MERGED = {
    "applied": True,
    "outcome": "merged",
    "revisions_received": 2,
    "revision_before": "x",
    "revision_after": "x+c",
}


# Medium: the tool runs each leg in a worker thread, for which it has no seam.
@pytest.mark.medium
class TestTheTool:
    """Which legs a call runs, and what it answers."""

    @pytest.mark.parametrize("arguments", [{}, {"direction": "both"}])
    async def test_both_legs_run_pull_first(self, arguments: dict[str, str]) -> None:
        engine = FakeExchange(_APART, here="x", there="c")
        vault = _vault_on(exchanging_store(engine))

        result = await _sync(vault, **arguments)

        assert result.data == {
            "direction": "both",
            "revision": "x+c",
            "pull": _MERGED,
            "push": {
                "applied": True,
                "outcome": "published",
                "revisions_published": 2,
                "remote_revision_before": "c",
                "remote_revision_after": "x+c",
            },
        }
        assert engine.there == "x+c"

    async def test_a_pull_publishes_nothing(self) -> None:
        engine = FakeExchange(_APART, here="x", there="c")
        vault = _vault_on(exchanging_store(engine))

        result = await _sync(vault, direction="pull")

        assert result.data == {
            "direction": "pull",
            "revision": "x+c",
            "pull": _MERGED,
            "push": None,
        }
        assert engine.there == "c"

    async def test_a_push_brings_nothing_in(self) -> None:
        engine = FakeExchange(_APART, here="x", there="a")
        vault = _vault_on(exchanging_store(engine))

        result = await _sync(vault, direction="push")

        assert (result.data["direction"], result.data["pull"]) == ("push", None)
        assert result.data["push"]["outcome"] == "published"
        assert engine.calls == ["publish"]
        vault.reconcile_index_with_revision.assert_not_called()

    async def test_another_direction_is_refused(self) -> None:
        engine = FakeExchange(_APART, here="x", there="c")

        with pytest.raises(ToolError, match="direction"):
            await _sync(_vault_on(exchanging_store(engine)), direction="fetch")

        assert engine.calls == []

    async def test_a_dry_run_previews_both_legs_and_changes_nothing(self) -> None:
        """A preview that is not applied does not count as a failed pull."""
        engine = FakeExchange(_APART, here="x", there="c")
        vault = _vault_on(exchanging_store(engine))

        result = await _sync(vault, dry_run=True)

        payload = result.data
        assert payload["dry_run"] is True
        assert payload["revision"] == "x"
        assert payload["pull"]["applied"] is False
        assert payload["pull"]["outcome"] == "would_merge"
        assert payload["pull"]["would_change"] is True
        assert payload["push"]["applied"] is False
        assert payload["push"]["outcome"] == "not_previewable"
        assert (engine.here, engine.there) == ("x", "c")
        vault.reconcile_index_with_revision.assert_not_called()

    async def test_a_failed_pull_skips_the_push(self) -> None:
        """Nothing is published on top of a copy that was not brought up to date."""
        engine = FakeExchange(_APART, here="x", there="a")
        engine.reachable = False
        vault = _vault_on(exchanging_store(engine))

        result = await _sync(vault, direction="both")

        assert result.data["pull"]["applied"] is False
        assert result.data["pull"]["outcome"] == "remote_unreachable"
        assert result.data["push"] is None
        assert "publish" not in engine.calls

    @pytest.mark.parametrize("applied", [True, False], ids=["applied", "failed"])
    async def test_the_revision_is_read_again_after_the_legs(
        self, applied: bool
    ) -> None:
        """Also after a failed pull, which ends the call early."""
        store = create_autospec(Syncer, instance=True)
        store.current_revision.side_effect = ["before", "after"]
        store.force_pull.return_value = PullResult(
            applied=applied,
            revisions_received=0,
            revision_before="before",
            revision_after="after",
            outcome="advanced" if applied else "remote_unreachable",
        )
        store.force_push.return_value = PushResult(
            applied=True,
            revisions_published=0,
            remote_revision_before="after",
            remote_revision_after="after",
            outcome="nothing_to_publish",
        )

        result = await _sync(_vault_on(store), direction="both")

        assert result.data["revision"] == "after"

    async def test_a_vault_with_nothing_recorded_is_at_no_revision(self) -> None:
        """An empty string, not a failure (#2771)."""
        engine = FakeExchange({}, here=None, there=None)

        result = await _sync(_vault_on(exchanging_store(engine)))

        assert result.data["revision"] == ""
        assert result.data["pull"]["outcome"] == "up_to_date"
        assert result.data["push"]["outcome"] == "nothing_to_publish"

    async def test_a_revision_that_cannot_be_read_is_an_error(self) -> None:
        """An empty string would say that nothing is recorded yet."""
        store = create_autospec(Syncer, instance=True)
        store.current_revision.side_effect = CalledProcessError(128, "git")
        vault = _vault_on(store)

        with pytest.raises(ToolError):
            await _sync(vault)

        store.force_pull.assert_not_called()

    @pytest.mark.parametrize(
        ("reconciled", "stale"),
        [
            ("current", False),
            ("reindexed", False),
            # The index is still building, and that build covers the pull.
            ("deferred", False),
            ("failed", True),
            (RuntimeError("simulated"), True),
        ],
        ids=["current", "reindexed", "deferred", "failed", "raised"],
    )
    async def test_a_pull_says_when_the_index_stays_stale(
        self, reconciled: str | Exception, stale: bool
    ) -> None:
        """The pull stands whatever the index does: its files are in the vault."""
        engine = FakeExchange(_APART, here="a", there="c")
        vault = _vault_on(exchanging_store(engine))
        vault.reconcile_index_with_revision.side_effect = [reconciled]

        result = await _sync(vault, direction="pull")

        vault.reconcile_index_with_revision.assert_called_once_with(source="sync_now")
        pulled = result.data["pull"]
        assert (pulled["applied"], pulled["revision_after"]) == (True, "c")
        assert pulled.get("reindex_failed", False) is stale
        assert ("stale" in pulled.get("reindex_hint", "")) is stale

    async def test_what_the_remote_said_is_nowhere_in_the_answer(self) -> None:
        """A caller gets the server's own hint (#2502); the log has the words."""
        engine = FakeExchange(_APART, here="x", there="a")
        engine.publish_failure = EngineCommandError(
            ("publish",), 1, "remote: policy-7f3a says no\n(pre-receive hook declined)"
        )

        result = await _sync(_vault_on(exchanging_store(engine)), direction="push")

        push = result.data["push"]
        assert (push["applied"], push["outcome"]) == (False, "failed")
        assert push["hint"].startswith("The remote did not accept the push")
        said = json.dumps(result.structured_content) + "".join(
            block.text for block in result.content
        )
        assert "policy-7f3a" not in said
        assert "pre-receive" not in said

    async def test_a_vault_that_is_not_synced_refuses(self) -> None:
        store = exchanging_store(FakeExchange(_APART, here="x", there="a"))

        with pytest.raises(ToolError, match="not synced with a remote"):
            await _sync(_vault_on(store, managed=False))


# ---------------------------------------------------------------------------
# A whole server, with real repositories
# ---------------------------------------------------------------------------


def _serve(
    pair: GitRepoPair, monkeypatch: pytest.MonkeyPatch, **more: str
) -> Client[Any]:
    """Return a client of a server whose vault is the local clone of *pair*.

    Args:
        pair: The clone, and the remote it syncs with.
        monkeypatch: Sets the server's environment.
        **more: Further settings, by name without the prefix.
    """
    settings = {
        "SOURCE_DIR": str(pair.local_path),
        "GIT_REPO_URL": str(pair.remote_path),
        "READ_ONLY": "false",
        "GIT_PULL_INTERVAL_S": "0",
        "GIT_PUSH_DELAY_S": "0",
    } | more
    for name, value in settings.items():
        monkeypatch.setenv(f"{_PREFIX}{name}", value)
    return Client(make_server())


def _published(pair: GitRepoPair) -> str:
    return _run_git(pair.remote_path, "rev-parse", "main").strip()


def _publish_from_elsewhere(pair: GitRepoPair) -> None:
    """Record and publish a note from a second clone."""
    other = pair.remote_path.parent / "other"
    _run_git(other.parent, "clone", "-q", str(pair.remote_path), other.name)
    _run_git(other, "config", "user.email", "other@example.com")
    _run_git(other, "config", "user.name", "Other")
    _git_commit(other, "remote.md", "# Remote\n\nA zebra.\n", "remote")
    _run_git(other, "push", "-q", "origin", "HEAD")


@pytest.mark.medium
class TestOnAWholeServer:
    """The tool reaches the vault's own store, index and history."""

    async def test_both_sides_of_a_conflict_are_served_and_published(
        self, git_repo_pair: GitRepoPair, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _seed_remote_commit(
            git_repo_pair, clone_name="other", file_name="README.md", body="# There\n"
        )
        _git_commit(git_repo_pair.local_path, "README.md", "# Here\n", "edit here")

        async with _serve(git_repo_pair, monkeypatch) as client:
            synced = (await client.call_tool("sync_now", {})).data
            (kept,) = synced["pull"]["conflict_files"]
            notes = {
                path: (await client.call_tool("read", {"path": path})).data["content"]
                for path in ("README.md", kept)
            }
            history = (await client.call_tool("get_history", {"limit": 1})).data

        assert synced["pull"]["outcome"] == "conflicts_kept"
        assert synced["push"]["outcome"] == "published"
        assert "# There" in notes["README.md"]
        assert "# Here" in notes[kept]
        assert synced["revision"] == history["revisions"][0]["revision"]
        assert synced["revision"] == _published(git_repo_pair)

    async def test_an_empty_remote_gets_the_first_write(
        self, empty_repo_pair: GitRepoPair, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nothing to sync before the write, and no failure either (#2771)."""
        async with _serve(empty_repo_pair, monkeypatch) as client:
            before = (await client.call_tool("sync_now", {})).data
            await client.call_tool("write", {"path": "note.md", "content": "first\n"})
            after = (await client.call_tool("sync_now", {})).data

        assert before["revision"] == ""
        assert (before["pull"]["applied"], before["push"]["applied"]) == (True, True)
        # The write's own push may have been first.
        assert after["push"]["outcome"] in {"published", "nothing_to_publish"}
        assert after["revision"] == _published(empty_repo_pair)

    async def test_the_first_revision_brought_in_can_be_searched(
        self, empty_repo_pair: GitRepoPair, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The pull refreshes the index before it answers (#1532)."""
        async with _serve(empty_repo_pair, monkeypatch) as client:
            # A pull during the boot reindex leaves the refresh to the next one.
            await wait_for_mcp_writer_drain(client)
            _publish_from_elsewhere(empty_repo_pair)
            synced = (await client.call_tool("sync_now", {"direction": "pull"})).data
            found = await client.call_tool("search", {"query": "zebra"})

        assert synced["pull"]["outcome"] == "advanced"
        assert synced["pull"]["revision_before"] == ""
        assert synced["revision"] == _published(empty_repo_pair)
        assert "remote.md" in json.dumps(found.structured_content)

    @pytest.mark.parametrize("boot_reindex", ["true", "false"])
    async def test_a_pull_that_brings_nothing_leaves_the_booted_index_alone(
        self,
        git_repo_pair: GitRepoPair,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        boot_reindex: str,
    ) -> None:
        """Startup records the revision its index covers, so nothing is scanned
        again, also when the vault holds revisions of its own (#1292, #1532)."""
        _git_commit(git_repo_pair.local_path, "local.md", "# Local\n", "local")
        server = _serve(git_repo_pair, monkeypatch, BOOT_REINDEX=boot_reindex)

        with caplog.at_level(logging.INFO, logger=_RECONCILER):
            async with server as client:
                await wait_for_mcp_writer_drain(client)
                synced = (
                    await client.call_tool("sync_now", {"direction": "pull"})
                ).data

        assert synced["pull"]["outcome"] == "up_to_date"
        assert [r.getMessage() for r in caplog.records if r.name == _RECONCILER] == []
