"""The vault of a command: a stub in its place, or a folder to build it from."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from unittest.mock import Mock, patch

import pytest

from markdown_vault_core.facets.index import IndexFacet
from markdown_vault_core.facets.reader import ReaderFacet
from markdown_vault_core.facets.writer import WriterFacet
from markdown_vault_core.types import IndexStats, ReindexResult
from markdown_vault_core.vault import Vault
from markdown_vault_mcp import cli
from markdown_vault_mcp.config_sections._assembly import VaultInstances
from tests.fixtures.embedding_provider import MockEmbeddingProvider

if TYPE_CHECKING:
    from collections.abc import Iterator


class BuiltVault(NamedTuple):
    """The stub vault of a command, and the call that asked for it."""

    build: Mock
    vault: Mock
    instances: Mock


@pytest.fixture
def built_vault() -> Iterator[BuiltVault]:
    """Give a command a stub of its vault, so that it opens and reads nothing.

    The vault is no bundle. It holds two notes in five chunks, and no search in
    it finds one.
    """
    vault = Mock(spec=Vault)
    vault.index = Mock(spec=IndexFacet)
    vault.index.build_index.return_value = IndexStats(2, 5, 0)
    vault.index.reindex.return_value = ReindexResult(0, 0, 0, 2)
    vault.index.build_embeddings.return_value = 5
    status = {"available": False, "path": None}
    vault.index.embeddings_status.return_value = status
    vault.reader = Mock(spec=ReaderFacet)
    vault.reader.search.return_value = []
    vault.writer = Mock(spec=WriterFacet)
    vault.okf.state.return_value.active = False
    instances = Mock(spec=VaultInstances)
    with patch.object(cli, "_build_vault", autospec=True) as build:
        build.return_value = cli._BuiltVault(vault, instances)
        yield BuiltVault(build, vault, instances)


@pytest.fixture
def resolved_instances(monkeypatch: pytest.MonkeyPatch) -> Iterator[Mock]:
    """Resolve no model or repository for a command that reads its configuration.

    The vault's folder is one that exists; nothing lists or reads it. Yields the
    call that asks for the collaborators, which returns stubs of them.
    """
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(Path(__file__).parent))
    instances = Mock(spec=VaultInstances)
    instances.embedding_provider = MockEmbeddingProvider()
    instances.git_pull_interval_s = 0
    with patch(
        "markdown_vault_mcp.config_sections._assembly.to_vault_instances",
        autospec=True,
        return_value=instances,
    ) as resolve:
        yield resolve


@pytest.fixture
def one_note_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The vault that the environment names, with one note."""
    root = tmp_path / "vault"
    root.mkdir()
    (root / "a.md").write_text("# Hello\n\nworld of notes\n")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(root))
    return root
