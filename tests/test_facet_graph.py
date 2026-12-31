"""Tests for GraphFacet: the graph views it builds, over an in-memory index.

What the link queries themselves answer is in ``test_managers_link.py``, and
how a closed path is answered in ``test_closed_path_answers.py``.
"""

from __future__ import annotations

import logging
from contextlib import closing
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, call

import pytest

from markdown_vault_core.exceptions import (
    DocumentNotFoundError,
    IndexUnavailableError,
    StoreUnavailableError,
)
from markdown_vault_core.facets.graph import GraphFacet
from markdown_vault_core.managers.link import LinkManager
from markdown_vault_core.managers.search import SearchManager
from markdown_vault_core.types import GraphEdge, GraphNode, GraphView, GroupedResult
from markdown_vault_core.vault import Vault
from tests.fixtures.link_index import link_index
from tests.fixtures.okf import stub_detector
from tests.fixtures.paths import ABSENT_DIR
from tests.fixtures.search_manager import search_manager

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path


@pytest.mark.medium
def test_a_vault_answers_from_its_index(tmp_path: Path) -> None:
    """Each query reaches the index the vault built, medium for the vault's writer."""
    notes = {
        "a.md": "[b](b.md) and [gone](gone.md)\n",
        "b.md": "[c](sub/c.md)\n",
        "sub/c.md": "# C\n",
        "alone.md": "# Alone\n",
    }
    for path, text in notes.items():
        (tmp_path / path).parent.mkdir(exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    with closing(Vault(source_dir=tmp_path)) as vault:
        vault.index.build_index()
        graph = vault.graph
        assert [link.source_path for link in graph.get_backlinks("b.md")] == ["a.md"]
        assert [link.target_path for link in graph.get_outlinks("b.md")] == ["sub/c.md"]
        assert [link.target_path for link in graph.get_broken_links()] == ["gone.md"]
        assert graph.get_broken_links(folder="sub") == []
        assert [note.path for note in graph.get_orphan_notes()] == ["alone.md"]
        assert {n.path for n in graph.get_most_linked()} == {"b.md", "sub/c.md"}
        assert len(graph.get_most_linked(limit=1)) == 1
        assert graph.get_connection_path("a.md", "sub/c.md") == [
            "a.md",
            "b.md",
            "sub/c.md",
        ]
        assert graph.get_connection_path("a.md", "sub/c.md", max_depth=1) is None


def _search(notes: Mapping[str, str]) -> Mock:
    """A search manager over *notes*, without embeddings, that records its calls."""
    real = search_manager(notes, fts=link_index(notes), embedding_provider=None)
    return Mock(spec=SearchManager, wraps=real)


def _graph(
    notes: Mapping[str, str], search: Mock | None = None, **options: Any
) -> GraphFacet:
    """A facet over an index of *notes*; no note exists as a file."""
    return GraphFacet(
        link_mgr=LinkManager(fts=link_index(notes), source_dir=ABSENT_DIR),
        search_mgr=search or _search(notes),
        **{"require_built": lambda: None, **options},
    )


def _similar(
    ranking: Mapping[str, Sequence[str]],
) -> Callable[..., list[GroupedResult]]:
    """Answer ``get_similar`` with the paths *ranking* holds for a note."""

    def answer(path: str, *, limit: int) -> list[GroupedResult]:
        return [
            GroupedResult(found, found, "", 0.5, "semantic", {}, [])
            for found in ranking.get(path, ())
        ][:limit]

    return answer


def _ids(view: GraphView) -> list[str]:
    return [node.id for node in view.nodes]


def _pairs(view: GraphView, link_type: str) -> list[tuple[str, str]]:
    return [(e.source, e.target) for e in view.edges if e.link_type == link_type]


#: d links to c, c to b, and b to a.
CHAIN = {
    "a.md": "# A\n",
    "b.md": "[a](a.md)\n",
    "c.md": "[b](b.md)\n",
    "d.md": "[c](c.md)\n",
}

#: Three notes without a link between them.
APART = {"a.md": "# A\n", "b.md": "# B\n", "c.md": "# C\n"}


#: b has two backlinks and a has one; b links to a.
HUBS = {
    "a.md": "# A\n",
    "sub/b.md": "---\ntitle: B\n---\n[a](../a.md)\n",
    "x.md": "[b](sub/b.md) and [[b]]\n",
    "y.md": "[[b]]\n",
}

TYPED = {
    "hub.md": "---\ntype: Index\n---\n[b](blank.md) and [n](number.md)\n",
    "guide.md": "---\ntype: ' Guide '\n---\n[h](hub.md)\n",
    "blank.md": "---\ntype: ' '\n---\n",
    "number.md": "---\ntype: 3\n---\n",
    "alike.md": "---\ntype: Memo\n---\n",
}


@pytest.mark.small
class TestNeighborhood:
    def test_it_holds_the_links_in_both_directions(self) -> None:
        graph = _graph(
            {
                "center.md": "# Center\n\n[[far]] and [gone](gone.md).\n",
                "sub/far.md": "# Far\n",
                "in.md": "---\ntitle: Inbound\n---\n[c](center.md)\n",
                "other.md": "[in](in.md)\n",
            }
        )
        assert graph.get_neighborhood("center.md") == GraphView(
            nodes=[
                GraphNode("center.md", "Center", "note", "", 1),
                GraphNode("in.md", "Inbound", "note", "", 0),
                GraphNode("sub/far.md", "Far", "note", "sub", 0),
            ],
            edges=[
                GraphEdge("in.md", "center.md", "markdown"),
                GraphEdge("center.md", "sub/far.md", "wikilink"),
            ],
            truncated=False,
        )

    @pytest.mark.parametrize(
        ("depth", "reached"),
        [
            (0, {"b.md": 0}),
            (1, {"b.md": 1, "a.md": 0, "c.md": 0}),
            (2, {"b.md": 1, "a.md": 1, "c.md": 1, "d.md": 0}),
        ],
    )
    def test_depth_counts_hops_and_the_last_hop_is_not_expanded(
        self, depth: int, reached: dict[str, int]
    ) -> None:
        view = _graph(CHAIN).get_neighborhood("b.md", depth=depth)
        assert {node.id: node.backlink_count for node in view.nodes} == reached

    def test_a_note_without_links_is_an_orphan(self) -> None:
        view = _graph(APART).get_neighborhood("a.md")
        assert view == GraphView([GraphNode("a.md", "A", "orphan", "", 0)], [])

    @pytest.mark.parametrize("path", ["a.md", "d.md"], ids=["linked-to", "linking"])
    def test_a_link_in_one_direction_is_enough_to_be_no_orphan(self, path: str) -> None:
        assert _graph(CHAIN).get_neighborhood(path).nodes[0].group == "note"

    def test_a_note_reached_by_two_routes_counts_at_the_shorter_one(self) -> None:
        # c is one hop from a, and two by way of b, where it would not be expanded.
        notes = {"a.md": "[b](b.md) [c](c.md)\n", "b.md": "[c](c.md)\n", "c.md": ""}
        view = _graph(notes).get_neighborhood("a.md", depth=2)
        assert {n.id: n.backlink_count for n in view.nodes} == {
            "a.md": 0,
            "b.md": 1,
            "c.md": 2,
        }

    def test_two_links_between_two_notes_are_one_edge(self) -> None:
        notes = {"a.md": "[b](b.md) and [[b]]\n", "b.md": "# B\n"}
        # At depth 2 both ends of the link are expanded, and each reports it.
        view = _graph(notes).get_neighborhood("a.md", depth=2)
        assert view.edges == [GraphEdge("a.md", "b.md", "markdown")]

    def test_a_note_the_index_does_not_hold_is_named_after_its_file(self) -> None:
        view = _graph(APART).get_neighborhood("sub/gone.md")
        assert view == GraphView(
            [GraphNode("sub/gone.md", "gone", "orphan", "", 0)], []
        )

    @pytest.mark.parametrize(
        ("max_nodes", "count", "truncated"), [(2, 2, True), (5, 4, False)]
    )
    def test_the_node_cap_ends_the_traversal(
        self, max_nodes: int, count: int, truncated: bool
    ) -> None:
        view = _graph(CHAIN).get_neighborhood("b.md", depth=2, max_nodes=max_nodes)
        assert (len(view.nodes), view.truncated) == (count, truncated)


@pytest.mark.small
class TestSemanticEdges:
    def test_similar_notes_join_the_graph(self) -> None:
        search = _search(APART)
        search.get_similar.side_effect = _similar({"a.md": ["a.md", "b.md"]})
        view = _graph(APART, search).get_neighborhood(
            "a.md", depth=0, include_semantic=True
        )
        # A note is not similar to itself.
        assert view == GraphView(
            [
                GraphNode("a.md", "A", "note", "", 0),
                GraphNode("b.md", "B", "note", "", 0),
            ],
            [GraphEdge("a.md", "b.md", "semantic")],
        )
        # Only the notes the links reached are asked about, not those added here.
        search.get_similar.assert_called_once_with("a.md", limit=5)

    def test_they_are_left_out_unless_asked_for(self) -> None:
        search = _search(APART)
        _graph(APART, search).get_neighborhood("a.md")
        search.get_similar.assert_not_called()

    def test_two_notes_similar_to_each_other_share_one_edge(self) -> None:
        search = _search(CHAIN)
        search.get_similar.side_effect = _similar({"a.md": ["b.md"], "b.md": ["a.md"]})
        view = _graph(CHAIN, search).get_neighborhood("a.md", include_semantic=True)
        assert _pairs(view, "semantic") == [("a.md", "b.md")]
        # The link between them stays an edge of its own.
        assert _pairs(view, "markdown") == [("b.md", "a.md")]

    def test_the_node_cap_ends_them_partway_through_a_note(self) -> None:
        search = _search(APART)
        search.get_similar.side_effect = _similar({"a.md": ["b.md", "c.md"]})
        view = _graph(APART, search).get_neighborhood(
            "a.md", include_semantic=True, max_nodes=2
        )
        assert (_ids(view), view.truncated) == (["a.md", "b.md"], True)
        assert _pairs(view, "semantic") == [("a.md", "b.md")]

    def test_no_note_is_asked_about_once_the_cap_is_reached(self) -> None:
        search = _search(CHAIN)
        search.get_similar.side_effect = _similar({"b.md": ["d.md"]})
        view = _graph(CHAIN, search).get_neighborhood(
            "b.md", include_semantic=True, max_nodes=2
        )
        assert (len(view.nodes), view.truncated) == (2, True)
        search.get_similar.assert_not_called()

    def test_the_cap_reached_by_one_note_leaves_out_the_next(self) -> None:
        notes = {"a.md": "[b](b.md)\n", "b.md": "# B\n", "c.md": "# C\n"}
        search = _search(notes)
        search.get_similar.side_effect = _similar({"a.md": ["c.md"], "b.md": ["c.md"]})
        view = _graph(notes, search).get_neighborhood(
            "a.md", include_semantic=True, max_nodes=3
        )
        assert (_ids(view), view.truncated) == (["a.md", "b.md", "c.md"], True)
        assert _pairs(view, "semantic") == [("a.md", "c.md")]

    def test_a_cap_of_zero_leaves_an_empty_truncated_graph(self) -> None:
        view = _graph(APART).get_neighborhood(
            "a.md", include_semantic=True, max_nodes=0
        )
        assert view == GraphView([], [], truncated=True)

    def test_a_vault_without_embeddings_has_none(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        graph = _graph(CHAIN)
        with caplog.at_level(logging.DEBUG):
            caplog.clear()
            view = graph.get_neighborhood("b.md", include_semantic=True)
        assert _ids(view) == ["b.md", "c.md", "a.md"]
        assert _pairs(view, "semantic") == []
        logged = [r for r in caplog.records if r.name == GraphFacet.__module__]
        assert logged == []

    def test_a_failing_store_is_reported_once(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Every other note would fail the same way (#1377).
        search = _search(CHAIN)
        search.get_similar.side_effect = StoreUnavailableError(
            "disk I/O error", backend="sqlite", location="v"
        )
        view = _graph(CHAIN, search).get_neighborhood("b.md", include_semantic=True)
        assert _ids(view) == ["b.md", "c.md", "a.md"]
        search.get_similar.assert_called_once_with("b.md", limit=5)
        assert [(r.levelno, r.getMessage().split()[:2]) for r in caplog.records] == [
            (logging.WARNING, ["graph_similar_store_failed", "path=b.md"])
        ]

    def test_an_unexpected_failure_costs_one_note_its_edges(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        ranking = _similar({"c.md": ["d.md"]})

        def answer(path: str, *, limit: int) -> list[GroupedResult]:
            if path == "b.md":
                raise RuntimeError("backend gone")
            return ranking(path, limit=limit)

        search = _search(CHAIN)
        search.get_similar.side_effect = answer
        view = _graph(CHAIN, search).get_neighborhood("b.md", include_semantic=True)
        assert _pairs(view, "semantic") == [("c.md", "d.md")]
        assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
            (logging.WARNING, "get_similar_failed path=b.md")
        ]
        assert caplog.records[0].exc_info is not None


@pytest.mark.small
class TestHubGraph:
    def test_it_holds_the_hubs_and_the_notes_linking_to_them(self) -> None:
        assert _graph(HUBS).get_hub_graph() == GraphView(
            nodes=[
                GraphNode("sub/b.md", "B", "hub", "sub", 2),
                GraphNode("a.md", "A", "hub", "", 1),
                GraphNode("x.md", "x", "note", "", 0),
                GraphNode("y.md", "y", "note", "", 0),
            ],
            # x links to b twice, which is one edge.
            edges=[
                GraphEdge("x.md", "sub/b.md", "markdown"),
                GraphEdge("y.md", "sub/b.md", "wikilink"),
                GraphEdge("sub/b.md", "a.md", "markdown"),
            ],
            truncated=False,
        )

    def test_limit_caps_the_hubs(self) -> None:
        view = _graph(HUBS).get_hub_graph(limit=1)
        assert [n.id for n in view.nodes if n.group == "hub"] == ["sub/b.md"]

    def test_it_looks_up_each_linking_note_once_and_no_hub(self) -> None:
        notes = {"a.md": "", "b.md": "", "x.md": "[a](a.md) [b](b.md)\n"}
        search = _search(notes)
        view = _graph(notes, search).get_hub_graph()
        assert _ids(view) == ["a.md", "b.md", "x.md"]
        assert search.get_metadata.call_args_list == [call("x.md")]

    def test_a_hub_that_is_gone_keeps_its_node(self) -> None:
        links = Mock(
            spec=LinkManager,
            wraps=LinkManager(fts=link_index(HUBS), source_dir=ABSENT_DIR),
        )
        links.get_backlinks.side_effect = DocumentNotFoundError.note("gone")
        graph = GraphFacet(
            link_mgr=links, search_mgr=_search(HUBS), require_built=lambda: None
        )
        view = graph.get_hub_graph()
        assert (_ids(view), view.edges) == (["sub/b.md", "a.md"], [])


@pytest.mark.small
class TestNoteTypes:
    @staticmethod
    def _types(view: GraphView) -> dict[str, str | None]:
        return {node.id: node.note_type for node in view.nodes}

    def test_a_neighbourhood_carries_the_types_of_an_okf_bundle(self) -> None:
        search = _search(TYPED)
        search.get_similar.side_effect = _similar({"hub.md": ["alike.md"]})
        graph = _graph(TYPED, search, okf_detector=stub_detector())
        view = graph.get_neighborhood("hub.md", include_semantic=True)
        assert self._types(view) == {
            "hub.md": "Index",
            "guide.md": "Guide",
            "blank.md": None,
            "number.md": None,
            "alike.md": "Memo",
        }

    def test_a_hub_graph_types_the_linking_notes_only(self) -> None:
        # Typing the hubs would take a metadata read for each (#961).
        notes = {
            "a.md": TYPED["alike.md"],
            "hub.md": "---\ntype: Index\n---\n[a](a.md)\n",
        }
        view = _graph(notes, okf_detector=stub_detector()).get_hub_graph()
        assert self._types(view) == {"a.md": None, "hub.md": "Index"}

    @pytest.mark.parametrize("detector", [None, stub_detector(active=False)])
    def test_other_vaults_have_none(self, detector: Any) -> None:
        graph = _graph(TYPED, okf_detector=detector)
        for view in (graph.get_neighborhood("hub.md"), graph.get_hub_graph()):
            assert set(self._types(view).values()) == {None}


@pytest.mark.small
@pytest.mark.parametrize(
    "ask",
    [
        lambda graph: graph.get_backlinks("b.md"),
        lambda graph: graph.get_outlinks("b.md"),
        lambda graph: graph.get_connection_path("a.md", "b.md"),
        # Depth 0 asks no link query, whose own check would refuse (#891).
        lambda graph: graph.get_neighborhood("b.md", depth=0, include_semantic=True),
        lambda graph: graph.get_hub_graph(),
    ],
    ids=["backlinks", "outlinks", "path", "neighborhood", "hubs"],
)
def test_an_index_that_is_not_built_refuses(
    ask: Callable[[GraphFacet], object],
) -> None:
    refusal = IndexUnavailableError("not built", reason="never_built")
    graph = _graph(CHAIN, require_built=Mock(side_effect=refusal))
    with pytest.raises(IndexUnavailableError) as refused:
        ask(graph)
    assert refused.value is refusal


@pytest.mark.small
def test_limit_caps_backlinks_and_outlinks() -> None:
    graph = _graph(
        {"a.md": "[t](t.md) [b](b.md)\n", "b.md": "[t](t.md)\n", "t.md": "# T\n"}
    )
    assert len(graph.get_backlinks("t.md")) == len(graph.get_outlinks("a.md")) == 2
    assert len(graph.get_backlinks("t.md", limit=1)) == 1
    assert len(graph.get_outlinks("a.md", limit=1)) == 1
