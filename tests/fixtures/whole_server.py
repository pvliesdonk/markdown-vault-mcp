"""The configuration of a server that offers all it has."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.server import ServerConfig

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def everything(vault_path: Path) -> ProjectConfig:
    """The settings with which the server offers every tool it has."""
    return ProjectConfig(
        server=ServerConfig(base_url="https://vault.example", kv_store_url="memory://"),
        source_dir=vault_path,
        read_only=False,
        git_repo_url="https://git.example/vault.git",
        git_token="t",
        okf_mode="on",
        summarize_openai_api_key="sk-test",
    )
