"""Unit tests for WriterFacet (facade-decomposition PR3a, issue #604).

Most tests exercise the facet through a real Vault (real on-disk effects),
mirroring the flat-method assertions in test_vault.py. The breadcrumb tests
hand the facet its collaborators instead.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import create_autospec

import pytest

from markdown_vault_mcp.exceptions import ReadOnlyError
from markdown_vault_mcp.facets.writer import WriterFacet
from markdown_vault_mcp.managers.document import DocumentManager
from markdown_vault_mcp.types import WriteResult
from markdown_vault_mcp.vault import Vault, VaultSettings

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def writable(vault_path: Path) -> Iterator[Vault]:
    """Writable, indexed vault accepting any attachment extension."""
    col = Vault(
        source_dir=vault_path,
        settings=VaultSettings(read_only=False, attachment_extensions=["*"]),
    )
    col.index.build_index()
    try:
        yield col
    finally:
        col.close()


class TestWriterFacetAccessor:
    def test_accessor_returns_writer_facet(self, writable: Vault) -> None:
        assert isinstance(writable.writer, WriterFacet)

    def test_accessor_is_stable(self, writable: Vault) -> None:
        assert writable.writer is writable.writer


class TestWriterFacetBehaviour:
    def test_write_creates_document(self, writable: Vault, vault_path: Path) -> None:
        result = writable.writer.write("facet_new.md", "# New\n\nbody text.\n")
        assert result.path == "facet_new.md"
        assert "body text" in (vault_path / "facet_new.md").read_text()

    def test_edit_patches_document(self, writable: Vault, vault_path: Path) -> None:
        writable.writer.write("facet_edit.md", "alpha beta\n")
        writable.writer.edit("facet_edit.md", old_text="alpha", new_text="gamma")
        assert "gamma" in (vault_path / "facet_edit.md").read_text()

    def test_append_extends_document(self, writable: Vault, vault_path: Path) -> None:
        writable.writer.write("facet_append.md", "# Log\n")
        result = writable.writer.append("facet_append.md", "- entry\n")
        assert result.created is False
        assert (vault_path / "facet_append.md").read_text() == "# Log\n- entry\n"

    def test_append_create_if_missing(self, writable: Vault) -> None:
        result = writable.writer.append(
            "facet_append_new.md", "# New\n", create_if_missing=True
        )
        assert result.created is True
        assert writable.reader.read("facet_append_new.md") is not None

    def test_delete_removes_document(self, writable: Vault) -> None:
        writable.writer.write("facet_del.md", "x\n")
        writable.writer.delete("facet_del.md")
        assert writable.reader.read("facet_del.md") is None

    def test_rename_moves_document(self, writable: Vault) -> None:
        writable.writer.write("facet_a.md", "x\n")
        writable.writer.rename("facet_a.md", "facet_b.md")
        assert writable.reader.read("facet_a.md") is None
        assert writable.reader.read("facet_b.md") is not None

    def test_write_attachment_creates_file(
        self, writable: Vault, vault_path: Path
    ) -> None:
        result = writable.writer.write_attachment("facet.bin", b"\x00\x01\x02")
        assert result.path == "facet.bin"
        assert (vault_path / "facet.bin").read_bytes() == b"\x00\x01\x02"


@pytest.mark.small
class TestTheBreadcrumbOfAnOverwrite:
    """How the facet uses the resolver it is handed (#1137)."""

    @pytest.mark.parametrize(("created", "named"), [(False, "abcd"), (True, None)])
    def test_only_an_overwrite_names_what_it_replaced(
        self, created: bool, named: str | None
    ) -> None:
        documents = create_autospec(DocumentManager, instance=True)
        documents.write.return_value = WriteResult(path="note.md", created=created)
        facet = WriterFacet(documents, previous_revision=lambda _path: "abcd")
        assert facet.write("note.md", "now").previous_revision == named

    def test_a_read_only_vault_refuses_before_it_looks_one_up(self) -> None:
        documents = create_autospec(DocumentManager, instance=True)
        documents.ensure_writable.side_effect = ReadOnlyError("read-only")
        looked_up: list[str] = []

        def resolver(path: str) -> str | None:
            looked_up.append(path)
            return None

        facet = WriterFacet(documents, previous_revision=resolver)
        with pytest.raises(ReadOnlyError):
            facet.write("note.md", "now")
        assert looked_up == []


@pytest.mark.small
def test_a_rename_hands_on_every_choice() -> None:
    documents = create_autospec(DocumentManager, instance=True)
    WriterFacet(documents, previous_revision=lambda _path: None).rename(
        "a.md", "b.md", if_match="etag", update_links=True, tolerate_link_rewrites=True
    )
    documents.rename.assert_called_once_with(
        "a.md", "b.md", if_match="etag", update_links=True, tolerate_link_rewrites=True
    )
