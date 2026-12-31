"""How the folder conventions reach a client.

Which files apply to a path is tested in ``test_conventions.py``. That ``write``,
``edit``, ``append`` and ``fetch`` hand them on is tested with those tools, in
``test_tools_write.py`` and ``test_tools_fetch.py``.
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import TYPE_CHECKING, Any
from unittest.mock import call

import pytest
from fastmcp import Client

from markdown_vault_core.conventions import ConventionEntry
from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.types import NoteContext
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools

_ROOT = ConventionEntry("", "c.md", "root rules")
_FOLDER = ConventionEntry("n", "n/c.md", "rules of n")
_CONTEXT = NoteContext(
    path="n/a.md",
    title="A",
    folder="n",
    frontmatter={},
    modified_at=1.5,
    backlinks=[],
    outlinks=[],
    similar=[],
    folder_notes=[],
    tags={},
)


@pytest.fixture
def debug_log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    """The log, from the level at which a failed lookup is told."""
    caplog.set_level(logging.DEBUG, logger="markdown_vault_mcp._tools._common")
    return caplog


@pytest.mark.small
async def test_a_path_gets_its_conventions_and_no_walk(stub_tools: StubTools) -> None:
    conventions = stub_tools.vault.conventions
    conventions.for_path.return_value = [_ROOT, _FOLDER]
    result = await stub_tools.call("get_conventions", path="n/a.md")
    assert result.structured_content == {
        "path": "n/a.md",
        "conventions": [asdict(_ROOT), asdict(_FOLDER)],
    }
    assert conventions.mock_calls == [call.for_path("n/a.md")]


@pytest.mark.small
@pytest.mark.parametrize(
    ("entries", "folders"),
    [([_ROOT], ["", "n"]), ([], [])],
    ids=["some", "none"],
)
async def test_without_a_path_every_folder_with_conventions_is_named(
    stub_tools: StubTools, entries: list[ConventionEntry], folders: list[str]
) -> None:
    """Both lists are there, and empty, when there are no conventions."""
    conventions = stub_tools.vault.conventions
    conventions.for_path.return_value = entries
    conventions.list_folders.return_value = folders
    result = await stub_tools.call("get_conventions")
    assert result.structured_content == {
        "path": "",
        "conventions": [asdict(entry) for entry in entries],
        "convention_folders": folders,
    }
    assert conventions.for_path.call_args == call("")


@pytest.mark.small
async def test_a_path_the_resolver_refuses_is_told(stub_tools: StubTools) -> None:
    refusal = InvalidRequestError("outside the vault")
    stub_tools.vault.conventions.for_path.side_effect = refusal
    result = await stub_tools.call("get_conventions", path="../a.md")
    assert result.is_error
    assert [block.text for block in result.content] == ["outside the vault"]


@pytest.mark.small
@pytest.mark.parametrize("entries", [[_ROOT, _FOLDER], []], ids=["some", "none"])
async def test_the_context_of_a_note_holds_its_conventions_if_any(
    stub_tools: StubTools, entries: list[ConventionEntry]
) -> None:
    vault = stub_tools.vault
    vault.reader.get_context.return_value = _CONTEXT
    vault.conventions.for_path.return_value = entries
    told = (await stub_tools.call("get_context", path="n/a.md")).structured_content
    rules = {"conventions": [asdict(entry) for entry in entries]} if entries else {}
    assert told == asdict(_CONTEXT) | rules
    assert vault.conventions.mock_calls == [call.for_path("n/a.md")]


@pytest.mark.small
async def test_a_lookup_that_is_refused_leaves_the_answer_whole(
    stub_tools: StubTools, debug_log: pytest.LogCaptureFixture
) -> None:
    vault = stub_tools.vault
    vault.reader.get_context.return_value = _CONTEXT
    vault.conventions.for_path.side_effect = InvalidRequestError("outside")
    result = await stub_tools.call("get_context", path="n/a.md")
    assert result.structured_content == asdict(_CONTEXT)
    assert "conventions_lookup_failed path=n/a.md" in debug_log.messages


@pytest.mark.medium  # The server builds a vault of files, with its writer thread.
async def test_the_conventions_on_disk_guide_a_write_and_stay_out_of_the_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file has a hidden name; the older name, without a dot, still counts."""
    (tmp_path / "n").mkdir()
    (tmp_path / ".conventions.md").write_text("Root zebra.\n")
    (tmp_path / "n" / "a.md").write_text("# A zebra\n")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
    async with Client(make_server()) as client:

        async def ask(tool: str, **arguments: Any) -> Any:
            result = await client.call_tool(tool, arguments, raise_on_error=False)
            if result.is_error:
                return result.content[0].text
            assert result.structured_content is not None
            return result.structured_content

        async def rules_told_by_write(path: str) -> list[str]:
            told = await ask("write", path=path, content="# New\n")
            return [entry["content"].strip() for entry in told["conventions"]]

        assert await rules_told_by_write("n/b.md") == ["Root zebra."]
        # What a client writes under the older name counts from the next call on.
        await ask("write", path="n/_conventions.md", content="Zebra of n.\n")
        assert await rules_told_by_write("n/c.md") == ["Root zebra.", "Zebra of n."]
        told = await ask("get_conventions")
        assert told["convention_folders"] == ["", "n"]
        assert "Zebra of n." in (await ask("read", path="n/_conventions.md"))["content"]
        refused = await ask("write", path=".conventions.md", content="Mine.\n")
        assert "closed to clients" in refused
        assert (tmp_path / ".conventions.md").read_text() == "Root zebra.\n"

        listed = await ask("list_documents", wait_for_pending_writes=True)
        paths = [note["path"] for note in listed["result"]]
        assert paths == ["n/a.md", "n/b.md", "n/c.md"]
        found = await ask("search", query="zebra", wait_for_pending_writes=True)
        assert [hit["path"] for hit in found["result"]] == ["n/a.md"]
