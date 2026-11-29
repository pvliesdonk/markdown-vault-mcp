"""A write may not leave a note without its required frontmatter fields (#1606).

With ``required_frontmatter`` configured the index admits only notes carrying
every listed key. A write that would create a note missing one, or remove one
from a note that has it, is refused before anything lands; a change to a note
that already lacks one goes through, so it can be repaired in steps.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_mcp._required_fields import RequiredFieldsGuard
from markdown_vault_mcp.exceptions import (
    InvalidRequestError,
    MissingRequiredFieldsError,
)
from markdown_vault_mcp.okf import OkfState
from markdown_vault_mcp.vault import Vault, VaultSettings

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


def _open(root: Path, **settings: Any) -> Vault:
    settings.setdefault("required_frontmatter", ["title"])
    vault = Vault(source_dir=root, settings=VaultSettings(read_only=False, **settings))
    vault.index.build_index()
    return vault


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    root.mkdir()
    (root / "titled.md").write_text("---\ntitle: Titled\n---\nBody.\n")
    (root / "untitled.md").write_text("Body without a title.\n")
    v = _open(root)
    yield v
    v.close()


def _root(vault: Vault) -> Path:
    return vault.source_dir


class TestCreate:
    def test_write_without_title_is_refused_and_leaves_nothing(
        self, vault: Vault
    ) -> None:
        with pytest.raises(MissingRequiredFieldsError) as info:
            vault.writer.write("new/folder/note.md", "Body.\n")
        assert info.value.missing == ("title",)
        assert "'title'" in str(info.value)
        assert "frontmatter" in str(info.value)
        assert not (_root(vault) / "new").exists()

    def test_the_refusal_is_a_request_to_change(self, vault: Vault) -> None:
        with pytest.raises(InvalidRequestError):
            vault.writer.write("note.md", "Body.\n")

    def test_write_with_title_creates(self, vault: Vault) -> None:
        result = vault.writer.write("note.md", "Body.\n", frontmatter={"title": "T"})
        assert result.created is True

    def test_a_null_value_counts_as_present(self, vault: Vault) -> None:
        result = vault.writer.write("note.md", "Body.\n", frontmatter={"title": None})
        assert result.created is True

    def test_text_carrying_its_own_block_creates(self, vault: Vault) -> None:
        result = vault.writer.write("note.md", "---\ntitle: T\n---\nBody.\n")
        assert result.created is True

    def test_append_create_if_missing_is_refused_with_a_write_hint(
        self, vault: Vault
    ) -> None:
        with pytest.raises(MissingRequiredFieldsError) as info:
            vault.writer.append("inbox/new.md", "See [[x]].\n", create_if_missing=True)
        message = str(info.value)
        assert "write" in message
        assert "frontmatter" in message
        assert not (_root(vault) / "inbox").exists()

    def test_append_create_whose_text_carries_the_block_creates(
        self, vault: Vault
    ) -> None:
        result = vault.writer.append(
            "new.md", "---\ntitle: New\n---\nBody.\n", create_if_missing=True
        )
        assert result.created is True

    def test_unparseable_block_is_written_as_given(self, vault: Vault) -> None:
        # A block that does not parse is a different admission failure.
        result = vault.writer.write("broken.md", "---\ntitle: [unclosed\n---\nB\n")
        assert result.created is True

    def test_refusal_is_logged_at_info_with_the_setting(
        self, vault: Vault, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            caplog.at_level(logging.INFO, logger="markdown_vault_mcp"),
            pytest.raises(MissingRequiredFieldsError),
        ):
            vault.writer.write("note.md", "Body.\n")
        records = [
            r for r in caplog.records if "write_refused_required_fields" in r.message
        ]
        assert len(records) == 1
        assert records[0].levelno == logging.INFO
        assert "MARKDOWN_VAULT_MCP_REQUIRED_FIELDS" in records[0].getMessage()


class TestChange:
    def test_overwrite_dropping_title_is_refused(self, vault: Vault) -> None:
        with pytest.raises(MissingRequiredFieldsError) as info:
            vault.writer.write("titled.md", "No title now.\n")
        assert info.value.missing == ("title",)
        assert "title: Titled" in (_root(vault) / "titled.md").read_text()

    def test_edit_removing_title_is_refused(self, vault: Vault) -> None:
        with pytest.raises(MissingRequiredFieldsError):
            vault.writer.edit("titled.md", old_text="title: Titled\n", new_text="")
        assert "title: Titled" in (_root(vault) / "titled.md").read_text()

    def test_edit_keeping_title_goes_through(self, vault: Vault) -> None:
        vault.writer.edit("titled.md", old_text="Body.", new_text="New body.")
        assert "New body." in (_root(vault) / "titled.md").read_text()

    def test_append_to_an_untitled_note_goes_through(self, vault: Vault) -> None:
        result = vault.writer.append("untitled.md", "More.\n")
        assert result.created is False
        assert (_root(vault) / "untitled.md").read_text().endswith("More.\n")

    def test_edit_of_an_untitled_note_goes_through(self, vault: Vault) -> None:
        vault.writer.edit("untitled.md", old_text="Body", new_text="Text")

    def test_overwrite_of_an_untitled_note_goes_through(self, vault: Vault) -> None:
        result = vault.writer.write("untitled.md", "Still no title.\n")
        assert result.created is False

    def test_repair_by_adding_the_field_goes_through(self, vault: Vault) -> None:
        vault.writer.write("untitled.md", "Body.\n", frontmatter={"title": "Fixed"})
        assert "title: Fixed" in (_root(vault) / "untitled.md").read_text()

    def test_unparseable_stored_block_counts_as_no_fields(self, tmp_path: Path) -> None:
        (tmp_path / "bad.md").write_text("---\ntitle: [unclosed\n---\nBody.\n")
        v = _open(tmp_path)
        try:
            v.writer.write("bad.md", "Rewritten without a block.\n")
        finally:
            v.close()

    def test_a_stored_file_that_is_not_utf8_counts_as_no_fields(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "latin1.md").write_bytes(b"---\ntitle: caf\xe9\n---\nBody.\n")
        v = _open(tmp_path)
        try:
            assert v.writer.write("latin1.md", "Rewritten.\n").created is False
        finally:
            v.close()

    def test_removal_is_judged_per_field(self, tmp_path: Path) -> None:
        # The note already lacks title, but it has tags: dropping tags is
        # still a removal.
        (tmp_path / "n.md").write_text("---\ntags: [a]\n---\nBody.\n")
        v = _open(tmp_path, required_frontmatter=["title", "tags"])
        try:
            with pytest.raises(MissingRequiredFieldsError) as info:
                v.writer.edit("n.md", old_text="tags: [a]\n", new_text="")
            assert info.value.missing == ("tags",)
            v.writer.edit("n.md", old_text="Body.", new_text="Text.")
        finally:
            v.close()


class TestScope:
    def test_no_required_fields_refuses_nothing(self, tmp_path: Path) -> None:
        v = _open(tmp_path, required_frontmatter=None)
        try:
            assert v.writer.write("note.md", "Body.\n").created is True
        finally:
            v.close()

    def test_an_excluded_path_is_never_admitted_so_never_refused(
        self, tmp_path: Path
    ) -> None:
        v = _open(tmp_path, exclude_patterns=["_templates/**"])
        try:
            assert v.writer.write("_templates/t.md", "Body.\n").created is True
        finally:
            v.close()

    def test_okf_stamp_is_part_of_the_stored_content(self, tmp_path: Path) -> None:
        v = _open(
            tmp_path,
            required_frontmatter=["generated"],
            okf_mode="on",
            okf_write=True,
        )
        try:
            # A concept is stamped, so it lands with `generated`.
            v.writer.write("c.md", "Body.\n", frontmatter={"type": "Concept"})
            # A non-concept is written as given, without one.
            with pytest.raises(MissingRequiredFieldsError):
                v.writer.write("plain.md", "Body.\n")
        finally:
            v.close()


class TestReservedFiles:
    @pytest.mark.parametrize("path", ["guides/index.md", "guides/log.md", "log.md"])
    def test_active_bundle_takes_body_only_reserved_files(
        self, tmp_path: Path, path: str
    ) -> None:
        v = _open(tmp_path, okf_mode="on")
        try:
            assert v.writer.write(path, "# Guides\n").created is True
        finally:
            v.close()

    def test_a_declared_bundle_under_auto_is_active(self, tmp_path: Path) -> None:
        (tmp_path / "index.md").write_text(
            "---\nokf_version: '0.3'\ntitle: Root\n---\n# Root\n"
        )
        v = _open(tmp_path, okf_mode="auto")
        try:
            assert v.writer.write("a/index.md", "# A\n").created is True
        finally:
            v.close()

    def test_a_root_index_declaring_okf_is_the_bundle_root(
        self, tmp_path: Path
    ) -> None:
        # The role is read from the written content (OKF north star).
        v = _open(tmp_path, okf_mode="auto")
        try:
            assert v.writer.write("index.md", "---\nokf_version: '0.3'\n---\n").created
        finally:
            v.close()

    def test_a_numeric_declaration_counts(self, tmp_path: Path) -> None:
        v = _open(tmp_path, okf_mode="auto")
        try:
            result = v.writer.write(
                "index.md", "# R\n", frontmatter={"okf_version": 0.3}
            )
            assert result.created is True
        finally:
            v.close()

    def test_a_blank_declaration_does_not_count(self, tmp_path: Path) -> None:
        v = _open(tmp_path, okf_mode="auto")
        try:
            with pytest.raises(MissingRequiredFieldsError):
                v.writer.write("index.md", "---\nokf_version: ' '\n---\n")
        finally:
            v.close()

    def test_a_root_index_without_a_declaration_is_a_note(self, tmp_path: Path) -> None:
        v = _open(tmp_path, okf_mode="auto")
        try:
            with pytest.raises(MissingRequiredFieldsError):
                v.writer.write("index.md", "# Root\n")
        finally:
            v.close()

    def test_a_declaration_does_not_count_where_okf_is_off(
        self, tmp_path: Path
    ) -> None:
        v = _open(tmp_path, okf_mode="off")
        try:
            with pytest.raises(MissingRequiredFieldsError):
                v.writer.write("index.md", "---\nokf_version: '0.3'\n---\n")
        finally:
            v.close()

    def test_only_the_vault_root_index_declares(self, tmp_path: Path) -> None:
        v = _open(tmp_path, okf_mode="auto")
        try:
            with pytest.raises(MissingRequiredFieldsError):
                v.writer.write("sub/index.md", "---\nokf_version: '0.3'\n---\n")
        finally:
            v.close()

    def test_index_md_without_okf_is_a_note(self, tmp_path: Path) -> None:
        v = _open(tmp_path, okf_mode="auto")
        try:
            with pytest.raises(MissingRequiredFieldsError):
                v.writer.write("guides/index.md", "# Guides\n")
        finally:
            v.close()

    def test_a_grant_alone_does_not_make_reserved_files_navigation(
        self, tmp_path: Path
    ) -> None:
        v = _open(tmp_path, okf_mode="auto", okf_write=True)
        try:
            with pytest.raises(MissingRequiredFieldsError):
                v.writer.write("guides/log.md", "# Log\n")
        finally:
            v.close()

    def test_a_dot_path_index_md_is_not_a_bundle_member(self) -> None:
        # On the guard itself: the client boundary may refuse dot paths first.
        guard = RequiredFieldsGuard(
            required=("title",),
            is_excluded=lambda _: False,
            okf_state=lambda: OkfState(mode="on", declared_version=None, active=True),
        )
        guard.check("guides/index.md", "# Guides\n", stored=None)
        with pytest.raises(MissingRequiredFieldsError):
            guard.check(".hidden/index.md", "# Hidden\n", stored=None)
