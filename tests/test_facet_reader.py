"""What the reader facet asks of the managers it is handed.

The managers are stubs. Which paths the facet admits is tested in
``test_path_policy.py`` and ``test_closed_path_answers.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, create_autospec

import pytest

from markdown_vault_core.exceptions import (
    DocumentNotFoundError,
    IndexUnavailableError,
)
from markdown_vault_core.facets.reader import ReaderFacet
from markdown_vault_core.managers.citations import CitationManager
from markdown_vault_core.managers.document import DocumentManager
from markdown_vault_core.managers.git_query import GitQueryManager
from markdown_vault_core.managers.search import SearchManager
from markdown_vault_core.query_types import NoteGrouping, NoteQuery, PathQuery
from markdown_vault_core.types import HistoryEntry

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.small


class _Managers:
    """A stub of each manager the facet reads through."""

    def __init__(self) -> None:
        self.search: Mock = create_autospec(SearchManager, instance=True)
        self.documents: Mock = create_autospec(DocumentManager, instance=True)
        self.git: Mock = create_autospec(GitQueryManager, instance=True)
        self.citations: Mock = create_autospec(CitationManager, instance=True)

    def facet(self, require_built: Callable[[], None] = lambda: None) -> ReaderFacet:
        """Return a facet over these managers."""
        return ReaderFacet(
            search_mgr=self.search,
            doc_mgr=self.documents,
            git_query_mgr=self.git,
            citation_mgr=self.citations,
            require_built=require_built,
        )


_SEARCH = {
    "limit": 3,
    "mode": "keyword",
    "filters": {"cluster": "fiction"},
    "folder": "sub",
    "chunks_per_file": 2,
    "snippet_words": 5,
}
_LIST = {
    "folder": "sub",
    "pattern": "*.md",
    "include_attachments": True,
    "filters": {"cluster": "fiction"},
}
_SIMILAR = {
    "limit": 3,
    "chunks_per_file": 2,
    "folder": "sub",
    "filters": {"cluster": "fiction"},
}
# Both starting points at once: refusing that is the manager's.
_DIFF = {
    "since_revision": "abcd",
    "since_timestamp": "yesterday",
    "per_revision": True,
    "limit": 3,
}

# The facet's method, its arguments, and the manager's method that gets them.
_HANDED_ON: list[tuple[str, tuple[Any, ...], dict[str, Any], str]] = [
    ("search", ("dogs",), _SEARCH, "search.search"),
    ("get_metadata", ("a.md",), {}, "search.get_metadata"),
    ("list_documents", (), _LIST, "search.list"),
    ("list_folders", (), {}, "search.list_folders"),
    ("list_tags", ("cluster",), {}, "search.list_tags"),
    ("get_recent", (), {"limit": 3, "folder": "sub"}, "search.get_recent"),
    ("stats", (), {}, "search.stats"),
    ("read", ("a.md",), {"section": "Goals"}, "documents.read"),
    ("read_etag", ("a.md",), {}, "documents.read_etag"),
    ("attachment_size", ("a.png",), {}, "documents.attachment_size"),
    ("read_attachment", ("a.png",), {}, "documents.read_attachment"),
    ("read_attachment_bytes", ("a.png",), {}, "documents.read_attachment_bytes"),
    ("read_revision", ("a.md", "abcd"), {"section": "Goals"}, "git.read_at_revision"),
    ("get_diff", ("a.md",), _DIFF, "git.get_diff"),
]
_QUERY = NoteQuery()
_NEEDS_THE_WHOLE_INDEX: list[tuple[str, tuple[Any, ...], dict[str, Any], str]] = [
    ("search_paths", (PathQuery(query="a"),), {}, "search.search_paths"),
    ("query_documents", (_QUERY,), {}, "search.query_documents"),
    ("count_documents_matching", (_QUERY,), {}, "search.count_documents_matching"),
    (
        "aggregate_documents",
        (_QUERY, NoteGrouping(by="folder")),
        {},
        "search.aggregate_documents",
    ),
    ("get_similar", ("a.md",), _SIMILAR, "search.get_similar"),
    (
        "get_context",
        ("a.md",),
        {"similar_limit": 0, "link_limit": 3},
        "search.get_context",
    ),
    ("get_toc", ("sub",), {"max_level": 2, "max_notes": 3}, "documents.get_toc"),
    ("find_citing_notes", ("doi:1",), {}, "citations.find_citing"),
]


def _target(managers: _Managers, name: str) -> Mock:
    manager, method = name.split(".")
    target: Mock = getattr(getattr(managers, manager), method)
    return target


@pytest.mark.parametrize(
    ("method", "args", "options", "target"), _HANDED_ON + _NEEDS_THE_WHOLE_INDEX
)
def test_a_request_and_its_answer_are_passed_on(
    method: str, args: tuple[Any, ...], options: dict[str, Any], target: str
) -> None:
    managers = _Managers()
    answer = getattr(managers.facet(), method)(*args, **options)
    asked = _target(managers, target)
    asked.assert_called_once_with(*args, **options)
    assert answer is asked.return_value


@pytest.mark.parametrize(
    ("method", "args", "options", "target"), _NEEDS_THE_WHOLE_INDEX
)
def test_what_needs_the_whole_index_is_refused_before_it_is_built(
    method: str, args: tuple[Any, ...], options: dict[str, Any], target: str
) -> None:
    managers = _Managers()
    gate = Mock(side_effect=IndexUnavailableError("not built", reason="never_built"))
    with pytest.raises(IndexUnavailableError):
        getattr(managers.facet(gate), method)(*args, **options)
    _target(managers, target).assert_not_called()


def test_a_history_is_asked_for_with_its_limits() -> None:
    managers = _Managers()
    entry = HistoryEntry("abcd", "2026-01-02", "Ada", "msg", ["a.md"])
    managers.git.get_history.return_value = [entry]
    limits: dict[str, Any] = {"since": "yesterday", "until": "now", "limit": 3}
    assert managers.facet().get_history("a.md", **limits) == [entry]
    managers.git.get_history.assert_called_once_with("a.md", **limits)


@pytest.mark.parametrize(
    ("check", "asked", "canonical", "looks"),
    [
        ("check_file", "./n//a.md", "n/a.md", "require_file"),
        ("check_folder", "/n//sub/", "n/sub", "require_folder"),
    ],
)
def test_a_check_looks_at_the_canonical_path_and_returns_it(
    check: str, asked: str, canonical: str, looks: str
) -> None:
    managers = _Managers()
    assert getattr(managers.facet(), check)(asked) == canonical
    getattr(managers.documents, looks).assert_called_once_with(canonical)


def test_a_closed_path_is_not_looked_at() -> None:
    managers = _Managers()
    managers.documents.missing_file.side_effect = DocumentNotFoundError.note
    facet = managers.facet()
    with pytest.raises(DocumentNotFoundError, match="Document not found"):
        facet.check_file(".obsidian/w.md")
    with pytest.raises(DocumentNotFoundError, match="Folder not found"):
        facet.check_folder(".obsidian")
    managers.documents.require_file.assert_not_called()
    managers.documents.require_folder.assert_not_called()
