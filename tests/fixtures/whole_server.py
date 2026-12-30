"""The configuration of a server that offers all it has, and what a server says."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.server import ServerConfig
from tests.fixtures.model_texts import ModelText, model_texts
from tests.server_factory import make_server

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


@pytest.fixture
async def served_texts(everything: ProjectConfig, vault_path: Path) -> list[ModelText]:
    """The texts of a server that offers all it has, and of one that only reads.

    What the second offers the first has too, but its instructions differ.
    """
    full = make_server(transport="http", config=everything)
    plain = make_server(config=ProjectConfig(source_dir=vault_path, read_only=True))
    return [*await model_texts(full), *await model_texts(plain)]
