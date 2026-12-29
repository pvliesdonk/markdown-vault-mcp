"""A vault that a command is given instead of the one it would build."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple
from unittest.mock import Mock, patch

import pytest

from markdown_vault_mcp import cli
from markdown_vault_mcp.config_sections._assembly import VaultInstances
from markdown_vault_mcp.facets.index import IndexFacet
from markdown_vault_mcp.facets.reader import ReaderFacet
from markdown_vault_mcp.types import IndexStats, ReindexResult
from markdown_vault_mcp.vault import Vault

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
    vault.okf.state.return_value.active = False
    instances = Mock(spec=VaultInstances)
    with patch.object(cli, "_build_vault", autospec=True) as build:
        build.return_value = cli._BuiltVault(vault, instances)
        yield BuiltVault(build, vault, instances)
