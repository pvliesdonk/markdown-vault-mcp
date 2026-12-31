"""Search controls and the payloads of a read, checked before any I/O or output."""

from __future__ import annotations

import math
import subprocess
import sys
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from markdown_vault_core.query_types import NoteGrouping, NoteQuery
from markdown_vault_mcp._read_payloads import (
    ReadPayloadError,
    SearchOptions,
    parse_filters,
    query_request,
    validate_query_payload,
    validate_search,
)
from tests.fixtures.hypothesis_budget import examples

_HIT: dict[str, Any] = {"path": "a.md", "title": None, "score": 1.0}
_SECTION: dict[str, Any] = {"heading": None, "content": "body", "score": 1.0}
_ITEM: dict[str, Any] = {
    "path": "a.md",
    "title": "A",
    "folder": "",
    "frontmatter": {},
    "modified_at": 0.0,
    "score": None,
    "sections": [_SECTION],
}
_METADATA_ITEM = {key: value for key, value in _ITEM.items() if key != "sections"}
_PAGE: dict[str, Any] = {
    "items": [_ITEM],
    "total": 1,
    "offset": 0,
    "limit": 1,
    "truncated": False,
}
_GROUPS: dict[str, Any] = {
    "buckets": [{"key": "one", "count": 2}],
    "total": 2,
    "missing": 0,
    "truncated": False,
}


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


@pytest.mark.small
class TestQueryRequest:
    """The population, and the grouping, that a tool's arguments stand for."""

    def test_a_grouping_takes_its_arguments_from_the_population(self) -> None:
        arguments = {
            "query": "word",
            "by": "tag",
            "field": "kind",
            "limit": 3,
            "wait_for_pending_writes": True,
        }
        assert query_request("aggregate_documents", arguments) == (
            NoteQuery(query="word"),
            NoteGrouping(by="tag", field="kind", limit=3),
        )
        assert query_request("aggregate_documents", {"by": "month"}) == (
            NoteQuery(),
            NoteGrouping(by="month", field="tags", limit=50),
        )

    def test_a_page_is_not_grouped(self) -> None:
        assert query_request("query_documents", {"path": "a.md", "limit": 3}) == (
            NoteQuery(path="a.md", limit=3),
            None,
        )

    @pytest.mark.parametrize(
        ("tool", "arguments", "message"),
        [
            ("count_documents", {"scope": "title"}, "scope must be"),
            ("aggregate_documents", {"by": "year"}, "by must be"),
        ],
    )
    def test_an_invalid_request_is_the_users_error(
        self, tool: str, arguments: dict[str, Any], message: str
    ) -> None:
        with pytest.raises(ReadPayloadError, match=message) as error:
            query_request(tool, arguments)
        assert error.value.code == 2


