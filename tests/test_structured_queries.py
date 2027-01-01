"""Exact storage-query regressions independent of legacy ranked search."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.query_types import NoteGrouping, NoteQuery
from tests.fixtures.hypothesis_budget import examples
from tests.fixtures.structured_queries import add_note

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from markdown_vault_core.query_types import QueryScope


@pytest.fixture
def index() -> Iterator[FTSIndex]:
    """Yield an isolated keyword index with controlled indexed fields."""
    value = FTSIndex(
        ":memory:",
        indexed_frontmatter_fields=["tags", "kind"],
        searchable_frontmatter_fields=["summary"],
    )
    try:
        yield value
    finally:
        value.close()


@pytest.mark.small
def test_scope_and_distinct_population(index: FTSIndex) -> None:
    """Scope and distinct population."""
    add_note(index, "body.md", bodies=["target one", "target two"])
    add_note(index, "title.md", title="target", bodies=["other"])
    add_note(index, "summary.md", frontmatter={"summary": "target"}, bodies=["other"])
    add_note(index, "split.md", bodies=["alpha", "beta"])
    for scope, expected in [
        ("body", {"body.md"}),
        ("metadata", {"title.md", "summary.md"}),
        ("all", {"body.md", "title.md", "summary.md"}),
    ]:
        spec = NoteQuery(query="target", scope=scope, limit=1)
        page = index.query_documents(spec)
        assert page.total == len(expected) == index.count_documents_matching(spec).total
        assert page.truncated == (len(expected) > 1)
        paths = {
            index.query_documents(replace(spec, offset=i)).items[0]["path"]
            for i in range(len(expected))
        }
        assert paths == expected
        assert ("sections" in page.items[0]) == (scope != "metadata")
    assert index.count_documents_matching(NoteQuery(query="alpha AND beta")).total == 0


@pytest.mark.small
@pytest.mark.parametrize(
    "query", ["title:target OR target", "absent) OR title:target OR (absent"]
)
def test_scope_cannot_be_widened(index: FTSIndex, query: str) -> None:
    """Scope cannot be widened."""
    add_note(index, "note.md", title="target", bodies=["absent"])
    assert (
        index.count_documents_matching(NoteQuery(query=query, scope="body")).total == 0
    )


@pytest.mark.small
def test_filters_folders_and_exact_path(index: FTSIndex) -> None:
    """Filters folders and exact path."""
    for path in [
        "docs/a.md",
        "docs/nested/b.md",
        "Docs/child/c.md",
        "docs-other/d.md",
        "root.md",
    ]:
        add_note(index, path, frontmatter={"kind": "x='ß", "tags": ["a", "a", "b"]})
    assert index.count_documents_matching(NoteQuery(folder="docs/")).total == 2
    assert index.count_documents_matching(NoteQuery(folder="")).total == 1
    spec = NoteQuery(path="docs/a.md", filters={"kind": "x='ß"})
    assert index.count_documents_matching(spec).total == 1
    assert index.count_documents_matching(replace(spec, path="DOCS/a.md")).total == 0
    for key in ["unknown", "status", "stale", "trust_tier"]:
        invalid = NoteQuery(filters={key: "x"})
        with pytest.raises(ValueError):
            index.count_documents_matching(invalid)


@pytest.mark.small
def test_literal_path_modes_and_order(index: FTSIndex) -> None:
    """Literal path modes and order."""
    for path in ["Z.md", "a.md", "Straße[*]%.md", "STRASSE[*]%.md"]:
        add_note(index, path)
    assert [
        x["path"] for x in index.query_documents(NoteQuery(order="path")).items
    ] == ["STRASSE[*]%.md", "Straße[*]%.md", "Z.md", "a.md"]
    assert (
        index.query_documents(NoteQuery(order="folded_path", limit=1)).items[0]["path"]
        == "a.md"
    )
    for mode, pattern in [("prefix", "strasse[*]"), ("substring", "ASSE[*]%")]:
        page = index.query_documents(NoteQuery(pattern=pattern, pattern_mode=mode))
        assert page.total == 2
    # A glob, which a caller writes, does tell the cases apart.
    globbed = index.query_documents(NoteQuery(pattern="[AZa].md", order="path"))
    assert [item["path"] for item in globbed.items] == ["Z.md", "a.md"]


@pytest.mark.small
def test_group_population_and_missing(index: FTSIndex) -> None:
    """Group population and missing."""
    add_note(index, "a.md", frontmatter={"tags": ["one", "one", "two"]})
    add_note(index, "b.md", frontmatter={"tags": ["one"]})
    add_note(index, "c.md")
    result = index.aggregate_documents(
        NoteQuery(limit=1, offset=100), NoteGrouping(by="tag")
    )
    assert result.total == 3
    assert result.missing == 1
    assert [(b["key"], b["count"]) for b in result.buckets] == [
        ("one", 2),
        (None, 1),
        ("two", 1),
    ]
    limited = index.aggregate_documents(NoteQuery(), NoteGrouping(by="tag", limit=1))
    assert limited.total == 3
    assert limited.missing == 1
    assert limited.truncated


@pytest.mark.small
def test_a_group_is_a_folder_or_a_value_of_the_named_field(index: FTSIndex) -> None:
    add_note(index, "a.md", frontmatter={"tags": ["wrong"], "kind": "wanted"})
    add_note(index, "notes/deep/b.md", frontmatter={"kind": "wanted"})
    kinds = index.aggregate_documents(NoteQuery(), NoteGrouping(by="tag", field="kind"))
    assert kinds.buckets == [{"key": "wanted", "count": 2}]
    assert kinds.missing == 0
    folders = index.aggregate_documents(NoteQuery(), NoteGrouping(by="folder"))
    assert folders.buckets == [
        {"key": "", "count": 1},
        {"key": "notes/deep", "count": 1},
    ]


@pytest.mark.small
def test_time_and_fractional_month(index: FTSIndex) -> None:
    """Time and fractional month."""
    add_note(index, "a.md", modified_at=1769903999.99999)
    add_note(index, "b.md", modified_at=-0.00001)
    result = index.aggregate_documents(NoteQuery(), NoteGrouping(by="month"))
    assert {b["key"] for b in result.buckets} == {"2026-01", "1969-12"}
    spec = NoteQuery(
        modified_after="2026-01-31T23:59:59Z",
        modified_before="2026-02-01T01:00:00+01:00",
    )
    assert index.count_documents_matching(spec).total == 1
    for kwargs in [
        {"limit": 0},
        {"offset": -1},
        {"scope": "bad"},
        {"modified_after": "2026-01-01"},
        {
            "modified_after": "2026-02-01T00:00:00Z",
            "modified_before": "2026-01-01T00:00:00Z",
        },
    ]:
        with pytest.raises(ValueError):
            NoteQuery(**kwargs)


@pytest.mark.small
def test_sections_snapshot_and_huge_offset(index: FTSIndex) -> None:
    """Sections snapshot and huge offset."""
    add_note(index, "a.md", bodies=["target " * 500, "target " * 500])
    page = index.query_documents(NoteQuery(query="target", snippet_words=3))
    assert len(page.items[0]["sections"]) == 2
    assert all(len(s["content"].split()) <= 3 for s in page.items[0]["sections"])
    conn = index._conn()
    conn.execute("BEGIN")
    page = index.query_documents(NoteQuery(offset=2**100))
    assert page.total == 1
    assert page.items == []
    assert page.offset == 2**100
    assert conn.in_transaction
    conn.rollback()


@pytest.mark.small
def test_malformed_fallback_and_blank_population(index: FTSIndex) -> None:
    """Malformed fallback and blank population."""
    add_note(index, "slug.md", bodies=["vault-mcp literal"])
    add_note(index, "empty.md", bodies=[])
    for query in ["vault-mcp", '"literal']:
        assert (
            index.count_documents_matching(NoteQuery(query=query, scope="body")).total
            == 1
        )
    page = index.query_documents(NoteQuery(path="empty.md"))
    assert page.total == 1
    assert page.items[0]["sections"] == []
    assert index.query_documents(NoteQuery(path="missing.md")).items == []


@pytest.mark.small
def test_count_and_group_do_not_read_frontmatter_or_sections(
    index: FTSIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Count and group do not read frontmatter or sections."""
    from markdown_vault_core._fts_queries import QueryExecutor

    add_note(index, "a.md")
    statements = []
    index._conn().set_trace_callback(statements.append)

    def refuse_sections(*_args: object) -> None:
        pytest.fail("count/aggregate must not build excerpts")

    monkeypatch.setattr(QueryExecutor, "_sections", refuse_sections)
    assert index.count_documents_matching(NoteQuery()).total == 1
    assert index.aggregate_documents(NoteQuery(), NoteGrouping(by="folder")).total == 1
    assert not any("frontmatter_json" in sql or "snippet(" in sql for sql in statements)


