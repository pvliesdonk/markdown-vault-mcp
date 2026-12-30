"""What the server tells a model about its vault, in the server instructions."""

from __future__ import annotations

from importlib.metadata import version
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client, FastMCP

from markdown_vault_mcp._instructions import GuidanceConfig, contribute_instructions
from markdown_vault_mcp._instructions_builder import (
    CLAUDE_CODE_INSTRUCTIONS_LIMIT_UTF16,
    GENERATED_INSTRUCTIONS_TARGET_UTF16,
    InstructionRole,
    finalize_instructions,
    instructions_for,
    utf16_code_units,
)
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.server import ServerConfig
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

PRODUCT = "Generic markdown vault MCP with hybrid search"
READ_WRITE = "This instance is READ-WRITE; write tools are available."
READ_ONLY = "This instance is READ-ONLY; write tools are not available."
NO_SUMMARIZE = (
    "No 'summarize' tool is configured; use the 'summarize-subtree' prompt for "
    "multi-note or folder summaries."
)
CONVENTIONS = (
    "Before creating, changing or linking notes, call 'get_conventions' and follow "
    "it, and the 'conventions' a write returns."
)
OKF = (
    "When 'stats' reports an OKF bundle, weigh notes by trust tier: deprecated, "
    "stale and unverified ones count for less. Leave 'log.md', and 'index.md' in "
    "folders matching '**', to the server; for edits, update any other 'index.md'. "
    "Use root-relative Markdown links, %20 for spaces."
)
REINDEX = (
    "Files changed while this instance was stopped stay unindexed; call 'reindex' "
    "first when they matter."
)
FIND = (
    "Find notes with 'search' or 'list_documents', then open one with 'read' by its "
    "vault-relative path."
)
WRITE = (
    "Use 'write'/'edit'/'append' to change notes, 'rename'/'move_folder' to move, "
    "and 'delete' to remove."
)
DOCUMENTATION = (
    "Full documentation for this server: "
    "https://pvliesdonk.github.io/markdown-vault-mcp/latest/llms.txt"
)

# The tools without which each text would be wrong.
NEEDS = {
    CONVENTIONS: ("get_conventions",),
    REINDEX: ("reindex",),
    FIND: ("search", "list_documents", "read"),
    WRITE: ("write", "edit", "append", "rename", "move_folder", "delete"),
}
EVERYTHING = GuidanceConfig(
    read_only=False,
    conventions_file="_conventions.md",
    summarize_note_limit=20,
    okf_mode="on",
    okf_maintain_index=True,
    okf_maintain_log=True,
    okf_generated_indexes=("**",),
    boot_reindex=False,
)


def _guidance(
    config: GuidanceConfig,
    *,
    without: str = "",
    others: Mapping[str, InstructionRole] | None = None,
) -> list[str]:
    """The texts that *config* gives, on a server with every tool but *without*.

    *others* are texts that another part of the server adds afterwards.
    """
    mcp = FastMCP("t")
    for name in sorted({tool for tools in NEEDS.values() for tool in tools}):
        if name != without:
            mcp.tool(name=name)(lambda: "x")
    instructions_for(mcp).identity("t", "d")
    contribute_instructions(mcp, config)
    for other, role in (others or {}).items():
        instructions_for(mcp).add(other, role=role)
    text = finalize_instructions(mcp, ServerConfig(), env_prefix="MY_APP")
    return text.split("\n\n")[1:]


@pytest.mark.small
@pytest.mark.parametrize(
    ("config", "expected"),
    [
        pytest.param(
            GuidanceConfig(read_only=False),
            [READ_WRITE, NO_SUMMARIZE, FIND, WRITE],
            id="writable",
        ),
        pytest.param(
            GuidanceConfig(read_only=True),
            [READ_ONLY, NO_SUMMARIZE, FIND],
            id="read-only",
        ),
        pytest.param(
            EVERYTHING,
            [READ_WRITE, CONVENTIONS, OKF, REINDEX, FIND, WRITE],
            id="everything",
        ),
    ],
)
def test_the_guidance_follows_the_settings(
    config: GuidanceConfig, expected: list[str]
) -> None:
    """The mode comes first: it decides most about what a caller can do."""
    assert _guidance(config) == expected


