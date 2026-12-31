"""``list_documents`` lists the content store's inventory (#1442, #1421).

What exists comes from the store; the index supplies metadata where it holds
a row, and ``INDEX_EXCLUDE`` narrows the listing as retrieval policy. A note
the index failed to admit for a reason other than a missing required field
is listed with a state saying why search cannot return it.
"""

from __future__ import annotations

import io
import shutil
import zipfile
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from fastmcp import Client

from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.fts_index import FTSIndex
from markdown_vault_mcp.okf_bundle import build_okf_bundle
from markdown_vault_mcp.types import ContentEntry, ContentListing, ListedNote
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.conftest import _parse_tool_data, wait_for_mcp_writer_drain
from tests.fixtures.link_index import link_index
from tests.fixtures.okf import stub_detector
from tests.fixtures.search_manager import content_store, search_manager
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from markdown_vault_mcp.managers.search import SearchManager

_FILES: dict[str, str | bytes] = {
    "index.md": '---\nokf_version: "0.3"\n---\n# Bundle\n',
    "log.md": "# Log\n",
    "typed.md": "---\ntype: Note\ntitle: Typed\n---\n# Typed\n",
    "untyped.md": "# Untyped\n",
    "bad.md": "---\ntype: [unclosed\n---\n# Bad\n",
    "binary.md": b"---\ntype: Note\n---\n\xff\xfe\n",
    "skipped/hidden.md": "---\ntype: Note\n---\n# Hidden\n",
    "skipped/pic.png": b"\x89PNG",
    "_templates/meeting.md": "---\ntype: Note\n---\n# Meeting\n",
    "_templates/logo.png": b"\x89PNG",
    "pic.png": b"\x89PNG",
}


