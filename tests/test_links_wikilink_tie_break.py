"""The wikilink tie-break is Obsidian's, observed (#1350).

When several documents match a bare or path-qualified wikilink, the code
picked the shortest path string and the design doc said fewest path
components; neither was sourced, and the pinned fixtures agreed on both.
The maintainer ran the reference page's discriminating fixture on Obsidian
1.13.7 (``app.metadataCache.getFirstLinkpathDest``); the four vaults below
are that run, verbatim, and the rule they fix is:

1. an exact vault path wins (``[[Note]]`` is ``Note.md`` at the root,
   ``[[b/Note]]`` is ``b/Note.md``), even over the source's own folder;
2. otherwise a match in the source note's own folder wins — an ancestor
   folder counts for nothing;
3. otherwise the shortest path string wins: not fewest components, not
   file-tree order.
"""

from __future__ import annotations

from contextlib import closing
from typing import TYPE_CHECKING

import pytest

from tests.fixtures.link_index import link_index, targets

if TYPE_CHECKING:
    from collections.abc import Callable

    from markdown_vault_core.fts_index import FTSIndex

VAULT_1 = {
    "Note.md": "root\n",
    "zzzz/Note.md": "zzzz\n",
    "a/b/Note.md": "a-b\n",
    "src-root.md": "[[Note]]\n",
    "zzzz/src-zzzz.md": "[[Note]]\n",
    "a/b/src-ab.md": "[[Note]]\n",
    "y.md": "y\n",
    "a/x.md": "[[../y]]\n",
    "suffix.md": "[[b/Note]]\n",
}
"""Root ``Note.md`` present; the observed answer is root from everywhere."""

VAULT_2 = {path: text for path, text in VAULT_1.items() if path != "Note.md"}
"""The root ``Note.md`` deleted."""

VAULT_3 = {
    **VAULT_2,
    "b/Note.md": "b\n",
    "aaaaaaaa/Note.md": "aaaaaaaa\n",
    "zzzz/deep/src-deep.md": "[[Note]]\n",
}
VAULT_4 = {**VAULT_2, "b/Note.md": "b\n", "a/b/src-ab-path.md": "[[b/Note]]\n"}


def _resolver(vault: dict[str, str]) -> tuple[FTSIndex, Callable[[str], str]]:
    idx = link_index(vault)

    def target(source: str) -> str:
        found = targets(idx, source)
        assert len(found) == 1, found
        return found[0]

    return idx, target


@pytest.mark.small
class TestVault1RootPresent:
    def test_the_exact_root_path_wins_from_every_folder(self) -> None:
        idx, target = _resolver(VAULT_1)
        with closing(idx):
            assert target("src-root.md") == "Note.md"
            assert target("zzzz/src-zzzz.md") == "Note.md"
            # Even from a/b/, where a/b/Note.md sits beside the source.
            assert target("a/b/src-ab.md") == "Note.md"

    def test_a_relative_wikilink_resolves_against_the_source(self) -> None:
        idx, target = _resolver(VAULT_1)
        with closing(idx):
            assert target("a/x.md") == "y.md"

    def test_a_path_suffix_matches_when_no_exact_path_exists(self) -> None:
        idx, target = _resolver(VAULT_1)
        with closing(idx):
            assert target("suffix.md") == "a/b/Note.md"


@pytest.mark.small
class TestVault2RootDeleted:
    def test_own_folder_then_shortest_string(self) -> None:
        idx, target = _resolver(VAULT_2)
        with closing(idx):
            # No own-folder match at the root: shortest string, and it is
            # a/b/Note.md (11) over zzzz/Note.md (12) — not fewest components.
            assert target("src-root.md") == "a/b/Note.md"
            # Own folder beats the shorter string.
            assert target("zzzz/src-zzzz.md") == "zzzz/Note.md"
            assert target("a/b/src-ab.md") == "a/b/Note.md"


@pytest.mark.small
class TestVault3MoreCandidates:
    def test_shortest_string_not_tree_order_and_no_ancestor_preference(self) -> None:
        idx, target = _resolver(VAULT_3)
        with closing(idx):
            # b/Note.md (9) is the shortest string; a/b/Note.md would be
            # tree order; aaaaaaaa/Note.md would be fewest components.
            assert target("src-root.md") == "b/Note.md"
            assert target("zzzz/src-zzzz.md") == "zzzz/Note.md"
            # zzzz/ is an ancestor of the source, and that counts for nothing.
            assert target("zzzz/deep/src-deep.md") == "b/Note.md"
            assert target("a/b/src-ab.md") == "a/b/Note.md"


@pytest.mark.small
class TestVault4ExactPathBeatsOwnFolder:
    def test_an_exact_path_beats_the_own_folder_suffix_match(self) -> None:
        idx, target = _resolver(VAULT_4)
        with closing(idx):
            assert target("a/b/src-ab-path.md") == "b/Note.md"
            assert target("suffix.md") == "b/Note.md"


@pytest.mark.small
class TestAliasesShareTheTieBreak:
    """By analogy, not observed: own folder, then shortest path."""

    def test_own_folder_alias_wins(self) -> None:
        idx, target = _resolver(
            {
                "short.md": "---\naliases: [AI]\n---\n# S\n",
                "topic/long-name.md": "---\naliases: [AI]\n---\n# L\n",
                "topic/src.md": "See [[AI]].\n",
            }
        )
        with closing(idx):
            assert target("topic/src.md") == "topic/long-name.md"
