"""The history tools: what each asks of the vault and answers.

What a listing or a diff holds is tested in ``test_git_query.py`` and the
``test_git_reading_port*.py`` files, a note at a revision in
``test_git_revision.py``, and ``read`` in ``test_tools_reading.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import call

import pytest
from fastmcp import Client

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.types import HistoryEntry, RevisionDiff
from tests.fixtures.git import _git_commit
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.stub_tools import StubTools


@pytest.mark.small
@pytest.mark.parametrize(
    ("tool", "arguments", "asked"),
    [
        ("get_history", {}, call.get_history(None, since=None, until=None, limit=20)),
        (
            "get_history",
            {"path": "a.md", "since": "yesterday", "until": "now", "limit": 5},
            call.get_history("a.md", since="yesterday", until="now", limit=5),
        ),
        (
            "get_diff",
            {"path": "a.md"},
            call.get_diff(
                "a.md",
                since_revision=None,
                since_timestamp=None,
                per_revision=False,
                limit=None,
            ),
        ),
        (
            "get_diff",
            {
                "path": "a.md",
                "since_revision": "ab",
                "since_timestamp": "yesterday",
                "per_revision": True,
                "limit": 5,
            },
            call.get_diff(
                "a.md",
                since_revision="ab",
                since_timestamp="yesterday",
                per_revision=True,
                limit=5,
            ),
        ),
    ],
)
async def test_a_request_reaches_the_vault(
    stub_tools: StubTools, tool: str, arguments: dict[str, Any], asked: Any
) -> None:
    getattr(stub_tools.vault.reader, tool).return_value = []
    assert not (await stub_tools.call(tool, **arguments)).is_error
    assert stub_tools.vault.reader.mock_calls == [asked]


@pytest.mark.small
@pytest.mark.parametrize(
    ("tool", "answer", "told"),
    [
        (
            "get_history",
            [HistoryEntry("ab", "2026-01-01T00:00:00Z", "Ann", "edit", ["a.md"])],
            {
                "revisions": [
                    {
                        "revision": "ab",
                        "timestamp": "2026-01-01T00:00:00Z",
                        "author": "Ann",
                        "message": "edit",
                        "paths_changed": ["a.md"],
                    }
                ],
                "total": 1,
            },
        ),
        (
            "get_diff",
            [RevisionDiff("ab", "2026-01-01T00:00:00Z", "edit", "+x")],
            {
                "revisions": [
                    {
                        "revision": "ab",
                        "timestamp": "2026-01-01T00:00:00Z",
                        "message": "edit",
                        "diff": "+x",
                    }
                ],
                "total": 1,
            },
        ),
        ("get_diff", [], {"revisions": [], "total": 0}),
        ("get_diff", "+x", {"diff": "+x"}),
    ],
    ids=["history", "a diff for each revision", "no revision", "one diff"],
)
async def test_an_answer_names_what_it_holds(
    stub_tools: StubTools, tool: str, answer: Any, told: dict[str, Any]
) -> None:
    """A revision has one name, and no list stands under ``result`` (#2502)."""
    getattr(stub_tools.vault.reader, tool).return_value = answer
    result = await stub_tools.call(tool, path="a.md")
    assert result.structured_content == told


@pytest.mark.small
@pytest.mark.parametrize("tool", ["get_history", "get_diff"])
async def test_what_the_vault_refuses_is_told_to_the_client(
    stub_tools: StubTools, tool: str
) -> None:
    refusal = InvalidRequestError("not a supported date")
    getattr(stub_tools.vault.reader, tool).side_effect = refusal
    result = await stub_tools.call(tool, path="a.md")
    assert result.is_error
    assert [block.text for block in result.content] == ["not a supported date"]


@pytest.mark.small
@pytest.mark.parametrize("name", ["since_sha", "per_commit"])
async def test_the_names_before_2502_are_unknown_arguments(
    stub_tools: StubTools, name: str
) -> None:
    result = await stub_tools.call("get_diff", path="a.md", **{name: "1"})
    assert result.is_error
    text = result.content[0].text
    assert name in text
    assert "Unexpected keyword argument" in text
    assert stub_tools.vault.reader.mock_calls == []


@pytest.mark.medium  # The server builds a vault on a git repository.
async def test_a_revision_is_passed_on_as_it_was_given(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From a listing, or from the write that replaced it, to a diff and a read."""
    oldest = _git_commit(git_repo, "a.md", "one\n", "write one")
    newest = _git_commit(git_repo, "a.md", "two\n", "write two")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(git_repo))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
    async with Client(make_server()) as client:

        async def ask(tool: str, **arguments: Any) -> dict[str, Any]:
            return (await client.call_tool(tool, arguments)).structured_content

        listed = (await ask("get_history", path="a.md"))["revisions"]
        assert [entry["revision"] for entry in listed] == [newest, oldest]
        assert (await ask("get_history", until="2000-01-01"))["total"] == 0

        since = {"path": "a.md", "since_revision": oldest}
        assert "\n-one\n+two" in (await ask("get_diff", **since))["diff"]
        each = (await ask("get_diff", **since, per_revision=True))["revisions"]
        assert [entry["revision"] for entry in each] == [newest]

        old = await ask("read", path="a.md", revision=oldest)
        assert (old["content"], old["revision"]) == ("one\n", oldest)

        etag = (await ask("read", path="a.md"))["etag"]
        written = await ask("write", path="a.md", content="three\n", if_match=etag)
        assert written["previous_revision"] == newest
        appended = await ask("append", path="a.md", content="four\n")
        assert "previous_revision" not in appended
