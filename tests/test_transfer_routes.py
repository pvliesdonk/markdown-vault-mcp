"""Tests for transfer-route wiring (#979).

``register_transfer`` (``_server_wiring``) decides whether a server gets the
``create_download_link`` / ``create_upload_link`` tools and the
``/transfer/{token}`` route, gated on an HTTP transport with ``base_url`` set,
and what their descriptions say about this vault. One test then takes a link
through a whole server. What is not specific to the wiring is tested where it
is decided: the tools' metadata, the 410/415/... status of a refused transfer
and which refs are refused, in ``test_transfer_links.py``,
``test_transfer_handler.py`` and ``test_transfer_sink.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client, FastMCP
from httpx import ASGITransport, AsyncClient

from markdown_vault_mcp._server_wiring import register_transfer
from markdown_vault_mcp._transfer_links import TRANSFER_TOOL_NAMES
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.server import ServerConfig
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

_BASE_URL = "https://mcp.example.com"


def _config(
    source_dir: Path, base_url: str | None = _BASE_URL, **fields: Any
) -> ProjectConfig:
    return ProjectConfig(
        server=ServerConfig(base_url=base_url, kv_store_url="memory://"),
        source_dir=source_dir,
        read_only=False,
        **fields,
    )


@pytest.mark.small
@pytest.mark.parametrize(
    ("transport", "base_url", "mounted"),
    [("http", _BASE_URL, True), ("stdio", _BASE_URL, False), ("http", None, False)],
)
async def test_transfer_needs_http_and_a_base_url(
    absent_dir: Path, transport: str, base_url: str | None, mounted: bool
) -> None:
    mcp = FastMCP("t")
    unregistered = register_transfer(mcp, _config(absent_dir, base_url), transport)
    tools = {tool.name for tool in await mcp.list_tools()}
    routes = [getattr(r, "path", "") for r in mcp._additional_http_routes]
    assert tools == (set(TRANSFER_TOOL_NAMES) if mounted else set())
    assert routes == (["/transfer/{token}"] if mounted else [])
    # An operator's allow-list may still name the tools (#2801).
    assert unregistered == (() if mounted else TRANSFER_TOOL_NAMES)


@pytest.mark.small
@pytest.mark.parametrize(("okf_mode", "offered"), [("auto", True), ("off", False)])
async def test_download_description_names_okf_bundle_refs(
    absent_dir: Path, okf_mode: str, offered: bool
) -> None:
    """The model learns the bundle refs from the description, only where they work."""
    mcp = FastMCP("t")
    register_transfer(mcp, _config(absent_dir, okf_mode=okf_mode), "http")
    tool = await mcp.get_tool("create_download_link")
    assert tool is not None
    description = tool.description or ""
    assert ("okf-bundle for the whole vault" in description) is offered
    assert ("okf-bundle:projects" in description) is offered


@pytest.mark.small
@pytest.mark.parametrize(
    ("protected", "sentence"),
    [(True, "It must not exist yet."), (False, "An existing file at ref is replaced.")],
)
async def test_upload_description_says_what_happens_to_an_existing_file(
    absent_dir: Path, protected: bool, sentence: str
) -> None:
    mcp = FastMCP("t")
    register_transfer(
        mcp, _config(absent_dir, write_protect_existing=protected), "http"
    )
    tool = await mcp.get_tool("create_upload_link")
    assert tool is not None
    assert sentence in (tool.description or "")


@pytest.mark.medium
async def test_upload_conflict_returns_409(tmp_path: Path) -> None:
    """An upload retried through a whole server conflicts without spending the link."""
    # Another note keeps the vault folder from going empty when the test
    # deletes its upload below; an empty folder refuses writes (#1791).
    (tmp_path / "keep.md").write_text("# Keep\n")
    server = make_server(transport="http", config=_config(tmp_path))
    async with (
        Client(server) as client,
        AsyncClient(transport=ASGITransport(app=server.http_app())) as http,
    ):
        result = await client.call_tool("create_upload_link", {"ref": "new.md"})
        url = result.data["url"]
        response = await http.post(url, content=b"original")
        assert response.status_code == 200

        response = await http.post(url, content=b"replacement")
        assert response.status_code == 409
        assert response.content == b""
        assert (tmp_path / "new.md").read_bytes() == b"original"

        # The route releases the reservation on conflict. Once the destination
        # is free again, the same live token can complete the upload.
        (tmp_path / "new.md").unlink()
        response = await http.put(url, content=b"replacement")
        assert response.status_code == 200
        assert response.json() == {"path": "new.md", "bytes": len(b"replacement")}
        assert (tmp_path / "new.md").read_bytes() == b"replacement"
