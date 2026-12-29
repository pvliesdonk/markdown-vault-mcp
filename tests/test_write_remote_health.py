"""Write tools report a clone that is not reaching its remote (#1287).

The incident these tests pin: with pushes failing, ``write`` returned
``created: true`` and ``read`` served the content back, so an agent whose
only route to the repository is this server believed it had saved work that
never left the host.  The write path now says so on its own result.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast, get_args

import pytest
from fastmcp import Client

from markdown_vault_mcp._tools._common import attach_remote_health
from markdown_vault_mcp._write_tools import WRITE_TOOL_NAMES
from markdown_vault_mcp.git.health import SyncHealthTracker
from markdown_vault_mcp.git.types import (
    REMOTE_STATE_UNSYNCED,
    PullOutcome,
    PushOutcome,
)
from tests.fixtures.git import _run_git
from tests.fixtures.git_health import (
    _parse_tool_data,
    _seed_remote_commit,
    _strand_the_clone,
)
from tests.fixtures.git_health import managed_vault as managed_vault
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_mcp.vault import Vault
    from tests.fixtures.git import GitRepoPair


#: Write tools whose result carries the sync-health key, driven end to end
#: by the tests below.
_DRIVEN = (
    "write",
    "edit",
    "append",
    "delete",
    "rename",
    "move_folder",
    "replace_text",
)

#: Write tools that carry the key but are not driven here: ``fetch`` needs a
#: network round-trip, and the OKF tools need OKF mode plus (for
#: ``okf_verify``) an authenticated principal.
_ATTACHING_NOT_DRIVEN = (
    "fetch",
    "okf_convert_links",
    "okf_generate_index",
    "okf_seed_log",
    "okf_verify",
)

#: Write tools that deliberately do not carry it. ``sync_now`` reports the
#: sync outcome directly — it is the tool an operator calls to find out — and
#: ``create_upload_link`` hands back a URL, with the writes it enables landing
#: through the upload route rather than in its own response.
_EXEMPT = ("sync_now", "create_upload_link")


@pytest.mark.medium
class TestUnsyncedCloneIsReported:
    """A write onto a clone that cannot reach its remote says so."""

    async def test_write_reports_the_unsynced_remote(
        self, git_repo_pair: GitRepoPair, managed_vault: Path
    ) -> None:
        """The key the caller reacts to, on the result of its own write."""
        _seed_remote_commit(git_repo_pair, clone_name="clone_write")
        (managed_vault / "local.md").write_text("# local\n")
        _run_git(managed_vault, "add", "local.md")
        _run_git(managed_vault, "commit", "-m", "local")

        server = make_server()
        async with Client(server) as client:
            await _strand_the_clone(client)
            result = await client.call_tool(
                "write", {"path": "note.md", "content": "body"}
            )

        payload = _parse_tool_data(result)
        assert payload["created"] is True
        assert payload["remote"]["state"] == REMOTE_STATE_UNSYNCED
        assert payload["remote"]["reason"] == "remote_has_newer"
        assert "recorded in this copy only" in payload["remote"]["detail"]

    async def test_write_reports_uncommitted_startup_work(
        self, managed_vault: Path
    ) -> None:
        """The existing write-result channel carries the startup observation."""
        leftover = managed_vault / "leftover.md"
        leftover.write_text("not committed before restart\n")
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "write", {"path": "new.md", "content": "new content"}
            )
            payload = _parse_tool_data(result)
            assert payload["remote"]["reason"] == "unrecorded_changes"
            assert "neither records nor discards" in payload["remote"]["detail"]
        assert leftover.read_text() == "not committed before restart\n"
        assert "?? leftover.md" in _run_git(managed_vault, "status", "--porcelain")

    @pytest.mark.usefixtures("managed_vault")
    async def test_a_healthy_clone_says_nothing(self) -> None:
        """Absent means "nothing to report" — no key on every ordinary write."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "write", {"path": "note.md", "content": "body"}
            )

        assert "remote" not in _parse_tool_data(result)

    async def test_a_vault_with_no_remote_says_nothing(
        self, client: Client[Any]
    ) -> None:
        """A commit-only or non-git vault has no remote to be unsynced from."""
        result = await client.call_tool("write", {"path": "note.md", "content": "body"})

        assert "remote" not in _parse_tool_data(result)

    @pytest.mark.parametrize("tool_name", _DRIVEN)
    async def test_every_write_tool_reports_it(
        self, tool_name: str, git_repo_pair: GitRepoPair, managed_vault: Path
    ) -> None:
        """One stranded write is as invisible as another, whichever tool made it."""
        _seed_remote_commit(git_repo_pair, clone_name=f"clone_{tool_name}")
        (managed_vault / "local.md").write_text("# local\n")
        _run_git(managed_vault, "add", "local.md")
        _run_git(managed_vault, "commit", "-m", "local")
        (managed_vault / "folder").mkdir()
        (managed_vault / "folder" / "subject.md").write_text("# subject\nbody\n")

        arguments: dict[str, dict[str, Any]] = {
            "write": {"path": "folder/subject.md", "content": "replaced"},
            "edit": {
                "path": "folder/subject.md",
                "old_text": "body",
                "new_text": "edited",
            },
            "append": {"path": "folder/subject.md", "content": "more"},
            "delete": {"path": "folder/subject.md"},
            "rename": {
                "old_path": "folder/subject.md",
                "new_path": "folder/renamed.md",
            },
            "move_folder": {"old_dir": "folder", "new_dir": "moved"},
            "replace_text": {
                "pattern": "body",
                "replacement": "replaced",
                "paths": ["folder/subject.md"],
            },
        }

        server = make_server()
        async with Client(server) as client:
            await _strand_the_clone(client)
            current = _parse_tool_data(
                await client.call_tool("read", {"path": "folder/subject.md"})
            )
            arguments["write"]["if_match"] = current["etag"]
            if tool_name == "replace_text":
                dry_run = await client.call_tool(tool_name, arguments[tool_name])
                arguments[tool_name] |= {
                    "dry_run": False,
                    "plan": _parse_tool_data(dry_run)["plan"],
                }
            result = await client.call_tool(tool_name, arguments[tool_name])

        payload = _parse_tool_data(result)
        assert payload["remote"]["state"] == REMOTE_STATE_UNSYNCED


