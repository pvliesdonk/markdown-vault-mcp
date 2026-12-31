"""How ``make_server`` puts the server together, and what a session starts.

What each part does is tested with that part: signing in in
``test_build_auth.py`` and ``test_auth_builders.py``, the instructions in
``test_instructions.py``, the tools in ``test_tool_surface.py``, the start of
the vault in ``test_service_startup.py``.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client
from fastmcp.server.auth import StaticTokenVerifier

from markdown_vault_core.exceptions import ConfigurationError
from markdown_vault_mcp import server as server_module
from markdown_vault_mcp._icons import _SERVER_ICON
from markdown_vault_mcp._request_logging import RequestLoggingMiddleware
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.domain import get_vault_singleton
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from fastmcp import FastMCP

pytestmark = [
    # Every server here is a whole one, with its key-value store.
    pytest.mark.medium,
    # Making one sets up logging.
    pytest.mark.usefixtures("restore_logging_topology"),
]

VERSION = version("markdown-vault-mcp")


def _logged(caplog: pytest.LogCaptureFixture, event: str) -> list[tuple[str, str]]:
    """The level and the text of each *event*."""
    return [
        (record.levelname, record.getMessage())
        for record in caplog.records
        if record.getMessage().startswith(event)
    ]


@pytest.mark.usefixtures("_mcp_env")
class TestSigningIn:
    """The server asks for the sign-in its settings name, and says which."""

    def test_a_token_is_asked_for_over_http(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BEARER_TOKEN", "secret")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SERVER_NAME", "my-vault")
        server = make_server(transport="http")
        assert isinstance(server.auth, StaticTokenVerifier)
        assert _logged(caplog, "server_configured") == [
            (
                "INFO",
                f"server_configured version={VERSION} name=my-vault "
                "transport=http auth=bearer-single",
            )
        ]
        assert _logged(caplog, "auth_configured_but_stdio") == []

    def test_over_stdio_it_says_that_the_token_is_not_asked_for(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BEARER_TOKEN", "secret")
        make_server(transport="stdio")
        assert _logged(caplog, "auth_configured_but_stdio") == [
            (
                "WARNING",
                "auth_configured_but_stdio_skips_enforcement mode=bearer-single",
            )
        ]

    @pytest.mark.parametrize("mode", ["", "multi"])
    def test_without_one_the_server_is_open(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        mode: str,
    ) -> None:
        """It says so too when the settings name a mode and nothing to use in it."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_AUTH_MODE", mode)
        server = make_server()
        assert server.auth is None
        ((_, line),) = _logged(caplog, "server_configured")
        assert line.endswith("transport=stdio auth=none")
        assert _logged(caplog, "auth_configured_but_stdio") == []


def test_a_version_that_cannot_be_read_is_logged_as_unknown(
    _mcp_env: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def not_installed(name: str) -> str:
        raise PackageNotFoundError(name)

    monkeypatch.setattr(server_module, "_pkg_version", not_installed)
    make_server()
    ((_, line),) = _logged(caplog, "server_configured")
    assert "version=unknown" in line


@pytest.mark.parametrize(
    ("settings", "said"),
    [
        ({}, "mode=read-write vault={vault} embeddings=disabled"),
        (
            {"READ_ONLY": "true", "EMBEDDING_PROVIDER": "openai"},
            "mode=read-only vault={vault} embeddings=configured",
        ),
        (
            {"EMBEDDINGS_PATH": "/state/embeddings"},
            "mode=read-write vault={vault} embeddings=configured",
        ),
    ],
    ids=["as-shipped", "read-only-with-a-provider", "with-a-vector-store"],
)
def test_the_vault_it_will_serve_is_logged(
    _mcp_env: None,
    vault_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    settings: dict[str, str],
    said: str,
) -> None:
    for name, value in settings.items():
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{name}", value)
    make_server()
    assert _logged(caplog, "vault_startup") == [
        ("INFO", "vault_startup " + said.format(vault=vault_path))
    ]


@pytest.mark.usefixtures("_mcp_env")
def test_the_server_has_an_icon() -> None:
    """FastMCP takes it only in the constructor, so it is set past its API."""
    assert _SERVER_ICON
    assert make_server().icons == _SERVER_ICON


@pytest.mark.usefixtures("_mcp_env")
@pytest.mark.parametrize(("level", "traceback"), [("INFO", False), ("DEBUG", True)])
def test_requests_are_logged_once_at_the_configured_level(
    monkeypatch: pytest.MonkeyPatch, level: str, traceback: bool
) -> None:
    """The level is set before the middleware looks at it."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_LOG_LEVEL", level)
    (requests,) = [
        middleware
        for middleware in make_server().middleware
        if isinstance(middleware, RequestLoggingMiddleware)
    ]
    assert requests.include_traceback is traceback


def _route_paths(server: FastMCP) -> set[str]:
    return {r.path for r in server._additional_http_routes}


@pytest.mark.usefixtures("_mcp_env")
class TestWebhookWiring:
    """The server mounts the webhook routes its settings and transport allow.

    Which credential mounts which route, and what is said about one that does
    little, is in ``test_webhooks.py``.
    """

    @pytest.mark.parametrize(
        ("transport", "mounted"),
        [("http", {"/github-webhook", "/gitlab-webhook"}), ("stdio", set())],
    )
    def test_both_hosts_mount_side_by_side_over_http_only(
        self, monkeypatch: pytest.MonkeyPatch, transport: str, mounted: set[str]
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET", "gh")
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN",
            "whsec_paWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaU=",
        )
        paths = _route_paths(make_server(transport=transport))
        assert {path for path in paths if path.endswith("-webhook")} == mounted

    def test_a_signing_token_that_holds_no_key_fails_startup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An error at once, not a 401 for every delivery."""
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN", "whsec_not base64!!"
        )
        with pytest.raises(ConfigurationError, match="signing token"):
            make_server(transport="http")


def _config(folder: Path) -> ProjectConfig:
    """A vault in *folder* that a webhook reports changes to."""
    folder.mkdir()
    return ProjectConfig(source_dir=folder, github_webhook_secret="s3cret")


async def test_each_session_serves_the_vault_its_server_was_made_for(
    tmp_path: Path,
) -> None:
    """Not the one of a server made later, and only while a session runs."""
    server = make_server(config=_config(tmp_path / "first"))
    make_server(config=_config(tmp_path / "second"))
    for _ in range(2):
        async with Client(server):
            assert get_vault_singleton().source_dir == tmp_path / "first"
        with pytest.raises(RuntimeError, match="not initialised"):
            get_vault_singleton()


@pytest.mark.parametrize(
    ("transport", "said"),
    [
        ("stdio", "file_watcher_watching"),
        ("http", "file_watcher_disabled reason=other_cadence_source_active"),
    ],
)
async def test_the_files_are_watched_where_no_webhook_can_arrive(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, transport: str, said: str
) -> None:
    """In each session: a second one starts the vault again (#1263)."""
    server = make_server(transport=transport, config=_config(tmp_path / "vault"))
    for _ in range(2):
        caplog.clear()
        async with Client(server):
            pass
        ((_, line),) = [
            *_logged(caplog, "file_watcher_watching"),
            *_logged(caplog, "file_watcher_disabled"),
        ]
        assert line.startswith(said)
