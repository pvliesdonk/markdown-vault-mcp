"""The instructions builder: placement, pruning, the environment, the budgets (#2305)."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client, FastMCP
from fastmcp.server.transforms import Transform

from markdown_vault_core.exceptions import ConfigurationError
from markdown_vault_mcp import _instructions_builder
from markdown_vault_mcp._instructions_builder import (
    CLAUDE_CODE_INSTRUCTIONS_LIMIT_UTF16,
    GENERATED_INSTRUCTIONS_TARGET_UTF16,
    InstructionRole,
    InstructionsBuilder,
    finalize_instructions,
    instructions_for,
    utf16_code_units,
)
from markdown_vault_mcp._tool_visibility import apply_tool_visibility
from markdown_vault_mcp.config_sections.server import ServerConfig

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fastmcp.tools import Tool

pytestmark = pytest.mark.small


def _server(*tools: str, identity: str | None = "Ident.") -> FastMCP:
    """A server named ``t`` with *tools*, and an identity unless it is None."""
    mcp = FastMCP("t")
    for name in tools:
        mcp.tool(name=name)(lambda: "x")
    if identity is not None:
        instructions_for(mcp).identity("t", identity)
    return mcp


def _finalize(mcp: FastMCP, config: ServerConfig | None = None) -> str:
    return finalize_instructions(mcp, config or ServerConfig(), env_prefix="MY_APP")


def _messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    """What the builder logged, at the levels that *caplog* lets through."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == _instructions_builder.__name__
    ]


def test_a_client_receives_the_instructions() -> None:
    """Finalized before the loop starts, as in ``make_server``."""
    mcp = _server()
    _finalize(mcp)

    async def received() -> str | None:
        async with Client(mcp) as client:
            return client.instructions

    assert asyncio.run(received()) == "t: Ident."


def test_each_text_has_its_place(monkeypatch: pytest.MonkeyPatch) -> None:
    """By role, and by the order of the calls within one."""
    monkeypatch.setenv("MY_APP_INSTANCE_DESCRIPTION", "  Work material.  ")
    monkeypatch.setenv("MY_APP_INSTRUCTIONS_EXTRA", "  Use PARA.  ")
    mcp = _server(identity=None)
    builder = instructions_for(mcp)
    builder.documentation(" https://example.test/llms.txt ")
    builder.add("  workflow one \n", role=InstructionRole.WORKFLOWS)
    builder.add("capability", role=InstructionRole.CAPABILITIES)
    builder.add("workflow two", role=InstructionRole.WORKFLOWS)
    builder.add("instance fact", role=InstructionRole.INSTANCE)
    builder.identity(" work-vault ", " Searchable notes ")
    assert _finalize(mcp) == mcp.instructions
    assert _finalize(mcp).split("\n\n") == [
        "work-vault: Searchable notes",
        "Work material.",
        "instance fact",
        "Use PARA.",
        "capability",
        "workflow one",
        "workflow two",
        "Full documentation for this server: https://example.test/llms.txt",
    ]


def test_a_blank_text_is_refused() -> None:
    builder = InstructionsBuilder()
    with pytest.raises(ConfigurationError, match="text is empty"):
        builder.add(" \n\t", role=InstructionRole.WORKFLOWS)
    with pytest.raises(ConfigurationError, match="url is empty"):
        builder.documentation("  ")


@pytest.mark.parametrize(
    ("role", "message"),
    [
        *(
            (role, f"role {role.value} is reserved")
            for role in (
                InstructionRole.IDENTITY,
                InstructionRole.ROUTING,
                InstructionRole.POLICY,
                InstructionRole.DOCUMENTATION,
            )
        ),
        ("workflows", "invalid instruction role: 'workflows'"),
    ],
)
def test_a_role_that_is_not_for_all_is_refused(
    role: InstructionRole, message: str
) -> None:
    with pytest.raises(ConfigurationError, match=message):
        InstructionsBuilder().add("text", role=role)


@pytest.mark.parametrize(
    ("value", "problem"),
    [("  ", "is empty"), ("a\nb", "must be one line"), ("a\rb", "must be one line")],
)
@pytest.mark.parametrize("field", ["server_name", "product_description"])
def test_an_identity_is_one_line(field: str, value: str, problem: str) -> None:
    values = {"server_name": "app", "product_description": "Product", field: value}
    with pytest.raises(ConfigurationError, match=f"{field} {problem}"):
        InstructionsBuilder().identity(**values)


