"""The other ``query`` commands: the read each asks for, and what it answers.

Which notes a query finds is tested in ``test_structured_queries.py``, which
replies are refused in ``test_read_payloads.py``, how a reply is printed in
``test_cli_output.py``, and ``query path`` in ``test_cli_paths.py``.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import ANY, patch

import pytest
from rich.text import Text
from typer.testing import CliRunner

from markdown_vault_core.exceptions import ConfigurationError, InvalidRequestError
from markdown_vault_core.facets.index import IndexFacet
from markdown_vault_mcp._cli_client import ClientError, ClientOptions
from markdown_vault_mcp._cli_remote import RemoteReply
from markdown_vault_mcp.cli import app
from tests.fixtures.cli_discovery import reader_backend

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from unittest.mock import MagicMock

_URL = "https://example.com/mcp"
_REPLIES: dict[str, dict[str, Any]] = {
    "query_documents": {
        "items": [],
        "total": 0,
        "offset": 0,
        "limit": 20,
        "truncated": False,
    },
    "count_documents": {"total": 0},
    "aggregate_documents": {
        "buckets": [],
        "total": 0,
        "missing": 0,
        "truncated": False,
    },
}


@pytest.fixture
def run_read() -> Iterator[MagicMock]:
    """Answer each command's read with no notes."""

    def answer(tool: str, *_args: Any, **_kwargs: Any) -> RemoteReply:
        stale = {"index_stale": False}
        return RemoteReply({**_REPLIES[tool], **stale}, stale)

    with patch("markdown_vault_mcp._cli_query.run_read", autospec=True) as requested:
        requested.side_effect = answer
        yield requested


@pytest.mark.small
class TestTheRequest:
    """The arguments that each command asks for, or refuses."""

    @pytest.mark.parametrize(
        ("command", "tool", "arguments"),
        [
            (
                "metadata",
                "query_documents",
                {"query": "", "scope": "metadata", "offset": 0, "limit": 20},
            ),
            (
                "body word",
                "query_documents",
                {
                    "query": "word",
                    "scope": "body",
                    "offset": 0,
                    "limit": 20,
                    "chunks_per_file": 2,
                    "snippet_words": 200,
                },
            ),
            (
                "body word --offset 3 --limit 4 --chunks-per-file 5 --snippet-words 0",
                "query_documents",
                {
                    "query": "word",
                    "scope": "body",
                    "offset": 3,
                    "limit": 4,
                    "chunks_per_file": 5,
                    "snippet_words": 0,
                },
            ),
            # One note, so there is one page of one.
            (
                "note a.md word",
                "query_documents",
                {
                    "path": "a.md",
                    "query": "word",
                    "scope": "body",
                    "offset": 0,
                    "limit": 1,
                    "chunks_per_file": 2,
                    "snippet_words": 200,
                },
            ),
            ("count", "count_documents", {"query": "", "scope": "all"}),
            (
                "count word --scope body --mode keyword",
                "count_documents",
                {"query": "word", "scope": "body"},
            ),
            (
                "aggregate --by folder",
                "aggregate_documents",
                {
                    "query": "",
                    "scope": "all",
                    "by": "folder",
                    "field": "tags",
                    "limit": 50,
                },
            ),
            (
                "aggregate word --scope metadata --by tag --field kind --limit 1",
                "aggregate_documents",
                {
                    "query": "word",
                    "scope": "metadata",
                    "by": "tag",
                    "field": "kind",
                    "limit": 1,
                },
            ),
        ],
    )
    def test_a_command_asks_for_one_read(
        self,
        run_read: MagicMock,
        command: str,
        tool: str,
        arguments: dict[str, Any],
    ) -> None:
        result = CliRunner().invoke(app, ["query", *command.split()])
        assert result.exit_code == 0, result.output
        run_read.assert_called_once()
        assert run_read.call_args.args[:2] == (tool, {**arguments, "filters": {}})

    @pytest.mark.parametrize(
        "command",
        [
            "metadata",
            "body word",
            "note a.md word",
            "count",
            "aggregate --by tag",
        ],
    )
    def test_every_command_takes_the_predicates(
        self, run_read: MagicMock, command: str
    ) -> None:
        # An empty folder is the root alone, so it is not left out.
        options = {
            "--folder": "",
            "--pattern": "[ab].md",
            "--modified-after": "2026-09-30T00:00:00Z",
            "--modified-before": "2026-10-02T00:00:00Z",
        }
        filters = ["--filter", "tags=a=b", "--filter", "kind=c"]
        given = [text for option in options.items() for text in option]
        result = CliRunner().invoke(app, ["query", *command.split(), *given, *filters])
        assert result.exit_code == 0, result.output
        arguments = run_read.call_args.args[1]
        assert arguments["filters"] == {"tags": "a=b", "kind": "c"}
        names = [option[2:].replace("-", "_") for option in options]
        assert [arguments[name] for name in names] == list(options.values())

    @pytest.mark.parametrize(
        "command", ["metadata", "body word", "count", "aggregate --by tag"]
    )
    def test_a_path_narrows_a_command_to_one_note(
        self, run_read: MagicMock, command: str
    ) -> None:
        result = CliRunner().invoke(app, ["query", *command.split(), "--path", "a.md"])
        assert result.exit_code == 0, result.output
        assert run_read.call_args.args[1]["path"] == "a.md"

    def test_a_command_takes_the_shared_options(self, run_read: MagicMock) -> None:
        shared = ["--server", _URL, "--timeout", "5", "--wait-for-pending-writes"]
        result = CliRunner().invoke(app, ["query", "count", *shared, "--agent"])
        assert result.exit_code == 0, result.output
        _tool, arguments, options = run_read.call_args.args[:3]
        assert arguments["wait_for_pending_writes"] is True
        assert options == ClientOptions(_URL, False, 5.0)
        assert result.stdout.startswith("OK query count count=1 ")

    @pytest.mark.parametrize(
        ("command", "named"),
        [
            ("count --mode semantic", "--mode keyword"),
            ("aggregate --by tag --mode hybrid", "--mode keyword"),
            ("count --json --agent", "--json and --agent"),
            ("count --filter no-separator", "--filter"),
            ("count --scope title", "scope must be"),
            ("aggregate --by year", "by must be"),
            ("aggregate", "--by"),
            ("aggregate --by tag --limit 1001", "--limit"),
            ("body", "Missing argument"),
            ("body word --limit 1001", "--limit"),
            ("body word --offset -1", "--offset"),
            ("body word --chunks-per-file 0", "--chunks-per-file"),
            ("body word --snippet-words -1", "--snippet-words"),
            # One note has no pages, and the order is the server's own.
            ("note a.md word --offset 1", "--offset"),
            ("note a.md word --limit 2", "--limit"),
            ("metadata --order path", "--order"),
            ("count --pattern-mode prefix", "--pattern-mode"),
            (f"count --server {_URL} --source-dir notes", "--source-dir"),
        ],
    )
    def test_a_malformed_request_is_refused_before_any_read(
        self, run_read: MagicMock, command: str, named: str
    ) -> None:
        result = CliRunner().invoke(app, ["query", *command.split()])
        assert result.exit_code == 2, result.output
        assert result.stdout == ""
        # Typer colours its messages when it runs in CI.
        assert named in Text.from_ansi(result.stderr).plain
        run_read.assert_not_called()


