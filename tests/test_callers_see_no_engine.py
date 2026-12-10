"""A caller is told about its remote and its history in the model's words (#2502).

The version-control north star, "What callers see": a caller "is not told
which engine keeps the history, and nothing invites it to infer one".  These
tests read what a client of a vault that keeps a history and synchronises
receives (the tool listing, the server instructions, results and refusals)
and fail on a word that only means something in git.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from markdown_vault_mcp.git.health import SyncHealth
from tests.fixtures.git import _run_git
from tests.fixtures.git_health import _parse_tool_data, _seed_remote_commit
from tests.fixtures.git_health import managed_vault as managed_vault
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from tests.fixtures.git import GitRepoPair

#: The words #2502 takes out of a caller's hearing, with their inflections.
_OUTGOING = re.compile(
    r"(?<![A-Za-z0-9])("
    r"git|shas?|commit(?:s|ted|ting)?|uncommitted|head|branch(?:es)?|"
    r"fetch(?:es|ed|ing)?|fast[-_ ]forward(?:s|ed)?|rebas(?:e|es|ed|ing)|"
    r"working tree|worktree|clon(?:e|es|ed|ing)"
    r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)

#: Where an outgoing word is still served, the word, and why it stays.
_LISTING_EXCEPTIONS: dict[tuple[str, str], str] = {
    # The tool downloads a URL into the vault: the word is the web's, not the
    # engine's, and renaming a tool is not what #2502 settles.
    ("fetch/name", "fetch"): "the tool's name",
    ("fetch/title", "fetch"): "the tool's title, 'Fetch to Vault'",
    ("fetch/annotations/title", "fetch"): "the same title, as an annotation",
    # "SHA-256" names the hash an etag is, which a caller may compute itself.
    ("read/inputSchema/properties/include_content/description", "sha"): "SHA-256",
    # The tag gates registration on a synchronising vault; it is metadata a
    # client filters on, not text a model reads.
    ("sync_now/_meta/fastmcp/tags", "git"): "the tag 'git-managed'",
}

#: A unified diff's file header, as the engine renders it.  The north star
#: tolerates git appearing in a result; the diff text is the one place it does.
_DIFF_HEADER = re.compile(r'diff --git a/[^\\"]*')
#: A revision identifier, opaque to the caller, and so never read as words.
_REVISION = re.compile(r"\b[0-9a-f]{7,64}\b")
#: The server's own author name on the revisions it records.
_SERVER_AUTHOR = "markdown-vault-mcp"


def _hits(node: Any, where: str = "") -> Iterator[tuple[str, str]]:
    """Yield ``(where, word)`` for each outgoing word in *node*, keys included."""
    if isinstance(node, dict):
        for key, value in node.items():
            for found in _OUTGOING.findall(str(key)):
                yield where, found.lower()
            yield from _hits(value, f"{where}/{key}" if where else str(key))
    elif isinstance(node, list):
        for value in node:
            yield from _hits(value, where)
    elif isinstance(node, str):
        for found in _OUTGOING.findall(node):
            yield where, found.lower()


def _readable(result: Any, *roots: Path) -> Any:
    """Return *result* without what a caller does not read as the server's words.

    Out go the paths the test made, revision identifiers, a diff's file
    header, and the messages of revisions other authors recorded: those are
    the vault's content.
    """
    text = json.dumps(result)
    for root in roots:
        text = text.replace(str(root), "")
    data = json.loads(_REVISION.sub("", _DIFF_HEADER.sub("", text)))
    entries = data.get("revisions") if isinstance(data, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        if not entry.get("author", _SERVER_AUTHOR).startswith(_SERVER_AUTHOR):
            entry.pop("message", None)
    return data


async def _call(client: Client[Any], tool: str, **arguments: Any) -> Any:
    """Return the tool's result, or the text of its refusal."""
    try:
        return _parse_tool_data(await client.call_tool(tool, arguments))
    except ToolError as exc:
        return {"refusal": str(exc)}