@pytest.mark.parametrize(
    ("count", "message"),
    [
        (0, r"found none; call .*\.identity\(server_name, product_description\)"),
        (2, "found 2"),
    ],
)
def test_a_server_has_one_identity(count: int, message: str) -> None:
    mcp = _server(identity=None)
    for number in range(count):
        instructions_for(mcp).identity(f"app{number}", "Product")
    with pytest.raises(ConfigurationError, match=message):
        _finalize(mcp)


def test_each_server_has_a_builder_of_its_own() -> None:
    one, other = FastMCP("t"), FastMCP("t")
    assert instructions_for(one) is instructions_for(one)
    assert instructions_for(one) is not instructions_for(other)


def test_a_text_goes_with_its_tools(caplog: pytest.LogCaptureFixture) -> None:
    """The log tells a tool that is hidden from one that is not there."""
    mcp = _server("alpha", "beta")
    mcp.tool(name="tagged", tags={"internal"})(lambda: "x")
    mcp.disable(tags={"internal"}, components={"tool"})
    for tools in ({"alpha"}, {"alpha", "beta"}, {"ghost", "beta"}, {"tagged"}):
        instructions_for(mcp).add(
            f"uses {sorted(tools)}",
            role=InstructionRole.WORKFLOWS,
            requires_tools=tools,
        )
    config = ServerConfig(tools_deny=("beta",))
    apply_tool_visibility(mcp, config)
    with caplog.at_level(logging.DEBUG):
        assert _finalize(mcp, config) == "t: Ident.\n\nuses ['alpha']"
    dropped = "instructions_snippet_dropped role=workflows reason="
    hidden = "hidden by the operator visibility rule: "
    assert _messages(caplog) == [
        f"{dropped}{hidden}beta",
        f"{dropped}{hidden}beta; not registered on this server: ghost",
        f"{dropped}{hidden}tagged",
    ]


class _Listing(Transform):
    """A step in the listing of the tools that fails until told otherwise."""

    fails = True

    async def list_tools(self, tools: Sequence[Tool]) -> Sequence[Tool]:
        if self.fails:
            raise RuntimeError("no listing")
        return tools


