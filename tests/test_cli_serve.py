"""What the serve command hands to the server it starts."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from markdown_vault_core.exceptions import ConfigurationError
from markdown_vault_mcp import cli

if TYPE_CHECKING:
    from collections.abc import Iterator
    from unittest.mock import MagicMock

pytestmark = pytest.mark.small


class _Started(NamedTuple):
    """The collaborators of one serve command, none of which starts anything."""

    make_server: MagicMock
    build_event_store: MagicMock
    run_http: MagicMock
    start_debugger: MagicMock


@pytest.fixture
def started() -> Iterator[_Started]:
    """Replace what serve builds and runs, and keep its real configuration."""
    with (
        patch("markdown_vault_mcp.server.make_server", autospec=True) as make_server,
        patch.object(cli, "build_event_store", autospec=True) as build_event_store,
        patch.object(cli, "run_http", autospec=True) as run_http,
        patch.object(cli, "maybe_start_debugpy", autospec=True) as start_debugger,
    ):
        yield _Started(make_server, build_event_store, run_http, start_debugger)


def test_http_serves_the_configured_server_at_the_configured_address(
    started: _Started, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One configuration reaches every part, so no two reads can differ (#609)."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_PORT", "9090")
    result = CliRunner().invoke(cli.app, ["serve", "--transport", "http"])
    assert result.exit_code == 0, result.output

    config = started.make_server.call_args.kwargs["config"]
    assert config.server.port == 9090
    started.make_server.assert_called_once_with(
        transport="http", config=config, http_path="/mcp", configure_logging=False
    )
    started.build_event_store.assert_called_once_with(config.server)
    assert started.build_event_store.call_args.args[0] is config.server

    server = started.make_server.return_value
    server.http_app.assert_called_once_with(
        path="/mcp", event_store=started.build_event_store.return_value
    )
    started.run_http.assert_called_once_with(
        server.http_app.return_value, config=config.server, host=None, port=None
    )
    assert started.run_http.call_args.kwargs["config"] is config.server
    server.run.assert_not_called()


def test_an_address_on_the_command_line_goes_to_the_http_server(
    started: _Started,
) -> None:
    result = CliRunner().invoke(
        cli.app,
        ["serve", "--transport", "http", "--host", "192.0.2.1", "--port", "0"],
    )
    assert result.exit_code == 0, result.output
    assert started.run_http.call_args.kwargs["host"] == "192.0.2.1"
    assert started.run_http.call_args.kwargs["port"] == 0


@pytest.mark.parametrize(
    ("environment", "options", "path"),
    [
        pytest.param("/from-env", [], "/from-env", id="environment"),
        pytest.param(
            "/from-env", ["--http-path", "/from-cli"], "/from-cli", id="option-wins"
        ),
        pytest.param("", ["--path", "/legacy"], "/legacy", id="old-option-name"),
        pytest.param("", ["--http-path", "vault/mcp/"], "/vault/mcp", id="normalised"),
    ],
)
def test_the_server_and_its_app_share_one_mount_path(
    started: _Started,
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    options: list[str],
    path: str,
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_HTTP_PATH", environment)
    result = CliRunner().invoke(cli.app, ["serve", "--transport", "http", *options])
    assert result.exit_code == 0, result.output
    assert started.make_server.call_args.kwargs["http_path"] == path
    http_app = started.make_server.return_value.http_app
    assert http_app.call_args.kwargs["path"] == path


@pytest.mark.parametrize(
    ("options", "transport"), [([], "stdio"), (["--transport", "sse"], "sse")]
)
def test_the_other_transports_run_the_server_itself(
    started: _Started, options: list[str], transport: str
) -> None:
    result = CliRunner().invoke(cli.app, ["serve", *options])
    assert result.exit_code == 0, result.output
    assert started.make_server.call_args.kwargs["transport"] == transport
    started.make_server.return_value.run.assert_called_once_with(transport=transport)
    started.build_event_store.assert_not_called()
    started.run_http.assert_not_called()


@pytest.mark.parametrize("refusing", ["make_server", "build_event_store"])
def test_a_configuration_error_is_one_line_and_starts_nothing(
    started: _Started, refusing: str
) -> None:
    """No traceback, and nothing on stdout, which stdio clients read (#1551)."""
    getattr(started, refusing).side_effect = ConfigurationError("PORT is not a number")
    result = CliRunner().invoke(cli.app, ["serve", "--transport", "http"])
    assert result.exit_code == 1
    assert result.stderr == "ERROR: configuration error: PORT is not a number\n"
    assert result.stdout == ""
    started.run_http.assert_not_called()


def test_a_debugger_can_attach_before_the_server_is_built(started: _Started) -> None:
    started.make_server.side_effect = ConfigurationError("refused")
    result = CliRunner().invoke(cli.app, ["serve"])
    assert result.exit_code == 1
    started.start_debugger.assert_called_once_with("MARKDOWN_VAULT_MCP")
