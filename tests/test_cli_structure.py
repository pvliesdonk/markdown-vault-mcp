"""The CLI separates the commands that read from the ones that write (#2005)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import typer
from typer.main import get_command
from typer.testing import CliRunner

from markdown_vault_core.exceptions import StoreBusyError
from markdown_vault_mcp._cli_reader import register_read_commands
from markdown_vault_mcp.cli import app

if TYPE_CHECKING:
    from tests.fixtures.cli_vault import BuiltVault

pytestmark = pytest.mark.small

# Commands that change the index, the stored vectors or the vault.
_WRITES = {"admin", "index", "reindex", "embeddings", "serve"}


def _command_names(group: Any, prefix: str = "") -> set[str]:
    """Every command path below *group*, sub-commands included.

    Typer's groups are not ``click.Group`` instances in every Typer release, so
    a group is recognised by its ``commands`` mapping.
    """
    names: set[str] = set()
    for name, command in group.commands.items():
        names.add(prefix + name)
        if hasattr(command, "commands"):
            names |= _command_names(command, f"{prefix}{name} ")
    return names


def test_read_commands_alone_reach_no_write_command() -> None:
    """An app built from the read registration holds no command that writes."""
    reader = typer.Typer()
    register_read_commands(reader)
    names = _command_names(get_command(reader))  # type: ignore[arg-type]
    assert "search" in names
    assert "read" in names
    assert not {name.split()[0] for name in names} & _WRITES


def test_lookups_are_grouped_under_links_and_query() -> None:
    """The graph and exact-query commands sit in their two groups (#2005)."""
    reader = typer.Typer()
    register_read_commands(reader)
    names = _command_names(get_command(reader))  # type: ignore[arg-type]
    assert {
        f"links {leaf}" for leaf in ("to", "from", "broken", "orphans", "hubs", "path")
    } <= names
    assert {
        f"query {leaf}"
        for leaf in ("metadata", "body", "note", "count", "aggregate", "path")
    } <= names
    assert not names & {
        "backlinks",
        "connection",
        "search-metadata",
        "search-path",
        "count",
    }


def test_read_module_imports_no_write_command_at_load() -> None:
    """The read module's top-level imports stay clear of the admin side and cli."""
    source = Path("src/markdown_vault_mcp/_cli_reader.py").read_text(encoding="utf-8")
    top_level = [
        node
        for node in ast.parse(source).body
        if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    modules = {
        node.module if isinstance(node, ast.ImportFrom) else alias.name
        for node in top_level
        for alias in node.names
    }
    assert "markdown_vault_mcp._cli_admin" not in modules
    assert "markdown_vault_mcp.cli" not in modules


def test_help_lists_admin_and_hides_the_old_names() -> None:
    """The help shows the admin group; the shipped names are hidden aliases."""
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    visible = {
        name
        for name, command in get_command(app).commands.items()  # type: ignore[attr-defined]
        if not command.hidden
    }
    assert {"serve", "search", "read", "admin"} <= visible
    assert not visible & {"index", "reindex", "embeddings"}


def test_a_bare_invocation_shows_the_help_and_fails() -> None:
    result = CliRunner().invoke(app, [])
    assert result.exit_code == 2
    shown = CliRunner().invoke(app, ["--help"])
    assert result.output.strip() == shown.output.strip()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("index", "admin index"),
        ("reindex", "admin reindex"),
        ("embeddings import --from numpy", "admin embeddings import"),
    ],
)
def test_an_old_name_runs_the_command_and_names_the_new_form(
    built_vault: BuiltVault, old: str, new: str
) -> None:
    """A refusal ends the command early, and tells which command it was."""
    built_vault.build.side_effect = StoreBusyError(
        "busy", backend="sqlite", location="i.db"
    )
    result = CliRunner().invoke(app, old.split())
    assert result.exit_code == 1
    note, refusal = result.stderr.splitlines()
    assert note == f"Note: this command is now 'markdown-vault-mcp {new}'."
    assert refusal.endswith(f"then run {new} again.")