@pytest.mark.medium
def test_read_only_page_total_share_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read only page total share view."""
    from markdown_vault_core._fts_queries import QueryExecutor

    database = tmp_path / "index.db"
    writer = FTSIndex(database)
    add_note(writer, "a.md")
    reader = FTSIndex(database, read_only=True)
    original = QueryExecutor._total

    def total_then_write(
        executor: QueryExecutor, sql: str, params: list[object]
    ) -> int:
        total = original(executor, sql, params)
        add_note(writer, "b.md")
        return total

    monkeypatch.setattr(QueryExecutor, "_total", total_then_write)
    try:
        page = reader.query_documents(NoteQuery(scope="metadata"))
        assert page.total == len(page.items) == 1
        monkeypatch.setattr(QueryExecutor, "_total", original)
        assert reader.count_documents_matching(NoteQuery()).total == 2
        cursor = reader._conn().execute("SELECT path FROM documents_live")
        assert reader.query_documents(NoteQuery(scope="metadata")).total == 2
        cursor.close()
    finally:
        reader.close()
        writer.close()


@pytest.mark.small
@pytest.mark.parametrize("query", ["*", "**"])
def test_malformed_special_query_uses_literal_fallback(
    index: FTSIndex, query: str
) -> None:
    """Malformed special query uses literal fallback."""
    add_note(index, "a.md")
    assert index.count_documents_matching(NoteQuery(query=query)).total == 0


@pytest.mark.small
@pytest.mark.parametrize("offset", ["+00:60", "+01:99", "+24:00", "-00:60"])
def test_invalid_rfc3339_offsets_rejected(offset: str) -> None:
    """Invalid rfc3339 offsets rejected."""
    with pytest.raises(ValueError, match="RFC3339"):
        NoteQuery(modified_after="2026-01-01T00:00:00" + offset)


@pytest.mark.small
def test_nul_query_is_explicitly_invalid() -> None:
    """Nul query is explicitly invalid."""
    with pytest.raises(ValueError, match="NUL"):
        NoteQuery(query="x\x00y")


@pytest.mark.small
@pytest.mark.parametrize("field", ["tags", ""])
def test_persisted_empty_fields_override_constructor(
    index: FTSIndex, field: str
) -> None:
    """Persisted empty fields override constructor."""
    index._conn().execute(
        "INSERT OR REPLACE INTO meta VALUES ('indexed_frontmatter_fields', '')"
    )
    index._conn().commit()
    unconfigured = NoteQuery(filters={field: "x"})
    with pytest.raises(ValueError, match="not configured"):
        index.count_documents_matching(unconfigured)


@pytest.mark.small
def test_failure_preserves_outer_transaction_and_backend_errors(
    index: FTSIndex,
) -> None:
    """Failure preserves outer transaction and backend errors."""
    import sqlite3

    add_note(index, "a.md")
    conn = index._conn()
    conn.execute("BEGIN")
    conn.execute("UPDATE documents SET title='pending' WHERE path='a.md'")
    invalid = NoteQuery(filters={"unknown": "x"})
    with pytest.raises(ValueError):
        index.query_documents(invalid)
    assert conn.in_transaction
    assert conn.execute("SELECT title FROM documents").fetchone()[0] == "pending"
    conn.execute("DROP TABLE notes_fts")
    search = NoteQuery(query="target")
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        index.query_documents(search)
    assert conn.in_transaction
    conn.rollback()
    assert index.count_documents_matching(NoteQuery(query="target")).total == 1


@pytest.mark.small
@pytest.mark.parametrize(
    ("stored", "fault"),
    [
        ("{", json.JSONDecodeError),
        # Valid JSON, with more digits than Python turns into an integer.
        ('{"number": ' + "1" * 5000 + "}", ValueError),
    ],
    ids=["no JSON", "a number that is too long"],
)
def test_a_stored_row_that_cannot_be_decoded_is_no_refusal(
    index: FTSIndex, stored: str, fault: type[Exception]
) -> None:
    """The caller's request was fine, so this is not an InvalidRequestError."""
    add_note(index, "a.md")
    index._conn().execute("UPDATE documents SET frontmatter_json = ?", (stored,))
    query = NoteQuery()
    with pytest.raises(ValueError) as raised:
        index.query_documents(query)
    assert type(raised.value) is fault


