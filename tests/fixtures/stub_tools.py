"""The MCP tools over a stub vault, called through a real client.

A tool turns its arguments into calls on the vault and shapes the answer. The
tools here are the registered ones, behind the real protocol; the vault is a
stub, so that a test of a tool reads no file and starts no thread.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, NamedTuple
from unittest.mock import Mock, create_autospec

# FastMCP imports this at the first listing of tools, and it opens a socket.
import jsonref  # noqa: F401
import pytest
from fastmcp import Client, FastMCP

from markdown_vault_core.facets.graph import GraphFacet
from markdown_vault_core.facets.index import IndexFacet
from markdown_vault_core.facets.reader import ReaderFacet
from markdown_vault_core.facets.summarize import SummarizeFacet
from markdown_vault_core.facets.writer import WriterFacet
from markdown_vault_core.vault import Vault
from markdown_vault_mcp._jobs import build_jobs
from markdown_vault_mcp._server_apps import _APP_URI, _app_tool_meta
from markdown_vault_mcp._tools import summarize
from markdown_vault_mcp._tools.index import register_index_jobs
from markdown_vault_mcp._vault_app_tools import register_vault_app_tools
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections import JobsConfig
from markdown_vault_mcp.config_sections.server import ServerConfig
from markdown_vault_mcp.prompts import register_domain_prompts
from markdown_vault_mcp.resources import register_resources
from markdown_vault_mcp.tools import register_tools
from tests.fixtures.paths import ABSENT_DIR

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from fastmcp.client.client import CallToolResult
    from mcp.types import ReadResourceResult


class _InlineExecutor(ThreadPoolExecutor):
    """Runs what ``asyncio.to_thread`` hands it at once, on the caller's thread."""

    def submit(
        self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> Future[Any]:
        future: Future[Any] = Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as exc:
            future.set_exception(exc)
        return future


class _NoTasksServer(FastMCP):
    """Registers a tool that may run as a task as one that always runs at once.

    A server with such a tool runs a task worker, which takes seconds to stop.
    """

    def tool(self, *args: Any, **kwargs: Any) -> Any:
        kwargs.pop("task", None)
        return super().tool(*args, **kwargs)


class StubTools(NamedTuple):
    """The registered tools, resources and prompts, and what they answer from.

    *service* holds the stub vault and the server's configuration, which
    :meth:`configure` changes.
    """

    server: FastMCP
    vault: Mock
    service: SimpleNamespace

    def configure(self, **changes: Any) -> None:
        """Change fields of the server's configuration for this test."""
        self.service.config = replace(self.service.config, **changes)

    async def call(self, tool: str, **arguments: Any) -> CallToolResult:
        """Call *tool* as a client does; an error is a result, not an exception."""
        async with Client(self.server) as client:
            return await client.call_tool(tool, arguments, raise_on_error=False)

    async def read(self, uri: str) -> ReadResourceResult:
        """Read the resource at *uri* as a client does; an error is an exception."""
        async with Client(self.server) as client:
            return await client.read_resource_mcp(uri)

    async def prompt(self, name: str, **arguments: str) -> str:
        """Ask for the text of a prompt as a client does."""
        async with Client(self.server) as client:
            [message] = (await client.get_prompt(name, arguments)).messages
        return message.content.text  # type: ignore[union-attr]


@pytest.fixture(scope="session")
def _tool_server() -> tuple[FastMCP, SimpleNamespace]:
    """The tools and resources, registered once, and what each test sets."""
    service = SimpleNamespace(vault=None, config=None)

    @asynccontextmanager
    async def lifespan(_: FastMCP) -> AsyncIterator[dict[str, Any]]:
        asyncio.get_running_loop().set_default_executor(_InlineExecutor())
        yield {"service": service}

    server = _NoTasksServer("stub", lifespan=lifespan)
    register_tools(server)
    register_resources(server)
    register_domain_prompts(server, "_templates", None)
    register_vault_app_tools(server, _APP_URI, _app_tool_meta)
    memory = ServerConfig(kv_store_url="memory://")
    jobs = build_jobs(memory, JobsConfig())
    register_index_jobs(server, jobs)
    summarize.register(server, jobs)
    return server, service


@pytest.fixture
def stub_tools(_tool_server: tuple[FastMCP, SimpleNamespace]) -> StubTools:
    """Give a test the tools over a vault of its own.

    The index is built and has nothing to write; the vault is no bundle, has no
    folder conventions and no git, reads an attachment of any size, and reports
    no unresolved links.
    """
    server, service = _tool_server
    # Not a MagicMock: FastMCP would enter it as a context manager.
    vault = Mock(spec=Vault)
    vault.graph = create_autospec(GraphFacet, instance=True)
    vault.reader = create_autospec(ReaderFacet, instance=True)
    vault.summarizer = create_autospec(SummarizeFacet, instance=True)
    vault.writer = create_autospec(WriterFacet, instance=True)
    vault.index = create_autospec(IndexFacet, instance=True)
    vault.index.is_queryable.return_value = True
    vault.index.is_drained.return_value = True
    vault.index.write_generation.return_value = 1
    vault.get_conventions.return_value = []
    vault.okf_state.return_value.active = False
    vault.is_managed = False
    vault.sync_health.return_value = None
    vault.synchronizes = False
    service.vault = vault
    service.config = ProjectConfig(source_dir=ABSENT_DIR, max_attachment_size_mb=0)
    return StubTools(server, vault, service)
