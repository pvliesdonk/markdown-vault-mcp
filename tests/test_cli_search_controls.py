"""What the search command asks for, and what it does with the outcome."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from rich.text import Text
from typer.testing import CliRunner

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_mcp._cli_client import ClientError, ClientSettings
from markdown_vault_mcp._cli_remote import RemoteReply
from markdown_vault_mcp.cli import app

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from unittest.mock import MagicMock

_REMOTE = ["--server", "https://example.com/mcp"]
_HIT = {"path": "a.md", "title": "A", "score": 1.0, "search_type": "semantic"}


@pytest.fixture
def remote() -> Iterator[MagicMock]:
    """Answer each read that goes to a server, with one hit."""
    with patch("markdown_vault_mcp._cli_remote.call_read", autospec=True) as called:
        called.return_value = RemoteReply([_HIT], {"index_stale": False})
        yield called


@pytest.fixture
def local() -> Iterator[MagicMock]:
    """Answer each search of a local vault, with one hit."""
    with patch("markdown_vault_mcp.cli._local_search", autospec=True) as called:
        called.return_value = [_HIT]
        yield called


@pytest.mark.small
class TestTheRequest:
    """How the options of the command become one read."""

    def test_every_option_reaches_the_server(
        self, remote: MagicMock, local: MagicMock
    ) -> None:
        options = (
            "--mode auto --filter tags=文=字 --filter kind=note --chunks-per-file 3 "
            "--snippet-words 0 --wait-for-pending-writes -n 7 --timeout 5 --agent"
        )
        result = CliRunner().invoke(
            app, ["search", "needle", *_REMOTE, "--folder", "", *options.split()]
        )
        assert result.exit_code == 0, result.output
        remote.assert_called_once_with(
            ClientSettings("https://example.com/mcp", timeout=5),
            "search",
            {
                "query": "needle",
                "limit": 7,
                "folder": "",
                "filters": {"tags": "文=字", "kind": "note"},
                "chunks_per_file": 3,
                "snippet_words": 0,
                "wait_for_pending_writes": True,
            },
        )
        local.assert_not_called()
        header, record = result.stdout.splitlines()
        assert header == (
            "OK search count=1 requested_mode=auto actual_mode=semantic"
            " index_stale=false"
        )
        assert json.loads(record) == _HIT

    def test_a_local_search_is_ten_notes_by_keyword_unless_told_otherwise(
        self, remote: MagicMock, local: MagicMock
    ) -> None:
        result = CliRunner().invoke(
            app, ["search", "needle", "--source-dir", "notes", "--json"]
        )
        assert result.exit_code == 0, result.output
        local.assert_called_once_with(
            "needle",
            "notes",
            {"query": "needle", "limit": 10, "folder": None, "mode": "keyword"},
        )
        remote.assert_not_called()
        assert json.loads(result.stdout) == [_HIT]

    def test_source_conflict_and_dispatch_use_one_settings_snapshot(
        self, local: MagicMock
    ) -> None:
        with (
            patch(
                "markdown_vault_mcp._cli_client.resolve_settings",
                return_value=ClientSettings(None),
            ) as resolve,
            patch(
                "markdown_vault_mcp._cli_remote.resolve_settings",
                side_effect=AssertionError("second selection"),
            ),
        ):
            result = CliRunner().invoke(app, ["search", "x", "--source-dir", "notes"])
        assert result.exit_code == 0, result.exception
        resolve.assert_called_once()
        local.assert_called_once()

    @pytest.mark.parametrize(
        ("flags", "message"),
        [
            (["--mode", "typo"], "Mode must be"),
            (["--filter", "missing-equals"], "KEY=VALUE"),
            (["--chunks-per-file", "0"], "--chunks-per-file"),
            (["--snippet-words", "-1"], "--snippet-words"),
            (["--json", "--agent"], "cannot be combined"),
            (["--local", *_REMOTE], "--local conflicts"),
            (["--source-dir", "notes", *_REMOTE], "--source-dir conflicts"),
        ],
    )
    def test_invalid_controls_fail_before_io(
        self, remote: MagicMock, local: MagicMock, flags: list[str], message: str
    ) -> None:
        result = CliRunner().invoke(app, ["search", "needle", *flags])
        assert result.exit_code == 2, result.output
        # On GitHub Actions the usage error is coloured, also inside an option name.
        assert message in Text.from_ansi(result.stderr).plain
        assert result.stdout == ""
        remote.assert_not_called()
        local.assert_not_called()


@pytest.mark.small
@pytest.mark.parametrize(
    ("failure", "code", "error"),
    [
        (ClientError("no server", 1), 1, "ERROR: no server\n"),
        (ClientError("no url"), 2, "ERROR: no url\n"),
        (InvalidRequestError("not enabled"), 1, "ERROR: not enabled\n"),
        (KeyboardInterrupt(), 130, ""),
    ],
)
def test_a_failed_search_ends_with_a_code_and_a_line(
    local: MagicMock, failure: BaseException, code: int, error: str
) -> None:
    local.side_effect = failure
    result = CliRunner().invoke(app, ["search", "x"])
    assert result.exit_code == code
    assert result.stderr == error
    assert result.stdout == ""


@pytest.mark.small
def test_a_result_that_cannot_be_shown_fails_without_output(local: MagicMock) -> None:
    local.return_value = [{**_HIT, "score": float("nan")}]
    result = CliRunner().invoke(app, ["search", "x", "--json"])
    assert result.exit_code == 1
    assert result.stderr == "ERROR: Read payload is not JSON-compatible.\n"
    assert result.stdout == ""


@pytest.mark.medium  # searches a vault on disk
def test_local_filters_snippets_and_auto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEXED_FIELDS", "tags")
    (tmp_path / "a.md").write_text(
        "---\ntags: [kept]\n---\n# Title\nneedle one two three\n"
    )
    (tmp_path / "b.md").write_text(
        "---\ntags: [other]\n---\n# Other\nneedle four five\n"
    )
    result = CliRunner().invoke(
        app,
        [
            "search",
            "needle",
            "--local",
            "--source-dir",
            str(tmp_path),
            "--mode",
            "auto",
            "--filter",
            "tags=kept",
            "--chunks-per-file",
            "1",
            "--snippet-words",
            "0",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    hits = json.loads(result.stdout)
    assert [h["path"] for h in hits] == ["a.md"]
    assert "one two three" in hits[0]["sections"][0]["content"]


@pytest.mark.medium  # searches a vault on disk
@pytest.mark.parametrize("mode", ["semantic", "hybrid"])
def test_explicit_vector_mode_refuses_missing_embeddings(
    tmp_path: Path, mode: str
) -> None:
    (tmp_path / "a.md").write_text("needle")
    result = CliRunner().invoke(
        app,
        [
            "search",
            "needle",
            "--local",
            "--source-dir",
            str(tmp_path),
            "--mode",
            mode,
        ],
    )
    assert result.exit_code == 1
    assert "not enabled" in result.stderr.lower()
    assert "keyword" in result.stderr.lower()
    assert result.stdout == ""


@pytest.mark.medium  # a server and a command, each with a vault on disk
@pytest.mark.parametrize("active", [False, True])
async def test_local_payload_agrees_with_native_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, active: bool
) -> None:
    from fastmcp import Client

    from tests.conftest import _parse_tool_data, wait_for_mcp_writer_drain
    from tests.server_factory import make_server

    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    if active:
        (tmp_path / "index.md").write_text('---\nokf_version: "0.2"\n---\n# Bundle\n')
    (tmp_path / "a.md").write_text(
        "---\nstatus: deprecated\nstale_after: 2020-01-01\n---\n# Title\nneedle one two three\n"
    )
    async with Client(make_server()) as client:
        await wait_for_mcp_writer_drain(client)
        expected = _parse_tool_data(
            await client.call_tool(
                "search", {"query": "needle", "mode": "keyword", "snippet_words": 0}
            )
        )
    result = CliRunner().invoke(
        app, ["search", "needle", "--local", "--snippet-words", "0", "--json"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == expected
