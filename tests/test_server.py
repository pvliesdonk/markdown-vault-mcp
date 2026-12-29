"""Integration tests for server.py using FastMCP test client.

Tests exercise all MCP tools via the in-memory Client transport,
verifying end-to-end behaviour through the full Vault stack.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastmcp import Client, FastMCP

from markdown_vault_mcp.exceptions import ConfigurationError
from tests.server_factory import make_server


class TestServerIcon:
    """Guard the post-construction server-icon attachment in DOMAIN-WIRING.

    ``make_server`` writes the low-level ``mcp._mcp_server.icons`` field because
    FastMCP's public ``icons`` property is read-only and the template-skeleton
    constructor carries no icons. This test fails loudly if a FastMCP upgrade
    renames that field, rather than silently dropping the icon.
    """

    @pytest.mark.usefixtures("_mcp_env")
    def test_server_icon_attached(self) -> None:
        from markdown_vault_mcp._icons import _SERVER_ICON

        server = make_server()
        assert server.icons  # non-empty
        assert server.icons == _SERVER_ICON


def _route_paths(server: FastMCP) -> set[str]:
    return {r.path for r in server._additional_http_routes}


@pytest.mark.medium
@pytest.mark.usefixtures("_mcp_env")
class TestWebhookWiring:
    """The server mounts the webhook routes its settings and transport allow.

    Which credential mounts which route, and what is said about one that does
    little, is in ``test_webhooks.py``.
    """

    @pytest.mark.parametrize(
        ("transport", "mounted"),
        [("http", {"/github-webhook", "/gitlab-webhook"}), ("stdio", set())],
    )
    def test_both_hosts_mount_side_by_side_over_http_only(
        self, monkeypatch: pytest.MonkeyPatch, transport: str, mounted: set[str]
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET", "gh")
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN",
            "whsec_paWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaU=",
        )
        paths = _route_paths(make_server(transport=transport))
        assert {path for path in paths if path.endswith("-webhook")} == mounted

    def test_a_signing_token_that_holds_no_key_fails_startup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An error at once, not a 401 for every delivery."""
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN", "whsec_not base64!!"
        )
        with pytest.raises(ConfigurationError, match="signing token"):
            make_server(transport="http")


# ---------------------------------------------------------------------------
# OIDC auth configuration
# ---------------------------------------------------------------------------

_OIDC_VARS = (
    "MARKDOWN_VAULT_MCP_AUTH_MODE",
    "MARKDOWN_VAULT_MCP_BASE_URL",
    "MARKDOWN_VAULT_MCP_OIDC_CONFIG_URL",
    "MARKDOWN_VAULT_MCP_OIDC_CLIENT_ID",
    "MARKDOWN_VAULT_MCP_OIDC_CLIENT_SECRET",
    "MARKDOWN_VAULT_MCP_OIDC_JWT_SIGNING_KEY",
    "MARKDOWN_VAULT_MCP_OIDC_AUDIENCE",
    "MARKDOWN_VAULT_MCP_OIDC_REQUIRED_SCOPES",
    "MARKDOWN_VAULT_MCP_OIDC_VERIFY_ACCESS_TOKEN",
)

_OIDC_REQUIRED = {
    "MARKDOWN_VAULT_MCP_BASE_URL": "https://mcp.example.com",
    "MARKDOWN_VAULT_MCP_OIDC_CONFIG_URL": "https://auth.example.com/.well-known/openid-configuration",
    "MARKDOWN_VAULT_MCP_OIDC_CLIENT_ID": "test-client",
    "MARKDOWN_VAULT_MCP_OIDC_CLIENT_SECRET": "test-secret",
}


# ---------------------------------------------------------------------------
# Lifespan: auto-build embeddings on startup
# ---------------------------------------------------------------------------


