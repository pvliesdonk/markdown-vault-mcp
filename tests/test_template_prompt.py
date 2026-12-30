"""The ``create_from_template`` prompt: what it asks for, and the templates it lists.

Its arguments, tag and icon are tested with the other prompts, in
``tests/test_prompts.py``.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP
from fastmcp.prompts.function_prompt import FunctionPrompt

from markdown_vault_mcp import prompts
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.prompts import register_domain_prompts
from tests.server_factory import make_server

_ASKS = "ask the user for the name of the template"


async def _text(
    name: str = "", *, folder: str | None = "_templates", vault: Path | None = None
) -> str:
    """The prompt's text, without the thread on which FastMCP asks for it."""
    server = FastMCP("prompts")
    register_domain_prompts(server, folder, None, source_dir=vault)
    prompt = await server.get_prompt("create_from_template")
    assert isinstance(prompt, FunctionPrompt)
    return prompt.fn(template_name=name)  # type: ignore[no-any-return]


def _listed(text: str) -> list[str]:
    return re.findall(r"^   - `(.*)`$", text, re.MULTILINE)


@pytest.mark.small
async def test_the_prompt_leads_to_a_note_by_the_conventions() -> None:
    text = await _text("meeting.md")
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
async def test_a_named_template_is_read_inside_the_folder(name: str, path: str) -> None:
    assert f"start with `read(path='{path}')`" in await _text(name)


@pytest.mark.small
@pytest.mark.parametrize(
    ("folder", "vault"),
    [("_templates", None), (None, Path("/vault"))],
    ids=["no vault", "no folder"],
)
async def test_without_a_folder_to_list_the_user_is_asked(
    folder: str | None, vault: Path | None
) -> None:
    text = await _text(folder=folder, vault=vault)
    assert _ASKS in text
    assert "read(path='<templates_folder>/<template_name>')" in text
    # No tool lists templates: they are the vault's metadata (#1442).
    assert "list_documents" not in text


# ---------------------------------------------------------------------------
# The listing (#2608). These tests are medium: it is read from the disk itself.
# ---------------------------------------------------------------------------


def _write(path: Path, text: str = "# Template\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.mark.medium
async def test_the_templates_of_the_folder_are_listed(tmp_path: Path) -> None:
    """Those with a name that shows; a dot in the folder's own name hides none."""
    vault = tmp_path / "vault"
    folder = vault / ".templates"
    for name in (
        "meeting.md",
        "daily.md",
        "people/contact.md",
        ".draft.md",
        ".old/weekly.md",
        "notes.txt",
        "a`tick.md",
        "a\nline.md",
        "a`folder/inside.md",
    ):
        _write(folder / name)
    _write(tmp_path / "outside" / "secret.md")
    (folder / "same.md").symlink_to(folder / "daily.md")
    (folder / "linked.md").symlink_to(tmp_path / "outside" / "secret.md")
    (folder / "linked").symlink_to(tmp_path / "outside", target_is_directory=True)
    (folder / "again").symlink_to(folder / "people", target_is_directory=True)
    (folder / "loop.md").symlink_to(folder / "loop.md")
    text = await _text(folder=".templates", vault=vault)
    assert _listed(text) == [
        ".templates/daily.md",
        ".templates/meeting.md",
        ".templates/same.md",
        ".templates/people/contact.md",
    ]
    assert "line.md" not in text  # _listed does not see a name cut in two.


@pytest.mark.medium
async def test_nothing_is_listed_for_a_named_template(tmp_path: Path) -> None:
    _write(tmp_path / "_templates" / "meeting.md")
    text = await _text("meeting.md", vault=tmp_path)
    assert "start with `read(path='_templates/meeting.md')`" in text
    assert _listed(text) == []


@pytest.mark.medium
@pytest.mark.parametrize("count", [50, 51])
async def test_a_long_list_is_cut_and_says_so(tmp_path: Path, count: int) -> None:
    names = [f"_templates/{number:02}.md" for number in range(count)]
    for name in names:
        _write(tmp_path / name)
    text = await _text(vault=tmp_path)
    assert _listed(text) == names[:50]
    assert ("These are the first 50; if none fits, ask" in text) is (count > 50)


@pytest.mark.medium
async def test_a_folder_without_templates_says_so(tmp_path: Path) -> None:
    (tmp_path / "_templates").mkdir()
    text = await _text(vault=tmp_path)
    assert "the templates folder `_templates` holds no templates" in text
    assert _ASKS not in text


def _warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == prompts.__name__]


@pytest.mark.medium
async def test_without_the_folder_the_user_is_asked(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    text = await _text(vault=tmp_path)
    assert _ASKS in text
    assert "list_documents" not in text
    assert _warnings(caplog) == []


@pytest.mark.medium
@pytest.mark.parametrize(
    ("folder", "reason"),
    [
        ("../elsewhere", "outside_vault"),
        pytest.param(
            "locked",
            "unreadable",
            marks=pytest.mark.skipif(
                not hasattr(os, "geteuid") or os.geteuid() == 0,
                reason="root reads anything",
            ),
        ),
    ],
)
async def test_a_folder_that_cannot_be_listed_is_logged_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    folder: str,
    reason: str,
) -> None:
    monkeypatch.setattr(prompts, "_TEMPLATE_LISTING_WARNED", set())
    vault = tmp_path / "vault"
    _write(tmp_path / "elsewhere" / "meeting.md")
    _write(vault / "locked" / "inner" / "meeting.md")
    (vault / "locked" / "inner").chmod(0)
    try:
        texts = [await _text(folder=folder, vault=vault) for _ in range(2)]
    finally:
        (vault / "locked" / "inner").chmod(0o755)
    for text in texts:
        assert _ASKS in text
        assert "meeting.md" not in text
    [record] = _warnings(caplog)
    assert record.levelno == logging.WARNING
    assert record.getMessage() == (
        f"template_listing_failed folder={folder} reason={reason}"
    )
    assert record.exc_info is None


@pytest.mark.medium  # Builds a server on a vault of files, with its writer thread.
async def test_a_listed_template_can_be_read_though_it_is_not_indexed(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "_t" / "meeting.md", "# Meeting\n\nAgenda\n")
    config = ProjectConfig(
        source_dir=tmp_path, templates_folder="_t/", index_exclude=["_t/**"]
    )
    async with Client(make_server(config=config)) as client:
        prompt = await client.get_prompt("create_from_template")
        [path] = _listed(prompt.messages[0].content.text)  # type: ignore[union-attr]
        assert path == "_t/meeting.md"
        note = await client.call_tool("read", {"path": path})
    assert "Agenda" in note.structured_content["content"]  # type: ignore[index]
