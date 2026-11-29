"""Client writes to a designated generated listing are refused (#1419).

The OKF north star, principle 3: "A client write to a reserved file is refused
only while the server maintains it." The server maintains a folder's
``index.md`` when the operator grants index upkeep and designates that folder
as generated output; an authored listing and every ``log.md`` stay writable,
and the server's own generators are admitted.

The symlink-alias and inactive/undesignated cases are ported from PR #2227 by
salmonumbrella.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from markdown_vault_mcp._tools._outcomes import outcome_error
from markdown_vault_mcp._transfer_contract import TransferSinkError
from markdown_vault_mcp._transfer_sink import VaultTransferSink
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.exceptions import InvalidRequestError, ReadOnlyError
from markdown_vault_mcp.managers.text_replace import ReplaceRequest
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.conftest import wait_for_mcp_writer_drain, wait_for_writer_drain
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from fastmcp import FastMCP

_DECLARED = '---\nokf_version: "0.3"\n---\n# Root\n'
_AUTHORED = "# Authored navigation\n"
_REFUSED = "listing this server generates"


def _vault(
    root: Path,
    *patterns: str,
    index: bool = True,
    log: bool = False,
    read_only: bool = False,
    mode: str = "auto",
) -> Vault:
    vault = Vault(
        source_dir=root,
        settings=VaultSettings(
            read_only=read_only,
            okf_mode=mode,
            okf_maintain_index=index,
            okf_maintain_log=log,
            okf_generated_indexes=patterns,
        ),
    )
    vault.index.build_index()
    return vault


def _text(root: Path, rel: str) -> str:
    return (root / rel).read_text("utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A declared bundle whose ``guides/index.md`` the server generated."""
    path = tmp_path / "vault"
    (path / "guides").mkdir(parents=True)
    (path / "index.md").write_text(_DECLARED, encoding="utf-8")
    (path / "guides" / "note.md").write_text("# Note\n\nNote body\n", "utf-8")
    (path / "other").mkdir()
    (path / "other" / "index.md").write_text(_AUTHORED, encoding="utf-8")
    seed = _vault(path)
    try:
        seed.writer.okf_generate_index(folder="guides")
    finally:
        seed.close()
    return path


@pytest.fixture
def vault(root: Path) -> Iterator[Vault]:
    vault = _vault(root, "guides", "docs")
    try:
        yield vault
    finally:
        vault.close()


class TestClientWritesAreRefused:
    def test_write(self, vault: Vault, root: Path) -> None:
        before = _text(root, "guides/index.md")
        with pytest.raises(InvalidRequestError, match=_REFUSED) as caught:
            vault.writer.write("guides/index.md", "# Mine\n")
        assert _text(root, "guides/index.md") == before
        message = str(caught.value)
        assert "'guides/index.md'" in message
        assert "MARKDOWN_VAULT_MCP" not in message
        assert "OKF_" not in message

    def test_refusal_is_a_change_the_request_outcome(self, vault: Vault) -> None:
        with pytest.raises(InvalidRequestError) as caught:
            vault.writer.write("guides/index.md", "# Mine\n")
        err = outcome_error(caught.value)
        assert err is not None
        assert err.log_level == logging.INFO

    def test_edit_append_delete(self, vault: Vault, root: Path) -> None:
        before = _text(root, "guides/index.md")
        with pytest.raises(InvalidRequestError, match=_REFUSED):
            vault.writer.edit("guides/index.md", old_text="Note", new_text="Mine")
        with pytest.raises(InvalidRequestError, match=_REFUSED):
            vault.writer.append("guides/index.md", "- extra\n")
        with pytest.raises(InvalidRequestError, match=_REFUSED):
            vault.writer.delete("guides/index.md")
        assert _text(root, "guides/index.md") == before

    def test_rename_from_and_onto_a_listing(self, vault: Vault, root: Path) -> None:
        with pytest.raises(InvalidRequestError, match=r"old_path 'guides/index\.md'"):
            vault.writer.rename("guides/index.md", "guides/overview.md")
        (root / "docs").mkdir()
        (root / "loose.md").write_text("# Loose\n", encoding="utf-8")
        vault.index.build_index()
        with pytest.raises(InvalidRequestError, match=r"new_path 'docs/index\.md'"):
            vault.writer.rename("loose.md", "docs/index.md")
        assert (root / "loose.md").is_file()
        assert not (root / "docs" / "index.md").exists()

    def test_creating_a_designated_listing(self, vault: Vault, root: Path) -> None:
        (root / "docs").mkdir()
        with pytest.raises(InvalidRequestError, match=_REFUSED):
            vault.writer.write("docs/index.md", "# Mine\n")
        assert not (root / "docs" / "index.md").exists()

    def test_root_listing_frontmatter_included(self, root: Path) -> None:
        vault = _vault(root, ".")
        try:
            with pytest.raises(InvalidRequestError, match="the vault root"):
                vault.writer.write(
                    "index.md", "# Root\n", frontmatter={"okf_version": "0.3"}
                )
            assert _text(root, "index.md") == _DECLARED
        finally:
            vault.close()