@pytest.mark.small
def test_tombstones_excluded_and_full_sections(index: FTSIndex) -> None:
    """Tombstones excluded and full sections."""
    from markdown_vault_core.types import SkippedFile

    add_note(index, "a.md", bodies=["target " * 300])
    index.upsert_tombstone(
        SkippedFile(path="skip.md", category="parse_error", detail="bad"),
        content_hash="skip",
        modified_at=1000.0,
    )
    spec = NoteQuery(snippet_words=0, chunks_per_file=2**100)
    page = index.query_documents(spec)
    assert page.total == 1
    assert len(page.items[0]["sections"][0]["content"].split()) == 300
    assert index.aggregate_documents(spec, NoteGrouping(by="folder")).total == 1
    assert index.query_documents(replace(spec, offset=1)).items == []


@pytest.mark.small
def test_null_empty_and_casefold_equal_tags_remain_distinct(index: FTSIndex) -> None:
    """Null empty and casefold equal tags remain distinct."""
    add_note(index, "a.md", frontmatter={"tags": ["", "Straße", "STRASSE"]})
    add_note(index, "b.md")
    result = index.aggregate_documents(NoteQuery(), NoteGrouping(by="tag"))
    assert [(b["key"], b["count"]) for b in result.buckets] == [
        (None, 1),
        ("", 1),
        ("STRASSE", 1),
        ("Straße", 1),
    ]
    assert result.missing == 1


