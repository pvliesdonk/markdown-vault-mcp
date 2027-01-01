"""A note whose frontmatter does not parse, through a whole vault (#3225).

What each part does with such a note is tested with that part; these check
that a vault built over a folder joins them up.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.vault import Vault, VaultSettings

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_PROSE = "---\n**Recall** the zebra plan\n---\nBody, see [[ok]].\n"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    root.mkdir()
    (root / "prose.md").write_text(_PROSE, encoding="utf-8")
    (root / "ok.md").write_text("# Ok\nzebra [[prose]]\n", encoding="utf-8")
    return root


@pytest.fixture
def vault(root: Path) -> Iterator[Vault]:
    vault = Vault(source_dir=root, settings=VaultSettings(read_only=False))
    vault.index.build_index()
    try:
        yield vault
    finally:
        vault.close()


@pytest.mark.medium
def test_search_finds_text_inside_the_block_and_says_why_it_was_not_read(
    vault: Vault,
) -> None:
    hits = {hit.path: hit for hit in vault.reader.search("zebra")}
    assert set(hits) == {"ok.md", "prose.md"}
    reason = hits["prose.md"].frontmatter_error
    assert reason is not None
    assert reason.startswith("line 2: ")
    assert hits["ok.md"].frontmatter_error is None


@pytest.mark.medium
def test_its_links_count_in_both_directions(vault: Vault) -> None:
    (outlink,) = vault.graph.get_outlinks("prose.md")
    (backlink,) = vault.graph.get_backlinks("prose.md")
    assert (outlink.target_path, outlink.exists) == ("ok.md", True)
    assert backlink.source_path == "ok.md"


@pytest.mark.medium
def test_it_can_be_renamed_with_the_links_to_it(vault: Vault, root: Path) -> None:
    vault.writer.rename("prose.md", "plan.md", update_links=True)
    assert (root / "plan.md").read_text(encoding="utf-8") == _PROSE
    assert "[[plan]]" in (root / "ok.md").read_text(encoding="utf-8")
