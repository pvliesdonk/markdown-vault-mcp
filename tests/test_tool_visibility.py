"""Operator tool visibility and the tool-name enumerations (#2278).

Ported from fastmcp-pvl-core v10.2.0 ``tests/test_visibility.py``, with the
``_index_tools_by_name`` cases from its ``tests/test_icons_internal_helpers.py``.
"""

from __future__ import annotations

import asyncio
import logging
import re
import tomllib
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools.base import Tool

from markdown_vault_mcp._tool_visibility import (
    RENAMED_TOOLS,
    _index_tools_by_name,
    apply_tool_visibility,
    effective_tool_names,
    registered_tool_names,
)
from markdown_vault_mcp.config_sections.server import ServerConfig
from markdown_vault_mcp.exceptions import ConfigurationError
from markdown_vault_mcp.server import make_server

_REPO = Path(__file__).resolve().parent.parent
_PREFIX = "MARKDOWN_VAULT_MCP_"
_LOGGER = "markdown_vault_mcp._tool_visibility"


def build_server() -> FastMCP:
    mcp = FastMCP("t")

    @mcp.tool
    def alpha() -> str:
        return "a"

    @mcp.tool
    def beta() -> str:
        return "b"

    @mcp.tool
    def gamma() -> str:
        return "g"

    @mcp.resource("res://thing")
    def thing() -> str:
        return "r"

    @mcp.prompt
    def hello() -> str:
        return "p"

    return mcp


async def visible_tools(mcp: FastMCP) -> list[str]:
    async with Client(mcp) as client:
        return sorted(t.name for t in await client.list_tools())


def visible_tools_sync(mcp: FastMCP) -> list[str]:
    """List through a real client outside an already-running event loop."""
    return asyncio.run(visible_tools(mcp))


class TestDenylist:
    async def test_denied_tools_hidden_from_listing(self):
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig(tools_deny=("beta", "gamma")))
        assert await visible_tools(mcp) == ["alpha"]

    async def test_denied_tool_cannot_be_called(self):
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig(tools_deny=("beta",)))
        async with Client(mcp) as client:
            with pytest.raises(ToolError):
                await client.call_tool("beta", {})

    async def test_other_component_types_untouched(self):
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig(tools_deny=("beta",)))
        async with Client(mcp) as client:
            assert [str(r.uri) for r in await client.list_resources()] == [
                "res://thing"
            ]
            assert [p.name for p in await client.list_prompts()] == ["hello"]

    async def test_unknown_names_hide_nothing(self):
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig(tools_deny=("nonexistent",)))
        assert await visible_tools(mcp) == ["alpha", "beta", "gamma"]

    async def test_covers_tools_registered_after_the_call(self):
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig(tools_deny=("late",)))

        @mcp.tool
        def late() -> str:
            return "x"

        assert await visible_tools(mcp) == ["alpha", "beta", "gamma"]


class TestAllowlist:
    async def test_only_allowed_tools_exposed(self):
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig(tools_allow=("alpha", "gamma")))
        assert await visible_tools(mcp) == ["alpha", "gamma"]

    async def test_unlisted_tool_cannot_be_called(self):
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig(tools_allow=("alpha",)))
        async with Client(mcp) as client:
            with pytest.raises(ToolError):
                await client.call_tool("beta", {})

    async def test_other_component_types_untouched(self):
        """The allowlist must not fall back to fastmcp's ``only=True`` mode,
        which allowlists across *all* component types and would hide every
        resource and prompt."""
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig(tools_allow=("alpha",)))
        async with Client(mcp) as client:
            assert [str(r.uri) for r in await client.list_resources()] == [
                "res://thing"
            ]
            assert [p.name for p in await client.list_prompts()] == ["hello"]

    async def test_covers_tools_registered_after_the_call(self):
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig(tools_allow=("alpha",)))

        @mcp.tool
        def late() -> str:
            return "x"

        assert await visible_tools(mcp) == ["alpha"]

    async def test_unknown_names_yield_empty_tool_list(self):
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig(tools_allow=("nonexistent",)))
        assert await visible_tools(mcp) == []