@pytest.mark.small
def test_filter_request_copies_input_and_validates_numeric_controls() -> None:
    """Filter request copies input and validates numeric controls."""
    filters = {"kind": "one"}
    spec = NoteQuery(filters=filters)
    filters["kind"] = "two"
    assert spec.filters["kind"] == "one"
    for field in ["offset", "limit", "chunks_per_file", "snippet_words"]:
        for value in [True, 1.5, "2", -1]:
            with pytest.raises(ValueError):
                NoteQuery(**{field: value})
    with pytest.raises(ValueError):
        NoteGrouping(by="tag", limit=1001)


@pytest.mark.small
def test_equivalent_offsets_and_inclusive_exclusive_bounds(index: FTSIndex) -> None:
    """Equivalent offsets and inclusive exclusive bounds."""
    add_note(index, "a.md", modified_at=1767225600.5)
    for lower in ["2026-01-01T00:00:00.5Z", "2026-01-01T01:00:00.5+01:00"]:
        assert (
            index.count_documents_matching(NoteQuery(modified_after=lower)).total == 1
        )
        assert (
            index.count_documents_matching(NoteQuery(modified_before=lower)).total == 0
        )


@pytest.mark.small
@pytest.mark.parametrize(
    "kwargs",
    [
        {"modified_after": "2026-02-30T00:00:00Z"},
        {"order": "bad"},
        {"pattern_mode": "bad"},
        {"filters": {"kind": 3}},
        {"filters": {3: "kind"}},
    ],
)
def test_remaining_request_validation_rejects_invalid_values(
    kwargs: dict[str, Any],
) -> None:
    """Remaining request validation rejects invalid values."""
    with pytest.raises(ValueError):
        NoteQuery(**kwargs)


@pytest.mark.small
def test_invalid_grouping_axis() -> None:
    """Invalid grouping axis."""
    with pytest.raises(ValueError, match="by must"):
        NoteGrouping(by="bad")


_RECORDS = st.lists(
    st.tuples(
        st.booleans(),
        st.booleans(),
        st.sampled_from(["", "nested/", "nested/deep/"]),
        st.none() | st.text(),
    ),
    max_size=7,
)


