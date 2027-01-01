"""The tools that change one file: what each asks of the vault and answers.

What a change does to a file is tested in ``test_managers_document_write.py``
and ``test_managers_document.py``, and the match of an edit in
``test_utils_text_edit.py``. ``test_write_remote_health.py`` has the warning
about a remote that cannot be reached.
"""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Any
from unittest.mock import call

import pytest
from fastmcp import Client

from markdown_vault_core import ConventionEntry
from markdown_vault_core._identity import Principal as ChangeAuthor
from markdown_vault_core._identity import current_principal
from markdown_vault_core._okf_write import current_okf_intent
from markdown_vault_core.exceptions import (
    ConcurrentModificationError,
    DocumentExistsError,
    DocumentNotFoundError,
    EditConflictError,
)
from markdown_vault_core.types import DeleteResult, EditResult, WriteResult
from markdown_vault_mcp._token_identity import Principal
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools

_RAW = b"\x89PNG\xff"
_BASE64 = base64.b64encode(_RAW).decode("ascii")

#: What a tool asks of the writer when the client names only what it must.
_WRITE = {"frontmatter": None, "if_match": None, "report_unresolved_links": False}
_APPEND = {
    "if_match": None,
    "create_if_missing": False,
    "report_unresolved_links": False,
}
_EDIT = {
    "old_text": None,
    "new_text": "",
    "if_match": None,
    "line_start": None,
    "line_end": None,
    "report_unresolved_links": False,
}

#: The least a tool needs, the method of the writer that it asks, and an answer.
_CHANGES: dict[str, tuple[str, dict[str, Any], str, Any]] = {
    "write": ("write", {"path": "n/a.md"}, "write", WriteResult("n/a.md", True)),
    "write an attachment": (
        "write",
        {"path": "n/p.png", "content_base64": _BASE64},
        "write_attachment",
        WriteResult("n/p.png", True),
    ),
    "append": (
        "append",
        {"path": "n/a.md", "content": "x"},
        "append",
        WriteResult("n/a.md", False),
    ),
    "edit": ("edit", {"path": "n/a.md"}, "edit", EditResult("n/a.md", 1)),
    "delete": ("delete", {"path": "n/a.md"}, "delete", DeleteResult("n/a.md")),
}
#: The changes to the text of a note.
_TEXT = ("write", "append", "edit")


@pytest.mark.small
@pytest.mark.parametrize(
    ("change", "chosen", "asked"),
    [
        ("write", {}, call.write("n/a.md", "", **_WRITE)),
        (
            "write",
            {"content": "# A\n", "frontmatter": {"title": "T"}, "if_match": "e"},
            call.write(
                "n/a.md",
                "# A\n",
                **{**_WRITE, "frontmatter": {"title": "T"}, "if_match": "e"},
            ),
        ),
        (
            "write an attachment",
            {},
            call.write_attachment("n/p.png", _RAW, if_match=None),
        ),
        (
            "write an attachment",
            {"if_match": "e"},
            call.write_attachment("n/p.png", _RAW, if_match="e"),
        ),
        ("append", {}, call.append("n/a.md", "x", **_APPEND)),
        (
            "append",
            {"if_match": "e", "create_if_missing": True},
            call.append(
                "n/a.md", "x", **{**_APPEND, "if_match": "e", "create_if_missing": True}
            ),
        ),
        ("edit", {}, call.edit("n/a.md", **_EDIT)),
        (
            "edit",
            {
                "old_text": "a",
                "new_text": "b",
                "if_match": "e",
                "line_start": 1,
                "line_end": 2,
            },
            call.edit(
                "n/a.md",
                old_text="a",
                new_text="b",
                if_match="e",
                line_start=1,
                line_end=2,
                report_unresolved_links=False,
            ),
        ),
        ("delete", {}, call.delete("n/a.md", if_match=None)),
        ("delete", {"if_match": "e"}, call.delete("n/a.md", if_match="e")),
    ],
)
async def test_a_change_reaches_the_vault(
    stub_tools: StubTools, change: str, chosen: dict[str, Any], asked: Any
) -> None:
    tool, needed, method, answer = _CHANGES[change]
    getattr(stub_tools.vault.writer, method).return_value = answer
    result = await stub_tools.call(tool, **needed, **chosen)
    assert not result.is_error
    assert stub_tools.vault.writer.mock_calls == [asked]


