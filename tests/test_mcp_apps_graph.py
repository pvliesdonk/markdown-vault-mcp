"""Tests for the Graph Explorer MCP App view.

Covers issue #275: vis-network integration, _vault_graph_neighborhood and
_vault_graph_hubs tools, and HTML graph view content.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from fastmcp import Client

from markdown_vault_mcp._server_apps import _hashed
from tests.conftest import get_app_html, wait_for_mcp_writer_drain
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path


def _parse_tool_data(result: Any) -> Any:
    data = result.data
    if isinstance(data, list) and data and not isinstance(data[0], (dict, str)):
        raw = result.content[0].text if result.content else "[]"
        return json.loads(raw)
    return data


# ---------------------------------------------------------------------------
# Graph HTML content
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_mcp_env")
class TestGraphExplorerHTML:
    """Verify graph explorer elements exist in the SPA HTML."""

    async def test_vis_network_vendored(self) -> None:
        html = await get_app_html()
        assert "vis-network@" in html
        assert "(vendored)" in html

    async def test_graph_container(self) -> None:
        html = await get_app_html()
        assert 'id="graph-container"' in html

    async def test_vis_network_initialization(self) -> None:
        html = await get_app_html()
        assert "vis.Network" in html
        assert "vis.DataSet" in html

    async def test_click_handler(self) -> None:
        html = await get_app_html()
        assert "network.on('click'" in html

    async def test_hover_tooltip(self) -> None:
        html = await get_app_html()
        # Tooltip via node.title property
        assert "tooltipDelay" in html

    async def test_double_click_handler(self) -> None:
        html = await get_app_html()
        assert "doubleClick" in html
        # Double-click triggers focus mode (clear + reload for this node only)
        assert "loadGraph(nodeId)" in html

    async def test_dynamic_expansion(self) -> None:
        html = await get_app_html()
        assert "expandNode" in html
        assert _hashed("vault_graph_neighborhood") in html

    async def test_hub_view(self) -> None:
        html = await get_app_html()
        assert _hashed("vault_graph_hubs") in html
        assert "loadHubs" in html

    async def test_node_visual_encoding(self) -> None:
        html = await get_app_html()
        # Node size proportional to backlink_count via value
        assert "backlink_count" in html
        # Edge color/style by type
        assert "edgeStyle" in html
        # Orphan dashed border
        assert "borderDashes" in html
        # Edge styling applied via styleEdges
        assert "styleEdges" in html

    async def test_bfs_distance_computed(self) -> None:
        html = await get_app_html()
        assert "computeDepths" in html
        # BFS from the center over the current edge set.
        assert "graphCenterPath" in html

    async def test_node_roles_pills_and_dots(self) -> None:
        html = await get_app_html()
        assert "styleNodes" in html
        # Focus/neighbor nodes are box pills; distant nodes are dots.
        assert "'box'" in html
        assert "shapeProperties" in html
        # Folder colors preserved for node fills.
        assert "_folderColor" in html
        # Label gate: distant nodes get an empty label.
        assert "label: ''" in html or "label:''" in html

    async def test_focus_node_accent_pill(self) -> None:
        html = await get_app_html()
        assert "background: c.accent, border: c.accent" in html

    async def test_lod_zoom_reveal(self) -> None:
        html = await get_app_html()
        assert "network.on('zoom'" in html
        assert "LABEL_ZOOM_THRESHOLD" in html
        assert "1.35" in html

    async def test_lod_hover_reveal(self) -> None:
        html = await get_app_html()
        assert "network.on('hoverNode'" in html
        assert "network.on('blurNode'" in html
        assert "_hoveredId = params.node" in html
        assert "applyLOD" in html

    async def test_lod_graceful_font_floor(self) -> None:
        html = await get_app_html()
        # scaling.label acts as a graceful adjunct, not the mechanism.
        assert "drawThreshold: 6" in html

    async def test_send_to_claude_button(self) -> None:
        html = await get_app_html()
        assert 'id="graph-send-btn"' in html

    async def test_fullscreen_button(self) -> None:
        html = await get_app_html()
        assert 'id="graph-fullscreen-btn"' in html

    async def test_mini_context_card(self) -> None:
        html = await get_app_html()
        assert 'id="graph-mini-card"' in html
        assert "showMiniCard" in html
        assert "Full Context" in html
        assert "Open in Browser" in html

    async def test_xss_protection_eschtml(self) -> None:
        html = await get_app_html()
        assert "escHtml" in html

    async def test_cdn_crash_guard(self) -> None:
        html = await get_app_html()
        # loadGraph must check nodesDS before calling clear()
        assert "vis CDN failed" in html or "!nodesDS" in html

    async def test_host_css_variables_in_graph(self) -> None:
        html = await get_app_html()
        assert "getColors" in html

    async def test_graph_reads_paper_tokens(self) -> None:
        html = await get_app_html()
        assert "getColors" in html
        # Pin the actual getColors read sites, not the shared CSS tokens.
        assert "v('--accent'" in html
        assert "v('--edge'" in html

    async def test_graph_resolves_canvas_colors_via_probe(self) -> None:
        """#856: canvas node colors must be resolved to concrete rgb() through a
        probe element (assign ``var(token)`` to a real ``color`` property, read
        the computed value). Reading Paper tokens straight off documentElement
        via ``getPropertyValue`` returns the literal ``var(--color-...)`` for
        indirection tokens in older Chromium (Claude Desktop's Electron), which
        canvas fillStyle can't parse -> nodes paint black. ``probe`` is a
        view-specific name (not vendored-library text)."""
        html = await get_app_html()
        assert "probe.style.color" in html
        assert "getComputedStyle(probe)" in html

    async def test_graph_semantic_match_labelled(self) -> None:
        html = await get_app_html()
        # _semanticMatch drives the dashed-pill styling in styleNodes.
        assert "_semanticMatch" in html

    async def test_graph_edge_lod_fade(self) -> None:
        html = await get_app_html()
        # edgeStyle fades link edges once the farthest endpoint is >= depth 2.
        assert "depthMax >= 2" in html

    async def test_graph_hub_labels_always_visible(self) -> None:
        html = await get_app_html()
        # labelVisible must treat hub nodes as always-labelled.
        assert "n._group === 'hub'" in html

    async def test_lod_predicate_pinned(self) -> None:
        html = await get_app_html()
        # Pin the whole label-visibility decision so it can't be gutted silently.
        assert (
            "return d <= 1 || n._group === 'hub' || _zoomedIn || n.id === _hoveredId"
            in html
        )

    async def test_edge_lod_fade_outcome(self) -> None:
        html = await get_app_html()
        # Pin the fade itself, not just the `depthMax >= 2` threshold.
        assert "opacity: far ? 0.5 : 1" in html
        assert "width: far ? 1 : 1.6" in html

    async def test_semantic_match_dashed_pill_styling(self) -> None:
        html = await get_app_html()
        assert "borderDashes: [4, 3]" in html
        assert "background: c.accentSoft, border: c.accent" in html

    async def test_zoom_crossing_triggers_relabel(self) -> None:
        html = await get_app_html()
        assert "if (zoomed !== _zoomedIn) { _zoomedIn = zoomed; applyLOD(); }" in html

    async def test_legend_chip_toggle_wired(self) -> None:
        html = await get_app_html()
        assert "classList.toggle('open')" in html

    async def test_graph_dotted_grid_surface(self) -> None:
        html = await get_app_html()
        assert "radial-gradient" in html
        assert "#graph-container" in html

    async def test_zoom_control_overlay(self) -> None:
        html = await get_app_html()
        assert 'id="graph-zoom-in"' in html
        assert 'id="graph-zoom-out"' in html
        assert "network.moveTo" in html

    async def test_node_count_chip(self) -> None:
        html = await get_app_html()
        assert 'id="graph-count"' in html
        assert "updateCountChip" in html

    async def test_graph_legend_matches_drawing(self) -> None:
        html = await get_app_html()
        assert 'id="graph-legend"' in html
        # "semantic" and "more" also occur elsewhere in the bundle (Paper
        # semantic tokens, "N more properties"), so pin the exact legend
        # entry markup rather than the bare words.
        for entry_markup in (
            '<span class="lg-line lg-solid"></span>wikilink',
            '<span class="lg-line lg-dashed"></span>semantic',
            '<span class="lg-pill lg-focus"></span>focus note',
            '<span class="lg-pill lg-linked"></span>linked note',
            '<span class="lg-dot"></span>more (hover)',
        ):
            assert entry_markup in html

    async def test_graph_legend_collapse_chip(self) -> None:
        html = await get_app_html()
        assert 'id="graph-legend-chip"' in html
        assert "graph-legend-chip" in html
        assert "legend" in html


# ---------------------------------------------------------------------------
# Graph data tools: what the graphs hold is tested in test_facet_graph.py
# ---------------------------------------------------------------------------


@pytest.fixture
def _graph_vault(
    _clear_env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Serve a vault where a links to b, b to sub/c, and alone has no links.

    Each note is over the read limit, so a label has to come from the index (#855).
    """
    vault = tmp_path / "vault"
    (vault / "sub").mkdir(parents=True)
    for path, text in {
        "a.md": "[b](b.md)\n",
        "b.md": "# B\n\n[[c]]\n",
        "sub/c.md": "# C\n",
        "alone.md": "# Alone\n",
    }.items():
        (vault / path).write_text(text, encoding="utf-8")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_NOTE_READ_BYTES", "1")


async def _call(client: Client[Any], tool: str, **arguments: Any) -> Any:
    return _parse_tool_data(await client.call_tool(_hashed(tool), arguments))


def _node(path: str, label: str, group: str, folder: str, backlinks: int) -> Any:
    return {
        "id": path,
        "label": label,
        "group": group,
        "folder": folder,
        "backlink_count": backlinks,
    }


@pytest.mark.medium
@pytest.mark.usefixtures("_graph_vault")
class TestGraphDataTools:
    """Medium: each test starts a server over a vault on disk."""

    async def test_the_neighborhood_payload(self) -> None:
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            data = await _call(client, "vault_graph_neighborhood", path="a.md")
        assert data == {
            "nodes": [
                _node("a.md", "a", "note", "", 0),
                _node("b.md", "B", "note", "", 0),
            ],
            "edges": [{"from": "a.md", "to": "b.md", "type": "markdown"}],
            "truncated": False,
        }

    async def test_the_hubs_payload(self) -> None:
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            data = await _call(client, "vault_graph_hubs")
            one = await _call(client, "vault_graph_hubs", limit=1)
        assert data == {
            "nodes": [
                _node("b.md", "B", "hub", "", 1),
                _node("sub/c.md", "C", "hub", "sub", 1),
                _node("a.md", "a", "note", "", 0),
            ],
            "edges": [
                {"from": "a.md", "to": "b.md", "type": "markdown"},
                {"from": "b.md", "to": "sub/c.md", "type": "wikilink"},
            ],
        }
        assert [n["id"] for n in one["nodes"] if n["group"] == "hub"] == ["b.md"]

    async def test_the_neighborhood_arguments(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH", str(tmp_path / "embeddings")
        )
        tool = "vault_graph_neighborhood"
        with patch(
            "markdown_vault_mcp.providers.get_embedding_provider",
            return_value=MockEmbeddingProvider(),
        ):
            async with Client(make_server()) as client:
                await wait_for_mcp_writer_drain(client)
                deep = await _call(client, tool, path="a.md", depth=2)
                capped = await _call(client, tool, path="a.md", max_nodes=1)
                similar = await _call(
                    client, tool, path="alone.md", include_semantic=True
                )
        # The vault has embeddings, and semantic edges are off by default.
        assert [edge["type"] for edge in deep["edges"]] == ["markdown", "wikilink"]
        assert ([n["id"] for n in capped["nodes"]], capped["truncated"]) == (
            ["a.md"],
            True,
        )
        assert {(e["from"], e["to"], e["type"]) for e in similar["edges"]} == {
            ("alone.md", other, "semantic") for other in ("a.md", "b.md", "sub/c.md")
        }


# ---------------------------------------------------------------------------
# Semantic graph HTML checks
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_mcp_env")
class TestSemanticGraphHTML:
    """Verify semantic similarity graph features in the SPA HTML."""

    async def test_semantic_toggle_button(self) -> None:
        html = await get_app_html()
        assert 'id="graph-semantic-btn"' in html

    async def test_include_semantic_passed_to_tool(self) -> None:
        html = await get_app_html()
        assert "include_semantic" in html
        assert "semanticEnabled" in html

    async def test_semantic_edge_is_dashed_accent_not_purple(self) -> None:
        html = await get_app_html()
        # The old purple semantic constant is gone; semantic reads as dashed accent.
        assert "#a855f7" not in html
        assert "_SEMANTIC_EDGE_COLOR" not in html
        assert "isSemantic" in html
        assert "dashes" in html

    async def test_semantic_edge_accent_color(self) -> None:
        html = await get_app_html()
        assert "color: c.accent, opacity: 0.75" in html

    async def test_semantic_edge_dashed(self) -> None:
        html = await get_app_html()
        # Semantic edges rendered as dashed lines
        assert "isSemantic" in html
        assert "dashes" in html

    async def test_folder_color_palette(self) -> None:
        html = await get_app_html()
        assert "_FOLDER_COLORS" in html
        assert "_folderColor" in html

    async def test_cross_view_currentpath(self) -> None:
        html = await get_app_html()
        assert "currentPath" in html

    async def test_graph_refreshes_on_theme_change(self) -> None:
        html = await get_app_html()
        # Pin the actual event binding (listener + dispatch), not just the
        # string, so a stub can't satisfy the test.
        assert "window.addEventListener('vault-theme-changed', refreshColors)" in html
        # Pins core.js's dispatch specifically, not only graph.js's listener.
        assert "new CustomEvent('vault-theme-changed'" in html

    async def test_semantic_toggle_active_is_accent(self) -> None:
        html = await get_app_html()
        # Pins the toggle wiring + the CSS rule (accent-soft alone is a
        # shared token used by other components).
        assert "classList.toggle('active', semanticEnabled)" in html
        assert ".action-btn.active {" in html
