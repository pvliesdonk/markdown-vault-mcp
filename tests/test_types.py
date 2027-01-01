"""Tests for data types."""

from __future__ import annotations

import dataclasses

import pytest

from markdown_vault_core.types import SKIP_CATEGORIES, MoveFolderResult, SkippedFile

pytestmark = pytest.mark.small


def test_move_folder_result_failed_links_defaults_empty() -> None:
    r = MoveFolderResult(old_dir="a", new_dir="b", files_moved=0, updated_links=0)
    assert r.failed_links == []
    # asdict works (the MCP tool serializes via dataclasses.asdict)
    assert dataclasses.asdict(r)["failed_links"] == []


class TestSkippedFile:
    def test_serializes_to_plain_dict(self) -> None:
        sf = SkippedFile(
            path="notes/bad.md",
            category="parse_error",
            detail="while scanning a simple key",
        )
        assert dataclasses.asdict(sf) == {
            "path": "notes/bad.md",
            "category": "parse_error",
            "detail": "while scanning a simple key",
        }

    def test_is_frozen(self) -> None:
        sf = SkippedFile(path="a.md", category="parse_error", detail="x")
        with pytest.raises(dataclasses.FrozenInstanceError):
            sf.path = "b.md"  # type: ignore[misc]

    def test_skip_categories_are_the_legal_values(self) -> None:
        assert {
            "parse_error",
            "encoding_error",
            "missing_frontmatter",
            "internal_error",
        } == SKIP_CATEGORIES