@pytest.mark.usefixtures("managed_vault")
async def test_the_listing_and_the_instructions_name_no_engine() -> None:
    """No tool name, title, description, parameter or instruction names git."""
    async with Client(make_server()) as client:
        tools = await client.list_tools()
        instructions = client.instructions or ""

    assert {"sync_now", "get_history", "get_diff", "okf_seed_log"} <= {
        tool.name for tool in tools
    }
    found = {
        hit
        for tool in tools
        for hit in _hits(
            tool.model_dump(mode="json", by_alias=True, exclude_none=True), tool.name
        )
    }
    assert found == set(_LISTING_EXCEPTIONS)
    assert list(_hits(instructions, "instructions")) == []


async def test_results_and_refusals_name_no_engine(
    git_repo_pair: GitRepoPair, managed_vault: Path
) -> None:
    """Synchronising, health, history, diffs and refusals use the model's words."""
    _seed_remote_commit(git_repo_pair, clone_name="other_copy")
    (managed_vault / "local.md").write_text("# local\n")
    _run_git(managed_vault, "add", "local.md")
    _run_git(managed_vault, "commit", "-m", "local")
    said: dict[str, Any] = {}

    async with Client(make_server()) as client:
        said["dry run"] = await _call(client, "sync_now", dry_run=True)
        said["rejected push"] = await _call(client, "sync_now", direction="push")
        said["write"] = await _call(client, "write", path="note.md", content="one\n")
        said["stats"] = await _call(client, "stats")
        said["sync"] = await _call(client, "sync_now")
        await _call(client, "edit", path="note.md", old_text="one", new_text="two")
        said["history"] = await _call(client, "get_history")
        note = await _call(client, "get_history", path="note.md")
        first = note["revisions"][-1]["revision"]
        for per_revision in (False, True):
            said[f"diff {per_revision}"] = await _call(
                client,
                "get_diff",
                path="note.md",
                since_revision=first,
                per_revision=per_revision,
            )
        said["read"] = await _call(client, "read", path="note.md", revision=first)
        (managed_vault / "loose.md").write_text("never recorded\n")
        refusals = {
            "malformed": ("read", {"path": "note.md", "revision": "not-a-revision"}),
            "unknown": ("read", {"path": "note.md", "revision": "deadbeef"}),
            "no history": ("read", {"path": "loose.md", "revision": first}),
            "since": ("get_diff", {"path": "note.md", "since_revision": "zzzz"}),
        }
        for label, (tool, arguments) in refusals.items():
            said[label] = await _call(client, tool, **arguments)
        said["log"] = await _call(client, "okf_seed_log", folder="")

    # The scenario happened: a rejected push, health on the write and in
    # stats, a merge, and four refusals.
    assert said["rejected push"]["push"]["outcome"] == "remote_has_newer"
    assert said["write"]["remote"] == said["stats"]["remote"]
    assert said["write"]["remote"]["reason"] == "remote_has_newer"
    assert said["sync"]["pull"]["outcome"] == "merged"
    assert said["sync"]["push"]["outcome"] == "published"
    assert said["diff False"]["diff"] and said["diff True"]["revisions"]
    assert said["read"]["content"] == "one\n"
    assert all("refusal" in said[label] for label in refusals)
    assert "'get_history'" in said["malformed"]["refusal"]
    assert said["log"]["revisions"] > 0

    roots = (git_repo_pair.remote_path.parent, managed_vault)
    found = {
        label: hits
        for label, result in said.items()
        if (hits := sorted(set(_hits(_readable(result, *roots)))))
    }
    assert found == {}


@pytest.mark.parametrize(
    "reason",
    [
        "failed",
        "remote_has_newer",
        "not_combined",
        "unrelated_history",
        "unrecorded_changes",
    ],
)
def test_every_health_reason_names_no_engine(reason: str) -> None:
    """The ``remote`` block reads in the model's words whatever opened it."""
    health = SyncHealth(state="unsynced", reason=reason, since=datetime.now(UTC))

    assert list(_hits(health.as_payload())) == []