@pytest.mark.small
class TestAttachIsSafeOnAnyStore:
    """The helper answers for stores that cannot report health at all."""

    def test_a_store_that_cannot_report_health_adds_nothing(self) -> None:
        """``Vault`` accepts no git strategy at all, and library callers use that."""
        vault = cast("Vault", SimpleNamespace(_git_strategy=None))

        assert attach_remote_health(vault, {"path": "note.md"}) == {"path": "note.md"}


#: The pull outcomes that leave this copy unable to reconcile.
_STRANDING = ("blocked_by_unrecorded_changes", "not_combined", "unrelated_history")


def _after_a_pull(outcome: str) -> dict[str, Any]:
    """Return a write result on a store whose last pull ended in *outcome*."""
    tracker = SyncHealthTracker()
    tracker.pull_failed(outcome, "what the engine said")
    store = SimpleNamespace(sync_health=tracker.snapshot)
    return attach_remote_health(cast("Vault", SimpleNamespace(_git_strategy=store)), {})


@pytest.mark.small
class TestAPullOutcomeIsTheHealthWord:
    """A write result names the pull outcome; the log keeps the operator's word."""

    @pytest.mark.parametrize("outcome", _STRANDING)
    def test_a_stranding_pull_reports_its_outcome(
        self, outcome: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("ERROR", logger="markdown_vault_mcp.git.health"):
            data = _after_a_pull(outcome)
        since = data["remote"]["since"]

        assert list(data["remote"].items()) == [
            ("state", "unsynced"),
            ("reason", outcome),
            ("since", since),
            (
                "detail",
                f"This vault is not reaching its remote copy ({outcome}). "
                f"This has been so since {since}. Your content is recorded in "
                "this copy only and is not replicated — keep your own copy of "
                "anything written meanwhile.",
            ),
        ]
        assert [r.getMessage() for r in caplog.records] == [
            "git_remote_unsynced kind=pull reason=conflict_resolution_failed "
            "detail=writes_not_reaching_remote cause=what the engine said"
        ]

    @pytest.mark.parametrize(
        "outcome", sorted(set(get_args(PullOutcome)) - set(_STRANDING))
    )
    def test_any_other_outcome_adds_no_block(self, outcome: str) -> None:
        assert _after_a_pull(outcome) == {}


def _after_a_push(outcome: str) -> dict[str, Any]:
    """Return a write result on a store whose last push ended in *outcome*."""
    tracker = SyncHealthTracker()
    tracker.push_failed(outcome, "what the engine said")
    store = SimpleNamespace(sync_health=tracker.snapshot)
    return attach_remote_health(cast("Vault", SimpleNamespace(_git_strategy=store)), {})


@pytest.mark.small
class TestAPushOutcomeIsTheHealthWord:
    """A write result names the push outcome; the log keeps the operator's word."""

    @pytest.mark.parametrize(
        ("outcome", "log_reason"),
        [("failed", "push_failed"), ("remote_has_newer", "non_fast_forward")],
    )
    def test_a_stranding_push_reports_its_outcome(
        self, outcome: str, log_reason: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("ERROR", logger="markdown_vault_mcp.git.health"):
            data = _after_a_push(outcome)
        since = data["remote"]["since"]

        assert list(data["remote"].items()) == [
            ("state", "unsynced"),
            ("reason", outcome),
            ("since", since),
            (
                "detail",
                f"This vault is not reaching its remote copy ({outcome}). "
                f"This has been so since {since}. Your content is recorded in "
                "this copy only and is not replicated — keep your own copy of "
                "anything written meanwhile.",
            ),
        ]
        assert [r.getMessage() for r in caplog.records] == [
            f"git_remote_unsynced kind=push reason={log_reason} "
            "detail=writes_not_reaching_remote cause=what the engine said"
        ]

    @pytest.mark.parametrize(
        "outcome",
        [
            *sorted(set(get_args(PushOutcome)) - {"failed", "remote_has_newer"}),
            "push_failed",
            "non_fast_forward",
        ],
    )
    def test_any_other_word_adds_no_block(self, outcome: str) -> None:
        assert _after_a_push(outcome) == {}


@pytest.mark.small
class TestEveryWriteToolIsClassified:
    """A new write tool cannot quietly skip the signal (#1287)."""

    def test_the_registry_is_partitioned(self) -> None:
        """Every write-tagged tool either carries the key or is exempt on purpose.

        The three groups are the test's own bookkeeping; what makes this
        binding is that they must cover
        :data:`~markdown_vault_mcp._write_tools.WRITE_TOOL_NAMES` exactly, so
        adding a write tool forces a decision about it here.
        """
        classified = (*_DRIVEN, *_ATTACHING_NOT_DRIVEN, *_EXEMPT)

        assert len(classified) == len(set(classified))
        assert set(classified) == set(WRITE_TOOL_NAMES)
