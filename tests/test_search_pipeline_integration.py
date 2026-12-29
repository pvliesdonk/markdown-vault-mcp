"""The ranking pipeline over one long essay and many short notes.

The essay has twelve sections that all match the query, as each short note
does. It may not crowd the notes out of the first results, and no result may
carry more than a snippet of each section.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.fixtures.search_manager import embedded_notes, search_manager

#: Only the essay is long enough to be split: each short note is one chunk.
VAULT = {
    "essay.md": "# Lexicon Essay\n"
    + "\n".join(
        f"## Section {i}\n"
        + "\n".join(
            [
                f"On the etymology of secura: this {i} section "
                "repeats key terms etymology security care."
            ]
            * 30
        )
        for i in range(12)
    )
    + "\n",
    **{
        f"note_{i:02d}.md": f"# Note {i}\n"
        + f"etymology and secura: note {i} discusses security and care in brief.\n" * 8
        for i in range(20)
    },
}


@pytest.mark.small
@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
def test_a_long_essay_leaves_room_for_the_short_notes(mode: Any) -> None:
    manager = search_manager(VAULT, vectors=embedded_notes(VAULT))
    query = "etymology secura security care"
    first = [r.path for r in manager.search(query, mode=mode, limit=10)]
    assert len(set(first)) == len(first) == 10

    everything = manager.search(query, mode=mode, limit=21)
    (essay,) = (r for r in everything if r.path == "essay.md")
    assert len(everything) == 21
    assert len(essay.sections) == 2  # the default cap


@pytest.mark.small
@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
def test_a_section_is_cut_to_a_snippet_by_default(mode: Any) -> None:
    """The default is 200 words; each essay section holds more."""
    manager = search_manager(VAULT, vectors=embedded_notes(VAULT))
    results = manager.search("etymology secura", mode=mode, limit=21)
    (essay,) = (r for r in results if r.path == "essay.md")
    for section in essay.sections:
        assert 50 < len(section.content.split()) <= 220
