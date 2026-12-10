"""A webhook delivery retries a push a write left pending (#2506).

On a vault that syncs by webhook with the periodic pull off, a push the
remote rejected as behind used to wait, after the delivery that merged the
remote's commits, for the next write or a clean shutdown.  The delivery now
ends as a tick of the periodic pull does: with a retry of what is pending.

The first class drives a real server, its mounted route and real
repositories; the second pins the handler's order and its answer against a
vault that records calls.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import threading
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastmcp import Client
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from markdown_vault_mcp import domain
from markdown_vault_mcp._webhooks import github_provider, make_webhook_handler
from markdown_vault_mcp.git import PullResult
from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.vault import Vault
from tests.fixtures.git import _run_git
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from fastmcp import FastMCP

    from tests.fixtures.git import GitRepoPair

_PREFIX = "MARKDOWN_VAULT_MCP_"
#: Signs the deliveries of this module; it is not a real secret.
_SECRET = "not-a-real-secret"
_PUSH_BODY = json.dumps({"ref": "refs/heads/main", "commits": []}).encode()
_PUSH_MODULE = "markdown_vault_mcp.git.push_scheduler"
#: What a refusing ``pre-receive`` hook on the remote says.
_HOOK_WORDS = "the remote refuses every push"
_DEADLINE_S = 20.0


def _signed_headers() -> dict[str, str]:
    """Return the headers of a correctly signed GitHub push delivery."""
    digest = hmac.new(_SECRET.encode(), _PUSH_BODY, hashlib.sha256).hexdigest()
    return {
        "X-Hub-Signature-256": f"sha256={digest}",
        "X-GitHub-Event": "push",
        "X-GitHub-Delivery": "delivery-1",
        "Content-Type": "application/json",
    }


async def _deliver(server: FastMCP) -> httpx.Response:
    """POST a signed push delivery to the route the server mounted."""
    transport = httpx.ASGITransport(app=server.http_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://vault.test"
    ) as http:
        return await http.post(
            "/github-webhook", content=_PUSH_BODY, headers=_signed_headers()
        )


async def _until(condition: Callable[[], bool], what: str) -> None:
    """Poll *condition* until it holds, failing after the deadline."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _DEADLINE_S
    while not condition():
        if loop.time() > deadline:
            raise AssertionError(f"timed out waiting until {what}")
        await asyncio.sleep(0.02)


def _seed_remote_commit(pair: GitRepoPair, name: str = "theirs.md") -> None:
    """Publish one revision to the remote from another clone."""
    other = pair.remote_path.parent / f"other-{name}"
    _run_git(pair.remote_path.parent, "clone", "-q", str(pair.remote_path), str(other))
    _run_git(other, "config", "user.email", "other@example.com")
    _run_git(other, "config", "user.name", "Other")
    (other / name).write_text("# Theirs\n")
    _run_git(other, "add", name)
    _run_git(other, "commit", "-qm", f"remote: {name}")
    _run_git(other, "push", "-q", "origin", "main")


def _refuse_pushes(pair: GitRepoPair) -> None:
    """Make the remote refuse every push while still serving fetches."""
    hook = pair.remote_path / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\necho '{_HOOK_WORDS}' >&2\nexit 1\n")
    hook.chmod(0o755)


def _head(repo: Path) -> str:
    return _run_git(repo, "rev-parse", "main").strip()


def _remote_holds(pair: GitRepoPair, revision: str) -> bool:
    """Whether the remote's branch contains *revision*."""
    try:
        _run_git(pair.remote_path, "merge-base", "--is-ancestor", revision, "main")
    except Exception:
        return False
    return True


def _messages(caplog: pytest.LogCaptureFixture, event: str) -> list[tuple[str, str]]:
    """Return ``(level, message)`` of every record of *event*."""
    return [
        (r.levelname, r.getMessage())
        for r in caplog.records
        if isinstance(r.msg, str) and r.msg.split(" ")[0] == event
    ]


@pytest.fixture
def _managed(git_repo_pair: GitRepoPair, monkeypatch: pytest.MonkeyPatch) -> None:
    """A managed vault with the periodic pull off and a short push delay."""
    monkeypatch.setenv(f"{_PREFIX}SOURCE_DIR", str(git_repo_pair.local_path))
    monkeypatch.setenv(f"{_PREFIX}READ_ONLY", "false")
    monkeypatch.setenv(f"{_PREFIX}GIT_REPO_URL", str(git_repo_pair.remote_path))
    monkeypatch.setenv(f"{_PREFIX}GIT_PULL_INTERVAL_S", "0")
    monkeypatch.setenv(f"{_PREFIX}GIT_PUSH_DELAY_S", "0.05")