@pytest.mark.small
@pytest.mark.parametrize(
    ("change", "answer", "told"),
    [
        (
            "write",
            WriteResult("n/a.md", created=True),
            {"path": "n/a.md", "created": True},
        ),
        (
            "write",
            WriteResult(
                "n/a.md",
                created=False,
                previous_revision="abcd",
                missing_required_fields=["title"],
            ),
            {
                "path": "n/a.md",
                "created": False,
                "previous_revision": "abcd",
                "missing_required_fields": ["title"],
            },
        ),
        (
            "write an attachment",
            WriteResult("n/p.png", created=True),
            {"path": "n/p.png", "created": True},
        ),
        (
            "append",
            WriteResult("n/a.md", created=False),
            {"path": "n/a.md", "created": False},
        ),
        (
            "edit",
            EditResult("n/a.md", 1, "normalized"),
            {"path": "n/a.md", "replacements": 1, "match_type": "normalized"},
        ),
        ("delete", DeleteResult("n/a.md"), {"path": "n/a.md"}),
    ],
)
async def test_an_answer_leaves_out_what_says_nothing(
    stub_tools: StubTools, change: str, answer: Any, told: dict[str, Any]
) -> None:
    tool, needed, method, _ = _CHANGES[change]
    getattr(stub_tools.vault.writer, method).return_value = answer
    assert (await stub_tools.call(tool, **needed)).structured_content == told


@pytest.mark.small
@pytest.mark.parametrize("change", _TEXT)
async def test_a_link_report_that_could_not_be_made_is_told(
    stub_tools: StubTools, change: str
) -> None:
    tool, needed, method, answer = _CHANGES[change]
    stub_tools.configure(report_unresolved_links=True)
    asked = getattr(stub_tools.vault.writer, method)
    asked.return_value = answer
    result = await stub_tools.call(tool, **needed)
    assert asked.call_args.kwargs["report_unresolved_links"] is True
    assert result.structured_content["unresolved_links"] is None


@pytest.mark.small
@pytest.mark.parametrize("change", _CHANGES)
async def test_new_text_comes_with_the_conventions_of_its_folder(
    stub_tools: StubTools, change: str
) -> None:
    tool, needed, method, answer = _CHANGES[change]
    vault = stub_tools.vault
    vault.get_conventions.return_value = [ConventionEntry("n", "n/c.md", "rules")]
    getattr(vault.writer, method).return_value = answer
    told = (await stub_tools.call(tool, **needed)).structured_content
    rules = [{"folder": "n", "path": "n/c.md", "content": "rules"}]
    assert told.get("conventions") == (rules if change in _TEXT else None)


async def _named_to_the_library(
    stub_tools: StubTools, patch: pytest.MonkeyPatch, change: str, caller: Principal
) -> tuple[Any, str | None]:
    """Make *change* as *caller*; return the author and producer the vault gets."""
    tool, needed, method, answer = _CHANGES[change]
    seen: list[tuple[Any, str | None]] = []

    def record(*_: Any, **__: Any) -> Any:
        intent = current_okf_intent()
        seen.append((current_principal(), intent.actor if intent else None))
        return answer

    patch.setattr(
        "markdown_vault_mcp._tools.writer.resolve_mcp_principal", lambda: caller
    )
    getattr(stub_tools.vault.writer, method).side_effect = record
    await stub_tools.call(tool, **needed)
    [named] = seen
    return named