@pytest.mark.small
class TestValidateQuery:
    """Which counts, pages and groups can be shown as exact."""

    @pytest.mark.parametrize(
        ("tool", "data"),
        [
            ("count_documents", {"total": 0}),
            ("query_documents", _PAGE),
            ("query_documents", {**_PAGE, "items": [_METADATA_ITEM]}),
            ("query_documents", {**_PAGE, "total": 2, "truncated": True}),
            ("query_documents", {**_PAGE, "items": [], "offset": 9}),
            ("aggregate_documents", _GROUPS),
            # A note with two tags counts in both buckets.
            (
                "aggregate_documents",
                {**_GROUPS, "buckets": [{"key": k, "count": 2} for k in "ab"]},
            ),
            (
                "aggregate_documents",
                {
                    **_GROUPS,
                    "missing": 1,
                    "buckets": [{"key": None, "count": 1}, {"key": "a", "count": 1}],
                },
            ),
            # The bucket of the notes without a value is among those cut off.
            (
                "aggregate_documents",
                {
                    **_GROUPS,
                    "total": 3,
                    "missing": 1,
                    "truncated": True,
                },
            ),
            (
                "aggregate_documents",
                {"buckets": [], "total": 0, "missing": 0, "truncated": False},
            ),
        ],
        ids=[
            "count",
            "page",
            "page-of-metadata",
            "first-page",
            "past-the-end",
            "groups",
            "two-tags",
            "missing",
            "cut-off",
            "no-notes",
        ],
    )
    def test_a_coherent_reply_is_accepted(
        self, tool: str, data: dict[str, Any]
    ) -> None:
        validate_query_payload(tool, data)

    @pytest.mark.parametrize(
        "data",
        [
            [],
            {},
            {"total": True},
            {"total": -1},
            {"total": 0, "index_stale": "false"},
        ],
    )
    def test_what_is_no_count_is_refused(self, data: Any) -> None:
        _refused("count_documents", data)

    @pytest.mark.parametrize(
        "change",
        [
            {"offset": None},
            {"limit": None},
            {"limit": 0, "items": [], "truncated": True},
            {"limit": 1001},
            {"truncated": 0},
            {"items": None},
            {"items": ["a.md"]},
            # Fewer notes than the total promises, then more.
            {"items": []},
            {"total": 0},
            {"items": [_ITEM, _ITEM], "total": 2, "limit": 2},
            {"truncated": True},
        ],
        ids=str,
    )
    def test_an_incoherent_page_is_refused(self, change: dict[str, Any]) -> None:
        _refused("query_documents", {**_PAGE, **change})

    @pytest.mark.parametrize(
        "change",
        [
            {"path": None},
            {"title": None},
            {"folder": None},
            {"frontmatter": []},
            {"modified_at": "yesterday"},
            {"score": True},
            {"score": math.nan},
            {"sections": {}},
            {"sections": ["heading"]},
            {"sections": [{"content": "body", "score": 1.0}]},
            {"sections": [{**_SECTION, "heading": 1}]},
            {"sections": [{**_SECTION, "content": None}]},
            {"sections": [{**_SECTION, "score": True}]},
        ],
        ids=str,
    )
    def test_a_page_with_a_malformed_note_is_refused(
        self, change: dict[str, Any]
    ) -> None:
        _refused("query_documents", {**_PAGE, "items": [{**_ITEM, **change}]})

    def test_a_note_without_a_score_field_is_refused(self) -> None:
        item = {key: value for key, value in _ITEM.items() if key != "score"}
        _refused("query_documents", {**_PAGE, "items": [item]})

    @pytest.mark.parametrize(
        "change",
        [
            {"missing": None},
            {"missing": 3, "truncated": True},
            {"truncated": 0},
            {"buckets": None},
            {"buckets": ["key"]},
            {"buckets": [{"count": 2}]},
            {"buckets": [{"key": 1, "count": 2}]},
            {"buckets": [{"key": "a", "count": 2}, {"key": "b", "count": True}]},
            {"buckets": [{"key": "one", "count": 3}]},
            {"buckets": [{"key": "one", "count": 2}] * 2},
            # Buckets that leave a note out, although none was cut off.
            {"buckets": [{"key": "one", "count": 1}]},
            {"buckets": []},
            {"buckets": [], "truncated": True},
            {"buckets": [], "truncated": True, "total": 0},
            {"buckets": [{"key": "one", "count": 0}], "total": 0},
            # The bucket without a key counts the notes that have no value.
            {"buckets": [{"key": None, "count": 2}]},
            {"buckets": [{"key": None, "count": 2}], "truncated": True},
            {"missing": 1},
        ],
        ids=str,
    )
    def test_incoherent_groups_are_refused(self, change: dict[str, Any]) -> None:
        _refused("aggregate_documents", {**_GROUPS, **change})

    @pytest.mark.parametrize("stale", [False, True])
    def test_a_server_says_twice_how_fresh_it_is(self, stale: bool) -> None:
        validate_query_payload(
            "count_documents",
            {"total": 0, "index_stale": stale},
            remote_meta={"index_stale": stale},
        )

    @pytest.mark.parametrize(
        ("data", "meta"),
        [
            ({"index_stale": False}, {"index_stale": True}),
            ({}, {"index_stale": False}),
            ({"index_stale": False}, {}),
            ({}, {}),
        ],
    )
    def test_a_server_that_contradicts_itself_is_refused(
        self, data: dict[str, Any], meta: dict[str, Any]
    ) -> None:
        with pytest.raises(ReadPayloadError, match="invalid query payload"):
            validate_query_payload(
                "count_documents", {"total": 0, **data}, remote_meta=meta
            )

    @pytest.mark.parametrize("value", [math.nan, -math.inf, object()])
    def test_a_field_that_json_cannot_hold_is_refused(self, value: Any) -> None:
        with pytest.raises(ReadPayloadError, match="non-JSON query payload") as error:
            validate_query_payload("count_documents", {"total": 0, "extra": value})
        assert error.value.code == 1


def _refused(tool: str, data: Any) -> None:
    """Assert that *data* is refused as the server's fault."""
    with pytest.raises(ReadPayloadError, match="invalid query payload") as error:
        validate_query_payload(tool, data)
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
