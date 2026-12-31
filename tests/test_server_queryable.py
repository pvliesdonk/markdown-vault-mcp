"""``needs_queryable``: tools that need the index wait for its build (#513).

The library refuses at once when its index is not built. An MCP client wants
to wait, so the decorator does that for it, up to a time limit.
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import create_autospec

import pytest
from fastmcp import Client

from markdown_vault_core.exceptions import IndexUnavailableError
from markdown_vault_core.facets.index import IndexFacet
from markdown_vault_mcp._server_queryable import needs_queryable
from markdown_vault_mcp.server import make_server
from tests.fixtures.held_build import held_build

if TYPE_CHECKING:
    from pathlib import Path

    from fastmcp import FastMCP


def _vault(*, queryable: bool) -> Any:
    """A stand-in for a vault, of which the decorator reads only the index."""
    index = create_autospec(IndexFacet, instance=True)
    index.is_queryable.return_value = queryable
    return SimpleNamespace(index=index)


@pytest.mark.small
class TestAQueryableIndex:
    @pytest.mark.parametrize("by_keyword", [True, False])
    async def test_the_handler_runs_without_a_wait(self, by_keyword: bool) -> None:
        @needs_queryable()
        async def handler(path: str, vault: Any) -> tuple[str, Any]:
            return path, vault

        vault = _vault(queryable=True)
        call = (
            handler(path="n.md", vault=vault) if by_keyword else handler("n.md", vault)
        )
        assert await call == ("n.md", vault)
        vault.index.wait_until_queryable.assert_not_called()

    async def test_a_handler_without_a_vault_is_a_bug(self) -> None:
        @needs_queryable()
        async def handler(path: str) -> str:
            return path

        with pytest.raises(RuntimeError, match="vault was not injected"):
            await handler("n.md")

    # Only a lock is worth a retry. A full disk needs the operator, and an
    # unknown code must not send a client into a retry loop.
    @pytest.mark.parametrize(
        ("errorname", "reason"),
        [
            ("SQLITE_BUSY", "busy"),
            ("SQLITE_LOCKED", "busy"),
            ("SQLITE_FULL", "broken"),
            ("SQLITE_CORRUPT", "broken"),
            ("SQLITE_NOTADB", "broken"),
            ("SQLITE_IOERR", "broken"),
            (None, "broken"),
        ],
    )
    async def test_an_operational_error_of_sqlite_is_an_unavailable_index(
        self, errorname: str | None, reason: str
    ) -> None:
        error = sqlite3.OperationalError("from the driver")
        if errorname is not None:
            error.sqlite_errorname = errorname

        @needs_queryable()
        async def handler(vault: Any) -> None:  # noqa: ARG001
            raise error

        with pytest.raises(IndexUnavailableError) as refused:
            await handler(vault=_vault(queryable=True))
        assert refused.value.reason == reason
        assert refused.value.__cause__ is error

    @pytest.mark.parametrize(
        "error",
        [sqlite3.ProgrammingError("bindings"), OSError("denied"), ValueError("bad")],
        ids=["sqlite-programming", "os", "value"],
    )
    async def test_another_error_passes_unchanged(self, error: Exception) -> None:
        @needs_queryable()
        async def handler(vault: Any) -> None:  # noqa: ARG001
            raise error

        with pytest.raises(type(error)) as raised:
            await handler(vault=_vault(queryable=True))
        assert raised.value is error


# The wait runs in a worker thread, so that it does not block the event loop.
@pytest.mark.medium
class TestAnIndexThatIsNotReady:
    @pytest.mark.parametrize(
        ("argument", "variable", "expected"),
        [(None, None, 60.0), (None, "0.5", 0.5), (3.0, "0.5", 3.0)],
        ids=["default", "environment", "argument"],
    )
    async def test_the_handler_runs_after_the_wait(
        self,
        monkeypatch: pytest.MonkeyPatch,
        argument: float | None,
        variable: str | None,
        expected: float,
    ) -> None:
        order: list[Any] = []

        @needs_queryable(argument)
        async def handler(vault: Any) -> None:  # noqa: ARG001
            order.append("handler")

        # Set after the decoration: the variable counts when the tool is called.
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_BUILD_TIMEOUT_S", raising=False)
        if variable is not None:
            monkeypatch.setenv("MARKDOWN_VAULT_MCP_BUILD_TIMEOUT_S", variable)
        vault = _vault(queryable=False)
        vault.index.wait_until_queryable.side_effect = order.append
        await handler(vault=vault)
        assert order == [expected, "handler"]

    async def test_a_wait_that_fails_keeps_the_handler_from_running(self) -> None:
        @needs_queryable()
        async def handler(vault: Any) -> None:  # noqa: ARG001
            pytest.fail("the handler ran on an index that is not built")

        vault = _vault(queryable=False)
        failure = IndexUnavailableError("no build", reason="build_failed")
        vault.index.wait_until_queryable.side_effect = failure
        with pytest.raises(IndexUnavailableError) as refused:
            await handler(vault=vault)
        assert refused.value is failure


# The tools whose answer is wrong, not just short, on a partial index.
WAITING_TOOLS: dict[str, dict[str, Any]] = {
    "get_backlinks": {"path": "a.md"},
    "get_outlinks": {"path": "a.md"},
    "get_connection_path": {"source": "a.md", "target": "a.md"},
    "get_similar": {"path": "a.md"},
    "get_context": {"path": "a.md"},
    "get_toc": {"path": "a.md"},
    "find_citing_notes": {"resource": "urn:x"},
    "query_documents": {},
    "count_documents": {},
    "aggregate_documents": {"by": "folder"},
    "search_paths": {"query": "abc"},
    "reindex": {},
    "build_embeddings": {},
    "summarize": {"paths": ["a.md"]},
}
WAITING_RESOURCES = ["toc://vault/a.md", "similar://vault/a.md"]


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FastMCP:
    """A server over one note whose tools do not wait at all for a build."""
    (tmp_path / "a.md").write_text("# A\n\nbody\n", encoding="utf-8")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_BUILD_TIMEOUT_S", "0")
    # Offers the summarize tool, which refuses before it would connect.
    monkeypatch.setenv(
        "MARKDOWN_VAULT_MCP_SUMMARIZE_OPENAI_BASE_URL", "http://fake.invalid/v1"
    )
    return make_server()


@pytest.mark.medium
async def test_the_tools_and_resources_that_wait_for_the_build(
    server: FastMCP, caplog: pytest.LogCaptureFixture
) -> None:
    answers: dict[str, str] = {}
    with held_build() as held:
        async with Client(server) as client:
            try:
                assert held.started.wait(10)
                for tool, arguments in WAITING_TOOLS.items():
                    result = await client.call_tool_mcp(tool, arguments)
                    answers[tool] = result.content[0].text if result.is_error else ""
                for uri in WAITING_RESOURCES:
                    caplog.clear()
                    with pytest.raises(Exception, match="Error reading resource"):
                        await client.read_resource(uri)
                    # The client is not told why (#2256), so ask the log.
                    answers[uri] = caplog.text
                partial = await client.call_tool_mcp("search", {"query": "body"})
            finally:
                held.release()
    # Without the wait, each would say that the index is not built.
    tool_refusal = "The search index is busy or still building"
    logged = "Index build still in progress; timed out after 0.0s."
    assert {
        name: answer
        for name, answer in answers.items()
        if (logged if name in WAITING_RESOURCES else tool_refusal) not in answer
    } == {}
    assert not partial.is_error  # it answers from what is indexed so far
