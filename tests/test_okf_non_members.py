"""A path outside the bundle carries no bundle metadata on read (#2451).

OKF 0.3 §3.2 rule 4: "Files and directories whose names start with `.` are
not part of the bundle." Such files stay vault files that search finds, but
the bundle the server presents does not hold them.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core import NoteContext, okf_annotation
from markdown_vault_core.exceptions import DocumentNotFoundError
from markdown_vault_core.okf import matches_okf_filters
from markdown_vault_core.vault import Vault, VaultSettings
from markdown_vault_mcp._cli_read import _context_annotations, read_payload
from markdown_vault_mcp._read_payloads import annotate_hits

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools

_NOTE = "---\ntype: Note\nstatus: stable\n---\n# Note\n\nshared words\n"


@pytest.fixture
def bundle(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    root.mkdir()
    (root / "index.md").write_text('---\nokf_version: "0.3"\n---\n# B\n')
    for rel in ("member.md", ".drafts/hidden.md", "notes/.wip.md"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(_NOTE)
    col = Vault(source_dir=root, settings=VaultSettings())
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


@pytest.mark.small
def test_a_non_member_matches_no_okf_filter() -> None:
    meta = {"type": "Note"}
    assert matches_okf_filters(meta, {"status": "stable"}, path="a.md")
    assert not matches_okf_filters(meta, {"status": "stable"}, path=".d/a.md")
    assert matches_okf_filters(meta, {"status": "stable"})


@pytest.mark.small
@pytest.mark.parametrize(
    ("path", "error"),
    [(".d/a.md", None), ("d/.a.md", None), ("a.md", "line 2: bad")],
    ids=["hidden folder", "hidden note", "unread frontmatter"],
)
def test_okf_says_nothing_about_the_note(path: str, error: str | None) -> None:
    """#3258: an annotation would call unread frontmatter stable and not stale."""
    assert okf_annotation(path, {"type": "Note"}, frontmatter_error=error) is None


@pytest.mark.small
def test_a_member_is_annotated_with_its_sources_on_request() -> None:
    frontmatter = {"type": "Note", "sources": [{"resource": "https://e.org"}]}
    brief = okf_annotation("d/a.md", frontmatter)
    full = okf_annotation("d/a.md", frontmatter, include_sources=True)
    assert brief is not None
    assert full is not None
    assert (brief["type"], brief["sources_count"]) == ("Note", 1)
    assert full["sources"] == frontmatter["sources"]


@pytest.mark.small
def test_only_hits_okf_says_something_about_are_annotated() -> None:
    hits: list[dict[str, Any]] = [
        {"path": "a.md", "frontmatter": {}},
        {"path": ".d/a.md", "frontmatter": {}},
        {"path": "b.md", "frontmatter": {}, "frontmatter_error": "line 2: bad"},
    ]
    annotate_hits(hits, active=True)
    assert ["okf" in hit for hit in hits] == [True, False, False]


@pytest.mark.small
def test_hits_of_a_vault_that_is_no_bundle_stay_as_they_are() -> None:
    hits: list[dict[str, Any]] = [{"path": "a.md", "frontmatter": {}}]
    assert annotate_hits(hits, active=False) == [{"path": "a.md", "frontmatter": {}}]


@pytest.mark.small
def test_cli_context_with_unread_frontmatter_gets_no_annotation() -> None:
    """#3258: a reader command on a local vault follows the same rule."""
    vault: Any = SimpleNamespace(
        get_conventions=lambda _path: [],
        okf_state=lambda: SimpleNamespace(active=True),
    )
    unread: dict[str, Any] = {"frontmatter": {}, "frontmatter_error": "line 2: bad"}
    plain: dict[str, Any] = {"frontmatter": {}, "frontmatter_error": None}
    for data in (unread, plain):
        _context_annotations(vault, data, "a.md")
    assert "okf" not in unread
    assert "okf" in plain


@pytest.mark.medium
def test_read_annotates_members_only(bundle: Vault) -> None:
    assert "okf" in read_payload(bundle, "member.md", max_attachment_size_mb=1.0)
    # A non-member dot path is not readable by a client at all (#2602).
    for path in (".drafts/hidden.md", "notes/.wip.md"):
        with pytest.raises(DocumentNotFoundError):
            read_payload(bundle, path, max_attachment_size_mb=1.0)


@pytest.mark.small
@pytest.mark.parametrize(
    ("error", "annotated"),
    [(None, True), ("line 2: bad", False)],
    ids=["annotated", "nothing to say"],
)
async def test_the_context_of_a_note_has_an_annotation_if_any(
    stub_tools: StubTools, error: str | None, annotated: bool
) -> None:
    stub_tools.vault.okf_state.return_value.active = True
    stub_tools.vault.reader.get_context.return_value = NoteContext(
        path="a.md",
        title="A",
        folder="",
        frontmatter={"type": "Note"},
        modified_at=1.5,
        backlinks=[],
        outlinks=[],
        similar=[],
        folder_notes=[],
        tags={},
        frontmatter_error=error,
    )
    told = (await stub_tools.call("get_context", path="a.md")).structured_content
    assert ("okf" in told) is annotated


@pytest.mark.medium
def test_okf_filters_and_stats_count_members_only(bundle: Vault) -> None:
    listed = {
        note.path for note in bundle.reader.list_documents(filters={"status": "stable"})
    }
    assert "member.md" in listed
    assert not any(p.startswith(".") or "/." in p for p in listed)
    stats = bundle.reader.okf_stats()
    assert stats is not None
    assert stats["types"] == {"Note": 1}