class TestZeroMatchWarning:
    """A fully unmatched allowlist is a silent total tool outage; it must
    warn. These tests are deliberately sync — the diagnostic runs the async
    listing path in a private event loop, which requires no loop running."""

    def test_fully_unmatched_allowlist_warns(self, caplog: pytest.LogCaptureFixture):
        mcp = build_server()
        with caplog.at_level(
            logging.WARNING, logger="markdown_vault_mcp._tool_visibility"
        ):
            apply_tool_visibility(mcp, ServerConfig(tools_allow=("serach",)))
        assert "exposes ZERO tools" in caplog.text
        assert "serach" in caplog.text

    def test_matching_allowlist_does_not_warn(self, caplog: pytest.LogCaptureFixture):
        mcp = build_server()
        with caplog.at_level(
            logging.WARNING, logger="markdown_vault_mcp._tool_visibility"
        ):
            apply_tool_visibility(mcp, ServerConfig(tools_allow=("alpha",)))
        assert "ZERO tools" not in caplog.text

    def test_partially_matching_allowlist_does_not_warn(
        self, caplog: pytest.LogCaptureFixture
    ):
        """A partial mismatch is not the zero-tools outage."""
        mcp = build_server()
        with caplog.at_level(
            logging.WARNING, logger="markdown_vault_mcp._tool_visibility"
        ):
            apply_tool_visibility(
                mcp, ServerConfig(tools_allow=("alpha", "nonexistent"))
            )
        assert "ZERO tools" not in caplog.text

    async def test_check_is_skipped_inside_a_running_loop(
        self, caplog: pytest.LogCaptureFixture
    ):
        """Inside a running event loop the diagnostic cannot run the async
        listing path synchronously, so it is skipped — no warning, no error,
        and the filtering itself still applies."""
        mcp = build_server()
        with caplog.at_level(
            logging.WARNING, logger="markdown_vault_mcp._tool_visibility"
        ):
            apply_tool_visibility(mcp, ServerConfig(tools_allow=("serach",)))
        assert "ZERO tools" not in caplog.text
        assert await visible_tools(mcp) == []


def unmatched_records(caplog: pytest.LogCaptureFixture) -> list[tuple[object, ...]]:
    """Each unmatched-entry warning as (event, names, renamed, detail)."""
    found: list[tuple[object, ...]] = []
    for record in caplog.records:
        event, _, fields = str(record.msg).partition(" ")
        if event.endswith("_unmatched"):
            assert record.levelno == logging.WARNING
            assert isinstance(record.args, tuple)
            found.append((event, *record.args, fields.rsplit("detail=", 1)[1]))
    return found


class TestUnmatchedEntries:
    """An entry naming no tool is reported once per list (#2801)."""

    def test_deny_names_the_entry_that_hides_nothing(
        self, caplog: pytest.LogCaptureFixture
    ):
        mcp = build_server()
        with caplog.at_level(logging.INFO, logger=_LOGGER):
            apply_tool_visibility(mcp, ServerConfig(tools_deny=("gama", "alpha")))
        assert unmatched_records(caplog) == [
            ("tool_denylist_unmatched", "gama", "none", "hides_no_tool")
        ]
        assert "tool_denylist_active names=alpha, gama" in caplog.text
        assert visible_tools_sync(mcp) == ["beta", "gamma"]

    def test_several_unmatched_entries_share_one_sorted_warning(
        self, caplog: pytest.LogCaptureFixture
    ):
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            apply_tool_visibility(
                build_server(), ServerConfig(tools_deny=("zeta", "beta", "eta"))
            )
        assert unmatched_records(caplog) == [
            ("tool_denylist_unmatched", "eta, zeta", "none", "hides_no_tool")
        ]

    def test_a_renamed_tool_is_named_and_not_remapped(
        self, caplog: pytest.LogCaptureFixture
    ):
        mcp = build_server()

        @mcp.tool
        def sync_now() -> str:
            return "s"

        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            apply_tool_visibility(mcp, ServerConfig(tools_deny=("git_sync", "nope")))
        assert unmatched_records(caplog) == [
            (
                "tool_denylist_unmatched",
                "git_sync, nope",
                "git_sync->sync_now",
                "hides_no_tool",
            )
        ]
        assert "sync_now" in visible_tools_sync(mcp)

    def test_allow_names_the_entry_that_offers_nothing(
        self, caplog: pytest.LogCaptureFixture
    ):
        mcp = build_server()
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            apply_tool_visibility(mcp, ServerConfig(tools_allow=("alpha", "git_sync")))
        assert unmatched_records(caplog) == [
            (
                "tool_allowlist_unmatched",
                "git_sync",
                "git_sync->sync_now",
                "offers_no_tool",
            )
        ]
        assert visible_tools_sync(mcp) == ["alpha"]

    @pytest.mark.parametrize("field", ["tools_allow", "tools_deny"])
    def test_matching_entries_log_no_warning(
        self, field: str, caplog: pytest.LogCaptureFixture
    ):
        config = ServerConfig(**{field: ("alpha", "beta")})
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            apply_tool_visibility(build_server(), config)
        assert caplog.records == []

    @pytest.mark.parametrize("field", ["tools_allow", "tools_deny"])
    def test_a_tool_registered_elsewhere_is_not_unmatched(
        self, field: str, caplog: pytest.LogCaptureFixture
    ):
        config = ServerConfig(**{field: ("alpha", "elsewhere")})
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            apply_tool_visibility(build_server(), config, {"elsewhere"})
        assert caplog.records == []

    async def test_reported_inside_a_running_loop(
        self, caplog: pytest.LogCaptureFixture
    ):
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            apply_tool_visibility(build_server(), ServerConfig(tools_deny=("gama",)))
        assert [r[1] for r in unmatched_records(caplog)] == ["gama"]

    def test_the_rename_table_maps_no_name_onto_a_renamed_one(self):
        assert RENAMED_TOOLS == {"git_sync": "sync_now"}
        assert not set(RENAMED_TOOLS) & set(RENAMED_TOOLS.values())


