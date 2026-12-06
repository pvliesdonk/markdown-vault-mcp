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

import pytest
from fastmcp import Client

from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.fts_index import FTSIndex
from markdown_vault_mcp.managers.search import SearchManager
from markdown_vault_mcp.okf import OkfDetector
from markdown_vault_mcp.okf_bundle import build_okf_bundle
from markdown_vault_mcp.scanner import scan_directory
from markdown_vault_mcp.source_probe import FileContentEnumerator
from markdown_vault_mcp.types import ContentEntry, ContentListing, ListedNote
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.conftest import _parse_tool_data, wait_for_mcp_writer_drain
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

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


def test_a_note_the_index_holds_no_row_for_keeps_a_listing_shape(
    vault: Vault,
) -> None:
    rows = {row.path: row for row in vault.reader.list_documents()}
    bad = rows["bad.md"]
    assert isinstance(bad, ListedNote)
    assert (bad.title, bad.folder, bad.frontmatter, bad.content_chars) == (
        "bad",
        "",
        {},
        0,
    )
    assert bad.modified_at > 0
    typed = rows["typed.md"]
    assert isinstance(typed, ListedNote)
    assert (typed.title, typed.frontmatter) == (
        "Typed",
        {"type": "Note", "title": "Typed"},
    )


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


def test_index_exclude_and_metadata_narrow_the_listing(vault: Vault) -> None:
    listed = {row.path for row in vault.reader.list_documents(include_attachments=True)}
    assert not {p for p in listed if p.startswith(("skipped/", "_templates/"))}
    assert vault.reader.list_documents(folder="_templates") == []
    assert vault.reader.list_documents(folder="skipped") == []


def test_folder_and_pattern_select_over_the_inventory(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    _write(
        root, {"a/one.md": "# One\n", "a/b/two.md": "---\nx: [\n---\n", "c.md": "# C\n"}
    )
    col = _vault(root)
    try:
        assert [r.path for r in col.reader.list_documents(folder="a")] == [
            "a/b/two.md",
            "a/one.md",
        ]
        assert [r.path for r in col.reader.list_documents(folder="")] == ["c.md"]
        assert [r.path for r in col.reader.list_documents(pattern="**/two.md")] == [
            "a/b/two.md"
        ]
    finally:
        col.close()


def test_a_note_missing_a_required_field_is_listed_as_not_admitted(
    tmp_path: Path,
) -> None:
    # REQUIRED_FIELDS decides index admission only (account holder, #1610,
    # 30 November 2026): such a note is an ordinary member, needing triage.
    root = tmp_path / "vault"
    _write(
        root,
        {"titled.md": "---\ntitle: T\n---\n", "plain.md": "---\ntype: Idea\n---\n"},
    )
    col = _vault(root, required_frontmatter=["title"])
    try:
        assert _states(col.reader.list_documents()) == {
            "plain.md": "not_admitted",
            "titled.md": "searchable",
        }
        (plain,) = col.reader.list_documents(filters={"type": "Idea"})
        assert (plain.path, plain.frontmatter) == ("plain.md", {"type": "Idea"})
    finally:
        col.close()


def test_the_listing_reads_no_tombstone_and_parses_each_head_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A note the index holds no row for needs only its frontmatter, read once.
    import markdown_vault_mcp.inventory as inventory

    root = tmp_path / "vault"
    _write(root, {"titled.md": "---\ntitle: T\n---\n", "plain.md": "---\nx: 1\n---\n"})
    col = _vault(root, required_frontmatter=["title"])
    parses: list[str] = []
    real_parse = inventory.parse_frontmatter

    def counted(text: str) -> Any:
        parses.append(text)
        return real_parse(text)

    def no_tombstones() -> list[Any]:
        raise AssertionError("the listing read the tombstones")

    try:
        monkeypatch.setattr(col._fts, "list_tombstones", no_tombstones)
        monkeypatch.setattr(inventory, "parse_frontmatter", counted)
        assert _states(col.reader.list_documents()) == {
            "plain.md": "not_admitted",
            "titled.md": "searchable",
        }
        assert len(parses) == 1
    finally:
        col.close()


def test_a_note_written_since_indexing_is_listed_as_not_indexed(vault: Vault) -> None:
    root = vault.source_dir
    (root / "fresh.md").write_text("---\ntype: Idea\n---\n# Fresh\n", encoding="utf-8")
    (root / "plain.md").write_text("# Plain\n", encoding="utf-8")
    rows = {row.path: row for row in vault.reader.list_documents()}
    fresh = rows["fresh.md"]
    assert isinstance(fresh, ListedNote)
    # Titled as the index would title it: its first H1 here.
    assert (fresh.state, fresh.title, fresh.frontmatter) == (
        "not_indexed",
        "Fresh",
        {"type": "Idea"},
    )
    assert [r.path for r in vault.reader.list_documents(filters={"type": "Idea"})] == [
        "fresh.md"
    ]
    assert {r.path for r in vault.reader.list_documents(filters={"type": None})} == {
        "plain.md",
        "untyped.md",
    }


def test_frontmatter_that_could_not_be_read_matches_no_filter(vault: Vault) -> None:
    untyped = vault.reader.list_documents(filters={"type": None})
    assert [r.path for r in untyped] == ["untyped.md"]
    stable = {r.path for r in vault.reader.list_documents(filters={"status": "stable"})}
    assert "typed.md" in stable
    assert not stable & {"bad.md", "binary.md"}


def test_a_note_deleted_since_indexing_is_not_listed(vault: Vault) -> None:
    (vault.source_dir / "typed.md").unlink()
    assert "typed.md" not in _states(vault.reader.list_documents())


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
        ("index.md", "log.md", "typed.md", "untyped.md"), "unavailable"
    )
    listed = vault.reader.list_documents(include_attachments=True)
    assert [row.kind for row in listed if row.kind != "note"] == []


