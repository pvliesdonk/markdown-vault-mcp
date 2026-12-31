"""A folder's navigation: its authored index.md, or a listing synthesized from the inventory (#1442).

OKF north star: "For navigation, the default should be to serve an existing
index as authored, and synthesize useful navigation when necessary." The
synthesized listing comes from what the store serves, with OKF's own rules
applied, and is never written.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from markdown_vault_core.exceptions import (
    DocumentNotFoundError,
    DocumentUnreadableError,
    InvalidRequestError,
    NoteTooLargeError,
    VaultUnavailableError,
)
from markdown_vault_core.okf_navigation import synthesize_navigation
from markdown_vault_core.types import ListedNote, NavigationEntry
from markdown_vault_core.vault import Vault, VaultSettings
from tests.conftest import _parse_tool_data, wait_for_mcp_writer_drain
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from markdown_vault_core.types import ContentListing

_AUTHORED = "# Guides\n\nStart with [the tour](/guides/tour.md).\n"
_FILES: dict[str, str | bytes] = {
    "index.md": '---\nokf_version: "0.3"\ntitle: Bundle\n---\n# Bundle\n',
    "guides/index.md": _AUTHORED,
    "guides/tour.md": "---\ntype: Guide\ntitle: Tour\n---\n# Tour\n",
    "topics/a.md": (
        "---\ntype: Note\ntitle: Alpha\ndescription: The first one.\n---\n# A\n"
    ),
    "topics/b.md": "# Bravo\n",
    "topics/notitle.md": "---\ntype: Note\n---\n# No title\n",
    "topics/bad.md": "---\ntype: [unclosed\n---\n# Bad\n",
    "topics/log.md": "# Log\n",
    "topics/pic.png": b"\x89PNG",
    "topics/drafts/d.md": "---\ntype: Note\ntitle: Draft\n---\n# D\n",
    "topics/deep/inner/n.md": "---\ntype: Note\ntitle: Inner\n---\n# N\n",
    "topics/indexed/index.md": "# Indexed\n",
    "topics/indexed/x.md": "---\ntype: Note\ntitle: X\n---\n# X\n",
    "_templates/t.md": "---\ntype: Note\ntitle: T\n---\n# T\n",
}


def _write(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")


def _note(path: str, title: str = "T", **frontmatter: object) -> ListedNote:
    return ListedNote(path, title, path.rpartition("/")[0], frontmatter, 0.0)


@pytest.mark.small
class TestSynthesizeNavigation:
    """What a synthesized listing names, from the notes under the folder."""

    def test_names_each_note_with_its_description(self) -> None:
        nav = synthesize_navigation(
            "s",
            [
                _note("s/a.md", "Alpha", description="  The first one. "),
                _note("s/b.md", "Bravo", description=" "),
                _note("s/c.md", "Charlie", description=["not text"]),
            ],
        )
        assert nav.entries == (
            NavigationEntry("s/a.md", "note", "Alpha", "The first one."),
            NavigationEntry("s/b.md", "note", "Bravo", None),
            NavigationEntry("s/c.md", "note", "Charlie", None),
        )
        assert (nav.folder, nav.source) == ("s", "synthesized")
        assert nav.content.startswith("# s\n")
        assert "[Alpha](/s/a.md) - The first one." in nav.content

    def test_links_a_subfolder_to_its_index_where_it_has_one(self) -> None:
        nav = synthesize_navigation(
            "s", [_note("s/with/index.md"), _note("s/bare/deep/n.md")]
        )
        assert nav.entries == (
            NavigationEntry("s/bare", "folder", "bare", None),
            NavigationEntry("s/with", "folder", "with", None),
        )
        assert "(/s/bare/)" in nav.content
        assert "(/s/with/index.md)" in nav.content

    def test_names_no_reserved_file_and_no_dot_path(self) -> None:
        # OKF 0.3 §3.2 rule 4 holds even where an operator serves a dot path.
        paths = ["a.md", "log.md", ".n.md", ".claude/n.md", "sub/.wip/n.md"]
        nav = synthesize_navigation("", [_note(path) for path in paths])
        assert [entry.path for entry in nav.entries] == ["a.md"]

    def test_a_nested_folder_is_titled_by_its_own_name(self) -> None:
        nav = synthesize_navigation("s/t", [_note("s/t/n.md")])
        assert nav.content.startswith("# t\n")
        assert [entry.path for entry in nav.entries] == ["s/t/n.md"]


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    _write(root, _FILES)
    col = Vault(
        source_dir=root,
        settings=VaultSettings(
            read_only=False,
            attachment_extensions=["png"],
            exclude_patterns=["topics/drafts/**"],
            required_frontmatter=["title"],
            templates_folder="_templates",
        ),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


@pytest.mark.medium
def test_serves_an_authored_index_as_written(vault: Vault) -> None:
    nav = vault.reader.okf_navigation("guides")
    assert (nav.folder, nav.source, nav.content, nav.entries) == (
        "guides",
        "authored",
        _AUTHORED,
        (),
    )


@pytest.mark.medium
def test_serves_the_root_index_with_its_frontmatter(vault: Vault) -> None:
    nav = vault.reader.okf_navigation("")
    assert nav.source == "authored"
    assert nav.content == _FILES["index.md"]


@pytest.mark.medium
def test_synthesizes_a_listing_where_no_index_exists(vault: Vault) -> None:
    nav = vault.reader.okf_navigation("topics/")
    assert (nav.folder, nav.source) == ("topics", "synthesized")
    assert nav.entries == (
        NavigationEntry("topics/a.md", "note", "Alpha", "The first one."),
        NavigationEntry("topics/b.md", "note", "Bravo", None),
        NavigationEntry("topics/bad.md", "note", "bad", None),
        NavigationEntry("topics/notitle.md", "note", "No title", None),
        NavigationEntry("topics/deep", "folder", "deep", None),
        NavigationEntry("topics/drafts", "folder", "drafts", None),
        NavigationEntry("topics/indexed", "folder", "indexed", None),
    )
    assert "[Alpha](/topics/a.md) - The first one." in nav.content
    # A subfolder's own index is linked where it exists; otherwise the folder.
    assert "(/topics/indexed/index.md)" in nav.content
    assert "(/topics/deep/)" in nav.content


@pytest.mark.medium
def test_never_writes_a_synthesized_listing(vault: Vault) -> None:
    vault.reader.okf_navigation("topics")
    assert not (vault.source_dir / "topics" / "index.md").exists()


@pytest.mark.medium
def test_a_folder_entry_leads_to_that_folders_navigation(vault: Vault) -> None:
    deep = vault.reader.okf_navigation("topics").entries[-3]
    inner = vault.reader.okf_navigation(deep.path)
    assert [e.path for e in inner.entries] == ["topics/deep/inner"]
    assert [
        e.path for e in vault.reader.okf_navigation("topics/deep/inner").entries
    ] == ["topics/deep/inner/n.md"]


@pytest.mark.medium
def test_never_replaces_an_index_it_cannot_read(vault: Vault) -> None:
    (vault.source_dir / "topics" / "index.md").write_bytes(b"# Topics\n\xff\n")
    with pytest.raises(DocumentUnreadableError):
        vault.reader.okf_navigation("topics")


@pytest.mark.medium
def test_refuses_to_synthesize_from_an_incomplete_walk(
    vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_list = vault._content.list_content

    def incomplete(**kwargs: Any) -> ContentListing:
        return replace(real_list(**kwargs), complete=False)

    monkeypatch.setattr(vault._content, "list_content", incomplete)
    with pytest.raises(VaultUnavailableError, match="'topics'"):
        vault.reader.okf_navigation("topics")
    # An authored index needs no walk.
    assert vault.reader.okf_navigation("guides").source == "authored"


@pytest.mark.medium
@pytest.mark.parametrize("folder", ["nowhere", "topics/a.md", ".hidden", "_templates"])
def test_a_folder_that_holds_nothing_served_is_not_found(
    vault: Vault, folder: str
) -> None:
    (vault.source_dir / ".hidden").mkdir()
    (vault.source_dir / ".hidden" / "n.md").write_text("# N\n", encoding="utf-8")
    with pytest.raises(DocumentNotFoundError, match="list_folders"):
        vault.reader.okf_navigation(folder)


@pytest.mark.medium
def test_refuses_a_folder_with_a_parent_segment(vault: Vault) -> None:
    with pytest.raises(InvalidRequestError):
        vault.reader.okf_navigation("../outside")


@pytest.mark.medium
def test_an_empty_vault_has_empty_root_navigation(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    col = Vault(source_dir=root, settings=VaultSettings(read_only=False))
    try:
        col.index.build_index()
        nav = col.reader.okf_navigation("")
        assert (nav.source, nav.entries) == ("synthesized", ())
    finally:
        col.close()


def _serve(root: Path, monkeypatch: pytest.MonkeyPatch, **env: str) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(root))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
    for key, value in env.items():
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{key}", value)


@pytest.mark.medium
async def test_the_tool_returns_the_navigation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "vault"
    _write(root, {"index.md": '---\nokf_version: "0.3"\n---\n# B\n', "s/a.md": "# A\n"})
    _serve(root, monkeypatch)
    async with Client(make_server()) as client:
        await wait_for_mcp_writer_drain(client)
        authored = _parse_tool_data(await client.call_tool("okf_navigation", {}))
        synthesized = _parse_tool_data(
            await client.call_tool("okf_navigation", {"folder": "s"})
        )
    assert authored["source"] == "authored"
    assert authored["entries"] == []
    assert synthesized["source"] == "synthesized"
    assert synthesized["entries"] == [
        {"path": "s/a.md", "kind": "note", "title": "A", "description": None}
    ]


@pytest.mark.medium
async def test_the_tool_reports_a_missing_folder_to_the_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    root = tmp_path / "vault"
    _write(root, {"a.md": "# A\n"})
    _serve(root, monkeypatch)
    async with Client(make_server()) as client:
        with pytest.raises(ToolError, match="list_folders"):
            await client.call_tool("okf_navigation", {"folder": "nowhere"})
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


@pytest.mark.medium
async def test_the_tool_is_hidden_when_okf_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "vault"
    _write(root, {"a.md": "# A\n"})
    _serve(root, monkeypatch, OKF_MODE="off")
    async with Client(make_server()) as client:
        names = {tool.name for tool in await client.list_tools()}
    assert "okf_navigation" not in names


@pytest.mark.medium
def test_an_index_whose_frontmatter_does_not_parse_is_unreadable(vault: Vault) -> None:
    # Read as read reads it, and never replaced by a listing.
    (vault.source_dir / "topics" / "index.md").write_text(
        "---\ntitle: [unclosed\n---\n# Topics\n", encoding="utf-8"
    )
    with pytest.raises(DocumentUnreadableError):
        vault.reader.okf_navigation("topics")


@pytest.mark.medium
def test_an_index_over_the_read_limit_is_read_by_section(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    _write(root, {"guides/index.md": "# Guides\n\n" + "x" * 200 + "\n"})
    col = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, max_note_read_bytes=64),
    )
    try:
        col.index.build_index()
        with pytest.raises(NoteTooLargeError, match="section"):
            col.reader.okf_navigation("guides")
    finally:
        col.close()
