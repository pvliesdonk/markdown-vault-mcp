"""The page of the vault apps as a client gets it, and the names it calls tools by.

The tools are tested in ``test_vault_app_tools.py``, and that a whole server has
them in ``test_tool_surface.py``.
"""

from __future__ import annotations

import pytest
from fastmcp import Client, FastMCP
from fastmcp.server.providers.addressing import hash_tool

from markdown_vault_mcp._server_apps import (
    _APP_NAME,
    _APP_TOOL_NAMES,
    _APP_URI,
    _SPA_SHELL_HTML,
    _app_tool_meta,
    _hashed,
    _rewrite_spa_app_tool_calls,
    register_apps,
)


@pytest.mark.medium  # The page is read in a worker thread.
async def test_the_page_reaches_a_client_with_its_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_APP_DOMAIN", "example.com")
    server = FastMCP("s")
    register_apps(server)
    async with Client(server) as client:
        [listed] = await client.list_resources()
        [page] = (await client.read_resource_mcp(_APP_URI)).contents
    fonts = ["https://fonts.googleapis.com", "https://fonts.gstatic.com"]
    ui = {"domain": "example.com", "csp": {"resourceDomains": fonts}}
    for served in (listed, page):
        assert served.uri == _APP_URI
        assert served.mime_type == "text/html;profile=mcp-app"
        assert (served.meta or {})["ui"] == ui
    assert page.text == _SPA_SHELL_HTML


@pytest.mark.small
def test_the_page_calls_each_tool_by_its_hashed_name() -> None:
    page = _rewrite_spa_app_tool_calls(
        " ".join(f"'app___{name}'" for name in sorted(_APP_TOOL_NAMES))
    )
    assert page == " ".join(f"'{_hashed(name)}'" for name in sorted(_APP_TOOL_NAMES))


@pytest.mark.small
def test_the_page_that_is_served_is_rewritten() -> None:
    assert "app___" not in _SPA_SHELL_HTML
    assert all(_hashed(name) in _SPA_SHELL_HTML for name in _APP_TOOL_NAMES)


@pytest.mark.small
@pytest.mark.parametrize(
    ("called", "problem"),
    [
        (set(), "zero 'app___<tool>' literals"),
        (_APP_TOOL_NAMES | {"typo"}, r"unknown tools: \['typo'\]"),
        (_APP_TOOL_NAMES - {"vault_list"}, r"declared tools: \['vault_list'\]"),
    ],
    ids=["none", "unknown", "missing"],
)
def test_a_page_and_a_server_that_disagree_on_the_tools_are_refused(
    called: set[str], problem: str
) -> None:
    with pytest.raises(RuntimeError, match=problem):
        _rewrite_spa_app_tool_calls(" ".join(f"app___{name}" for name in called))


@pytest.mark.small
def test_a_tool_that_the_page_does_not_know_is_refused() -> None:
    with pytest.raises(ValueError, match="Unknown app tool 'typo'"):
        _app_tool_meta("typo")


@pytest.mark.small
async def test_the_hash_of_a_tool_reaches_a_client() -> None:
    """FastMCP keeps a key with a leading underscore to itself (#614)."""
    server = FastMCP("s")

    @server.tool(meta=_app_tool_meta("vault_list"))
    async def vault_list() -> None: ...

    async with Client(server) as client:
        [tool] = await client.list_tools()
    digest = hash_tool(_APP_NAME, "vault_list")
    sent = (tool.meta or {})["fastmcp"]
    assert (sent["app"], sent["tool_hash"]) == (_APP_NAME, digest)
    assert _hashed("vault_list").endswith(f"{digest}_vault_list")
