"""Synthetic vault shared by local and real HTTP reader-command tests."""

from __future__ import annotations

import asyncio
import os
from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client

from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections._assembly import settings_from_config
from markdown_vault_mcp.server import make_server
from tests.fixtures.cli_http import serve_http
from tests.fixtures.logging import reader_logging

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def discovery_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create two linked notes, indexed tags and one allowed binary attachment."""
    source = tmp_path / "vault"
    (source / "notes").mkdir(parents=True)
    (source / "alpha.md").write_text(
        "---\ntitle: Alpha\ntags: [shared]\n---\n# Alpha\n\nOpening.\n\n## Detail\n\nDetails here.\n",
        encoding="utf-8",
    )
    (source / "notes/beta.md").write_text(
        "---\ntitle: Beta\ntags: [other]\n---\n# Beta\n\n[Alpha](../alpha.md)\n",
        encoding="utf-8",
    )
    (source / "sample.png").write_bytes(b"\x89PNG\x00\xff\x1b[BINARY")
    os.utime(source / "alpha.md", (1700000000, 1700000000))
    os.utime(source / "notes/beta.md", (1700000001, 1700000001))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(source))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEXED_FIELDS", "tags")
    return source


async def _wait_for_index(url: str) -> None:
    """Return once the server at *url* says its index is built.

    Until then it answers searches from what is indexed so far (#3120).
    """
    async with asyncio.timeout(10), Client(url) as client:
        while True:
            status = (await client.call_tool("get_index_status", {})).data
            if status["status"] != "building":
                break
            await asyncio.sleep(0.01)
    assert status["status"] == "queryable", status


@contextmanager
def reader_backend(remote: bool) -> Iterator[list[str]]:
    """Select the CLI's local adapter or a real native reader MCP server.

    The server has built its index when this yields.

    Args:
        remote: Whether to start the loopback server.

    Yields:
        Connection arguments for one CLI invocation.
    """
    with reader_logging():
        if not remote:
            yield ["--local"]
            return
        config = ProjectConfig.from_env()
        server = make_server(transport="http", config=config, configure_logging=False)
        with serve_http(server.http_app()) as origin:
            url = origin + "/mcp"
            asyncio.run(_wait_for_index(url))
            yield ["--server", url]


@pytest.fixture
def stored_reader_index(
    discovery_source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> Path:
    """Seed a completed synthetic index using the same operator configuration."""
    from markdown_vault_core.vault import Vault

    if getattr(request, "param", False):
        for path in discovery_source.rglob("*"):
            if path.is_file():
                path.unlink()
    index = tmp_path / "shared.sqlite"
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(index))
    config = ProjectConfig.from_env()
    vault = Vault(source_dir=discovery_source, settings=settings_from_config(config))
    try:
        vault.index.build_index()
    finally:
        vault.close()
    return index
