"""Tests for MCP Apps foundation: the HTML of the SPA shell (#273).

Its settings are tested in ``test_vault_apps.py`` and how it is served in
``test_server_apps.py``.
"""

from __future__ import annotations

import pytest
from fastmcp import Client

from tests.server_factory import make_server

# ---------------------------------------------------------------------------
# SPA shell resource
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_mcp_env")
class TestSPAShellResource:
    """Tests for the ui://markdown_vault_mcp/app.html resource."""

    async def test_resource_registered(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resources = await client.list_resources()
            uris = [str(r.uri) for r in resources]
            assert "ui://markdown_vault_mcp/app.html" in uris

    async def test_html_contains_ext_apps_sdk(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert "@modelcontextprotocol/ext-apps" in html

    async def test_html_contains_tab_navigation(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert 'data-tab="context"' in html
            assert 'data-tab="graph"' in html
            assert 'data-tab="browse"' in html

    async def test_html_contains_host_theming(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert "handleHostContext" in html
            assert "applyDocumentTheme" in html
            assert "--color-background-primary" in html
            assert "--color-text-primary" in html

    async def test_accent_is_paper_literal_not_host_semantic(self) -> None:
        """The Paper accent ramp is terracotta literals in both themes, never
        aliased to a host semantic slot (aliasing ``--accent`` to
        ``--color-text-info`` leaked the host's blue into links/tabs/buttons)."""
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            # Whole class purged — the semantic info/inverse slots must not appear
            # anywhere (the accent alias and the graph .action-btn both used them).
            assert "--color-text-info" not in html
            assert "--color-text-inverse" not in html
            # The whole accent ramp is Paper literals in both themes. Collapse
            # whitespace so column alignment in the source isn't load-bearing.
            norm = " ".join(html.split())
            accent_literals = [
                "--accent: #b25a35",  # light
                "--accent-ink: #ffffff",
                "--accent-soft: #f3e4d8",
                "--accent: #d68a5f",  # dark
                "--accent-ink: #241a12",
                "--accent-soft: #39291d",
            ]
            for decl in accent_literals:
                assert decl in norm, f"accent not a Paper literal: {decl}"
            # The graph toolbar's primary button uses the Paper accent.
            assert "background: var(--accent); color: var(--accent-ink)" in norm

    async def test_neutrals_inherit_host_with_paper_fallback(self) -> None:
        """Every neutral chrome token (and the ``--warn`` state) inherits its host
        ``--color-*`` slot with a Paper fallback, in both the light (``:root``)
        and dark (``[data-theme="dark"]``) blocks. Each is pinned with its
        theme's fallback hex, so a revert of any token to a hardcoded literal in
        either theme fails here."""
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            # Collapse whitespace so column alignment in the source isn't load-bearing.
            norm = " ".join(html.split())
            host_inherited = [
                # light (:root) block
                "--panel: var(--color-background-primary, #fbf8f1)",
                "--panel-2: var(--color-background-secondary, #f2ecdf)",
                "--ink: var(--color-text-primary, #2a2620)",
                "--ink-2: var(--color-text-secondary, #5c5446)",
                "--muted: var(--color-text-tertiary, #928975)",
                "--border: var(--color-border-primary, #e4dbc9)",
                "--border-2: var(--color-border-secondary, #efe8d9)",
                "--edge: var(--color-border-primary, #d3c7ad)",
                "--warn: var(--color-text-danger, #b4472c)",
                # dark ([data-theme="dark"]) block
                "--panel: var(--color-background-primary, #252118)",
                "--panel-2: var(--color-background-secondary, #2e281d)",
                "--ink: var(--color-text-primary, #ece4d4)",
                "--ink-2: var(--color-text-secondary, #bcb29c)",
                "--muted: var(--color-text-tertiary, #8f8571)",
                "--border: var(--color-border-primary, #39311f)",
                "--border-2: var(--color-border-secondary, #433a26)",
                "--edge: var(--color-border-primary, #4c4230)",
                "--warn: var(--color-text-danger, #e08163)",
            ]
            for decl in host_inherited:
                assert decl in norm, f"neutral not host-inherited: {decl}"

    async def test_html_handlers_before_connect(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            # Handlers must be registered before app.connect()
            connect_pos = html.index("app.connect()")
            on_tool_result_pos = html.index("app.ontoolresult")
            assert on_tool_result_pos < connect_pos

    async def test_html_contains_fullscreen_toggle(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert "fullscreenBtn" in html
            assert "requestDisplayMode" in html

    async def test_html_sizing_is_container_dimensions_aware(self) -> None:
        """#859: the app must derive its size mode from the host's
        containerDimensions (fixed height -> fill/scroll; flexible -> grow to
        content) instead of hard-pinning height:100vh. Anchored to the
        view-specific applySizeMode logic and the flexible CSS branch, not
        vendored-library text."""
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert "applySizeMode" in html
            assert "containerDimensions" in html
            assert "data-size-mode" in html
            # Must derive size mode from the merged host snapshot, not the
            # partial onhostcontextchanged delta — else a theme-only delta
            # (no containerDimensions) would reset the mode. This also pins the
            # call site, so deleting the wiring can't stay green.
            assert "applySizeMode(app.getHostContext() || ctx)" in html
            # The flexible branch must relax the height pin so content drives —
            # assert the actual declaration, not just the selector, so a revert
            # to height:100vh in that branch can't stay green (would reintroduce
            # the collapsed-to-top-third bug).
            assert 'html[data-size-mode="flexible"] body { height: auto' in html

    async def test_html_enables_autoresize(self) -> None:
        """#859: autoResize must be on so the SDK reports the app's content
        height and the host can size the iframe. The old `autoResize: false`
        (which left mobile hosts unable to learn our height) must be gone."""
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert "autoResize: true" in html
            assert "autoResize: false" not in html

    async def test_html_auto_fullscreen_skips_mobile(self) -> None:
        """#859: auto-fullscreen on load must be gated off mobile, where
        fullscreen has no reliable return path and the inline layout is the
        right default."""
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert "platform !== 'mobile'" in html

    async def test_html_applies_safe_area_insets(self) -> None:
        """#859: the app must consume the host's safeAreaInsets so content
        clears mobile notches / system UI."""
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert "safeAreaInsets" in html
            # The layout must actually consume the insets, not just define the
            # vars — assert the padding declaration so dropping it (while the JS
            # still sets --safe-*) can't stay green.
            assert "padding: var(--safe-top" in html

    async def test_html_contains_ontoolinput(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = resource[0].text
            assert "app.ontoolinput" in html
            assert "processToolInput" in html
            assert "pendingToolInput" in html

    async def test_html_contains_ontoolcancelled(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = resource[0].text
            assert "app.ontoolcancelled" in html

    async def test_html_contains_onteardown(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = resource[0].text
            assert "app.onteardown" in html

    async def test_html_static_import(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = resource[0].text
            # Static import via import map (vendored SDK, Android compatible)
            assert 'from "@modelcontextprotocol/ext-apps"' in html
            assert "importmap" in html
            assert "await import(" not in html

    async def test_html_parse_tool_result(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = resource[0].text
            # parseToolResult extracts JSON from CallToolResult.content[0].text
            assert "parseToolResult" in html
            assert "content.find(c => c.type === 'text')" in html
            # Must be at module scope — before any IIFE — so Browse/Graph views
            # can access it (regression guard for d9962d7).
            parse_pos = html.find("function parseToolResult")
            iife_pos = html.find("app.ontoolinput")
            assert parse_pos != -1, "parseToolResult not found in app.html"
            assert iife_pos != -1, "app.ontoolinput not found in app.html"
            assert parse_pos < iife_pos, (
                "parseToolResult must be defined at module scope before app.ontoolinput"
            )

    async def test_html_browse_fallback_when_no_tool_input(self) -> None:
        """After connect, app defaults to browse view when ontoolinput never fires."""
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = resource[0].text
            # The else branch after pendingToolInput check must switch to browse
            assert "switchTab('browse')" in html
            assert "window.loadBrowser" in html

    async def test_html_contains_error_handler(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert "app.onerror" in html

    async def test_html_contains_navigate_to(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert "navigateTo" in html

    async def test_html_contains_send_to_llm(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert "sendToLLM" in html
            assert "sendMessage" in html

    async def test_html_contains_update_context(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resource = await client.read_resource("ui://markdown_vault_mcp/app.html")
            html = (
                resource[0].text if hasattr(resource[0], "text") else str(resource[0])
            )
            assert "updateContext" in html
            assert "updateModelContext" in html
