"""A webhook delivery retries a push a write left pending (#2506).

On a vault that syncs by webhook with the periodic pull off, a push the
remote rejected as behind used to wait, after the delivery that merged the
remote's commits, for the next write or a clean shutdown.  The delivery now
ends as a tick of the periodic pull does: with a retry of what is pending.

These tests drive a whole server, its mounted route and real repositories.
What the handler answers to each outcome is in ``test_webhooks.py``.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastmcp import Client

from markdown_vault_mcp import domain
from tests.fixtures.git import _run_git, _seed_remote_commit
from tests.fixtures.webhooks import GITHUB_SECRET, PUSH_BODY, github_headers
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from fastmcp import FastMCP

    from tests.fixtures.git import GitRepoPair

pytestmark = pytest.mark.medium

_PREFIX = "MARKDOWN_VAULT_MCP_"
#: What a refusing ``pre-receive`` hook on the remote says.
_HOOK_WORDS = "the remote refuses every push"
_PULLED = (200, {"ok": True, "applied": True, "commits_pulled": 1})


async def _deliver(server: FastMCP) -> tuple[int, Any]:
    """POST a signed push delivery to the route the server mounted."""
    transport = httpx.ASGITransport(app=server.http_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://vault.test"
    ) as http:
        response = await http.post(
            "/github-webhook", content=PUSH_BODY, headers=github_headers()
        )
    return response.status_code, response.json()


def _refuse_pushes(pair: GitRepoPair) -> Path:
    """Make the remote refuse every push while it still serves fetches.

    Returns:
        The hook that refuses; without it the remote takes pushes again.
    """
    hook = pair.remote_path / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\necho '{_HOOK_WORDS}' >&2\nexit 1\n")
    hook.chmod(0o755)
    return hook


def _head(repo: Path) -> str:
    return _run_git(repo, "rev-parse", "main").strip()


def _remote_holds(pair: GitRepoPair, revision: str) -> bool:
    """Whether the remote's branch contains *revision*."""
    try:
        _run_git(pair.remote_path, "merge-base", "--is-ancestor", revision, "main")
    except subprocess.CalledProcessError:
        return False
    return True


def _pushes(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    """Return the level and message of every line about a push's outcome."""
    return [
        (r.levelname, r.getMessage())
        for r in caplog.records
        if r.getMessage().startswith(("git_push_", "git_remote_resynced"))
    ]


@pytest.fixture
def _managed(git_repo_pair: GitRepoPair, monkeypatch: pytest.MonkeyPatch) -> None:
    """A managed vault that pulls and pushes only when something asks it to.

    The remote holds a revision this vault has not received.
    """
    _seed_remote_commit(
        git_repo_pair, clone_name="other", file_name="theirs.md", body="# Theirs\n"
    )
    monkeypatch.setenv(f"{_PREFIX}SOURCE_DIR", str(git_repo_pair.local_path))
    monkeypatch.setenv(f"{_PREFIX}READ_ONLY", "false")
    monkeypatch.setenv(f"{_PREFIX}GIT_REPO_URL", str(git_repo_pair.remote_path))
    monkeypatch.setenv(f"{_PREFIX}GIT_PULL_INTERVAL_S", "0")
    monkeypatch.setenv(f"{_PREFIX}GIT_PUSH_DELAY_S", "0")


@pytest.fixture
def _webhook_only(_managed: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """The managed vault, synchronised by a GitHub webhook alone."""
    monkeypatch.setenv(f"{_PREFIX}GITHUB_WEBHOOK_SECRET", GITHUB_SECRET)


async def _write_whose_push_is_rejected(
    client: Client[Any], pair: GitRepoPair, caplog: pytest.LogCaptureFixture
) -> str:
    """Write a note, push it to a remote that is ahead, return its revision.

    Forgets the log so far: what a test reads afterwards is what came next.
    """
    await client.call_tool("write", {"path": "ours.md", "content": "# Ours\n"})
    vault = domain.get_vault_singleton()
    assert await asyncio.to_thread(vault._write_callback.drain)
    await asyncio.to_thread(vault._git_strategy.flush)
    assert (await _stats_remote(client))["reason"] == "remote_has_newer"
    ours = _head(pair.local_path)
    assert not _remote_holds(pair, ours)
    caplog.clear()
    return ours


async def _stats_remote(client: Client[Any]) -> Any:
    """Return the ``remote`` block of ``stats``, or ``None`` when absent."""
    result = await client.call_tool("stats", {})
    return result.structured_content.get("remote")


@pytest.mark.usefixtures("_webhook_only")
async def test_a_rejected_push_is_published_by_the_next_delivery(
    git_repo_pair: GitRepoPair, caplog: pytest.LogCaptureFixture
) -> None:
    server = make_server(transport="http")
    async with Client(server) as client:
        ours = await _write_whose_push_is_rejected(client, git_repo_pair, caplog)

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
            answer = await _deliver(server)

        # The server is still up, so its shutdown has not pushed anything.
        assert answer == _PULLED
        assert _remote_holds(git_repo_pair, ours)
        assert _head(git_repo_pair.remote_path) == _head(git_repo_pair.local_path)
        assert await _stats_remote(client) is None
        assert [(level, line.split()[0]) for level, line in _pushes(caplog)] == [
            ("INFO", "git_remote_resynced"),
            ("INFO", "git_push_succeeded"),
        ]


@pytest.mark.usefixtures("_webhook_only")
async def test_a_retry_the_remote_refuses_leaves_the_answer_alone(
    git_repo_pair: GitRepoPair, caplog: pytest.LogCaptureFixture
) -> None:
    """The host is told of its pull; the push waits for the delivery after."""
    server = make_server(transport="http")
    async with Client(server) as client:
        ours = await _write_whose_push_is_rejected(client, git_repo_pair, caplog)
        hook = _refuse_pushes(git_repo_pair)

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
            answer = await _deliver(server)

        assert answer == _PULLED
        assert not _remote_holds(git_repo_pair, ours)
        assert await _stats_remote(client) is not None
        ((level, line),) = _pushes(caplog)
        assert (level, line.split()[0]) == ("DEBUG", "git_push_failed")
        assert _HOOK_WORDS in line

        hook.unlink()
        await _deliver(server)
        assert _remote_holds(git_repo_pair, ours)


@pytest.mark.usefixtures("_managed")
async def test_the_tools_pull_does_not_push_what_is_pending(
    git_repo_pair: GitRepoPair, caplog: pytest.LogCaptureFixture
) -> None:
    """Where the tool is offered, its pull leg only pulls."""
    async with Client(make_server()) as client:
        ours = await _write_whose_push_is_rejected(client, git_repo_pair, caplog)

        result = await client.call_tool("sync_now", {"direction": "pull"})

        assert result.structured_content["pull"]["outcome"] == "merged"
        assert not _remote_holds(git_repo_pair, ours)