class TestAllowlistNarrows:
    """The allow-list never offers a tool an earlier pass hid (#2801)."""

    def tagged_server(self) -> FastMCP:
        mcp = build_server()

        @mcp.tool(tags={"off"})
        def hidden() -> str:
            return "h"

        mcp.disable(tags={"off"})
        return mcp

    async def test_a_tag_disabled_tool_stays_hidden_when_listed(self):
        mcp = self.tagged_server()
        apply_tool_visibility(mcp, ServerConfig(tools_allow=("alpha", "hidden")))
        assert await visible_tools(mcp) == ["alpha"]
        async with Client(mcp) as client:
            with pytest.raises(ToolError):
                await client.call_tool("hidden", {})

    def test_a_hidden_tool_is_a_tool_and_is_not_reported(
        self, caplog: pytest.LogCaptureFixture
    ):
        config = ServerConfig(tools_allow=("alpha", "hidden"))
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            apply_tool_visibility(self.tagged_server(), config)
        assert caplog.records == []

    async def test_a_listed_tool_can_be_called(self):
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig(tools_allow=("alpha",)))
        async with Client(mcp) as client:
            assert (await client.call_tool("alpha", {})).data == "a"


def reference_tool_names() -> set[str]:
    """Every tool the generated reference documents, from its page headings."""
    names: set[str] = set()
    for page in (_REPO / "docs" / "reference" / "tools").glob("*.md"):
        names.update(re.findall(r"^## `(\w+)`$", page.read_text("utf-8"), re.M))
    return names


def narrow_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """The configuration that registers and offers the fewest tools (stdio)."""
    for name, value in (
        ("READ_ONLY", "true"),
        ("OKF_MODE", "off"),
        ("OKF_VERIFY", "off"),
        ("DISABLE_APPS_UI", "true"),
    ):
        monkeypatch.setenv(_PREFIX + name, value)