def _write(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")


def _vault(root: Path, **settings: Any) -> Vault:
    vault = Vault(
        source_dir=root,
        settings=VaultSettings(
            exclude_patterns=["skipped/**"],
            templates_folder="_templates",
            **settings,
        ),
    )
    vault.index.build_index()
    return vault


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    _write(root, _FILES)
    col = _vault(root)
    try:
        yield col
    finally:
        col.close()


def _states(rows: list[Any]) -> dict[str, str]:
    return {row.path: row.state for row in rows if isinstance(row, ListedNote)}


@pytest.mark.medium
def test_notes_the_index_failed_to_admit_are_listed_with_a_state(
    vault: Vault,
) -> None:
    assert _states(vault.reader.list_documents()) == {
        "bad.md": "malformed",
        "binary.md": "unreadable",
        "index.md": "searchable",
        "log.md": "searchable",
        "typed.md": "searchable",
        "untyped.md": "searchable",
    }


@pytest.mark.medium
def test_listed_notes_and_attachments_are_in_path_order(vault: Vault) -> None:
    paths = [row.path for row in vault.reader.list_documents(include_attachments=True)]
    assert paths == [
        "bad.md",
        "binary.md",
        "index.md",
        "log.md",
        "typed.md",
        "untyped.md",
        "pic.png",
    ]


@pytest.mark.medium
def test_index_exclude_and_metadata_narrow_the_listing(vault: Vault) -> None:
    listed = {row.path for row in vault.reader.list_documents(include_attachments=True)}
    assert not {p for p in listed if p.startswith(("skipped/", "_templates/"))}
    assert vault.reader.list_documents(folder="_templates") == []
    assert vault.reader.list_documents(folder="skipped") == []


@pytest.mark.medium
def test_an_unmounted_store_lists_the_indexed_notes_as_unavailable(
    vault: Vault,
) -> None:
    root = vault.source_dir
    for child in root.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()
    states = _states(vault.reader.list_documents())
    assert states == dict.fromkeys(
        ("bad.md", "index.md", "log.md", "typed.md", "untyped.md"), "unavailable"
    )
    listed = vault.reader.list_documents(include_attachments=True)
    assert [row.kind for row in listed if row.kind != "note"] == []


#: What the store lists and the index holds a row for, and what it does not.
_INDEXED = {
    "typed.md": "---\ntype: Note\ntitle: Typed\n---\n# Typed\n",
    "untyped.md": "# Untyped\n",
}
_UNINDEXED: dict[str, str | None] = {
    "bad.md": "---\ntype: [unclosed\n---\n# Bad\n",
    "binary.md": None,
    "fresh.md": "---\ntype: Idea\n---\n# Fresh title\n",
}


def _manager(
    indexed: dict[str, str], listed: dict[str, str | None], **options: Any
) -> SearchManager:
    """A manager whose index and content store hold different notes."""
    return search_manager(indexed, content=content_store(listed), **options)


@pytest.mark.small
def test_a_note_without_an_index_row_is_listed_with_its_state() -> None:
    manager = _manager(_INDEXED, {**_INDEXED, **_UNINDEXED})
    assert [
        (row.path, row.state, row.title, row.frontmatter)
        for row in manager.list()
        if isinstance(row, ListedNote)
    ] == [
        # Its block is text, so it waits for the index as any note does.
        ("bad.md", "not_indexed", "Bad", {}),
        ("binary.md", "unreadable", "binary", {}),
        # Titled as the index would title it: its first H1 here.
        ("fresh.md", "not_indexed", "Fresh title", {"type": "Idea"}),
        ("typed.md", "searchable", "Typed", {"type": "Note", "title": "Typed"}),
        ("untyped.md", "searchable", "Untyped", {}),
    ]


@pytest.mark.small
def test_a_note_without_an_index_row_keeps_a_listing_shape() -> None:
    content = content_store({"a/bad.md": "---\nx: [\n---\n"})
    entry = ContentEntry("a/bad.md", "note", 12, modified_at=7.0)
    content.list_content.return_value = ContentListing((entry,), complete=True)
    (bad,) = search_manager({}, content=content).list()
    assert isinstance(bad, ListedNote)
    assert (bad.folder, bad.modified_at, bad.content_chars) == ("a", 7.0, 0)


@pytest.mark.small
def test_filters_read_unindexed_notes_but_not_unread_frontmatter() -> None:
    manager = _manager(
        _INDEXED,
        {**_INDEXED, **_UNINDEXED},
        okf_detector=stub_detector(),
    )

    def matching(**filters: Any) -> list[str]:
        return [row.path for row in manager.list(filters=filters)]

    assert matching(type="Idea") == ["fresh.md"]
    assert matching(type=None) == ["untyped.md"]
    assert matching(status="stable") == ["fresh.md", "typed.md", "untyped.md"]


@pytest.mark.small
def test_no_filter_matches_unread_frontmatter_that_lacks_a_required_field() -> None:
    """#3225: it lists like a note without properties, but nobody knows that."""
    listed = {"bad.md": "---\ntype: a: b\n---\n", "plain.md": "# Plain\n"}
    manager = _manager(
        {}, listed, okf_detector=stub_detector(), required_frontmatter=["type"]
    )
    assert _states(manager.list()) == dict.fromkeys(listed, "not_admitted")
    assert [row.path for row in manager.list(filters={"type": None})] == ["plain.md"]


@pytest.mark.small
def test_folder_and_pattern_select_over_the_inventory() -> None:
    indexed = {"a/one.md": "# One\n", "c.md": "# C\n"}
    manager = _manager(indexed, {**indexed, "a/b/two.md": "---\nx: [\n---\n"})
    assert [r.path for r in manager.list(folder="a")] == ["a/b/two.md", "a/one.md"]
    assert [r.path for r in manager.list(folder="")] == ["c.md"]
    assert [r.path for r in manager.list(pattern="**/two.md")] == ["a/b/two.md"]


@pytest.mark.small
def test_a_note_missing_a_required_field_is_not_admitted_and_read_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Judged from the note itself, never from the tombstone the index keeps.

    REQUIRED_FIELDS decides index admission only (account holder, #1610,
    30 November 2026): such a note is an ordinary member, needing triage.
    """
    import markdown_vault_mcp.inventory as inventory

    parses: list[str] = []
    real_parse = inventory.parse_frontmatter

    def counted(text: str) -> Any:
        parses.append(text)
        return real_parse(text)

    monkeypatch.setattr(inventory, "parse_frontmatter", counted)
    titled = {"titled.md": "---\ntitle: T\n---\n"}
    index = Mock(spec=FTSIndex, wraps=link_index(titled))
    content = content_store({**titled, "plain.md": "---\ntype: Idea\n---\n"})
    manager = search_manager(
        {}, content=content, fts=index, required_frontmatter=["title"]
    )
    assert _states(manager.list()) == {
        "plain.md": "not_admitted",
        "titled.md": "searchable",
    }
    content.read_head.assert_called_once()
    assert len(parses) == 1
    index.list_tombstones.assert_not_called()
    (plain,) = manager.list(filters={"type": "Idea"})
    assert (plain.path, plain.frontmatter) == ("plain.md", {"type": "Idea"})


@pytest.mark.small
def test_only_an_incomplete_walk_lists_the_notes_it_missed() -> None:
    """What the index holds and the store no longer lists is gone, unless the
    walk missed a folder: then it is unavailable, if the store would serve it."""
    seen = {"seen.md": "# Seen\n"}
    indexed = {**seen, "locked/known.md": "# Known\n", "closed/old.md": "# Old\n"}
    assert _states(_manager(indexed, dict(seen)).list()) == {"seen.md": "searchable"}

    partial = content_store(seen, complete=False)
    partial.serves.side_effect = lambda path: not path.startswith("closed/")
    manager = search_manager(indexed, content=partial)
    assert _states(manager.list()) == {
        "locked/known.md": "unavailable",
        "seen.md": "searchable",
    }
    assert [r.path for r in manager.list(folder="locked")] == ["locked/known.md"]


@pytest.mark.small
def test_a_folder_listing_walks_only_that_folder() -> None:
    notes = {"a/one.md": "# One\n", "b/two.md": "# Two\n"}
    content = content_store(notes)
    manager = search_manager(notes, content=content)
    assert [n.path for n in manager.list(folder="a/")] == ["a/one.md"]
    assert manager.list(folder="") == []
    asked = [call.kwargs["folder"] for call in content.list_content.call_args_list]
    assert asked == ["a", None]


@pytest.mark.medium
async def test_the_tool_reports_each_note_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "vault"
    _write(root, {"good.md": "# Good\n", "bad.md": "---\nx: [\n---\n"})
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(root))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
    async with Client(make_server()) as client:
        await wait_for_mcp_writer_drain(client)
        rows = _parse_tool_data(await client.call_tool("list_documents", {}))
    assert {row["path"]: row["state"] for row in rows} == {
        "bad.md": "malformed",
        "good.md": "searchable",
    }


@pytest.mark.medium
async def test_a_client_reads_notes_with_any_property_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#2951: in the root ``index.md`` such a property refused every client."""
    root = tmp_path / "vault"
    _write(
        root,
        {
            "index.md": "---\ncontent: x\n---\n# Index\n",
            "year.md": "---\n2025: 400\n---\n# Year\n",
        },
    )
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(root))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
    async with Client(make_server()) as client:
        await wait_for_mcp_writer_drain(client)
        rows = _parse_tool_data(await client.call_tool("list_documents", {}))
        year = _parse_tool_data(await client.call_tool("read", {"path": "year.md"}))
    listed = {row["path"]: (row["state"], row["frontmatter"]) for row in rows}
    assert listed == {
        "index.md": ("searchable", {"content": "x"}),
        "year.md": ("searchable", {"2025": 400}),
    }
    assert year["frontmatter"] == {"2025": 400}


