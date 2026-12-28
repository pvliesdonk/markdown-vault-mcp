"""OKF works on what the server serves (#2602).

Existence is decided once, below OKF: a file the server does not serve does
not exist for the audit, the generated listings or the export, and a link to
it is a broken link. A dot path the operator serves is still no bundle member
(OKF 0.3 §3.2 rule 4).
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
from tests.conftest import wait_for_writer_drain

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_CONCEPT = "---\ntype: Note\n---\n# {title}\n\n{body}\n"
_LIST = (".git/**", ".obsidian/**", "private/**")


@pytest.fixture
def bundle(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    (root / "private").mkdir(parents=True)
    (root / "notes").mkdir()
    (root / ".claude").mkdir()
    (root / "index.md").write_text('---\nokf_version: "0.3"\n---\n# Bundle\n')
    (root / "notes" / "open.md").write_text(
        _CONCEPT.format(title="Open", body="see [secret](/private/secret.md)")
    )
    (root / "private" / "secret.md").write_text(
        _CONCEPT.format(title="SecretTitle", body="private")
    )
    (root / ".claude" / "memory.md").write_text(_CONCEPT.format(title="M", body="m"))
    (root / "notes" / "in").symlink_to(root / "private", target_is_directory=True)
    (root / "notes" / "linked.md").symlink_to(root / "private" / "secret.md")
    col = Vault(
        source_dir=root,
        settings=VaultSettings(
            read_only=False, okf_mode="on", no_access_patterns=_LIST
        ),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


@pytest.mark.medium
def test_the_audit_never_sees_an_unserved_file(bundle: Vault) -> None:
    report = bundle.reader.okf_validate()
    assert "private" not in repr(report)
    assert "secret" not in repr(report)
    assert "notes/in" not in repr(report)
    assert "linked" not in repr(report)
    # `notes/open.md` only: `.claude/memory.md` is served but no member.
    assert report.conformant_notes == 1


@pytest.mark.medium
def test_generated_listings_never_reach_an_unserved_folder(bundle: Vault) -> None:
    bundle.writer.okf_generate_index(folder="")
    wait_for_writer_drain(bundle)
    root = bundle.source_dir
    assert not (root / "private" / "index.md").exists()
    assert not (root / ".claude" / "index.md").exists()
    listing = (root / "index.md").read_text()
    assert "private" not in listing
    assert "SecretTitle" not in listing


@pytest.mark.medium
def test_the_export_holds_no_unserved_file(bundle: Vault) -> None:
    config = ProjectConfig(source_dir=bundle.source_dir, okf_mode="on")
    names = zipfile.ZipFile(
        io.BytesIO(build_okf_bundle(bundle, config, folder="").data)
    ).namelist()
    assert not any("private" in n or "notes/in" in n for n in names)
    assert "notes/open.md" in names


@pytest.mark.medium
def test_a_link_to_an_unserved_file_is_broken(bundle: Vault) -> None:
    broken = {(b.source_path, b.target_path) for b in bundle.graph.get_broken_links()}
    assert ("notes/open.md", "private/secret.md") in broken


@pytest.mark.medium
def test_the_audit_leaves_out_vault_metadata(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    (root / "sub").mkdir(parents=True)
    (root / "_templates").mkdir()
    (root / "index.md").write_text('---\nokf_version: "0.3"\n---\n# Bundle\n')
    (root / "sub" / "note.md").write_text(_CONCEPT.format(title="N", body="n"))
    for rel in ("_conventions.md", "sub/_conventions.md", "_templates/daily.md"):
        (root / rel).write_text("Untyped metadata.\n")
    col = Vault(
        source_dir=root,
        settings=VaultSettings(okf_mode="on", templates_folder="_templates"),
    )
    try:
        report = col.reader.okf_validate()
    finally:
        col.close()
    assert report.total_notes == 1
    assert report.missing_type.count == 0
