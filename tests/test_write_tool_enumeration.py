"""One list names the tools that change the vault, and every text follows it (#1009).

``_write_tools.WRITE_TOOL_NAMES`` is that list. The files that
``scripts/gen_config_surface.py`` makes take it from the help of ``read_only``, and
that script's ``--check`` holds them to it in CI; they are not read here.
"""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp._write_tools import (
    WRITE_TOOL_NAMES,
    gated_tool,
    write_tools_phrase,
)
from markdown_vault_mcp.config import ProjectConfig
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Callable

REPO_ROOT = Path(__file__).resolve().parent.parent


def _plain(name: str) -> str:
    return name


def _code(name: str) -> str:
    return f"`{name}`"


@pytest.mark.medium  # Builds a whole server.
async def test_write_tagged_registry_matches_constant(
    everything: ProjectConfig,
) -> None:
    """A write tool added or renamed fails here until the list follows."""
    server = make_server(transport="http", config=everything)
    tagged = {
        tool.name
        for tool in await server.local_provider.list_tools()
        if "write" in tool.tags
    }
    assert sorted(WRITE_TOOL_NAMES) == sorted(tagged), (
        "update WRITE_TOOL_NAMES and run scripts/gen_config_surface.py"
    )


@pytest.mark.small
@pytest.mark.parametrize("shown", [_plain, _code])
def test_the_phrase_names_each_tool_and_the_okf_tools_once(
    shown: Callable[[str], str],
) -> None:
    phrase = write_tools_phrase(markdown=shown is _code)
    others = [shown(name) for name in WRITE_TOOL_NAMES if not name.startswith("okf_")]
    okf = f"the {shown('okf_*')} tools"
    parts = phrase.split(", ")
    # They stand where the first of them is in the list.
    first = next(i for i, name in enumerate(WRITE_TOOL_NAMES) if name[:4] == "okf_")
    assert parts == [*others[:first], okf, *others[first:]]


@pytest.mark.small
def test_the_help_of_read_only_carries_the_phrase() -> None:
    (read_only,) = [f for f in fields(ProjectConfig) if f.name == "read_only"]
    assert write_tools_phrase() in read_only.metadata["help"]


@pytest.mark.small
def test_a_text_cannot_name_a_tool_that_is_not_in_the_list() -> None:
    assert gated_tool("sync_now") == "sync_now"
    with pytest.raises(ValueError, match="'reindex' is not a write-tagged tool"):
        gated_tool("reindex")


@pytest.mark.medium  # Reads files that are not code.
@pytest.mark.parametrize(
    ("name", "markdown"),
    [
        ("README.md", True),
        ("docs/design/design.md", True),
        ("packaging/mcpb/manifest.json.in", False),
    ],
)
def test_a_page_written_by_hand_carries_the_phrase(name: str, markdown: bool) -> None:
    """Its lines may be broken anywhere."""
    text = (REPO_ROOT / name).read_text(encoding="utf-8")
    phrase = write_tools_phrase(markdown=markdown)
    assert phrase in " ".join(text.split()), f"write this in {name}: {phrase}"
