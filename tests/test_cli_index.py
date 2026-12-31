"""The commands that build the index: ``admin index`` and ``admin reindex``."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import Mock, patch

import pytest
from typer.testing import CliRunner

from markdown_vault_core.exceptions import (
    EmbeddingsNotConfiguredError,
    EmbeddingsNotPublishedError,
    EmbeddingsRebuildFailedError,
    StoreBusyError,
    StoreUnavailableError,
)
from markdown_vault_core.types import IndexStats, ReindexResult
from markdown_vault_mcp.cli import app
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.keyword_index_holder import Holder

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.cli_vault import BuiltVault

_BOTH = pytest.mark.parametrize("command", ["index", "reindex"])


@pytest.mark.small
class TestTheRequest:
    """What each command asks of the vault, and what it says about the answer."""

    @pytest.mark.parametrize("force", [False, True])
    def test_index_builds_the_index_and_its_vectors(
        self, built_vault: BuiltVault, force: bool
    ) -> None:
        index = built_vault.vault.index
        index.build_index.return_value = IndexStats(42, 128, 3)
        index.build_embeddings.return_value = 120
        result = CliRunner().invoke(app, ["admin", "index", *["--force"] * force])
        assert result.exit_code == 0, result.output
        assert (
            result.stdout == "Indexed 42 documents, 128 chunks\nEmbedded 120 chunks\n"
        )
        index.build_index.assert_called_once_with(force=force)
        index.build_embeddings.assert_called_once_with(force=force)

    @pytest.mark.parametrize("force", [False, True])
    def test_reindex_updates_a_built_index_and_adds_missing_vectors(
        self, built_vault: BuiltVault, force: bool
    ) -> None:
        """An index has to be built before it can be updated (#525).

        ``--force`` parses the notes again and embeds no chunk twice (#665).
        """
        index = built_vault.vault.index
        index.reindex.return_value = ReindexResult(3, 1, 2, 10, skipped=4)
        index.build_embeddings.return_value = 7
        result = CliRunner().invoke(app, ["admin", "reindex", *["--force"] * force])
        assert result.exit_code == 0, result.output
        assert result.stdout == (
            "Reindex: 3 added, 1 modified, 2 deleted, 10 unchanged, 4 skipped\n"
            "Embedded 7 chunks\n"
        )
        asked = [name for name, _, _ in index.method_calls]
        assert asked == ["build_index", "reindex", "build_embeddings"]
        index.build_index.assert_called_once_with(force=force)
        index.build_embeddings.assert_called_once_with()

    @_BOTH
    def test_the_options_name_the_folder_and_the_index(
        self, built_vault: BuiltVault, command: str
    ) -> None:
        result = CliRunner().invoke(
            app, ["admin", command, "--source-dir", "notes", "--index-path", "i.db"]
        )
        assert result.exit_code == 0, result.output
        built_vault.build.assert_called_once_with("notes", "i.db")

    @_BOTH
    def test_a_vault_without_embeddings_is_indexed_all_the_same(
        self, built_vault: BuiltVault, command: str
    ) -> None:
        built_vault.vault.index.build_embeddings.side_effect = (
            EmbeddingsNotConfiguredError("no provider")
        )
        result = CliRunner().invoke(app, ["admin", command])
        assert result.exit_code == 0, result.output
        assert len(result.stdout.splitlines()) == 1
        assert result.stderr == ""


@pytest.mark.small
class TestAFault:
    """How a command ends that could not do its work."""

    @pytest.mark.parametrize(
        "command", ["index", "reindex", "embeddings import --from numpy"]
    )
    def test_a_store_that_does_not_open_is_one_line(
        self, built_vault: BuiltVault, command: str
    ) -> None:
        built_vault.build.side_effect = StoreUnavailableError(
            "no such volume", backend="sqlite", location="i.db"
        )
        result = CliRunner().invoke(app, ["admin", *command.split()])
        assert result.exit_code == 1
        assert result.stderr == "ERROR: no such volume\n"
        assert result.stdout == ""

    @_BOTH
    @pytest.mark.parametrize(
        ("refusal", "said"),
        [
            (StoreUnavailableError, "no such volume"),
            (
                StoreBusyError,
                "sqlite:i.db is being written by another process. Stop the server "
                "first, then run admin {command} again.",
            ),
        ],
        ids=["unavailable", "busy"],
    )
    def test_a_store_that_fails_during_the_build_is_one_line(
        self,
        built_vault: BuiltVault,
        command: str,
        refusal: type[StoreUnavailableError],
        said: str,
    ) -> None:
        """Each command names itself in the advice to run it again."""
        built_vault.vault.index.build_index.side_effect = refusal(
            "no such volume", backend="sqlite", location="i.db"
        )
        result = CliRunner().invoke(app, ["admin", command])
        assert result.exit_code == 1
        assert result.stderr == f"ERROR: {said.format(command=command)}\n"
        assert result.stdout == ""

    @pytest.mark.parametrize(
        "failure",
        [EmbeddingsNotPublishedError(failed_batches=1), EmbeddingsRebuildFailedError()],
        ids=["old-vectors-kept", "changed-model"],
    )
    def test_a_build_that_published_no_vectors_fails(
        self, built_vault: BuiltVault, failure: Exception
    ) -> None:
        """The index is built, and a script must not take the vectors for new."""
        built_vault.vault.index.build_embeddings.side_effect = failure
        result = CliRunner().invoke(app, ["admin", "index", "--force"])
        assert result.exit_code == 1
        assert result.stderr == f"ERROR: {failure} Retry when the provider recovers.\n"
        assert result.stdout == "Indexed 2 documents, 5 chunks\n"

    @_BOTH
    def test_a_fault_that_nobody_foresaw_is_not_hidden(
        self, built_vault: BuiltVault, command: str
    ) -> None:
        """Embeddings that are not configured are a ValueError too (#774)."""
        fault = ValueError("the vector index did not load")
        built_vault.vault.index.build_embeddings.side_effect = fault
        result = CliRunner().invoke(app, ["admin", command])
        assert result.exit_code == 1
        assert result.exception is fault

    @_BOTH
    @pytest.mark.parametrize("fault", [None, RuntimeError("boom")], ids=["ok", "fault"])
    def test_the_vault_is_closed_before_what_it_was_given(
        self, built_vault: BuiltVault, command: str, fault: Exception | None
    ) -> None:
        """The last commits reach the git strategy before it pushes (#1765)."""
        built_vault.vault.index.build_index.side_effect = fault
        order = Mock()
        order.attach_mock(built_vault.vault.close, "vault")
        order.attach_mock(built_vault.instances.close, "instances")
        CliRunner().invoke(app, ["admin", command])
        assert [name for name, _, _ in order.method_calls] == ["vault", "instances"]


def _files(root: Path) -> dict[str, bytes]:
    """Every file below *root*, but for SQLite's scratch that any reader rewrites."""
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and not path.name.endswith("-shm")
    }


@pytest.mark.medium  # The index is built from files, most of the time into one.
class TestOnDisk:
    @_BOTH
    @pytest.mark.usefixtures("one_note_folder")
    def test_an_index_is_built_where_there_was_none(
        self, tmp_path: Path, command: str
    ) -> None:
        index = tmp_path / "index.db"
        result = CliRunner().invoke(app, ["admin", command, "--index-path", str(index)])
        assert result.exit_code == 0, result.output
        assert (
            result.stdout
            == {
                "index": "Indexed 1 documents, 1 chunks\n",
                "reindex": "Reindex: 0 added, 0 modified, 0 deleted, 1 unchanged, 0 skipped\n",
            }[command]
        )
        assert index.is_file()

    @pytest.mark.parametrize(
        "command",
        ["index", "index --force", "reindex", "embeddings import --from numpy"],
    )
    def test_an_index_that_a_server_owns_is_not_touched(
        self,
        one_note_folder: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        command: str,
    ) -> None:
        """The refusal comes before the first write, whatever is written (#1890)."""
        index = tmp_path / "index.db"
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(index))
        built = CliRunner().invoke(app, ["admin", "index"])
        assert built.exit_code == 0, built.output
        (one_note_folder / "a.md").write_text("# Hello\n\nedited\n")
        server = Holder(index)
        try:
            before = _files(tmp_path)
            result = CliRunner().invoke(app, ["admin", *command.split()])
            after = _files(tmp_path)
        finally:
            server.stop()
        assert result.exit_code == 1
        assert "is being written by another process" in result.stderr
        assert after == before

    @pytest.mark.usefixtures("one_note_folder")
    def test_the_vectors_go_where_they_are_kept(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        vectors = tmp_path / "shared" / "embeddings"
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH", str(vectors))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_PROVIDER", "fastembed")
        with patch(
            "markdown_vault_core.providers.get_embedding_provider",
            autospec=True,
            return_value=MockEmbeddingProvider(),
        ):
            result = CliRunner().invoke(app, ["admin", "index"])
        assert result.exit_code == 0, result.output
        assert result.stdout.endswith("Embedded 1 chunks\n")
        assert vectors.with_suffix(".sqlite3").is_file()

    @pytest.mark.usefixtures("one_note_folder")
    def test_an_index_path_below_a_file_is_refused(self, tmp_path: Path) -> None:
        (tmp_path / "file").write_text("not a folder")
        path = str(tmp_path / "file" / "index.db")
        result = CliRunner().invoke(app, ["admin", "index", "--index-path", path])
        assert result.exit_code == 1
        assert result.stderr.splitlines()[-1].startswith("ERROR: ")
        assert isinstance(result.exception, SystemExit)

    def test_a_managed_repository_is_prepared_first(
        self, one_note_folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The folder holds a note, so there is no place to clone into."""
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GIT_REPO_URL", "https://example.com/vault.git"
        )
        result = CliRunner().invoke(app, ["admin", "index"])
        assert result.exit_code == 1
        assert str(result.exception) == (
            "Managed mode requires SOURCE_DIR to be empty or a git repository: "
            f"{one_note_folder}"
        )
        assert result.stdout == ""
