"""Tool icons (Lucide SVGs as data URIs) for MCP tool/resource/prompt decorators.

SVG sources live in ``static/icons/*.svg`` and are base64-encoded at import time
so each tool gets a ``data:image/svg+xml;base64,...`` URI suitable for MCP Icon.
"""

from __future__ import annotations

import base64
import importlib.resources

from mcp.types import Icon

_ICONS_DIR = importlib.resources.files("markdown_vault_mcp").joinpath("static/icons")


def _load_icon(name: str) -> list[Icon]:
    """Load a single SVG icon from *static/icons/{name}.svg* as a data URI.

    Called at module level to populate :data:`_TOOL_ICONS`.  Raises
    ``FileNotFoundError`` if the SVG file is missing — this indicates a
    broken or partial package installation.
    """
    svg_bytes = _ICONS_DIR.joinpath(f"{name}.svg").read_bytes().rstrip(b"\n")
    b64 = base64.b64encode(svg_bytes).decode("ascii")
    return [Icon(src=f"data:image/svg+xml;base64,{b64}", mime_type="image/svg+xml")]


_SERVER_ICON: list[Icon] = _load_icon("server")

_TOOL_ICONS: dict[str, list[Icon]] = {
    name: _load_icon(name)
    for name in [
        "search",
        "read",
        "list_documents",
        "list_folders",
        "list_tags",
        "stats",
        "okf_validate",
        "embeddings_status",
        "reindex",
        "build_embeddings",
        "write",
        "edit",
        "delete",
        "rename",
        "get_backlinks",
        "get_outlinks",
        "get_recent",
        "get_similar",
        "get_broken_links",
        "get_context",
        "get_conventions",
        "get_orphan_notes",
        "get_most_linked",
        "get_connection_path",
        "fetch",
        "create_download_link",
        "create_upload_link",
        "browse_vault",
        "show_context",
        "get_history",
        "get_diff",
        "git_sync",
        "summarize",
        "vault_graph_neighborhood",
        "vault_graph_hubs",
    ]
}

# append reuses the edit icon (#980).
_TOOL_ICONS["append"] = _TOOL_ICONS["edit"]
_TOOL_ICONS["replace_text"] = _TOOL_ICONS["edit"]

# Status tools reuse existing icons rather than introducing new SVG files.
_TOOL_ICONS["get_index_status"] = _TOOL_ICONS["embeddings_status"]

# get_toc and the citation tools reuse the read icon.
_TOOL_ICONS["get_toc"] = _TOOL_ICONS["read"]
_TOOL_ICONS["inspect_citations"] = _TOOL_ICONS["read"]
_TOOL_ICONS["find_citing_notes"] = _TOOL_ICONS["inspect_citations"]

# OKF migration transforms reuse existing icons (#963).
_TOOL_ICONS["okf_convert_links"] = _TOOL_ICONS["rename"]
_TOOL_ICONS["okf_generate_index"] = _TOOL_ICONS["get_toc"]
# Reading a folder's navigation shares the listing icon (#1442).
_TOOL_ICONS["okf_navigation"] = _TOOL_ICONS["get_toc"]
_TOOL_ICONS["okf_seed_log"] = _TOOL_ICONS["get_history"]

# OKF enforced-write verification tool reuses the audit icon (#964).
_TOOL_ICONS["okf_verify"] = _TOOL_ICONS["okf_validate"]

# App-only tools reuse existing icons rather than introducing new SVG files.
_TOOL_ICONS["vault_context"] = _TOOL_ICONS["get_context"]
_TOOL_ICONS["vault_list"] = _TOOL_ICONS["list_documents"]
_TOOL_ICONS["vault_read"] = _TOOL_ICONS["read"]
_TOOL_ICONS["vault_search"] = _TOOL_ICONS["search"]