@pytest.mark.usefixtures("_mcp_env")
class TestServerLists:
    """The lists on the real server: its whole tool set, and its own hiding."""

    def test_reference_is_every_tool_the_widest_configuration_registers(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """The oracle is complete: the reference generator's configuration
        registers exactly the tools the generated reference documents."""
        pyproject = tomllib.loads((_REPO / "pyproject.toml").read_text("utf-8"))
        for name, value in pyproject["tool"]["docs-reference"]["env"].items():
            monkeypatch.setenv(name, value)
        server = make_server(transport="http", configure_logging=False)
        assert registered_tool_names(server) == reference_tool_names()

    @pytest.mark.parametrize("field", ["TOOLS_ALLOW", "TOOLS_DENY"])
    def test_every_documented_tool_matches_in_the_narrowest_configuration(
        self,
        field: str,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ):
        narrow_env(monkeypatch)
        documented = reference_tool_names()
        monkeypatch.setenv(_PREFIX + field, ",".join(sorted(documented)))
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            server = make_server(configure_logging=False)
        assert unmatched_records(caplog) == []
        # The configuration really is narrower: these names matched without
        # being registered here.
        assert documented - registered_tool_names(server) == {
            "create_download_link",
            "create_upload_link",
            "sync_now",
        }

    def test_the_old_sync_tool_name_is_reported_on_an_unmanaged_vault(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ):
        monkeypatch.setenv(_PREFIX + "TOOLS_DENY", "git_sync,sync_now,serach")
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            make_server(configure_logging=False)
        assert unmatched_records(caplog) == [
            (
                "tool_denylist_unmatched",
                "git_sync, serach",
                "git_sync->sync_now",
                "hides_no_tool",
            )
        ]

    @pytest.mark.parametrize(
        ("setting", "value", "tool"),
        [
            ("READ_ONLY", "true", "write"),
            ("READ_ONLY", "true", "okf_verify"),
            ("DISABLE_APPS_UI", "true", "browse_vault"),
            ("OKF_MODE", "off", "okf_validate"),
            ("OKF_VERIFY", "off", "okf_verify"),
            # No summarize backend and no managed remote are the defaults.
            ("READ_ONLY", "false", "summarize"),
            ("READ_ONLY", "false", "sync_now"),
        ],
    )
    def test_allow_list_does_not_offer_a_tool_the_server_hid(
        self,
        setting: str,
        value: str,
        tool: str,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ):
        monkeypatch.setenv(_PREFIX + setting, value)
        unlisted = make_server(configure_logging=False)
        assert tool not in effective_tool_names(unlisted, ServerConfig())
        monkeypatch.setenv(_PREFIX + "TOOLS_ALLOW", f"read,{tool}")
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            server = make_server(configure_logging=False)
        assert effective_tool_names(server, ServerConfig()) == {"read"}
        assert unmatched_records(caplog) == []


class TestGuards:
    async def test_neither_list_set_is_a_noop(self):
        mcp = build_server()
        apply_tool_visibility(mcp, ServerConfig())
        assert await visible_tools(mcp) == ["alpha", "beta", "gamma"]

    def test_both_lists_set_raises(self):
        mcp = build_server()
        with pytest.raises(ConfigurationError, match="at most one"):
            apply_tool_visibility(
                mcp, ServerConfig(tools_allow=("alpha",), tools_deny=("beta",))
            )


class TestEffectiveToolNames:
    """FastMCP listing is the synchronous finalizer's visibility oracle."""

    def test_no_filter_exposes_all(self):
        mcp = build_server()
        cfg = ServerConfig()
        apply_tool_visibility(mcp, cfg)
        assert effective_tool_names(mcp, cfg) == frozenset(visible_tools_sync(mcp))

    def test_denylist(self):
        mcp = build_server()
        cfg = ServerConfig(tools_deny=("beta", "nonexistent"))
        apply_tool_visibility(mcp, cfg)
        assert (
            effective_tool_names(mcp, cfg)
            == frozenset(visible_tools_sync(mcp))
            == {"alpha", "gamma"}
        )

    def test_allowlist(self):
        mcp = build_server()
        cfg = ServerConfig(tools_allow=("gamma", "nonexistent"))
        apply_tool_visibility(mcp, cfg)
        assert (
            effective_tool_names(mcp, cfg)
            == frozenset(visible_tools_sync(mcp))
            == {"gamma"}
        )

    def test_both_set_raises_like_apply(self):
        server = build_server()
        server_config = ServerConfig(tools_allow=("a",), tools_deny=("b",))
        with pytest.raises(ConfigurationError):
            effective_tool_names(server, server_config)

    def test_tag_disable_uses_fastmcp_effective_visibility(self):
        mcp = build_server()
        mcp.disable(tags={"hidden"}, components={"tool"})

        @mcp.tool(tags={"hidden"})
        def hidden() -> str:
            return "hidden"

        assert (
            effective_tool_names(mcp, ServerConfig())
            == frozenset(visible_tools_sync(mcp))
            == {"alpha", "beta", "gamma"}
        )

    def test_later_transform_overrides_earlier_transform(self):
        mcp = build_server()
        mcp.disable(names={"beta"}, components={"tool"})
        mcp.enable(names={"beta"}, components={"tool"})
        assert (
            effective_tool_names(mcp, ServerConfig())
            == frozenset(visible_tools_sync(mcp))
            == {"alpha", "beta", "gamma"}
        )

    def test_key_disable_uses_fastmcp_effective_visibility(self):
        mcp = build_server()
        beta_key = next(
            tool.key for tool in asyncio.run(mcp.list_tools()) if tool.name == "beta"
        )
        mcp.disable(keys={beta_key})
        assert (
            effective_tool_names(mcp, ServerConfig())
            == frozenset(visible_tools_sync(mcp))
            == {"alpha", "gamma"}
        )

    def test_mounted_namespaced_tools_are_included(self):
        child = FastMCP("child")

        @child.tool
        def mounted() -> str:
            return "mounted"

        mcp = build_server()
        mcp.mount(child, namespace="child")
        assert (
            effective_tool_names(mcp, ServerConfig())
            == frozenset(visible_tools_sync(mcp))
            == {"alpha", "beta", "child_mounted", "gamma"}
        )

    async def test_active_event_loop_is_rejected(self):
        server = build_server()
        server_config = ServerConfig()
        with pytest.raises(RuntimeError, match="synchronous server construction"):
            effective_tool_names(server, server_config)


class TestRegisteredToolNames:
    """The pre-visibility set that tells "hidden" and "never registered" apart."""

    def test_lists_every_tool_regardless_of_visibility_config(self):
        mcp = build_server()
        cfg = ServerConfig(tools_deny=("beta",))
        apply_tool_visibility(mcp, cfg)
        assert registered_tool_names(mcp) == {"alpha", "beta", "gamma"}

    def test_exposed_is_a_subset(self):
        mcp = build_server()
        cfg = ServerConfig(tools_allow=("gamma",))
        apply_tool_visibility(mcp, cfg)
        registered = registered_tool_names(mcp)
        assert effective_tool_names(mcp, cfg) < registered
        assert "beta" in registered


def _make_mcp_with_tool(tool_name: str = "ping") -> FastMCP:
    mcp = FastMCP("t")

    @mcp.tool(name=tool_name)
    def _ping() -> str:
        return "pong"

    return mcp


def test_index_single_tool() -> None:
    mcp = _make_mcp_with_tool("ping")
    index = _index_tools_by_name(mcp)
    assert index["ping"][0].name == "ping"
    assert len(index["ping"]) == 1


def test_index_multiple_tools() -> None:
    mcp = FastMCP("t")

    @mcp.tool(name="alpha")
    def _alpha() -> str:
        return "a"

    @mcp.tool(name="beta")
    def _beta() -> str:
        return "b"

    index = _index_tools_by_name(mcp)
    assert {"alpha", "beta"} <= set(index)


def test_index_groups_multiple_versions_under_one_name() -> None:
    # The dict[str, list[Tool]] return type exists for exactly this case:
    # one tool name registered at multiple versions must accumulate into a
    # list, not overwrite. Mimic a second version by injecting another
    # same-named component under a distinct store key.
    mcp = _make_mcp_with_tool("ping")

    def _ping_v2() -> str:
        return "pong2"

    mcp.local_provider._components["tool:ping@v2"] = Tool.from_function(
        _ping_v2, name="ping"
    )

    index = _index_tools_by_name(mcp)
    assert len(index["ping"]) == 2
    assert all(tool.name == "ping" for tool in index["ping"])


def test_index_unknown_tool_absent() -> None:
    index = _index_tools_by_name(_make_mcp_with_tool("ping"))
    assert "ghost" not in index


def test_index_raises_runtime_error_on_api_change() -> None:
    # Mirror the documented failure mode: ``local_provider`` is present but
    # ``_components`` is gone (a rename), so the AttributeError fires at the
    # ``._components`` access the guard describes — not at ``.local_provider``.
    class _FakeProvider:
        pass  # no _components attribute

    class _FakeMCP:
        local_provider = _FakeProvider()

    fake_mcp = _FakeMCP()
    with pytest.raises(RuntimeError, match="FastMCP internal API changed"):
        _index_tools_by_name(fake_mcp)  # type: ignore[arg-type]
