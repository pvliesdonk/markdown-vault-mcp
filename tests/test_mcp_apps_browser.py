"""Tests for the Vault Browser MCP App view.

Covers issue #276: marked.js + DOMPurify, and HTML browser view content. The
tools it calls are tested in ``test_vault_app_tools.py``.
"""

from __future__ import annotations

import re

import pytest

from tests.conftest import get_app_html

# ---------------------------------------------------------------------------
# Browser HTML content
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_mcp_env")
class TestBrowserHTML:
    """Verify browser elements exist in the SPA HTML."""

    async def test_marked_js_vendored(self) -> None:
        html = await get_app_html()
        assert "marked@" in html
        assert "(vendored)" in html

    async def test_dompurify_vendored(self) -> None:
        html = await get_app_html()
        assert "dompurify@" in html
        assert "(vendored)" in html
        assert "DOMPurify.sanitize" in html

    async def test_browser_layout(self) -> None:
        html = await get_app_html()
        assert "browser-layout" in html
        assert "browser-sidebar" in html
        assert "browser-preview" in html

    async def test_folder_tree(self) -> None:
        html = await get_app_html()
        assert 'id="browser-tree"' in html
        assert "tree-folder" in html
        assert "tree-note" in html

    async def test_search_input(self) -> None:
        html = await get_app_html()
        field = re.search(r'<input\b[^>]*\bid="browser-search-input"[^>]*>', html)
        assert field is not None
        assert 'aria-label="Search vault"' in field.group()

    async def test_search_clear_button(self) -> None:
        html = await get_app_html()
        assert 'id="browser-search-clear"' in html

    async def test_search_field_paper(self) -> None:
        html = await get_app_html()
        # Paper search field: a container with a magnifier icon and a hybrid badge.
        assert "search-field" in html
        assert "search-ico" in html
        assert "hybrid-badge" in html

    async def test_tree_row_icons(self) -> None:
        html = await get_app_html()
        # Folders carry a rotatable chevron; files/attachments carry a leading icon.
        assert "tree-chevron" in html
        assert "tree-ico" in html
        assert "tree-label" in html

    async def test_preview_panel(self) -> None:
        html = await get_app_html()
        assert 'id="browser-preview"' in html
        assert "preview-content" in html

    async def test_disabled_edit_button(self) -> None:
        html = await get_app_html()
        assert "edit-btn-disabled" in html
        assert "Coming soon" in html

    async def test_send_to_claude_in_preview(self) -> None:
        html = await get_app_html()
        assert "preview-send-btn" in html

    async def test_context_button_in_preview(self) -> None:
        html = await get_app_html()
        assert "preview-ctx-btn" in html

    async def test_graph_button_in_preview(self) -> None:
        html = await get_app_html()
        assert "preview-graph-btn" in html

    async def test_marked_parse_call(self) -> None:
        html = await get_app_html()
        assert "marked.parse" in html

    async def test_paper_font_variables(self) -> None:
        html = await get_app_html()
        # The Browser (and the wider SPA) applies the Paper type system via CSS
        # font variables; the search input reads --font-body.
        assert "var(--font-body)" in html
        assert "--font-head" in html
        assert "--font-mono" in html

    async def test_update_model_context(self) -> None:
        html = await get_app_html()
        assert "'browser'" in html
        assert "updateContext" in html
