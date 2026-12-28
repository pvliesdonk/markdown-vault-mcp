"""Dot paths are never indexed, listed, searched or embedded (#2602)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.managers.text_replace import ReplaceRequest
from markdown_vault_mcp.utils import fs
from markdown_vault_mcp.vault import Vault
from tests.fixtures.vectors import metadata_by_path

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from .conftest import MockEmbeddingProvider

_SECRET = "zanzibarquokka"


def _seed(root: Path) -> None:
    (root / "sub").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / ".obsidian" / "plugins" / "p").mkdir(parents=True)
    (root / "note.md").write_text("# Note\n\nplain words\n")
    (root / "sub" / "a.md").write_text(f"# A\n\n{_SECRET} in the open\n")
    (root / ".git" / "notes.md").write_text(f"# G\n\n{_SECRET} in git\n")
    (root / ".obsidian" / "workspace.md").write_text(f"# W\n\n{_SECRET} hidden\n")
    (root / ".obsidian" / "plugins" / "p" / "data.json").write_text("{}")
    (root / "sub" / ".draft.md").write_text(f"# D\n\n{_SECRET} draft\n")
    (root / "sub" / "pic.json").write_text("{}")
    # A name without a dot that leads into the dot folder.
    (root / "alias").symlink_to(root / ".obsidian", target_is_directory=True)
    (root / "sub" / "linked.md").symlink_to(root / ".obsidian" / "workspace.md")


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    _seed(root)
    col = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, index_path=tmp_path / "index.db"),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


_OPEN_NOTES = ["note.md", "sub/a.md"]
#: What an unclosed walk reaches through the links `_seed` makes. A link to a
#: file is listed on every version; a symlinked folder is followed only where
#: the walker follows them (Python 3.13+, `GLOB_SYMLINK_KWARGS`, #508).
_LINKED = {"sub/linked.md"} | (
    {"alias/workspace.md"} if fs._WALK_FOLLOWLINKS else set()
)


def _listed(vault: Vault) -> list[str]:
    return sorted(doc.path for doc in vault.reader.list_documents())


def _indexed(vault: Vault) -> list[str]:
    return sorted(row["path"] for row in vault._fts.list_notes())


@pytest.mark.medium
def test_listing_holds_no_dot_path(vault: Vault) -> None:
    assert _listed(vault) == _OPEN_NOTES


@pytest.mark.medium
def test_search_finds_no_dot_path(vault: Vault) -> None:
    hits = {hit.path for hit in vault.reader.search(_SECRET, mode="keyword")}
    assert hits == {"sub/a.md"}


@pytest.mark.medium
def test_attachment_listing_holds_no_dot_path(vault: Vault) -> None:
    listed = {doc.path for doc in vault.reader.list_documents(include_attachments=True)}
    assert listed == {*_OPEN_NOTES, "sub/pic.json"}


@pytest.mark.medium
def test_folders_hold_no_dot_path(vault: Vault) -> None:
    assert sorted(vault.reader.list_folders()) == ["", "sub"]


@pytest.mark.medium
def test_reindex_keeps_dot_paths_out(vault: Vault) -> None:
    (vault.source_dir / ".obsidian" / "new.md").write_text(f"# N\n\n{_SECRET}\n")
    vault.index.reindex()
    assert _listed(vault) == _OPEN_NOTES


@pytest.mark.medium
def test_a_folder_replace_skips_a_link_into_a_dot_folder(vault: Vault) -> None:
    preview = vault.writer.preview_replace(
        ReplaceRequest(pattern=_SECRET, folders=("sub",))
    )
    assert [note.path for note in preview.notes] == ["sub/a.md"]


@pytest.mark.medium
def test_rows_an_earlier_release_indexed_are_dropped_on_reindex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    root = tmp_path / "vault"
    _seed(root)
    settings = VaultSettings(read_only=False, index_path=tmp_path / "index.db")
    with monkeypatch.context() as old_release:
        # v7.1.0: no dot-path exclusion, and links into dot folders followed.
        old_release.setattr("markdown_vault_mcp.vault.closed_patterns", lambda *_a: ())
        before = Vault(source_dir=root, settings=settings)
        before.index.build_index()
        assert ".obsidian/workspace.md" in _indexed(before)
        assert set(_indexed(before)) >= _LINKED
        before.close()
    after = Vault(source_dir=root, settings=settings)
    try:
        after.index.use_existing_index()
        with caplog.at_level(logging.INFO):
            after.index.reindex()
        assert _indexed(after) == _listed(after) == _OPEN_NOTES
        assert {h.path for h in after.reader.search(_SECRET, mode="keyword")} == {
            "sub/a.md"
        }
    finally:
        after.close()


@pytest.mark.medium
def test_the_walker_skips_a_link_into_a_closed_folder(tmp_path: Path) -> None:
    from markdown_vault_mcp._path_policy import closed_patterns

    root = tmp_path / "vault"
    _seed(root)
    closed = [fs.ClosedPattern(p) for p in closed_patterns()]
    found = {
        p.relative_to(root).as_posix() for p in fs.iter_markdown_files(root, closed)
    }
    assert "alias/workspace.md" not in found
    assert "sub/linked.md" not in found
    # A spelled closed path is left to the caller's exclude filter.
    assert ".obsidian/workspace.md" in found


@pytest.mark.medium
def test_the_walker_judges_links_only_by_closed_patterns(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    _seed(root)
    # Plain exclude patterns judge a link's own path, never its target.
    found = {
        p.relative_to(root).as_posix()
        for p in fs.iter_markdown_files(root, [".obsidian/**"])
    }
    assert found >= _LINKED


def _vector_paths(vault: Vault) -> set[str]:
    assert vault._vectors is not None
    return {
        m["path"] for rows in metadata_by_path(vault._vectors).values() for m in rows
    }


@pytest.mark.medium
def test_vectors_an_earlier_release_stored_are_dropped(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mock_provider: MockEmbeddingProvider,
) -> None:
    root = tmp_path / "vault"
    _seed(root)
    settings = VaultSettings(
        read_only=False,
        index_path=tmp_path / "index.db",
        embeddings_path=tmp_path / "embeddings",
    )
    with monkeypatch.context() as old_release:
        old_release.setattr("markdown_vault_mcp.vault.closed_patterns", lambda *_a: ())
        before = Vault(
            source_dir=root, settings=settings, embedding_provider=mock_provider
        )
        before.index.build_index()
        before.index.build_embeddings()
        stored = _vector_paths(before)
        assert {".obsidian/workspace.md", *_LINKED} <= stored
        before.close()
    after = Vault(source_dir=root, settings=settings, embedding_provider=mock_provider)
    try:
        after.index.use_existing_index()
        after.index.reindex()
        assert _vector_paths(after) == set(_OPEN_NOTES)
    finally:
        after.close()


_LEAKS = (".obsidian", ".git", ".draft", "alias/", "linked.md")


@pytest.mark.medium
def test_no_listing_route_names_a_dot_path(vault: Vault) -> None:
    from markdown_vault_mcp.query_types import NoteQuery, PathQuery

    outputs = [
        vault.reader.list_documents(include_attachments=True),
        vault.reader.search(_SECRET, mode="keyword"),
        vault.reader.get_recent(),
        vault.reader.list_folders(),
        vault.reader.stats(),
        vault.reader.search_paths(PathQuery(query="workspace")),
        vault.reader.search_paths(PathQuery(query="md")),
        vault.reader.query_documents(NoteQuery(query=_SECRET, scope="body")),
        vault.graph.get_broken_links(),
        vault.graph.get_orphan_notes(),
        vault.graph.get_most_linked(),
        vault.graph.get_hub_graph(),
    ]
    text = repr(outputs)
    assert [leak for leak in _LEAKS if leak in text] == []


@pytest.mark.medium
def test_the_bundle_export_names_no_dot_path(vault: Vault) -> None:
    import io
    import zipfile

    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.okf_bundle import build_okf_bundle

    config = ProjectConfig(source_dir=vault.source_dir, okf_mode="on")
    names = zipfile.ZipFile(
        io.BytesIO(build_okf_bundle(vault, config, folder="").data)
    ).namelist()
    assert sorted(names) == ["note.md", "sub/a.md", "sub/pic.json"]