@pytest.mark.small
@pytest.mark.parametrize("change", _CHANGES)
async def test_a_change_is_made_in_the_name_of_the_caller(
    stub_tools: StubTools, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """Only a change to the text of a note names a producer as well."""
    ann = Principal("u1", "Ann", "ann@example.com", "human")
    author, producer = await _named_to_the_library(stub_tools, monkeypatch, change, ann)
    assert author == ChangeAuthor("Ann", "ann@example.com")
    assert producer == ("human:u1" if change in _TEXT else None)


@pytest.mark.small
async def test_a_caller_that_is_no_person_names_no_producer(
    stub_tools: StubTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library then stamps its own default, the tool actor (#1463)."""
    bot = Principal("bot", None, None, "service")
    named = await _named_to_the_library(stub_tools, monkeypatch, "write", bot)
    assert named == (ChangeAuthor(None, None), None)


@pytest.mark.small
@pytest.mark.parametrize(
    ("change", "refusal", "told"),
    [
        ("write", DocumentExistsError("pass if_match"), "pass if_match"),
        (
            "write an attachment",
            ConcurrentModificationError("n/p.png", "old", "new"),
            "'n/p.png' changed since etag 'old' was read, so resending this call "
            "fails again. Call read for the current text and etag, reapply the "
            "change, and pass the new etag as if_match.",
        ),
        ("append", DocumentNotFoundError("no n/a.md"), "no n/a.md"),
        ("edit", DocumentNotFoundError("no n/a.md"), "no n/a.md"),
        ("edit", EditConflictError("old_text twice"), "old_text twice"),
        (
            "edit",
            EditConflictError(
                "old_text not found",
                closest_match_line=3,
                first_diff_char=0,
                expected_snippet="fax",
                found_snippet="",
            ),
            "old_text not found\nclosest_match_line: 3\nfirst_diff_at_char: 0\n"
            "expected: 'fax'\nfound: ''",
        ),
        ("delete", DocumentNotFoundError("no n/a.md"), "no n/a.md"),
    ],
)
async def test_what_the_vault_refuses_is_told_to_the_client(
    stub_tools: StubTools, change: str, refusal: Exception, told: str
) -> None:
    tool, needed, method, _ = _CHANGES[change]
    getattr(stub_tools.vault.writer, method).side_effect = refusal
    result = await stub_tools.call(tool, **needed)
    assert result.is_error
    assert result.content[0].text == told


@pytest.mark.small
@pytest.mark.parametrize(
    ("content", "told"),
    [
        ({}, "content_base64 is required"),
        ({"content": "text"}, "content_base64 is required"),
        ({"content_base64": "!!!invalid!!!"}, "Invalid base64"),
    ],
    ids=["nothing", "text", "no base64"],
)
async def test_an_attachment_needs_its_bytes(
    stub_tools: StubTools, content: dict[str, str], told: str
) -> None:
    result = await stub_tools.call("write", path="p.png", **content)
    assert result.is_error
    assert told in result.content[0].text
    assert stub_tools.vault.writer.mock_calls == []


@pytest.mark.small
@pytest.mark.parametrize(
    ("cap", "size", "written"),
    [(1024, 1024, True), (1024, 1025, False), (0, 1025, True)],
    ids=["at the cap", "over the cap", "no cap"],
)
async def test_an_attachment_is_written_up_to_the_cap(
    stub_tools: StubTools, cap: int, size: int, written: bool
) -> None:
    vault = stub_tools.vault
    stub_tools.configure(max_attachment_size_mb=cap / 1024 / 1024)
    vault.writer.write_attachment.return_value = WriteResult("p.png", created=True)
    raw = base64.b64encode(b"x" * size).decode("ascii")
    result = await stub_tools.call("write", path="p.png", content_base64=raw)
    assert result.is_error is not written
    assert vault.writer.write_attachment.called is written
    if not written:
        assert "is 1,025 bytes, over the 1,024-byte limit" in result.content[0].text


@pytest.mark.medium  # The server builds a vault of files, with its writer thread.
async def test_the_tools_change_a_vault_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB", str(16 / 2**20))
    async with Client(make_server()) as client:

        async def ask(tool: str, path: str, **more: Any) -> Any:
            result = await client.call_tool(
                tool, {"path": path, **more}, raise_on_error=False
            )
            return result.content[0].text if result.is_error else result.data

        def content(path: str) -> bytes:
            return (tmp_path / path).read_bytes()

        front = {"title": "A"}
        made = await ask("write", "n/a.md", content="one — two\n", frontmatter=front)
        assert made["created"] is True
        edited = await ask("edit", "n/a.md", old_text="one - two", new_text="three")
        assert edited["match_type"] == "normalized"
        await ask("append", "n/a.md", content="four\n")
        assert content("n/a.md").decode().endswith("\nthree\nfour\n")
        await ask("edit", "n/a.md", new_text="# A\n", line_start=1, line_end=3)
        assert "closest_match_line" in await ask("edit", "n/a.md", old_text="# B\nfour")
        assert content("n/a.md").startswith(b"# A\n")

        fresh = await ask("append", "new.md", content="x\n", create_if_missing=True)
        assert fresh["created"] is True

        # By default a file is replaced only as the version that was read.
        encoded = base64.b64encode(b"new").decode("ascii")
        await ask("write", "p.png", content_base64=_BASE64)
        for path, new in {
            "n/a.md": {"content": "new"},
            "p.png": {"content_base64": encoded},
        }.items():
            old = content(path)
            assert "if_match" in await ask("write", path, **new)
            for tool, more in [("write", new), ("delete", {})]:
                stale = await ask(tool, path, **more, if_match="stale")
                assert "changed since etag 'stale'" in stale
            assert content(path) == old
            etag = (await ask("read", path))["etag"]
            replaced = await ask("write", path, **new, if_match=etag)
            assert replaced["created"] is False
            assert content(path).rstrip() == b"new"
            assert await ask("delete", path) == {"path": path}
            assert not (tmp_path / path).exists()

        # The cap that is set counts for a write and for a read.
        (tmp_path / "big.png").write_bytes(b"x" * 17)
        big = base64.b64encode(b"x" * 17).decode("ascii")
        for refused in (
            await ask("write", "p.png", content_base64=big),
            await ask("read", "big.png"),
        ):
            assert "17 bytes, over the 16-byte limit" in refused
