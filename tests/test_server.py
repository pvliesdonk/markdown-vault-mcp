"""Integration tests for server.py using FastMCP test client.

Tests exercise all MCP tools via the in-memory Client transport,
verifying end-to-end behaviour through the full Vault stack.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, patch

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError

from markdown_vault_mcp.exceptions import ConfigurationError
from tests.conftest import _meta_stale, _parse_tool_data, wait_for_mcp_writer_drain
from tests.fixtures.git import make_superproject
from tests.server_factory import make_server

if TYPE_CHECKING:
    import mcp.types as mcp_types


@pytest.fixture
def _mcp_env(
    _clear_env: None, vault_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Set minimal env vars for make_server, leaving READ_ONLY at its default.

    That default is ``false`` since #1113, so a server built on this fixture
    is read-write — the same server ``_mcp_env_writable`` produces. **The two
    differ in what they claim, not in what they build**, and the claim is the
    point (#1121):

    - Use **this** fixture when the test is indifferent to the write surface:
      it exercises read tools and asserts nothing about whether write tools
      exist. Such a test keeps passing whatever ``READ_ONLY`` defaults to.
    - Use **``_mcp_env_writable``** when the test needs the write surface —
      it calls a tool in ``WRITE_TOOL_NAMES`` (note that ``fetch`` is one), or
      asserts over a listing, annotation, or prompt set that only contains
      write entries on a writable server. Naming the mode keeps those tests
      honest if the default ever moves again.
    - Use **``_mcp_env_readonly``** to assert the write surface is hidden.

    The default itself is pinned by ``test_config.py`` (search for
    ``read_only is False``), so a future flip fails there by name rather than
    silently changing what every fixture here builds.
    """
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
    monkeypatch.delenv("MARKDOWN_VAULT_MCP_READ_ONLY", raising=False)


