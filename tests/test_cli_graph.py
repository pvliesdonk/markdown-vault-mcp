"""The ``links`` commands: the read each one asks for, and what it prints.

Which notes and links a graph query finds is tested in ``test_graph.py`` and
``test_managers_link.py``, and how a reply is printed in ``test_cli_output.py``.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from markdown_vault_core.vault import Vault, VaultSettings
from markdown_vault_mcp._cli_client import ClientOptions
from markdown_vault_mcp._cli_remote import RemoteReply
from markdown_vault_mcp.cli import app
from tests.fixtures.cli_discovery import reader_backend

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from unittest.mock import MagicMock


@pytest.fixture
def run_read() -> Iterator[MagicMock]:
    """Answer the read of each command with an empty list."""
    with patch(
        "markdown_vault_mcp._cli_discovery.run_read", autospec=True
    ) as requested:
        requested.return_value = RemoteReply([], {"index_stale": False})
        yield requested


@pytest.mark.small
class TestTheRequest:
    """The tool and the arguments that each command asks for."""

    @pytest.mark.parametrize(
        ("command", "tool", "arguments"),
        [
            ("to a.md", "get_backlinks", {"path": "a.md"}),
            ("to a.md -n 0", "get_backlinks", {"path": "a.md", "limit": 0}),
            ("from a.md", "get_outlinks", {"path": "a.md"}),
            ("from a.md --limit 3", "get_outlinks", {"path": "a.md", "limit": 3}),
            ("broken", "get_broken_links", {}),
            # An empty folder is the root alone, so it is not left out.
            ("broken --folder=", "get_broken_links", {"folder": ""}),
            ("orphans", "get_orphan_notes", {}),
            ("hubs", "get_most_linked", {"limit": 10}),
            ("hubs -n 3", "get_most_linked", {"limit": 3}),
            (
                "path a.md b.md",
                "get_connection_path",
                {"source": "a.md", "target": "b.md", "max_depth": 10},
            ),
            (
                "path a.md b.md --max-depth 2",
                "get_connection_path",
                {"source": "a.md", "target": "b.md", "max_depth": 2},
            ),
        ],
    )
    def test_a_command_asks_for_one_read(
        self, run_read: MagicMock, command: str, tool: str, arguments: dict[str, Any]
    ) -> None:
        result = CliRunner().invoke(app, ["links", *command.split()])
        assert result.exit_code == 0, result.output
        run_read.assert_called_once()
        assert run_read.call_args.args[:2] == (tool, arguments)

    @pytest.mark.parametrize(
        "command", ["to a.md", "from a.md", "broken", "orphans", "hubs", "path a b"]
    )
    def test_every_command_takes_the_shared_options(
        self, run_read: MagicMock, command: str
    ) -> None:
        url = "https://example.com/mcp"
        shared = ["--server", url, "--timeout", "5", "--wait-for-pending-writes"]
        result = CliRunner().invoke(
            app, ["links", *command.split(), *shared, "--agent"]
        )
        assert result.exit_code == 0, result.output
        _tool, arguments, options = run_read.call_args.args[:3]
        assert arguments["wait_for_pending_writes"] is True
        assert options == ClientOptions(url, False, 5.0)
        assert result.stdout.startswith(f"OK links {command.split()[0]} count=0 ")


@pytest.mark.small
def test_a_remote_read_ignores_a_broken_local_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", "/missing/client/vault")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_PROVIDER", "not-a-provider")
    with patch("markdown_vault_mcp._cli_remote.call_read", autospec=True) as called:
        called.return_value = RemoteReply([], {"index_stale": False})
        result = CliRunner().invoke(
            app, ["links", "orphans", "--server", "https://example.com/mcp", "--json"]
        )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == []


def _link(source: str, title: str, target: str) -> dict[str, Any]:
    """A backlink row from *source*, whose link is written as *target*."""
    return {
        "source_path": source,
        "source_title": title,
        "link_text": "Beta",
        "link_type": "markdown",
        "fragment": None,
        "raw_target": target,
    }


# Medium: a vault builds an index of files, and a server answers over HTTP.
@pytest.mark.medium
@pytest.mark.usefixtures("graph_source")
@pytest.mark.parametrize("remote", [False, True], ids=["local", "http"])
@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (
            "to notes/beta.md",
            [
                _link("alpha.md", "Alpha", "notes/beta.md"),
                _link("notes/deep/delta.md", "Delta", "../beta.md"),
            ],
        ),
        (
            "from notes/beta.md --limit 1",
            [
                {
                    "target_path": "notes/ø.md",
                    "link_text": "Gamma",
                    "link_type": "markdown",
                    "fragment": None,
                    "exists": True,
                    "raw_target": "ø.md",
                }
            ],
        ),
        (
            "broken --folder notes",
            [
                {
                    "source_path": "notes/beta.md",
                    "source_title": "Beta",
                    "target_path": "notes/missing.md",
                    "link_text": "Lost",
                    "link_type": "markdown",
                    "fragment": None,
                    "raw_target": "missing.md",
                }
            ],
        ),
        (
            "orphans",
            [
                {
                    "path": "island.md",
                    "title": "Island",
                    "folder": "",
                    "frontmatter": {},
                    "modified_at": 1700000000.0,
                    "kind": "note",
                    "content_chars": 22,
                }
            ],
        ),
        (
            "hubs --limit 1",
            [
                {
                    "path": "notes/beta.md",
                    "title": "Beta",
                    "folder": "notes",
                    "backlink_count": 2,
                }
            ],
        ),
        (
            "path notes/deep/delta.md notes/ø.md",
            {
                "found": True,
                "path": ["notes/deep/delta.md", "notes/beta.md", "notes/ø.md"],
                "hops": 2,
            },
        ),
        (
            "path notes/deep/delta.md notes/ø.md --max-depth 1",
            {"found": False, "path": [], "hops": -1},
        ),
    ],
)
def test_a_vault_and_its_server_give_the_same_answer(
    remote: bool, command: str, expected: Any
) -> None:
    with reader_backend(remote) as connection:
        result = CliRunner().invoke(
            app, ["links", *command.split(), *connection, "--json"]
        )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == expected


@pytest.mark.medium  # A vault builds an index of files.
@pytest.mark.usefixtures("graph_source")
def test_a_note_that_does_not_exist_is_an_error() -> None:
    result = CliRunner().invoke(app, ["links", "to", "absent.md", "--local", "--json"])
    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert result.stderr.startswith("ERROR: ")
    assert "absent.md" in result.stderr


@pytest.mark.medium  # A vault builds the index file that the command reads.
def test_a_stored_index_is_read_without_a_model_and_left_as_it_is(
    graph_source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = tmp_path / "graph.sqlite"
    vault = Vault(source_dir=graph_source, settings=VaultSettings(index_path=index))
    try:
        vault.index.build_index()
    finally:
        vault.close()
    before = index.read_bytes()
    vectors = tmp_path / "vectors.db"
    vectors.write_bytes(b"the vectors of the operator")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(index))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_PROVIDER", "fastembed")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH", str(vectors))
    with patch(
        "markdown_vault_core.providers.get_embedding_provider", autospec=True
    ) as get_model:
        result = CliRunner().invoke(app, ["links", "orphans", "--local", "--json"])
    assert result.exit_code == 0, result.output
    assert [note["path"] for note in json.loads(result.stdout)] == ["island.md"]
    get_model.assert_not_called()
    assert index.read_bytes() == before
    assert vectors.read_bytes() == b"the vectors of the operator"
