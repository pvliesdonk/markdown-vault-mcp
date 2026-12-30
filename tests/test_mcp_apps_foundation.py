"""Tests for MCP Apps foundation: the SPA shell, its domain and its tool names.

Covers issue #273: resource registration, domain computation, and HTML content
verification. The tools are tested in ``test_vault_app_tools.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from fastmcp import Client
from fastmcp.server.providers.addressing import hash_tool

from markdown_vault_mcp._server_apps import (
    _APP_NAME,
    _APP_TOOL_NAMES,
    _app_tool_meta,
    _hashed,
    _rewrite_spa_app_tool_calls,
)
from markdown_vault_mcp._vault_apps import (
    _compute_claude_app_domain,
    vault_app_resource_config,
)
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path


# ---------------------------------------------------------------------------
# Domain computation
# ---------------------------------------------------------------------------


class TestComputeClaudeAppDomain:
    """Tests for _compute_claude_app_domain()."""

    def test_no_base_url_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_BASE_URL", raising=False)
        assert _compute_claude_app_domain() is None

    def test_empty_base_url_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "  ")
        assert _compute_claude_app_domain() is None

    def test_base_url_computes_domain(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://vault.example.com")
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_HTTP_PATH", raising=False)
        result = _compute_claude_app_domain()
        assert result is not None
        assert result.endswith(".claudemcpcontent.com")
        # Prefix should be 32-char hex
        prefix = result.split(".")[0]
        assert len(prefix) == 32
        assert all(c in "0123456789abcdef" for c in prefix)

    def test_app_domain_env_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """APP_DOMAIN env var is tested at the register_apps level, not here."""
        # _compute_claude_app_domain() only looks at BASE_URL
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://example.com")
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_HTTP_PATH", raising=False)
        result = _compute_claude_app_domain()
        assert result is not None

    def test_custom_http_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://example.com")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_HTTP_PATH", "/custom/path")
        result1 = _compute_claude_app_domain()

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_HTTP_PATH", "/mcp")
        result2 = _compute_claude_app_domain()

        # Different paths should produce different domains
        assert result1 != result2

    def test_trailing_slash_stripped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://example.com/")
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_HTTP_PATH", raising=False)
        result1 = _compute_claude_app_domain()

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://example.com")
        result2 = _compute_claude_app_domain()

        assert result1 == result2

    def test_domain_http_path_no_leading_slash(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://v.example.com")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_HTTP_PATH", "custom")
        result = _compute_claude_app_domain()
        assert result is not None
        assert result.endswith(".claudemcpcontent.com")


@pytest.mark.small
def test_a_domain_that_is_set_goes_before_the_computed_one(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://vault.example.com")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_APP_DOMAIN", " example.com ")
    with caplog.at_level("INFO", logger="markdown_vault_mcp._vault_apps"):
        assert vault_app_resource_config().domain == "example.com"
    assert caplog.messages == ["apps_domain_resolved domain=example.com"]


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


# ---------------------------------------------------------------------------
# Domain env var override
# ---------------------------------------------------------------------------


class TestAppDomainOverride:
    """Test that APP_DOMAIN env var takes precedence over auto-compute."""

    def test_explicit_app_domain(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When APP_DOMAIN is set, it should be used verbatim."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_APP_DOMAIN", "custom.example.com")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://vault.example.com")
        # The override happens in register_apps, not in _compute_claude_app_domain.
        # We just verify compute still works independently.
        computed = _compute_claude_app_domain()
        assert computed is not None
        assert computed != "custom.example.com"

    def test_app_domain_overrides_base_url(
        self, vault_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When both APP_DOMAIN and BASE_URL are set, APP_DOMAIN wins."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_APP_DOMAIN", "custom.example.com")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://vault.example.com")
        # Server creates successfully — no assertion on domain value since
        # it's internal to the resource config, but the server should not error.
        server = make_server()
        assert server is not None


class TestSPARewriteValidation:
    """Error-path coverage for `_rewrite_spa_app_tool_calls` and `_app_tool_meta`.

    These guards run at module-import time on production code paths and
    can't be exercised through the public MCP surface — direct unit
    tests are the only way to cover them.

    Regex matches are anchored to each production message's distinctive
    prefix so a future error string change in an adjacent branch can't
    silently satisfy the wrong assertion.
    """

    def test_rewrite_no_vault_calls_raises(self) -> None:
        with pytest.raises(RuntimeError, match=r"^SPA rewrite found zero "):
            _rewrite_spa_app_tool_calls("<html>no vault calls here</html>")

    def test_rewrite_unexpected_tool_raises(self) -> None:
        # Provide every declared name plus one typo so `missing` is empty
        # and only the `unexpected` branch can fire — isolates the test
        # from the production check ordering.
        all_valid = " ".join(f"app___{n}" for n in _APP_TOOL_NAMES)
        with pytest.raises(RuntimeError, match=r"^SPA references unknown tools:"):
            _rewrite_spa_app_tool_calls(f"{all_valid} app___vault_typo_unknown")

    def test_rewrite_missing_declared_tool_raises(self) -> None:
        # The "missing" branch only fires when at least 2 tools are declared.
        # Assert that precondition explicitly so a future single-tool refactor
        # produces a clear error message instead of a mysterious "expected
        # RuntimeError, got nothing".
        assert len(_APP_TOOL_NAMES) >= 2, (
            "test invariant: needs >=2 declared tools to trigger the missing branch"
        )
        name = sorted(_APP_TOOL_NAMES)[0]
        with pytest.raises(
            RuntimeError, match=r"^SPA doesn't reference declared tools:"
        ):
            _rewrite_spa_app_tool_calls(f"app___{name}")

    def test_app_tool_meta_unknown_raises(self) -> None:
        with pytest.raises(ValueError, match=r"^Unknown app tool "):
            _app_tool_meta("vault_unknown_tool")

    def test_app_tool_meta_uses_public_hash_key(self) -> None:
        """FastMCP 4 strips the old private ``_tool_hash`` metadata key."""
        name = "vault_list"
        fastmcp_meta = _app_tool_meta(name)["fastmcp"]
        tool_hash = hash_tool(_APP_NAME, name)
        assert fastmcp_meta["tool_hash"] == tool_hash
        # The callable name carries the same hash; fastmcp 4.2 prefixes it
        # with "__", so match the hash and name rather than the layout.
        assert _hashed(name).endswith(f"{tool_hash}_{name}")
        assert "_tool_hash" not in fastmcp_meta
