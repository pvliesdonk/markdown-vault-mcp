"""Tests for LinkManager over an in-memory index, with no Vault.

What the index's own queries select and how they order it is in
``test_graph.py`` and ``test_links.py``. These tests check what the manager
adds: the path it accepts, the arguments it hands on and the values it
returns.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.exceptions import DocumentNotFoundError, InvalidRequestError
from markdown_vault_core.managers.link import LinkManager
from markdown_vault_core.types import (
    BacklinkInfo,
    BrokenLinkInfo,
    MostLinkedNote,
    NoteInfo,
    OutlinkInfo,
)
from tests.fixtures.link_index import link_index
from tests.fixtures.paths import ABSENT_DIR

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.small

#: alpha and beta link to each other; alpha also links to a note in a folder
#: and to one that does not exist; nothing links to or from orphan.
NOTES = {
    "alpha.md": (
        "# Alpha\n\nSee [the beta](beta.md#part) and [[gamma]].\n"
        "Gone: [missing](missing.md).\n"
    ),
    "beta.md": "# Beta\n\nBack to [alpha](alpha.md).\n",
    "sub/gamma.md": "# Gamma\n\nSee [broken](nowhere.md).\n",
    "orphan.md": "---\ntitle: Alone\n---\nNo links.\n",
}


@pytest.fixture
def links() -> LinkManager:
    """A manager over ``NOTES``."""
    return LinkManager(fts=link_index(NOTES), source_dir=ABSENT_DIR)


def test_a_backlink_names_its_source_and_the_link(links: LinkManager) -> None:
    assert links.get_backlinks("beta.md") == [
        BacklinkInfo(
            source_path="alpha.md",
            source_title="Alpha",
            link_text="the beta",
            link_type="markdown",
            fragment="part",
            raw_target="beta.md#part",
        )
    ]


def test_an_outlink_says_whether_its_target_exists(links: LinkManager) -> None:
    found = {link.target_path: link for link in links.get_outlinks("alpha.md")}
    assert found["beta.md"] == OutlinkInfo(
        target_path="beta.md",
        link_text="the beta",
        link_type="markdown",
        fragment="part",
        exists=True,
        raw_target="beta.md#part",
    )
    assert {path: link.exists for path, link in found.items()} == {
        "beta.md": True,
        "sub/gamma.md": True,
        "missing.md": False,
    }


def test_a_broken_link_names_its_source_and_the_missing_target(
    links: LinkManager,
) -> None:
    assert links.get_broken_links(folder="") == [
        BrokenLinkInfo(
            source_path="alpha.md",
            source_title="Alpha",
            target_path="missing.md",
            link_text="missing",
            link_type="markdown",
            fragment=None,
            raw_target="missing.md",
        )
    ]


@pytest.mark.parametrize(
    ("folder", "sources"),
    [
        (None, {"alpha.md", "sub/gamma.md"}),
        ("", {"alpha.md"}),
        ("sub", {"sub/gamma.md"}),
        ("/sub\\", {"sub/gamma.md"}),
        ("elsewhere", set()),
    ],
)
def test_broken_links_are_those_of_the_folder(
    links: LinkManager, folder: str | None, sources: set[str]
) -> None:
    """``""`` is the root alone (#1106); a folder's spelling is folded (#1103)."""
    broken = links.get_broken_links(folder=folder)
    assert {link.source_path for link in broken} == sources


def test_an_orphan_is_a_note(links: LinkManager) -> None:
    (orphan,) = links.get_orphan_notes()
    assert isinstance(orphan, NoteInfo)
    assert (orphan.path, orphan.title) == ("orphan.md", "Alone")


def test_the_most_linked_note_carries_its_count_and_folder() -> None:
    notes = {
        "sub/hub.md": "# Hub\n",
        "a.md": "[hub](sub/hub.md)\n",
        "b.md": "[hub](sub/hub.md) and [a](a.md)\n",
    }
    links = LinkManager(fts=link_index(notes), source_dir=ABSENT_DIR)
    hub = MostLinkedNote(path="sub/hub.md", title="Hub", folder="sub", backlink_count=2)
    assert links.get_most_linked(limit=1) == [hub]
    assert [note.path for note in links.get_most_linked()] == ["sub/hub.md", "a.md"]


def test_a_limit_caps_the_links() -> None:
    notes = {
        "a.md": "[t](t.md) and [b](b.md)\n",
        "b.md": "[t](t.md)\n",
        "t.md": "# T\n",
    }
    links = LinkManager(fts=link_index(notes), source_dir=ABSENT_DIR)
    for read, path in ((links.get_backlinks, "t.md"), (links.get_outlinks, "a.md")):
        assert len(read(path)) == 2
        assert len(read(path, limit=1)) == 1


def test_a_connection_is_searched_no_deeper_than_asked(links: LinkManager) -> None:
    chain = ["beta.md", "alpha.md", "sub/gamma.md"]
    assert links.get_connection_path("beta.md", "sub/gamma.md") == chain
    assert links.get_connection_path("beta.md", "sub/gamma.md", max_depth=1) is None


#: Each read of one note's links, called with the path under test.
_READS: dict[str, Callable[[LinkManager, str], object]] = {
    "backlinks": lambda links, path: links.get_backlinks(path),
    "outlinks": lambda links, path: links.get_outlinks(path),
    "connection source": lambda links, path: links.get_connection_path(
        path, "alpha.md"
    ),
    "connection target": lambda links, path: links.get_connection_path(
        "alpha.md", path
    ),
}


@pytest.mark.parametrize("read", _READS.values(), ids=_READS)
@pytest.mark.parametrize(
    ("path", "error", "text"),
    [
        ("../../etc/passwd.md", InvalidRequestError, "Path traversal detected"),
        ("notes.txt", InvalidRequestError, r"Path must end with '\.md'"),
        ("ghost.md", DocumentNotFoundError, "ghost.md"),
        ("Alpha.md", DocumentNotFoundError, r"Alpha\.md"),
    ],
    ids=["outside", "not a note", "not indexed", "in another case"],
)
def test_a_path_that_is_no_note_of_the_vault_is_refused(
    links: LinkManager,
    read: Callable[[LinkManager, str], object],
    path: str,
    error: type[Exception],
    text: str,
) -> None:
    with pytest.raises(error, match=text):
        read(links, path)
