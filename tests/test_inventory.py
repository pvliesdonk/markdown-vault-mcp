"""The served content, classified by role, membership and state (#1442).

The classifier reads what the store lists, never the index, for what
exists; the index only says how each note fares in retrieval. "Untyped" is
the annotation's rule (OKF 0.3 §11.2: a null, an empty string and an empty
list are absent).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp._path_policy import PathPolicy
from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.inventory import (
    HEAD_READ_CHARS,
    IndexFacts,
    InventoryEntry,
    InventoryScope,
    NoteFrontmatter,
    classify_entry,
    classify_listing,
    read_frontmatter,
)
from markdown_vault_mcp.source_probe import FileContentEnumerator
from markdown_vault_mcp.types import ContentEntry
from markdown_vault_mcp.utils import is_path_excluded
from markdown_vault_mcp.vault import Vault

if TYPE_CHECKING:
    from pathlib import Path

_NOTHING_INDEXED = IndexFacts(live=frozenset(), tombstones={})
_BUNDLE = InventoryScope(_NOTHING_INDEXED, lambda _path: False, bundle_root="")


def _note(path: str = "n.md") -> ContentEntry:
    return ContentEntry(path, "note", 1)


def _classify(head: str | None, path: str = "n.md") -> InventoryEntry:
    return classify_entry(_note(path), head, _BUNDLE)


@pytest.mark.small
@pytest.mark.parametrize("value", ["null", '""', "[]", "''", "'   '"])
def test_a_null_or_empty_type_is_absent_so_the_note_is_untyped(value: str) -> None:
    entry = _classify(f"---\ntype: {value}\n---\nBody\n")

    assert (entry.role, entry.frontmatter) == ("untyped", "ok")


@pytest.mark.small
def test_a_note_with_a_type_is_a_concept() -> None:
    assert _classify("---\ntype: Guide\n---\nBody\n").role == "concept"


@pytest.mark.small
def test_a_note_without_frontmatter_is_untyped() -> None:
    assert (_classify("Just text.\n").role, _classify("").frontmatter) == (
        "untyped",
        "ok",
    )


@pytest.mark.medium
def test_a_large_typed_note_is_still_a_concept(tmp_path: Path) -> None:
    (tmp_path / "big.md").write_text(
        "---\ntype: Guide\n---\n" + "x" * 70_000 + "\n", encoding="utf-8"
    )
    enumerator = FileContentEnumerator(tmp_path)

    inventory = classify_listing(
        enumerator.list_content(), enumerator.read_head, _BUNDLE
    )

    (entry,) = inventory.entries
    assert (entry.role, entry.frontmatter) == ("concept", "ok")


@pytest.mark.small
def test_a_block_that_does_not_parse_is_malformed_and_untyped() -> None:
    entry = _classify("---\n: [broken\n---\nBody\n")

    assert (entry.role, entry.frontmatter) == ("untyped", "malformed")


@pytest.mark.small
@pytest.mark.parametrize(
    "rest", ["Body\n", "x" * HEAD_READ_CHARS], ids=["whole", "cut-off"]
)
def test_text_between_two_rules_is_no_frontmatter(rest: str) -> None:
    entry = _classify("---\n- a\n- b\n---\n" + rest)

    assert (entry.role, entry.frontmatter) == ("untyped", "ok")


@pytest.mark.small
def test_an_unread_note_has_no_role() -> None:
    entry = _classify(None)

    assert (entry.role, entry.frontmatter) == (None, "unreadable")


@pytest.mark.small
def test_a_block_that_outgrows_the_read_bound_is_unreadable() -> None:
    head = "---\n" + "k: v\n" * HEAD_READ_CHARS

    assert _classify(head).frontmatter == "unreadable"


@pytest.mark.small
def test_an_unclosed_block_within_the_bound_is_no_frontmatter() -> None:
    entry = _classify("---\ntype: Guide\nno closing line\n")

    assert (entry.role, entry.frontmatter) == ("untyped", "ok")


@pytest.mark.small
@pytest.mark.parametrize(
    ("path", "head", "role"),
    [
        ("index.md", "---\ntitle: Root\n---\n# Root\n", "navigation"),
        ("sub/index.md", "# Sub\n", "navigation"),
        ("log.md", "# Log\n", "history"),
        ("sub/log.md", None, "history"),
    ],
)
def test_reserved_names_have_their_reserved_role(
    path: str, head: str | None, role: str
) -> None:
    assert _classify(head, path).role == role


@pytest.mark.small
def test_an_attachment_is_read_for_nothing() -> None:
    entry = classify_entry(ContentEntry("img.png", "attachment", 3), None, _BUNDLE)

    assert (entry.role, entry.frontmatter, entry.retrieval) == (
        "attachment",
        None,
        None,
    )


@pytest.mark.small
def test_a_bundle_root_inside_the_bundle_is_a_structural_problem() -> None:
    nested = _classify('---\nokf_version: "0.3"\n---\n# Inner\n', "inner/index.md")
    root = _classify('---\nokf_version: "0.3"\n---\n# Root\n', "index.md")
    plain = _classify("# Folder\n", "sub/index.md")

    assert nested.problems == ("nested_bundle_root",)
    assert root.problems == plain.problems == ()


@pytest.mark.small
def test_without_a_bundle_nothing_is_a_member_or_nested() -> None:
    scope = InventoryScope(_NOTHING_INDEXED, lambda _path: False, bundle_root=None)

    entry = classify_entry(_note("inner/index.md"), "---\nt: 1\n---\n", scope)

    assert (entry.member, entry.problems) == (False, ())


@pytest.mark.medium
def test_membership_follows_the_dot_prefix_rule(tmp_path: Path) -> None:
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "memory.md").write_text("---\ntype: Note\n---\n")
    (tmp_path / "open.md").write_text("---\ntype: Note\n---\n")
    policy = PathPolicy(tmp_path, no_access=[])
    enumerator = FileContentEnumerator(tmp_path, policy=policy)

    inventory = classify_listing(
        enumerator.list_content(), enumerator.read_head, _BUNDLE
    )

    assert [(e.path, e.role, e.member) for e in inventory.entries] == [
        (".claude/memory.md", "concept", False),
        ("open.md", "concept", True),
    ]


@pytest.mark.medium
def test_a_link_is_presented_as_the_note_it_names(tmp_path: Path) -> None:
    (tmp_path / "real.md").write_text("---\ntype: Note\n---\n")
    (tmp_path / "link.md").symlink_to(tmp_path / "real.md")
    enumerator = FileContentEnumerator(tmp_path)

    inventory = classify_listing(
        enumerator.list_content(), enumerator.read_head, _BUNDLE
    )

    link, real = inventory.entries
    assert (link.path, real.path) == ("link.md", "real.md")
    assert (link.kind, link.role, link.size) == (real.kind, real.role, real.size)


@pytest.mark.small
def test_an_incomplete_walk_stays_incomplete(absent_dir: Path) -> None:
    listing = FileContentEnumerator(absent_dir / "missing").list_content()

    inventory = classify_listing(listing, lambda _path, _limit: None, _BUNDLE)

    assert (inventory.entries, inventory.complete) == ((), False)


@pytest.mark.small
@pytest.mark.parametrize(
    ("facts", "excluded", "state"),
    [
        (IndexFacts(frozenset({"n.md"}), {}), False, "searchable"),
        (
            IndexFacts(frozenset(), {"n.md": "missing_frontmatter"}),
            False,
            "not_admitted",
        ),
        (IndexFacts(frozenset(), {"n.md": "parse_error"}), False, "tombstoned"),
        (IndexFacts(frozenset(), {"n.md": "encoding_error"}), False, "tombstoned"),
        (IndexFacts(frozenset(), {}), True, "index_excluded"),
        (IndexFacts(frozenset(), {}), False, "not_indexed_yet"),
    ],
)
def test_retrieval_state_is_read_from_the_index_as_a_fact(
    facts: IndexFacts, excluded: bool, state: str
) -> None:
    scope = InventoryScope(facts, lambda _path: excluded, bundle_root="")

    assert classify_entry(_note(), "# N\n", scope).retrieval == state


@pytest.mark.medium
def test_the_inventory_reports_what_search_leaves_out(tmp_path: Path) -> None:
    (tmp_path / "drafts").mkdir()
    (tmp_path / "index.md").write_text('---\nokf_version: "0.3"\n---\n# B\n')
    (tmp_path / "ok.md").write_text("---\ntype: Note\ntitle: Ok\n---\n")
    (tmp_path / "notitle.md").write_text("---\ntype: Note\n---\n")
    (tmp_path / "bad.md").write_text("---\n: [broken\n---\n")
    (tmp_path / "drafts" / "d.md").write_text("---\ntype: Note\ntitle: D\n---\n")
    vault = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(
            required_frontmatter=["title"], exclude_patterns=["drafts/**"]
        ),
    )
    try:
        vault.index.build_index()
        excludes = vault.exclude_patterns
        scope = InventoryScope(
            IndexFacts.read(vault._fts),
            lambda path: is_path_excluded(path, excludes),
            bundle_root="",
        )
        enumerator = FileContentEnumerator(tmp_path)
        inventory = classify_listing(
            enumerator.list_content(), enumerator.read_head, scope
        )
    finally:
        vault.close()

    assert [
        (e.path, e.role, e.frontmatter, e.retrieval) for e in inventory.entries
    ] == [
        ("bad.md", "untyped", "malformed", "not_admitted"),
        ("drafts/d.md", "concept", "ok", "index_excluded"),
        ("index.md", "navigation", "ok", "not_admitted"),
        ("notitle.md", "concept", "ok", "not_admitted"),
        ("ok.md", "concept", "ok", "searchable"),
    ]


@pytest.mark.medium
def test_a_note_the_store_cannot_decode_is_unreadable(tmp_path: Path) -> None:
    (tmp_path / "latin.md").write_bytes(b"---\ntype: Caf\xe9\n---\n")
    enumerator = FileContentEnumerator(tmp_path)

    inventory = classify_listing(
        enumerator.list_content(), enumerator.read_head, _BUNDLE
    )

    (entry,) = inventory.entries
    assert (entry.role, entry.frontmatter) == (None, "unreadable")


@pytest.mark.small
def test_membership_and_nesting_are_relative_to_the_bundle_root() -> None:
    scope = InventoryScope(_NOTHING_INDEXED, lambda _path: False, bundle_root="ref")
    block = "---\ntitle: T\n---\n"

    def judged(path: str) -> tuple[bool, tuple[str, ...]]:
        entry = classify_entry(_note(path), block, scope)
        return entry.member, entry.problems

    assert judged("ref/a.md") == (True, ())
    assert judged("ref/.drafts/b.md") == (False, ())
    assert judged("other.md") == (False, ())
    assert judged("ref/index.md") == (True, ())
    assert judged("ref/sub/index.md") == (True, ("nested_bundle_root",))


@pytest.mark.small
@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (
            "---\ntitle: T\n---\n# Body\n",
            NoteFrontmatter("ok", True, {"title": "T"}, "# Body"),
        ),
        ("# No block\n", NoteFrontmatter("ok", False, {}, "# No block\n")),
        ("---\ntitle: [x\n---\n", NoteFrontmatter("malformed", True, {})),
        ("---\n- a\n---\n", NoteFrontmatter("ok", True, {}, "---\n- a\n---\n")),
        (None, NoteFrontmatter("unreadable", False, {})),
        (
            "---\n" + "k: v\n" * HEAD_READ_CHARS,
            NoteFrontmatter("unreadable", False, {}),
        ),
    ],
)
def test_one_read_gives_the_state_keys_and_body(
    head: str | None, expected: NoteFrontmatter
) -> None:
    assert read_frontmatter(head) == expected
