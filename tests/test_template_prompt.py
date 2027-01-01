"""The ``create_from_template`` prompt: what it asks for, and the templates it lists.

Its arguments, tag and icon are tested with the other prompts, in
``tests/test_prompts.py``.
"""

from __future__ import annotations

import logging
import re
from contextlib import nullcontext
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client, FastMCP

from markdown_vault_core import InvalidRequestError
from markdown_vault_mcp import prompts
from markdown_vault_mcp.config import ProjectConfig
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools

_ASKS = "ask the user for the name of the template"


async def _text(stub_tools: StubTools, name: str = "") -> str:
    return await stub_tools.prompt("create_from_template", template_name=name)


def _listed(text: str) -> list[str]:
    return re.findall(r"^   - `(.*)`$", text, re.MULTILINE)


@pytest.mark.small
async def test_the_prompt_leads_to_a_note_by_the_conventions(
    stub_tools: StubTools,
) -> None:
    text = await _text(stub_tools, "meeting.md")
    says = [
        "Templates folder: `_templates`",
        "Requested template_name: 'meeting.md'",
        "Call `get_conventions(path='')`",
        "call `get_conventions(path=<target folder>)`",
        "the owner's conventions override the template",
        "Call `read(path=<target note path>)` to check the destination",
        "call `write(path=..., content=..., frontmatter=...)`",
        "if_match=<destination read etag>",
        "Never overwrite an existing file without explicit user confirmation",
        "discover -> read -> fill -> write",
    ]
    assert [part for part in says if part not in text] == []


@pytest.mark.small
@pytest.mark.parametrize(
    ("name", "path"),
    [
        ("meeting.md", "_templates/meeting.md"),
        (" people/contact.md ", "_templates/people/contact.md"),
        ("daily\\standup.md", "_templates/daily/standup.md"),
        ("/meeting.md", "_templates/meeting.md"),
        ("/../notes/meeting.md", "_templates/notes/meeting.md"),
        ("team/../daily.md", "_templates/daily.md"),
    ],
)
async def test_a_named_template_is_read_inside_the_folder(
    stub_tools: StubTools, name: str, path: str
) -> None:
    text = await _text(stub_tools, name)
    assert f"start with `read(path='{path}')`" in text
    assert _listed(text) == []
    stub_tools.vault.list_templates.assert_not_called()


@pytest.mark.small
async def test_without_a_folder_to_list_the_user_is_asked(
    stub_tools: StubTools, caplog: pytest.LogCaptureFixture
) -> None:
    stub_tools.vault.list_templates.return_value = None
    text = await _text(stub_tools)
    assert _ASKS in text
    assert "read(path='<templates_folder>/<template_name>')" in text
    # No tool lists templates: they are the vault's metadata (#1442).
    assert "list_documents" not in text
    assert _warnings(caplog) == []


# --- the listing (#2608); what a vault lists is in tests/test_templates.py ---


@pytest.mark.small
async def test_the_templates_are_listed(stub_tools: StubTools) -> None:
    """Without a name that would break out of the code span it is shown in."""
    stub_tools.vault.list_templates.return_value = [
        "_templates/daily.md",
        "_templates/a`tick.md",
        "_templates/a\nline.md",
        "_templates/people/contact.md",
    ]
    text = await _text(stub_tools)
    assert _listed(text) == ["_templates/daily.md", "_templates/people/contact.md"]
    assert "line.md" not in text  # _listed does not see a name cut in two.


@pytest.mark.medium  # A server of its own lists the folder in a worker thread.
@pytest.mark.parametrize("folder", ["./_t", "_t//", "."])
async def test_any_spelling_of_the_folder_checks_the_whole_name(
    stub_tools: StubTools, folder: str
) -> None:
    """The vault spells each path in its shortest form, whatever the setting says."""
    server = FastMCP(
        "one folder", lifespan=lambda _: nullcontext({"service": stub_tools.service})
    )
    prompts.register_domain_prompts(server, folder, None)
    tick = (PurePosixPath(folder) / "`tick.md").as_posix()
    stub_tools.vault.list_templates.return_value = [tick, "_t/daily.md"]
    assert _listed(await _text(stub_tools._replace(server=server))) == ["_t/daily.md"]


@pytest.mark.small
@pytest.mark.parametrize("count", [50, 51])
async def test_a_long_list_is_cut_and_says_so(
    stub_tools: StubTools, count: int
) -> None:
    names = [f"_templates/{number:02}.md" for number in range(count)]
    stub_tools.vault.list_templates.return_value = names
    text = await _text(stub_tools)
    assert _listed(text) == names[:50]
    assert ("These are the first 50; if none fits, ask" in text) is (count > 50)


@pytest.mark.small
async def test_a_folder_without_templates_says_so(stub_tools: StubTools) -> None:
    stub_tools.vault.list_templates.return_value = []
    text = await _text(stub_tools)
    assert "the templates folder `_templates` holds no templates" in text
    assert _ASKS not in text


def _warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == prompts.__name__]


@pytest.mark.small
@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (InvalidRequestError("outside"), "outside_vault"),
        (PermissionError("locked"), "unreadable"),
    ],
    ids=["outside", "unreadable"],
)
async def test_a_folder_that_cannot_be_listed_is_logged_once(
    stub_tools: StubTools,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    reason: str,
) -> None:
    monkeypatch.setattr(prompts, "_TEMPLATE_LISTING_WARNED", set())
    stub_tools.vault.list_templates.side_effect = error
    for _ in range(2):
        assert _ASKS in await _text(stub_tools)
    [record] = _warnings(caplog)
    assert record.levelno == logging.WARNING
    assert record.getMessage() == (
        f"template_listing_failed folder=_templates reason={reason}"
    )
    assert record.exc_info is None


@pytest.mark.medium  # Builds a server on a vault of files, with its writer thread.
async def test_a_listed_template_can_be_read_though_it_is_not_indexed(
    tmp_path: Path,
) -> None:
    (tmp_path / "_t").mkdir()
    (tmp_path / "_t" / "meeting.md").write_text("# Meeting\n\nAgenda\n")
    config = ProjectConfig(
        source_dir=tmp_path, templates_folder="_t/", index_exclude=["_t/**"]
    )
    async with Client(make_server(config=config)) as client:
        prompt = await client.get_prompt("create_from_template")
        [path] = _listed(prompt.messages[0].content.text)  # type: ignore[union-attr]
        assert path == "_t/meeting.md"
        note = await client.call_tool("read", {"path": path})
    assert "Agenda" in note.structured_content["content"]  # type: ignore[index]
