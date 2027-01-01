"""Tests for build_okf_bundle — the OKF bundle-export builder (#963).

Exercises the pure builder against a small writable vault: what is included and
excluded, wikilink rewriting, frontmatter/non-conformant passthrough, folder
scoping, and byte reproducibility. The builder never mutates the vault.
"""

from __future__ import annotations

import io
import zipfile
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.exceptions import DocumentNotFoundError, VaultUnavailableError
from markdown_vault_core.okf_bundle import _safe_abs, build_okf_bundle
from markdown_vault_core.vault import Vault
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections._assembly import settings_from_config

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def source_dir(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    root.mkdir()
    (root / "index.md").write_text('---\nokf_version: "0.2"\n---\n# Index\n')
    (root / "log.md").write_text("# Log\n")
    # Conformant note with a resolvable and an unresolvable wikilink.
    (root / "a.md").write_text(
        "---\ntype: Note\ntags: [x]\n---\n# A\nSee [[b]] and [[ghost]].\n"
    )
    (root / "b.md").write_text("# B\n")  # non-conformant (no type) — kept as-is
    (root / "_conventions.md").write_text("# conventions\n")
    (root / "pic.png").write_bytes(b"\x89PNGDATA")
    guides = root / "guides"
    guides.mkdir()
    (guides / "one.md").write_text("# One\n")
    templates = root / "_templates"
    templates.mkdir()
    (templates / "t.md").write_text("# template\n")
    # Not part of the bundle (OKF 0.3 §3.2 rule 4); the fixtures follow #2525.
    for name in (".dot.md", ".hidden/x.md", "guides/.dot.md", "guides/.nested/x.md"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Note\n")
    return root


@pytest.fixture
def vault(source_dir: Path) -> Iterator[Vault]:
    # Settings as the server builds them: the templates folder is metadata the
    # vault's store does not list.
    config = ProjectConfig(
        source_dir=source_dir, read_only=False, attachment_extensions=("png",)
    )
    col = Vault(
        source_dir=source_dir,
        settings=settings_from_config(config),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


def _members(data: bytes) -> set[str]:
    return set(zipfile.ZipFile(io.BytesIO(data)).namelist())


@pytest.mark.medium
def test_bundle_holds_the_served_members_only(vault: Vault):
    result = build_okf_bundle(vault, folder="")
    # The reserved files and the attachment too, and no conventions file,
    # template or dot path.
    assert _members(result.data) == {
        "index.md",
        "log.md",
        "a.md",
        "b.md",
        "guides/one.md",
        "pic.png",
    }
    assert (result.notes, result.attachments) == (5, 1)


@pytest.mark.medium
def test_bundle_rewrites_resolvable_wikilinks(vault: Vault):
    zf = zipfile.ZipFile(io.BytesIO(build_okf_bundle(vault, folder="").data))
    body = zf.read("a.md").decode("utf-8")
    assert "[b](/b.md)" in body  # resolvable → root-absolute markdown link
    assert "[[b]]" not in body
    assert "[[ghost]]" in body  # unresolvable left untouched


@pytest.mark.medium
def test_bundle_preserves_frontmatter_and_nonconformant(vault: Vault):
    zf = zipfile.ZipFile(io.BytesIO(build_okf_bundle(vault, folder="").data))
    a = zf.read("a.md").decode("utf-8")
    assert a.startswith("---\ntype: Note")  # frontmatter intact
    # A non-conformant note (no OKF type) is included verbatim, not dropped.
    assert zf.read("b.md").decode("utf-8") == "# B\n"


@pytest.mark.medium
def test_bundle_folder_scope(vault: Vault):
    members = _members(build_okf_bundle(vault, folder="guides").data)
    assert members == {"guides/one.md"}


@pytest.mark.medium
@pytest.mark.parametrize("folder", ["nowhere", ".hidden"])
def test_bundle_of_a_folder_that_is_not_served_is_refused(vault: Vault, folder: str):
    with pytest.raises(DocumentNotFoundError, match="Folder not found"):
        build_okf_bundle(vault, folder=folder)


@pytest.mark.medium
def test_bundle_of_a_vault_that_is_away_is_unavailable_not_missing(vault: Vault):
    vault.source_dir.rename(vault.source_dir.with_name("unmounted"))
    with pytest.raises(VaultUnavailableError, match="could not be read"):
        build_okf_bundle(vault)


@pytest.mark.medium
def test_bundle_of_an_empty_folder_is_empty(vault: Vault):
    (vault.source_dir / "empty").mkdir()
    assert not _members(build_okf_bundle(vault, folder="empty").data)


@pytest.mark.medium
def test_bundle_is_byte_reproducible(vault: Vault):
    first = build_okf_bundle(vault, folder="").data
    second = build_okf_bundle(vault, folder="").data
    assert first == second


@pytest.mark.small
def test_safe_abs_rejects_escape(absent_dir: Path):
    with pytest.raises(ValueError, match=r"escapes"):
        _safe_abs(absent_dir, "../outside.md")


@pytest.mark.medium
def test_bundle_reads_attachment_without_encoding(
    vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_path: str) -> None:
        raise AssertionError("encoded read used")

    monkeypatch.setattr(vault.reader, "read_attachment", fail)
    result = build_okf_bundle(vault, folder="")
    with zipfile.ZipFile(io.BytesIO(result.data)) as archive:
        assert archive.read("pic.png") == b"\x89PNGDATA"
