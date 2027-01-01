"""The ``query path`` command: the read it asks for, and what it answers.

Which paths a search finds is tested in ``test_path_search.py``, and how a reply
is printed in ``test_cli_output.py``.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from markdown_vault_core.facets.index import IndexFacet
from markdown_vault_core.facets.reader import ReaderFacet
from markdown_vault_core.vault import Vault
from markdown_vault_mcp._cli_client import ClientOptions
from markdown_vault_mcp._cli_read import local_read
from markdown_vault_mcp._cli_remote import RemoteReply
from markdown_vault_mcp._read_payloads import ReadPayloadError
from markdown_vault_mcp.cli import app
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections._assembly import settings_from_config
from tests.fixtures.cli_discovery import reader_backend

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from unittest.mock import MagicMock


@pytest.fixture
def run_read() -> Iterator[MagicMock]:
    """Answer the command's read with no paths."""
    with patch(
        "markdown_vault_mcp._cli_discovery.run_read", autospec=True
    ) as requested:
        requested.return_value = RemoteReply({"items": []}, {"index_stale": False})
        yield requested


@pytest.mark.small
class TestTheRequest:
    """The arguments that the command asks for, or refuses."""

    @pytest.mark.parametrize(
        ("options", "arguments"),
        [
            ([], {"fuzzy": False, "limit": 100}),
            (["--fuzzy", "-n", "1"], {"fuzzy": True, "limit": 1}),
            # An empty folder is the root alone, so it is not left out.
            (
                ["--folder", "", "--limit", "1000"],
                {"folder": "", "fuzzy": False, "limit": 1000},
            ),
            (
                ["--filter", "tags=shared", "--filter", "category=a=b"],
                {
                    "filters": {"tags": "shared", "category": "a=b"},
                    "fuzzy": False,
                    "limit": 100,
                },
            ),
        ],
    )
    def test_the_command_asks_for_one_read(
        self, run_read: MagicMock, options: list[str], arguments: dict[str, Any]
    ) -> None:
        result = CliRunner().invoke(app, ["query", "path", " Straße ", *options])
        assert result.exit_code == 0, result.output
        run_read.assert_called_once()
        assert run_read.call_args.args[:2] == (
            "search_paths",
            {"query": " Straße ", **arguments},
        )

    def test_the_command_takes_the_shared_options(self, run_read: MagicMock) -> None:
        url = "https://example.com/mcp"
        shared = ["--server", url, "--timeout", "5", "--wait-for-pending-writes"]
        result = CliRunner().invoke(app, ["query", "path", "a", *shared, "--agent"])
        assert result.exit_code == 0, result.output
        _tool, arguments, options = run_read.call_args.args[:3]
        assert arguments["wait_for_pending_writes"] is True
        assert options == ClientOptions(url, False, 5.0)
        assert result.stdout.startswith("OK query path count=1 ")

    @pytest.mark.parametrize(
        "arguments",
        [
            [""],
            ["a" * 257],
            ["a", "--limit", "0"],
            ["a", "--limit", "1001"],
            ["a", "--filter", "tags"],
        ],
        ids=["blank", "too-long", "limit-low", "limit-high", "filter"],
    )
    def test_a_malformed_request_is_refused_before_any_read(
        self, run_read: MagicMock, arguments: list[str]
    ) -> None:
        result = CliRunner().invoke(app, ["query", "path", *arguments])
        assert result.exit_code == 2, result.output
        assert result.stdout == ""
        run_read.assert_not_called()


# Medium: a vault builds an index of files, and a server answers over HTTP.
@pytest.mark.medium
@pytest.mark.usefixtures("path_source")
@pytest.mark.parametrize(
    ("remote", "freshness"),
    [(False, {}), (True, {"index_stale": False})],
    ids=["local", "http"],
)
def test_a_vault_and_its_server_give_the_same_answer(
    remote: bool, freshness: dict[str, bool]
) -> None:
    """Only a server's object also says how fresh it is."""
    search = ["alpne", "--fuzzy", "--folder", "notes", "--filter", "category=a=b"]
    # Without the wait, the server may still be reconciling its index.
    options = ["--json", "--wait-for-pending-writes"]
    with reader_backend(remote) as connection:
        result = CliRunner().invoke(
            app, ["query", "path", *search, *connection, *options]
        )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {
        "items": [
            {
                "path": "notes/alpine.md",
                "title": "alpine",
                "folder": "notes",
                "frontmatter_error": None,
                "frontmatter": {
                    "title": "alpine",
                    "tags": ["shared"],
                    "category": "a=b",
                },
                "modified_at": 1700000000.0,
                "score": None,
            }
        ],
        "coverage": "complete",
        "reasons": [],
        "truncated": False,
        **freshness,
    }