class _PartialStore:
    """A store whose walk missed a folder: it lists ``seen.md`` only."""

    def __init__(self, inner: FileContentEnumerator) -> None:
        self._inner = inner

    def list_content(
        self, *, versions: bool = False, folder: str | None = None
    ) -> ContentListing:
        del versions, folder
        return ContentListing((ContentEntry("seen.md", "note", 7),), complete=False)

    def serves(self, path: str) -> bool:
        return self._inner.serves(path)

    def read_head(self, path: str, limit: int) -> str | None:
        return self._inner.read_head(path, limit)

    def locate(self, path: str) -> str | None:
        return self._inner.locate(path)


def _indexed_manager(root: Path, **kwargs: Any) -> SearchManager:
    fts = FTSIndex(db_path=":memory:")
    for note in scan_directory(root):
        fts.upsert_note(note)
    return SearchManager(
        fts=fts, source_dir=root, okf_detector=OkfDetector(root), **kwargs
    )


def test_an_incomplete_walk_lists_the_notes_it_missed_as_unavailable(
    tmp_path: Path,
) -> None:
    _write(tmp_path, {"seen.md": "# Seen\n", "locked/known.md": "# Known\n"})
    mgr = _indexed_manager(
        tmp_path, content=_PartialStore(FileContentEnumerator(tmp_path))
    )
    assert _states(mgr.list()) == {
        "locked/known.md": "unavailable",
        "seen.md": "searchable",
    }
    assert [r.path for r in mgr.list(folder="locked")] == ["locked/known.md"]


def test_a_complete_walk_drops_what_the_index_holds_but_the_store_does_not(
    tmp_path: Path,
) -> None:
    _write(tmp_path, {"seen.md": "# Seen\n", "gone.md": "# Gone\n"})
    mgr = _indexed_manager(tmp_path)
    (tmp_path / "gone.md").unlink()
    assert _states(mgr.list()) == {"seen.md": "searchable"}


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


def test_the_export_holds_every_served_note(tmp_path: Path) -> None:
    col = _writable(tmp_path)
    try:
        config = ProjectConfig(source_dir=col.source_dir, read_only=False)
        result = build_okf_bundle(col, config, folder="")
        members = set(zipfile.ZipFile(io.BytesIO(result.data)).namelist())
        assert members == {"index.md", "a.md", "b.md", "bad.md", "binary.md"}
    finally:
        col.close()


def test_the_link_converter_keeps_the_notes_the_index_holds(tmp_path: Path) -> None:
    col = _writable(tmp_path)
    try:
        assert col.writer.okf_convert_links().notes_scanned == 3
    finally:
        col.close()


def test_a_generated_listing_lists_the_served_notes(tmp_path: Path) -> None:
    col = _writable(tmp_path)
    try:
        assert col.writer.okf_generate_index(folder="").entries == 4
        body = (col.source_dir / "index.md").read_text(encoding="utf-8")
        # A note whose frontmatter or text could not be read takes its stem.
        for line in ("[A](/a.md)", "[B](/b.md)", "[bad](/bad.md)"):
            assert line in body
        assert "[binary](/binary.md)" in body
    finally:
        col.close()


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
        "bad.md": "malformed",
        "plain.md": "not_admitted",
        "titled.md": "not_indexed",
    }
    assert built == {
        "bad.md": "malformed",
        "late.md": "not_admitted",
        "late-titled.md": "not_indexed",
        "plain.md": "not_admitted",
        "titled.md": "searchable",
    }


def test_a_folder_listing_walks_only_that_folder(tmp_path: Path) -> None:
    _write(tmp_path, {"a/one.md": "# One\n", "b/two.md": "# Two\n"})
    asked: list[str | None] = []
    store = FileContentEnumerator(tmp_path)

    class _Recording(_PartialStore):
        def list_content(
            self, *, versions: bool = False, folder: str | None = None
        ) -> ContentListing:
            asked.append(folder)
            return store.list_content(versions=versions, folder=folder)

    mgr = _indexed_manager(tmp_path, content=_Recording(store))
    assert [n.path for n in mgr.list(folder="a/")] == ["a/one.md"]
    assert [n.path for n in mgr.list(folder="")] == []
    assert asked == ["a", None]
