"""The ``create_from_template`` prompt lists the templates folder from disk (#2608)."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client

from markdown_vault_mcp import prompts
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path


def _write(path: Path, text: str = "# Template\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def vault(_clear_env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A vault whose templates folder is excluded from the index."""
    root = tmp_path / "vault"
    _write(root / "note.md", "# Note\n")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(root))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_TEMPLATES_FOLDER", "_templates")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_EXCLUDE", "_templates/**")
    monkeypatch.setattr(prompts, "_TEMPLATE_LISTING_WARNED", set())
    return root


async def _prompt_text(args: dict[str, str] | None = None) -> str:
    async with Client(make_server()) as client:
        result = await client.get_prompt("create_from_template", args or {})
    return str(result.messages[0].content.text)  # type: ignore[union-attr]


async def test_lists_templates_excluded_from_the_index(vault: Path) -> None:
    _write(vault / "_templates" / "meeting.md")
    _write(vault / "_templates" / "people" / "contact.md")

    text = await _prompt_text()

    assert "`_templates/meeting.md`" in text
    assert "`_templates/people/contact.md`" in text
    assert "list_documents" not in text


async def test_listed_template_is_readable_by_path(vault: Path) -> None:
    """A listed path the model cannot open would be the same bug one step on."""
    _write(vault / "_templates" / "meeting.md", "# Meeting\n\nAgenda\n")

    async with Client(make_server()) as client:
        result = await client.call_tool("read", {"path": "_templates/meeting.md"})

    assert "Agenda" in str(result.structured_content)


async def test_skips_dot_paths_and_non_markdown(vault: Path) -> None:
    _write(vault / "_templates" / "daily.md")
    _write(vault / "_templates" / ".draft.md")
    _write(vault / "_templates" / ".old" / "weekly.md")
    _write(vault / "_templates" / "notes.txt")

    text = await _prompt_text()

    assert "`_templates/daily.md`" in text
    assert ".draft.md" not in text
    assert "weekly.md" not in text
    assert "notes.txt" not in text


async def test_skips_symlinks_escaping_the_folder(vault: Path, tmp_path: Path) -> None:
    _write(vault / "_templates" / "daily.md")
    outside = tmp_path / "outside"
    _write(outside / "secret.md")
    (vault / "_templates" / "linked.md").symlink_to(outside / "secret.md")
    (vault / "_templates" / "linked_dir").symlink_to(outside, target_is_directory=True)

    text = await _prompt_text()

    assert "`_templates/daily.md`" in text
    assert "linked" not in text
    assert "secret" not in text


async def test_caps_the_list_and_says_so(
    vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("markdown_vault_mcp.prompts._MAX_LISTED_TEMPLATES", 2)
    for name in ("a.md", "b.md", "c.md"):
        _write(vault / "_templates" / name)

    text = await _prompt_text()

    assert "`_templates/a.md`" in text
    assert "`_templates/b.md`" in text
    assert "`_templates/c.md`" not in text
    assert "first 2" in text


async def test_empty_folder_says_it_holds_no_templates(vault: Path) -> None:
    (vault / "_templates").mkdir()

    text = await _prompt_text()

    assert "holds no templates" in text
    assert "list_documents" not in text


async def test_missing_folder_asks_for_the_template_name(vault: Path) -> None:
    assert not (vault / "_templates").exists()

    text = await _prompt_text()

    assert "ask the user for the name of the template" in text
    assert "list_documents" not in text


async def test_folder_escaping_the_vault_asks_for_the_template_name(
    vault: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write(tmp_path / "elsewhere" / "meeting.md")
    assert (vault.parent / "elsewhere" / "meeting.md").exists()
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_TEMPLATES_FOLDER", "../elsewhere")

    text = await _prompt_text()

    assert "ask the user for the name of the template" in text
    assert "list_documents" not in text
    assert "meeting.md" not in text


async def test_named_template_keeps_the_read_step(vault: Path) -> None:
    _write(vault / "_templates" / "meeting.md")

    text = await _prompt_text({"template_name": "meeting.md"})

    assert "read(path='_templates/meeting.md')" in text


async def test_skips_names_that_break_the_code_span(vault: Path) -> None:
    _write(vault / "_templates" / "daily.md")
    _write(vault / "_templates" / "odd`name.md")

    text = await _prompt_text()

    assert "`_templates/daily.md`" in text
    assert "odd" not in text


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads anything"
)
async def test_unreadable_folder_asks_for_the_template_name(vault: Path) -> None:
    locked = vault / "_templates" / "locked"
    _write(locked / "meeting.md")
    locked.chmod(0)
    try:
        text = await _prompt_text()
    finally:
        locked.chmod(0o755)

    assert "ask the user for the name of the template" in text
    assert "list_documents" not in text


async def test_symlink_loop_does_not_break_the_prompt(vault: Path) -> None:
    _write(vault / "_templates" / "daily.md")
    (vault / "_templates" / "loop.md").symlink_to(vault / "_templates" / "loop.md")

    text = await _prompt_text()

    assert "## Format" in text
    assert "loop.md" not in text


async def test_dot_named_templates_folder_still_lists(
    vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dot names are judged inside the templates folder, not along its own path."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_TEMPLATES_FOLDER", ".templates")
    _write(vault / ".templates" / "meeting.md")

    text = await _prompt_text()

    assert "`.templates/meeting.md`" in text


def _listing_warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        r
        for r in caplog.records
        if r.name == "markdown_vault_mcp.prompts"
        and str(r.msg).startswith("template_listing_failed")
    ]


async def test_folder_outside_the_vault_warns_once_without_traceback(
    vault: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _write(tmp_path / "elsewhere" / "meeting.md")
    assert (vault.parent / "elsewhere").is_dir()
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_TEMPLATES_FOLDER", "../elsewhere")
    caplog.set_level(logging.WARNING, logger="markdown_vault_mcp.prompts")

    first = await _prompt_text()
    second = await _prompt_text()

    assert "ask the user for the name of the template" in first
    assert "ask the user for the name of the template" in second
    [record] = _listing_warnings(caplog)
    assert record.levelno == logging.WARNING
    assert record.args == ("../elsewhere", "outside_vault")
    assert record.exc_info is None


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads anything"
)
async def test_unreadable_folder_warns_once(
    vault: Path, caplog: pytest.LogCaptureFixture
) -> None:
    locked = vault / "_templates" / "locked"
    _write(locked / "meeting.md")
    caplog.set_level(logging.WARNING, logger="markdown_vault_mcp.prompts")
    locked.chmod(0)
    try:
        await _prompt_text()
        await _prompt_text()
    finally:
        locked.chmod(0o755)

    [record] = _listing_warnings(caplog)
    assert record.args == ("_templates", "unreadable")
    assert record.exc_info is None