@pytest.fixture
def _mcp_env_readonly(
    _clear_env: None, vault_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Set env vars with an explicit read_only=true.

    Read-only is an opt-in since #1113, so every read-only expectation names
    it rather than relying on the default.
    """
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")


@pytest.fixture
def _mcp_env_writable(
    _clear_env: None, vault_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Set env vars with an explicit read_only=false.

    Names the mode rather than inheriting it. Reserved for tests whose
    subject *is* the write surface — see ``_mcp_env`` for how to choose
    between the two, which produce identical servers today (#1121).
    """
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")


@pytest.fixture
def _mcp_env_with_fields(
    _clear_env: None, vault_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Set env vars with indexed frontmatter fields."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
    monkeypatch.delenv("MARKDOWN_VAULT_MCP_READ_ONLY", raising=False)
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEXED_FIELDS", "cluster,tags")


@pytest.fixture
def _mcp_env_maximal(_mcp_env_writable: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Enable every feature that contributes generated instructions."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://vault.example")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SUMMARIZE_OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_MODE", "on")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_BOOT_REINDEX", "false")


# ---------------------------------------------------------------------------
# Server identity
# ---------------------------------------------------------------------------


class TestServerIdentity:
    """Verify SERVER_NAME and INSTRUCTIONS env vars are respected."""

    @pytest.mark.usefixtures("_mcp_env_readonly")
    def test_read_only_when_opted_in(self) -> None:
        server = make_server()
        assert server.name == "markdown-vault-mcp"
        assert "READ-ONLY" in server.instructions
        assert "not available" in server.instructions

    @pytest.mark.usefixtures("_mcp_env")
    def test_defaults_read_write(self) -> None:
        """READ_ONLY defaults to false, so an unset server is read-write.

        Through 3.1 this fixture produced a read-only server; the flip is
        #1113 and is the one 4.0 change where doing nothing on upgrade
        widens what the server may do to the vault.
        """
        server = make_server()
        assert "READ-WRITE" in server.instructions
        assert "'write'" in server.instructions
        assert "'edit'" in server.instructions
        assert "'rename'" in server.instructions
        assert "'delete'" in server.instructions

    @pytest.mark.usefixtures("_mcp_env")
    def test_default_instructions_content(self) -> None:
        server = make_server()
        assert "relative" in server.instructions
        assert "'search'" in server.instructions
        assert "'stats'" in server.instructions
        # The composed text opens with the shaped identity the template-owned
        # scaffold contributes.
        assert server.instructions.startswith(
            "markdown-vault-mcp: Generic markdown vault MCP with hybrid search"
        )
        # The instructions builder does not append an operator-override hint: the
        # instructions are model-facing prose, and the env vars that shape
        # them are documented for operators rather than advertised to the
        # model. Pinned so a regression re-adding it is caught.
        assert "Operators:" not in server.instructions

    def test_mode_line_is_composed_domain_side(self) -> None:
        """The READ-ONLY/READ-WRITE line is ours, not pvl-core's (#1114).

        pvl-core 4.11.2 dropped the announcement because nothing in the
        library enforced it. This server does enforce it, so the sentence is
        a domain snippet with the semantic ``INSTANCE`` role.
        """
        from markdown_vault_mcp._instructions import GuidanceConfig, _domain_snippets
        from markdown_vault_mcp._instructions_builder import InstructionRole

        for read_only, expected in ((True, "READ-ONLY"), (False, "READ-WRITE")):
            snippets = _domain_snippets(GuidanceConfig(read_only=read_only))
            mode = [s for s in snippets if expected in s.text]
            assert len(mode) == 1, f"expected exactly one {expected} snippet"
            assert mode[0].role is InstructionRole.INSTANCE
            assert snippets[0] is mode[0], "the mode fact must be composed first"

    def test_a_server_without_the_boot_reindex_says_to_reindex(self) -> None:
        """#1542: offline changes stay unindexed, so the model is told."""
        from markdown_vault_mcp._instructions import GuidanceConfig, _domain_snippets
        from markdown_vault_mcp._instructions_builder import InstructionRole

        default = _domain_snippets(GuidanceConfig(read_only=False))
        assert not [s for s in default if "reindex" in s.text]

        snippets = _domain_snippets(GuidanceConfig(read_only=False, boot_reindex=False))
        (snippet,) = [s for s in snippets if "reindex" in s.text]
        assert snippet.role is InstructionRole.INSTANCE
        assert snippet.requires_tools == ("reindex",)
        assert "'reindex'" in snippet.text

    @pytest.mark.usefixtures("_mcp_env")
    def test_the_reindex_sentence_follows_the_tool(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#1542: read-only keeps reindex, so the sentence stays; denying drops it."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BOOT_REINDEX", "false")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
        assert "stay unindexed" in (make_server().instructions or "")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_TOOLS_DENY", "reindex")
        assert "stay unindexed" not in (make_server().instructions or "")

    def test_domain_snippets_use_their_normative_roles(self) -> None:
        """Pin the role ownership required by the fastmcp-pvl-core#299 design."""
        from markdown_vault_mcp._instructions import GuidanceConfig, _domain_snippets
        from markdown_vault_mcp._instructions_builder import InstructionRole

        snippets = _domain_snippets(
            GuidanceConfig(
                read_only=False,
                conventions_file="_conventions.md",
                okf_mode="on",
            )
        )
        roles = {snippet.text: snippet.role for snippet in snippets}

        assert roles[next(text for text in roles if "'summarize-subtree'" in text)] is (
            InstructionRole.INSTANCE
        )
        assert roles[next(text for text in roles if "get_conventions" in text)] is (
            InstructionRole.INSTANCE
        )
        assert roles[next(text for text in roles if "OKF bundle" in text)] is (
            InstructionRole.INSTANCE
        )
        assert roles[
            next(text for text in roles if "Find notes with 'search'" in text)
        ] is (InstructionRole.CAPABILITIES)
        assert roles[next(text for text in roles if "'write'/'edit'" in text)] is (
            InstructionRole.WORKFLOWS
        )

    @pytest.mark.usefixtures("_mcp_env_maximal")
    def test_maximal_generated_instructions_fit_target(self) -> None:
        """The complete generated feature matrix keeps operator headroom."""
        from markdown_vault_mcp._instructions_builder import (
            GENERATED_INSTRUCTIONS_TARGET_UTF16,
            utf16_code_units,
        )

        text = make_server(transport="http").instructions or ""
        for required in (
            "READ-WRITE",
            "get_conventions",
            "OKF bundle",
            "create_upload_link",
            "get_job_result",
            "stay unindexed",
        ):
            assert required in text
        assert utf16_code_units(text) <= GENERATED_INSTRUCTIONS_TARGET_UTF16

    @pytest.mark.usefixtures("_mcp_env_maximal")
    def test_representative_operator_context_fits_client_limit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Routing and policy retain their positions inside the client budget."""
        from markdown_vault_mcp._instructions_builder import (
            CLAUDE_CODE_INSTRUCTIONS_LIMIT_UTF16,
            utf16_code_units,
        )

        routing = (
            "Contains craft notes. This instance serves files available at this GitHub URL: "
            "https://github.com/pvliesdonk/corpus/blob/main/"
        )
        policy = "Prefer concise answers and cite each note by path."
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INSTANCE_DESCRIPTION", routing)
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INSTRUCTIONS_EXTRA", policy)

        text = make_server(transport="http").instructions or ""
        assert utf16_code_units(text) <= CLAUDE_CODE_INSTRUCTIONS_LIMIT_UTF16
        assert text.index(routing) < text.index("READ-WRITE") < text.index(policy)
        assert text.index(policy) < text.index("Find notes with 'search'")
        assert text.index("get_job_result") < text.index("Full documentation")

    @pytest.mark.usefixtures("_mcp_env")
    def test_distinct_server_names_produce_distinct_identity_prefixes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prefixes = []
        for name in ("work-vault", "corpus-mcp"):
            monkeypatch.setenv("MARKDOWN_VAULT_MCP_SERVER_NAME", name)
            text = make_server().instructions or ""
            prefixes.append(text.splitlines()[0])
            assert prefixes[-1].startswith(f"{name}: ")

        assert prefixes[0] != prefixes[1]

    @pytest.mark.usefixtures("_mcp_env")
    def test_no_domain_snippet_is_silently_pruned(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every domain fragment survives into the composed instructions.

        The builder drops a snippet whose declared ``tools`` are not all
        exposed, and logs the drop at DEBUG rather than raising — so a tool
        renamed without updating a declaration would silently delete
        guidance from every server. The write half is pinned at import time
        through ``gated_tool``; this covers the rest by turning on the
        features that gate each fragment and asserting all of them land.
        """
        from markdown_vault_mcp._instructions import GuidanceConfig, _domain_snippets
        from markdown_vault_mcp.config import ProjectConfig

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SUMMARIZE_OPENAI_API_KEY", "sk-test")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_MODE", "on")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_BOOT_REINDEX", "false")
        config = ProjectConfig.from_env()
        assert config.summarize.has_provider(), "fixture must enable the summarize tool"

        text = make_server().instructions or ""
        for snippet in _domain_snippets(
            GuidanceConfig(
                read_only=False,
                conventions_file=config.content.conventions_file,
                summarize_note_limit=config.summarize.max_notes,
                okf_mode="on",
                boot_reindex=config.boot_reindex,
            )
        ):
            assert snippet.text in text, (
                f"the {snippet.role.value} snippet never reached the composed "
                f"text; a name in requires_tools={snippet.requires_tools} is "
                "most likely "
                "not a registered tool any more"
            )

    @pytest.mark.usefixtures("_mcp_env")
    def test_custom_server_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SERVER_NAME", "my-vault")
        server = make_server()
        assert server.name == "my-vault"

    @pytest.mark.usefixtures("_mcp_env")
    def test_custom_instructions_override(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_INSTRUCTIONS",
            "Personal notes vault. Read-only.",
        )
        server = make_server()
        assert server.instructions == "Personal notes vault. Read-only."


# ---------------------------------------------------------------------------
# Tool listing
# ---------------------------------------------------------------------------


class TestToolListing:
    """Verify correct tools are registered based on read_only setting."""

    @pytest.mark.usefixtures("_mcp_env_readonly")
    async def test_write_tools_absent_when_readonly(self) -> None:
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
            names = {t.name for t in tools}

        # Read-only tools present
        assert "search" in names
        assert "read" in names
        assert "list_documents" in names
        assert "list_folders" in names
        assert "list_tags" in names
        assert "stats" in names
        assert "embeddings_status" in names
        assert "reindex" in names
        assert "build_embeddings" in names
        assert "get_backlinks" in names
        assert "get_outlinks" in names
        assert "get_broken_links" in names
        assert "get_similar" in names
        assert "get_recent" in names
        # Write tools absent when read_only=true (default)
        assert "write" not in names
        assert "edit" not in names
        assert "append" not in names
        assert "delete" not in names
        assert "rename" not in names

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_write_tools_present_when_writable(self) -> None:
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
            names = {t.name for t in tools}

        # Write tools present when read_only=false
        assert "write" in names
        assert "edit" in names
        assert "append" in names
        assert "delete" in names
        assert "rename" in names


class TestDisableAppsUi:
    """Cover the MARKDOWN_VAULT_MCP_DISABLE_APPS_UI gate in make_server."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_apps_ui_tools_present_by_default(self) -> None:
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
            names = {t.name for t in tools}
        assert "browse_vault" in names
        assert "show_context" in names

    @pytest.mark.usefixtures("_mcp_env")
    async def test_apps_ui_tools_hidden_when_disabled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_DISABLE_APPS_UI", "true")
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
            names = {t.name for t in tools}
        assert "browse_vault" not in names
        assert "show_context" not in names
        # Non-apps-ui tools must remain available.
        assert "search" in names
        assert "read" in names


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


class TestConfigDrivenPrompts:
    """make_server(config=X) resolves prompt folders from X, not the environment.

    Regression guard for the server.py de-fork: config-dependent prompts are
    registered in DOMAIN-WIRING from the passed config's ``ContentConfig`` (via
    ``register_domain_prompts``), never a second environment read — so a
    programmatically-built config whose ``prompts_folder`` differs from the
    environment is honored (#901 review).
    """

    @pytest.mark.usefixtures("_mcp_env")
    async def test_user_prompt_resolved_from_provided_config_not_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from markdown_vault_mcp.config import ProjectConfig

        # env deliberately carries NO prompts folder ...
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_PROMPTS_FOLDER", raising=False)
        # ... while the provided config points at one holding a user prompt. If
        # register_domain_prompts read the env instead of this config, "greet"
        # would be absent.
        prompts_dir = tmp_path / "cfg_prompts"
        prompts_dir.mkdir()
        (prompts_dir / "greet.md").write_text("Hello from config", encoding="utf-8")
        config = ProjectConfig(
            source_dir=tmp_path,
            prompts_folder=str(prompts_dir),
        )

        server = make_server(config=config)
        async with Client(server) as client:
            names = {p.name for p in await client.list_prompts()}
        assert "greet" in names

    @pytest.mark.usefixtures("_mcp_env")
    def test_instructions_composed_from_provided_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A passed config shapes the composed guidance, not a stored string.

        ``_instructions_builder`` owns the ``INSTRUCTIONS`` / ``INSTRUCTIONS_EXTRA`` env
        contract inside ``finalize_instructions``, so ``ProjectConfig`` no
        longer carries an ``instructions`` field to override. What a passed
        config still decides is which domain snippets apply — here
        ``read_only``, which selects the mode line and drops the write
        guidance.
        """
        from markdown_vault_mcp.config import ProjectConfig

        monkeypatch.delenv("MARKDOWN_VAULT_MCP_INSTRUCTIONS", raising=False)
        config = ProjectConfig(source_dir=tmp_path, read_only=True)

        server = make_server(config=config)
        assert "READ-ONLY" in server.instructions
        assert "'move_folder(" not in server.instructions

    @pytest.mark.usefixtures("_mcp_env")
    async def test_server_name_resolved_from_provided_config_not_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from markdown_vault_mcp.config import ProjectConfig

        # env carries NO SERVER_NAME override ...
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_SERVER_NAME", raising=False)
        # ... while the provided config sets one. The live instance name honors
        # it (would be the env default "markdown-vault-mcp" if env drove it).
        config = ProjectConfig(source_dir=tmp_path, server_name="custom-vault")

        server = make_server(config=config)
        assert server.name == "custom-vault"
        # The template-owned config field is the single identity source for
        # FastMCP, composed instructions, and get_server_info.
        async with Client(server) as client:
            result = await client.call_tool("get_server_info", {})
        assert result.data["server_name"] == "custom-vault"


def _route_paths(server: FastMCP) -> set[str]:
    return {r.path for r in server._additional_http_routes}


@pytest.mark.usefixtures("_mcp_env")
@pytest.mark.parametrize("verify", ["elicit", "off", "trust-auth"])
async def test_okf_grants_inert_on_read_only_server(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, verify: str
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_WRITE", "true")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_VERIFY", verify)
    with caplog.at_level(logging.INFO, logger="markdown_vault_mcp._server_wiring"):
        server = make_server(transport="stdio")

    records = [
        r for r in caplog.records if r.getMessage().startswith("okf_grants_inert ")
    ]
    assert len(records) == 1
    assert records[0].levelno == logging.INFO
    assert records[0].getMessage() == (
        "okf_grants_inert reason=read_only okf_write=True "
        "okf_maintain_index=False okf_maintain_log=False"
    )
    if verify == "trust-auth":
        async with Client(server) as client:
            names = {tool.name for tool in await client.list_tools()}
        assert "okf_verify" not in names


@pytest.mark.usefixtures("_mcp_env")
@pytest.mark.parametrize(("read_only", "write"), [("true", "false"), ("false", "true")])
def test_okf_grants_inert_silent_otherwise(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    read_only: str,
    write: str,
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", read_only)
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_WRITE", write)
    with caplog.at_level(logging.INFO, logger="markdown_vault_mcp._server_wiring"):
        make_server(transport="stdio")
    assert not any(
        r.getMessage().startswith("okf_grants_inert ") for r in caplog.records
    )


class TestGitHubWebhookWiring:
    """Cover the GitHub webhook's route gate and its inert-deployment warning."""

    @pytest.mark.usefixtures("_mcp_env")
    def test_webhook_route_registered_when_secret_and_http(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET", "s3cret")
        server = make_server(transport="http")
        assert "/github-webhook" in _route_paths(server)

    @pytest.mark.usefixtures("_mcp_env")
    def test_webhook_route_absent_on_stdio(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A secret is set, but stdio has no HTTP server to receive POSTs.
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET", "s3cret")
        server = make_server(transport="stdio")
        assert "/github-webhook" not in _route_paths(server)

    @pytest.mark.usefixtures("_mcp_env")
    def test_stdio_secret_warns_that_the_credential_is_inert(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A credential that mounts no route on this transport is announced (#1263).

        Since #1263 the file watcher keeps running here rather than standing
        down for a webhook that cannot deliver, so change detection is intact —
        but the credential itself still does nothing, and saying so once at
        startup beats leaving the operator to infer it from an endpoint that
        never answers.
        """
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET", "s3cret")
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_GIT_REPO_URL", raising=False)
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_GIT_TOKEN", raising=False)

        with caplog.at_level(logging.WARNING, logger="markdown_vault_mcp._webhooks"):
            server = make_server(transport="stdio")

        assert "/github-webhook" not in _route_paths(server)
        assert "webhook_transport_inert" in caplog.text
        # The no-remote warning is about a mounted route whose deliveries have
        # nothing to pull; under stdio there is no route to deliver to, so only
        # the transport warning fires.
        assert "webhook_inert" not in caplog.text

    @pytest.mark.usefixtures("_mcp_env")
    def test_no_transport_warning_without_a_secret_on_stdio(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """stdio without credentials is the ordinary case, not a misconfiguration."""
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET", raising=False)

        with caplog.at_level(logging.WARNING, logger="markdown_vault_mcp._webhooks"):
            make_server(transport="stdio")

        assert "webhook_transport_inert" not in caplog.text

    @pytest.mark.usefixtures("_mcp_env")
    def test_webhook_route_absent_without_secret(self) -> None:
        server = make_server(transport="http")
        assert "/github-webhook" not in _route_paths(server)

    @pytest.mark.usefixtures("_mcp_env")
    def test_webhook_without_a_remote_warns_at_startup(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A secret with no managed remote is announced, not silently inert.

        The route still mounts and answers 200, but every delivery is a
        no-op — there is nothing to pull (#1128). An operator should learn
        that at startup rather than from per-delivery logs.
        """
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET", "s3cret")
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_GIT_REPO_URL", raising=False)
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_GIT_TOKEN", raising=False)

        with caplog.at_level(logging.WARNING, logger="markdown_vault_mcp._webhooks"):
            server = make_server(transport="http")

        assert "/github-webhook" in _route_paths(server)
        assert "webhook_inert" in caplog.text

    @pytest.mark.usefixtures("_mcp_env")
    def test_webhook_with_a_managed_remote_does_not_warn(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The inert warning is scoped to deployments with no remote."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET", "s3cret")
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GIT_REPO_URL",
            "https://github.com/example/vault.git",
        )

        with caplog.at_level(logging.WARNING, logger="markdown_vault_mcp._webhooks"):
            make_server(transport="http")

        assert "webhook_inert" not in caplog.text


#: A realistic GitLab signing token: `whsec_` plus the base64 key GitLab
#: generates. A placeholder string is refused at provider construction, which
#: is the point of the guard — so these tests carry a decodable one.
GITLAB_SIGNING_TOKEN = "whsec_paWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaWlpaU="


class TestGitLabWebhookWiring:
    """Cover the GitLab webhook's two credentials and their route gate (#1178)."""

    @pytest.mark.usefixtures("_mcp_env")
    @pytest.mark.parametrize(
        "var",
        ["GITLAB_WEBHOOK_SIGNING_TOKEN", "GITLAB_WEBHOOK_SECRET_TOKEN"],
    )
    def test_gitlab_route_registered_for_either_credential(
        self, monkeypatch: pytest.MonkeyPatch, var: str
    ) -> None:
        """Either GitLab credential is enough to mount the route (#1178)."""
        value = GITLAB_SIGNING_TOKEN if var.endswith("SIGNING_TOKEN") else "s3cret"
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{var}", value)
        server = make_server(transport="http")
        assert "/gitlab-webhook" in _route_paths(server)
        assert "/github-webhook" not in _route_paths(server)

    @pytest.mark.usefixtures("_mcp_env")
    def test_gitlab_route_absent_on_stdio(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN", "s3cret")
        server = make_server(transport="stdio")
        assert "/gitlab-webhook" not in _route_paths(server)

    @pytest.mark.usefixtures("_mcp_env")
    def test_gitlab_route_absent_without_credentials(self) -> None:
        server = make_server(transport="http")
        assert "/gitlab-webhook" not in _route_paths(server)

    @pytest.mark.usefixtures("_mcp_env")
    def test_both_hosts_mount_side_by_side(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A vault mirrored to both hosts gets both routes, not one."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET", "gh")
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN", GITLAB_SIGNING_TOKEN
        )
        paths = _route_paths(make_server(transport="http"))
        assert {"/github-webhook", "/gitlab-webhook"} <= paths

    @pytest.mark.usefixtures("_mcp_env")
    def test_plain_secret_token_alone_warns_at_startup(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Choosing the weaker GitLab credential is announced, not silent."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SECRET_TOKEN", "plain")
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GIT_REPO_URL",
            "https://gitlab.com/example/vault.git",
        )

        with caplog.at_level(logging.WARNING, logger="markdown_vault_mcp._webhooks"):
            make_server(transport="http")

        assert "gitlab_webhook_secret_token_only" in caplog.text

    @pytest.mark.usefixtures("_mcp_env")
    def test_signing_token_present_does_not_warn(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The warning is about the weak form being alone, not about being set."""
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN", GITLAB_SIGNING_TOKEN
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SECRET_TOKEN", "plain")
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GIT_REPO_URL",
            "https://gitlab.com/example/vault.git",
        )

        with caplog.at_level(logging.WARNING, logger="markdown_vault_mcp._webhooks"):
            make_server(transport="http")

        assert "gitlab_webhook_secret_token_only" not in caplog.text

    @pytest.mark.usefixtures("_mcp_env")
    def test_undecodable_signing_token_fails_startup(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A token that cannot be a key is an error now, not a 401 per delivery."""
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN", "whsec_not base64!!"
        )
        with pytest.raises(ConfigurationError, match="signing token"):
            make_server(transport="http")


class TestToolManifest:
    """Pin the exact set of tools register_tools() registers.

    Safety net for the tools package decomposition (#578): builds a
    bare FastMCP, calls register_tools, and asserts the full tool set — so a
    tool accidentally dropped or renamed during the refactor fails loudly.
    Uses register_tools directly (not make_server) to bypass the tag-based
    disable passes, so disabled-by-default tools like sync_now are still
    asserted.
    """

    async def test_register_tools_registers_exact_manifest(self) -> None:
        from fastmcp import FastMCP

        from markdown_vault_mcp.tools import register_tools

        mcp = FastMCP("manifest-test")
        register_tools(mcp)
        tools = await mcp.list_tools()
        names = sorted(t.name for t in tools)

        assert names == [
            "aggregate_documents",
            "append",
            "count_documents",
            "delete",
            "edit",
            "embeddings_status",
            "fetch",
            "find_citing_notes",
            "get_backlinks",
            "get_broken_links",
            "get_connection_path",
            "get_context",
            "get_conventions",
            "get_diff",
            "get_history",
            "get_index_status",
            "get_most_linked",
            "get_orphan_notes",
            "get_outlinks",
            "get_recent",
            "get_similar",
            "get_toc",
            "inspect_citations",
            "list_documents",
            "list_folders",
            "list_tags",
            "move_folder",
            "okf_convert_links",
            "okf_generate_index",
            "okf_navigation",
            "okf_seed_log",
            "okf_validate",
            "okf_verify",
            "query_documents",
            "read",
            "rename",
            "replace_text",
            "search",
            "search_paths",
            "stats",
            "sync_now",
            "write",
        ]


class TestToolAnnotations:
    """Verify ToolAnnotations are set correctly per tool."""

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_annotations(self) -> None:
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
            by_name = {t.name: t for t in tools}

        # Read-only tools
        for name in (
            "search",
            "read",
            "inspect_citations",
            "find_citing_notes",
            "list_documents",
            "list_folders",
            "list_tags",
            "stats",
            "embeddings_status",
            "get_backlinks",
            "get_outlinks",
            "get_broken_links",
            "get_similar",
            "get_recent",
            "get_toc",
            "okf_navigation",
        ):
            ann = by_name[name].annotations
            assert ann is not None, f"{name} missing annotations"
            assert ann.read_only_hint is True, f"{name} read_only_hint"
            assert ann.destructive_hint is False, f"{name} destructive_hint"

        # Index management tools — not readOnly
        for name in ("reindex", "build_embeddings"):
            ann = by_name[name].annotations
            assert ann is not None
            assert ann.read_only_hint is False, f"{name} read_only_hint"

        # Write tools — not readOnly
        for name in ("write", "edit", "append", "rename", "okf_seed_log"):
            ann = by_name[name].annotations
            assert ann is not None
            assert ann.read_only_hint is False, f"{name} read_only_hint"
            assert ann.destructive_hint is False, f"{name} destructive_hint"

        # Delete and move_folder are destructive (move_folder removes the
        # source directory tree and can leave a partial state on OS failure)
        for name in (
            "delete",
            "move_folder",
            "okf_convert_links",
            "okf_generate_index",
        ):
            ann = by_name[name].annotations
            assert ann is not None
            assert ann.read_only_hint is False, f"{name} read_only_hint"
            assert ann.destructive_hint is True, f"{name} destructive_hint"

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_every_registered_tool_has_title(self) -> None:
        """Every registered tool exposes a non-empty annotations.title (#751).

        Title-aware clients (notably VS Code's MCP client, which honours only
        ``title`` and ``read_only_hint`` among annotations) render the title as
        the tool's label; without it they fall back to the raw machine name.

        Enumerates the *full* tool registry via ``_list_tools()``, not the
        client-facing ``list_tools()``: the latter filters out app-only tools
        (``visibility=["app"]``), which would let a titleless app tool slip
        past this guard. Builds the surface via the ``register_*`` functions
        directly — bypassing ``make_server``'s tag-based disable passes — so
        disabled-by-default tools (``sync_now``, the HTTP-only transfer tools)
        are asserted too. ``get_server_info`` is not in this set: it is added
        only by ``make_server`` via ``_server_info``'s
        ``register_server_info_tool``, not the ``register_*`` functions; its
        title (``"Server Info"`` by default) is asserted
        separately by ``test_get_server_info_has_title``.
        """
        from dataclasses import replace

        from fastmcp import FastMCP

        from markdown_vault_mcp._server_apps import register_apps
        from markdown_vault_mcp._transfer_links import register_transfer_routes
        from markdown_vault_mcp._transfer_sink import VaultTransferSink
        from markdown_vault_mcp.config import ProjectConfig
        from markdown_vault_mcp.tools import register_tools

        mcp = FastMCP("title-test")
        register_tools(mcp)
        register_apps(mcp)
        # The HTTP-only transfer tools are registered by ``_transfer_links``'s
        # register_transfer_routes (which sets their titles/hints/icons); wire
        # them here so the sweep asserts them too. base_url is required to mint,
        # so inject one rather than depend on the fixture env.
        config = ProjectConfig.from_env()
        config = replace(
            config,
            server=replace(
                config.server,
                base_url="https://example.test",
                kv_store_url="memory://",
            ),
        )
        sink = VaultTransferSink(config)
        register_transfer_routes(
            mcp, config.server, config.transfer, sink=sink, validate=sink.validate
        )
        # summarize + the generic jobs poller register from make_server's
        # DOMAIN-WIRING block (they need the config-built Jobs mechanics,
        # #1033), not register_tools; wire them here the same way so the
        # full-registry sweep keeps asserting their metadata.
        from markdown_vault_mcp._job_tools import register_job_tools
        from markdown_vault_mcp._jobs import build_jobs
        from markdown_vault_mcp._tools import index as index_tools
        from markdown_vault_mcp._tools import summarize as summarize_tools

        jobs = build_jobs(config.server, config.jobs)
        summarize_tools.register(mcp, jobs)
        index_tools.register_index_jobs(mcp, jobs)
        register_job_tools(mcp, jobs)

        tools = await mcp._list_tools()
        missing = sorted(
            t.name for t in tools if t.annotations is None or not t.annotations.title
        )
        assert not missing, f"tools missing annotations.title: {missing}"

        # Titles are bulk-authored, so guard against a copy-paste collision
        # (two tools sharing one label is as useless to the user as none).
        titles = [t.annotations.title for t in tools if t.annotations]
        dupes = sorted({t for t in titles if titles.count(t) > 1})
        assert not dupes, f"duplicate tool titles: {dupes}"

    @pytest.mark.usefixtures("_mcp_env")
    async def test_get_server_info_has_title(self) -> None:
        """get_server_info's title comes from ``_server_info``'s
        register_server_info_tool (its title param, default "Server Info"). It is registered by make_server, not
        the register_* functions, so it sits outside the registry sweep above
        and gets its own integration assertion (#754).
        """
        server = make_server()
        tool = await server.get_tool("get_server_info")
        assert tool.annotations is not None
        assert tool.annotations.title == "Server Info"


# ---------------------------------------------------------------------------
# Read-only tools
# ---------------------------------------------------------------------------


class TestSearchTool:
    """Test the search MCP tool."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_keyword_search(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "search", {"query": "simple document", "limit": 5}
            )
        data = _parse_tool_data(result)
        assert isinstance(data, list)
        assert len(data) > 0
        paths = {r["path"] for r in data}
        assert "simple.md" in paths

    @pytest.mark.usefixtures("_mcp_env")
    async def test_search_with_folder_filter(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "search",
                {"query": "subfolder nested", "folder": "subfolder"},
            )
        data = _parse_tool_data(result)
        assert isinstance(data, list)
        assert len(data) > 0, (
            "expected at least one result for 'subfolder nested' in subfolder"
        )
        for r in data:
            assert r["path"].startswith("subfolder/")


class TestReadTool:
    """Test the read MCP tool."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_read_existing(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("read", {"path": "simple.md"})
        data = result.data
        assert isinstance(data, dict)
        assert data["path"] == "simple.md"
        assert "Simple Document" in data["content"]

    @pytest.mark.usefixtures("_mcp_env")
    async def test_read_nonexistent(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp("read", {"path": "nonexistent.md"})
        assert result.is_error is True

    @pytest.mark.usefixtures("_mcp_env")
    async def test_read_with_frontmatter(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("read", {"path": "full_frontmatter.md"})
        data = result.data
        assert data["title"] == "Full Frontmatter Note"
        assert data["frontmatter"]["cluster"] == "fiction"

    @pytest.mark.usefixtures("_mcp_env")
    async def test_read_template_file(self, vault_path: Path) -> None:
        template_path = vault_path / "_templates" / "meeting.md"
        template_path.parent.mkdir(parents=True, exist_ok=True)
        template_path.write_text("# Meeting Template\n\n- Date:\n- Attendees:\n")

        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("read", {"path": "_templates/meeting.md"})
        data = result.data
        assert data["path"] == "_templates/meeting.md"
        assert "Meeting Template" in data["content"]


class TestListDocumentsTool:
    """Test the list_documents MCP tool."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_list_all(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("list_documents", {})
        data = _parse_tool_data(result)
        assert isinstance(data, list)
        assert len(data) > 0
        paths = {d["path"] for d in data}
        assert "simple.md" in paths

    @pytest.mark.usefixtures("_mcp_env")
    async def test_list_by_folder(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("list_documents", {"folder": "subfolder"})
        data = _parse_tool_data(result)
        assert isinstance(data, list)
        assert len(data) > 0
        for doc in data:
            assert doc["folder"] == "subfolder" or doc["folder"].startswith(
                "subfolder/"
            )

    @pytest.mark.usefixtures("_mcp_env")
    async def test_the_templates_folder_is_not_listed(self, vault_path: Path) -> None:
        template_path = vault_path / "_templates" / "daily.md"
        template_path.parent.mkdir(parents=True, exist_ok=True)
        template_path.write_text("# Daily Template\n\n## Highlights\n\n- \n")

        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("list_documents", {"folder": "_templates"})
        # Templates are vault metadata, never listed content (#1442).
        assert _parse_tool_data(result) == []


class TestListFoldersTool:
    """Test the list_folders MCP tool."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_list_folders(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("list_folders", {})
        folders = result.data
        assert isinstance(folders, list)
        assert "subfolder" in folders


class TestListTagsTool:
    """Test the list_tags MCP tool."""

    @pytest.mark.usefixtures("_mcp_env_with_fields")
    async def test_list_tags(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("list_tags", {"field": "cluster"})
        tags = result.data
        assert isinstance(tags, list)
        assert "fiction" in tags


class TestStatsTool:
    """Test the stats MCP tool."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_stats(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("stats", {})
        data = result.data
        assert isinstance(data, dict)
        assert data["document_count"] > 0
        assert data["chunk_count"] > 0
        assert "semantic_search_available" in data


class TestEmbeddingsStatusTool:
    """Test the embeddings_status MCP tool."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_embeddings_status_no_provider(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("embeddings_status", {})
        data = result.data
        assert isinstance(data, dict)
        assert data["provider"] is None


class TestReindexTool:
    """Test the reindex MCP tool."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_reindex_fast_run_returns_inline_counts(self) -> None:
        """A fast reindex completes inline with its real counts (#1033)."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("reindex", {})
        data = result.data
        assert data["status"] == "completed"
        for key in ("added", "modified", "deleted", "unchanged", "skipped"):
            assert isinstance(data[key], int)
        assert "job_id" not in data

    @pytest.mark.usefixtures("_mcp_env")
    async def test_reindex_slow_run_promotes_to_job(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A reindex outliving the soft deadline promotes to a pollable job."""
        import asyncio
        import threading
        from concurrent.futures import Future

        from markdown_vault_mcp.facets.index import IndexFacet
        from markdown_vault_mcp.types import ReindexResult

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_JOBS_SOFT_DEADLINE_S", "0.15")

        def slow_reindex_async(_self: IndexFacet) -> Future[ReindexResult]:
            fut: Future[ReindexResult] = Future()
            threading.Timer(
                0.5,
                lambda: fut.set_result(
                    ReindexResult(added=1, modified=0, deleted=0, unchanged=0)
                ),
            ).start()
            return fut

        monkeypatch.setattr(IndexFacet, "reindex_async", slow_reindex_async)
        server = make_server()
        # Legacy mode cannot negotiate FastMCP 4's native task extension, so
        # this call exercises the jobs fallback.
        async with Client(server, mode="legacy") as client:
            res = await client.call_tool("reindex", {})
            assert res.data["status"] == "working"
            assert res.data["poll_with"] == "get_job_result"
            job_id = res.data["job_id"]
            out: dict[str, Any] = {}
            for _ in range(40):
                out = (
                    await client.call_tool("get_job_result", {"job_id": job_id})
                ).data
                if out["status"] != "working":
                    break
                await asyncio.sleep(0.1)
        assert out["status"] == "completed"
        assert out["result"]["added"] == 1


class TestBuildEmbeddingsTool:
    """Test the build_embeddings MCP tool."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_build_embeddings_fast_run_returns_inline_count(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A fast build completes inline with its chunks_embedded count."""
        from concurrent.futures import Future

        from markdown_vault_mcp.facets.index import IndexFacet

        def fast_build_async(_self: IndexFacet, *, force: bool = False) -> Future[int]:  # noqa: ARG001 — signature must match the patched method
            fut: Future[int] = Future()
            fut.set_result(7)
            return fut

        monkeypatch.setattr(IndexFacet, "build_embeddings_async", fast_build_async)
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("build_embeddings", {})
        assert result.data == {"status": "completed", "chunks_embedded": 7}

    @pytest.mark.usefixtures("_mcp_env")
    async def test_build_embeddings_without_provider_fails_inline(self) -> None:
        """With no provider, the failure surfaces immediately (#1033).

        Previously the tool answered {'status': 'queued'} and the
        EmbeddingsNotConfiguredError landed only in get_index_status's
        last_build_embeddings_error field.
        """
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(ToolError, match=r"[Ee]mbedding"):
                await client.call_tool("build_embeddings", {})


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------


class TestErrorHandling:
    """Test structured error responses for invalid operations."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_semantic_search_without_embeddings_returns_error(self) -> None:
        """search with mode='semantic' when no embeddings configured returns error."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "search", {"query": "test", "mode": "semantic"}
            )
        assert result.is_error is True


# ---------------------------------------------------------------------------
# Write tools
# ---------------------------------------------------------------------------


class TestWriteTool:
    """Test the write MCP tool."""

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_write_creates_document(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "write", {"path": "new_note.md", "content": "# New\n\nBody.\n"}
            )
        data = result.data
        assert isinstance(data, dict)
        assert data["path"] == "new_note.md"
        assert data["created"] is True

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_write_overwrites_existing_with_opt_out(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_WRITE_PROTECT_EXISTING", "false")
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "write", {"path": "simple.md", "content": "# Replaced\n"}
            )
        data = result.data
        assert data["created"] is False

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_default_refuses_blind_overwrite(self, vault_path: Path) -> None:
        original = (vault_path / "simple.md").read_bytes()
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(ToolError, match="if_match"):
                await client.call_tool(
                    "write", {"path": "simple.md", "content": "# Replaced\n"}
                )
        assert (vault_path / "simple.md").read_bytes() == original

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_default_allows_read_then_replace(self, vault_path: Path) -> None:
        server = make_server()
        async with Client(server) as client:
            read_result = await client.call_tool("read", {"path": "simple.md"})
            result = await client.call_tool(
                "write",
                {
                    "path": "simple.md",
                    "content": "# Replaced\n",
                    "if_match": read_result.data["etag"],
                },
            )
        assert result.data["created"] is False
        assert (vault_path / "simple.md").read_text() == "# Replaced\n"

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_write_with_frontmatter(self) -> None:
        """write tool with frontmatter parameter creates document and returns created=True."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "write",
                {
                    "path": "fm_note.md",
                    "content": "# Frontmatter Note\n\nBody.\n",
                    "frontmatter": {"title": "Frontmatter Note", "tags": ["x", "y"]},
                },
            )
        data = result.data
        assert isinstance(data, dict)
        assert data["created"] is True
        assert data["path"] == "fm_note.md"


class TestAppendTool:
    """Test the append MCP tool (#980)."""

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_append_extends_document(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "append", {"path": "simple.md", "content": "Appended tail.\n"}
            )
        data = result.data
        assert data["path"] == "simple.md"
        assert data["created"] is False

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_append_nonexistent_returns_error(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "append", {"path": "nonexistent.md", "content": "x\n"}
            )
        assert result.is_error is True

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_append_create_if_missing(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "append",
                {
                    "path": "appended_new.md",
                    "content": "# Fresh\n",
                    "create_if_missing": True,
                },
            )
        data = result.data
        assert data["created"] is True


class TestEditTool:
    """Test the edit MCP tool."""

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_edit_patches_document(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "edit",
                {
                    "path": "simple.md",
                    "old_text": "Simple Document",
                    "new_text": "Updated Document",
                },
            )
        data = result.data
        assert data["path"] == "simple.md"
        assert data["replacements"] == 1

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_edit_nonexistent_returns_error(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "edit",
                {"path": "nonexistent.md", "old_text": "a", "new_text": "b"},
            )
        assert result.is_error is True

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_edit_conflict_returns_error(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "edit",
                {"path": "simple.md", "old_text": "missing text", "new_text": "b"},
            )
        assert result.is_error is True

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_edit_line_range(self) -> None:
        """MCP edit tool accepts line_start/line_end."""
        server = make_server()
        async with Client(server) as client:
            await client.call_tool(
                "write",
                {"path": "lines.md", "content": "line1\nline2\nline3\n"},
            )
            result = await client.call_tool(
                "edit",
                {
                    "path": "lines.md",
                    "new_text": "replaced\n",
                    "line_start": 2,
                    "line_end": 2,
                },
            )
        data = result.data
        assert data["path"] == "lines.md"
        assert data["replacements"] == 1

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_edit_normalized_match(self) -> None:
        """MCP edit response includes match_type."""
        server = make_server()
        async with Client(server) as client:
            await client.call_tool(
                "write",
                {"path": "norm.md", "content": "hello \u2014 world\n"},
            )
            result = await client.call_tool(
                "edit",
                {
                    "path": "norm.md",
                    "old_text": "hello - world",
                    "new_text": "goodbye",
                },
            )
        data = result.data
        assert data["match_type"] == "normalized"

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_edit_diagnostic_error(self) -> None:
        """MCP edit error includes diagnostic info."""
        server = make_server()
        async with Client(server) as client:
            await client.call_tool(
                "write",
                {"path": "diag.md", "content": "the quick brown fox\n"},
            )
            result = await client.call_tool_mcp(
                "edit",
                {
                    "path": "diag.md",
                    "old_text": "the quick brown fax",
                    "new_text": "x",
                },
            )
        assert result.is_error is True
        error_text = cast("mcp_types.TextContent", result.content[0]).text
        assert "closest_match_line" in error_text


class TestDeleteTool:
    """Test the delete MCP tool."""

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_delete_removes_document(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("delete", {"path": "simple.md"})
        data = result.data
        assert data["path"] == "simple.md"

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_delete_nonexistent_returns_error(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp("delete", {"path": "nonexistent.md"})
        assert result.is_error is True


class TestRenameTool:
    """Test the rename MCP tool."""

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_rename_moves_document(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "rename", {"old_path": "simple.md", "new_path": "renamed.md"}
            )
        data = result.data
        assert data["old_path"] == "simple.md"
        assert data["new_path"] == "renamed.md"

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_rename_nonexistent_returns_error(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "rename",
                {"old_path": "nonexistent.md", "new_path": "target.md"},
            )
        assert result.is_error is True

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_rename_target_exists_returns_error(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "rename",
                {"old_path": "simple.md", "new_path": "no_frontmatter.md"},
            )
        assert result.is_error is True

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_rename_to_same_path_returns_error(self) -> None:
        """rename to same old_path and new_path should return an error."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "rename",
                {"old_path": "simple.md", "new_path": "simple.md"},
            )
        assert result.is_error is True


# ---------------------------------------------------------------------------
# move_folder tool
# ---------------------------------------------------------------------------


class TestMoveFolderTool:
    """Test the move_folder MCP tool."""

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_move_folder_tool_moves_and_reports(self, vault_path: Path) -> None:
        """move_folder tool moves files and returns the expected result dict."""
        # Seed two notes inside a 'drafts' subfolder.
        (vault_path / "drafts").mkdir(exist_ok=True)
        (vault_path / "drafts" / "a.md").write_text(
            "# A\n\nSee [b](./b.md).\n", encoding="utf-8"
        )
        (vault_path / "drafts" / "b.md").write_text(
            "# B\n\nContent.\n", encoding="utf-8"
        )
        # External backlink from the vault root so updated_links is exercised.
        (vault_path / "index.md").write_text(
            "# Index\n\nSee [A](drafts/a.md).\n", encoding="utf-8"
        )

        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "move_folder", {"old_dir": "drafts", "new_dir": "archive"}
            )

        data = result.data
        assert data["old_dir"] == "drafts"
        assert data["new_dir"] == "archive"
        assert data["files_moved"] >= 2
        assert "updated_links" in data
        assert "failed_links" in data
        # Files landed at new location.
        assert (vault_path / "archive" / "a.md").is_file()
        assert (vault_path / "archive" / "b.md").is_file()
        # Old folder is gone.
        assert not (vault_path / "drafts").exists()

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_move_folder_tool_file_error_says_reindex(
        self, vault_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A file error mid-move names the repair: reindex, then tell the user."""
        (vault_path / "drafts").mkdir(exist_ok=True)
        (vault_path / "drafts" / "a.md").write_text("# A\n", encoding="utf-8")

        def _refuse(*_args: object, **_kwargs: object) -> None:
            raise PermissionError("denied")

        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            monkeypatch.setattr(
                "markdown_vault_mcp.managers.document.shutil.move", _refuse
            )
            result = await client.call_tool_mcp(
                "move_folder", {"old_dir": "drafts", "new_dir": "archive"}
            )
        assert result.is_error is True
        text = result.content[0].text
        assert "call reindex" in text
        assert "request was fine" in text

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_move_folder_tool_pre_move_timeout_is_not_a_partial_move(
        self, vault_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A TimeoutError before anything moves never claims files moved."""
        from markdown_vault_mcp.managers.document import DocumentManager

        (vault_path / "drafts").mkdir(exist_ok=True)
        (vault_path / "drafts" / "a.md").write_text("# A\n", encoding="utf-8")

        def _timeout(_self: object) -> None:
            raise TimeoutError("Index refresh timed out")

        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            monkeypatch.setattr(DocumentManager, "ensure_index_current", _timeout)
            result = await client.call_tool_mcp(
                "move_folder", {"old_dir": "drafts", "new_dir": "archive"}
            )
        assert result.is_error is True
        assert "reindex" not in result.content[0].text
        assert (vault_path / "drafts" / "a.md").is_file()

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_move_folder_tool_missing_source_returns_error(self) -> None:
        """move_folder tool returns an error when old_dir does not exist."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "move_folder", {"old_dir": "nonexistent", "new_dir": "archive"}
            )
        assert result.is_error is True

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_move_folder_tool_nested_target_returns_error(
        self, vault_path: Path
    ) -> None:
        """move_folder tool returns an error when new_dir is nested under old_dir."""
        (vault_path / "drafts").mkdir(exist_ok=True)
        (vault_path / "drafts" / "a.md").write_text("# A\n", encoding="utf-8")

        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "move_folder",
                {"old_dir": "drafts", "new_dir": "drafts/sub"},
            )
        assert result.is_error is True


# ---------------------------------------------------------------------------
# Exclude patterns
# ---------------------------------------------------------------------------


class TestMCPExcludePatterns:
    """Test that MARKDOWN_VAULT_MCP_INDEX_EXCLUDE is respected by the MCP server."""

    async def test_exclude_patterns_hides_subfolder_docs(
        self,
        vault_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """list_documents does not return docs matching INDEX_EXCLUDE."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_EXCLUDE", "subfolder/**")
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_READ_ONLY", raising=False)

        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("list_documents", {})

        data = _parse_tool_data(result)
        assert isinstance(data, list)
        paths = [d["path"] for d in data]

        # Root-level docs should be present.
        assert "simple.md" in paths
        # Subfolder docs should be excluded.
        assert not any(p.startswith("subfolder/") for p in paths)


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
# MCP attachment tool tests
# ---------------------------------------------------------------------------


@pytest.fixture
def _mcp_env_writable_with_attachments(
    _clear_env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Writable vault with a PDF and PNG attachment pre-created."""
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("# Note\n\nSome content.\n", encoding="utf-8")
    (vault / "assets").mkdir()
    (vault / "assets" / "report.pdf").write_bytes(b"%PDF-1.4 fake content")
    (vault / "assets" / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)

    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")

    return vault


class TestMCPReadAttachment:
    """MCP read() tool dispatches to attachment path for non-.md files."""

    async def test_read_attachment_returns_base64_content(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        import base64

        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("read", {"path": "assets/report.pdf"})
        data = result.data
        assert data["path"] == "assets/report.pdf"
        assert data["mime_type"] == "application/pdf"
        assert "size_bytes" in data
        assert "content_base64" in data
        decoded = base64.b64decode(data["content_base64"])
        assert decoded == b"%PDF-1.4 fake content"

    async def test_read_attachment_returns_mime_type(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("read", {"path": "assets/image.png"})
        assert result.data["mime_type"] == "image/png"

    async def test_read_attachment_missing_raises(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(ToolError):
                await client.call_tool("read", {"path": "assets/missing.pdf"})


class TestMCPWriteAttachment:
    """MCP write() tool dispatches to attachment path for non-.md files."""

    async def test_default_protects_existing_attachment(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        import base64

        path = _mcp_env_writable_with_attachments / "assets/report.pdf"
        original = path.read_bytes()
        replacement = b"replacement pdf content"
        args = {
            "path": "assets/report.pdf",
            "content_base64": base64.b64encode(replacement).decode("ascii"),
        }
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(ToolError, match="if_match"):
                await client.call_tool("write", args)
            assert path.read_bytes() == original
            read_result = await client.call_tool("read", {"path": "assets/report.pdf"})
            with pytest.raises(ToolError, match="changed since etag"):
                await client.call_tool("write", {**args, "if_match": "stale"})
            assert path.read_bytes() == original
            result = await client.call_tool(
                "write", {**args, "if_match": read_result.data["etag"]}
            )
        assert result.data["created"] is False
        assert path.read_bytes() == replacement

    async def test_write_attachment_creates_file(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        import base64

        raw = b"new pdf binary content"
        b64 = base64.b64encode(raw).decode("ascii")
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "write",
                {"path": "assets/new.pdf", "content_base64": b64},
            )
        data = result.data
        assert data["path"] == "assets/new.pdf"
        assert data["created"] is True
        assert (
            _mcp_env_writable_with_attachments / "assets" / "new.pdf"
        ).read_bytes() == raw

    async def test_write_attachment_missing_base64_raises(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(ToolError):
                await client.call_tool("write", {"path": "assets/new.pdf"})

    async def test_write_attachment_invalid_base64_raises(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(ToolError):
                await client.call_tool(
                    "write",
                    {"path": "assets/new.pdf", "content_base64": "!!!invalid!!!"},
                )


class TestMCPRenameAttachment:
    """MCP rename() on an attachment says when update_links does not apply."""

    async def test_rename_attachment_with_update_links_carries_hint(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "rename",
                {
                    "old_path": "assets/image.png",
                    "new_path": "assets/photo.png",
                    "update_links": True,
                },
            )
        data = result.data
        assert data["new_path"] == "assets/photo.png"
        assert data["updated_links"] == 0
        assert "update_links" in data["hint"]

    async def test_rename_attachment_without_update_links_omits_hint(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "rename",
                {"old_path": "assets/image.png", "new_path": "assets/photo.png"},
            )
        assert "hint" not in result.data

    async def test_rename_note_omits_hint(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "rename",
                {"old_path": "note.md", "new_path": "moved.md", "update_links": True},
            )
        assert "hint" not in result.data


class TestAttachmentSizeCap:
    """Cap enforcement lives in the read/write MCP tools, not the vault library."""

    async def test_read_rejects_oversized_attachment(
        self, _mcp_env_writable_with_attachments: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """read tool raises when attachment exceeds MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB."""
        # Write a 2 KB attachment then set cap to 0.001 MB (~1 KB)
        (_mcp_env_writable_with_attachments / "assets" / "large.pdf").write_bytes(
            b"x" * 2048
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB", "0.001")
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(ToolError, match="byte limit"):
                await client.call_tool("read", {"path": "assets/large.pdf"})

    async def test_read_allows_attachment_when_cap_zero(
        self, _mcp_env_writable_with_attachments: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """read tool succeeds when cap is 0 (unlimited)."""
        (_mcp_env_writable_with_attachments / "assets" / "large.pdf").write_bytes(
            b"x" * 2048
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB", "0")
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("read", {"path": "assets/large.pdf"})
        assert result.data["size_bytes"] == 2048

    async def test_write_rejects_oversized_attachment(
        self, _mcp_env_writable_with_attachments: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """write tool raises when content_base64 decodes to more than cap allows."""
        import base64

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB", "0.001")
        big_b64 = base64.b64encode(b"x" * 2048).decode("ascii")
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(ToolError, match="byte limit"):
                await client.call_tool(
                    "write",
                    {"path": "assets/big.pdf", "content_base64": big_b64},
                )

    async def test_write_allows_attachment_when_cap_zero(
        self, _mcp_env_writable_with_attachments: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """write tool succeeds when cap is 0 (unlimited)."""
        import base64

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB", "0")
        big_b64 = base64.b64encode(b"x" * 2048).decode("ascii")
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "write",
                {"path": "assets/big.pdf", "content_base64": big_b64},
            )
        assert result.data["path"] == "assets/big.pdf"

    async def test_read_rejects_oversized_without_loading_bytes(
        self, _mcp_env_writable_with_attachments: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The read tool rejects via stat(); it never loads the oversized bytes."""
        from markdown_vault_mcp.managers.document import DocumentManager

        (_mcp_env_writable_with_attachments / "assets" / "large.pdf").write_bytes(
            b"x" * 2048
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB", "0.001")
        seen: list[str] = []
        real = DocumentManager.read_attachment

        def spy(self: DocumentManager, path: str) -> object:
            seen.append(path)
            return real(self, path)

        monkeypatch.setattr(DocumentManager, "read_attachment", spy)
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(ToolError, match="byte limit"):
                await client.call_tool("read", {"path": "assets/large.pdf"})
        assert seen == []

    async def test_write_cap_boundary_exact_size_allowed(
        self, _mcp_env_writable_with_attachments: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A payload exactly at the cap is allowed; one byte over is rejected."""
        import base64

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB", "0.001")
        limit = int(0.001 * 1024 * 1024)
        server = make_server()
        async with Client(server) as client:
            ok = await client.call_tool(
                "write",
                {
                    "path": "assets/exact.pdf",
                    "content_base64": base64.b64encode(b"x" * limit).decode("ascii"),
                },
            )
            assert ok.data["path"] == "assets/exact.pdf"
            with pytest.raises(ToolError, match="byte limit"):
                await client.call_tool(
                    "write",
                    {
                        "path": "assets/over.pdf",
                        "content_base64": base64.b64encode(b"x" * (limit + 1)).decode(
                            "ascii"
                        ),
                    },
                )


class TestFetchTool:
    """Tests for the fetch MCP tool — its use of ``_fetch.fetch_url``.

    ``fetch_url`` is treated as a black-box library: tests stub the tool's
    own imported binding at its public interface (returning a real
    ``FetchResult`` or raising its documented errors) and assert what the
    tool passes in and how it handles what comes back — dispatch, size-cap
    selection and translation, error surfacing, and the write paths. The
    primitive's own behaviour (SSRF blocked-range matrix, DNS pinning,
    ``trust_env=False``, redirects, streaming caps) is ``_fetch``'s contract,
    covered in ``tests/test_fetch.py`` and not re-tested here (#1028) — except one zero-mock sentinel
    (:meth:`test_fetch_rejects_cgnat_ip`) proving the tool is wired to the
    hardened primitive.
    """

    _FETCH_URL_SEAM = "markdown_vault_mcp._tools.writer.fetch_url"

    # Mirrors writer._FETCH_UNCAPPED_BYTES — the sentinel the tool passes for
    # "uncapped" (markdown, or a configured cap that floors to 0 bytes).
    _UNCAPPED = 2**63 - 1

    @staticmethod
    def _fetch_url_returning(
        body: bytes,
        content_type: str | None,
        final_url: str = "https://example.com/note.md",
    ) -> AsyncMock:
        """Stub ``fetch_url`` returning a real ``FetchResult``.

        ``final_url`` is the URL the bytes came from — equal to the requested
        URL when nothing redirected, which is what every caller here wants
        (pvl-core 4.11.2 made the field mandatory, #1114).
        """
        from markdown_vault_mcp._fetch import FetchResult

        return AsyncMock(
            return_value=FetchResult(
                body=body, content_type=content_type, final_url=final_url
            )
        )

    @pytest.mark.parametrize("path", ["sub/new.md", "sub/new.png"])
    async def test_fetch_refuses_submodule_before_download(
        self,
        _mcp_env_writable_with_attachments: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        path: str,
    ) -> None:
        """A live gitlink refusal precedes fetching; a prefix neighbor still works."""
        source = make_superproject(tmp_path)
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(source))
        before = (source / "sub/note.md").read_bytes()
        mock_fetch = self._fetch_url_returning(
            b"# Fetched\n", "application/octet-stream"
        )
        caplog.set_level(logging.INFO, logger="fastmcp.middleware.requests")
        with patch(self._FETCH_URL_SEAM, mock_fetch):
            async with Client(make_server()) as client:
                with pytest.raises(
                    ToolError,
                    match="is inside the submodule or nested repository 'sub'",
                ) as caught:
                    await client.call_tool(
                        "fetch", {"url": "https://example.com/source", "path": path}
                    )
                assert "Pass a path outside 'sub/'" in str(caught.value)
                mock_fetch.assert_not_awaited()
                neighbor = path.replace("sub/", "subway/", 1)
                result = await client.call_tool(
                    "fetch", {"url": "https://example.com/source", "path": neighbor}
                )
        assert result.data["path"] == neighbor
        mock_fetch.assert_awaited_once()
        assert (source / neighbor).read_bytes().endswith(b"# Fetched\n")
        assert not (source / path).exists()
        assert (source / "sub/note.md").read_bytes() == before
        failed = [
            r for r in caplog.records if r.getMessage().startswith("tool_call_failed")
        ]
        assert failed and failed[-1].levelno == logging.INFO
        assert failed[-1].exc_info is None

    @pytest.mark.parametrize("path", ["../escape.md", "../escape.png", "new.exe"])
    async def test_fetch_validates_destination_before_download(
        self, _mcp_env_writable_with_attachments: Path, path: str
    ) -> None:
        """Native traversal and extension refusals do not consume a download."""
        mock_fetch = self._fetch_url_returning(b"body", "application/octet-stream")
        with patch(self._FETCH_URL_SEAM, mock_fetch):
            async with Client(make_server()) as client:
                with pytest.raises(ToolError):
                    await client.call_tool(
                        "fetch", {"url": "https://example.com/source", "path": path}
                    )
        mock_fetch.assert_not_awaited()

    async def test_fetch_preflight_fault_is_a_server_failure(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """An unexpected guard fault stays a server failure before any download."""
        from markdown_vault_mcp.managers.document import DocumentManager

        mock_fetch = self._fetch_url_returning(b"body", "text/markdown")
        with patch(self._FETCH_URL_SEAM, mock_fetch):
            async with Client(make_server()) as client:
                with (
                    patch.object(
                        DocumentManager,
                        "refuse_folder_in_submodule",
                        side_effect=OSError("guard failed"),
                    ),
                    pytest.raises(ToolError, match="request itself was fine"),
                ):
                    await client.call_tool(
                        "fetch",
                        {"url": "https://example.com/source", "path": "new.md"},
                    )
        mock_fetch.assert_not_awaited()

    async def test_fetch_markdown_note(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """fetch with .md path decodes UTF-8, writes a note, and passes the
        URL, the uncapped sentinel, and the timeout through to fetch_url."""
        body = b"# Fetched\n\nContent from remote.\n"
        mock_fetch = self._fetch_url_returning(body, "text/markdown; charset=utf-8")

        with patch(self._FETCH_URL_SEAM, mock_fetch):
            server = make_server()
            async with Client(server) as client:
                result = await client.call_tool(
                    "fetch",
                    {"url": "https://example.com/note.md", "path": "fetched.md"},
                )
        data = result.data
        assert data["path"] == "fetched.md"
        assert data["created"] is True
        assert data["content_length"] == len(body)
        assert "text/markdown" in data["content_type"]
        written = (_mcp_env_writable_with_attachments / "fetched.md").read_text(
            encoding="utf-8"
        )
        assert "# Fetched" in written
        # Usage wiring: URL verbatim; markdown fetches are uncapped.
        mock_fetch.assert_awaited_once()
        assert mock_fetch.await_args.args == ("https://example.com/note.md",)
        assert mock_fetch.await_args.kwargs["max_bytes"] == self._UNCAPPED
        assert mock_fetch.await_args.kwargs["timeout_s"] == 30.0

    async def test_fetch_markdown_note_strips_bom(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """A fetched markdown body with a leading UTF-8 BOM is normalized on write (#681).

        Asserts the on-disk bytes: the #673 read path already strips a BOM, so
        only inspecting disk proves the *ingress* write dropped it.
        """
        body = b"\xef\xbb\xbf# Fetched\n\nContent from remote.\n"
        mock_fetch = self._fetch_url_returning(body, "text/markdown; charset=utf-8")

        with patch(self._FETCH_URL_SEAM, mock_fetch):
            server = make_server()
            async with Client(server) as client:
                result = await client.call_tool(
                    "fetch",
                    {"url": "https://example.com/bom.md", "path": "fetched-bom.md"},
                )
        assert result.data["path"] == "fetched-bom.md"
        on_disk = (_mcp_env_writable_with_attachments / "fetched-bom.md").read_bytes()
        assert not on_disk.startswith(b"\xef\xbb\xbf"), "ingested BOM not stripped"
        assert on_disk.startswith(b"# Fetched")

    async def test_fetch_attachment(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """fetch with non-.md path writes a binary attachment and passes the
        configured attachment cap (default 1 MB) through to fetch_url."""
        raw = b"\x89PNG\r\n\x1a\nfake-image-data"
        mock_fetch = self._fetch_url_returning(raw, "image/png")

        with patch(self._FETCH_URL_SEAM, mock_fetch):
            server = make_server()
            async with Client(server) as client:
                result = await client.call_tool(
                    "fetch",
                    {
                        "url": "https://example.com/image.png",
                        "path": "assets/fetched.png",
                    },
                )
        data = result.data
        assert data["path"] == "assets/fetched.png"
        assert data["created"] is True
        assert data["content_length"] == len(raw)
        assert data["content_type"] == "image/png"
        written = (
            _mcp_env_writable_with_attachments / "assets" / "fetched.png"
        ).read_bytes()
        assert written == raw
        # Usage wiring: the default 1.0 MB attachment cap, in bytes.
        assert mock_fetch.await_args.kwargs["max_bytes"] == 1024 * 1024

    async def test_fetch_size_limit(
        self, _mcp_env_writable_with_attachments: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """fetch_url's documented size-cap refusal is restated as the vault's
        attachment byte limit."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB", "0.001")

        async def _over_cap(url: str, *, max_bytes: int, **_kwargs: object) -> None:
            # fetch_url's documented terminal message shape, with the cap the
            # tool actually passed — the suffix writer.py matches on.
            raise ValueError(
                f"Download from {url} exceeded the size cap of {max_bytes} bytes."
            )

        with patch(self._FETCH_URL_SEAM, _over_cap):
            server = make_server()
            async with Client(server) as client:
                with pytest.raises(ToolError, match="byte limit"):
                    await client.call_tool(
                        "fetch",
                        {
                            "url": "https://example.com/big.pdf",
                            "path": "assets/big.pdf",
                        },
                    )

    async def test_fetch_sub_byte_size_limit_means_uncapped(
        self, _mcp_env_writable_with_attachments: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A positive cap that floors to 0 bytes disables the limit (pre-#862
        behavior): the tool passes the uncapped sentinel instead of tripping
        fetch_url's positive-max_bytes validation."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB", "0.0000005")

        raw = b"x" * 2048
        mock_fetch = self._fetch_url_returning(raw, "application/octet-stream")
        with patch(self._FETCH_URL_SEAM, mock_fetch):
            server = make_server()
            async with Client(server) as client:
                result = await client.call_tool(
                    "fetch",
                    {"url": "https://example.com/tiny.pdf", "path": "assets/tiny.pdf"},
                )
        assert result.data["content_length"] == len(raw)
        assert mock_fetch.await_args.kwargs["max_bytes"] == self._UNCAPPED

    async def test_fetch_frontmatter_applied(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """frontmatter dict is applied when writing .md files."""
        body = b"# Report\n\nGenerated content.\n"
        mock_fetch = self._fetch_url_returning(body, "text/markdown")

        with patch(self._FETCH_URL_SEAM, mock_fetch):
            server = make_server()
            async with Client(server) as client:
                result = await client.call_tool(
                    "fetch",
                    {
                        "url": "https://example.com/report.md",
                        "path": "report.md",
                        "frontmatter": {
                            "title": "Report",
                            "source": "https://example.com/report.md",
                        },
                    },
                )
        assert result.data["created"] is True
        written = (_mcp_env_writable_with_attachments / "report.md").read_text(
            encoding="utf-8"
        )
        assert "title: Report" in written
        assert "source: https://example.com/report.md" in written

    async def test_fetch_reports_final_url_when_nothing_redirected(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """final_url echoes the requested URL when there was no redirect."""
        mock_fetch = self._fetch_url_returning(
            b"# Direct\n", "text/markdown", final_url="https://example.com/direct.md"
        )

        with patch(self._FETCH_URL_SEAM, mock_fetch):
            server = make_server()
            async with Client(server) as client:
                result = await client.call_tool(
                    "fetch",
                    {"url": "https://example.com/direct.md", "path": "direct.md"},
                )
        assert result.data["final_url"] == "https://example.com/direct.md"

    async def test_fetch_reports_final_url_after_a_redirect(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """A followed redirect is reported, not refused (#1116).

        Through v3.1.0 pvl-core refused every 3xx and the tool surfaced the
        refusal as an error. Since the 4.11.2 floor the hop is followed —
        each one re-running the SSRF chain — so the bytes can come from a
        host other than the one asked for, and ``final_url`` is how a caller
        enforcing a host policy finds out.
        """
        mock_fetch = self._fetch_url_returning(
            b"# Moved\n", "text/markdown", final_url="https://cdn.example.net/moved.md"
        )

        with patch(self._FETCH_URL_SEAM, mock_fetch):
            server = make_server()
            async with Client(server) as client:
                result = await client.call_tool(
                    "fetch",
                    {"url": "https://example.com/moved.md", "path": "moved.md"},
                )
        assert result.data["created"] is True
        assert result.data["final_url"] == "https://cdn.example.net/moved.md"
        assert (
            (_mcp_env_writable_with_attachments / "moved.md")
            .read_text(encoding="utf-8")
            .endswith("# Moved\n")
        )

    async def test_fetch_too_many_redirects(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """A redirect chain past httpx's max_redirects propagates (#1116).

        Unreachable before the 4.11.2 floor, when a redirect was refused
        outright with a ValueError the size-cap handler already caught. It
        now reaches the client as a ToolError, like the sibling
        HTTPStatusError and TimeoutException paths.
        """
        import httpx

        async def _too_many(url: str, **_kwargs: object) -> None:
            raise httpx.TooManyRedirects(
                "Exceeded maximum allowed redirects.",
                request=httpx.Request("GET", url),
            )

        with patch(self._FETCH_URL_SEAM, _too_many):
            server = make_server()
            async with Client(server) as client:
                with pytest.raises(ToolError, match="redirects"):
                    await client.call_tool(
                        "fetch",
                        {"url": "https://example.com/loop.md", "path": "loop.md"},
                    )

    async def test_fetch_http_error_status(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """fetch_url's documented redacted HTTPStatusError surfaces as a
        ToolError naming the status."""
        import httpx

        async def _http_error(url: str, **_kwargs: object) -> None:
            raise httpx.HTTPStatusError(
                f"HTTP 404 response from {url}",
                request=httpx.Request("GET", url),
                response=httpx.Response(404),
            )

        with patch(self._FETCH_URL_SEAM, _http_error):
            server = make_server()
            async with Client(server) as client:
                with pytest.raises(ToolError, match="HTTP 404"):
                    await client.call_tool(
                        "fetch",
                        {
                            "url": "https://example.com/missing.md",
                            "path": "missing.md",
                        },
                    )

    @pytest.mark.parametrize(
        ("status", "level", "phrase"),
        [
            (404, logging.INFO, "Check the URL"),
            (503, logging.WARNING, "Retry later"),
            (429, logging.WARNING, "retry later"),
        ],
    )
    async def test_fetch_remote_status_outcome_and_no_secret(
        self,
        _mcp_env_writable_with_attachments: Path,
        caplog: pytest.LogCaptureFixture,
        status: int,
        level: int,
        phrase: str,
    ) -> None:
        """The remote site's status picks the outcome; the raw URL is logged nowhere (#1608)."""
        import httpx

        secret = "https://user:hunter2@example.com/x.md?sig=SECRET"

        async def _http_error(url: str, **_kwargs: object) -> None:
            # fetch_url's own message is the redacted one.
            raise httpx.HTTPStatusError(
                f"HTTP {status} response from https://example.com/x.md",
                request=httpx.Request("GET", url),
                response=httpx.Response(status),
            )

        with patch(self._FETCH_URL_SEAM, _http_error):
            server = make_server()
            with caplog.at_level(logging.DEBUG):
                async with Client(server) as client:
                    result = await client.call_tool_mcp(
                        "fetch", {"url": secret, "path": "x.md"}
                    )
        text = result.content[0].text  # type: ignore[union-attr]
        assert result.is_error
        assert phrase in text
        # INFO and up, the default level: the middleware's DEBUG
        # tool_call_started line carries the arguments by design.
        logged = "\n".join(
            r.getMessage() for r in caplog.records if r.levelno >= logging.INFO
        )
        assert "hunter2" not in text + logged
        assert "SECRET" not in text + logged
        failed = [
            r for r in caplog.records if r.getMessage().startswith("tool_call_failed")
        ]
        assert failed and failed[-1].levelno == level

    def test_remote_rate_limit_passes_through_unchained(self) -> None:
        """A 429 goes to tool_boundary as raised, not chained to itself."""
        import httpx

        from markdown_vault_mcp._tools.writer import _remote_status_error

        exc = httpx.HTTPStatusError(
            "HTTP 429 response from https://example.com/x.md",
            request=httpx.Request("GET", "https://example.com/x.md"),
            response=httpx.Response(429),
        )
        assert _remote_status_error(exc) is None

    async def test_fetch_timeout(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """A fetch_url timeout (documented to propagate) surfaces as a
        ToolError."""
        import httpx

        async def _timeout(*_args: object, **_kwargs: object) -> None:
            raise httpx.TimeoutException("timed out")

        with patch(self._FETCH_URL_SEAM, _timeout):
            server = make_server()
            async with Client(server) as client:
                with pytest.raises(ToolError, match="timed out"):
                    await client.call_tool(
                        "fetch",
                        {
                            "url": "https://example.com/slow.md",
                            "path": "slow.md",
                        },
                    )

    async def test_fetch_unicode_decode_error(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """Binary content with .md path gives clear UTF-8 error."""
        raw = b"\x89PNG\r\n\x1a\n\xff\xfe"
        mock_fetch = self._fetch_url_returning(raw, "image/png")

        with patch(self._FETCH_URL_SEAM, mock_fetch):
            server = make_server()
            async with Client(server) as client:
                with pytest.raises(ToolError, match="not valid UTF-8"):
                    await client.call_tool(
                        "fetch",
                        {
                            "url": "https://example.com/binary.md",
                            "path": "binary.md",
                        },
                    )

    async def test_fetch_rejects_cgnat_ip(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        """End-to-end SSRF sentinel (#862): CGNAT space is rejected.

        Deliberately unmocked — the IP-literal fast path needs no DNS or
        network, so this proves the tool is wired to ``_fetch``'s hardened
        primitive (whose permit-list guard blocks 100.64.0.0/10). The full
        blocked-range matrix lives in ``tests/test_fetch.py``
        (#1028); this also exercises the tool's non-size-cap ValueError
        passthrough (no bogus size-limit translation).
        """
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(ToolError, match="private"):
                await client.call_tool(
                    "fetch",
                    {"url": "http://100.64.0.1/internal", "path": "stolen.md"},
                )

    @pytest.mark.usefixtures("_mcp_env_readonly")
    async def test_fetch_hidden_in_read_only_mode(self) -> None:
        """fetch tool should not appear when server is read-only."""
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
        tool_names = [t.name for t in tools]
        assert "fetch" not in tool_names


class TestMCPListDocumentsAttachments:
    """MCP list_documents() with include_attachments flag."""

    async def test_list_documents_default_excludes_attachments(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("list_documents", {})
        items = _parse_tool_data(result)
        paths = [item["path"] for item in items]
        assert not any(p.endswith(".pdf") or p.endswith(".png") for p in paths)

    async def test_list_documents_include_attachments_returns_both(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "list_documents", {"include_attachments": True}
            )
        items = _parse_tool_data(result)
        kinds = {item.get("kind") for item in items}
        # All entries must carry a kind field
        assert "note" in kinds
        assert "attachment" in kinds
        paths = [item["path"] for item in items]
        assert any(p.endswith(".pdf") for p in paths)
        assert any(p.endswith(".png") for p in paths)
        assert "note.md" in paths

    async def test_list_documents_attachments_have_mime_type(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "list_documents", {"include_attachments": True}
            )
        items = _parse_tool_data(result)
        pdf_items = [i for i in items if i.get("path", "").endswith(".pdf")]
        assert len(pdf_items) >= 1
        assert pdf_items[0].get("mime_type") == "application/pdf"
        assert pdf_items[0].get("kind") == "attachment"


class TestMCPStatsAttachmentExtensions:
    """MCP stats() includes attachment_extensions field."""

    async def test_stats_includes_attachment_extensions(
        self, _mcp_env_writable_with_attachments: Path
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("stats", {})
        data = result.data
        assert "attachment_extensions" in data
        assert isinstance(data["attachment_extensions"], list)
        assert "pdf" in data["attachment_extensions"]


# ---------------------------------------------------------------------------
# Link tools
# ---------------------------------------------------------------------------


class TestLinkTools:
    """Integration tests for get_backlinks, get_outlinks, get_broken_links."""

    @pytest.fixture
    def _mcp_env_linked(
        self, _clear_env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Create a vault with interlinked notes for link tool tests."""
        vault = tmp_path / "vault"
        vault.mkdir()
        (vault / "index.md").write_text(
            "# Index\n\nSee [Topic](notes/topic.md) and [Ghost](ghost.md).\n",
            encoding="utf-8",
        )
        (vault / "notes").mkdir()
        (vault / "notes" / "topic.md").write_text(
            "# Topic\n\nBack to [Index](../index.md).\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault))
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_READ_ONLY", raising=False)

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_get_backlinks(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("get_backlinks", {"path": "notes/topic.md"})
        assert _meta_stale(result) is False
        data = _parse_tool_data(result)
        assert len(data) == 1
        assert data[0]["source_path"] == "index.md"
        assert data[0]["link_text"] == "Topic"

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_get_backlinks_with_wait_for_pending_writes(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "get_backlinks",
                {"path": "notes/topic.md", "wait_for_pending_writes": True},
            )
        assert _meta_stale(result) is False
        assert len(_parse_tool_data(result)) == 1

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_get_backlinks_nonexistent_raises(self) -> None:
        server = make_server()
        async with Client(server) as client:
            with pytest.raises((ToolError, MCPError)):
                await client.call_tool("get_backlinks", {"path": "nope.md"})

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_get_outlinks(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("get_outlinks", {"path": "index.md"})
        assert _meta_stale(result) is False
        data = _parse_tool_data(result)
        assert len(data) == 2
        targets = {d["target_path"] for d in data}
        assert "notes/topic.md" in targets
        assert "ghost.md" in targets
        # notes/topic.md exists, ghost.md does not
        by_target = {d["target_path"]: d for d in data}
        assert by_target["notes/topic.md"]["exists"] is True
        assert by_target["ghost.md"]["exists"] is False

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_get_outlinks_with_wait_for_pending_writes(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "get_outlinks",
                {"path": "index.md", "wait_for_pending_writes": True},
            )
        assert _meta_stale(result) is False
        assert len(_parse_tool_data(result)) == 2

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_get_outlinks_nonexistent_path(self) -> None:
        server = make_server()
        async with Client(server) as client:
            with pytest.raises((ToolError, MCPError)):
                await client.call_tool("get_outlinks", {"path": "nope.md"})

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_link_tools_accept_limit(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            # index.md has 2 outlinks; limit caps the returned list.
            capped = await client.call_tool(
                "get_outlinks", {"path": "index.md", "limit": 1}
            )
            assert len(_parse_tool_data(capped)) == 1
            # get_backlinks also accepts limit and forwards it.
            backlinks = await client.call_tool(
                "get_backlinks", {"path": "notes/topic.md", "limit": 5}
            )
            assert len(_parse_tool_data(backlinks)) == 1

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_get_broken_links(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("get_broken_links", {})
        data = _parse_tool_data(result)
        assert len(data) == 1
        assert data[0]["target_path"] == "ghost.md"
        assert data[0]["source_path"] == "index.md"

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_get_broken_links_with_folder_filter(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("get_broken_links", {"folder": "notes"})
        data = _parse_tool_data(result)
        # notes/topic.md links to ../index.md which exists — no broken links
        assert data == []

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_link_tools_available_in_readonly(self) -> None:
        """Link tools are read-only and available even when vault is read-only."""
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
            names = {t.name for t in tools}
        assert "get_backlinks" in names
        assert "get_outlinks" in names
        assert "get_broken_links" in names


class TestSimilarTool:
    """Integration tests for get_similar tool."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_get_similar_no_embeddings_says_what_to_use_instead(self) -> None:
        """Without embeddings the call is refused with the alternatives (#1599)."""
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool_mcp("get_similar", {"path": "simple.md"})
        assert result.is_error is True
        text = result.content[0].text
        assert "needs embeddings" in text
        assert "get_backlinks" in text

    @pytest.mark.usefixtures("_mcp_env")
    async def test_get_similar_nonexistent_raises(self) -> None:
        server = make_server()
        async with Client(server) as client:
            with pytest.raises((ToolError, MCPError)):
                await client.call_tool("get_similar", {"path": "nonexistent.md"})

    @pytest.mark.parametrize(
        "extra",
        [
            {"limit": 5, "chunks_per_file": 1},
            {"folder": "subfolder", "filters": {"tags": "x"}},
            {"wait_for_pending_writes": True},
        ],
        ids=["chunks_per_file", "folder_and_filters", "wait_for_pending_writes"],
    )
    @pytest.mark.usefixtures("_mcp_env")
    async def test_get_similar_schema_accepts_its_arguments(
        self, extra: dict[str, Any]
    ) -> None:
        """Arguments pass schema validation and reach the embeddings check.

        Validation runs before the tool body, so the embeddings refusal (not
        an argument error) shows every argument was accepted.
        """
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool_mcp(
                "get_similar", {"path": "simple.md", **extra}
            )
        assert result.is_error is True
        assert "needs embeddings" in result.content[0].text


class TestGetTocTool:
    """Integration tests for get_toc tool."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_get_toc_tool_note(self) -> None:
        async with Client(make_server()) as client:
            result = await client.call_tool("get_toc", {"path": "simple.md"})
        data = _parse_tool_data(result)
        assert isinstance(data, list)
        assert data[0]["level"] == 1
        assert result.structured_content == {"result": data}

    @pytest.mark.usefixtures("_mcp_env")
    async def test_get_toc_tool_folder(self) -> None:
        async with Client(make_server()) as client:
            result = await client.call_tool("get_toc", {"path": "subfolder"})
        data = _parse_tool_data(result)
        assert isinstance(data, dict)
        assert "notes" in data and "truncated" in data
        assert isinstance(data["notes"], list)
        assert result.structured_content is not None
        assert result.structured_content == {"result": data}


class TestRecentTool:
    """Integration tests for get_recent tool and recent://vault resource."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_get_recent_returns_notes(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("get_recent", {"limit": 5})
        data = _parse_tool_data(result)
        assert isinstance(data, list)
        assert len(data) <= 5
        assert all("path" in d for d in data)
        assert all("modified_at" in d for d in data)
        # Verify ordering: most recent first
        mtimes = [d["modified_at"] for d in data]
        assert mtimes == sorted(mtimes, reverse=True)

    @pytest.mark.usefixtures("_mcp_env")
    async def test_get_recent_empty_folder(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "get_recent", {"folder": "nonexistent_folder"}
            )
        data = _parse_tool_data(result)
        assert data == []

    @pytest.mark.usefixtures("_mcp_env")
    async def test_recent_resource(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.read_resource("recent://vault")
        data = json.loads(result[0].text)
        assert isinstance(data, list)
        assert len(data) <= 20
        if data:
            assert "modified_at_iso" in data[0]


# ---------------------------------------------------------------------------
# Context dossier tool
# ---------------------------------------------------------------------------


class TestContextTool:
    """Integration tests for get_context tool."""

    @pytest.fixture
    def _mcp_env_context(
        self, _clear_env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Vault with interlinked notes and a folder peer for context tests."""
        vault = tmp_path / "vault"
        vault.mkdir()
        (vault / "index.md").write_text(
            "---\ntags: [ai, research]\n---\n# Index\n\nSee [Topic](notes/topic.md).\n",
            encoding="utf-8",
        )
        (vault / "notes").mkdir()
        (vault / "notes" / "topic.md").write_text(
            "# Topic\n\nBack to [Index](../index.md).\n",
            encoding="utf-8",
        )
        (vault / "notes" / "peer.md").write_text(
            "# Peer\n\nA sibling note.\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault))
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_READ_ONLY", raising=False)
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEXED_FIELDS", "tags")

    @pytest.mark.usefixtures("_mcp_env_context")
    async def test_get_context_basic_fields(self) -> None:
        """get_context returns expected top-level fields."""
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("get_context", {"path": "index.md"})
        assert _meta_stale(result) is False
        data = _parse_tool_data(result)
        assert data["path"] == "index.md"
        assert data["title"] == "Index"
        assert "modified_at" in data
        assert isinstance(data["modified_at"], float)
        assert isinstance(data["backlinks"], list)
        assert isinstance(data["outlinks"], list)
        assert isinstance(data["similar"], list)
        assert isinstance(data["folder_notes"], list)
        assert isinstance(data["tags"], dict)

    @pytest.mark.usefixtures("_mcp_env_context")
    async def test_get_context_modified_at_matches_read(self) -> None:
        """modified_at in context matches the value from read()."""
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            ctx_result = await client.call_tool("get_context", {"path": "index.md"})
            read = (await client.call_tool("read", {"path": "index.md"})).data
        assert _meta_stale(ctx_result) is False
        ctx = _parse_tool_data(ctx_result)
        assert ctx["modified_at"] == read["modified_at"]

    @pytest.mark.usefixtures("_mcp_env_context")
    async def test_get_context_backlinks(self) -> None:
        """notes/topic.md has a backlink from index.md."""
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("get_context", {"path": "notes/topic.md"})
        assert _meta_stale(result) is False
        data = _parse_tool_data(result)
        sources = [b["source_path"] for b in data["backlinks"]]
        assert "index.md" in sources

    @pytest.mark.usefixtures("_mcp_env_context")
    async def test_get_context_outlinks(self) -> None:
        """index.md has an outlink to notes/topic.md."""
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("get_context", {"path": "index.md"})
        assert _meta_stale(result) is False
        data = _parse_tool_data(result)
        targets = [o["target_path"] for o in data["outlinks"]]
        assert "notes/topic.md" in targets

    @pytest.mark.usefixtures("_mcp_env_context")
    async def test_get_context_folder_notes_excludes_self(self) -> None:
        """folder_notes for notes/topic.md contains peer.md but not topic.md."""
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("get_context", {"path": "notes/topic.md"})
        assert _meta_stale(result) is False
        data = _parse_tool_data(result)
        assert "notes/topic.md" not in data["folder_notes"]
        assert "notes/peer.md" in data["folder_notes"]

    @pytest.mark.usefixtures("_mcp_env_context")
    async def test_get_context_tags(self) -> None:
        """Indexed frontmatter tags appear in context.tags."""
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("get_context", {"path": "index.md"})
        assert _meta_stale(result) is False
        data = _parse_tool_data(result)
        assert "tags" in data["tags"]
        assert "ai" in data["tags"]["tags"]
        assert "research" in data["tags"]["tags"]

    @pytest.mark.usefixtures("_mcp_env_context")
    async def test_get_context_similar_empty_without_embeddings(self) -> None:
        """similar is empty when embeddings are not configured."""
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool("get_context", {"path": "index.md"})
        assert _meta_stale(result) is False
        data = _parse_tool_data(result)
        assert data["similar"] == []

    @pytest.mark.usefixtures("_mcp_env_context")
    async def test_get_context_nonexistent_raises(self) -> None:
        """get_context raises for a path not in the index."""
        server = make_server()
        async with Client(server) as client:
            with pytest.raises((ToolError, MCPError)):
                await client.call_tool("get_context", {"path": "nope.md"})

    @pytest.mark.usefixtures("_mcp_env_context")
    async def test_get_context_in_tool_list(self) -> None:
        """get_context appears in the server tool list."""
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
        names = {t.name for t in tools}
        assert "get_context" in names

    @pytest.mark.usefixtures("_mcp_env_context")
    async def test_get_context_with_wait_for_pending_writes(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "get_context",
                {"path": "index.md", "wait_for_pending_writes": True},
            )
        assert _meta_stale(result) is False
        assert _parse_tool_data(result)["path"] == "index.md"


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------


class TestResources:
    """Verify MCP resources return valid JSON with expected shapes."""

    @pytest.mark.usefixtures("_mcp_env_with_fields")
    async def test_config_resource(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.read_resource("config://vault")
        data = json.loads(result[0].text)
        assert "source_dir" in data
        assert isinstance(data["read_only"], bool)
        assert isinstance(data["indexed_fields"], list)
        assert isinstance(data["required_fields"], list)
        assert isinstance(data["exclude_patterns"], list)
        assert isinstance(data["templates_folder"], str)
        assert isinstance(data["semantic_search_available"], bool)
        assert isinstance(data["attachment_extensions"], list)

    @pytest.mark.usefixtures("_mcp_env_with_fields")
    async def test_stats_resource(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            resource_result = await client.read_resource("stats://vault")
            tool_result = await client.call_tool("stats", {})
        resource_data = json.loads(resource_result[0].text)
        tool_data = tool_result.data
        assert resource_data["document_count"] == tool_data["document_count"]
        assert resource_data["chunk_count"] == tool_data["chunk_count"]

    @pytest.mark.usefixtures("_mcp_env_with_fields")
    async def test_tags_resource_grouped(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.read_resource("tags://vault")
        data = json.loads(result[0].text)
        # With indexed fields "cluster,tags", both keys should be present.
        assert isinstance(data, dict)
        assert "cluster" in data
        assert "tags" in data

    @pytest.mark.usefixtures("_mcp_env_with_fields")
    async def test_tags_resource_by_field(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.read_resource("tags://vault/cluster")
        data = json.loads(result[0].text)
        assert isinstance(data, list)
        # full_frontmatter.md has cluster: fiction
        assert "fiction" in data

    @pytest.mark.usefixtures("_mcp_env")
    async def test_folders_resource(self) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.read_resource("folders://vault")
        data = json.loads(result[0].text)
        assert isinstance(data, list)
        assert "" in data  # root folder
        assert "subfolder" in data

    @pytest.mark.usefixtures("_mcp_env")
    async def test_toc_resource(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.read_resource("toc://vault/simple.md")
        data = json.loads(result[0].text)
        assert isinstance(data, list)
        assert len(data) >= 1
        # First entry is always the synthetic H1 for the document title.
        assert data[0]["level"] == 1
        assert "heading" in data[0]
        assert data[0]["heading"] == "Simple Document"

    @pytest.mark.usefixtures("_mcp_env")
    async def test_toc_resource_missing_path(self) -> None:
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(MCPError, match="Document not found"):
                await client.read_resource("toc://vault/does_not_exist.md")

    @pytest.mark.usefixtures("_mcp_env")
    async def test_toc_resource_folder_traversal_raises(self) -> None:
        async with Client(make_server()) as client:
            with pytest.raises(MCPError):
                await client.read_resource("toc://vault/..%2Fetc")

    @pytest.mark.usefixtures("_mcp_env")
    async def test_toc_resource_encoded_nested_note(self) -> None:
        """FastMCP screening permits a percent-encoded relative path."""
        async with Client(make_server()) as client:
            result = await client.read_resource("toc://vault/subfolder%2Fdeep%2Fdoc.md")
        data = json.loads(result[0].text)
        assert isinstance(data, list)
        assert data[0]["heading"] == "Deeply Nested"

    @pytest.mark.usefixtures("_mcp_env")
    async def test_toc_resource_folder_returns_nested(self) -> None:
        async with Client(make_server()) as client:
            result = await client.read_resource("toc://vault/subfolder")
            data = json.loads(result[0].text)
            assert isinstance(data, dict)
            assert "notes" in data and data["path"] == "subfolder"
            assert isinstance(data["notes"], list)


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


class TestPrompts:
    """Verify MCP prompt templates return expected text."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_summarize_prompt(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.get_prompt("summarize", {"path": "simple.md"})
        text = result.messages[0].content.text
        assert "simple.md" in text
        assert "`read`" in text

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_research_prompt(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.get_prompt("research", {"topic": "horror fiction"})
        text = result.messages[0].content.text
        assert "horror fiction" in text
        assert "`search`" in text
        assert "`write`" in text
        # The derived ${topic_slug} is substituted end-to-end (#788): no literal
        # placeholder remains and the slug appears in the target path.
        assert "<folder>/horror-fiction.md" in text
        assert "${topic_slug}" not in text
        # The folder comes from the vault's conventions, not a fixed name (#1709).
        assert "get_conventions" in text
        assert "Research/" not in text

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_discuss_prompt(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.get_prompt("discuss", {"path": "simple.md"})
        text = result.messages[0].content.text
        assert "simple.md" in text
        assert "`edit`" in text
        assert "Do not use `write`" in text

    @pytest.mark.usefixtures("_mcp_env")
    async def test_related_prompt(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.get_prompt("related", {"path": "simple.md"})
        text = result.messages[0].content.text
        assert "simple.md" in text
        assert "`search`" in text
        assert "read-only" in text

    @pytest.mark.usefixtures("_mcp_env")
    async def test_compare_prompt(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.get_prompt(
                "compare", {"path1": "simple.md", "path2": "no_frontmatter.md"}
            )
        text = result.messages[0].content.text
        assert "simple.md" in text
        assert "no_frontmatter.md" in text
        assert "`read`" in text

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_create_from_template_prompt_with_name(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.get_prompt(
                "create_from_template", {"template_name": "meeting.md"}
            )
        text = result.messages[0].content.text
        assert "create_from_template" not in text  # prompt body, not function name
        assert "_templates" in text
        assert "meeting.md" in text
        assert "`read`" in text
        assert "`write`" in text
        # The target folder comes from the vault's conventions (#1709).
        assert "get_conventions" in text

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_create_from_template_prompt_sanitizes_template_name(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.get_prompt(
                "create_from_template",
                {"template_name": "/../notes/meeting.md"},
            )
        text = result.messages[0].content.text
        assert "read(path='_templates/notes/meeting.md')" in text
        assert "read(path='/../notes/meeting.md')" not in text

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_create_from_template_prompt_resolves_dotdot_in_template_name(
        self,
    ) -> None:
        """.. segments collapse into parent rather than being dropped as isolated parts."""
        server = make_server()
        async with Client(server) as client:
            result = await client.get_prompt(
                "create_from_template",
                {"template_name": "team/../daily.md"},
            )
        text = result.messages[0].content.text
        # team/.. resolves to nothing, leaving just daily.md under templates_folder
        assert "read(path='_templates/daily.md')" in text
        assert "read(path='_templates/team/daily.md')" not in text

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_create_from_template_prompt_normalizes_windows_separators(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_TEMPLATES_FOLDER", "Templates\\Notes\\")
        server = make_server()
        async with Client(server) as client:
            result = await client.get_prompt(
                "create_from_template",
                {"template_name": "daily\\standup.md"},
            )
        text = result.messages[0].content.text
        assert "`Templates/Notes`" in text
        assert "read(path='Templates/Notes/daily/standup.md')" in text

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_create_from_template_prompt_discovery_mode(self) -> None:
        server = make_server()
        async with Client(server) as client:
            result = await client.get_prompt("create_from_template", {})
        text = result.messages[0].content.text
        # No templates folder to list: the model asks for the name (#1442).
        assert "ask the user for the name of the template" in text
        assert "list_documents" not in text
        assert "discover -> read -> fill -> write" in text

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_create_from_template_prompt_normalizes_templates_folder(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_TEMPLATES_FOLDER", "Templates/")
        server = make_server()
        async with Client(server) as client:
            result = await client.get_prompt("create_from_template", {})
        text = result.messages[0].content.text
        assert "Templates/" not in text
        assert "`Templates`" in text

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_create_from_template_prompt_registration_schema(self) -> None:
        server = make_server()
        async with Client(server) as client:
            prompts = await client.list_prompts()

        prompt = next((p for p in prompts if p.name == "create_from_template"), None)
        assert prompt is not None
        assert prompt.meta is not None
        assert prompt.meta.get("fastmcp", {}).get("tags") == ["write"]

        arg = next((a for a in prompt.arguments if a.name == "template_name"), None)
        assert arg is not None
        assert arg.required is False


# ---------------------------------------------------------------------------
# Prompt visibility
# ---------------------------------------------------------------------------


class TestPromptVisibility:
    """Verify write-tagged prompts are hidden in read-only mode."""

    @pytest.mark.usefixtures("_mcp_env_readonly")
    async def test_write_prompts_hidden_when_readonly(self) -> None:
        server = make_server()
        async with Client(server) as client:
            prompts = await client.list_prompts()
        names = {p.name for p in prompts}
        assert "research" not in names
        assert "discuss" not in names
        assert "create_from_template" not in names

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_write_prompts_visible_when_writable(self) -> None:
        server = make_server()
        async with Client(server) as client:
            prompts = await client.list_prompts()
        names = {p.name for p in prompts}
        assert "summarize" in names
        assert "research" in names
        assert "discuss" in names
        assert "create_from_template" in names
        assert "related" in names
        assert "compare" in names

    @pytest.mark.usefixtures("_mcp_env")
    async def test_readonly_prompts_always_visible(self) -> None:
        server = make_server()
        async with Client(server) as client:
            prompts = await client.list_prompts()
        names = {p.name for p in prompts}
        assert "summarize" in names
        assert "related" in names
        assert "compare" in names


# ---------------------------------------------------------------------------
# Prompt/resource icons
# ---------------------------------------------------------------------------


class TestPromptAndResourceIcons:
    """Verify prompts and resources expose icon metadata."""

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_prompts_have_icons(self) -> None:
        server = make_server()
        async with Client(server) as client:
            prompts = await client.list_prompts()

        for prompt in prompts:
            assert prompt.icons is not None
            assert len(prompt.icons) > 0
            assert prompt.icons[0].mime_type == "image/svg+xml"

    @pytest.mark.usefixtures("_mcp_env")
    async def test_resources_have_icons(self) -> None:
        server = make_server()
        async with Client(server) as client:
            resources = await client.list_resources()

        for resource in resources:
            # The MCP Apps shell resource (ui://<module>/app.html) is registered
            # bare by the template-conformant _server_apps skeleton
            # (@mcp.resource(_APP_URI, app=app_resource_config) — no icons= and no
            # description=, both frozen out by the skeleton), so it carries neither
            # an icon nor a description by design — exempt it (#905). A future
            # template seam could reinstate them (cf. the DOMAIN-APP-RESOURCE seam
            # added for AppConfig in template#248).
            if str(resource.uri) == "ui://markdown_vault_mcp/app.html":
                continue
            # Skill files (skill://, #1552) come from FastMCP's
            # SkillsDirectoryProvider, which offers no icon seam; hosts list
            # them through skills/list by name and description instead.
            if str(resource.uri).startswith("skill://"):
                continue
            assert resource.icons is not None
            assert len(resource.icons) > 0
            assert resource.icons[0].mime_type == "image/svg+xml"


# ---------------------------------------------------------------------------
# Optimistic concurrency — if_match on MCP tools
# ---------------------------------------------------------------------------


class TestIfMatchParameter:
    """MCP tools accept if_match and propagate it to Vault."""

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_write_accepts_if_match_when_correct(self, vault_path: Path) -> None:
        """write tool succeeds when if_match matches the current file etag."""
        from markdown_vault_mcp.hashing import compute_file_hash

        server = make_server()
        current_etag = compute_file_hash(vault_path / "simple.md")
        async with Client(server) as client:
            result = await client.call_tool(
                "write",
                {
                    "path": "simple.md",
                    "content": "# Updated\n\nBody.\n",
                    "if_match": current_etag,
                },
            )
        data = result.data
        assert data["path"] == "simple.md"
        assert data["created"] is False

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_write_rejects_stale_if_match(self) -> None:
        """write tool returns an error when if_match does not match."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "write",
                {
                    "path": "simple.md",
                    "content": "# Bad write\n",
                    "if_match": "stale-etag-value",
                },
            )
        assert result.is_error is True

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_edit_accepts_if_match_when_correct(self, vault_path: Path) -> None:
        """edit tool succeeds when if_match matches the current file etag."""
        from markdown_vault_mcp.hashing import compute_file_hash

        server = make_server()
        current_etag = compute_file_hash(vault_path / "simple.md")
        async with Client(server) as client:
            result = await client.call_tool(
                "edit",
                {
                    "path": "simple.md",
                    "old_text": "Simple Document",
                    "new_text": "Updated Document",
                    "if_match": current_etag,
                },
            )
        data = result.data
        assert data["replacements"] == 1

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_edit_rejects_stale_if_match(self) -> None:
        """edit tool returns an error when if_match does not match."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "edit",
                {
                    "path": "simple.md",
                    "old_text": "Simple Document",
                    "new_text": "Updated Document",
                    "if_match": "stale-etag-value",
                },
            )
        assert result.is_error is True

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_delete_accepts_if_match_when_correct(self, vault_path: Path) -> None:
        """delete tool succeeds when if_match matches the current file etag."""
        from markdown_vault_mcp.hashing import compute_file_hash

        server = make_server()
        current_etag = compute_file_hash(vault_path / "simple.md")
        async with Client(server) as client:
            result = await client.call_tool(
                "delete",
                {"path": "simple.md", "if_match": current_etag},
            )
        data = result.data
        assert data["path"] == "simple.md"

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_delete_rejects_stale_if_match(self) -> None:
        """delete tool returns an error when if_match does not match."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "delete",
                {"path": "simple.md", "if_match": "stale-etag-value"},
            )
        assert result.is_error is True

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_rename_accepts_if_match_when_correct(self, vault_path: Path) -> None:
        """rename tool succeeds when if_match matches the current file etag."""
        from markdown_vault_mcp.hashing import compute_file_hash

        server = make_server()
        current_etag = compute_file_hash(vault_path / "simple.md")
        async with Client(server) as client:
            result = await client.call_tool(
                "rename",
                {
                    "old_path": "simple.md",
                    "new_path": "renamed_simple.md",
                    "if_match": current_etag,
                },
            )
        data = result.data
        assert data["old_path"] == "simple.md"
        assert data["new_path"] == "renamed_simple.md"

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_rename_rejects_stale_if_match(self) -> None:
        """rename tool returns an error when if_match does not match."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "rename",
                {
                    "old_path": "simple.md",
                    "new_path": "renamed_simple.md",
                    "if_match": "stale-etag-value",
                },
            )
        assert result.is_error is True

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_rename_crosses_the_servers_own_link_rewrite(
        self, vault_path: Path
    ) -> None:
        """A rename whose etag a link rewrite made stale lands and says so (#1492)."""
        from markdown_vault_mcp.hashing import compute_file_hash

        (vault_path / "pair_a.md").write_text("# A\n")
        (vault_path / "pair_b.md").write_text("# B\n\nSee [A](pair_a.md).\n")
        etag_b = compute_file_hash(vault_path / "pair_b.md")
        server = make_server()
        async with Client(server) as client:
            await client.call_tool(
                "rename",
                {
                    "old_path": "pair_a.md",
                    "new_path": "pair_a2.md",
                    "update_links": True,
                },
            )
            crossed = await client.call_tool(
                "rename",
                {
                    "old_path": "pair_b.md",
                    "new_path": "pair_b2.md",
                    "if_match": etag_b,
                    "update_links": True,
                },
            )
            plain = await client.call_tool(
                "rename",
                {"old_path": "pair_b2.md", "new_path": "pair_b3.md"},
            )
        assert crossed.data["link_rewrites_since_etag"] == 1
        assert "(pair_a2.md)" in (vault_path / "pair_b3.md").read_text()
        assert "link_rewrites_since_etag" not in plain.data

    @pytest.mark.usefixtures("_mcp_env_writable")
    async def test_rename_refuses_an_etag_an_edit_made_stale(
        self, vault_path: Path
    ) -> None:
        """Tolerance never covers a change the server's link rewrites did not make."""
        from markdown_vault_mcp.hashing import compute_file_hash

        (vault_path / "pair_a.md").write_text("# A\n")
        (vault_path / "pair_b.md").write_text("# B\n\nSee [A](pair_a.md).\n")
        etag_b = compute_file_hash(vault_path / "pair_b.md")
        server = make_server()
        async with Client(server) as client:
            await client.call_tool(
                "rename",
                {
                    "old_path": "pair_a.md",
                    "new_path": "pair_a2.md",
                    "update_links": True,
                },
            )
            await client.call_tool(
                "append", {"path": "pair_b.md", "content": "More.\n"}
            )
            result = await client.call_tool_mcp(
                "rename",
                {
                    "old_path": "pair_b.md",
                    "new_path": "pair_b2.md",
                    "if_match": etag_b,
                },
            )
        assert result.is_error is True
        assert (vault_path / "pair_b.md").exists()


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
# Git history tools
# ---------------------------------------------------------------------------


@pytest.fixture
def git_vault(tmp_path: Path) -> Path:
    """A minimal git-backed vault with two commits touching alpha.md."""
    import subprocess

    vault = tmp_path / "vault"
    vault.mkdir()
    subprocess.run(["git", "-C", str(vault), "init"], capture_output=True, check=True)
    subprocess.run(
        ["git", "-C", str(vault), "config", "user.email", "test@test.com"],
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(vault), "config", "user.name", "Test"],
        capture_output=True,
        check=True,
    )
    # First commit
    (vault / "alpha.md").write_text("# Alpha\n\nVersion 1.\n")
    subprocess.run(
        ["git", "-C", str(vault), "add", "."], capture_output=True, check=True
    )
    subprocess.run(
        ["git", "-C", str(vault), "commit", "-m", "write: alpha.md"],
        capture_output=True,
        check=True,
    )
    # Second commit
    (vault / "alpha.md").write_text("# Alpha\n\nVersion 2.\n")
    subprocess.run(
        ["git", "-C", str(vault), "add", "."], capture_output=True, check=True
    )
    subprocess.run(
        ["git", "-C", str(vault), "commit", "-m", "edit: alpha.md"],
        capture_output=True,
        check=True,
    )
    return vault


@pytest.fixture
def _mcp_env_git(
    _clear_env: None, git_vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Set env vars pointing to a git-backed vault."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(git_vault))
    monkeypatch.delenv("MARKDOWN_VAULT_MCP_READ_ONLY", raising=False)


class TestGetHistoryTool:
    @pytest.fixture(autouse=True)
    def _setup(self, _mcp_env_git: None) -> None:
        pass

    @pytest.mark.parametrize("argument", ["since", "until", "since_timestamp"])
    async def test_malformed_date_is_a_request_error(
        self, argument: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Date mistakes ask the caller to correct the input, not alert operators."""
        tool = "get_diff" if argument == "since_timestamp" else "get_history"
        server = make_server()
        async with Client(server) as client:
            with (
                caplog.at_level(logging.INFO),
                pytest.raises(ToolError, match=argument),
            ):
                await client.call_tool(
                    tool, {"path": "alpha.md", argument: "2026-13-45"}
                )
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    async def test_vault_wide_history(self) -> None:
        """get_history with no path returns vault-wide commits."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("get_history", {})
        data = _parse_tool_data(result)
        assert isinstance(data, dict)
        entries = data["revisions"]
        assert isinstance(entries, list)
        assert len(entries) == 2
        assert data["total"] == 2
        messages = [e["message"] for e in entries]
        assert "edit: alpha.md" in messages
        assert "write: alpha.md" in messages

    async def test_single_note_history(self) -> None:
        """get_history filtered by path returns commits for that note."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("get_history", {"path": "alpha.md"})
        data = _parse_tool_data(result)
        assert isinstance(data, dict)
        assert isinstance(data["revisions"], list)
        assert len(data["revisions"]) == 2
        assert data["total"] == 2

    async def test_history_entry_fields(self) -> None:
        """Each history entry has the expected fields."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("get_history", {"limit": 1})
        data = _parse_tool_data(result)
        assert set(data) == {"revisions", "total"}
        entry = data["revisions"][0]
        # #2502: a revision is named as one, and has no abbreviated form.
        assert set(entry) == {
            "revision",
            "timestamp",
            "author",
            "message",
            "paths_changed",
        }
        assert entry["revision"]

    async def test_limit_respected(self) -> None:
        """limit parameter restricts the number of results."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("get_history", {"limit": 1})
        data = _parse_tool_data(result)
        assert len(data["revisions"]) == 1
        assert data["total"] == 1

    async def test_invalid_path_raises_tool_error(self) -> None:
        """A path that escapes the vault raises ToolError."""
        from fastmcp.exceptions import ToolError

        server = make_server()
        with pytest.raises((ToolError, Exception)):
            async with Client(server) as client:
                await client.call_tool("get_history", {"path": "../escape.md"})

    async def test_get_history_in_tool_list(self) -> None:
        """get_history appears in the tool list."""
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
        names = [t.name for t in tools]
        assert "get_history" in names

    async def test_get_diff_in_tool_list(self) -> None:
        """get_diff appears in the tool list."""
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
        names = [t.name for t in tools]
        assert "get_diff" in names

    async def test_get_history_envelope_wire_shape(self) -> None:
        """structured_content uses the `revisions` envelope, not FastMCP's
        synthetic `result` wrap key."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool("get_history", {})
        assert result.structured_content is not None
        assert "revisions" in result.structured_content
        assert "total" in result.structured_content
        # The whole point of the refactor: payload is self-describing on
        # the wire — no opaque `result` key from auto-wrapping a list.
        assert "result" not in result.structured_content

    async def test_get_history_output_schema_not_auto_wrapped(self) -> None:
        """output_schema must not carry FastMCP's `x-fastmcp-wrap-result`
        marker — it appears only when FastMCP auto-wraps a list/primitive
        return under a synthetic `result` key; the dict envelope skips it."""
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
        gh = next(t for t in tools if t.name == "get_history")
        schema = gh.output_schema
        assert schema is not None
        assert schema.get("type") == "object"
        assert "x-fastmcp-wrap-result" not in schema
        # And no synthetic `result` key in any declared properties.
        assert "result" not in schema.get("properties", {})


class TestGetDiffTool:
    @pytest.fixture(autouse=True)
    def _setup(self, _mcp_env_git: None) -> None:
        pass

    def _first_sha(self, git_vault: Path) -> str:
        import subprocess

        result = subprocess.run(
            ["git", "-C", str(git_vault), "log", "--format=%H", "--reverse"],
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip().splitlines()[0]

    @pytest.mark.parametrize(
        ("old_name", "arguments"),
        [
            ("since_sha", {"since_sha": "abcd"}),
            ("per_commit", {"since_timestamp": "yesterday", "per_commit": True}),
        ],
    )
    async def test_the_names_before_2502_are_unknown_arguments(
        self, old_name: str, arguments: dict[str, Any]
    ) -> None:
        """The old parameter names are not accepted beside the new ones."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "get_diff", {"path": "alpha.md", **arguments}
            )
        assert result.is_error
        text = result.content[0].text  # type: ignore[union-attr]
        assert old_name in text
        assert "Unexpected keyword argument" in text

    async def test_per_revision_entries_carry_the_revision_and_no_short_form(
        self, git_vault: Path
    ) -> None:
        """A per-revision entry names its revision, as get_history does."""
        sha = self._first_sha(git_vault)
        server = make_server()
        async with Client(server) as client:
            data = _parse_tool_data(
                await client.call_tool(
                    "get_diff",
                    {"path": "alpha.md", "since_revision": sha, "per_revision": True},
                )
            )
        assert set(data) == {"revisions", "total"}
        assert all(
            set(entry) == {"revision", "timestamp", "message", "diff"}
            for entry in data["revisions"]
        )

    async def test_a_revision_from_get_history_is_one_get_diff_accepts(self) -> None:
        """The value get_history returns is passed on as given."""
        server = make_server()
        async with Client(server) as client:
            history = _parse_tool_data(
                await client.call_tool("get_history", {"path": "alpha.md"})
            )
            first = history["revisions"][-1]["revision"]
            single = _parse_tool_data(
                await client.call_tool(
                    "get_diff", {"path": "alpha.md", "since_revision": first}
                )
            )
            each = _parse_tool_data(
                await client.call_tool(
                    "get_diff",
                    {
                        "path": "alpha.md",
                        "since_revision": first,
                        "per_revision": True,
                    },
                )
            )
        assert "+Version 2." in single["diff"]
        assert [entry["revision"] for entry in each["revisions"]] == [
            entry["revision"] for entry in history["revisions"][:-1]
        ]

    async def test_single_diff_from_sha(self, git_vault: Path) -> None:
        """get_diff with since_revision returns a unified diff dict."""
        sha = self._first_sha(git_vault)
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "get_diff", {"path": "alpha.md", "since_revision": sha}
            )
        data = _parse_tool_data(result)
        assert isinstance(data, dict)
        assert "diff" in data
        assert "Version" in data["diff"] or data["diff"] == ""

    async def test_per_commit_diff(self, git_vault: Path) -> None:
        """get_diff with per_revision=True returns a {revisions, total} envelope."""
        sha = self._first_sha(git_vault)
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "get_diff",
                {"path": "alpha.md", "since_revision": sha, "per_revision": True},
            )
        data = _parse_tool_data(result)
        assert isinstance(data, dict)
        assert isinstance(data["revisions"], list)
        assert len(data["revisions"]) == 1
        assert data["total"] == 1
        assert "revision" in data["revisions"][0]
        assert "diff" in data["revisions"][0]

    async def test_no_reference_raises_tool_error(self) -> None:
        """Calling get_diff without any reference raises ToolError."""
        from fastmcp.exceptions import ToolError

        server = make_server()
        with pytest.raises((ToolError, Exception)):
            async with Client(server) as client:
                await client.call_tool("get_diff", {"path": "alpha.md"})

    async def test_both_references_raises_tool_error(self, git_vault: Path) -> None:
        """Providing both since_revision and since_timestamp raises ToolError."""
        from fastmcp.exceptions import ToolError

        sha = self._first_sha(git_vault)
        server = make_server()
        with pytest.raises((ToolError, Exception)):
            async with Client(server) as client:
                await client.call_tool(
                    "get_diff",
                    {
                        "path": "alpha.md",
                        "since_revision": sha,
                        "since_timestamp": "2020-01-01T00:00:00",
                    },
                )

    async def test_invalid_sha_raises_tool_error(self) -> None:
        """An invalid SHA raises ToolError."""
        from fastmcp.exceptions import ToolError

        server = make_server()
        with pytest.raises((ToolError, Exception)):
            async with Client(server) as client:
                await client.call_tool(
                    "get_diff", {"path": "alpha.md", "since_revision": "not_valid!"}
                )

    async def test_per_commit_respects_limit(self, git_vault: Path) -> None:
        """get_diff tool honors the new `limit` kwarg in per_revision mode."""
        import subprocess

        # Add a third and fourth commit to alpha.md.
        for i in (3, 4):
            (git_vault / "alpha.md").write_text(f"# Alpha\n\nVersion {i}.\n")
            subprocess.run(
                ["git", "-C", str(git_vault), "add", "."],
                capture_output=True,
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(git_vault), "commit", "-m", f"edit v{i}"],
                capture_output=True,
                check=True,
            )
        sha = self._first_sha(git_vault)
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "get_diff",
                {
                    "path": "alpha.md",
                    "since_revision": sha,
                    "per_revision": True,
                    "limit": 2,
                },
            )
        data = _parse_tool_data(result)
        assert isinstance(data, dict)
        revisions = data["revisions"]
        assert len(revisions) == 2
        assert data["total"] == 2
        # Newest-first ordering: the two most recent commit messages.
        assert [c["message"] for c in revisions] == ["edit v4", "edit v3"]

    async def test_unknown_sha_is_a_refusal(self) -> None:
        """An unknown SHA is the caller's to fix, not a server fault (#1608)."""
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool_mcp(
                "get_diff", {"path": "alpha.md", "since_revision": "deadbeef"}
            )
        assert result.is_error
        assert "not a revision of this vault" in result.content[0].text  # type: ignore[union-attr]

    async def test_get_diff_envelope_wire_shape_per_commit_true(
        self, git_vault: Path
    ) -> None:
        """structured_content uses the `revisions` envelope, not FastMCP's
        synthetic `result` wrap key."""
        sha = self._first_sha(git_vault)
        server = make_server()
        async with Client(server) as client:
            result = await client.call_tool(
                "get_diff",
                {"path": "alpha.md", "since_revision": sha, "per_revision": True},
            )
        assert result.structured_content is not None
        assert "revisions" in result.structured_content
        assert "total" in result.structured_content
        # The whole point of the refactor: payload is self-describing on
        # the wire — no opaque `result` key from auto-wrapping a list.
        assert "result" not in result.structured_content

    async def test_get_diff_output_schema_not_auto_wrapped(self) -> None:
        """output_schema must not carry FastMCP's `x-fastmcp-wrap-result`
        marker — it appears only when FastMCP auto-wraps a list/primitive
        return under a synthetic `result` key; the dict envelope skips it."""
        server = make_server()
        async with Client(server) as client:
            tools = await client.list_tools()
        gd = next(t for t in tools if t.name == "get_diff")
        schema = gd.output_schema
        assert schema is not None
        assert schema.get("type") == "object"
        assert "x-fastmcp-wrap-result" not in schema
        # And no synthetic `result` key in any declared properties.
        assert "result" not in schema.get("properties", {})


async def test_search_tool_accepts_chunks_per_file_and_snippet_words(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The `search` MCP tool surfaces chunks_per_file and snippet_words."""
    # Multi-line bodies so the docs split (clears the 30-line short-doc bypass).
    long_body = (
        "# Top\n"
        + "\n".join(["world a"] * 12)
        + "\n## A\n"
        + "\n".join(["world a"] * 12)
        + "\n## B\n"
        + "\n".join(["world b"] * 12)
        + "\n## C\n"
        + "\n".join(["world c"] * 12)
        + "\n"
    )
    (tmp_path / "long.md").write_text(long_body, encoding="utf-8")
    (tmp_path / "short.md").write_text("# S\nworld\n", encoding="utf-8")

    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")

    server = make_server()
    async with Client(server) as client:
        await wait_for_mcp_writer_drain(client)
        result = await client.call_tool(
            "search",
            {
                "query": "world",
                "mode": "keyword",
                "chunks_per_file": 1,
                "snippet_words": 5,
                "limit": 10,
            },
        )
    results = _parse_tool_data(result)
    paths = [r["path"] for r in results]
    assert len(set(paths)) == len(paths)
    # GroupedResult shape: each result holds sections[].content; with
    # chunks_per_file=1 each result has exactly one section.
    for r in results:
        assert len(r["sections"]) == 1
        assert len((r["sections"][0]["content"] or "").split()) <= 8


async def test_read_tool_returns_only_named_section(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The `read` MCP tool accepts section= and returns only that chunk."""
    # 16 body lines per section: 2 heading + 16 + 2 heading + 16 + 1 = 37 lines
    # which is above the 30-line short-doc bypass so the doc splits into chunks.
    body = (
        "# A\n## One\n"
        + "\n".join(["first body"] * 16)
        + "\n## Two\n"
        + "\n".join(["second body"] * 16)
        + "\n"
    )
    (tmp_path / "a.md").write_text(body, encoding="utf-8")

    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")

    server = make_server()
    async with Client(server) as client:
        await wait_for_mcp_writer_drain(client)
        whole = await client.call_tool("read", {"path": "a.md"})
        assert "first body" in whole.data["content"]
        assert "second body" in whole.data["content"]

        partial = await client.call_tool("read", {"path": "a.md", "section": "One"})
        assert "first body" in partial.data["content"]
        assert "second body" not in partial.data["content"]

        with pytest.raises(Exception) as excinfo:
            await client.call_tool("read", {"path": "a.md", "section": "Nope"})
        assert "Nope" in str(excinfo.value)


class TestGitToolsUntilParam:
    """Tool-level tests for the `until` param on get_history (issue #340)."""

    @pytest.fixture(autouse=True)
    def _setup(self, _mcp_env_git: None) -> None:
        pass

    async def test_until_filter_passthrough(self) -> None:
        """The tool accepts `until` and scopes results accordingly."""
        # The existing fixture has two commits with real (recent) timestamps.
        # A far-future cutoff must include both; a far-past cutoff must exclude
        # both. This proves the `until` kwarg is plumbed through to git log.
        server = make_server()

        async with Client(server) as client:
            future = await client.call_tool(
                "get_history", {"until": "2099-01-01T00:00:00"}
            )
        future_data = _parse_tool_data(future)
        assert len(future_data["revisions"]) == 2
        assert future_data["total"] == 2

        async with Client(server) as client:
            past = await client.call_tool(
                "get_history", {"until": "2000-01-01T00:00:00"}
            )
        past_data = _parse_tool_data(past)
        assert past_data["revisions"] == []
        assert past_data["total"] == 0


class TestReadAtRevisionTool:
    """`read(revision=...)` and the breadcrumb that points a caller at it (#1137)."""

    @pytest.fixture(autouse=True)
    def _setup(self, _mcp_env_git: None) -> None:
        pass

    async def test_reads_the_note_as_it_was(self) -> None:
        """A revision from get_history is one read accepts."""
        server = make_server()
        async with Client(server) as client:
            history = _parse_tool_data(
                await client.call_tool("get_history", {"path": "alpha.md"})
            )
            first = history["revisions"][-1]["revision"]
            result = _parse_tool_data(
                await client.call_tool("read", {"path": "alpha.md", "revision": first})
            )
        assert result["content"] == "# Alpha\n\nVersion 1.\n"
        assert result["historical_path"] == "alpha.md"
        assert result["revision"] == first
        # Neither field describes the note at that revision, and an etag from
        # here fed back as if_match would assert a read never made.
        assert "etag" not in result
        assert "modified_at" not in result

    async def test_overwrite_names_the_replaced_revision(self) -> None:
        """The write result carries the route back to what it replaced."""
        server = make_server()
        async with Client(server) as client:
            current = _parse_tool_data(
                await client.call_tool("read", {"path": "alpha.md"})
            )
            written = _parse_tool_data(
                await client.call_tool(
                    "write",
                    {
                        "path": "alpha.md",
                        "content": "# Alpha\n\nClobbered.\n",
                        "if_match": current["etag"],
                    },
                )
            )
            assert written["created"] is False
            recovered = _parse_tool_data(
                await client.call_tool(
                    "read",
                    {"path": "alpha.md", "revision": written["previous_revision"]},
                )
            )
        assert recovered["content"] == "# Alpha\n\nVersion 2.\n"

    async def test_created_note_carries_no_breadcrumb_key(self) -> None:
        """Absent, not null: a create replaced nothing."""
        server = make_server()
        async with Client(server) as client:
            written = _parse_tool_data(
                await client.call_tool(
                    "write", {"path": "brand-new.md", "content": "# New\n"}
                )
            )
        assert written["created"] is True
        assert "previous_revision" not in written

    async def test_append_result_is_unchanged(self) -> None:
        """`append` shares the result type but never sets the field."""
        server = make_server()
        async with Client(server) as client:
            appended = _parse_tool_data(
                await client.call_tool(
                    "append", {"path": "alpha.md", "content": "more\n"}
                )
            )
        assert "previous_revision" not in appended

    async def test_attachment_path_is_refused(self) -> None:
        """A revision read returns text; attachment content at one is binary."""
        server = make_server()
        async with Client(server) as client:
            with pytest.raises(ToolError, match="markdown notes"):
                await client.call_tool(
                    "read", {"path": "assets/x.png", "revision": "a" * 40}
                )

    async def test_reused_name_is_refused_through_the_tool(
        self, git_vault: Path
    ) -> None:
        """The refusal reaches the client as an error, not another note's text."""
        import subprocess

        server = make_server()
        async with Client(server) as client:
            history = _parse_tool_data(
                await client.call_tool("get_history", {"path": "alpha.md"})
            )
            first = history["revisions"][-1]["revision"]
            vault = git_vault
            for args in (
                ["mv", "alpha.md", "beta.md"],
                ["commit", "-m", "rename: alpha.md"],
            ):
                subprocess.run(
                    ["git", "-C", str(vault), *args], capture_output=True, check=True
                )
            (vault / "alpha.md").write_text("# Alpha\n\nA different note.\n")
            # Keep this fixture commit scoped to the recreated note.
            for args in (["add", "alpha.md"], ["commit", "-m", "write: alpha.md"]):
                subprocess.run(
                    ["git", "-C", str(vault), *args], capture_output=True, check=True
                )

            with pytest.raises(ToolError, match="did not exist at that revision"):
                await client.call_tool("read", {"path": "alpha.md", "revision": first})


class TestIndexStaleSignal:
    """Tests for the writer-state staleness signal carried in ``_meta``.

    Index-querying read tools surface freshness out-of-band as
    ``result.meta["index_stale"]`` rather than wrapping the payload in a
    ``{stale, data}`` envelope (#534, #641, #645).
    """

    @pytest.fixture
    def _mcp_env_linked(
        self, _clear_env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Create a vault with interlinked notes for B3 tool stale-signal tests."""
        vault = tmp_path / "vault"
        vault.mkdir()
        (vault / "index.md").write_text(
            "# Index\n\nSee [Topic](notes/topic.md) and [Ghost](ghost.md).\n",
            encoding="utf-8",
        )
        (vault / "notes").mkdir()
        (vault / "notes" / "topic.md").write_text(
            "# Topic\n\nBack to [Index](../index.md).\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault))
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_READ_ONLY", raising=False)

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_stale_true_when_writer_has_pending_dirty_paths(
        self,
    ) -> None:
        from markdown_vault_mcp.domain import get_vault_singleton

        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            # Make the writer non-idle by marking a path dirty directly
            # on the writer (no submit, so no in-flight job, just a
            # non-empty dirty-paths set — that alone should set stale=True).
            col = get_vault_singleton()
            col._coordinator.writer.mark_dirty(["sentinel.md"])
            try:
                result = await client.call_tool(
                    "get_backlinks", {"path": "notes/topic.md"}
                )
            finally:
                # Clear the sentinel so subsequent tests are not affected
                # by leaked dirty-set state.
                col._coordinator.writer.drain_dirty_paths()
        assert _meta_stale(result) is True
        # The data is still returned despite index_stale=True.
        assert isinstance(_parse_tool_data(result), list)

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_wait_for_pending_writes_clears_stale_when_writer_idle(
        self,
    ) -> None:
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "get_backlinks",
                {"path": "notes/topic.md", "wait_for_pending_writes": True},
            )
        assert _meta_stale(result) is False

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_wait_for_pending_writes_timeout_reports_stale_true(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from markdown_vault_mcp.domain import get_vault_singleton

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_DRAIN_TIMEOUT_S", "0.05")
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            col = get_vault_singleton()
            col._coordinator.writer.mark_dirty(["sentinel.md"])
            try:
                result = await client.call_tool(
                    "get_backlinks",
                    {"path": "notes/topic.md", "wait_for_pending_writes": True},
                )
            finally:
                col._coordinator.writer.drain_dirty_paths()
        assert _meta_stale(result) is True
        assert isinstance(_parse_tool_data(result), list)

    @pytest.mark.usefixtures("_mcp_env_linked")
    async def test_stale_true_when_generation_advances(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A write that completes inside the read window (write_generation
        advances while the writer is idle at entry and exit, and no
        wait_for_pending_writes is requested) flips index_stale True via the middle
        observation point — the only one the dirty-path tests cannot exercise
        because a non-empty dirty set short-circuits the OR on is_drained."""
        import itertools

        from markdown_vault_mcp.domain import get_vault_singleton

        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            col = get_vault_singleton()
            # Drained writer + no wait ⇒ observations 1 and 3 are both False;
            # advancing the generation counter on every read makes gen_before
            # differ from the post-read snapshot, so only observation 2 decides.
            counter = itertools.count()
            monkeypatch.setattr(col.index, "write_generation", lambda: next(counter))
            result = await client.call_tool("get_backlinks", {"path": "notes/topic.md"})
        assert _meta_stale(result) is True

    @pytest.mark.usefixtures("_mcp_env_linked")
    @pytest.mark.parametrize(
        ("tool_name", "tool_args", "expected_type"),
        [
            ("search", {"query": "topic"}, list),
            ("list_documents", {}, list),
            ("list_folders", {}, list),
            ("list_tags", {"field": "tags"}, list),
            ("stats", {}, dict),
            ("get_recent", {}, list),
            ("get_broken_links", {}, list),
            ("get_orphan_notes", {}, list),
            ("get_most_linked", {}, list),
            ("get_backlinks", {"path": "notes/topic.md"}, list),
            ("get_outlinks", {"path": "notes/topic.md"}, list),
            ("get_context", {"path": "notes/topic.md"}, dict),
            (
                "get_connection_path",
                {"source": "notes/topic.md", "target": "index.md"},
                dict,
            ),
            ("get_toc", {"path": "notes/topic.md"}, list),
            ("get_toc", {"path": "notes"}, dict),
        ],
    )
    async def test_index_stale_true_uniform_across_index_tools(
        self,
        tool_name: str,
        tool_args: dict[str, str],
        expected_type: type,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Every index-querying tool independently surfaces index_stale in
        ``_meta``; catch copy-paste regressions across the whole set."""
        from markdown_vault_mcp.domain import get_vault_singleton

        # list_tags lists only an indexed field (#1599).
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEXED_FIELDS", "tags")
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            col = get_vault_singleton()
            col._coordinator.writer.mark_dirty(["sentinel.md"])
            try:
                result = await client.call_tool(tool_name, tool_args)
            finally:
                col._coordinator.writer.drain_dirty_paths()
        assert _meta_stale(result) is True
        # The bare payload is still delivered (correct top-level type, never a
        # {stale, data} envelope) alongside the staleness signal.
        data = _parse_tool_data(result)
        assert isinstance(data, expected_type)
        assert not (isinstance(data, dict) and "stale" in data and "data" in data)


# ---------------------------------------------------------------------------
# wait_for_pending_writes + _meta staleness on search and B2 tools (#641, #645)
# ---------------------------------------------------------------------------


class TestWaitForDrainDirect:
    """search and B2 tools accept wait_for_pending_writes and return BARE data, with
    freshness surfaced out-of-band via ``result.meta["index_stale"]`` rather
    than a ``{stale, data}`` envelope (#641, #645)."""

    @pytest.mark.usefixtures("_mcp_env")
    async def test_search_wait_for_pending_writes_returns_bare_list_fresh(self) -> None:
        """search returns a bare list; drained writer ⇒ index_stale False."""
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "search", {"query": "simple", "wait_for_pending_writes": True}
            )
        data = _parse_tool_data(result)
        assert isinstance(data, list)
        # Payload is NOT wrapped in a stale/data envelope.
        assert not (isinstance(data, dict) and "stale" in data and "data" in data)
        assert _meta_stale(result) is False

    @pytest.mark.usefixtures("_mcp_env_with_fields")
    @pytest.mark.parametrize(
        ("tool_name", "tool_args", "expected_type"),
        [
            ("list_documents", {}, list),
            ("list_folders", {}, list),
            ("list_tags", {}, list),
            ("stats", {}, dict),
            ("get_recent", {}, list),
            ("get_broken_links", {}, list),
            ("get_orphan_notes", {}, list),
            ("get_most_linked", {}, list),
        ],
    )
    async def test_b2_tools_bare_data_and_meta_fresh(
        self, tool_name: str, tool_args: dict[str, Any], expected_type: type
    ) -> None:
        """B2 tools return bare data + index_stale=False on the drained path.

        The positive ``isinstance(data, expected_type)`` check pins the bare
        shape: it would fail if a list payload regressed to the FastMCP
        ``{"result": [...]}`` wrapper not being unwrapped (a dict, not a list).
        """
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                tool_name, {**tool_args, "wait_for_pending_writes": True}
            )
        data = _parse_tool_data(result)
        assert isinstance(data, expected_type)
        # Bare payload, never a {stale, data} envelope.
        assert not (isinstance(data, dict) and "stale" in data and "data" in data)
        assert _meta_stale(result) is False


class TestResourceStaleSignal:
    """MCP resources surface index freshness in the response ``_meta`` field
    while keeping their contents a bare JSON document (#645)."""

    @pytest.mark.usefixtures("_mcp_env_with_fields")
    @pytest.mark.parametrize(
        "uri",
        [
            "config://vault",
            "stats://vault",
            "tags://vault",
            "tags://vault/tags",
            "folders://vault",
            "recent://vault",
            "toc://vault/simple.md",
        ],
    )
    async def test_resource_meta_index_stale_false_when_drained(self, uri: str) -> None:
        """On a drained index every resource reports index_stale=False in _meta
        and still returns parseable JSON contents."""
        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.read_resource_mcp(uri)
        assert result.meta is not None
        assert result.meta.get("index_stale") is False
        # Contents stay a bare JSON document — no envelope — and the declared
        # application/json MIME type survives the ResourceResult wrapping.
        assert result.contents[0].mime_type == "application/json"
        json.loads(result.contents[0].text)

    @pytest.mark.parametrize(
        ("uri", "says"),
        [
            ("similar://vault/simple.md", "needs embeddings"),
            ("tags://vault/author", "not indexed"),
            ("toc://vault/missing.md", "missing.md"),
        ],
    )
    @pytest.mark.usefixtures("_mcp_env")
    async def test_resource_request_errors_log_at_info(
        self, uri: str, says: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A URI the reader must change is refused without an ERROR (#1599)."""
        server = make_server()
        with caplog.at_level(logging.INFO):
            async with Client(server) as client:
                await wait_for_mcp_writer_drain(client)
                with pytest.raises(MCPError, match=says):
                    await client.read_resource_mcp(uri)
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    @pytest.mark.usefixtures("_mcp_env")
    async def test_resource_meta_index_stale_true_when_writer_dirty(self) -> None:
        """A non-idle writer flips index_stale True in the resource _meta."""
        from markdown_vault_mcp.domain import get_vault_singleton

        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            col = get_vault_singleton()
            col._coordinator.writer.mark_dirty(["sentinel.md"])
            try:
                result = await client.read_resource_mcp("stats://vault")
            finally:
                col._coordinator.writer.drain_dirty_paths()
        assert result.meta is not None
        assert result.meta.get("index_stale") is True

    @pytest.mark.usefixtures("_mcp_env")
    async def test_resource_index_stale_true_when_generation_advances(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A write that completes inside the read window (write_generation
        advances while the writer is idle at entry and exit) flips index_stale
        True via the generation-counter observation point — the resource case."""
        import itertools

        from markdown_vault_mcp.domain import get_vault_singleton

        server = make_server()
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            col = get_vault_singleton()
            # Writer stays drained (is_drained True); advancing the generation
            # counter on every read makes gen_before != the post-read snapshot,
            # isolating the middle observation point.
            counter = itertools.count()
            monkeypatch.setattr(col.index, "write_generation", lambda: next(counter))
            result = await client.read_resource_mcp("stats://vault")
        assert result.meta is not None
        assert result.meta.get("index_stale") is True


# ---------------------------------------------------------------------------
# Transfer tools transport gating
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_mcp_env_writable")
async def test_transfer_tools_present_on_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """The transfer tools register on HTTP transport with base_url set.

    register_transfer_routes (``_transfer_links``) needs a public base URL (to build link
    URLs) and a KV backend for the token store; an in-memory backend keeps the
    test off the default on-disk state dir.
    """
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://example.test")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_KV_STORE_URL", "memory://")
    server = make_server(transport="http")
    async with Client(server) as client:
        names = {t.name for t in await client.list_tools()}
    assert "create_download_link" in names
    assert "create_upload_link" in names


@pytest.mark.usefixtures("_mcp_env_writable")
async def test_transfer_tools_absent_on_stdio() -> None:
    """The transfer tools are not registered on stdio transport."""
    server = make_server(transport="stdio")
    async with Client(server) as client:
        names = {t.name for t in await client.list_tools()}
    assert "create_download_link" not in names
    assert "create_upload_link" not in names


@pytest.mark.usefixtures("_mcp_env_readonly")
async def test_transfer_download_present_upload_hidden_in_readonly(
    monkeypatch: pytest.MonkeyPatch,
):
    """In read-only mode the download link tool stays visible; upload is hidden.

    create_upload_link carries the ``write`` tag, so the read-only
    ``mcp.disable(tags={"write"})`` pass hides it while download remains.
    """
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_BASE_URL", "https://example.test")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_KV_STORE_URL", "memory://")
    from tests.server_factory import make_server

    server = make_server(transport="http")
    async with Client(server) as client:
        names = {t.name for t in await client.list_tools()}
    assert "create_download_link" in names
    assert "create_upload_link" not in names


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
