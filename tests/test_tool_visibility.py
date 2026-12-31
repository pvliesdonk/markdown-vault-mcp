"""The operator's lists of tools, and which tools the server says it has (#2278).

That the environment sets the lists is in ``test_server_config.py``, and which
setting of the server hides which tools in ``test_tool_surface.py``.
"""

from __future__ import annotations

import logging
import re
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from fastmcp.server.transforms import Transform

from markdown_vault_core.exceptions import ConfigurationError
from markdown_vault_mcp._tool_visibility import (
    RENAMED_TOOLS,
    _index_tools_by_name,
    apply_tool_visibility,
    effective_tool_names,
    registered_tool_names,
    withdraw_tools_tagged,
)
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.server import ServerConfig
from markdown_vault_mcp.server import make_server

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fastmcp.tools import Tool

ROOT = Path(__file__).resolve().parent.parent
LOGGER = "markdown_vault_mcp._tool_visibility"


def _add(mcp: FastMCP, *names: str, **options: Any) -> None:
    async def answer() -> str:
        return "an answer"

    for name in names:
        mcp.tool(name=name, **options)(answer)


@pytest.fixture
def server() -> FastMCP:
    mcp = FastMCP("t")
    _add(mcp, "alpha", "beta", "gamma")

    @mcp.resource("res://thing")
    async def thing() -> str:
        return "r"

    @mcp.prompt
    async def hello() -> str:
        return "p"

    return mcp


@pytest.fixture(autouse=True)
def _warnings_only(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger=LOGGER)