@pytest.mark.parametrize("failure", ["settings", "listing"])
def test_a_failure_leaves_the_builder_as_it_was(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """Whether the settings conflict or the tools cannot be listed."""
    monkeypatch.setenv("MY_APP_INSTANCE_DESCRIPTION", "routing")
    monkeypatch.setenv("MY_APP_INSTRUCTIONS_EXTRA", "policy")
    mcp = _server()
    if failure == "settings":
        with pytest.raises(ConfigurationError):
            _finalize(mcp, ServerConfig(tools_allow=("a",), tools_deny=("b",)))
    else:
        listing = _Listing()
        mcp.add_transform(listing)
        with pytest.raises(RuntimeError, match="no listing"):
            _finalize(mcp)
        listing.fails = False
    instructions_for(mcp).add("later", role=InstructionRole.WORKFLOWS)
    assert _finalize(mcp) == "t: Ident.\n\nrouting\n\npolicy\n\nlater"


def test_the_first_text_is_the_last(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    mcp = _server()
    _finalize(mcp)
    with pytest.raises(RuntimeError, match="already finalized"):
        instructions_for(mcp).add("late", role=InstructionRole.WORKFLOWS)
    monkeypatch.setenv("MY_APP_INSTRUCTIONS", "changed")
    assert _finalize(mcp) == mcp.instructions == "t: Ident."
    assert _messages(caplog) == []


# ---------------------------------------------------------------------------
# The environment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "suffix", ["INSTRUCTIONS", "INSTANCE_DESCRIPTION", "INSTRUCTIONS_EXTRA"]
)
def test_a_blank_variable_is_not_set(
    monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    monkeypatch.setenv(f"MY_APP_{suffix}", " \n")
    assert _finalize(_server()) == "t: Ident."


def test_a_prefix_may_end_in_an_underscore(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("MY_APP_INSTRUCTIONS", "Operator text.")
    text = finalize_instructions(_server(), ServerConfig(), env_prefix="MY_APP_")
    assert text == "Operator text."
    assert "env_var=MY_APP_INSTRUCTIONS " in _messages(caplog)[0]


@pytest.mark.parametrize(
    ("also_set", "ignored"),
    [
        ((), "none"),
        (
            ("MY_APP_INSTANCE_DESCRIPTION", "MY_APP_INSTRUCTIONS_EXTRA"),
            "MY_APP_INSTANCE_DESCRIPTION,MY_APP_INSTRUCTIONS_EXTRA",
        ),
    ],
)
def test_the_old_variable_replaces_everything(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    also_set: tuple[str, ...],
    ignored: str,
) -> None:
    """Even the need for an identity."""
    monkeypatch.setenv("MY_APP_INSTRUCTIONS", "Operator text.")
    for name in also_set:
        monkeypatch.setenv(name, "more")
    mcp = _server(identity=None)
    assert _finalize(mcp) == mcp.instructions == "Operator text."
    assert _messages(caplog) == [
        "instructions_legacy_override env_var=MY_APP_INSTRUCTIONS deprecated=true "
        f"ignored={ignored}"
    ]


# ---------------------------------------------------------------------------
# The budgets
# ---------------------------------------------------------------------------


def test_the_units_are_those_of_utf_16() -> None:
    assert [utf16_code_units(text) for text in ("abc", "a😀b", "a\udcffb")] == [3, 4, 3]


@pytest.mark.parametrize("over", [0, 1])
def test_generated_text_past_its_target_is_logged(
    caplog: pytest.LogCaptureFixture, over: int
) -> None:
    units = GENERATED_INSTRUCTIONS_TARGET_UTF16 + over
    _finalize(_server(identity="x" * (units - len("t: "))))
    expected = [
        "instructions_generated_budget_exceeded phase=generated "
        f"units={units} target={GENERATED_INSTRUCTIONS_TARGET_UTF16} "
        f"crossing_role=identity role_units=identity:{units} separator_units=0 "
        "env_prefix=MY_APP"
    ]
    assert _messages(caplog) == expected[:over]


def test_the_log_names_the_role_that_goes_past(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Not the one before it, which ends on the target exactly."""
    target = GENERATED_INSTRUCTIONS_TARGET_UTF16
    mcp = _server(identity="x" * (target - len("t: ")))
    for text in ("one", "three"):
        instructions_for(mcp).add(text, role=InstructionRole.WORKFLOWS)
    _finalize(mcp)
    (message,) = _messages(caplog)
    assert (
        f"units={target + 12} target={target} crossing_role=workflows "
        f"role_units=identity:{target},workflows:8 separator_units=4 "
    ) in message


@pytest.mark.parametrize("over", [0, 1])
def test_text_past_the_limit_of_a_client_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, over: int
) -> None:
    """The operator's part does not count as generated."""
    units = CLAUDE_CODE_INSTRUCTIONS_LIMIT_UTF16 + over
    routing = units - len("t: d") - len("\n\n")
    monkeypatch.setenv("MY_APP_INSTANCE_DESCRIPTION", "x" * routing)
    assert utf16_code_units(_finalize(_server(identity="d"))) == units
    expected = [
        "instructions_client_budget_exceeded phase=final client=claude-code "
        f"units={units} limit={CLAUDE_CODE_INSTRUCTIONS_LIMIT_UTF16} "
        f"crossing_role=routing role_units=identity:4,routing:{routing} "
        "separator_units=2 env_prefix=MY_APP"
    ]
    assert _messages(caplog) == expected[:over]


@pytest.mark.parametrize("over", [0, 1])
def test_an_old_text_past_the_limit_of_a_client_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, over: int
) -> None:
    units = CLAUDE_CODE_INSTRUCTIONS_LIMIT_UTF16 + over
    monkeypatch.setenv("MY_APP_INSTRUCTIONS", "x" * units)
    _finalize(_server())
    expected = [
        "instructions_client_budget_exceeded phase=final client=claude-code "
        f"units={units} limit={CLAUDE_CODE_INSTRUCTIONS_LIMIT_UTF16} "
        f"crossing_role=legacy_override role_units=legacy_override:{units} "
        "separator_units=0 env_prefix=MY_APP"
    ]
    assert _messages(caplog)[1:] == expected[:over]
