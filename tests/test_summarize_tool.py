"""The ``summarize`` tool: what it asks of the vault, and how it answers.

What a summary covers is tested in ``test_managers_summarize.py``, the settings and
the backends in ``test_summarize.py``, and how any job is promoted in
``test_job_tools.py``. That the tool is offered only with a backend is tested in
``test_tool_surface.py``.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import asdict
from typing import TYPE_CHECKING, Any
from unittest.mock import call

import pytest
from fastmcp import Client, FastMCP

from markdown_vault_core.exceptions import InvalidRequestError, SummarizeTimeoutError
from markdown_vault_core.types import SummaryResult, SummarySkip, SummarySource
from markdown_vault_mcp._tool_boundary import FAULT_MESSAGE
from markdown_vault_mcp._tools.summarize import apply_summarize_limits
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections import JobsConfig
from tests.fixtures.summarizer import stub_summarizer
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path
    from unittest.mock import Mock

    from tests.fixtures.stub_tools import StubTools

_RESULT = SummaryResult(
    summary="S [a.md]",
    sources=[SummarySource("a.md", "A")],
    mode="synthesis",
    truncated=True,
    notes_included=1,
    notes_omitted=2,
    notes_limit=3,
    hint="split it",
    skipped=[SummarySkip("b.md", "not_found")],
)


@pytest.mark.small
@pytest.mark.parametrize(
    "options",
    [{}, {"focus": "dates", "mode": "per_note", "max_notes": 3}],
    ids=["defaults", "all given"],
)
async def test_the_request_reaches_the_vault(
    stub_tools: StubTools, options: dict[str, Any]
) -> None:
    summarizer = stub_tools.vault.summarizer
    summarizer.summarize.return_value = _RESULT
    result = await stub_tools.call("summarize", paths=["a.md", "n"], **options)
    assert not result.is_error, result.content
    asked = {"focus": None, "mode": "synthesis", "max_notes": None} | options
    assert summarizer.mock_calls == [call.summarize(["a.md", "n"], **asked)]


@pytest.mark.small
async def test_a_summary_reaches_the_client_whole(stub_tools: StubTools) -> None:
    stub_tools.vault.summarizer.summarize.return_value = _RESULT
    result = await stub_tools.call("summarize", paths=["a.md"])
    assert result.structured_content == {**asdict(_RESULT), "status": "completed"}


@pytest.mark.small
@pytest.mark.parametrize(
    ("failure", "told"),
    [
        (InvalidRequestError("no notes; name one"), "no notes; name one"),
        (SummarizeTimeoutError("too slow; narrow it"), "too slow; narrow it"),
        (RuntimeError("backend exploded"), FAULT_MESSAGE),
    ],
    ids=["refused", "too slow", "fault"],
)
async def test_why_there_is_no_summary_is_told(
    stub_tools: StubTools, failure: Exception, told: str
) -> None:
    """Only what the client can do something about is told in its own words."""
    stub_tools.vault.summarizer.summarize.side_effect = failure
    result = await stub_tools.call("summarize", paths=["a.md"])
    assert result.is_error
    assert [block.text for block in result.content] == [told]


@pytest.mark.small
async def test_the_note_limit_is_filled_in_for_this_tool_alone() -> None:
    server = FastMCP("s")

    @server.tool(description="At most {max_notes}.")
    async def summarize() -> None: ...

    @server.tool(description="Not {max_notes}.")
    async def other() -> None: ...

    apply_summarize_limits(server, max_notes=7)
    described = {tool.name: tool.description for tool in await server.list_tools()}
    assert described == {"summarize": "At most 7.", "other": "Not {max_notes}."}


@pytest.mark.small
async def test_a_tool_without_a_description_gets_no_note_limit() -> None:
    server = FastMCP("s")

    @server.tool
    async def summarize() -> None: ...

    apply_summarize_limits(server, max_notes=7)
    [tool] = await server.list_tools()
    assert tool.description is None


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """The model behind a whole server, which takes none from outside."""
    stub = stub_summarizer("LATE")
    monkeypatch.setattr(
        "markdown_vault_core.summarizer.get_summarizer", lambda _config: stub
    )
    return stub


def _config(source_dir: Path) -> ProjectConfig:
    return ProjectConfig(
        source_dir=source_dir,
        summarize_openai_api_key="sk-test",
        summarize_max_notes=7,
        jobs=JobsConfig(soft_deadline_s=0.15),
    )


@pytest.mark.medium  # Starts a whole server.
@pytest.mark.usefixtures("backend")
async def test_summarize_description_carries_live_note_limit(tmp_path: Path) -> None:
    """So that a model can split a folder before its first call (#925)."""
    async with Client(make_server(config=_config(tmp_path))) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
    tool = tools["summarize"]
    assert "at most 7 notes per call" in (tool.description or "")
    assert "{max_notes}" not in str(tool.input_schema)


@pytest.mark.medium  # Starts a whole server, and the backend waits in a thread.
async def test_slow_summary_promotes_then_completes(
    tmp_path: Path, backend: Mock
) -> None:
    (tmp_path / "a.md").write_text("# A\n\nabout cats\n")
    release = threading.Event()

    def answer(_system: str, _user: str) -> str:
        assert release.wait(10), "the test did not release the backend"
        return "LATE"

    backend.summarize.side_effect = answer
    server = make_server(config=_config(tmp_path))
    # Legacy mode cannot negotiate tasks, so a slow call becomes a job.
    async with asyncio.timeout(10), Client(server, mode="legacy") as client:

        async def ask(tool: str, **arguments: Any) -> Any:
            return (await client.call_tool(tool, arguments)).structured_content

        job = await ask("summarize", paths=["a.md"], max_notes=5)
        assert (job["status"], job["poll_with"]) == ("working", "get_job_result")
        release.set()
        polled = job
        while polled["status"] == "working":
            await asyncio.sleep(0.01)
            polled = await ask("get_job_result", job_id=job["job_id"])
    assert polled["status"] == "completed"
    assert polled["result"]["summary"] == "LATE"
    assert polled["result"]["sources"] == [{"path": "a.md", "title": "A"}]
    assert polled["result"]["notes_limit"] == 5
    [request] = backend.summarize.call_args_list
    assert "about cats" in request.args[1]
