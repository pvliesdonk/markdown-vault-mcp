"""The OKF export enumerates the bundle from the content store (#1442).

What the export holds is what the store serves, with OKF's own rules applied:
the dot prefix decides membership, and the exclude settings, the
required-field setting and index admission decide nothing. A note the index
holds no row for is exported byte for byte. A walk that could not read every
folder, or a member that cannot be read, refuses the export rather than
leaving files out.
"""

from __future__ import annotations

import io
import os
import zipfile
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_mcp._transfer_contract import TransferUnavailableError
from markdown_vault_mcp._transfer_sink import VaultTransferSink
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections._assembly import settings_from_config
from markdown_vault_mcp.exceptions import InvalidRequestError, VaultUnavailableError
from markdown_vault_mcp.okf_bundle import build_okf_bundle
from markdown_vault_mcp.vault import Vault, VaultSettings

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from markdown_vault_mcp.types import ContentListing

_BINARY = b"---\ntype: Note\n---\n\xff\xfe [[a]]\n"
_FILES: dict[str, str | bytes] = {
    "index.md": '---\nokf_version: "0.3"\n---\n# Bundle\n',
    "a.md": "---\ntype: Note\ntitle: A\n---\n# A\nSee [[b]].\n",
    "b.md": "---\ntype: Note\ntitle: B\n---\n# B\n",
    "drafts/d.md": "---\ntype: Note\ntitle: D\n---\n# D\nSee [[a]].\n",
    "notitle.md": "---\ntype: Note\n---\n# No title\nSee [[a]].\n",
    "bad.md": "---\ntype: [unclosed\n---\n# Bad\n",
    "binary.md": _BINARY,
    "bom.md": b"\xef\xbb\xbf---\ntype: Note\ntitle: Bom\n---\n# Bom [[b]]\n",
    "_templates/t.md": "---\ntype: Note\ntitle: T\n---\n# T\n",
    "_conventions.md": "# Conventions\n",
    "pic.png": b"\x89PNGDATA",
}

needs_permissions = pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs POSIX permissions enforced for the current user",
)


def _write(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")


def _config(root: Path) -> ProjectConfig:
    return ProjectConfig(
        source_dir=root,
        read_only=False,
        attachment_extensions=("png",),
        index_exclude=("drafts/**",),
        required_fields=("title",),
    )


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    _write(root, _FILES)
    col = Vault(source_dir=root, settings=settings_from_config(_config(root)))
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


def _archive(vault: Vault, folder: str = "") -> zipfile.ZipFile:
    result = build_okf_bundle(vault, _config(vault.source_dir), folder=folder)
    return zipfile.ZipFile(io.BytesIO(result.data))


@pytest.mark.medium
def test_exports_every_served_member_whatever_the_index_admits(vault: Vault) -> None:
    # Nor the conventions file or the templates folder: metadata the store
    # does not list, so the export judges no configured name itself.
    names = set(_archive(vault).namelist())
    assert names == {
        "index.md",
        "a.md",
        "b.md",
        "drafts/d.md",  # index-excluded
        "notitle.md",  # missing a required field
        "bad.md",  # malformed frontmatter
        "binary.md",  # not UTF-8
        "bom.md",
        "pic.png",
    }


@pytest.mark.medium
def test_exports_an_unindexed_note_byte_for_byte(vault: Vault) -> None:
    archive = _archive(vault)
    for path in ("drafts/d.md", "notitle.md", "bad.md"):
        assert archive.read(path) == (vault.source_dir / path).read_bytes()
    assert archive.read("binary.md") == _BINARY


@pytest.mark.medium
def test_rewrites_links_only_in_notes_the_index_holds(vault: Vault) -> None:
    archive = _archive(vault)
    assert "[b](/b.md)" in archive.read("a.md").decode("utf-8")
    assert "[[a]]" in archive.read("drafts/d.md").decode("utf-8")
    # A rewritten note keeps its byte order mark.
    assert archive.read("bom.md").startswith(b"\xef\xbb\xbf---\n")
    assert b"[b](/b.md)" in archive.read("bom.md")


@pytest.mark.medium
def test_counts_the_members_it_writes(vault: Vault) -> None:
    result = build_okf_bundle(vault, _config(vault.source_dir), folder="")
    assert (result.notes, result.attachments, result.excluded) == (8, 1, 0)


@pytest.mark.medium
def test_a_folder_export_holds_its_excluded_notes(vault: Vault) -> None:
    assert _archive(vault, "drafts").namelist() == ["drafts/d.md"]


@pytest.mark.medium
def test_leaves_out_a_dot_path_the_store_serves(tmp_path: Path) -> None:
    # OKF 0.3 §3.2 rule 4 holds even where an operator serves a dot path.
    root = tmp_path / "vault"
    _write(root, {"a.md": "# A\n", ".claude/notes.md": "# Agent notes\n"})
    col = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, no_access_patterns=[".git"]),
    )
    try:
        col.index.build_index()
        assert any(d.path == ".claude/notes.md" for d in col.reader.list_documents())
        config = ProjectConfig(source_dir=root, read_only=False)
        result = build_okf_bundle(col, config, folder="")
        names = zipfile.ZipFile(io.BytesIO(result.data)).namelist()
        assert names == ["a.md"]
        assert result.excluded == 1
    finally:
        col.close()


