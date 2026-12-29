"""The request lines of the HTTP client libraries stay out of the default log (#792)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
import typer
from typer.testing import CliRunner

from markdown_vault_mcp import cli
from markdown_vault_mcp._http_logging import quiet_http_loggers
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.server import make_server

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.usefixtures("restore_logging_topology")

_LIBRARIES = ("httpx", "httpcore")


def _show_request_lines(shown: bool) -> None:
    """Set the two loggers so that only the code under test can change the answer."""
    for name in _LIBRARIES:
        logging.getLogger(name).setLevel(logging.INFO if shown else logging.ERROR)


def _request_lines_shown() -> list[bool]:
    return [logging.getLogger(name).isEnabledFor(logging.INFO) for name in _LIBRARIES]


@pytest.mark.small
@pytest.mark.parametrize(
    ("level", "shown"), [(logging.INFO, False), (logging.DEBUG, True)]
)
def test_request_lines_show_only_at_debug(level: int, shown: bool) -> None:
    logging.getLogger().setLevel(level)
    _show_request_lines(not shown)
    quiet_http_loggers()
    assert _request_lines_shown() == [shown, shown]


def _request_lines_while_building(*arguments: str) -> list[bool]:
    """Run a command up to where it builds its vault; what shows at that moment."""
    seen: list[list[bool]] = []

    def build(*_args: Any, **_options: Any) -> None:
        seen.append(_request_lines_shown())
        raise typer.Exit

    with patch.object(cli, "_build_vault", side_effect=build, autospec=True):
        result = CliRunner().invoke(cli.app, arguments)
    assert result.exit_code == 0, result.output
    (shown,) = seen
    return shown


@pytest.mark.small
@pytest.mark.parametrize(
    "command",
    [
        "search needle",
        "admin index",
        "admin reindex",
        "admin embeddings import --from numpy",
    ],
)
def test_a_command_quiets_them_before_it_builds_its_vault(command: str) -> None:
    """Building the vault may already ask an embedding provider over HTTP."""
    _show_request_lines(True)
    assert _request_lines_while_building(*command.split()) == [False, False]


@pytest.mark.small
def test_a_verbose_command_shows_them() -> None:
    _show_request_lines(False)
    assert _request_lines_while_building("-v", "admin", "index") == [True, True]


@pytest.mark.medium  # builds a whole server, which takes longer than a small test may
def test_a_server_quiets_them_for_a_caller_that_set_up_its_own_logging(
    absent_dir: Path,
) -> None:
    logging.getLogger().setLevel(logging.INFO)
    _show_request_lines(True)
    make_server(config=ProjectConfig(source_dir=absent_dir), configure_logging=False)
    assert _request_lines_shown() == [False, False]
