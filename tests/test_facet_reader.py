"""Unit tests for ReaderFacet (facade-decomposition PR3a, issue #604)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.exceptions import (
    EmbeddingsNotConfiguredError,
    IndexUnavailableError,
    InvalidRequestError,
)
from markdown_vault_mcp.facets.reader import ReaderFacet
from markdown_vault_mcp.types import NoteContext, SubtreeToc, VaultStats
from markdown_vault_mcp.vault import Vault, VaultSettings

if TYPE_CHECKING:
    from pathlib import Path


class TestReaderFacetAccessor:
    def test_accessor_returns_reader_facet(self, built: Vault) -> None:
        assert isinstance(built.reader, ReaderFacet)

    def test_accessor_is_stable(self, built: Vault) -> None:
        assert built.reader is built.reader


class TestReaderFacetBehaviour:
    def test_search_returns_list(self, built: Vault) -> None:
        assert isinstance(built.reader.search("frontmatter"), list)

    def test_read_existing_document(self, built: Vault) -> None:
        note = built.reader.read("full_frontmatter.md")
        assert note is not None
        assert note.path == "full_frontmatter.md"

    def test_read_missing_returns_none(self, built: Vault) -> None:
        assert built.reader.read("does/not/exist.md") is None

    def test_get_metadata_returns_document_meta(self, built: Vault) -> None:
        meta = built.reader.get_metadata("full_frontmatter.md")
        assert meta is not None
        assert meta.path == "full_frontmatter.md"
        assert meta.title
        assert isinstance(meta.folder, str)
        assert isinstance(meta.frontmatter, dict)
        assert meta.frontmatter, "full_frontmatter.md has frontmatter"

    def test_get_metadata_missing_returns_none(self, built: Vault) -> None:
        assert built.reader.get_metadata("does/not/exist.md") is None

    def test_list_documents_returns_list(self, built: Vault) -> None:
        assert isinstance(built.reader.list_documents(), list)

    def test_list_folders_returns_list(self, built: Vault) -> None:
        assert isinstance(built.reader.list_folders(), list)

    def test_list_tags_refuses_an_unindexed_field(self, tmp_path: Path) -> None:
        # OKF off and nothing configured: no frontmatter field is indexed
        # (#1599). Under auto the OKF keys are always indexed (#2487).
        vault = Vault(source_dir=tmp_path, settings=VaultSettings(okf_mode="off"))
        try:
            vault.index.build_index()
            with pytest.raises(InvalidRequestError, match="indexes no frontmatter"):
                vault.reader.list_tags()
        finally:
            vault.close()

    def test_get_recent_returns_list(self, built: Vault) -> None:
        assert isinstance(built.reader.get_recent(), list)

    def test_get_toc_returns_list(self, built: Vault) -> None:
        assert isinstance(built.reader.get_toc("full_frontmatter.md"), list)

    def test_get_toc_folder_returns_dict(self, built: Vault) -> None:
        result = built.reader.get_toc("subfolder")
        assert isinstance(result, SubtreeToc)
        assert isinstance(result.notes, list) and result.truncated is False

    def test_get_similar_refuses_without_embeddings(self, built: Vault) -> None:
        # No embedding provider configured: an opt-in feature left off (#1599).
        with pytest.raises(EmbeddingsNotConfiguredError):
            built.reader.get_similar(
                "full_frontmatter.md", folder="subfolder", filters={"tags": "x"}
            )

    @pytest.mark.medium
    def test_similarity_options_reach_the_search(self, populated_vault: Vault) -> None:
        reader = populated_vault.reader
        for cap in (1, 3):
            (multi,) = reader.get_similar("other.md", chunks_per_file=cap)
            assert (multi.path, len(multi.sections)) == ("multi.md", cap)
        assert reader.get_context("other.md", similar_limit=0).similar == []
        assert len(reader.get_context("other.md").similar) == 1

    def test_get_context_returns_note_context(self, built: Vault) -> None:
        ctx = built.reader.get_context("full_frontmatter.md")
        assert isinstance(ctx, NoteContext)
        assert ctx.path == "full_frontmatter.md"

    def test_stats_returns_vault_stats(self, built: Vault) -> None:
        stats = built.reader.stats()
        assert isinstance(stats, VaultStats)
        assert stats.document_count >= 1

    def test_get_history_empty_without_git(self, built: Vault) -> None:
        # A vault built without a store keeps no history -> [].
        assert built.reader.get_history() == []

    def test_get_diff_empty_without_git(self, built: Vault) -> None:
        # No history -> empty string, after the arguments are checked (#2504).
        assert (
            built.reader.get_diff("full_frontmatter.md", since_revision="abcd1234")
            == ""
        )
        with pytest.raises(InvalidRequestError, match="Exactly one of"):
            built.reader.get_diff("full_frontmatter.md")


class TestReaderFacetAttachments:
    """Writable-vault attachment round-trip; owns its own lifecycle."""

    def test_read_attachment_round_trips(self, vault_path: Path) -> None:
        col = Vault(
            source_dir=vault_path,
            settings=VaultSettings(read_only=False, attachment_extensions=["*"]),
        )
        col.index.build_index()
        try:
            col.writer.write_attachment("facet_read.bin", b"\x01\x02\x03")
            att = col.reader.read_attachment("facet_read.bin")
            assert att.path == "facet_read.bin"
            assert att.size_bytes == 3
        finally:
            col.close()

    def test_read_attachment_bytes_returns_the_raw_bytes(
        self, vault_path: Path
    ) -> None:
        col = Vault(
            source_dir=vault_path,
            settings=VaultSettings(read_only=False, attachment_extensions=["*"]),
        )
        col.index.build_index()
        try:
            col.writer.write_attachment("facet_raw.bin", b"\x00\xff\x01")
            assert col.reader.read_attachment_bytes("facet_raw.bin") == b"\x00\xff\x01"
        finally:
            col.close()


class TestReaderFacetReadinessGate:
    def test_bucket3_methods_raise_on_cold_index(self, vault_path: Path) -> None:
        col = Vault(source_dir=vault_path)  # never built
        try:
            with pytest.raises(IndexUnavailableError):
                col.reader.get_toc("full_frontmatter.md")
            with pytest.raises(IndexUnavailableError):
                col.reader.get_similar("full_frontmatter.md")
            with pytest.raises(IndexUnavailableError):
                col.reader.get_context("full_frontmatter.md")
        finally:
            col.close()
