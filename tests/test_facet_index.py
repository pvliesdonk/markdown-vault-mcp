"""What the index facet asks of the coordinator and the index manager."""

from __future__ import annotations

from typing import Any
from unittest.mock import Mock, create_autospec

import pytest

from markdown_vault_core.facets.index import IndexFacet
from markdown_vault_core.indexing import IndexWriteCoordinator
from markdown_vault_core.managers.index import IndexManager
from markdown_vault_core.types import SkippedFile

pytestmark = pytest.mark.small


def _facet() -> tuple[IndexFacet, Mock, Mock]:
    """The facet, and the coordinator and index manager stubbed under it."""
    coordinator = create_autospec(IndexWriteCoordinator, instance=True)
    index = create_autospec(IndexManager, instance=True)
    return IndexFacet(coordinator=coordinator, index_mgr=index), coordinator, index


@pytest.mark.parametrize(
    ("method", "options"),
    [
        ("is_queryable", {}),
        ("is_drained", {}),
        ("write_generation", {}),
        ("wait_for_drain", {"timeout": 3}),
        ("should_use_background_build", {}),
        ("build_index", {"force": True}),
        ("build_index_async", {"force": True}),
        ("reindex", {}),
        ("reindex_async", {}),
        ("build_embeddings", {"force": True}),
        ("build_embeddings_async", {"force": True}),
    ],
)
def test_a_request_and_its_answer_are_passed_on(
    method: str, options: dict[str, Any]
) -> None:
    facet, coordinator, _index = _facet()
    asked = getattr(coordinator, method)
    assert getattr(facet, method)(**options) is asked.return_value
    asked.assert_called_once_with(**options)


@pytest.mark.parametrize(
    ("method", "options"),
    [
        ("start_background_build_index", {}),
        ("use_existing_index", {}),
        ("wait_until_queryable", {"timeout": 3}),
    ],
)
def test_a_request_without_an_answer_is_passed_on(
    method: str, options: dict[str, Any]
) -> None:
    facet, coordinator, _index = _facet()
    getattr(facet, method)(**options)
    getattr(coordinator, method).assert_called_once_with(**options)


@pytest.mark.parametrize("method", ["embeddings_status", "skipped_files"])
def test_the_index_manager_answers_for_the_index_contents(method: str) -> None:
    facet, _coordinator, index = _facet()
    assert getattr(facet, method)() is getattr(index, method).return_value


def test_the_index_manager_says_which_folder_is_left_out() -> None:
    facet, _coordinator, index = _facet()
    assert facet.leaves_out_folder("drafts") is index.leaves_out_folder.return_value
    index.leaves_out_folder.assert_called_once_with("drafts")


def test_the_status_joins_the_build_state_and_the_skipped_files() -> None:
    facet, coordinator, index = _facet()
    coordinator.get_index_status.return_value = {"status": "queryable"}
    index.skipped_files.return_value = [SkippedFile("a.md", "parse_error", "why")]
    index.skip_status_stale_since = "2026-01-02T03:04:05Z"
    assert facet.get_index_status() == {
        "status": "queryable",
        "skipped_files": [{"path": "a.md", "category": "parse_error", "detail": "why"}],
        "skipped_files_stale_since": "2026-01-02T03:04:05Z",
    }


@pytest.mark.parametrize(
    "internal",
    ["close", "writer", "require_built", "mark_paths_dirty", "rebuild_embeddings"],
)
def test_the_coordinators_internals_are_not_offered(internal: str) -> None:
    facet, coordinator, _index = _facet()
    assert hasattr(coordinator, internal)
    assert not hasattr(facet, internal)
