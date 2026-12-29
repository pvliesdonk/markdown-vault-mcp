"""Every tool ends in one of the outcomes the design gives it.

An exception that leaves a tool unclassified reaches FastMCP's own handler: a
traceback in the log, and a model that learns nothing about what to do next. The
``designing-tool-outcomes`` skill says how to raise each outcome. A tool added
without the two wrappers fails here, so this is a gate and not a convention.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from fastmcp.tools import FunctionTool

from markdown_vault_mcp._tool_boundary import is_tool_boundary
from markdown_vault_mcp._tools._outcomes import maps_library_outcomes
from tests.server_factory import make_server

if TYPE_CHECKING:
    from markdown_vault_mcp.config import ProjectConfig

# These call nothing in the library.
INFRASTRUCTURE = {
    "create_download_link",
    "create_upload_link",
    "get_job_result",
    "get_server_info",
}


@pytest.mark.medium  # Builds a whole server.
@pytest.mark.parametrize("transport", ["stdio", "http"])
async def test_no_tool_lets_an_exception_out_unclassified(
    everything: ProjectConfig, transport: str
) -> None:
    """The provider lists a tool that is hidden, or for an app alone, as well."""
    server = make_server(transport=transport, config=everything)
    functions = {
        # A tool of another kind has no function to wrap.
        tool.name: tool.fn if isinstance(tool, FunctionTool) else None
        for tool in await server.local_provider.list_tools()
    }
    bare = {name for name, fn in functions.items() if not (fn and is_tool_boundary(fn))}
    assert bare == set(), "put @tool_boundary directly under @mcp.tool"
    unmapped = {
        name for name, fn in functions.items() if not (fn and maps_library_outcomes(fn))
    }
    # Over stdio there are no links.
    expected = INFRASTRUCTURE & functions.keys()
    assert unmapped == expected, "put @library_outcomes under @tool_boundary"
