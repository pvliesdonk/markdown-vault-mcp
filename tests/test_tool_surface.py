"""Which tools the server offers, and what each setting takes away.

Medium: each test builds a whole server, because the tools come from the config-free
registrars, the vault apps, the jobs, the transfer links and the server itself.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_mcp.config_sections.server import ServerConfig
from tests.server_factory import make_server

if TYPE_CHECKING:
    from fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    from markdown_vault_mcp.config import ProjectConfig

pytestmark = pytest.mark.medium

READS = {
    "aggregate_documents",
    "browse_vault",
    "count_documents",
    "create_download_link",
    "embeddings_status",
    "find_citing_notes",
    "get_backlinks",
    "get_broken_links",
    "get_connection_path",
    "get_context",
    "get_conventions",
    "get_diff",
    "get_history",
    "get_index_status",
    "get_job_result",
    "get_most_linked",
    "get_orphan_notes",
    "get_outlinks",
    "get_recent",
    "get_server_info",
    "get_similar",
    "get_toc",
    "inspect_citations",
    "list_documents",
    "list_folders",
    "list_tags",
    "okf_navigation",
    "okf_validate",
    "query_documents",
    "read",
    "search",
    "search_paths",
    "show_context",
    "stats",
    "summarize",
    "vault_context",
    "vault_graph_hubs",
    "vault_graph_neighborhood",
    "vault_list",
    "vault_read",
    "vault_search",
}
CHANGES = {
    "append",
    "build_embeddings",
    "create_upload_link",
    "edit",
    "fetch",
    "okf_seed_log",
    "okf_verify",
    "reindex",
    "rename",
    "sync_now",
    "write",
}
DESTROYS = {
    "delete",
    "move_folder",
    "okf_convert_links",
    "okf_generate_index",
    "replace_text",
}


async def _tools(server: FastMCP) -> dict[str, ToolAnnotations | None]:
    """Each tool on offer, those that only an app may call included."""
    return {
        tool.name: tool.annotations
        for tool in await server.list_tools(run_middleware=False)
    }


def _effect(annotations: ToolAnnotations | None) -> str:
    """What a client makes of the hints; an absent one means the worst (MCP)."""
    if annotations is not None and annotations.read_only_hint:
        return "contradicts itself" if annotations.destructive_hint else "reads"
    if annotations is not None and annotations.destructive_hint is False:
        return "changes"
    return "destroys"


async def test_each_tool_says_what_it_does_to_the_vault(
    everything: ProjectConfig,
) -> None:
    """The whole list, so that a tool lost or renamed on the way shows."""
    server = make_server(transport="http", config=everything)
    effects = {name: _effect(hints) for name, hints in (await _tools(server)).items()}
    assert effects == {
        **dict.fromkeys(READS, "reads"),
        **dict.fromkeys(CHANGES, "changes"),
        **dict.fromkeys(DESTROYS, "destroys"),
    }


async def test_each_tool_has_a_title_of_its_own(everything: ProjectConfig) -> None:
    """Some clients show the title in place of the name (#751)."""
    server = make_server(transport="http", config=everything)
    titles = [
        hints.title if hints else None for hints in (await _tools(server)).values()
    ]
    assert all(titles)
    assert len(titles) == len(set(titles))


async def _without_an_icon(config: ProjectConfig) -> set[str]:
    server = make_server(transport="http", config=config)
    tools = await server.list_tools(run_middleware=False)
    return {tool.name for tool in tools if not tool.icons}


async def test_each_tool_has_an_icon(everything: ProjectConfig) -> None:
    """All but one, which has the next test to itself."""
    assert await _without_an_icon(everything) - {"get_server_info"} == set()


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="#3175")
async def test_the_server_info_tool_has_an_icon(everything: ProjectConfig) -> None:
    assert "get_server_info" not in await _without_an_icon(everything)


# The tools to index are for a read-only vault too: they do not touch a note.
WRITES = (CHANGES | DESTROYS) - {"reindex", "build_embeddings"}


@pytest.mark.parametrize(
    ("setting", "hidden"),
    [
        pytest.param({"read_only": True}, WRITES, id="read-only"),
        pytest.param(
            {"disable_apps_ui": True}, {"browse_vault", "show_context"}, id="no-apps-ui"
        ),
        pytest.param(
            {"okf_mode": "off"},
            {
                "okf_convert_links",
                "okf_generate_index",
                "okf_navigation",
                "okf_seed_log",
                "okf_validate",
                "okf_verify",
            },
            id="no-okf",
        ),
        pytest.param({"okf_verify": "off"}, {"okf_verify"}, id="no-okf-verify"),
        pytest.param(
            {"summarize_openai_api_key": None}, {"summarize"}, id="no-summarize-backend"
        ),
        pytest.param({"git_repo_url": None}, {"sync_now"}, id="no-managed-remote"),
        pytest.param(
            {"server": ServerConfig(kv_store_url="memory://")},
            {"create_download_link", "create_upload_link"},
            id="no-base-url",
        ),
    ],
)
async def test_a_setting_takes_away_its_own_tools_only(
    everything: ProjectConfig, setting: dict[str, Any], hidden: set[str]
) -> None:
    server = make_server(transport="http", config=replace(everything, **setting))
    assert set(await _tools(server)) == (READS | CHANGES | DESTROYS) - hidden


async def test_over_stdio_there_are_no_links(everything: ProjectConfig) -> None:
    """Nothing would serve them, though a base URL is set."""
    server = make_server(transport="stdio", config=everything)
    links = {"create_download_link", "create_upload_link"}
    assert set(await _tools(server)) == (READS | CHANGES | DESTROYS) - links