def _writable(tmp_path: Path) -> Vault:
    root = tmp_path / "vault"
    _write(
        root,
        {
            "index.md": '---\nokf_version: "0.3"\n---\n# Bundle\n',
            "a.md": "---\ntype: Note\n---\n# A\nSee [[b]].\n",
            "b.md": "# B\n",
            "bad.md": "---\ntype: [unclosed\n---\n# Bad\nSee [[a]].\n",
            "binary.md": b"# Binary\n\xff\xfe\n",
        },
    )
    col = Vault(source_dir=root, settings=VaultSettings(read_only=False))
    col.index.build_index()
    return col


@pytest.mark.medium
def test_the_export_holds_every_served_note(tmp_path: Path) -> None:
    col = _writable(tmp_path)
    try:
        config = ProjectConfig(source_dir=col.source_dir, read_only=False)
        result = build_okf_bundle(col, config, folder="")
        members = set(zipfile.ZipFile(io.BytesIO(result.data)).namelist())
        assert members == {"index.md", "a.md", "b.md", "bad.md", "binary.md"}
    finally:
        col.close()


@pytest.mark.medium
def test_the_link_converter_keeps_the_notes_the_index_holds(tmp_path: Path) -> None:
    col = _writable(tmp_path)
    try:
        assert col.writer.okf_convert_links().notes_scanned == 4
    finally:
        col.close()


@pytest.mark.medium
def test_a_generated_listing_lists_the_served_notes(tmp_path: Path) -> None:
    col = _writable(tmp_path)
    try:
        assert col.writer.okf_generate_index(folder="").entries == 4
        body = (col.source_dir / "index.md").read_text(encoding="utf-8")
        # A note whose text could not be read takes its stem.
        for line in ("[A](/a.md)", "[B](/b.md)", "[Bad](/bad.md)"):
            assert line in body
        assert "[binary](/binary.md)" in body
    finally:
        col.close()


@pytest.mark.medium
def test_a_note_not_indexed_yet_missing_a_required_field_is_not_admitted(
    tmp_path: Path,
) -> None:
    root = tmp_path / "vault"
    _write(
        root,
        {
            "titled.md": "---\ntitle: T\n---\n",
            "plain.md": "# P\n",
            "bad.md": "---\nx: [\n---\n",
        },
    )
    col = Vault(source_dir=root, settings=VaultSettings(required_frontmatter=["title"]))
    try:
        unbuilt = _states(col.reader.list_documents())
        col.index.build_index()
        (root / "late.md").write_text("# Late\n", encoding="utf-8")
        (root / "late-titled.md").write_text("---\ntitle: L\n---\n", encoding="utf-8")
        built = _states(col.reader.list_documents())
    finally:
        col.close()
    assert unbuilt == {
        "bad.md": "not_admitted",
        "plain.md": "not_admitted",
        "titled.md": "not_indexed",
    }
    assert built == {
        "bad.md": "not_admitted",
        "late.md": "not_admitted",
        "late-titled.md": "not_indexed",
        "plain.md": "not_admitted",
        "titled.md": "searchable",
    }
