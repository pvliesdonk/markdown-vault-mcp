"""OKF bundle membership judges the path the server presents (#2683).

A plain-named link into a re-served dot folder presents the file behind it
under a plain name, and OKF's rules apply to presented paths only: "Search,
OKF and the tools work on what the server presents, not on how it is
stored" (storage north star). The dot-named spelling stays out.
"""

from __future__ import annotations

import io
import zipfile
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.okf_bundle import build_okf_bundle
from markdown_vault_mcp.vault import Vault

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    (root / ".obsidian").mkdir(parents=True)
    (root / "sub").mkdir()
    (root / "index.md").write_text('---\nokf_version: "0.3"\n---\n# Bundle\n')
    (root / ".obsidian" / "obsnote.md").write_text("---\ntype: Note\n---\n# Obs\n")
    (root / "sub" / "linked.md").symlink_to(root / ".obsidian" / "obsnote.md")
    col = Vault(
        source_dir=root,
        settings=VaultSettings(
            okf_mode="on",
            no_access_patterns=["private/**"],
            index_path=tmp_path / "index.db",
        ),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


@pytest.mark.medium
def test_a_plain_named_link_is_a_member_by_its_presented_path(vault: Vault) -> None:
    config = ProjectConfig(source_dir=vault.source_dir, okf_mode="on")
    names = zipfile.ZipFile(
        io.BytesIO(build_okf_bundle(vault, config, folder="").data)
    ).namelist()
    assert "sub/linked.md" in names
    assert not any(name.startswith(".obsidian/") for name in names)
