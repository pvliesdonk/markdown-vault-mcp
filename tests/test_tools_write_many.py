"""The tools that can change many files: what each asks of the vault and answers.

They are ``rename``, ``move_folder`` and ``replace_text``. What the vault does
with a move is tested in ``test_managers_document_rename.py`` and
``test_managers_document_move.py``, and with a replacement in
``test_text_replace.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import call

import pytest
from fastmcp import Client

from markdown_vault_core._identity import Principal as ChangeAuthor
from markdown_vault_core._identity import current_principal
from markdown_vault_core._okf_write import current_okf_intent
from markdown_vault_core.exceptions import (
    DocumentExistsError,
    DocumentNotFoundError,
    FolderMoveInterruptedError,
    InvalidRequestError,
)
from markdown_vault_core.managers.text_replace import (
    NoteOutcome,
    NoteRefusal,
    PlannedNote,
    ReplacePreview,
    ReplaceRequest,
    ReplaceResult,
    StalePlanError,
)
from markdown_vault_core.types import MoveFolderResult, RenameResult
from markdown_vault_mcp._token_identity import Principal
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools

_PREVIEW = ReplacePreview(
    plan="the plan",
    notes=[PlannedNote("a.md", 2, "-a\n+b\n")],
    refused=[NoteRefusal("b.md", "not UTF-8")],
    replacements=2,
    scanned=3,
)
_APPLIED = ReplaceResult(
    notes=[NoteOutcome("a.md", "applied"), NoteOutcome("b.md", "refused", "why")],
    applied=1,
    skipped=0,
    refused=1,
    missing=0,
)

#: The least a tool needs, the method of the writer that it asks, and an answer.
_CHANGES: dict[str, tuple[str, dict[str, Any], str, Any]] = {
    "rename": (
        "rename",
        {"old_path": "a.md", "new_path": "b.md"},
        "rename",
        RenameResult("a.md", "b.md"),
    ),
    "move a folder": (
        "move_folder",
        {"old_dir": "a", "new_dir": "b"},
        "move_folder",
        MoveFolderResult("a", "b", 1),
    ),
    "preview": ("replace_text", {"pattern": "a"}, "preview_replace", _PREVIEW),
    "replace": (
        "replace_text",
        {"pattern": "a", "dry_run": False, "plan": "p"},
        "apply_replace",
        _APPLIED,
    ),
}


@pytest.mark.small
@pytest.mark.parametrize(
    ("change", "chosen", "asked"),
    [
        (
            "rename",
            {},
            call.rename(
                "a.md",
                "b.md",
                if_match=None,
                update_links=False,
                tolerate_link_rewrites=True,
            ),
        ),
        (
            "rename",
            {"if_match": "e", "update_links": True},
            call.rename(
                "a.md",
                "b.md",
                if_match="e",
                update_links=True,
                tolerate_link_rewrites=True,
            ),
        ),
        ("move a folder", {}, call.move_folder("a", "b")),
        ("preview", {}, call.preview_replace(ReplaceRequest("a"))),
        (
            "preview",
            {"replacement": "b", "paths": ["n.md"], "folders": [""], "regex": True},
            call.preview_replace(ReplaceRequest("a", "b", ("n.md",), ("",), True)),
        ),
        (
            "replace",
            {"replacement": "b", "paths": ["n.md"], "folders": [""], "regex": True},
            call.apply_replace(ReplaceRequest("a", "b", ("n.md",), ("",), True), "p"),
        ),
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
            "rename",
            RenameResult("a.md", "b.md"),
            {"old_path": "a.md", "new_path": "b.md", "updated_links": 0},
        ),
        (
            "rename",
            RenameResult("a.md", "b.md", 2, "why", 1),
            {
                "old_path": "a.md",
                "new_path": "b.md",
                "updated_links": 2,
                "hint": "why",
                "link_rewrites_since_etag": 1,
            },
        ),
        (
            "move a folder",
            MoveFolderResult("a", "b", 3, 2, ["c.md"]),
            {
                "old_dir": "a",
                "new_dir": "b",
                "files_moved": 3,
                "updated_links": 2,
                "failed_links": ["c.md"],
            },
        ),
        (
            "preview",
            _PREVIEW,
            {
                "dry_run": True,
                "plan": "the plan",
                "notes": [
                    {
                        "path": "a.md",
                        "replacements": 2,
                        "diff": "-a\n+b\n",
                        "diff_truncated": False,
                    }
                ],
                "refused": [{"path": "b.md", "reason": "not UTF-8"}],
                "replacements": 2,
                "scanned": 3,
            },
        ),
        (
            "replace",
            _APPLIED,
            {
                "dry_run": False,
                "notes": [
                    {"path": "a.md", "status": "applied", "reason": None},
                    {"path": "b.md", "status": "refused", "reason": "why"},
                ],
                "applied": 1,
                "skipped": 0,
                "refused": 1,
                "missing": 0,
            },
        ),
    ],
    ids=["rename", "rename with notes", "move a folder", "preview", "replace"],
)
async def test_the_answer_is_what_the_vault_did(
    stub_tools: StubTools, change: str, answer: Any, told: dict[str, Any]
) -> None:
    tool, needed, method, _ = _CHANGES[change]
    getattr(stub_tools.vault.writer, method).return_value = answer
    assert (await stub_tools.call(tool, **needed)).structured_content == told


@pytest.mark.small
@pytest.mark.parametrize(
    ("change", "producer"),
    [("rename", None), ("move a folder", None), ("replace", "human:u1")],
)
async def test_a_change_is_made_in_the_name_of_the_caller(
    stub_tools: StubTools,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    producer: str | None,
) -> None:
    """Only a change to the text of a note names a producer as well."""
    tool, needed, method, answer = _CHANGES[change]
    monkeypatch.setattr(
        "markdown_vault_mcp._tools.writer.resolve_mcp_principal",
        lambda: Principal("u1", "Ann", "ann@example.com", "human"),
    )
    seen: list[tuple[Any, str | None]] = []

    def record(*_: Any, **__: Any) -> Any:
        intent = current_okf_intent()
        seen.append((current_principal(), intent.actor if intent else None))
        return answer

    getattr(stub_tools.vault.writer, method).side_effect = record
    await stub_tools.call(tool, **needed)
    assert seen == [(ChangeAuthor("Ann", "ann@example.com"), producer)]


@pytest.mark.small
@pytest.mark.parametrize(
    ("change", "refusal", "told"),
    [
        ("rename", DocumentExistsError("b.md is taken"), "b.md is taken"),
        ("move a folder", InvalidRequestError("b is in a"), "b is in a"),
        # The refusals of a replacement go on with the call to make next.
        (
            "preview",
            InvalidRequestError("No notes."),
            "No notes. Then call replace_text again with dry_run=true.",
        ),
        ("preview", DocumentNotFoundError("no folder n"), "no folder n"),
        (
            "replace",
            StalePlanError("stale"),
            "The plan does not belong to these arguments: they differ from the "
            "dry run's, or the plan was altered, so nothing was written and "
            "resending this call fails again. Call replace_text with the same "
            "arguments and dry_run=true for a new plan, review it, and pass that.",
        ),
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
@pytest.mark.parametrize("plan", [{}, {"plan": ""}], ids=["none", "empty"])
async def test_nothing_is_replaced_without_a_plan(
    stub_tools: StubTools, plan: dict[str, str]
) -> None:
    result = await stub_tools.call("replace_text", pattern="a", dry_run=False, **plan)
    assert result.is_error
    assert "dry_run=false needs plan" in result.content[0].text
    assert stub_tools.vault.writer.mock_calls == []


@pytest.mark.small
@pytest.mark.parametrize(
    ("fault", "partly"),
    [(FolderMoveInterruptedError("a", "b"), True), (TimeoutError("late"), False)],
    ids=["while moving", "before a file moved"],
)
async def test_only_an_interrupted_move_asks_for_a_reindex(
    stub_tools: StubTools,
    caplog: pytest.LogCaptureFixture,
    fault: Exception,
    partly: bool,
) -> None:
    stub_tools.vault.writer.move_folder.side_effect = fault
    result = await stub_tools.call("move_folder", old_dir="a", new_dir="b")
    assert result.is_error
    text = result.content[0].text
    assert ("some files may already be under new_dir" in text) is partly
    assert ("call reindex" in text) is partly
    assert ("move_folder_os_error old_dir=a new_dir=b" in caplog.text) is partly


@pytest.mark.medium  # The server builds a vault of files, with its writer thread.
async def test_the_tools_change_a_vault_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notes = {"a.md": "# A\n", "b.md": "# B\n\n[A](a.md)\n", "from/c.md": "[B](/b.md)\n"}
    (tmp_path / "from").mkdir()
    for path, text in notes.items():
        (tmp_path / path).write_text(text)
    (tmp_path / "p.png").write_bytes(b"\x89PNG")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")

    def content(path: str) -> str:
        return (tmp_path / path).read_text()

    async with Client(make_server()) as client:

        async def ask(tool: str, **arguments: Any) -> dict[str, Any]:
            return (await client.call_tool(tool, arguments)).structured_content

        etag = (await ask("read", path="b.md"))["etag"]
        moved = await ask(
            "rename", old_path="a.md", new_path="n/a.md", update_links=True
        )
        assert moved["updated_links"] == 1
        # That changed the link in b.md, which does not count against its etag.
        crossed = await ask(
            "rename",
            old_path="b.md",
            new_path="b2.md",
            if_match=etag,
            update_links=True,
        )
        assert crossed["link_rewrites_since_etag"] == 1
        assert content("b2.md") == "# B\n\n[A](n/a.md)\n"
        assert content("from/c.md") == "[B](/b2.md)\n"
        image = await ask(
            "rename", old_path="p.png", new_path="q.png", update_links=True
        )
        assert "update_links" in image["hint"]
        assert (tmp_path / "q.png").is_file()

        folder = await ask("move_folder", old_dir="n", new_dir="to")
        assert (folder["files_moved"], folder["failed_links"]) == (1, [])
        assert content("to/a.md") == "# A\n"
        assert content("b2.md") == "# B\n\n[A](to/a.md)\n"

        asked: dict[str, Any] = {
            "pattern": r"# (\w)",
            "replacement": r"# \1!",
            "folders": [""],
            "regex": True,
        }
        preview = await ask("replace_text", **asked)
        assert [note["path"] for note in preview["notes"]] == ["b2.md", "to/a.md"]
        assert content("to/a.md") == "# A\n"
        (tmp_path / "b2.md").write_text("# C\n")
        applied = await ask(
            "replace_text", **asked, dry_run=False, plan=preview["plan"]
        )
        assert (applied["applied"], applied["skipped"]) == (1, 1)
        assert content("to/a.md") == "# A!\n"
        assert content("b2.md") == "# C\n"
