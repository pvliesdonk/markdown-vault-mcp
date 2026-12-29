"""Search controls and the payloads of a read, checked before any I/O or output."""

from __future__ import annotations

import math
import subprocess
import sys
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from markdown_vault_mcp._read_payloads import (
    ReadPayloadError,
    SearchOptions,
    parse_filters,
    validate_search,
)
from tests.fixtures.hypothesis_budget import examples

_HIT: dict[str, Any] = {"path": "a.md", "title": None, "score": 1.0}


@pytest.mark.small
class TestSearchOptions:
    """Which controls are allowed, and which of them a server is asked for."""

    def test_what_was_not_chosen_is_left_out(self) -> None:
        # A server that predates the later options must still take the request.
        assert SearchOptions().arguments("x", 10, None) == {
            "query": "x",
            "limit": 10,
            "folder": None,
            "mode": "keyword",
        }

    def test_what_was_chosen_is_passed_on(self) -> None:
        options = SearchOptions("hybrid", {"kind": "note"}, 1, 0, True)
        assert options.arguments("x", 7, "") == {
            "query": "x",
            "limit": 7,
            "folder": "",
            "mode": "hybrid",
            "filters": {"kind": "note"},
            "chunks_per_file": 1,
            "snippet_words": 0,
            "wait_for_pending_writes": True,
        }

    def test_auto_leaves_the_mode_to_the_server(self) -> None:
        assert "mode" not in SearchOptions("auto").arguments("x", 10, None)

    @pytest.mark.parametrize(
        ("controls", "message"),
        [
            ({"mode": "typo"}, "Mode must be"),
            ({"chunks_per_file": 0}, "--chunks-per-file must be at least 1"),
            ({"snippet_words": -1}, "--snippet-words must be at least 0"),
        ],
    )
    def test_a_control_out_of_range_is_refused(
        self, controls: dict[str, Any], message: str
    ) -> None:
        with pytest.raises(ReadPayloadError, match=message) as error:
            SearchOptions(**controls)
        assert error.value.code == 2


class TestParseFilters:
    """``KEY=VALUE`` predicates of the command line."""

    @pytest.mark.medium  # Hypothesis
    @given(
        st.dictionaries(
            st.text(min_size=1).filter(lambda key: "=" not in key), st.text()
        )
    )
    @settings(max_examples=examples(100), deadline=None)
    def test_filter_roundtrip(self, values: dict[str, str]) -> None:
        given_values = [f"{key}={value}" for key, value in values.items()]
        assert parse_filters(given_values) == values

    @pytest.mark.small
    @pytest.mark.parametrize(
        "values", [["missing-equals"], ["=empty-key"], ["tag=a", "tag=b"]]
    )
    def test_a_filter_without_a_key_of_its_own_is_refused(
        self, values: list[str]
    ) -> None:
        with pytest.raises(ReadPayloadError, match="unique, nonempty KEY=VALUE"):
            parse_filters(values)


@pytest.mark.small
class TestValidateSearch:
    """Which data can be shown as ranked notes."""

    def test_hits_are_accepted(self) -> None:
        largest = sys.float_info.max
        for score in (0, -1.5, largest, -largest):
            validate_search([{**_HIT, "score": score}])
        validate_search([{**_HIT, "title": "A", "frontmatter": {"n": [1, None]}}])
        validate_search([])

    @pytest.mark.parametrize(
        "data",
        [
            {},
            ["a.md"],
            [{**_HIT, "path": 1}],
            [{"score": 1.0}],
            [{**_HIT, "title": 42}],
            [{"path": "a.md"}],
            [{**_HIT, "score": "1"}],
            [{**_HIT, "score": True}],
            [{**_HIT, "score": math.nan}],
            [{**_HIT, "score": math.inf}],
            # An integer that no float can hold.
            [{**_HIT, "score": 10**400}],
        ],
    )
    def test_what_is_no_hit_is_refused(self, data: Any) -> None:
        with pytest.raises(ReadPayloadError, match="invalid search payload") as error:
            validate_search(data)
        assert error.value.code == 1

    @pytest.mark.parametrize("value", [math.nan, -math.inf, object()])
    def test_a_hit_that_json_cannot_hold_is_refused(self, value: Any) -> None:
        data = [{**_HIT, "frontmatter": {"value": value}}]
        with pytest.raises(ReadPayloadError, match="non-JSON search payload") as error:
            validate_search(data)
        assert error.value.code == 1


@pytest.mark.medium  # imports in a process of its own
def test_payload_helpers_do_not_import_fastmcp() -> None:
    code = """
import sys
from importlib.abc import MetaPathFinder
class Deny(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'fastmcp' or fullname.startswith('fastmcp.'):
            raise AssertionError(fullname)
sys.meta_path.insert(0, Deny())
from markdown_vault_mcp._read_payloads import parse_filters, annotate_hits
assert parse_filters(['tag=文=a']) == {'tag':'文=a'}
assert annotate_hits([{'frontmatter':{}}], lambda _, path: {'status':'stable'}) == [{'frontmatter':{},'okf':{'status':'stable'}}]
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