class TestResolvedSpellings:
    """Ported from #2227 (salmonumbrella): an alias is no way around it."""

    def test_directory_and_leaf_aliases(self, vault: Vault, root: Path) -> None:
        (root / "link").symlink_to(root / "guides", target_is_directory=True)
        (root / "alias.md").symlink_to(root / "guides" / "index.md")
        before = _text(root, "guides/index.md")
        for path in ("link/index.md", "alias.md", "./guides//index.md"):
            with pytest.raises(InvalidRequestError, match=_REFUSED):
                vault.writer.write(path, "# Mine\n")
        # A leading slash never reaches the listing: the path guard refuses it.
        with pytest.raises(InvalidRequestError):
            vault.writer.write("/guides/index.md", "# Mine\n")
        assert _text(root, "guides/index.md") == before

    def test_designated_leaf_alias_to_an_authored_listing(self, root: Path) -> None:
        (root / "docs").mkdir()
        (root / "docs" / "index.md").symlink_to(root / "other" / "index.md")
        vault = _vault(root, "docs")
        try:
            vault.writer.write("docs/index.md", "# Changed\n")
            assert "# Changed" in _text(root, "other/index.md")
        finally:
            vault.close()


class TestWhatStaysWritable:
    def test_an_authored_listing(self, vault: Vault, root: Path) -> None:
        vault.writer.write("other/index.md", "# Mine\n")
        assert "# Mine" in _text(root, "other/index.md")

    def test_renaming_a_note_onto_an_authored_place(
        self, vault: Vault, root: Path
    ) -> None:
        (root / "guides" / "keep.md").write_text("# Keep\n\nprecious\n", "utf-8")
        vault.index.build_index()
        vault.writer.rename("guides/keep.md", "fresh/index.md")
        wait_for_writer_drain(vault)
        assert "precious" in _text(root, "fresh/index.md")

    def test_a_log_in_a_designated_folder(self, root: Path) -> None:
        vault = _vault(root, "guides", log=True)
        try:
            vault.writer.write("guides/log.md", "# Log\n\n- curated\n")
            assert "curated" in _text(root, "guides/log.md")
        finally:
            vault.close()

    def test_without_the_index_grant(self, root: Path) -> None:
        vault = _vault(root, "guides", index=False, log=True)
        try:
            vault.writer.write("guides/index.md", "# Mine\n")
            assert "# Mine" in _text(root, "guides/index.md")
        finally:
            vault.close()

    def test_while_the_server_keeps_no_okf_actions(self, root: Path) -> None:
        vault = _vault(root, "guides", mode="off")
        try:
            vault.writer.write("guides/index.md", "# Mine\n")
            assert "# Mine" in _text(root, "guides/index.md")
        finally:
            vault.close()

    def test_without_a_designation(self, root: Path) -> None:
        vault = _vault(root)
        try:
            vault.writer.write("guides/index.md", "# Mine\n")
            assert "# Mine" in _text(root, "guides/index.md")
        finally:
            vault.close()

    def test_read_only_vault_says_read_only(self, root: Path) -> None:
        vault = _vault(root, "guides", read_only=True)
        try:
            with pytest.raises(ReadOnlyError):
                vault.writer.write("guides/index.md", "# Mine\n")
        finally:
            vault.close()


class TestServerGeneratorsAreAdmitted:
    def test_upkeep_regenerates_after_a_note_write(
        self, vault: Vault, root: Path
    ) -> None:
        vault.writer.write("guides/new.md", "# New\n")
        wait_for_writer_drain(vault)
        assert "/guides/new.md" in _text(root, "guides/index.md")

    def test_okf_generate_index(self, vault: Vault, root: Path) -> None:
        (root / "guides" / "index.md").write_text("# Stale\n", encoding="utf-8")
        vault.writer.okf_generate_index(folder="guides")
        assert "/guides/note.md" in _text(root, "guides/index.md")