@pytest.fixture
def _webhook_only(_managed: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """The managed vault, synchronised by a GitHub webhook alone."""
    monkeypatch.setenv(f"{_PREFIX}GITHUB_WEBHOOK_SECRET", _SECRET)


async def _write_and_wait_for_rejection(
    client: Client[Any], vault: Vault, caplog: pytest.LogCaptureFixture
) -> str:
    """Write a note, wait until its push was rejected, return its revision.

    Waits for the rejection's own log line, which is written after sync
    health records it, then forgets every record so far: what a test reads
    afterwards is what the delivery logged.
    """
    await client.call_tool("write", {"path": "ours.md", "content": "# Ours\n"})
    await _until(
        lambda: bool(_messages(caplog, "git_push_failed")),
        "the write's push is rejected",
    )
    assert vault._git_strategy.sync_health() is not None
    caplog.clear()
    return _head(vault._source_dir)


async def _stats_remote(client: Client[Any]) -> object:
    """Return the ``remote`` block of ``stats``, or ``None`` when absent."""
    result = await client.call_tool("stats", {})
    return result.structured_content.get("remote")


class TestADeliveryPublishesWhatIsPending:
    """The whole gap, on real repositories behind the server's own route."""

    async def test_a_rejected_push_is_published_by_the_next_delivery(
        self,
        git_repo_pair: GitRepoPair,
        _webhook_only: None,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _seed_remote_commit(git_repo_pair)
        server = make_server(transport="http")
        async with Client(server) as client:
            assert "sync_now" not in {t.name for t in await client.list_tools()}
            vault = domain.get_vault_singleton()
            ours = await _write_and_wait_for_rejection(client, vault, caplog)
            assert vault._git_strategy._push_pending is True
            assert not _remote_holds(git_repo_pair, ours)
            assert (await _stats_remote(client))["reason"] == "remote_has_newer"  # type: ignore[index]

            with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
                response = await _deliver(server)
            # The retry ran inside the delivery: no wait before looking.
            published = _remote_holds(git_repo_pair, ours)
            succeeded = _messages(caplog, "git_push_succeeded")
            resynced = _messages(caplog, "git_remote_resynced")
            failed = _messages(caplog, "git_push_failed")
            merged = _head(git_repo_pair.local_path)
            remote_head = _head(git_repo_pair.remote_path)
            pending = vault._git_strategy._push_pending
            remote_after = await _stats_remote(client)
            written = await client.call_tool(
                "write", {"path": "next.md", "content": "# Next\n"}
            )

        assert (response.status_code, response.json()) == (
            200,
            {"ok": True, "applied": True, "commits_pulled": 1},
        )
        assert published
        assert remote_head == merged
        assert pending is False
        assert remote_after is None
        assert "remote" not in written.structured_content
        assert succeeded == [("INFO", "git_push_succeeded")]
        assert [level for level, _ in resynced] == ["INFO"]
        assert failed == []

    async def test_without_the_retry_the_push_stays_pending(
        self,
        git_repo_pair: GitRepoPair,
        _webhook_only: None,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The delivery's pull alone publishes nothing: the retry is the cause."""
        _seed_remote_commit(git_repo_pair)
        server = make_server(transport="http")
        async with Client(server) as client:
            vault = domain.get_vault_singleton()
            ours = await _write_and_wait_for_rejection(client, vault, caplog)
            with patch.object(vault, "retry_pending_push"):
                response = await _deliver(server)
            published = _remote_holds(git_repo_pair, ours)
            pending = vault._git_strategy._push_pending
            remote_after = await _stats_remote(client)

        assert response.status_code == 200
        assert not published
        assert pending is True
        assert remote_after is not None

    async def test_nothing_pending_means_no_push_attempt(
        self,
        git_repo_pair: GitRepoPair,
        _webhook_only: None,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _seed_remote_commit(git_repo_pair)
        server = make_server(transport="http")
        async with Client(server):
            with (
                patch(f"{_PUSH_MODULE}._push") as push,
                caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"),
            ):
                response = await _deliver(server)

        assert (response.status_code, response.json()) == (
            200,
            {"ok": True, "applied": True, "commits_pulled": 1},
        )
        push.assert_not_called()
        assert _messages(caplog, "git_push_succeeded") == []
        assert _messages(caplog, "git_push_failed") == []

    async def test_a_retry_the_remote_refuses_leaves_the_answer_alone(
        self,
        git_repo_pair: GitRepoPair,
        _webhook_only: None,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _seed_remote_commit(git_repo_pair)
        server = make_server(transport="http")
        async with Client(server) as client:
            vault = domain.get_vault_singleton()
            ours = await _write_and_wait_for_rejection(client, vault, caplog)
            _refuse_pushes(git_repo_pair)

            with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
                response = await _deliver(server)
            failed = _messages(caplog, "git_push_failed")
            pending = vault._git_strategy._push_pending
            remote_after = await _stats_remote(client)
            # Let the shutdown flush find nothing to do against the hook.
            vault._git_strategy._push_pending = False

        assert (response.status_code, response.json()) == (
            200,
            {"ok": True, "applied": True, "commits_pulled": 1},
        )
        assert not _remote_holds(git_repo_pair, ours)
        assert pending is True
        assert remote_after is not None
        assert [level for level, _ in failed] == ["DEBUG"]
        assert _HOOK_WORDS in failed[0][1]
        assert _messages(caplog, "git_push_succeeded") == []
        assert _HOOK_WORDS not in response.text

    async def test_the_tools_pull_does_not_push_what_is_pending(
        self,
        git_repo_pair: GitRepoPair,
        _managed: None,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Where the tool is offered, its pull leg only pulls."""
        _seed_remote_commit(git_repo_pair)
        server = make_server()
        async with Client(server) as client:
            vault = domain.get_vault_singleton()
            ours = await _write_and_wait_for_rejection(client, vault, caplog)
            with patch(f"{_PUSH_MODULE}._push") as push:
                result = await client.call_tool("sync_now", {"direction": "pull"})
                pending = vault._git_strategy._push_pending
            published = _remote_holds(git_repo_pair, ours)

        assert result.structured_content["pull"]["outcome"] == "merged"
        push.assert_not_called()
        assert pending is True
        assert not published


# ---------------------------------------------------------------------------
# The handler: order, and an answer that is the pull's alone
# ---------------------------------------------------------------------------


def _route_client() -> TestClient:
    handler = make_webhook_handler(github_provider(_SECRET))
    app = Starlette(routes=[Route("/github-webhook", handler, methods=["POST"])])
    return TestClient(app, raise_server_exceptions=False)


def _post(vault: object) -> httpx.Response:
    """Deliver a signed push to a handler serving *vault*."""
    with patch("markdown_vault_mcp._webhooks.get_vault_singleton", return_value=vault):
        return _route_client().post(
            "/github-webhook", content=_PUSH_BODY, headers=_signed_headers()
        )


def _pulled(outcome: str, *, applied: bool) -> PullResult:
    moved = outcome in {"advanced", "merged", "conflicts_kept"}
    return PullResult(
        applied=applied,
        revisions_received=1 if moved else 0,
        revision_before="aaa",
        revision_after="bbb" if moved else "aaa",
        outcome=outcome,  # type: ignore[arg-type]
    )


def _recording_vault(result: PullResult) -> MagicMock:
    vault = MagicMock()
    vault.force_pull.return_value = result
    return vault


def _calls(vault: MagicMock) -> list[str]:
    return [name for name, _args, _kwargs in vault.method_calls]


_PULL_THEN_RECONCILE_THEN_RETRY = [
    "force_pull",
    "reconcile_index_with_revision",
    "retry_pending_push",
]


class TestTheHandlerRetriesAfterEveryPullThatRan:
    """A delivery ends as a tick of the periodic pull does."""

    @pytest.mark.parametrize("outcome", ["advanced", "merged", "conflicts_kept"])
    def test_after_a_pull_that_brought_revisions_in(self, outcome: str) -> None:
        vault = _recording_vault(_pulled(outcome, applied=True))

        response = _post(vault)

        assert (response.status_code, response.json()) == (
            200,
            {"ok": True, "applied": True, "commits_pulled": 1},
        )
        assert _calls(vault) == _PULL_THEN_RECONCILE_THEN_RETRY

    def test_after_a_pull_that_found_nothing_new(self) -> None:
        vault = _recording_vault(_pulled("up_to_date", applied=True))

        response = _post(vault)

        assert (response.status_code, response.json()) == (
            200,
            {"ok": True, "applied": True, "commits_pulled": 0},
        )
        assert _calls(vault) == _PULL_THEN_RECONCILE_THEN_RETRY

    @pytest.mark.parametrize(
        "outcome",
        [
            "blocked_by_unrecorded_changes",
            "not_combined",
            "unrelated_history",
            "remote_unreachable",
        ],
    )
    def test_after_a_pull_that_failed(self, outcome: str) -> None:
        """The tick retries whatever its pull did, so the delivery does too."""
        vault = _recording_vault(_pulled(outcome, applied=False))

        response = _post(vault)

        assert (response.status_code, response.json()) == (
            503,
            {"error": "pull not applied", "reason": outcome},
        )
        assert _calls(vault) == _PULL_THEN_RECONCILE_THEN_RETRY

    @pytest.mark.parametrize(
        ("outcome", "message"),
        [("pull_disabled", "pull disabled"), ("no_history", "no history")],
    )
    def test_not_where_there_is_nothing_to_pull_from(
        self, outcome: str, message: str
    ) -> None:
        vault = _recording_vault(_pulled(outcome, applied=False))

        response = _post(vault)

        assert (response.status_code, response.json()) == (
            200,
            {"ok": True, "message": message},
        )
        assert _calls(vault) == ["force_pull"]

    def test_not_after_a_pull_that_raised(self) -> None:
        vault = MagicMock()
        vault.force_pull.side_effect = RuntimeError("boom")

        response = _post(vault)

        assert (response.status_code, response.json()) == (
            503,
            {"error": "pull failed"},
        )
        assert _calls(vault) == ["force_pull"]

    @pytest.mark.parametrize(
        ("result", "status", "answer"),
        [
            (
                _pulled("merged", applied=True),
                200,
                {"ok": True, "applied": True, "commits_pulled": 1},
            ),
            (
                _pulled("not_combined", applied=False),
                503,
                {"error": "pull not applied", "reason": "not_combined"},
            ),
        ],
    )
    def test_a_retry_that_raises_does_not_change_the_answer(
        self,
        result: PullResult,
        status: int,
        answer: dict[str, object],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        vault = _recording_vault(result)
        vault.retry_pending_push.side_effect = RuntimeError("push path broke")

        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
            response = _post(vault)

        assert (response.status_code, response.json()) == (status, answer)
        raised = [
            r for r in caplog.records if r.msg == "push_retry_after_pull_failed kind=%s"
        ]
        assert [(r.levelname, r.getMessage()) for r in raised] == [
            ("ERROR", "push_retry_after_pull_failed kind=github_webhook")
        ]
        assert raised[0].exc_info is not None


# ---------------------------------------------------------------------------
# The store: what the operation does where there is nothing to push
# ---------------------------------------------------------------------------


@pytest.fixture
def _spied_push() -> Iterator[MagicMock]:
    with patch(f"{_PUSH_MODULE}._push") as push:
        yield push


class TestTheStoreAnswersTheRetry:
    def test_a_vault_with_no_history_does_nothing(
        self, tmp_path: Path, _spied_push: MagicMock
    ) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        vault = Vault(source_dir=plain)
        try:
            response = _post(vault)
            vault.retry_pending_push()
        finally:
            vault.close()

        assert (response.status_code, response.json()) == (
            200,
            {"ok": True, "message": "pull disabled"},
        )
        _spied_push.assert_not_called()

    def test_a_folder_in_no_repository_does_nothing_even_when_pending(
        self, tmp_path: Path, _spied_push: MagicMock
    ) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        strategy = GitWriteStrategy(
            GitWriteSettings(token="t0k", push_delay_s=0), repo_path=plain
        )
        try:
            strategy._push_pending = True
            strategy.retry_pending_push()
        finally:
            strategy._push_pending = False
            strategy.close()

        _spied_push.assert_not_called()

    def test_a_store_that_does_not_push_does_nothing(
        self,
        git_repo_pair: GitRepoPair,
        _spied_push: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A pending push on a vault with pushing off stays where it is."""
        strategy = GitWriteStrategy(
            GitWriteSettings(enable_push=False, push_delay_s=0),
            repo_path=git_repo_pair.local_path,
        )
        vault = Vault(source_dir=git_repo_pair.local_path, git_strategy=strategy)
        try:
            strategy._push_pending = True
            with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
                response = _post(vault)
            pending = strategy._push_pending
        finally:
            vault.close()
            strategy.close()

        assert (response.status_code, response.json()) == (
            200,
            {"ok": True, "applied": True, "commits_pulled": 0},
        )
        _spied_push.assert_not_called()
        assert pending is True
        assert _messages(caplog, "git_push_succeeded") == []

    def test_the_periodic_tick_ends_with_the_same_operation(
        self, git_repo_pair: GitRepoPair
    ) -> None:
        """The loop calls the operation the delivery calls; there is no copy."""
        strategy = GitWriteStrategy(
            GitWriteSettings(push_delay_s=0), repo_path=git_repo_pair.local_path
        )
        ticked = threading.Event()
        try:
            with patch.object(strategy, "retry_pending_push", side_effect=ticked.set):
                strategy.start(repo_path=git_repo_pair.local_path, pull_interval_s=3600)
                assert ticked.wait(_DEADLINE_S)
        finally:
            strategy.close()
