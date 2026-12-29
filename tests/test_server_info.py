"""What ``get_server_info`` answers, and how the tool describes itself.

That the server gives it its own name and version is in
``test_instructions.py``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import mcp.types as mt
import pytest
from fastmcp import Client, FastMCP
from mcp.types.version import HANDSHAKE_PROTOCOL_VERSIONS, MODERN_PROTOCOL_VERSIONS

from markdown_vault_mcp._server_info import register_server_info_tool

if TYPE_CHECKING:
    from fastmcp.tools import Tool

pytestmark = pytest.mark.small

LOGGER = "markdown_vault_mcp._server_info"
FAULT = "GET https://user:hunter2@up.example/api?token=abc failed"


def _server(**options: Any) -> FastMCP:
    mcp = FastMCP("t")
    register_server_info_tool(
        mcp, server_name="my-mcp", server_version="1.2.3", **options
    )
    return mcp


async def _answer(mcp: FastMCP) -> dict[str, Any]:
    answer = (await mcp.call_tool("get_server_info", {})).structured_content
    assert answer is not None
    return answer


async def test_it_names_the_server_its_version_and_the_protocol() -> None:
    assert await _answer(_server(upstream_label="paperless")) == {
        "server_name": "my-mcp",
        "server_version": "1.2.3",
        "protocol": {
            "supported_versions": [
                *HANDSHAKE_PROTOCOL_VERSIONS,
                *MODERN_PROTOCOL_VERSIONS,
            ],
            # A call from inside the process has no connection to report.
            "version": None,
            "client": None,
        },
    }


@pytest.mark.parametrize(
    ("mode", "version"), [("legacy", "2025-11-25"), ("2026-07-28", "2026-07-28")]
)
async def test_the_protocol_is_that_of_the_connection_it_is_asked_over(
    mode: str, version: str
) -> None:
    """#419"""
    client_info = mt.Implementation(name="probe client", version="9.9")
    async with Client(_server(), mode=mode, client_info=client_info) as client:
        protocol = (await client.call_tool("get_server_info", {})).data["protocol"]
    assert protocol["version"] == version
    assert protocol["client"] == {"name": "probe client", "version": "9.9"}


class TestTheServiceBehindTheServer:
    @pytest.mark.parametrize(
        ("version", "block"),
        [
            ("v2.20.14", {"version": "v2.20.14"}),
            (4.2, {"version": "4.2"}),
            (None, {"version": None}),
            ({"version": "v2", "update": False}, {"version": "v2", "update": False}),
        ],
        ids=["text", "number", "nothing", "a-block-of-its-own"],
    )
    async def test_its_version_comes_under_its_own_label(
        self, version: object, block: dict[str, Any]
    ) -> None:
        answer = await _answer(
            _server(upstream_version=lambda: version, upstream_label="paperless")
        )
        assert answer["paperless"] == block
        assert answer["server_version"] == "1.2.3"

    async def test_it_may_be_asked_asynchronously(self) -> None:
        async def ask() -> str:
            return "v9"

        answer = await _answer(_server(upstream_version=ask))
        assert answer["upstream"] == {"version": "v9"}

    @pytest.mark.parametrize("asynchronous", [False, True])
    async def test_a_fault_costs_only_its_own_block(
        self, caplog: pytest.LogCaptureFixture, asynchronous: bool
    ) -> None:
        """The answer and the log leave out the credentials in a URL (#371)."""

        def ask() -> str:
            raise RuntimeError(FAULT)

        async def ask_later() -> str:
            raise RuntimeError(FAULT)

        mcp = _server(upstream_version=ask_later if asynchronous else ask)
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            answer = await _answer(mcp)
        reason = "GET https://up.example/api failed"
        assert answer["server_name"] == "my-mcp"
        assert answer["upstream"] == {"error": reason}
        (record,) = [r for r in caplog.records if r.name == LOGGER]
        assert record.getMessage() == (
            f"server_info_upstream_lookup_failed error_type=RuntimeError error={reason}"
        )
        assert record.exc_info is None  # a traceback would show the URL again

    @pytest.mark.parametrize("label", ["server_name", "server_version", "protocol"])
    def test_its_label_is_not_one_the_answer_uses(self, label: str) -> None:
        """Refused at once, also before there is a service to ask."""
        with pytest.raises(ValueError, match="reserved"):
            _server(upstream_label=label)


class TestTheTool:
    @staticmethod
    async def _tool(**options: Any) -> Tool:
        (tool,) = await _server(**options).list_tools()
        return tool

    async def test_it_describes_itself(self) -> None:
        tool = await self._tool()
        assert tool.name == "get_server_info"
        assert (tool.description or "").startswith(
            "Report the version information of my-mcp;"
        )
        assert tool.annotations is not None
        assert tool.annotations.title == "Server Info"
        assert tool.annotations.read_only_hint is True

    @pytest.mark.parametrize("text", ["About this server", ""])
    async def test_a_project_can_describe_it_otherwise(self, text: str) -> None:
        """With nothing at all, too."""
        tool = await self._tool(tool_name="about", title=text, description=text)
        assert tool.name == "about"
        assert (tool.description or "") == text
        assert tool.annotations is not None
        assert tool.annotations.title == text
