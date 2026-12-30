"""What leaves a tool that raises, and what the log says about it (#2280).

That every tool has the boundary is in ``test_tool_outcomes.py``.

``from __future__ import annotations`` is deliberate: every annotation below is a
string, so FastMCP has to resolve ``_Query`` and ``Context`` through the *tool's*
module, not ``_tool_boundary``'s. That is the case where a wrapper that loses
``__wrapped__`` breaks the schema.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastmcp import Client, Context, FastMCP
from fastmcp.exceptions import ResourceError, ToolError
from fastmcp.utilities.tasks import TaskConfig
from mcp.shared.exceptions import MCPError
from mcp.types import MISSING_REQUIRED_CLIENT_CAPABILITY, TextContent
from pydantic import BaseModel

from markdown_vault_mcp._request_logging import wire_middleware_stack
from markdown_vault_mcp._tool_boundary import (
    FAULT_MESSAGE,
    is_tool_boundary,
    tool_boundary,
)

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.small

LOGGER = "markdown_vault_mcp._tool_boundary"


class _Query(BaseModel):
    text: str
    limit: int = 10


@pytest.fixture(autouse=True)
def _usual_log(caplog: pytest.LogCaptureFixture) -> None:
    """At DEBUG the request log prints tracebacks of its own."""
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.INFO, logger=LOGGER)


def _logged(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == LOGGER]


def _upstream_error(status: int) -> httpx.HTTPStatusError:
    """Its text quotes the address, as that of a real one does."""
    return httpx.HTTPStatusError(
        f"{status} from https://user:hunter2@up.example/api",
        request=httpx.Request("GET", "https://up.example/api"),
        response=httpx.Response(status),
    )


@pytest.mark.parametrize(
    ("make", "kind"),
    [
        (lambda: ValueError("internal detail /srv/secret"), "ValueError"),
        (lambda: MCPError(-32603, "internal"), "MCPError"),
        (lambda: _upstream_error(500), "HTTPStatusError"),
    ],
    ids=["any", "protocol", "upstream"],
)
async def test_a_fault_is_logged_and_replaced_by_a_fixed_message(
    caplog: pytest.LogCaptureFixture, make: Callable[[], Exception], kind: str
) -> None:
    fault = make()

    @tool_boundary
    async def tool() -> str:
        raise fault

    with pytest.raises(ToolError) as told:
        await tool()
    assert str(told.value) == FAULT_MESSAGE
    assert told.value.log_level == logging.ERROR
    # No later handler prints the fault again.
    assert told.value.__cause__ is None
    assert told.value.__suppress_context__
    (record,) = _logged(caplog)
    assert record.levelno == logging.ERROR
    assert record.getMessage() == f"tool_failed function=tool error_type={kind}"
    assert record.exc_info is not None
    assert record.exc_info[1] is fault


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (
            lambda: _upstream_error(429),
            "Rate limited by upstream API, please retry later",
        ),
        (
            lambda: httpx.ReadTimeout("timed out: https://user:hunter2@up.example"),
            "Upstream request timed out, please retry",
        ),
    ],
    ids=["rate-limited", "timeout"],
)
async def test_an_upstream_fault_that_heals_itself_is_a_warning(
    caplog: pytest.LogCaptureFixture, make: Callable[[], Exception], message: str
) -> None:
    @tool_boundary
    async def tool() -> str:
        raise make()

    with pytest.raises(ToolError) as told:
        await tool()
    assert str(told.value) == message
    assert told.value.log_level == logging.WARNING
    (record,) = _logged(caplog)
    assert record.levelno == logging.WARNING
    assert record.exc_info is None
    assert "hunter2" not in record.getMessage()


@pytest.mark.parametrize(
    "make",
    [
        lambda: ToolError("No note at 'a.md'.", log_level=logging.INFO),
        lambda: ResourceError("gone", log_level=logging.INFO),
        # A client must see this one as a protocol error (SEP-2575).
        lambda: MCPError(MISSING_REQUIRED_CLIENT_CAPABILITY, "needs elicitation"),
        asyncio.CancelledError,
    ],
    ids=["tool", "resource", "missing-capability", "cancelled"],
)
async def test_what_is_raised_on_purpose_passes_through(
    caplog: pytest.LogCaptureFixture, make: Callable[[], BaseException]
) -> None:
    raised = make()

    @tool_boundary
    async def tool() -> str:
        raise raised

    with pytest.raises(type(raised)) as passed:
        await tool()
    assert passed.value is raised
    assert _logged(caplog) == []


def test_a_synchronous_tool_has_the_same_boundary(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def bare(exc: Exception | None) -> str:
        if exc:
            raise exc
        return "answer"

    tool = tool_boundary(bare)
    assert inspect.signature(tool) == inspect.signature(bare)
    assert tool(None) == "answer"
    refusal = ToolError("No note at 'a.md'.")
    with pytest.raises(ToolError) as passed:
        tool(refusal)
    assert passed.value is refusal
    assert _logged(caplog) == []
    with pytest.raises(ToolError) as told:
        tool(KeyError("x"))
    assert str(told.value) == FAULT_MESSAGE
    (record,) = _logged(caplog)
    assert record.getMessage() == "tool_failed function=bare error_type=KeyError"


def test_the_boundary_is_found_wherever_it_is() -> None:
    def tool() -> None: ...

    def outer(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn, updated=())  # Does not take the mark along.
        def wrapper() -> Any: ...

        return wrapper

    assert is_tool_boundary(tool_boundary(tool))
    assert is_tool_boundary(outer(tool_boundary(tool)))
    assert not is_tool_boundary(outer(tool))
    tool.__wrapped__ = tool  # type: ignore[attr-defined]
    assert not is_tool_boundary(tool), "a circle has an end"


async def test_a_client_sees_the_tool_itself() -> None:
    async def search(query: _Query, ctx: Context, flag: bool = False) -> dict[str, Any]:
        """Search."""
        return {"text": query.text, "flag": flag, "name": ctx.fastmcp.name}

    plain, wrapped = FastMCP("plain"), FastMCP("wrapped")
    plain.tool(search)
    # Only a coroutine function may run as a task.
    wrapped.tool(task=TaskConfig(mode="optional"))(tool_boundary(search))
    (before,) = await plain.list_tools()
    (after,) = await wrapped.list_tools()
    assert set(after.parameters["properties"]) == {"query", "flag"}
    assert after.parameters == before.parameters
    assert after.output_schema == before.output_schema
    assert (after.name, after.description) == ("search", "Search.")
    answer = await wrapped.call_tool("search", {"query": {"text": "a"}})
    assert answer.structured_content == {"text": "a", "flag": False, "name": "wrapped"}


def _server(*, mask: bool) -> FastMCP:
    mcp = FastMCP("t", mask_error_details=mask)
    wire_middleware_stack(mcp)

    @mcp.tool
    @tool_boundary
    async def crash() -> str:
        raise RuntimeError("internal detail /srv/secret")

    @mcp.tool
    @tool_boundary
    async def refuse() -> str:
        raise ToolError("No note at 'a.md'.", log_level=logging.INFO)

    return mcp


async def _told(server: FastMCP, tool: str) -> str:
    async with Client(server) as client:
        result = await client.call_tool_mcp(tool, {})
    assert result.is_error
    (block,) = result.content
    assert isinstance(block, TextContent)
    return block.text


@pytest.mark.parametrize("mask", [False, True], ids=["unmasked", "masked"])
async def test_a_fault_has_one_traceback_and_the_model_the_message(
    caplog: pytest.LogCaptureFixture, mask: bool
) -> None:
    assert await _told(_server(mask=mask), "crash") == FAULT_MESSAGE
    (request,) = [
        record
        for record in caplog.records
        if record.getMessage().startswith("tool_call_failed ")
    ]
    assert request.levelno == logging.ERROR
    assert [record.name for record in caplog.records if record.exc_info] == [LOGGER]


async def test_a_refusal_is_no_error_in_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert await _told(_server(mask=True), "refuse") == "No note at 'a.md'."
    assert [r.name for r in caplog.records if r.levelno >= logging.WARNING] == []