class TestFolderMoves:
    def test_generated_listing_to_a_designated_place(self, root: Path) -> None:
        vault = _vault(root, "guides", "moved")
        try:
            vault.writer.move_folder("guides", "moved")
            wait_for_writer_drain(vault)
            assert "/moved/note.md" in _text(root, "moved/index.md")
        finally:
            vault.close()

    def test_generated_listing_to_an_undesignated_place(
        self, vault: Vault, root: Path
    ) -> None:
        vault.writer.move_folder("guides", "archive")
        assert (root / "archive" / "index.md").is_file()

    @pytest.mark.parametrize(
        ("source", "destination"),
        [("drafts", "docs"), ("outer", "nest"), ("drafts/", "/docs/")],
    )
    def test_authored_listing_onto_a_designated_place(
        self, root: Path, source: str, destination: str
    ) -> None:
        (root / "drafts").mkdir()
        (root / "drafts" / "index.md").write_text(_AUTHORED, encoding="utf-8")
        (root / "outer" / "drafts").mkdir(parents=True)
        (root / "outer" / "drafts" / "index.md").write_text(_AUTHORED, "utf-8")
        vault = _vault(root, "docs", "nest/**")
        try:
            with pytest.raises(InvalidRequestError, match=f"new_dir '{destination}'"):
                vault.writer.move_folder(source, destination)
            assert not (root / destination.strip("/")).exists()
        finally:
            vault.close()

    def test_moves_freely_without_the_index_grant(self, root: Path) -> None:
        (root / "drafts").mkdir()
        (root / "drafts" / "index.md").write_text(_AUTHORED, encoding="utf-8")
        vault = _vault(root, "docs", index=False, log=True)
        try:
            vault.writer.move_folder("drafts", "docs")
            assert _text(root, "docs/index.md") == _AUTHORED
        finally:
            vault.close()

    def test_read_only_vault_says_read_only(self, root: Path) -> None:
        (root / "drafts").mkdir()
        (root / "drafts" / "index.md").write_text(_AUTHORED, encoding="utf-8")
        vault = _vault(root, "docs", read_only=True)
        try:
            with pytest.raises(ReadOnlyError):
                vault.writer.move_folder("drafts", "docs")
        finally:
            vault.close()


class TestReplaceText:
    @pytest.mark.parametrize(
        ("selection", "listing"),
        [
            ({"folders": ("guides",)}, "guides/index.md"),
            ({"paths": ("guides/index.md", "guides/note.md")}, "guides/index.md"),
            ({"paths": ("link/index.md", "guides/note.md")}, "link/index.md"),
        ],
        ids=["folder", "paths", "alias"],
    )
    def test_listing_refused_note_applied(
        self,
        vault: Vault,
        root: Path,
        selection: dict[str, tuple[str, ...]],
        listing: str,
    ) -> None:
        (root / "link").symlink_to(root / "guides", target_is_directory=True)
        before = _text(root, "guides/index.md")
        request = ReplaceRequest(pattern="Note", replacement="Item", **selection)
        preview = vault.writer.preview_replace(request)
        assert [(r.path, _REFUSED in r.reason) for r in preview.refused] == [
            (listing, True)
        ]
        result = vault.writer.apply_replace(request, preview.plan)
        assert {n.path: n.status for n in result.notes} == {
            listing: "refused",
            "guides/note.md": "applied",
        }
        assert "Item body" in _text(root, "guides/note.md")
        # The listing follows the note it lists, regenerated by the server.
        wait_for_writer_drain(vault)
        assert _text(root, "guides/index.md") == before.replace("[Note]", "[Item]")


class TestUploadLinks:
    @pytest.fixture
    def sink(self, root: Path, vault: Vault) -> VaultTransferSink:
        config = ProjectConfig(
            source_dir=root, read_only=False, write_protect_existing=False
        )
        return VaultTransferSink(config, vault_provider=lambda: vault)

    async def test_link_refused_at_mint(self, sink: VaultTransferSink) -> None:
        with pytest.raises(ToolError, match=_REFUSED) as caught:
            await sink.validate("guides/index.md", "upload")
        assert caught.value.log_level == logging.INFO

    async def test_upload_refused(self, sink: VaultTransferSink, root: Path) -> None:
        before = _text(root, "guides/index.md")
        with pytest.raises(TransferSinkError) as caught:
            await sink.write("guides/index.md", b"# Mine\n")
        assert caught.value.status_code == 422
        assert _text(root, "guides/index.md") == before

    async def test_authored_listing_link_is_minted(
        self, sink: VaultTransferSink
    ) -> None:
        assert await sink.validate("other/index.md", "upload") == "other/index.md"


class TestTools:
    @pytest.fixture
    def server(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> FastMCP:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(root))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_MAINTAIN_INDEX", "true")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_GENERATED_INDEXES", "guides,docs")
        return make_server()

    @pytest.mark.parametrize(
        ("tool", "args"),
        [
            ("write", {"path": "guides/index.md", "content": "# Mine\n"}),
            ("delete", {"path": "guides/index.md"}),
            ("rename", {"old_path": "guides/index.md", "new_path": "x.md"}),
            ("move_folder", {"old_dir": "other", "new_dir": "docs"}),
        ],
    )
    async def test_refusal_reaches_the_model(
        self, server: FastMCP, root: Path, tool: str, args: dict[str, str]
    ) -> None:
        before = _text(root, "guides/index.md")
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            with pytest.raises(ToolError, match=_REFUSED) as caught:
                await client.call_tool(tool, args)
        assert "MARKDOWN_VAULT_MCP" not in str(caught.value)
        assert _text(root, "guides/index.md") == before
