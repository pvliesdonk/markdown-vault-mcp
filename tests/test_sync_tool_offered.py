"""The sync tool is offered only where a caller is how the vault syncs (#2506).

A vault with no managed remote has nothing for ``sync_now`` to do, and a
vault a push webhook delivers to synchronises without a caller.  Each row of
the table below is one deployment, read through the tool listing a client
receives.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from markdown_vault_mcp._server_wiring import sync_tool_withheld
from markdown_vault_mcp.config import ProjectConfig
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair

_PREFIX = "MARKDOWN_VAULT_MCP_"
#: A signing token of the shape GitLab generates; the key is not a real one.
_GITLAB_SIGNING = "whsec_paWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaU="

_MANAGED = {"GIT_REPO_URL": "https://example.invalid/vault.git"}
_TOKEN_ONLY = {"GIT_TOKEN": "not-a-real-token"}
_GITHUB = {"GITHUB_WEBHOOK_SECRET": "not-a-real-secret"}
_GITLAB_SIGNED = {"GITLAB_WEBHOOK_SIGNING_TOKEN": _GITLAB_SIGNING}
_GITLAB_PLAIN = {"GITLAB_WEBHOOK_SECRET_TOKEN": "not-a-real-secret"}
_PULL_OFF = {"GIT_PULL_INTERVAL_S": "0"}
_PULL_ON = {"GIT_PULL_INTERVAL_S": "600"}

#: Each deployment: its settings, its transport, and why the tool is withheld
#: (``None`` where it is offered).
_DEPLOYMENTS = [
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
    pytest.param(
        _MANAGED | _GITHUB | _PULL_ON, "stdio", None, id="webhook-inert-on-stdio"
    ),
    pytest.param(
        _MANAGED | _GITHUB | _PULL_ON, "http", "webhook_delivers", id="github-and-pull"
    ),
    pytest.param(
        _MANAGED | _GITHUB | _PULL_OFF, "http", "webhook_delivers", id="github-only"
    ),
    pytest.param(
        _MANAGED | _GITHUB | _PULL_ON, "sse", "webhook_delivers", id="github-sse"
    ),
    pytest.param(
        _MANAGED | _GITLAB_SIGNED | _PULL_ON,
        "http",
        "webhook_delivers",
        id="gitlab-signed",
    ),
    pytest.param(
        _MANAGED | _GITLAB_PLAIN | _PULL_ON,
        "http",
        "webhook_delivers",
        id="gitlab-plain",
    ),
]


@pytest.fixture
def deploy(
    _clear_env: None, vault_path: Path, monkeypatch: pytest.MonkeyPatch
) -> pytest.MonkeyPatch:
    """A writable vault; the test adds the settings of its deployment."""
    monkeypatch.setenv(f"{_PREFIX}SOURCE_DIR", str(vault_path))
    monkeypatch.setenv(f"{_PREFIX}READ_ONLY", "false")
    return monkeypatch


def _set(deploy: pytest.MonkeyPatch, settings: dict[str, str]) -> None:
    for name, value in settings.items():
        deploy.setenv(f"{_PREFIX}{name}", value)


async def _offered(transport: str) -> set[str]:
    """Return the tool names a client of this deployment is offered."""
    return {tool.name for tool in await make_server(transport=transport).list_tools()}


@pytest.mark.parametrize(("settings", "transport", "withheld"), _DEPLOYMENTS)
async def test_the_tool_is_offered_only_where_a_caller_syncs_the_vault(
    deploy: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    settings: dict[str, str],
    transport: str,
    withheld: str | None,
) -> None:
    """The listing, the predicate and the startup line agree on every row."""
    _set(deploy, settings)

    with caplog.at_level(logging.INFO, logger="markdown_vault_mcp._server_wiring"):
        offered = await _offered(transport)

    assert ("sync_now" in offered) is (withheld is None)
    assert {"read", "write", "get_history"} <= offered
    assert sync_tool_withheld(ProjectConfig.from_env(), transport) == withheld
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
    deploy: pytest.MonkeyPatch, settings: dict[str, str], transport: str
) -> None:
    """Naming the tool in ``TOOLS_ALLOW`` offers the other names only."""
    _set(deploy, settings | {"TOOLS_ALLOW": "sync_now,read"})

    assert await _offered(transport) == {"read"}


async def test_an_allow_list_still_offers_the_tool_where_a_caller_syncs(
    deploy: pytest.MonkeyPatch,
) -> None:
    """The allow-list narrows a deployment that offers the tool; it keeps it."""
    _set(deploy, _MANAGED | {"TOOLS_ALLOW": "sync_now,read"})

    assert await _offered("http") == {"read", "sync_now"}


async def test_a_read_only_vault_hides_the_tool_where_it_would_be_offered(
    deploy: pytest.MonkeyPatch,
) -> None:
    """The write pass still hides it: the two rules compose."""
    _set(deploy, _MANAGED | {"READ_ONLY": "true"})

    assert "sync_now" not in await _offered("http")


async def test_a_call_on_a_webhook_vault_ends_as_an_unknown_tool(
    git_repo_pair: GitRepoPair, deploy: pytest.MonkeyPatch
) -> None:
    """The tool is not there to call, whatever the operator's allow-list says."""
    _set(
        deploy,
        _GITHUB
        | _PULL_OFF
        | {
            "SOURCE_DIR": str(git_repo_pair.local_path),
            "GIT_REPO_URL": str(git_repo_pair.remote_path),
            "TOOLS_ALLOW": "sync_now,read",
        },
    )

    async with Client(make_server(transport="http")) as client:
        with pytest.raises(ToolError) as refusal:
            await client.call_tool("sync_now", {"direction": "pull"})

    assert str(refusal.value) == "Unknown tool: 'sync_now'"
