"""The ``read`` tool's etag without the body, ``include_content=False`` (#2124).

What the etag is and which paths are refused: ``test_managers_document_read.py``.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

# A byte-order mark and CRLF line endings: bytes ``content`` does not carry.
_NOTE = b"\xef\xbb\xbf---\r\ntitle: One\r\n---\r\n\r\nBody text.\r\n"
_PDF = b"%PDF-1.4 " + bytes(range(256)) * 8


@pytest.fixture
def vault_dir(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    (root / "assets").mkdir(parents=True)
    (root / "one.md").write_bytes(_NOTE)
    (root / "assets" / "report.pdf").write_bytes(_PDF)
    return root


@pytest.fixture
def mcp_env(vault_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_NOTE_READ_BYTES", "8")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB", "0.000001")
    return vault_dir


@pytest.mark.medium
@pytest.mark.usefixtures("mcp_env")
@pytest.mark.parametrize(
    ("path", "raw"), [("one.md", _NOTE), ("assets/report.pdf", _PDF)]
)
async def test_read_tool_returns_etag_without_body_over_caps(
    path: str, raw: bytes
) -> None:
    async with Client(make_server()) as client:
        with pytest.raises(ToolError):
            await client.call_tool("read", {"path": path})
        reply = await client.call_tool("read", {"path": path, "include_content": False})
    assert set(reply.data) == {"path", "size_bytes", "modified_at", "etag"}
    assert reply.data["etag"] == hashlib.sha256(raw).hexdigest()
    assert reply.data["size_bytes"] == len(raw)


@pytest.mark.medium
@pytest.mark.usefixtures("mcp_env")
@pytest.mark.parametrize(
    ("extra", "named"),
    [({"section": "Body"}, "section 'Body'"), ({"revision": "abc123"}, "'abc123'")],
)
async def test_read_tool_refuses_partial_etag_reads(
    extra: dict[str, str], named: str
) -> None:
    async with Client(make_server()) as client:
        with pytest.raises(ToolError, match=named) as caught:
            await client.call_tool(
                "read", {"path": "one.md", "include_content": False, **extra}
            )
    assert "include_content=False but no" in str(caught.value)
