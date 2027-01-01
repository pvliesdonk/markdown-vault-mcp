"""The reader commands: the read each one asks for, and what it answers.

``read``, ``list``, ``folders``, ``stats``, ``tags``, ``recent``, ``toc``,
``similar`` and ``context``. How a local vault is opened and read is tested in
``test_cli_read.py``, and how a reply is printed in ``test_cli_output.py``.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from rich.text import Text
from typer.testing import CliRunner

from markdown_vault_core.exceptions import ConfigurationError, DocumentUnreadableError
from markdown_vault_mcp._cli_client import ClientError, ClientOptions
from markdown_vault_mcp._cli_remote import RemoteReply
from markdown_vault_mcp._read_payloads import ReadPayloadError
from markdown_vault_mcp.cli import app
from tests.fixtures.cli_discovery import reader_backend
from tests.fixtures.embedding_provider import MockEmbeddingProvider

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from unittest.mock import MagicMock

    from markdown_vault_core.vault import Vault

_URL = "https://example.com/mcp"


@pytest.fixture
def run_read() -> Iterator[MagicMock]:
    """Answer the read of each command with an empty note."""
    with patch(
        "markdown_vault_mcp._cli_discovery.run_read", autospec=True
    ) as requested:
        requested.return_value = RemoteReply(
            {"path": "a.md", "content": ""}, {"index_stale": False}
        )
        yield requested


@pytest.mark.small
class TestTheRequest:
    """The tool and the arguments that each command asks for."""

    @pytest.mark.parametrize(
        ("command", "tool", "arguments"),
        [
            ("read a.md", "read", {"path": "a.md"}),
            (
                "read a.md --section Detail --revision abc",
                "read",
                {"path": "a.md", "section": "Detail", "revision": "abc"},
            ),
            ("list", "list_documents", {"include_attachments": False}),
            (
                "list --folder notes --pattern *.md --include-attachments"
                " --filter tags=x --filter status=draft",
                "list_documents",
                {
                    "folder": "notes",
                    "pattern": "*.md",
                    "include_attachments": True,
                    "filters": {"tags": "x", "status": "draft"},
                },
            ),
            # An empty folder is the root alone, so it is not left out.
            (
                "list --folder=",
                "list_documents",
                {"folder": "", "include_attachments": False},
            ),
            ("folders", "list_folders", {}),
            ("stats", "stats", {}),
            ("tags", "list_tags", {"field": "tags"}),
            ("tags --field status", "list_tags", {"field": "status"}),
            ("recent", "get_recent", {"limit": 20}),
            (
                "recent -n 3 --folder notes",
                "get_recent",
                {"limit": 3, "folder": "notes"},
            ),
            ("toc a.md", "get_toc", {"path": "a.md", "max_notes": 200}),
            (
                "toc notes --max-level 2 --max-notes 5",
                "get_toc",
                {"path": "notes", "max_level": 2, "max_notes": 5},
            ),
            ("similar a.md", "get_similar", {"path": "a.md", "limit": 10}),
            (
                "similar a.md -n 3 --folder notes --filter tags=x --chunks-per-file 2",
                "get_similar",
                {
                    "path": "a.md",
                    "limit": 3,
                    "folder": "notes",
                    "filters": {"tags": "x"},
                    "chunks_per_file": 2,
                },
            ),
            (
                "context a.md",
                "get_context",
                {"path": "a.md", "similar_limit": 5, "link_limit": 10},
            ),
            (
                "context a.md --similar-limit 0 --link-limit 0",
                "get_context",
                {"path": "a.md", "similar_limit": 0, "link_limit": 0},
            ),
        ],
    )
    def test_a_command_asks_for_one_read(
        self, run_read: MagicMock, command: str, tool: str, arguments: dict[str, Any]
    ) -> None:
        result = CliRunner().invoke(app, command.split())
        assert result.exit_code == 0, result.output
        run_read.assert_called_once()
        assert run_read.call_args.args[:2] == (tool, arguments)

    @pytest.mark.parametrize(
        ("command", "waits"),
        [
            # A note is read from its file, which waits for no index.
            ("read a.md", False),
            ("list", True),
            ("folders", True),
            ("stats", True),
            ("tags", True),
            ("recent", True),
            ("toc a.md", True),
            ("similar a.md", True),
            ("context a.md", True),
        ],
    )
    def test_every_command_takes_the_shared_options(
        self, run_read: MagicMock, command: str, waits: bool
    ) -> None:
        shared = ["--server", _URL, "--timeout", "5", "--agent"]
        wait = ["--wait-for-pending-writes"] * waits
        result = CliRunner().invoke(app, [*command.split(), *shared, *wait])
        assert result.exit_code == 0, result.output
        _tool, arguments, options = run_read.call_args.args[:3]
        assert arguments.get("wait_for_pending_writes", False) is waits
        assert options == ClientOptions(_URL, False, 5.0)
        assert result.stdout.startswith(f"OK {command.split()[0]} count=1 ")

    @pytest.mark.parametrize(
        ("command", "message"),
        [
            ("read a.md --json --agent", "--json and --agent cannot be combined"),
            (
                f"read a.md --source-dir /unused --server {_URL}",
                "--source-dir conflicts with a remote server",
            ),
            (
                "list --filter tags=x --filter tags=y",
                "--filter requires unique, nonempty KEY=VALUE keys",
            ),
            ("recent -n 0", "Invalid value for '--limit'"),
            ("toc a.md --max-level 0", "Invalid value for '--max-level'"),
            ("toc a.md --max-notes 0", "Invalid value for '--max-notes'"),
            ("similar a.md -n 0", "Invalid value for '--limit'"),
            (
                "similar a.md --chunks-per-file 0",
                "Invalid value for '--chunks-per-file'",
            ),
            ("context a.md --similar-limit=-1", "Invalid value for '--similar-limit'"),
            ("context a.md --link-limit=-1", "Invalid value for '--link-limit'"),
        ],
    )
    def test_a_malformed_request_is_refused_before_any_read(
        self, run_read: MagicMock, command: str, message: str
    ) -> None:
        result = CliRunner().invoke(app, command.split())
        assert result.exit_code == 2, result.output
        assert result.stdout == ""
        assert message in Text.from_ansi(result.stderr).plain
        run_read.assert_not_called()


@pytest.mark.small
class TestTheOutcome:
    """What a command does with a reply that is wrong, and with a fault."""

    def test_an_unusable_reply_is_refused(self, run_read: MagicMock) -> None:
        run_read.return_value = RemoteReply({"path": "a.md"})
        result = CliRunner().invoke(app, ["read", "a.md"])
        assert result.exit_code == 1, result.output
        assert result.stdout == ""
        assert result.stderr == "ERROR: Server returned an invalid read payload.\n"

    @pytest.mark.parametrize(
        ("fault", "code", "message"),
        [
            (ClientError("too slow\x1b", 1), 1, r"too slow\x1b"),
            (ReadPayloadError("no such filter\x1b"), 2, r"no such filter\x1b"),
            (
                DocumentUnreadableError("a\x1b]0;owned\x07.md", "not UTF-8"),
                1,
                r"a\x1b]0;owned\x07.md",
            ),
            (ConfigurationError("no such vault\x1b"), 1, r"no such vault\x1b"),
        ],
        ids=["client", "payload", "vault", "configuration"],
    )
    def test_a_fault_is_reported_without_a_payload(
        self, run_read: MagicMock, fault: Exception, code: int, message: str
    ) -> None:
        run_read.side_effect = fault
        result = CliRunner().invoke(app, ["read", "a.md", "--json"])
        assert result.exit_code == code, result.output
        assert result.stdout == ""
        assert result.stderr.startswith("ERROR: ")
        assert message in result.stderr

    def test_a_fault_that_nobody_foresaw_is_not_the_users_error(
        self, run_read: MagicMock
    ) -> None:
        run_read.side_effect = fault = ValueError("a fault of the store")
        result = CliRunner().invoke(app, ["read", "a.md", "--json"])
        assert result.exception is fault
        assert result.stdout == ""

    def test_an_interrupt_ends_the_command(self, run_read: MagicMock) -> None:
        run_read.side_effect = KeyboardInterrupt
        result = CliRunner().invoke(app, ["read", "a.md", "--json"])
        assert result.exit_code == 130
        assert result.output == ""


_ALPHA = """\
---
title: Alpha
tags: [shared]
type: Reference
status: draft
published: 2026-10-21
checked: 2026-10-21T12:00:00Z
sources:
  - resource: https://example.com/source
