"""MCP servers for CLI reads, over real loopback HTTP or in memory."""

from __future__ import annotations

import socket
import sys
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
import uvicorn
from fastmcp.client.transports import FastMCPTransport

from tests.fixtures.logging import preserve_logging_topology
from tests.fixtures.uvicorn_server import AnnouncedServer

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastmcp import FastMCP


@contextmanager
def serve_http(app: Any) -> Iterator[str]:
    """Serve an ASGI app on an OS-selected loopback port, then stop it.

    Args:
        app: ASGI application, including its lifecycle.

    Yields:
        Loopback HTTP origin.
    """
    # The server's own logging setup must not outlive it (#2276).
    with preserve_logging_topology(), socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = AnnouncedServer(
            # log_config=None, as run_http pins: uvicorn's default dictConfig
            # would leave uvicorn.access non-propagating for later tests.
            uvicorn.Config(app, log_config=None, log_level="critical", lifespan="on")
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            if not server.wait_until_started():
                raise RuntimeError("Synthetic MCP server failed to start")
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive(), "Synthetic MCP server did not shut down"


@contextmanager
def answer_in_memory(server: FastMCP) -> Iterator[None]:
    """Let *server* answer every remote CLI read, whatever URL it names.

    The read's own MCP client talks to it without a socket. The CLI builds its
    HTTP transport itself, so this replaces the class it builds.

    Args:
        server: Server to answer. Its tools must be ``async``: FastMCP runs any
            other tool on a thread, which a small test may not start.
    """

    def connect(_url: str, **_options: Any) -> FastMCPTransport:
        return FastMCPTransport(server)

    with patch("fastmcp.client.transports.StreamableHttpTransport", connect):
        yield


@pytest.fixture(autouse=True)
def cli_client_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent test commands from discovering a developer's hosted profile."""
    for name in ("SERVER_URL", "CLIENT_CONFIG", "CLIENT_TOKEN"):
        monkeypatch.delenv(f"MARKDOWN_VAULT_MCP_{name}", raising=False)
    # No such folder. It lies where the size guard lets a small test look.
    monkeypatch.setenv("XDG_CONFIG_HOME", f"{sys.prefix}/no-client-profile")
