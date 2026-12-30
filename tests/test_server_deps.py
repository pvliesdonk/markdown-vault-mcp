"""What a tool, a resource or a prompt can ask its server for.

That ``make_server`` hands over the configuration it was given, and that a
session starts the service with it, is in ``test_server.py``.
"""

from __future__ import annotations

import traceback
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client, FastMCP
from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from fastmcp.server.lifespan import lifespan

from markdown_vault_mcp._server_deps import (
    bind_config,
    config_for,
    get_config,
    get_service,
)
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.domain import Service

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

pytestmark = pytest.mark.small


async def test_a_handler_gets_the_configuration_and_the_service_of_its_server(
    absent_dir: Path,
) -> None:
    config = ProjectConfig(source_dir=absent_dir, server_name="mine")
    service = Service(config)

    @lifespan
    async def running(_mcp: FastMCP) -> AsyncIterator[dict[str, Any]]:
        yield {"service": service}

    mcp, other = FastMCP("t", lifespan=running), FastMCP("other")
    bind_config(mcp, config)
    bind_config(other, ProjectConfig(source_dir=absent_dir, server_name="other"))
    given: list[object] = []

    @mcp.tool
    async def take(
        config: ProjectConfig = Depends(get_config),  # noqa: B008
        service: Service = Depends(get_service),  # noqa: B008
    ) -> None:
        given.extend([config, service])

    async with Client(mcp) as client:
        await client.call_tool("take", {})
    assert given == [config, service]
    assert config_for(mcp) is config


def test_a_server_without_a_configuration_is_an_error() -> None:
    """It does not read the environment instead."""
    with pytest.raises(RuntimeError, match="make_server"):
        config_for(FastMCP("unbound"))


async def test_without_a_session_there_is_no_service() -> None:
    mcp = FastMCP("t")

    @mcp.tool
    async def take(service: Service = Depends(get_service)) -> None:  # noqa: B008
        pytest.fail(f"it ran with {service}")

    with pytest.raises(ToolError) as refused:
        await mcp.call_tool("take", {})
    reasons = "".join(traceback.format_exception(refused.value))
    assert "Service not initialised — server lifespan has not run" in reasons