@pytest.mark.small
class TestTheOutcome:
    """What a command does with a reply that is wrong, and with a fault."""

    @pytest.mark.parametrize(
        ("connection", "data"),
        [
            (["--local"], {"total": True}),
            # Only a server has to say how fresh its count is.
            (["--server", _URL], {"total": 0}),
        ],
        ids=["local", "remote"],
    )
    def test_an_unusable_reply_is_refused(
        self, run_read: MagicMock, connection: list[str], data: dict[str, Any]
    ) -> None:
        run_read.side_effect = None
        run_read.return_value = RemoteReply(data)
        result = CliRunner().invoke(app, ["query", "count", *connection, "--json"])
        assert result.exit_code == 1, result.output
        assert result.stdout == ""
        assert result.stderr == "ERROR: Server returned an invalid query payload.\n"

    def test_a_local_reply_need_not_say_how_fresh_it_is(
        self, run_read: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The option wins over the server that the environment names.
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SERVER_URL", _URL)
        run_read.side_effect = None
        run_read.return_value = RemoteReply({"total": 3})
        result = CliRunner().invoke(app, ["query", "count", "--local", "--json"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == {"total": 3}

    @pytest.mark.parametrize(
        ("fault", "message"),
        [
            (ClientError("too slow\x1b", 1), r"too slow\x1b"),
            (InvalidRequestError("no such field\x1b"), r"no such field\x1b"),
            (ConfigurationError("no such vault\x1b"), r"no such vault\x1b"),
            # The text of a fault that nobody foresaw may hold a secret.
            (
                ValueError("private"),
                "Query failed; check the vault index and server logs.",
            ),
        ],
        ids=["client", "request", "configuration", "unforeseen"],
    )
    def test_a_fault_is_reported_without_a_payload(
        self, run_read: MagicMock, fault: Exception, message: str
    ) -> None:
        run_read.side_effect = fault
        result = CliRunner().invoke(app, ["query", "count", "--json"])
        assert result.exit_code == 1, result.output
        assert result.stdout == ""
        assert result.stderr == f"ERROR: {message}\n"

    def test_an_interrupt_ends_the_command(self, run_read: MagicMock) -> None:
        run_read.side_effect = KeyboardInterrupt
        result = CliRunner().invoke(app, ["query", "count", "--json"])
        assert result.exit_code == 130
        assert result.output == ""


def _note(name: str, title: str, tags: list[str]) -> dict[str, Any]:
    """A note of the corpus as a page lists it, without its score."""
    return {
        "path": name,
        "title": title,
        "folder": "",
        "frontmatter": {"title": title, "tags": tags},
        "frontmatter_error": None,
        "modified_at": 1700000000.0,
    }


# Medium: a vault builds an index of files, and a server answers over HTTP.
@pytest.mark.medium
@pytest.mark.usefixtures("query_notes")
@pytest.mark.parametrize(
    ("remote", "freshness"),
    [(False, {}), (True, {"index_stale": False})],
    ids=["local", "http"],
)
def test_a_vault_and_its_server_give_the_same_answers(
    remote: bool, freshness: dict[str, bool]
) -> None:
    """Only a server's object also says how fresh it is."""
    section = "# Alpha\n\nbodyword one two\n\n## More\n\nbodyword three four"
    expected: dict[str, dict[str, Any]] = {
        "metadata bodyword": {
            "items": [{**_note("c.md", "bodyword", ["other"]), "score": ANY}],
            "total": 1,
            "offset": 0,
            "limit": 20,
            "truncated": False,
        },
        "note a.md bodyword": {
            "items": [
                {
                    **_note("a.md", "Alpha", ["shared", "red"]),
                    "score": ANY,
                    "sections": [{"heading": None, "content": section, "score": ANY}],
                }
            ],
            "total": 1,
            "offset": 0,
            "limit": 1,
            "truncated": False,
        },
        "count bodyword --scope body": {"total": 2},
        "aggregate bodyword --scope body --by tag --limit 1": {
            "buckets": [{"key": "shared", "count": 2}],
            "total": 2,
            "missing": 0,
            "truncated": True,
        },
    }
    # Without the wait, the server may still be reconciling its index.
    options = ["--json", "--wait-for-pending-writes"]
    answers = {}
    with reader_backend(remote) as connection:
        for command in expected:
            result = CliRunner().invoke(
                app, ["query", *command.split(), *connection, *options]
            )
            assert result.exit_code == 0, result.output
            answers[command] = json.loads(result.stdout)
    assert answers == {
        command: {**answer, **freshness} for command, answer in expected.items()
    }


@pytest.mark.medium  # A vault builds an index of files.
def test_a_note_of_a_bundle_carries_its_annotation(tmp_path: Path) -> None:
    (tmp_path / "index.md").write_text('---\nokf_version: "0.2"\n---\n')
    (tmp_path / "a.md").write_text(
        "---\ntype: Reference\nstatus: draft\n---\n\nbodyword\n"
    )
    result = CliRunner().invoke(
        app,
        [
            "query",
            "body",
            "bodyword",
            "--local",
            "--json",
            "--source-dir",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.output
    (item,) = json.loads(result.stdout)["items"]
    assert item["okf"]["status"] == "draft"


@pytest.mark.medium  # A vault builds an index of files.
@pytest.mark.usefixtures("query_notes")
def test_a_filter_on_a_field_that_is_not_indexed_is_an_error() -> None:
    result = CliRunner().invoke(
        app, ["query", "count", "--filter", "status=x", "--local", "--json"]
    )
    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert result.stderr.startswith("ERROR: ")
    assert "status" in result.stderr


@pytest.mark.medium  # A vault builds the index file that the command reads.
def test_a_stored_index_is_read_without_a_model_and_left_as_it_is(
    query_index: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = query_index.read_bytes()
    vectors = tmp_path / "vectors.db"
    vectors.write_bytes(b"the vectors of the operator")
    for name, value in {
        "EMBEDDINGS_PATH": str(vectors),
        "EMBEDDING_PROVIDER": "fastembed",
        "SUMMARIZE_PROVIDER": "openai",
        "SUMMARIZE_OPENAI_API_KEY": "a-key",
        "SUMMARIZE_OPENAI_BASE_URL": "https://example.com/v1",
    }.items():
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{name}", value)
    commands = [
        "body bodyword",
        "count bodyword --scope body",
        "aggregate bodyword --scope body --by tag",
    ]
    with (
        patch(
            "markdown_vault_core.providers.get_embedding_provider", autospec=True
        ) as get_model,
        patch(
            "markdown_vault_core.summarizer.get_summarizer", autospec=True
        ) as get_summarizer,
        patch.object(IndexFacet, "build_index", autospec=True) as build,
    ):
        for command in commands:
            result = CliRunner().invoke(
                app, ["query", *command.split(), "--local", "--json"]
            )
            assert result.exit_code == 0, result.output
            assert json.loads(result.stdout)["total"] == 2, command
    get_model.assert_not_called()
    get_summarizer.assert_not_called()
    build.assert_not_called()
    assert query_index.read_bytes() == before
    assert vectors.read_bytes() == b"the vectors of the operator"