@pytest.mark.medium  # A vault builds an index of files.
def test_a_path_of_a_bundle_carries_its_annotation(discovery_source: Path) -> None:
    (discovery_source / "index.md").write_text('---\nokf_version: "0.2"\n---\n')
    (discovery_source / "alpha.md").write_text(
        "---\ntype: Reference\nstatus: draft\n---\n"
    )
    result = CliRunner().invoke(app, ["query", "path", "alpha.md", "--local", "--json"])
    assert result.exit_code == 0, result.output
    (item,) = json.loads(result.stdout)["items"]
    assert item["okf"]["status"] == "draft"


@pytest.mark.medium  # A vault builds an index of files.
@pytest.mark.usefixtures("path_source")
def test_a_filter_on_a_field_that_is_not_indexed_is_an_error() -> None:
    result = CliRunner().invoke(
        app, ["query", "path", "absent", "--filter", "status=x", "--local", "--json"]
    )
    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert result.stderr.startswith("ERROR: ")
    assert "status" in result.stderr


@pytest.mark.medium  # A vault builds an index of files.
@pytest.mark.usefixtures("path_source")
class TestALocalFailure:
    """What a local read reports as a bad request, and what it does not."""

    def test_a_request_the_search_cannot_hold_is_refused(self) -> None:
        with pytest.raises(ReadPayloadError, match="limit"):
            local_read("search_paths", {"query": "alpha", "limit": True}, None)

    def test_a_fault_of_the_index_is_not_the_users_error(self) -> None:
        fault = ValueError("corrupt stored JSON")
        with (
            patch.object(ReaderFacet, "search_paths", autospec=True, side_effect=fault),
            pytest.raises(ValueError, match="corrupt stored JSON") as raised,
        ):
            local_read("search_paths", {"query": "alpha"}, None)
        assert raised.value is fault


@pytest.mark.medium  # A vault builds the index file that the command reads.
def test_a_stored_index_is_read_without_a_model_and_left_as_it_is(
    path_source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {
        name: tmp_path / name
        for name in ("INDEX_PATH", "STATE_PATH", "EMBEDDINGS_PATH")
    }
    settings = settings_from_config(ProjectConfig.from_env())
    vault = Vault(
        source_dir=path_source,
        settings=replace(settings, index_path=files["INDEX_PATH"]),
    )
    try:
        vault.index.build_index()
    finally:
        vault.close()
    files["STATE_PATH"].write_bytes(b"the state of the operator")
    files["EMBEDDINGS_PATH"].write_bytes(b"the vectors of the operator")
    before = {name: file.read_bytes() for name, file in files.items()}
    for name, value in {
        **files,
        "EMBEDDING_PROVIDER": "fastembed",
        "SUMMARIZE_PROVIDER": "openai",
        "SUMMARIZE_OPENAI_API_KEY": "a-key",
        "SUMMARIZE_OPENAI_BASE_URL": "https://example.com/v1",
    }.items():
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{name}", str(value))
    with (
        patch(
            "markdown_vault_core.providers.get_embedding_provider", autospec=True
        ) as get_model,
        patch(
            "markdown_vault_core.summarizer.get_summarizer", autospec=True
        ) as get_summarizer,
        patch.object(IndexFacet, "build_index", autospec=True) as build,
    ):
        result = CliRunner().invoke(
            app, ["query", "path", "STRASSE", "--local", "--json"]
        )
    assert result.exit_code == 0, result.output
    paths = [item["path"] for item in json.loads(result.stdout)["items"]]
    assert paths == ["notes/Straße.md"]
    get_model.assert_not_called()
    get_summarizer.assert_not_called()
    build.assert_not_called()
    assert {name: file.read_bytes() for name, file in files.items()} == before
