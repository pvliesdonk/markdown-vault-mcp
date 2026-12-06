"""A write reports the required frontmatter fields it leaves missing (#1606).

With ``required_frontmatter`` configured the index admits only notes carrying
every listed key. A write that creates a note missing one, or removes one from
a note that has it, still lands; its result names the fields as advice. A
change to a note that already lacks one reports nothing new, so a note can be
repaired in steps.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client

from markdown_vault_mcp._required_fields import RequiredFieldsGuard
from markdown_vault_mcp._tools.writer import _write_payload
from markdown_vault_mcp.okf import BundleMembership, OkfState
from markdown_vault_mcp.types import EditResult, WriteResult
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.conftest import wait_for_mcp_writer_drain
from tests.server_factory import make_server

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
    def test_write_without_title_lands_and_reports_it(self, vault: Vault) -> None:
        result = vault.writer.write("new/folder/note.md", "Body.\n")
        assert result.created is True
        assert result.missing_required_fields == ["title"]
        assert (_root(vault) / "new" / "folder" / "note.md").read_text() == "Body.\n"

    def test_write_with_title_reports_nothing(self, vault: Vault) -> None:
        result = vault.writer.write("note.md", "Body.\n", frontmatter={"title": "T"})
        assert result.created is True
        assert result.missing_required_fields is None

    def test_a_null_value_counts_as_present(self, vault: Vault) -> None:
        result = vault.writer.write("note.md", "Body.\n", frontmatter={"title": None})
        assert result.missing_required_fields is None

    def test_text_carrying_its_own_block_reports_nothing(self, vault: Vault) -> None:
        result = vault.writer.write("note.md", "---\ntitle: T\n---\nBody.\n")
        assert result.missing_required_fields is None

    def test_append_create_if_missing_lands_and_reports_it(self, vault: Vault) -> None:
        result = vault.writer.append(
            "inbox/new.md", "See [[x]].\n", create_if_missing=True
        )
        assert result.created is True
        assert result.missing_required_fields == ["title"]
        assert (_root(vault) / "inbox" / "new.md").read_text() == "See [[x]].\n"

    def test_append_create_whose_text_carries_the_block_reports_nothing(
        self, vault: Vault
    ) -> None:
        result = vault.writer.append(
            "new.md", "---\ntitle: New\n---\nBody.\n", create_if_missing=True
        )
        assert result.created is True
        assert result.missing_required_fields is None

    def test_unparseable_block_reports_nothing(self, vault: Vault) -> None:
        # A block that does not parse is a different admission failure.
        result = vault.writer.write("broken.md", "---\ntitle: [unclosed\n---\nB\n")
        assert result.created is True
        assert result.missing_required_fields is None

    def test_report_is_logged_at_info_with_the_setting(
        self, vault: Vault, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.DEBUG, logger="markdown_vault_mcp"):
            vault.writer.write("note.md", "Body.\n")
        records = [
            r
            for r in caplog.records
            if str(r.msg).startswith("write_missing_required_fields")
        ]
        assert len(records) == 1
        assert records[0].levelno == logging.INFO
        assert "MARKDOWN_VAULT_MCP_REQUIRED_FIELDS" in records[0].getMessage()


class TestChange:
    def test_overwrite_dropping_title_lands_and_reports_it(self, vault: Vault) -> None:
        result = vault.writer.write("titled.md", "No title now.\n")
        assert result.missing_required_fields == ["title"]
        assert (_root(vault) / "titled.md").read_text() == "No title now.\n"

    def test_edit_removing_title_lands_and_reports_it(self, vault: Vault) -> None:
        result = vault.writer.edit("titled.md", old_text="title: Titled\n", new_text="")
        assert result.missing_required_fields == ["title"]
        assert "title: Titled" not in (_root(vault) / "titled.md").read_text()

    def test_edit_keeping_title_reports_nothing(self, vault: Vault) -> None:
        result = vault.writer.edit("titled.md", old_text="Body.", new_text="New.")
        assert result.missing_required_fields is None

    def test_append_to_an_untitled_note_reports_nothing(self, vault: Vault) -> None:
        result = vault.writer.append("untitled.md", "More.\n")
        assert result.created is False
        assert result.missing_required_fields is None

    def test_edit_of_an_untitled_note_reports_nothing(self, vault: Vault) -> None:
        result = vault.writer.edit("untitled.md", old_text="Body", new_text="Text")
        assert result.missing_required_fields is None

    def test_overwrite_of_an_untitled_note_reports_nothing(self, vault: Vault) -> None:
        result = vault.writer.write("untitled.md", "Still no title.\n")
        assert result.created is False
        assert result.missing_required_fields is None

    def test_repair_by_adding_the_field_reports_nothing(self, vault: Vault) -> None:
        result = vault.writer.write(
            "untitled.md", "Body.\n", frontmatter={"title": "Fixed"}
        )
        assert result.missing_required_fields is None

    def test_unparseable_stored_block_counts_as_no_fields(self, tmp_path: Path) -> None:
        (tmp_path / "bad.md").write_text("---\ntitle: [unclosed\n---\nBody.\n")
        v = _open(tmp_path)
        try:
            result = v.writer.write("bad.md", "Rewritten without a block.\n")
            assert result.missing_required_fields is None
        finally:
            v.close()

    def test_a_stored_file_that_is_not_utf8_counts_as_no_fields(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "latin1.md").write_bytes(b"---\ntitle: caf\xe9\n---\nBody.\n")
        v = _open(tmp_path)
        try:
            result = v.writer.write("latin1.md", "Rewritten.\n")
            assert result.created is False
            assert result.missing_required_fields is None
        finally:
            v.close()

    def test_removal_is_judged_per_field(self, tmp_path: Path) -> None:
        # The note already lacks title, but it has tags: dropping tags is
        # still a removal, and only tags is reported.
        (tmp_path / "n.md").write_text("---\ntags: [a]\n---\nBody.\n")
        v = _open(tmp_path, required_frontmatter=["title", "tags"])
        try:
            dropped = v.writer.edit("n.md", old_text="tags: [a]\n", new_text="")
            assert dropped.missing_required_fields == ["tags"]
        finally:
            v.close()


class TestScope:
    def test_no_required_fields_reports_nothing(self, tmp_path: Path) -> None:
        v = _open(tmp_path, required_frontmatter=None)
        try:
            result = v.writer.write("note.md", "Body.\n")
            assert result.created is True
            assert result.missing_required_fields is None
        finally:
            v.close()

    def test_an_excluded_path_is_never_admitted_so_never_reported(
        self, tmp_path: Path
    ) -> None:
        v = _open(tmp_path, exclude_patterns=["_templates/**"])
        try:
            result = v.writer.write("_templates/t.md", "Body.\n")
            assert result.missing_required_fields is None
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
            concept = v.writer.write("c.md", "Body.\n", frontmatter={"type": "Concept"})
            assert concept.missing_required_fields is None
            # A non-concept is written as given, without one.
            plain = v.writer.write("plain.md", "Body.\n")
            assert plain.missing_required_fields == ["generated"]
        finally:
            v.close()


class TestReservedFiles:
    @pytest.mark.parametrize("path", ["guides/index.md", "guides/log.md", "log.md"])
    def test_active_bundle_takes_body_only_reserved_files(
        self, tmp_path: Path, path: str
    ) -> None:
        v = _open(tmp_path, okf_mode="on")
        try:
            result = v.writer.write(path, "# Guides\n")
            assert result.created is True
            assert result.missing_required_fields is None
        finally:
            v.close()

    def test_a_declared_bundle_under_auto_is_active(self, tmp_path: Path) -> None:
        (tmp_path / "index.md").write_text(
            "---\nokf_version: '0.3'\ntitle: Root\n---\n# Root\n"
        )
        v = _open(tmp_path, okf_mode="auto")
        try:
            result = v.writer.write("a/index.md", "# A\n")
            assert result.missing_required_fields is None
        finally:
            v.close()

    def test_a_root_index_declaring_okf_is_the_bundle_root(
        self, tmp_path: Path
    ) -> None:
        # The role is read from the written content (OKF north star).
        v = _open(tmp_path, okf_mode="auto")
        try:
            result = v.writer.write("index.md", "---\nokf_version: '0.3'\n---\n")
            assert result.missing_required_fields is None
        finally:
            v.close()

    def test_a_numeric_declaration_counts(self, tmp_path: Path) -> None:
        v = _open(tmp_path, okf_mode="auto")
        try:
            result = v.writer.write(
                "index.md", "# R\n", frontmatter={"okf_version": 0.3}
            )
            assert result.missing_required_fields is None
        finally:
            v.close()

    @pytest.mark.parametrize(
        ("mode", "path", "text"),
        [
            pytest.param(
                "auto", "index.md", "---\nokf_version: ' '\n---\n", id="blank"
            ),
            pytest.param("auto", "index.md", "# Root\n", id="undeclared-root"),
            pytest.param("off", "index.md", "---\nokf_version: '0.3'\n---\n", id="off"),
            pytest.param(
                "auto", "sub/index.md", "---\nokf_version: '0.3'\n---\n", id="sub"
            ),
            pytest.param("auto", "guides/index.md", "# Guides\n", id="no-okf"),
        ],
    )
    def test_a_reserved_name_outside_a_bundle_is_a_note(
        self, tmp_path: Path, mode: str, path: str, text: str
    ) -> None:
        v = _open(tmp_path, okf_mode=mode)
        try:
            assert v.writer.write(path, text).missing_required_fields == ["title"]
        finally:
            v.close()

    def test_a_grant_alone_does_not_make_reserved_files_navigation(
        self, tmp_path: Path
    ) -> None:
        v = _open(tmp_path, okf_mode="auto", okf_write=True)
        try:
            result = v.writer.write("guides/log.md", "# Log\n")
            assert result.missing_required_fields == ["title"]
        finally:
            v.close()

    def test_a_dot_path_index_md_is_not_a_bundle_member(self) -> None:
        # On the guard itself: the client boundary refuses dot paths first.
        guard = RequiredFieldsGuard(
            required=("title",),
            is_excluded=lambda _: False,
            okf_state=lambda: OkfState(mode="on", declared_version=None, active=True),
            membership=BundleMembership(lambda path: path),
        )
        assert guard.check("guides/index.md", "# Guides\n", stored=None) == ()
        assert guard.check(".hidden/index.md", "# Hidden\n", stored=None) == ("title",)


class TestTools:
    async def test_each_write_tool_reports_the_fields(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "titled.md").write_text("---\ntitle: T\n---\nBody.\n")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_REQUIRED_FIELDS", "title")
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_INDEX_PATH", raising=False)
        calls = {
            "write": {"path": "w.md", "content": "Body.\n"},
            "edit": {"path": "titled.md", "old_text": "title: T\n", "new_text": ""},
            "append": {"path": "a.md", "content": "x\n", "create_if_missing": True},
        }
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            results = {
                name: (await client.call_tool(name, args)).structured_content
                for name, args in calls.items()
            }
            kept = (
                await client.call_tool(
                    "write",
                    {"path": "k.md", "content": "B\n", "frontmatter": {"title": "K"}},
                )
            ).structured_content
        for name in calls:
            assert results[name]["missing_required_fields"] == ["title"], name
        assert "missing_required_fields" not in kept

    def test_the_key_is_absent_when_nothing_is_missing(self) -> None:
        assert "missing_required_fields" not in _write_payload(
            WriteResult(path="n.md", created=True)
        )
        assert _write_payload(
            EditResult(path="n.md", replacements=1, missing_required_fields=["title"])
        )["missing_required_fields"] == ["title"]