def _logged(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    return [
        (record.levelname, record.getMessage())
        for record in caplog.records
        if record.name == LOGGER
    ]


@pytest.mark.small
@pytest.mark.parametrize(
    ("lists", "offered"),
    [
        ({}, {"alpha", "beta", "gamma", "late"}),
        ({"tools_deny": ("beta", "late")}, {"alpha", "gamma"}),
        ({"tools_allow": ("alpha", "gamma")}, {"alpha", "gamma"}),
    ],
    ids=["none", "deny", "allow"],
)
async def test_a_client_can_see_and_call_what_the_list_leaves(
    server: FastMCP, lists: dict[str, tuple[str, ...]], offered: set[str]
) -> None:
    apply_tool_visibility(server, ServerConfig(**lists))
    _add(server, "late")
    async with Client(server) as client:
        assert {tool.name for tool in await client.list_tools()} == offered
        for name in ("alpha", "beta", "gamma", "late"):
            if name in offered:
                assert (await client.call_tool(name, {})).data == "an answer"
            else:
                with pytest.raises(ToolError, match="Unknown tool"):
                    await client.call_tool(name, {})
        # The lists are about tools alone.
        assert [str(r.uri) for r in await client.list_resources()] == ["res://thing"]
        assert [p.name for p in await client.list_prompts()] == ["hello"]


@pytest.mark.small
def test_two_lists_are_refused(server: FastMCP) -> None:
    both = ServerConfig(tools_allow=("alpha",), tools_deny=("beta",))
    with pytest.raises(ConfigurationError, match="at most one"):
        apply_tool_visibility(server, both)
    with pytest.raises(ConfigurationError, match="at most one"):
        effective_tool_names(server, both)


@pytest.mark.small
def test_a_denied_name_that_is_no_tool_is_reported(
    server: FastMCP, caplog: pytest.LogCaptureFixture
) -> None:
    """It hides nothing, so a tool that was renamed would be back unannounced (#2801).

    The new name is told and not acted on.
    """
    caplog.set_level(logging.INFO, logger=LOGGER)
    _add(server, "sync_now")
    deny = ServerConfig(tools_deny=("nope", "git_sync", "alpha"))
    apply_tool_visibility(server, deny)
    assert _logged(caplog) == [
        ("INFO", "tool_denylist_active names=alpha, git_sync, nope"),
        (
            "WARNING",
            "tool_denylist_unmatched names=git_sync, nope "
            "renamed=git_sync->sync_now detail=hides_no_tool",
        ),
    ]
    assert effective_tool_names(server, deny) == {"beta", "gamma", "sync_now"}


@pytest.mark.small
def test_an_allowed_name_that_is_no_tool_is_reported(
    server: FastMCP, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    apply_tool_visibility(server, ServerConfig(tools_allow=("nope", "alpha")))
    assert _logged(caplog) == [
        ("INFO", "tool_allowlist_active names=alpha, nope"),
        (
            "WARNING",
            "tool_allowlist_unmatched names=nope renamed=none detail=offers_no_tool",
        ),
    ]


@pytest.mark.small
def test_a_server_left_without_tools_says_so(
    server: FastMCP, caplog: pytest.LogCaptureFixture
) -> None:
    """Otherwise only a client would show that every name is wrong."""
    apply_tool_visibility(server, ServerConfig(tools_allow=("serach", "raed")))
    [_, (level, message)] = _logged(caplog)
    assert level == "WARNING"
    assert message.startswith("tool_allowlist_zero_match names=raed, serach ")
    assert "exposes ZERO tools" in message


@pytest.mark.small
async def test_a_running_loop_costs_only_that_last_check(
    server: FastMCP, caplog: pytest.LogCaptureFixture
) -> None:
    apply_tool_visibility(server, ServerConfig(tools_allow=("serach",)))
    [(_, message)] = _logged(caplog)
    assert message.startswith("tool_allowlist_unmatched names=serach ")
    assert await server.list_tools() == []


class _Broken(Transform):
    async def list_tools(self, tools: Sequence[Tool]) -> Sequence[Tool]:  # noqa: ARG002 - the signature is FastMCP's
        raise RuntimeError("no list today")


@pytest.mark.small
def test_a_check_that_fails_does_not_stop_the_server(
    server: FastMCP, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    server.add_transform(_Broken())
    apply_tool_visibility(server, ServerConfig(tools_allow=("alpha",)))
    assert _logged(caplog) == [
        ("INFO", "tool_allowlist_active names=alpha"),
        ("DEBUG", "tool_allowlist_zero_match_check_skipped"),
    ]


@pytest.mark.small
@pytest.mark.parametrize("field", ["tools_allow", "tools_deny"])
def test_a_tool_of_another_configuration_is_not_reported(
    server: FastMCP, caplog: pytest.LogCaptureFixture, field: str
) -> None:
    lists: dict[str, tuple[str, ...]] = {field: ("alpha", "elsewhere")}
    apply_tool_visibility(server, ServerConfig(**lists), {"elsewhere"})
    assert _logged(caplog) == []


@pytest.mark.small
def test_the_allow_list_does_not_bring_back_a_hidden_tool(
    server: FastMCP, caplog: pytest.LogCaptureFixture
) -> None:
    """Nor is the name reported, for there is such a tool (#2801)."""
    _add(server, "hidden", tags={"off"})
    server.disable(tags={"off"})
    allow = ServerConfig(tools_allow=("alpha", "hidden"))
    apply_tool_visibility(server, allow)
    assert effective_tool_names(server, allow) == {"alpha"}
    assert _logged(caplog) == []


@pytest.mark.small
def test_the_new_name_of_a_tool_is_not_an_old_one() -> None:
    assert not set(RENAMED_TOOLS) & set(RENAMED_TOOLS.values())


@pytest.mark.small
async def test_a_hidden_tool_is_still_registered(server: FastMCP) -> None:
    apply_tool_visibility(server, ServerConfig(tools_deny=("beta",)))
    assert {tool.name for tool in await server.list_tools()} == {"alpha", "gamma"}
    assert registered_tool_names(server) == {"alpha", "beta", "gamma"}


class _HidesAll(Middleware):
    async def on_list_tools(self, context: Any, call_next: Any) -> Sequence[Tool]:  # noqa: ARG002 - the signature is FastMCP's
        return []


@pytest.mark.small
def test_what_is_offered_follows_every_rule_of_the_server(server: FastMCP) -> None:
    """But not what is decided per request or per caller."""
    _add(server, "tagged", tags={"off"})
    _add(server, "guarded", auth=lambda _context: False)
    server.disable(tags={"off"}, components={"tool"})
    server.disable(names={"beta", "gamma"}, components={"tool"})
    server.enable(names={"beta"}, components={"tool"})
    child = FastMCP("child")
    _add(child, "mounted")
    server.mount(child, namespace="child")
    server.add_middleware(_HidesAll())
    assert effective_tool_names(server, ServerConfig()) == {
        "alpha",
        "beta",
        "child_mounted",
        "guarded",
    }


@pytest.mark.small
async def test_what_is_offered_is_asked_before_the_loop_runs(server: FastMCP) -> None:
    config = ServerConfig()
    with pytest.raises(RuntimeError, match="synchronous server construction"):
        effective_tool_names(server, config)


@pytest.mark.small
def test_the_versions_of_a_tool_are_found_together() -> None:
    mcp = FastMCP("t")
    _add(mcp, "ping", version="1")
    _add(mcp, "ping", version="2")
    _add(mcp, "pong")
    index = _index_tools_by_name(mcp)
    assert {name: [t.version for t in tools] for name, tools in index.items()} == {
        "ping": ["1", "2"],
        "pong": [None],
    }


@pytest.mark.small
def test_a_change_inside_fastmcp_is_named() -> None:
    """The tools are read from a private attribute of its provider."""
    changed = cast("FastMCP", SimpleNamespace(local_provider=object()))
    with pytest.raises(RuntimeError, match="FastMCP internal API changed"):
        registered_tool_names(changed)


@pytest.mark.small
def test_a_tool_that_is_withdrawn_is_gone(server: FastMCP) -> None:
    """Unlike one that is hidden."""
    _add(server, "zeta", "eta", tags={"off", "x"})
    assert withdraw_tools_tagged(server, "off") == ("eta", "zeta")
    assert registered_tool_names(server) == {"alpha", "beta", "gamma"}


def _documented() -> set[str]:
    """Every tool in the generated reference, from the headings of its pages."""
    return {
        name
        for page in (ROOT / "docs" / "reference" / "tools").glob("*.md")
        for name in re.findall(r"^## `(\w+)`$", page.read_text("utf-8"), re.M)
    }


@pytest.mark.medium  # Reads the documentation and builds a whole server.
@pytest.mark.usefixtures("_mcp_env")
def test_the_reference_has_every_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    """Built with the settings that the reference is generated with."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    for name, value in pyproject["tool"]["docs-reference"]["env"].items():
        monkeypatch.setenv(name, value)
    server = make_server(transport="http", configure_logging=False)
    assert registered_tool_names(server) == _documented()
    assert set(RENAMED_TOOLS.values()) <= _documented()


@pytest.mark.medium  # Reads the documentation and builds two whole servers.
def test_a_list_of_every_tool_changes_nothing_on_the_smallest_server(
    vault_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """No tool is reported for not being there, and none comes back."""

    def smallest(*allow: str) -> FastMCP:
        return make_server(
            config=ProjectConfig(
                server=ServerConfig(tools_allow=allow),
                source_dir=vault_path,
                read_only=True,
                okf_mode="off",
                okf_verify="off",
                disable_apps_ui=True,
            ),
            configure_logging=False,
        )

    offered = effective_tool_names(smallest(), ServerConfig())
    assert _logged(caplog) == []
    server = smallest(*_documented(), "git_sync", "serach")
    assert effective_tool_names(server, ServerConfig()) == offered
    [(_, message)] = _logged(caplog)
    assert " names=git_sync, serach renamed=git_sync->sync_now " in message
    # The list did name tools that are hidden, and tools that are not there.
    hidden = {"write", "browse_vault", "okf_validate", "okf_verify", "summarize"}
    assert hidden <= registered_tool_names(server) - offered
    assert _documented() - registered_tool_names(server) == {
        "create_download_link",
        "create_upload_link",
        "sync_now",
    }
