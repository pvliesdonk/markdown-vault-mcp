"""When the server opens a port for a remote debugger, and what can go wrong.

``debugpy`` itself is replaced throughout: to have it listen is the behaviour,
and it cannot be made to stop again. That ``serve`` asks for the debugger is in
``test_cli_serve.py``. Where a message names a variable, the prefix is given with
the underscore that callers may leave on it.
"""

from __future__ import annotations

import logging
import sys
from unittest.mock import Mock, call

import pytest

from markdown_vault_mcp import _debug
from markdown_vault_mcp._debug import maybe_start_debugpy

pytestmark = pytest.mark.small

LISTEN = call.listen(("0.0.0.0", 5678))  # noqa: S104, RUF100 - The address asked for; S104 is gate-only.
WAIT = call.wait_for_client()


@pytest.fixture
def debugpy(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> Mock:
    """The package as the server finds it, in a process without a debugger yet.

    Warnings are captured whatever level the package's logger was left at; a
    test that looks for more asks for it.
    """
    caplog.set_level(logging.WARNING, logger="markdown_vault_mcp")
    package = Mock(spec=["listen", "wait_for_client"])
    monkeypatch.setitem(sys.modules, "debugpy", package)
    monkeypatch.setattr(_debug, "_started", False)
    return package


def _logged(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    return [(record.levelname, record.getMessage()) for record in caplog.records]


@pytest.mark.parametrize("port", [None, "   ", "0", "-0"])
def test_no_port_means_no_debugger(
    debugpy: Mock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    port: str | None,
) -> None:
    """Nor a word in the log: this is how nearly every server runs.

    A port under the name that other tools read as well does not count, for
    whoever reaches the debugger can run any code.
    """
    monkeypatch.setenv("DEBUG_PORT", "5678")
    monkeypatch.setenv("DEBUG_WAIT", "true")
    if port is not None:
        monkeypatch.setenv("MY_APP_DEBUG_PORT", port)
    with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
        maybe_start_debugpy("MY_APP")
    assert debugpy.mock_calls == []
    assert _logged(caplog) == []


@pytest.mark.parametrize("port", ["not-a-number", "-1", "65536"])
def test_a_port_that_cannot_be_is_reported(
    debugpy: Mock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    port: str,
) -> None:
    monkeypatch.setenv("MY_APP_DEBUG_PORT", port)
    maybe_start_debugpy("MY_APP_")
    assert debugpy.mock_calls == []
    [(level, message)] = _logged(caplog)
    assert level == "WARNING"
    assert "MY_APP_DEBUG_PORT" in message


def test_without_debugpy_the_log_says_how_to_install_it(
    debugpy: Mock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setitem(sys.modules, "debugpy", None)
    monkeypatch.setenv("MY_APP_DEBUG_PORT", "5678")
    maybe_start_debugpy("MY_APP_")
    assert debugpy.mock_calls == []
    assert _logged(caplog) == [
        (
            "WARNING",
            "debugpy_not_installed env_var=MY_APP_DEBUG_PORT port=5678 action="
            "pip install 'markdown-vault-mcp[debug]' or uv add debugpy",
        )
    ]


@pytest.mark.parametrize("wait", [None, "false"])
def test_the_server_goes_on_while_the_debugger_listens(
    debugpy: Mock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    wait: str | None,
) -> None:
    monkeypatch.setenv("MY_APP_DEBUG_PORT", "5678")
    if wait is not None:
        monkeypatch.setenv("MY_APP_DEBUG_WAIT", wait)
    with caplog.at_level(logging.INFO, logger="markdown_vault_mcp"):
        maybe_start_debugpy("MY_APP")
    assert debugpy.mock_calls == [LISTEN]
    assert _logged(caplog) == [
        ("INFO", "debugpy_listening address=0.0.0.0 port=5678"),
    ]


def test_the_server_can_wait_for_the_debugger(
    debugpy: Mock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The log says what it waits for, or it would seem to hang."""
    monkeypatch.setenv("MY_APP_DEBUG_PORT", "5678")
    monkeypatch.setenv("MY_APP_DEBUG_WAIT", "true")
    with caplog.at_level(logging.INFO, logger="markdown_vault_mcp"):
        maybe_start_debugpy("MY_APP_")
    assert debugpy.mock_calls == [LISTEN, WAIT]
    assert _logged(caplog) == [
        ("INFO", "debugpy_listening address=0.0.0.0 port=5678"),
        ("INFO", "debugpy_wait_enabled env_var=MY_APP_DEBUG_WAIT blocking=true"),
        ("INFO", "debugpy_attached"),
    ]


def test_a_debugger_that_listens_is_not_started_again(
    debugpy: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MY_APP_DEBUG_PORT", "5678")
    maybe_start_debugpy("MY_APP")
    maybe_start_debugpy("MY_APP")
    assert debugpy.mock_calls == [LISTEN]


def test_a_port_that_is_taken_can_be_tried_again(
    debugpy: Mock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The server goes on without the debugger, whatever the error is."""
    monkeypatch.setenv("MY_APP_DEBUG_PORT", "5678")
    monkeypatch.setenv("MY_APP_DEBUG_WAIT", "true")
    debugpy.listen.side_effect = [RuntimeError("address in use"), None]
    maybe_start_debugpy("MY_APP")
    assert debugpy.mock_calls == [LISTEN]
    assert _logged(caplog) == [
        (
            "WARNING",
            "debugpy_listen_failed port=5678 error=address in use "
            "consequence=continuing without remote debugger",
        )
    ]
    maybe_start_debugpy("MY_APP")
    assert debugpy.mock_calls == [LISTEN, LISTEN, WAIT]


def test_a_wait_that_fails_leaves_the_debugger_listening(
    debugpy: Mock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The server goes on, and does not listen a second time."""
    monkeypatch.setenv("MY_APP_DEBUG_PORT", "5678")
    monkeypatch.setenv("MY_APP_DEBUG_WAIT", "true")
    debugpy.wait_for_client.side_effect = RuntimeError("connection lost")
    maybe_start_debugpy("MY_APP")
    maybe_start_debugpy("MY_APP")
    assert debugpy.mock_calls == [LISTEN, WAIT]
    assert _logged(caplog) == [
        (
            "WARNING",
            "debugpy_wait_for_client_failed port=5678 error=connection lost "
            "consequence=listener still up on 0.0.0.0; IDE can attach manually",
        )
    ]


def test_ctrl_c_ends_the_wait_with_the_server(
    debugpy: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MY_APP_DEBUG_PORT", "5678")
    monkeypatch.setenv("MY_APP_DEBUG_WAIT", "true")
    debugpy.wait_for_client.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        maybe_start_debugpy("MY_APP")
    assert debugpy.mock_calls == [LISTEN, WAIT]
