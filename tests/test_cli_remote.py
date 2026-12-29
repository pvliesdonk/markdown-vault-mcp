"""Reading from a server: what is asked, what is accepted, what a failure says."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from fastmcp import FastMCP
from fastmcp.tools import ToolResult
from mcp.types import ImageContent, TextContent
from typer.testing import CliRunner

from markdown_vault_mcp._cli_client import ClientError, ClientOptions, ClientSettings
from markdown_vault_mcp._cli_remote import RemoteReply, call_read, run_read
from markdown_vault_mcp.cli import app
from tests.fixtures.cli_http import answer_in_memory, serve_http

if TYPE_CHECKING:
    from collections.abc import Callable

HITS = [
    {
        "path": "remote.md",
        "title": "Remote note",
        "score": 1.0,
        "sections": [],
        "frontmatter": {},
        "search_type": "keyword",
    }
]
_SETTINGS = ClientSettings("https://example.com/mcp", token="secret-token")


def _text(*texts: str) -> ToolResult:
    """Return a reply that holds its data as text blocks only."""
    return ToolResult(content=[TextContent(type="text", text=text) for text in texts])


def _server(answer: Callable[[], Any], tool: str = "search") -> FastMCP:
    """Return a server whose one tool takes a query and gives *answer*'s result."""
    server = FastMCP("synthetic-vault")

    async def read(query: str) -> ToolResult:  # noqa: ARG001 -- synthetic tool schema
        result: ToolResult = answer()
        return result

    server.tool(read, name=tool)
    return server


@pytest.mark.small
class TestAReply:
    """What a server may answer, asked over the real MCP client in memory."""

    @pytest.mark.parametrize("as_text", [False, True])
    def test_remote_result_and_freshness(self, as_text: bool) -> None:
        def answer() -> ToolResult:
            if as_text:
                block = TextContent(type="text", text=json.dumps(HITS))
                return ToolResult(content=[block], meta={"index_stale": True})
            return ToolResult(
                structured_content={"result": HITS}, meta={"index_stale": True}
            )

        with answer_in_memory(_server(answer)):
            reply = call_read(_SETTINGS, "search", {"query": "x"})
        assert reply.data == HITS
        assert reply.meta["index_stale"] is True

    def test_only_an_envelope_is_unwrapped(self) -> None:
        # "result" beside another key is the payload's own.
        payload = {"result": 1, "notes": 3}
        server = _server(lambda: ToolResult(structured_content=payload), "stats")
        with answer_in_memory(server):
            assert call_read(_SETTINGS, "stats", {"query": "x"}).data == payload

    @pytest.mark.parametrize(
        ("result", "message"),
        [
            (_text("secret, not JSON"), "invalid JSON read payload"),
            (_text("[]", "[]"), "unsupported read payload"),
            (ToolResult(content=[]), "unsupported read payload"),
            (
                ToolResult(
                    content=[ImageContent(type="image", data="", mime_type="image/png")]
                ),
                "unsupported read payload",
            ),
            (
                ToolResult(structured_content={"result": [{"path": "secret.md"}]}),
                "invalid search payload",
            ),
        ],
        ids=["not-json", "two-blocks", "empty", "image", "not-a-hit"],
    )
    def test_an_unusable_reply_is_refused_without_showing_it(
        self, result: ToolResult, message: str
    ) -> None:
        with (
            answer_in_memory(_server(lambda: result)),
            pytest.raises(ClientError, match=message) as error,
        ):
            call_read(_SETTINGS, "search", {"query": "x"})
        assert error.value.code == 1
        assert "secret" not in str(error.value)

    def test_a_tool_that_failed_is_reported_without_its_text(self) -> None:
        def fail() -> ToolResult:
            raise ValueError("secret-server-detail")

        with (
            answer_in_memory(_server(fail)),
            pytest.raises(ClientError, match="Remote read failed") as error,
        ):
            call_read(_SETTINGS, "search", {"query": "x"})
        assert error.value.code == 1
        assert "secret" not in str(error.value)


def _caused_by(cause: BaseException) -> Exception:
    """Return an error with *cause* as its cause."""
    error = RuntimeError("secret")
    error.__cause__ = cause
    return error


def _loop() -> Exception:
    """Return a ``ValueError`` whose cause has that same error as its cause."""
    first = ValueError("secret")
    first.__cause__ = _caused_by(first)
    return first


