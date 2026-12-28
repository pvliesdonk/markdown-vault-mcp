"""The sync tool is offered only where a caller is how the vault syncs (#2506).

A vault with no managed remote has nothing for ``sync_now`` to do, and a
vault a push webhook delivers to synchronises without a caller.  Each row of
the first table is one deployment; the rest builds servers and reads the tool
listing a client receives.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from markdown_vault_mcp._server_wiring import sync_tool_withheld
from markdown_vault_mcp.config import ProjectConfig
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair

#: A signing token of the shape GitLab generates; the key is not a real one.
_GITLAB_SIGNING = "whsec_paWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaU="

_MANAGED = {"git_repo_url": "https://example.invalid/vault.git"}
_TOKEN_ONLY = {"git_token": "not-a-real-token"}
_GITHUB = {"github_webhook_secret": "not-a-real-secret"}
_GITLAB_SIGNED = {"gitlab_webhook_signing_token": _GITLAB_SIGNING}
_GITLAB_PLAIN = {"gitlab_webhook_secret_token": "not-a-real-secret"}
_PULL_OFF = {"git_pull_interval_s": 0}
_PULL_ON = {"git_pull_interval_s": 600}


@pytest.mark.small
@pytest.mark.parametrize(
    ("settings", "transport", "withheld"),
    [
        pytest.param({}, "stdio", "no_managed_remote", id="no-remote"),
        pytest.param({}, "http", "no_managed_remote", id="no-remote-http"),
        pytest.param(_GITHUB, "http", "no_managed_remote", id="no-remote-webhook"),
        pytest.param(
            _TOKEN_ONLY | _GITHUB, "http", "no_managed_remote", id="token-only-webhook"
        ),
        pytest.param(_MANAGED | _PULL_OFF, "stdio", None, id="managed-no-pull-stdio"),
        pytest.param(_MANAGED | _PULL_ON, "stdio", None, id="managed-pull-stdio"),
        pytest.param(_MANAGED | _PULL_OFF, "http", None, id="managed-no-pull-http"),
        pytest.param(_MANAGED | _PULL_ON, "http", None, id="managed-pull-only-http"),
        pytest.param(_MANAGED | _PULL_ON, "sse", None, id="managed-pull-only-sse"),
        pytest.param(_MANAGED | _GITHUB, "stdio", None, id="webhook-inert-on-stdio"),
        pytest.param(
            _MANAGED | _GITHUB | _PULL_ON,
            "http",
            "webhook_delivers",
            id="github-and-pull",
        ),
        pytest.param(
            _MANAGED | _GITHUB | _PULL_OFF, "http", "webhook_delivers", id="github-only"
        ),
        pytest.param(_MANAGED | _GITHUB, "sse", "webhook_delivers", id="github-sse"),
        pytest.param(
            _MANAGED | _GITLAB_SIGNED, "http", "webhook_delivers", id="gitlab-signed"
        ),
        pytest.param(
            _MANAGED | _GITLAB_PLAIN, "http", "webhook_delivers", id="gitlab-plain"
        ),
    ],
)
def test_the_tool_is_withheld_where_no_caller_syncs_the_vault(
    absent_dir: Path, settings: dict[str, Any], transport: str, withheld: str | None
) -> None:
    config = ProjectConfig(source_dir=absent_dir, **settings)

    assert sync_tool_withheld(config, transport) == withheld


@pytest.fixture
def deploy(
    _clear_env: None, vault_path: Path, monkeypatch: pytest.MonkeyPatch
) -> pytest.MonkeyPatch:
    """A writable vault; the test adds the settings of its deployment."""
    _set(monkeypatch, {"source_dir": str(vault_path), "read_only": "false"})
    return monkeypatch


def _set(deploy: pytest.MonkeyPatch, settings: dict[str, str]) -> None:
    for name, value in settings.items():
        deploy.setenv(f"MARKDOWN_VAULT_MCP_{name.upper()}", value)


async def _offered(transport: str) -> set[str]:
    """Return the tool names a client of this deployment is offered."""
    return {tool.name for tool in await make_server(transport=transport).list_tools()}


# Medium: building a whole server takes longer than a small test may.
@pytest.mark.medium
class TestTheToolListing:
    """The server offers the tool by that answer, beside its other rules."""

    @pytest.mark.parametrize(
        ("settings", "transport", "withheld"),
        [
            pytest.param({}, "stdio", "no_managed_remote", id="no-remote"),
            pytest.param(_MANAGED, "http", None, id="managed"),
            pytest.param(_MANAGED | _GITHUB, "http", "webhook_delivers", id="webhook"),
            pytest.param(_MANAGED | _GITHUB, "stdio", None, id="webhook-inert"),
        ],
    )
    async def test_the_listing_and_the_startup_line_follow_the_answer(
        self,
        deploy: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        settings: dict[str, str],
        transport: str,
        withheld: str | None,
    ) -> None:
        _set(deploy, settings)

        with caplog.at_level(logging.INFO, logger="markdown_vault_mcp._server_wiring"):
            offered = await _offered(transport)

        assert ("sync_now" in offered) is (withheld is None)
        assert {"read", "write", "get_history"} <= offered
        # The tool's old name is not kept beside the new one.
        assert "git_sync" not in offered
        lines = [
            record.getMessage()
            for record in caplog.records
            if record.msg.startswith("sync_tool_not_offered")
        ]
        assert lines == (
            []
            if withheld is None
            else [f"sync_tool_not_offered tools=sync_now reason={withheld}"]
        )

    @pytest.mark.parametrize(
        ("settings", "transport"),
        [
            pytest.param(_MANAGED | _GITHUB, "http", id="webhook"),
            pytest.param({}, "stdio", id="no-remote"),
        ],
    )
    async def test_an_allow_list_does_not_bring_the_tool_back(
        self, deploy: pytest.MonkeyPatch, settings: dict[str, str], transport: str
    ) -> None:
        """Naming the tool in ``TOOLS_ALLOW`` offers the other names only."""
        _set(deploy, settings | {"tools_allow": "sync_now,read"})

        assert await _offered(transport) == {"read"}

    async def test_an_allow_list_still_offers_the_tool_where_a_caller_syncs(
        self, deploy: pytest.MonkeyPatch
    ) -> None:
        """The allow-list narrows a deployment that offers the tool; it keeps it."""
        _set(deploy, _MANAGED | {"tools_allow": "sync_now,read"})

        assert await _offered("http") == {"read", "sync_now"}

    async def test_a_read_only_vault_hides_the_tool_where_it_would_be_offered(
        self, deploy: pytest.MonkeyPatch
    ) -> None:
        """The write pass still hides it: the two rules compose."""
        _set(deploy, _MANAGED | {"read_only": "true"})

        assert "sync_now" not in await _offered("http")

    async def test_a_call_on_a_webhook_vault_ends_as_an_unknown_tool(
        self, git_repo_pair: GitRepoPair, deploy: pytest.MonkeyPatch
    ) -> None:
        """The tool is not there to call, whatever the operator's allow-list says."""
        _set(
            deploy,
            _GITHUB
            | {
                "git_pull_interval_s": "0",
                "source_dir": str(git_repo_pair.local_path),
                "git_repo_url": str(git_repo_pair.remote_path),
                "tools_allow": "sync_now,read",
            },
        )

        async with Client(make_server(transport="http")) as client:
            with pytest.raises(ToolError) as refusal:
                await client.call_tool("sync_now", {"direction": "pull"})

        assert str(refusal.value) == "Unknown tool: 'sync_now'"