---
# Alpha

Opening.

## Detail

Details here.
"""
_ALPHA_FIELDS = {
    "title": "Alpha",
    "tags": ["shared"],
    "type": "Reference",
    "status": "draft",
    "published": "2026-10-21",
    "checked": "2026-10-21T12:00:00Z",
    "sources": [{"resource": "https://example.com/source"}],
}


@pytest.fixture
def bundle(discovery_source: Path) -> Path:
    """Make the shared source an OKF bundle with conventions and fixed times."""
    (discovery_source / "index.md").write_text(
        '---\nokf_version: "0.2"\n---\n# Index\n'
    )
    (discovery_source / "_conventions.md").write_text("Use short titles.\n")
    (discovery_source / "alpha.md").write_text(_ALPHA)
    for path in discovery_source.rglob("*"):
        if path.is_file():
            os.utime(path, (1700000000, 1700000000))
    return discovery_source


def _note(path: str, title: str, fields: dict[str, Any], chars: int) -> dict[str, Any]:
    """A note of the bundle as a list gives it."""
    return {
        "path": path,
        "title": title,
        "folder": path.rpartition("/")[0],
        "frontmatter": fields,
        "modified_at": 1700000000.0,
        "kind": "note",
        "content_chars": chars,
    }


# Medium: a vault builds an index of files, and a server answers over HTTP.
@pytest.mark.medium
@pytest.mark.usefixtures("bundle")
@pytest.mark.parametrize("remote", [False, True], ids=["local", "http"])
class TestAVaultAndItsServer:
    """A vault read locally gives the answer that its server gives."""

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            (
                "read alpha.md --section Detail",
                {
                    "path": "alpha.md",
                    "title": "Alpha",
                    "folder": "",
                    "content": "\nDetails here.",
                    "frontmatter": {},
                    "modified_at": 1700000000.0,
                    "etag": "",
                    "frontmatter_error": None,
                },
            ),
            (
                "read sample.png",
                {
                    "path": "sample.png",
                    "mime_type": "image/png",
                    "size_bytes": 14,
                    "content_base64": "iVBORwD/G1tCSU5BUlk=",
                    "modified_at": 1700000000.0,
                    "etag": "9fd8a7750ec7e61016bfb43ffed26aa3"
                    "a1eb9968b29fc93e75d8a678a788f777",
                },
            ),
            (
                "list --include-attachments --wait-for-pending-writes",
                [
                    {
                        **_note("alpha.md", "Alpha", _ALPHA_FIELDS, 43),
                        "state": "searchable",
                    },
                    {
                        **_note("index.md", "Index", {"okf_version": "0.2"}, 7),
                        "state": "searchable",
                    },
                    {
                        **_note(
                            "notes/beta.md",
                            "Beta",
                            {"title": "Beta", "tags": ["other"]},
                            28,
                        ),
                        "state": "searchable",
                    },
                    {
                        "path": "sample.png",
                        "folder": "",
                        "mime_type": "image/png",
                        "size_bytes": 14,
                        "modified_at": 1700000000.0,
                        "kind": "attachment",
                    },
                ],
            ),
            ("folders --wait-for-pending-writes", ["", "notes"]),
            ("tags --wait-for-pending-writes", ["other", "shared"]),
            (
                "recent -n 1 --wait-for-pending-writes",
                [_note("alpha.md", "Alpha", _ALPHA_FIELDS, 43)],
            ),
            (
                "toc alpha.md --wait-for-pending-writes",
                [{"heading": "Alpha", "level": 1}, {"heading": "Detail", "level": 2}],
            ),
            (
                "toc notes --wait-for-pending-writes",
                {
                    "path": "notes",
                    "notes": [
                        {
                            "path": "notes/beta.md",
                            "title": "Beta",
                            "headings": [{"heading": "Beta", "level": 1}],
                            "content_chars": 28,
                        }
                    ],
                    "truncated": False,
                },
            ),
        ],
    )
    def test_the_answer_is_the_same(
        self, remote: bool, command: str, expected: Any
    ) -> None:
        with reader_backend(remote) as connection:
            result = CliRunner().invoke(app, [*command.split(), *connection, "--json"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == expected

    def test_a_note_of_a_bundle_carries_its_annotation(self, remote: bool) -> None:
        with reader_backend(remote) as connection:
            result = CliRunner().invoke(
                app, ["read", "alpha.md", *connection, "--json"]
            )
        assert result.exit_code == 0, result.output
        note = json.loads(result.stdout)
        assert note["content"] == _ALPHA
        assert note["frontmatter"] == _ALPHA_FIELDS
        assert note["okf"]["status"] == "draft"
        assert note["okf"]["sources"] == _ALPHA_FIELDS["sources"]

    def test_the_context_carries_conventions_and_annotation(self, remote: bool) -> None:
        command = "context alpha.md --similar-limit 0 --wait-for-pending-writes"
        with reader_backend(remote) as connection:
            result = CliRunner().invoke(app, [*command.split(), *connection, "--json"])
        assert result.exit_code == 0, result.output
        context = json.loads(result.stdout)
        assert [link["source_path"] for link in context["backlinks"]] == [
            "notes/beta.md"
        ]
        assert context["conventions"] == [
            {"folder": "", "path": "_conventions.md", "content": "Use short titles."}
        ]
        assert context["okf"]["status"] == "draft"

    def test_the_stats_say_what_the_bundle_declares(self, remote: bool) -> None:
        with reader_backend(remote) as connection:
            result = CliRunner().invoke(
                app, ["stats", "--wait-for-pending-writes", *connection, "--json"]
            )
        assert result.exit_code == 0, result.output
        stats = json.loads(result.stdout)
        assert stats["document_count"] == 3
        assert stats["okf"]["declared_version"] == "0.2"
        assert stats["okf"]["types"] == {"Reference": 1}


@pytest.mark.medium  # A vault stores vectors, and a server answers over HTTP.
@pytest.mark.parametrize("remote", [False, True], ids=["local", "http"])
def test_similar_notes_come_from_the_stored_vectors(
    populated_vault: Vault, monkeypatch: pytest.MonkeyPatch, remote: bool
) -> None:
    source = populated_vault.source_dir
    for name, value in {
        "SOURCE_DIR": str(source),
        "EMBEDDING_PROVIDER": "fastembed",
        "EMBEDDINGS_PATH": str(source.parent / "vectors"),
    }.items():
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{name}", value)
    command = "similar multi.md --chunks-per-file 1 --wait-for-pending-writes --json"
    with (
        patch(
            "markdown_vault_core.providers.get_embedding_provider",
            autospec=True,
            return_value=MockEmbeddingProvider(),
        ),
        patch.object(MockEmbeddingProvider, "embed", autospec=True) as embed,
        reader_backend(remote) as connection,
    ):
        result = CliRunner().invoke(app, [*command.split(), *connection])
    assert result.exit_code == 0, result.output
    (hit,) = json.loads(result.stdout)
    assert hit["path"] == "other.md"
    assert len(hit["sections"]) == 1
    embed.assert_not_called()


@pytest.mark.medium  # A vault builds an index of files.
@pytest.mark.usefixtures("discovery_source")
@pytest.mark.parametrize(
    ("command", "message"),
    [
        ("read absent.md", "absent.md"),
        ("read sample.exe", "Extension '.exe' is not in the attachment allowlist"),
        # Without vectors the answer is not that nothing is similar.
        ("similar alpha.md", "similar notes needs embeddings"),
    ],
)
def test_a_read_that_cannot_be_answered_is_an_error(command: str, message: str) -> None:
    result = CliRunner().invoke(app, [*command.split(), "--local", "--json"])
    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert result.stderr.startswith("ERROR: ")
    assert message in result.stderr
