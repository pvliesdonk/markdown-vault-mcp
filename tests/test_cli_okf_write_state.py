"""The local and hosted CLI expose the vault's OKF write and capability state."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client
from typer.testing import CliRunner

from markdown_vault_mcp.cli import app
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.fixtures.cli_discovery import reader_backend
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

_DECLARATION = '---\nokf_version: "0.3"\n---\n'


def test_stats_okf_write_state(
    discovery_source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (discovery_source / "index.md").write_text(
        '---\nokf_version: "0.2"\n---\n# Index\n', encoding="utf-8"
    )
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_WRITE", "true")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
    with reader_backend(False) as connection:
        result = CliRunner().invoke(app, ["stats", *connection, "--json"])
    assert result.exit_code == 0, result.output
    section = json.loads(result.stdout)["okf"]
    assert section["write_configured"] is True
    assert section["write_effective"] is False


@pytest.mark.parametrize("declared", [False, True])
@pytest.mark.parametrize("remote", [False, True])
def test_cli_matches_config_capabilities(
    discovery_source: Path,
    monkeypatch: pytest.MonkeyPatch,
    remote: bool,
    declared: bool,
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_WRITE", "true")
    if declared:
        (discovery_source / "index.md").write_text(_DECLARATION, encoding="utf-8")

    async def resource_report() -> dict[str, Any]:
        async with Client(make_server()) as client:
            config = json.loads((await client.read_resource("config://vault"))[0].text)
        report: dict[str, Any] = config["okf_capabilities"]
        return report

    expected = asyncio.run(resource_report())
    with reader_backend(remote) as connection:
        result = CliRunner().invoke(app, ["stats", *connection, "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["okf"]["capabilities"] == expected


@pytest.mark.parametrize("declared", [False, True])
@pytest.mark.parametrize("transport", ["local", "mcp"])
async def test_stats_uses_one_detection_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, declared: bool, transport: str
) -> None:
    from markdown_vault_mcp._cli_read import _facet_payload
    from markdown_vault_mcp.okf import OkfDetector

    index = tmp_path / "index.md"
    if declared:
        index.write_text(_DECLARATION, encoding="utf-8")
    original = OkfDetector.state
    probes = 0

    def declare_after_first_probe(detector: OkfDetector) -> Any:
        # A declaration that lands between two probes of one stats call
        # must not split the section from its capability report.
        nonlocal probes
        state = original(detector)
        probes += 1
        if not declared and probes == 1:
            index.write_text(_DECLARATION, encoding="utf-8")
        return state

    if transport == "local":
        vault = Vault(
            source_dir=tmp_path, settings=VaultSettings(read_only=False, okf_write=True)
        )
        try:
            monkeypatch.setattr(OkfDetector, "state", declare_after_first_probe)
            payload = _facet_payload(vault, "stats", {}, vault.reader.stats())
        finally:
            vault.close()
    else:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_WRITE", "true")
        server = make_server()
        async with Client(server) as client:
            monkeypatch.setattr(OkfDetector, "state", declare_after_first_probe)
            payload = (await client.call_tool("stats", {})).structured_content
    section = payload["okf"]
    assert section["capabilities"]["read_semantics"]["active"] is declared
    assert ("declared_version" in section) is declared
