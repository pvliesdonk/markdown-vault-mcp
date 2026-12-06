"""A link into a re-served dot folder is no OKF bundle member (#2683).

An operator who sets ``NO_ACCESS=private/**`` serves every dot folder again,
so a plain-named link into one (``alias -> .obsidian``) names served content.
OKF 0.3 §3.2 rule 4 still keeps it out of the bundle: membership judges a
path by its spelling and by where the store says it really lies, as the
served set does (#2602). A link to a file is listed on every Python version;
a linked folder is walked only where the walker follows links (3.13+), but a
client path through it is admitted on every version.
"""

from __future__ import annotations

import io
import zipfile
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp._cli_read import read_payload
from markdown_vault_mcp._read_payloads import annotate_hits
from markdown_vault_mcp._tools._common import attach_okf
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.okf import BundleMembership, derive_annotation
from markdown_vault_mcp.okf_bundle import build_okf_bundle
from markdown_vault_mcp.source_probe import FileContentEnumerator
from markdown_vault_mcp.vault import Vault
from tests.conftest import wait_for_writer_drain

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_SOURCE = "https://example.invalid/source"
_CITER = (
    f"---\ntype: Note\nsources:\n  - id: a\n    resource: {_SOURCE}\n---\n"
    "# Citer\n\nClaim[^a]\n"
)
#: Every path the links reach, by any spelling.
_LINKED = ("sub/linked.md", "sub/citer.md", "alias/")