@pytest.mark.medium  # Hypothesis
@settings(max_examples=examples(100), deadline=None)
@given(
    records=_RECORDS,
    scope=st.sampled_from(["all", "body", "metadata"]),
    by_first_tag=st.booleans(),
    size=st.integers(min_value=1, max_value=8),
)
@example(
    records=[(False, True, "nested/", "Straße=值"), (False, True, "", "")],
    scope="body",
    by_first_tag=True,
    size=1,
)
def test_pages_count_and_groups_agree_on_the_notes(
    records: list[tuple[bool, bool, str, str | None]],
    scope: QueryScope,
    by_first_tag: bool,
    size: int,
) -> None:
    """Each record is a note: in its title, in its body, its folder, its tag."""
    wanted = records[0][3] if records and by_first_tag else None
    expected: dict[str, str] = {}
    index = FTSIndex(":memory:", indexed_frontmatter_fields=["tags"])
    try:
        for number, (in_title, in_body, folder, tag) in enumerate(records):
            path = f"{folder}{number}.md"
            add_note(
                index,
                path,
                title="needle" if in_title else "Other",
                bodies=["needle twice", "needle"] if in_body else ["Unrelated"],
                frontmatter={} if tag is None else {"tags": [tag]},
            )
            found = {"all": in_title or in_body, "body": in_body, "metadata": in_title}
            if found[scope] and wanted in (None, tag):
                expected[path] = folder.rstrip("/")
        filters = {} if wanted is None else {"tags": wanted}
        spec = NoteQuery(query="needle", scope=scope, filters=filters, limit=size)
        pages = [
            index.query_documents(replace(spec, offset=offset))
            for offset in range(0, len(expected) + 1, size)
        ]
        count = index.count_documents_matching(spec)
        groups = index.aggregate_documents(spec, NoteGrouping(by="folder"))
    finally:
        index.close()
    paths = [item["path"] for page in pages for item in page.items]
    assert sorted(paths) == sorted(expected)
    assert {page.total for page in pages} == {len(expected)}
    assert [page.truncated for page in pages] == [
        (number + 1) * size < len(expected) for number in range(len(pages))
    ]
    assert count.total == groups.total == len(expected)
    assert {bucket["key"]: bucket["count"] for bucket in groups.buckets} == Counter(
        expected.values()
    )


# Over the cap on purpose, so filling the index takes most of the time.
@pytest.mark.medium
def test_population_exceeds_maximum_output_page(index: FTSIndex) -> None:
    """Population exceeds maximum output page."""
    for i in range(1003):
        add_note(index, f"{i}.md", frontmatter={"tags": ["same"]})
    spec = NoteQuery(scope="metadata", limit=1000)
    page = index.query_documents(spec)
    assert page.total == 1003
    assert len(page.items) == 1000
    assert page.truncated
    assert index.count_documents_matching(spec).total == 1003
    grouped = index.aggregate_documents(spec, NoteGrouping(by="tag", limit=1))
    assert grouped.buckets == [{"key": "same", "count": 1003}]


@pytest.mark.small
@pytest.mark.parametrize("projection, budget", [("count", 100_000), ("page", 500_000)])
def test_broad_query_work_stays_bounded(
    index: FTSIndex, projection: str, budget: int
) -> None:
    """Guard broad populations against quadratic joins and repeated global ranking."""
    for i in range(300):
        add_note(index, f"{i}.md")
    steps = 0

    def within_budget() -> int:
        nonlocal steps
        steps += 1000
        return int(steps > budget)

    conn = index._conn()
    conn.set_progress_handler(within_budget, 1000)
    try:
        spec = NoteQuery(query="target", scope="body", limit=300)
        result = (
            index.count_documents_matching(spec)
            if projection == "count"
            else index.query_documents(spec)
        )
        assert result.total == 300
    finally:
        conn.set_progress_handler(None, 0)


@pytest.mark.small
@pytest.mark.parametrize("field", ["unknown", "status", "stale", "trust_tier"])
def test_field_refusals_have_a_deliberate_request_type(
    index: FTSIndex, field: str
) -> None:
    """Only explicit field validation is a deliberate caller error."""
    request = NoteQuery(filters={field: "value"})
    for operation in (
        lambda: index.query_documents(request),
        lambda: index.count_documents_matching(request),
        lambda: index.aggregate_documents(request, NoteGrouping(by="folder")),
        lambda: index.aggregate_documents(
            NoteQuery(), NoteGrouping(by="tag", field=field)
        ),
    ):
        with pytest.raises(InvalidRequestError):
            operation()


@pytest.mark.small
def test_query_functions_follow_a_replaced_thread_connection(index: FTSIndex) -> None:
    """A thread whose registry connection is replaced still has query_casefold."""
    add_note(index, "Alpha.md")
    request = NoteQuery(pattern="alp", pattern_mode="prefix")
    assert index.count_documents_matching(request).total == 1
    index._registry.local.conn = None  # the registry opens a fresh connection
    assert index.count_documents_matching(request).total == 1