def _incomplete(vault: Vault, monkeypatch: pytest.MonkeyPatch) -> None:
    real_list = vault._content.list_content

    def incomplete(**kwargs: Any) -> ContentListing:
        return replace(real_list(**kwargs), complete=False)

    monkeypatch.setattr(vault._content, "list_content", incomplete)


@pytest.mark.medium
def test_refuses_an_incomplete_walk(
    vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    _incomplete(vault, monkeypatch)
    with pytest.raises(VaultUnavailableError, match="the whole vault"):
        build_okf_bundle(vault, _config(vault.source_dir), folder="")
    with pytest.raises(VaultUnavailableError, match="'drafts'"):
        build_okf_bundle(vault, _config(vault.source_dir), folder="drafts")


@pytest.mark.medium
@needs_permissions
def test_refuses_a_folder_it_cannot_read(vault: Vault) -> None:
    locked = vault.source_dir / "drafts"
    locked.chmod(0)
    try:
        with pytest.raises(VaultUnavailableError):
            build_okf_bundle(vault, _config(vault.source_dir), folder="")
    finally:
        locked.chmod(0o700)


@pytest.mark.medium
@needs_permissions
def test_refuses_a_member_it_cannot_read(vault: Vault) -> None:
    locked = vault.source_dir / "b.md"
    locked.chmod(0)
    try:
        with pytest.raises(VaultUnavailableError, match=r"'b\.md'"):
            build_okf_bundle(vault, _config(vault.source_dir), folder="")
    finally:
        locked.chmod(0o600)


@pytest.mark.medium
def test_skips_a_member_deleted_during_the_export(
    vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_list = vault._content.list_content

    def then_delete(**kwargs: Any) -> ContentListing:
        listing = real_list(**kwargs)
        (vault.source_dir / "b.md").unlink()
        return listing

    monkeypatch.setattr(vault._content, "list_content", then_delete)
    names = _archive(vault).namelist()
    assert "b.md" not in names
    assert "a.md" in names


@pytest.mark.medium
def test_an_empty_vault_exports_an_empty_bundle(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    col = Vault(source_dir=root, settings=VaultSettings(read_only=False))
    try:
        col.index.build_index()
        config = ProjectConfig(source_dir=root, read_only=False)
        result = build_okf_bundle(col, config, folder="")
        assert zipfile.ZipFile(io.BytesIO(result.data)).namelist() == []
    finally:
        col.close()


@pytest.mark.medium
async def test_the_download_reports_an_incomplete_walk_as_unavailable(
    vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    _incomplete(vault, monkeypatch)
    sink = VaultTransferSink(_config(vault.source_dir), vault_provider=lambda: vault)
    with pytest.raises(TransferUnavailableError) as exc:
        await sink.read("okf-bundle")
    assert exc.value.status_code == 503


@pytest.mark.medium
def test_the_served_listing_admits_its_folder(vault: Vault) -> None:
    with pytest.raises(InvalidRequestError):
        vault.reader.list_served_content(folder="../outside")
    # A folder closed to clients lists nothing, as a missing one does.
    (vault.source_dir / ".hidden").mkdir()
    (vault.source_dir / ".hidden" / "n.md").write_text("# N\n", encoding="utf-8")
    assert vault.reader.list_served_content(folder=".hidden") == ()
    assert [
        e.path for e in vault.reader.list_served_content(folder="drafts/") or ()
    ] == ["drafts/d.md"]


@pytest.mark.medium
def test_exports_an_indexed_note_whose_bytes_are_no_longer_utf8(vault: Vault) -> None:
    # Changed on disk since it was indexed: written as stored, not decoded.
    (vault.source_dir / "a.md").write_bytes(b"# A\n\xff [[b]]\n")
    assert _archive(vault).read("a.md") == b"# A\n\xff [[b]]\n"