@pytest.mark.small
@pytest.mark.parametrize(
    ("text", "tool"),
    [
        pytest.param(text, tool, id=tool)
        for text, tools in NEEDS.items()
        for tool in tools
    ],
)
def test_a_text_is_left_out_without_a_tool_it_needs(text: str, tool: str) -> None:
    everything = _guidance(EVERYTHING)
    assert text in everything
    left = _guidance(EVERYTHING, without=tool)
    assert left == [other for other in everything if other != text]


@pytest.mark.small
def test_the_guidance_mixes_with_that_of_others_by_role() -> None:
    others = {
        "other fact": InstructionRole.INSTANCE,
        "other capability": InstructionRole.CAPABILITIES,
        "other workflow": InstructionRole.WORKFLOWS,
    }
    assert _guidance(EVERYTHING, others=others) == [
        *(READ_WRITE, CONVENTIONS, OKF, REINDEX, "other fact"),
        *(FIND, "other capability"),
        *(WRITE, "other workflow"),
    ]


@pytest.mark.medium  # a whole server
@pytest.mark.usefixtures("_mcp_env")
def test_a_server_with_everything_on_stays_within_the_budgets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """And no text is lost, as it would be if a tool it needs were renamed."""
    description = (
        "Contains craft notes. This instance serves files available at this GitHub "
        "URL: https://github.com/pvliesdonk/corpus/blob/main/"
    )
    policy = "Prefer concise answers and cite each note by path."
    for name, value in {
        "BASE_URL": "https://vault.example",
        "SUMMARIZE_OPENAI_API_KEY": "sk-test",
        "OKF_MODE": "on",
        "OKF_MAINTAIN_INDEX": "true",
        "OKF_MAINTAIN_LOG": "true",
        "OKF_GENERATED_INDEXES": "**",
        "BOOT_REINDEX": "false",
        "INSTANCE_DESCRIPTION": description,
        "INSTRUCTIONS_EXTRA": policy,
    }.items():
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{name}", value)

    text = make_server(transport="http").instructions or ""

    parts = text.split("\n\n")
    assert [part for part in parts if "create_upload_link" in part]
    assert [part for part in parts if "get_job_result" in part]
    assert [
        part
        for part in parts
        if "create_upload_link" not in part and "get_job_result" not in part
    ] == [
        f"markdown-vault-mcp: {PRODUCT}",
        description,
        *(READ_WRITE, CONVENTIONS, OKF, REINDEX),
        policy,
        *(FIND, WRITE),
        DOCUMENTATION,
    ]
    assert utf16_code_units(text) <= CLAUDE_CODE_INSTRUCTIONS_LIMIT_UTF16
    generated = "\n\n".join(p for p in parts if p not in {description, policy})
    assert utf16_code_units(generated) <= GENERATED_INSTRUCTIONS_TARGET_UTF16


@pytest.mark.medium  # a whole server
@pytest.mark.usefixtures("_mcp_env")
async def test_a_configuration_built_in_code_is_what_counts(
    monkeypatch: pytest.MonkeyPatch, vault_path: Path
) -> None:
    """For the guidance and the name, whatever the environment says."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SERVER_NAME", "from-environment")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
    server = make_server(
        config=ProjectConfig(
            source_dir=vault_path,
            server_name="custom-vault",
            read_only=True,
            conventions_file=None,
            okf_mode="off",
            boot_reindex=False,
        )
    )
    async with Client(server) as client:
        text = client.instructions or ""
        info = await client.call_tool("get_server_info", {})
    assert server.name == info.data["server_name"] == "custom-vault"
    assert info.data["server_version"] == version("markdown-vault-mcp")
    assert text.split("\n\n")[:5] == [
        f"custom-vault: {PRODUCT}",
        READ_ONLY,
        NO_SUMMARIZE,
        REINDEX,
        FIND,
    ]
    assert WRITE not in text
