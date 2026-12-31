"""``admin embeddings import``: what it asks for, and what it says (#1505).

What an import does is tested in ``test_embedding_import.py``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import ANY, Mock, patch

import pytest
from rich.text import Text
from typer.testing import CliRunner

from markdown_vault_core import (
    EmbeddingImportRefused,
    EmbeddingImportReport,
    EmbeddingsNotPublishedError,
    EmbeddingSource,
    EmbeddingsRebuildFailedError,
    StoreUnavailableError,
)
from markdown_vault_mcp.cli import app
from tests.fixtures.embedding_provider import MockEmbeddingProvider

if TYPE_CHECKING:
    from collections.abc import Iterator

    from click.testing import Result


def _import(options: str) -> Result:
    return CliRunner().invoke(app, ["admin", "embeddings", "import", *options.split()])


def _report(**changes: Any) -> EmbeddingImportReport:
    """The report of an import that copied and embedded, except for *changes*."""
    fields: dict[str, Any] = {
        "source": "numpy:a",
        "destination": "sqlite:b",
        "chunks": 9,
        "reused": 7,
        "embedded": 2,
        "refused_rows": 0,
        "dry_run": False,
        "published": True,
    }
    return EmbeddingImportReport(**(fields | changes))


@pytest.fixture
def run_import(
    resolved_instances: Mock,  # noqa: ARG001 - the configuration it stands on
) -> Iterator[Mock]:
    """Report an import, and run none; the configuration is the real one."""
    with patch(
        "markdown_vault_core.import_embeddings",
        autospec=True,
        return_value=_report(),
    ) as run:
        yield run


@pytest.mark.small
class TestTheRequest:
    @pytest.mark.parametrize(
        ("options", "source"),
        [
            ("--from numpy", EmbeddingSource("numpy")),
            (
                "--from sqlite --from-path old/emb",
                EmbeddingSource("sqlite", path=Path("old/emb")),
            ),
            (
                "--from postgres --from-schema v --from-dsn-env OLD_DSN",
                EmbeddingSource("postgres", schema="v", dsn="host=old dbname=x"),
            ),
            (
                "--from postgres --from-dsn-env UNSET_DSN",
                EmbeddingSource("postgres", dsn=""),
            ),
        ],
        ids=["the-configured-place", "a-path", "a-server", "an-unset-variable"],
    )
    def test_the_options_name_the_source(
        self,
        resolved_instances: Mock,
        run_import: Mock,
        monkeypatch: pytest.MonkeyPatch,
        options: str,
        source: EmbeddingSource,
    ) -> None:
        monkeypatch.setenv("OLD_DSN", "host=old dbname=x")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_STORE", "sqlite")
        monkeypatch.delenv("UNSET_DSN", raising=False)
        result = _import(options)
        assert result.exit_code == 0, result.output
        run_import.assert_called_once_with(
            source,
            source_dir=Path(os.environ["MARKDOWN_VAULT_MCP_SOURCE_DIR"]),
            settings=ANY,
            embedding_provider=resolved_instances.return_value.embedding_provider,
            dry_run=False,
        )
        assert run_import.call_args.kwargs["settings"].embedding_store == "sqlite"

    def test_a_dry_run_is_asked_for(self, run_import: Mock) -> None:
        result = _import("--from numpy --dry-run")
        assert result.exit_code == 0, result.output
        assert run_import.call_args.kwargs["dry_run"] is True

    @pytest.mark.parametrize(
        ("options", "said"),
        [("", "Missing option '--from'"), ("--from redis", "Invalid value")],
        ids=["none", "unknown"],
    )
    def test_the_source_has_to_be_a_known_kind_of_store(
        self, run_import: Mock, options: str, said: str
    ) -> None:
        result = _import(options)
        assert result.exit_code == 2
        # On GitHub Actions the usage error is coloured, also inside an option name.
        assert said in Text.from_ansi(result.stderr).plain
        run_import.assert_not_called()


@pytest.mark.small
class TestTheReport:
    @pytest.mark.parametrize(
        ("changes", "rows"),
        [
            ({}, ""),
            ({"refused_rows": 1}, ", 1 source row refused"),
            ({"refused_rows": 2}, ", 2 source rows refused"),
        ],
        ids=["none-refused", "one-refused", "two-refused"],
    )
    def test_an_import_says_where_each_vector_came_from(
        self, run_import: Mock, changes: dict[str, Any], rows: str
    ) -> None:
        run_import.return_value = _report(**changes)
        result = _import("--from numpy")
        assert result.exit_code == 0, result.output
        assert result.stdout == (
            f"Imported from numpy:a into sqlite:b: 9 chunks, 7 reused, 2 embedded{rows}.\n"
        )

    @pytest.mark.parametrize(
        ("failed", "said"),
        [(1, "1 provider batch failed"), (2, "2 provider batches failed")],
    )
    def test_an_import_that_lacks_vectors_says_who_adds_them(
        self, run_import: Mock, failed: int, said: str
    ) -> None:
        run_import.return_value = _report(failed_batches=failed)
        result = _import("--from numpy")
        assert result.exit_code == 0, result.output
        assert result.stdout.splitlines()[1:] == [
            f"{said}; the server embeds the chunks still missing at its next start."
        ]

    def test_a_dry_run_says_what_would_happen(self, run_import: Mock) -> None:
        run_import.return_value = _report(dry_run=True, published=False, refused_rows=1)
        result = _import("--from numpy --dry-run")
        assert result.exit_code == 0, result.output
        assert result.stdout == (
            "Would import from numpy:a into sqlite:b: 9 chunks, 7 reusable, 2 to "
            "embed, 1 source row refused. Nothing was written.\n"
        )

    def test_an_import_that_published_nothing_fails(self, run_import: Mock) -> None:
        run_import.return_value = _report(published=False)
        result = _import("--from numpy")
        assert result.exit_code == 1
        assert result.stdout == ""
        assert result.stderr == (
            "ERROR: the provider embedded none of the chunks numpy:a lacks, so "
            "nothing was published. Retry when the provider recovers.\n"
        )


@pytest.mark.small
class TestAFault:
    @pytest.mark.parametrize(
        ("fault", "said"),
        [
            (
                EmbeddingImportRefused("numpy:a is empty.", reason="source_empty"),
                "{fault}",
            ),
            (
                EmbeddingsNotPublishedError(failed_batches=1),
                "{fault} Retry when the provider recovers.",
            ),
            (
                EmbeddingsRebuildFailedError(),
                "{fault} Retry when the provider recovers.",
            ),
            (
                StoreUnavailableError("no route", backend="postgres", location="v"),
                "postgres:v cannot be opened: {fault}",
            ),
        ],
        ids=["refused", "old-vectors-kept", "changed-model", "no-store"],
    )
    def test_an_import_that_could_not_run_is_one_line(
        self, resolved_instances: Mock, run_import: Mock, fault: Exception, said: str
    ) -> None:
        run_import.side_effect = fault
        result = _import("--from numpy")
        assert result.exit_code == 1
        assert result.stderr == f"ERROR: {said.format(fault=fault)}\n"
        assert result.stdout == ""
        resolved_instances.return_value.close.assert_called_once_with()

    @pytest.mark.parametrize(
        ("reason", "remedy"),
        [
            ("no_provider", "Set MARKDOWN_VAULT_MCP_EMBEDDING_PROVIDER."),
            (
                "in_memory",
                "Set MARKDOWN_VAULT_MCP_INDEX_PATH or "
                "MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH.",
            ),
            (
                "same_store",
                "Name another source with --from, --from-path or --from-schema.",
            ),
            ("busy", "Stop the server first, then run the import again."),
            ("vault_empty", "Check MARKDOWN_VAULT_MCP_SOURCE_DIR."),
            ("no_source_path", "Name it with --from-path."),
            ("no_source_schema", "Name it with --from-schema."),
            (
                "no_source_dsn",
                "--from-dsn-env names OLD_DSN, which is not set or is blank. "
                "Export the source's connection string in it.",
            ),
            (
                "identity_unknown",
                "Run admin index to embed with the configured provider.",
            ),
            (
                "identity_differs",
                "Configure that provider to import, or run admin index to embed "
                "with this one.",
            ),
        ],
    )
    def test_a_refusal_says_what_to_do(
        self, run_import: Mock, reason: Any, remedy: str
    ) -> None:
        run_import.side_effect = EmbeddingImportRefused("It is refused.", reason=reason)
        result = _import("--from postgres --from-dsn-env OLD_DSN")
        assert result.exit_code == 1
        assert result.stderr == f"ERROR: It is refused. {remedy}\n"

    def test_a_fault_that_nobody_foresaw_is_not_hidden(
        self, resolved_instances: Mock, run_import: Mock
    ) -> None:
        run_import.side_effect = OSError("disk full")
        result = _import("--from numpy")
        assert result.exception is run_import.side_effect
        resolved_instances.return_value.close.assert_called_once_with()

    def test_the_old_name_runs_the_command_and_names_the_new_form(
        self, run_import: Mock
    ) -> None:
        run_import.side_effect = EmbeddingImportRefused("busy.", reason="busy")
        result = CliRunner().invoke(app, ["embeddings", "import", "--from", "numpy"])
        assert result.exit_code == 1
        note, refusal = result.stderr.splitlines()
        assert note == (
            "Note: this command is now 'markdown-vault-mcp admin embeddings import'."
        )
        assert refusal.endswith("then run the import again.")


@pytest.mark.medium  # The notes, the index and both stores are files.
@pytest.mark.usefixtures("one_note_folder")
def test_vectors_move_from_one_store_to_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(tmp_path / "index.db"))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_PROVIDER", "fastembed")
    base = tmp_path / "index-db-embeddings"
    moved = f"from numpy:{base} into sqlite:{base}: 1 chunks, 1"
    with patch(
        "markdown_vault_core.providers.get_embedding_provider",
        autospec=True,
        return_value=MockEmbeddingProvider(),
    ):
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_STORE", "numpy")
        built = CliRunner().invoke(app, ["admin", "index"])
        assert built.exit_code == 0, built.output
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_STORE", "sqlite")
        planned = _import("--from numpy --dry-run")
        assert planned.exit_code == 0, planned.output
        assert planned.stdout == (
            f"Would import {moved} reusable, 0 to embed. Nothing was written.\n"
        )
        assert not base.with_suffix(".sqlite3").exists()
        done = _import("--from numpy")
    assert done.exit_code == 0, done.output
    assert done.stdout == f"Imported {moved} reused, 0 embedded.\n"
    assert base.with_suffix(".sqlite3").is_file()