def _seed(root: Path) -> None:
    (root / ".obsidian" / "plugins" / "p").mkdir(parents=True)
    (root / "sub").mkdir()
    (root / "other").mkdir()
    (root / "index.md").write_text('---\nokf_version: "0.3"\n---\n# Bundle\n')
    (root / "sub" / "a.md").write_text("---\ntype: Note\n---\n# A\n")
    (root / "other" / "b.md").write_text("---\ntype: Note\n---\n# B\n")
    (root / ".obsidian" / "obsnote.md").write_text("# Obs\n")
    (root / ".obsidian" / "citer.md").write_text(_CITER)
    (root / ".obsidian" / "plugins" / "p" / "data.json").write_text(
        '{"apiKey": "SECRET-PLUGIN-KEY"}'
    )
    (root / "alias").symlink_to(root / ".obsidian", target_is_directory=True)
    (root / "sub" / "linked.md").symlink_to(root / ".obsidian" / "obsnote.md")
    (root / "sub" / "citer.md").symlink_to(root / ".obsidian" / "citer.md")
    (root / "sub" / "plain.md").symlink_to(root / "other" / "b.md")


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    _seed(root)
    col = Vault(
        source_dir=root,
        settings=VaultSettings(
            read_only=False,
            okf_mode="on",
            okf_write=True,
            okf_maintain_index=True,
            okf_maintain_log=True,
            no_access_patterns=["private/**"],
            index_path=tmp_path / "index.db",
        ),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


def _linked(paths: object) -> list[str]:
    text = repr(paths)
    return [p for p in _LINKED if p in text]


def test_the_export_holds_no_linked_dot_file(vault: Vault) -> None:
    config = ProjectConfig(source_dir=vault.source_dir, okf_mode="on")
    result = build_okf_bundle(vault, config, folder="")
    archive = zipfile.ZipFile(io.BytesIO(result.data))
    names = archive.namelist()
    assert _linked(names) == []
    assert not any(b"SECRET" in archive.read(n) for n in names)
    assert {"sub/a.md", "sub/plain.md", "other/b.md"} <= set(names)


def test_the_audit_holds_no_linked_dot_file(vault: Vault) -> None:
    report = vault.reader.okf_validate()
    assert _linked(report) == []
    # sub/a.md, sub/plain.md and other/b.md.
    assert report.conformant_notes == 3


def test_an_untyped_listing_holds_no_linked_dot_file(vault: Vault) -> None:
    untyped = [d.path for d in vault.reader.list_documents(filters={"type": None})]
    assert untyped == []


def test_the_okf_counts_hold_no_linked_dot_file(vault: Vault) -> None:
    stats = vault.reader.okf_stats()
    assert stats is not None
    assert stats["types"] == {"Note": 3}
    assert stats["untyped_count"] == 0


def test_listings_hold_no_linked_dot_file(vault: Vault) -> None:
    assert _linked(vault.reader.okf_navigation("sub").content) == []
    vault.writer.okf_generate_index(folder="")
    wait_for_writer_drain(vault)
    root = vault.source_dir
    assert "Obs" not in (root / "sub" / "index.md").read_text()
    assert "Citer" not in (root / "sub" / "index.md").read_text()
    assert "alias" not in (root / "index.md").read_text()


def test_citation_lookup_holds_no_linked_dot_file(vault: Vault) -> None:
    result = vault.reader.find_citing_notes(_SOURCE)
    assert result["citing"] == []


async def test_reads_carry_no_okf_annotation(vault: Vault) -> None:
    assert "okf" not in read_payload(vault, "sub/linked.md")
    assert "okf" in read_payload(vault, "sub/plain.md")
    linked = await attach_okf(vault, {"path": "sub/citer.md"}, {"type": "Note"})
    assert "okf" not in linked
    hits = [{"path": "sub/citer.md", "frontmatter": {"type": "Note"}}]
    annotate_hits(hits, derive_annotation, vault.okf_membership)
    assert "okf" not in hits[0]


def test_a_write_through_a_link_is_not_stamped_or_logged(vault: Vault) -> None:
    root = vault.source_dir
    vault.writer.write("alias/new.md", "---\ntype: Note\n---\n# New\n")
    vault.writer.write("sub/linked.md", "---\ntype: Note\n---\n# Linked\n")
    wait_for_writer_drain(vault)
    assert "generated" not in (root / ".obsidian" / "new.md").read_text()
    assert "generated" not in (root / ".obsidian" / "obsnote.md").read_text()
    assert not (root / ".obsidian" / "log.md").exists()
    assert not (root / ".obsidian" / "index.md").exists()


def test_a_written_note_beside_the_links_is_still_stamped(vault: Vault) -> None:
    vault.writer.write("sub/new.md", "---\ntype: Note\n---\n# New\n")
    wait_for_writer_drain(vault)
    assert "generated" in (vault.source_dir / "sub" / "new.md").read_text()


def test_the_store_locates_a_path_where_it_really_lies(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    _seed(root)
    (tmp_path / "far.md").write_text("# Far\n")
    (root / "sub" / "far.md").symlink_to(tmp_path / "far.md")
    store = FileContentEnumerator(root)
    assert store.locate("sub/a.md") == "sub/a.md"
    assert store.locate("sub/linked.md") == ".obsidian/obsnote.md"
    assert store.locate("alias/new.md") == ".obsidian/new.md"
    assert store.locate("sub/far.md") is None


@pytest.mark.parametrize(
    ("path", "real", "root", "member"),
    [
        ("a.md", "a.md", "", True),
        (".d/a.md", ".d/a.md", "", False),
        ("alias/a.md", ".d/a.md", "", False),
        ("sub/a.md", "other/.d/a.md", "", False),
        # A link that leaves the vault is judged by its spelling (#2450).
        ("out/a.md", None, "", True),
        ("kb/a.md", "kb/a.md", "kb", True),
        ("kb/alias/a.md", "kb/.d/a.md", "kb", False),
        # Under a bundle root, only a real location below it is judged.
        ("kb/link.md", ".d/a.md", "kb", True),
        ("kb/.d/a.md", "kb/.d/a.md", "kb", False),
        ("elsewhere.md", "elsewhere.md", "kb", False),
    ],
)
def test_membership_judges_spelling_and_real_location(
    path: str, real: str | None, root: str, member: bool
) -> None:
    membership = BundleMembership({path: real}.get)
    assert membership.contains(path, root) is member