@pytest.mark.small
class TestARefusal:
    """What stops a read before or while the server is asked."""

    @pytest.mark.parametrize(
        ("tool", "message"),
        [
            ("search", "the requested options; upgrade the server"),
            ("search_paths", "this read tool; upgrade the server"),
        ],
    )
    def test_what_the_server_does_not_offer_is_never_called(
        self, tool: str, message: str
    ) -> None:
        called: list[str] = []

        def answer() -> ToolResult:
            called.append(tool)
            return ToolResult(structured_content={"result": []})

        with (
            answer_in_memory(_server(answer)),
            pytest.raises(ClientError, match=message) as error,
        ):
            call_read(_SETTINGS, tool, {"query": "x", "filters": {"tags": "x"}})
        assert error.value.code == 1
        assert called == []

    def test_a_remote_read_needs_a_url(self) -> None:
        settings = ClientSettings(None)
        with pytest.raises(ClientError, match="require a server URL") as error:
            call_read(settings, "search", {})
        assert error.value.code == 2

    def test_without_the_extra_only_local_reads_work(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # None makes the import raise ImportError.
        monkeypatch.setitem(sys.modules, "fastmcp", None)
        with pytest.raises(ClientError, match=r"markdown-vault-mcp\[mcp\]"):
            call_read(_SETTINGS, "search", {"query": "x"})
        reply = run_read("search", {}, ClientOptions(local=True), lambda: HITS)
        assert reply == RemoteReply(HITS)

    @pytest.mark.parametrize(
        ("failure", "kind"),
        [
            (OSError("secret"), "OSError"),
            (
                ExceptionGroup("secret", [_caused_by(ConnectionRefusedError())]),
                "ConnectionRefusedError",
            ),
            (ExceptionGroup("secret", [ValueError(), KeyError()]), "ExceptionGroup"),
            (_loop(), "ValueError"),
        ],
        ids=["plain", "one-in-a-group", "several-in-a-group", "loop"],
    )
    def test_a_failed_connection_names_the_root_cause_and_hides_its_text(
        self, failure: BaseException, kind: str
    ) -> None:
        with (
            patch(
                "fastmcp.client.transports.StreamableHttpTransport",
                side_effect=failure,
            ),
            pytest.raises(ClientError, match=rf"connection failed \({kind}\)") as error,
        ):
            call_read(_SETTINGS, "search", {"query": "x"})
        assert error.value.code == 1
        assert "secret" not in str(error.value)


@pytest.mark.medium  # a real server on localhost, and a deadline on the event loop
def test_remote_deadline_bounds_slow_tool() -> None:
    server = FastMCP("slow-vault")

    @server.tool()
    async def search(query: str) -> list[dict[str, Any]]:  # noqa: ARG001 -- synthetic tool schema
        await asyncio.Event().wait()
        return []

    with serve_http(server.http_app()) as origin:
        settings = ClientSettings(origin + "/mcp", timeout=0.2)
        with pytest.raises(ClientError, match="timed out") as error:
            call_read(settings, "search", {"query": "x"})
    assert error.value.code == 1


@pytest.mark.medium  # a real server on localhost
def test_remote_search_uses_server_with_invalid_local_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = FastMCP("synthetic-vault")

    @server.tool()
    def search(
        query: str,
        limit: int = 10,
        mode: str = "keyword",
        folder: str | None = None,
    ) -> list[dict[str, Any]]:
        return (
            HITS[:limit]
            if query == "remote" and mode == "keyword" and folder is None
            else []
        )

    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", "/absent/local/vault")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_PROVIDER", "invalid-provider")
    with (
        serve_http(server.http_app(path="/proxy/vault")) as origin,
        patch(
            "markdown_vault_mcp.cli._build_vault",
            side_effect=AssertionError("local vault constructed"),
        ),
    ):
        result = CliRunner().invoke(
            app, ["search", "remote", "--server", origin + "/proxy/vault", "--json"]
        )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == HITS


@pytest.mark.medium  # a real server on localhost
def test_authenticated_transport_and_unauthorized_diagnostic() -> None:
    from starlette.responses import Response

    server = FastMCP("protected-vault")

    @server.tool()
    def search(query: str) -> list[dict[str, Any]]:
        return HITS if query else []

    application = server.http_app()

    async def protected(scope: Any, receive: Any, send: Any) -> None:
        if (
            scope["type"] == "http"
            and dict(scope["headers"]).get(b"authorization")
            != b"Bearer synthetic-secret"
        ):
            await Response(status_code=401)(scope, receive, send)
        else:
            await application(scope, receive, send)

    with serve_http(protected) as origin:
        assert (
            call_read(
                ClientSettings(origin + "/mcp", token="synthetic-secret"),
                "search",
                {"query": "x"},
            ).data
            == HITS
        )
        settings = ClientSettings(origin + "/mcp", token="wrong-secret")
        with pytest.raises(ClientError, match="bearer authentication") as error:
            call_read(settings, "search", {"query": "x"})
        assert "wrong-secret" not in str(error.value)
        assert re.search(r"failed \((?!ExceptionGroup)\w+\)", str(error.value))


@pytest.mark.medium  # a real server on localhost
def test_cross_origin_redirect_is_not_followed() -> None:
    from starlette.applications import Starlette
    from starlette.responses import RedirectResponse, Response
    from starlette.routing import Route

    received: list[Any] = []

    async def sink(request: Any) -> Response:
        received.append(request.headers)
        return Response(status_code=500)

    with serve_http(
        Starlette(routes=[Route("/capture", sink, methods=["GET", "POST"])])
    ) as target:

        async def redirect(_request: Any) -> RedirectResponse:
            return RedirectResponse(target + "/capture", status_code=307)

        with serve_http(
            Starlette(routes=[Route("/mcp", redirect, methods=["GET", "POST"])])
        ) as origin:
            settings = ClientSettings(origin + "/mcp", token="never-forward-secret")
            with pytest.raises(ClientError):
                call_read(settings, "search", {"query": "x"})
    assert received == []


@pytest.mark.medium  # a real server on localhost, and the CLI in a process of its own
def test_interrupt_closes_remote_command_with_exit_130() -> None:
    import signal
    import subprocess
    import sys
    import threading

    started = threading.Event()
    server = FastMCP("interrupted-vault")

    @server.tool()
    async def search(
        query: str, limit: int = 10, mode: str = "keyword", folder: str | None = None
    ) -> list[dict[str, Any]]:
        if query != "x" or limit != 10 or mode != "keyword" or folder is not None:
            return []
        started.set()
        await asyncio.sleep(30)
        return []

    with serve_http(server.http_app()) as origin:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "markdown_vault_mcp.cli",
                "search",
                "x",
                "--server",
                origin + "/mcp",
                "--json",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert started.wait(30), (
                process.poll(),
                process.communicate(timeout=1)
                if process.poll() is not None
                else "Child did not reach the MCP read",
            )
            process.send_signal(signal.SIGINT)
            stdout, stderr = process.communicate(timeout=10)
            assert process.returncode == 130, (stdout, stderr)
            assert "Traceback" not in stderr
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