class TestLifespanAutoEmbeddings:
    """Verify that the lifespan auto-builds embeddings when configured."""

    async def test_embeddings_auto_built_on_startup(
        self,
        vault_path: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With EMBEDDINGS_PATH set, startup submits a BuildEmbeddings job
        that the writer drains in the background (#559)."""
        import asyncio as _asyncio
        from unittest.mock import patch

        from .conftest import MockEmbeddingProvider

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_READ_ONLY", raising=False)
        embeddings_path = str(tmp_path / "embeddings")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH", embeddings_path)

        mock_prov = MockEmbeddingProvider()
        # Patch at providers module — the lifespan uses a local import so the
        # patched attribute is resolved at call time.  If the import moves to
        # module level, patch "markdown_vault_mcp.server.get_embedding_provider" instead.
        with patch(
            "markdown_vault_mcp.providers.get_embedding_provider",
            return_value=mock_prov,
        ):
            server = make_server()
            async with Client(server) as client:
                # BuildEmbeddings is fire-and-forget on the writer FIFO;
                # poll until the writer drains and chunks are present.
                data: dict[str, Any] = {}
                for _ in range(50):
                    result = await client.call_tool_mcp("embeddings_status", {})
                    data = json.loads(result.content[0].text)
                    if data.get("chunk_count", 0) > 0:
                        break
                    await _asyncio.sleep(0.1)
        assert data["chunk_count"] > 0

    async def test_subsequent_startup_skips_rebuild(
        self,
        vault_path: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With existing embeddings on disk, startup loads them without rebuilding."""
        import asyncio as _asyncio
        from unittest.mock import patch

        from .conftest import MockEmbeddingProvider

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_READ_ONLY", raising=False)
        embeddings_path = str(tmp_path / "embeddings")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH", embeddings_path)

        mock_prov = MockEmbeddingProvider()
        count1 = 0
        # First startup: build embeddings from scratch (writer-async).
        with patch(
            "markdown_vault_mcp.providers.get_embedding_provider",
            return_value=mock_prov,
        ):
            server = make_server()
            async with Client(server) as client:
                for _ in range(50):
                    r1 = await client.call_tool_mcp("embeddings_status", {})
                    count1 = json.loads(r1.content[0].text)["chunk_count"]
                    if count1 > 0:
                        break
                    await _asyncio.sleep(0.1)
        assert count1 > 0

        # Second startup: should load from disk, not re-embed.
        mock_prov2 = MockEmbeddingProvider()
        embed_calls: list[int] = []
        original_embed = mock_prov2.embed

        def tracking_embed(texts: list[str]) -> list[list[float]]:
            embed_calls.append(len(texts))
            return original_embed(texts)

        mock_prov2.embed = tracking_embed  # type: ignore[method-assign]
        count2 = 0
        with patch(
            "markdown_vault_mcp.providers.get_embedding_provider",
            return_value=mock_prov2,
        ):
            server2 = make_server()
            async with Client(server2) as client2:
                for _ in range(50):
                    r2 = await client2.call_tool_mcp("embeddings_status", {})
                    count2 = json.loads(r2.content[0].text)["chunk_count"]
                    if count2 == count1:
                        break
                    await _asyncio.sleep(0.1)
        assert count2 == count1
        # embed() must NOT have been called — vectors were loaded from disk.
        assert embed_calls == [], f"embed() was called with {embed_calls} texts"

    async def test_no_embeddings_without_config(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Without EMBEDDINGS_PATH, startup does not build embeddings."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_READ_ONLY", raising=False)

        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp("stats", {})
        data = json.loads(result.content[0].text)
        assert data["semantic_search_available"] is False


# ---------------------------------------------------------------------------
# Bearer token auth configuration
# ---------------------------------------------------------------------------

_BEARER_VARS = ("MARKDOWN_VAULT_MCP_BEARER_TOKEN",)


class TestAuthModeSelection:
    """Tests for auth mode selection in make_server().

    Exercises the real make_server() assembly for the modes MV is
    responsible for wiring: multi, bearer-only, oidc-proxy, and none, plus
    the OIDC security defaults (blank scopes -> ["openid"], verify_id_token).
    Remote-mode discovery and RemoteAuthProvider assembly belong to ``_auth``
    (tested in ``tests/test_build_auth.py`` and ``tests/test_auth_builders.py``); MV's only remote responsibility — the OIDC env vars
    reaching config.server — is covered by TestServerConfigComposition.
    """

    @pytest.fixture(autouse=True)
    def _clear_all_auth_vars(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for var in (*_BEARER_VARS, *_OIDC_VARS):
            monkeypatch.delenv(var, raising=False)

    def test_multi_auth_when_both_configured(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """When both bearer and OIDC are configured, MultiAuth is used."""
        from unittest.mock import MagicMock, patch

        from fastmcp.server.auth import MultiAuth

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BEARER_TOKEN", "my-token")
        for var, val in _OIDC_REQUIRED.items():
            monkeypatch.setenv(var, val)

        mock_cls = MagicMock()
        with (
            patch("fastmcp.server.auth.oidc_proxy.OIDCProxy", mock_cls),
            caplog.at_level(logging.INFO),
        ):
            server = make_server()

        assert isinstance(server.auth, MultiAuth)
        assert "using bearer token auth" not in caplog.text
        assert "auth_mode_resolved" in caplog.text
        assert "mode=multi" in caplog.text

    def test_multi_auth_contains_both_verifiers(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """MultiAuth instance includes one StaticTokenVerifier and one OIDCProxy."""
        from unittest.mock import MagicMock, patch

        from fastmcp.server.auth import MultiAuth, StaticTokenVerifier

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BEARER_TOKEN", "my-token")
        for var, val in _OIDC_REQUIRED.items():
            monkeypatch.setenv(var, val)

        mock_oidc = MagicMock()
        mock_cls = MagicMock(return_value=mock_oidc)
        with patch("fastmcp.server.auth.oidc_proxy.OIDCProxy", mock_cls):
            server = make_server()

        assert isinstance(server.auth, MultiAuth)
        # OIDCProxy is an OAuthProvider — must be server=, not in verifiers=,
        # so that MultiAuth.get_routes() delegates OAuth endpoints to it.
        assert server.auth.server is mock_oidc
        verifiers = server.auth.verifiers
        assert len(verifiers) == 1
        assert isinstance(verifiers[0], StaticTokenVerifier)

    def test_multi_auth_required_scopes_empty(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """MultiAuth must have empty required_scopes.

        OIDC sets required_scopes=["openid"] on itself.  If MultiAuth
        inherits that, the HTTP middleware rejects bearer tokens that
        lack "openid" — effectively requiring OIDC for *every* request
        and breaking the "either" contract.  Overriding to [] lets each
        verifier enforce its own scope requirements independently.
        """
        from unittest.mock import MagicMock, patch

        from fastmcp.server.auth import MultiAuth

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BEARER_TOKEN", "my-token")
        for var, val in _OIDC_REQUIRED.items():
            monkeypatch.setenv(var, val)

        mock_oidc = MagicMock()
        mock_oidc.required_scopes = ["openid"]
        mock_cls = MagicMock(return_value=mock_oidc)
        with patch("fastmcp.server.auth.oidc_proxy.OIDCProxy", mock_cls):
            server = make_server()

        assert isinstance(server.auth, MultiAuth)
        assert server.auth.required_scopes == []

    def test_falls_through_to_oidc_when_no_bearer(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Without bearer token, OIDC is used if configured."""
        from unittest.mock import MagicMock, patch

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        for var, val in _OIDC_REQUIRED.items():
            monkeypatch.setenv(var, val)

        mock_cls = MagicMock()
        with patch("fastmcp.server.auth.oidc_proxy.OIDCProxy", mock_cls):
            server = make_server()

        # Server must use the OIDC mock, not bearer
        assert server.auth is not None
        assert server.auth is mock_cls.return_value

    def test_bearer_only_when_no_oidc(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Only BEARER_TOKEN set (no OIDC) -> server.auth is a StaticTokenVerifier."""
        from fastmcp.server.auth import StaticTokenVerifier

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BEARER_TOKEN", "secret")

        server = make_server()

        assert isinstance(server.auth, StaticTokenVerifier)

    def test_oidc_blank_required_scopes_defaults_to_openid(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Blank OIDC_REQUIRED_SCOPES -> OIDCProxy enforces ["openid"].

        Security default: leaving scopes unset must still enforce openid
        (core maps the empty tuple to ["openid"]); the assembled server must
        not silently accept any-scope tokens.
        """
        from unittest.mock import MagicMock, patch

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        for var, val in _OIDC_REQUIRED.items():
            monkeypatch.setenv(var, val)
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OIDC_REQUIRED_SCOPES", "")

        mock_cls = MagicMock()
        with patch("fastmcp.server.auth.oidc_proxy.OIDCProxy", mock_cls):
            make_server()

        assert mock_cls.call_args.kwargs["required_scopes"] == ["openid"]

    def test_oidc_verify_id_token_follows_verify_access_token(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """OIDCProxy verifies the id_token by default; verify_access_token flips it.

        Security default: unset OIDC_VERIFY_ACCESS_TOKEN must verify the
        id_token (verify_id_token=True); setting it true switches verification
        to the access token (verify_id_token=False).
        """
        from unittest.mock import MagicMock, patch

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        for var, val in _OIDC_REQUIRED.items():
            monkeypatch.setenv(var, val)

        mock_cls = MagicMock()
        with patch("fastmcp.server.auth.oidc_proxy.OIDCProxy", mock_cls):
            make_server()
        assert mock_cls.call_args.kwargs["verify_id_token"] is True

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OIDC_VERIFY_ACCESS_TOKEN", "true")
        mock_cls.reset_mock()
        with patch("fastmcp.server.auth.oidc_proxy.OIDCProxy", mock_cls):
            make_server()
        assert mock_cls.call_args.kwargs["verify_id_token"] is False

    def test_no_auth_when_nothing_configured(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Without any auth vars, server runs unauthenticated and logs at WARNING."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))

        with caplog.at_level(logging.WARNING):
            server = make_server()

        assert server.auth is None
        assert "unauthenticated" in caplog.text
        warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert any("unauthenticated" in r.message for r in warning_records), (
            "No-auth message must be logged at WARNING level, not INFO"
        )

    def test_auth_mode_reports_none_when_build_auth_fails(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """If build_auth returns None despite OIDC config, the startup
        summary reports ``auth=none``.

        Guards against the log drifting from reality when e.g. OIDC
        discovery fails: field presence alone would suggest ``oidc-proxy``,
        but the actual auth object is ``None`` so ``server_configured`` must
        say ``none``. ``build_auth`` is ``_auth``'s own function, so mocking
        it out here also skips its ``auth_mode_resolved`` announcement —
        the ``server_configured`` line is the one summary this test can
        still observe.
        """
        from unittest.mock import patch

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        for var, val in _OIDC_REQUIRED.items():
            monkeypatch.setenv(var, val)

        with (
            patch("markdown_vault_mcp.server.build_auth", return_value=None),
            caplog.at_level(logging.INFO),
        ):
            server = make_server()

        assert server.auth is None
        assert "server_configured" in caplog.text
        assert "auth=none" in caplog.text


class TestStartupSummaryLogging:
    """Tests for the make_server() startup-summary log line.

    The two remaining cases assert the INFO startup summary (which
    reports auth mode, version, and read-only state) and the version
    fallback when the package metadata is unavailable.
    """

    def test_startup_summary_logged(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        with caplog.at_level(logging.INFO):
            make_server()
        assert "server_configured" in caplog.text
        assert "version=" in caplog.text
        assert "auth=none" in caplog.text
        # READ_ONLY is unset, so the summary reports the default (#1113).
        assert "read-write" in caplog.text

        caplog.clear()
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
        with caplog.at_level(logging.INFO):
            make_server()
        assert "read-only" in caplog.text

    def test_startup_version_fallback(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Version falls back to 'unknown' when package is not installed."""
        from importlib.metadata import PackageNotFoundError

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        monkeypatch.setattr(
            "markdown_vault_mcp.server._pkg_version",
            lambda _name: (_ for _ in ()).throw(PackageNotFoundError("test")),
        )
        with caplog.at_level(logging.INFO):
            make_server()
        assert "version=unknown" in caplog.text


# ---------------------------------------------------------------------------
# Middleware stack
# ---------------------------------------------------------------------------


class TestMiddlewareStack:
    """Verify that make_server() wires the request-logging middleware."""

    @pytest.mark.usefixtures("_mcp_env")
    def test_default_middleware_wired(self) -> None:
        """make_server() installs exactly one RequestLoggingMiddleware.

        pvl-core v8 moved the Rich-vs-JSON choice to the root handler
        (``MARKDOWN_VAULT_MCP_LOG_FORMAT``), so the middleware itself no
        longer carries a ``structured`` flag — only wiring and traceback
        inclusion are its concern now. Rich-vs-JSON output shape is
        exercised at the process level in test_container_logging.py.
        """
        from markdown_vault_mcp._request_logging import RequestLoggingMiddleware

        server = make_server()
        mws = [m for m in server.middleware if isinstance(m, RequestLoggingMiddleware)]
        assert len(mws) == 1
        assert mws[0].include_traceback is False

    @pytest.mark.usefixtures("_mcp_env")
    def test_middleware_includes_traceback_at_debug_level(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``include_traceback`` follows the root logger, set before wiring.

        ``wire_middleware_stack`` infers traceback inclusion from whether
        the root logger is enabled for DEBUG at the moment it runs, so
        ``-v`` (or ``MARKDOWN_VAULT_MCP_LOG_LEVEL=DEBUG``) must be applied
        before ``make_server`` wires the middleware.
        """
        from markdown_vault_mcp._request_logging import RequestLoggingMiddleware

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_LOG_LEVEL", "DEBUG")
        root = logging.getLogger()
        saved_level = root.level
        try:
            root.setLevel(logging.DEBUG)
            server = make_server()
        finally:
            root.setLevel(saved_level)
        mws = [m for m in server.middleware if isinstance(m, RequestLoggingMiddleware)]
        assert len(mws) == 1
        assert mws[0].include_traceback is True


# ---------------------------------------------------------------------------
# #609: make_server reuses a provided config instead of re-reading env
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_mcp_env")
def test_make_server_reuses_provided_config_without_re_reading_env() -> None:
    """make_server(config=...) must not call ProjectConfig.from_env again (#609)."""
    from unittest.mock import patch

    from markdown_vault_mcp.config import ProjectConfig

    config = ProjectConfig.from_env()
    with patch.object(ProjectConfig, "from_env", wraps=ProjectConfig.from_env) as spy:
        make_server(config=config)
    spy.assert_not_called()


@pytest.mark.usefixtures("_mcp_env")
def test_make_server_reads_config_from_env_once_when_not_provided() -> None:
    """make_server() with no config reads env exactly once."""
    from unittest.mock import patch

    from markdown_vault_mcp.config import ProjectConfig

    with patch.object(ProjectConfig, "from_env", wraps=ProjectConfig.from_env) as spy:
        make_server()
    spy.assert_called_once()


@pytest.mark.usefixtures("_mcp_env")
async def test_lifespan_uses_provided_config_not_a_second_env_read(
    tmp_path: Path,
) -> None:
    """The provided config drives the vault lifespan too (#609/#902).

    make_server hands its already-loaded config to the no-arg server_lifespan via
    set_pending_config, so ``Service()`` builds the vault from it and never
    re-reads the environment at server start — including on a ref-counted lifespan
    RE-ENTRY (a new session opening after all sessions closed rebuilds the vault),
    which is why the staged config must survive the first construction.
    """
    from unittest.mock import patch

    from fastmcp import Client

    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.domain import get_vault_singleton

    (tmp_path / "note.md").write_text("# n\n\nbody", encoding="utf-8")
    config = ProjectConfig(source_dir=tmp_path, read_only=False)
    server = make_server(config=config)

    def _boom(*_a: object, **_kw: object) -> ProjectConfig:
        raise AssertionError("lifespan re-read env instead of the provided config")

    with patch.object(ProjectConfig, "from_env", _boom):
        # First lifespan entry.
        async with Client(server):
            assert get_vault_singleton() is not None
        # Second, sequential entry: the lifespan re-enters and rebuilds Service();
        # the staged config must still be honoured (no from_env re-read).
        async with Client(server):
            assert get_vault_singleton() is not None


@pytest.mark.usefixtures("_mcp_env")
async def test_stdio_webhook_credential_leaves_the_file_watcher_running(
    tmp_path: Path,
) -> None:
    """The transport reaches the file-watcher gate through make_server (#1263).

    End-to-end over the staging seam: the transport is a make_server argument,
    not a config field, so the ``Service`` the template's no-arg lifespan
    constructs can only learn it from the staging call. Under stdio the
    credential mounts no route, so the watcher must keep running — otherwise
    this deployment has no external-change detection at all. Entered twice: a
    ref-counted lifespan re-entry builds a fresh ``Service()``, which must see
    the staged transport too.
    """
    from fastmcp import Client

    from markdown_vault_mcp._file_watcher import VaultFileWatcher
    from markdown_vault_mcp.config import ProjectConfig

    (tmp_path / "note.md").write_text("# n\n\nbody", encoding="utf-8")
    config = ProjectConfig(
        source_dir=tmp_path, read_only=False, github_webhook_secret="s3cret"
    )
    server = make_server(transport="stdio", config=config)

    with (
        patch.object(VaultFileWatcher, "start") as mock_start,
        patch.object(VaultFileWatcher, "stop"),
    ):
        async with Client(server):
            pass
        async with Client(server):
            pass

    assert mock_start.call_count == 2


@pytest.mark.usefixtures("_mcp_env")
async def test_http_webhook_credential_stands_the_file_watcher_down(
    tmp_path: Path,
) -> None:
    """The same credential on HTTP does mount a route, so the watcher stays off.

    The other half of the #1263 gate: the webhook owns the reindex cadence
    here, and a watcher scanning mid-checkout is the hazard #558 guards.
    """
    from fastmcp import Client

    from markdown_vault_mcp._file_watcher import VaultFileWatcher
    from markdown_vault_mcp.config import ProjectConfig

    (tmp_path / "note.md").write_text("# n\n\nbody", encoding="utf-8")
    config = ProjectConfig(
        source_dir=tmp_path, read_only=False, github_webhook_secret="s3cret"
    )
    server = make_server(transport="http", config=config)

    with (
        patch.object(VaultFileWatcher, "start") as mock_start,
        patch.object(VaultFileWatcher, "stop"),
    ):
        async with Client(server):
            pass

    mock_start.assert_not_called()
