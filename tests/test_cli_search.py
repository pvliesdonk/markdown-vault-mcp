"""How ``search`` reads a local vault, whose files a running server may own.

What the command asks for is tested in ``test_cli_search_controls.py``.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from markdown_vault_core.exceptions import StoreCorruptError, StoreIncompatibleError
from markdown_vault_core.facets.index import IndexFacet
from markdown_vault_core.types import SearchResult
from markdown_vault_mcp.cli import app
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.keyword_index_holder import Holder
from tests.fixtures.vector_store_files import stored_vector_files

if TYPE_CHECKING:
    from collections.abc import Iterator
    from unittest.mock import Mock

    from tests.fixtures.cli_vault import BuiltVault
    from tests.fixtures.postgres import PostgresSchema


@pytest.mark.small
class TestTheVault:
    """What the search asks of the vault it built."""

    def test_the_hits_of_the_vault_are_shown(self, built_vault: BuiltVault) -> None:
        built_vault.vault.reader.search.return_value = [
            SearchResult(
                path="notes/a.md",
                title="A",
                folder="notes",
                heading=None,
                content="needle",
                score=0.5,
                search_type="keyword",
                frontmatter={"kind": "note"},
            )
        ]
        options = "--source-dir vault --folder notes -n 5 --mode semantic --json"
        result = CliRunner().invoke(app, ["search", "needle", *options.split()])
        assert result.exit_code == 0, result.output
        (hit,) = json.loads(result.stdout)
        assert (hit["path"], hit["score"]) == ("notes/a.md", 0.5)
        built_vault.build.assert_called_once_with(
            "vault",
            None,
            scratch_state=True,
            in_memory_vectors=True,
            shared_files=True,
        )
        built_vault.vault.reader.search.assert_called_once_with(
            "needle", limit=5, mode="semantic", folder="notes"
        )

    def test_the_other_controls_reach_the_vault(self, built_vault: BuiltVault) -> None:
        options = "--filter kind=note --chunks-per-file 2 --snippet-words 0"
        result = CliRunner().invoke(app, ["search", "needle", *options.split()])
        assert result.exit_code == 0, result.output
        built_vault.vault.reader.search.assert_called_once_with(
            "needle",
            limit=10,
            mode="keyword",
            folder=None,
            filters={"kind": "note"},
            chunks_per_file=2,
            snippet_words=0,
        )

    @pytest.mark.parametrize("path", ["", ":memory:"], ids=["unset", "named"])
    def test_an_index_in_memory_is_built_first(
        self, built_vault: BuiltVault, monkeypatch: pytest.MonkeyPatch, path: str
    ) -> None:
        """It is empty until then (#1691), and its state is no server's."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", path)
        result = CliRunner().invoke(app, ["search", "needle"])
        assert result.exit_code == 0, result.output
        built_vault.vault.index.build_index.assert_called_once_with()
        assert built_vault.build.call_args.kwargs["scratch_state"] is True

    def test_an_index_on_disk_is_only_read(
        self, built_vault: BuiltVault, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Any file will do: the command only checks that there is one.
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", __file__)
        result = CliRunner().invoke(app, ["search", "needle", "--mode", "semantic"])
        assert result.exit_code == 0, result.output
        built_vault.vault.index.build_index.assert_not_called()
        built_vault.vault.index.build_embeddings.assert_not_called()
        assert built_vault.build.call_args.kwargs["scratch_state"] is False

    def test_an_index_that_is_not_there_is_refused(
        self,
        built_vault: BuiltVault,
        monkeypatch: pytest.MonkeyPatch,
        absent_dir: Path,
    ) -> None:
        """Opening it would create a file that a server is about to own (#1758)."""
        path = absent_dir / "index.db"
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(path))
        result = CliRunner().invoke(app, ["search", "needle"])
        assert result.exit_code == 1
        assert result.stderr == (
            f"ERROR: no index at {path}. Build it with index, or start the server "
            "that owns it.\n"
        )
        built_vault.build.assert_not_called()

    @pytest.mark.parametrize(
        ("mode", "status", "embeds"),
        [
            pytest.param("semantic", (True, None), True, id="semantic"),
            pytest.param("hybrid", (True, None), True, id="hybrid"),
            pytest.param("keyword", (True, None), False, id="keyword"),
            pytest.param("auto", (True, None), False, id="auto"),
            pytest.param("semantic", (True, "vectors"), False, id="kept-elsewhere"),
            pytest.param("semantic", (False, None), False, id="no-provider"),
        ],
    )
    def test_the_vault_is_embedded_only_when_nothing_keeps_the_vectors(
        self,
        built_vault: BuiltVault,
        mode: str,
        status: tuple[bool, str | None],
        embeds: bool,
    ) -> None:
        """Embedding costs money, and kept vectors may be a server's (#1708)."""
        index = built_vault.vault.index
        index.embeddings_status.return_value = dict(
            zip(("available", "path"), status, strict=True)
        )
        result = CliRunner().invoke(app, ["search", "needle", "--mode", mode])
        assert result.exit_code == 0, result.output
        assert index.build_embeddings.called is embeds
        wanted = built_vault.build.call_args.kwargs["in_memory_vectors"]
        assert wanted is (mode in ("semantic", "hybrid"))

    @pytest.mark.parametrize(
        ("refusal", "remedy"),
        [
            (StoreIncompatibleError, "Search with the embedding settings that built"),
            (StoreCorruptError, "To rebuild them, run admin index with the settings"),
        ],
        ids=["another-model", "damaged"],
    )
    def test_vectors_that_cannot_be_used_are_reported_with_a_remedy(
        self,
        built_vault: BuiltVault,
        refusal: type[StoreCorruptError | StoreIncompatibleError],
        remedy: str,
    ) -> None:
        built_vault.vault.reader.search.side_effect = refusal(
            "no match.", backend="numpy", location="vectors"
        )
        result = CliRunner().invoke(app, ["search", "needle", "--mode", "semantic"])
        assert result.exit_code == 1
        assert result.stderr.startswith(
            "ERROR: cannot search by meaning: no match. The vectors are left as they "
            f"are, since a running server may use them. {remedy}"
        )
        assert result.stderr.endswith(", or search with --mode keyword.\n")
        assert result.stdout == ""

    @pytest.mark.parametrize("fault", [None, RuntimeError("boom")], ids=["ok", "fault"])
    def test_the_vault_is_closed(
        self, built_vault: BuiltVault, fault: Exception | None
    ) -> None:
        built_vault.vault.reader.search.side_effect = fault
        CliRunner().invoke(app, ["search", "needle"])
        built_vault.vault.close.assert_called_once_with()
        built_vault.instances.close.assert_called_once_with()


@pytest.fixture
def get_model(monkeypatch: pytest.MonkeyPatch) -> Iterator[Mock]:
    """Resolve the configured embedding provider to one that runs in-process."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_PROVIDER", "fastembed")
    with patch(
        "markdown_vault_core.providers.get_embedding_provider", autospec=True
    ) as resolve:
        resolve.return_value = MockEmbeddingProvider()
        yield resolve


@pytest.fixture
def index_file(
    one_note_folder: Path,  # noqa: ARG001 - the index is built from it
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """An index on disk, as the server that shares it built it."""
    path = tmp_path / "index.db"
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_FTS_WEIGHTS", "title:5")
    result = CliRunner().invoke(app, ["admin", "index"])
    assert result.exit_code == 0, result.output
    return path


def _found(*options: str) -> list[str]:
    """Search for a word of the note, and return the paths found."""
    result = CliRunner().invoke(app, ["search", "--json", "world", *options])
    assert result.exit_code == 0, result.output
    return [hit["path"] for hit in json.loads(result.stdout)]


def _files(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def _dump(path: Path) -> list[str]:
    """Every row and schema statement of an index, through a read-only open."""
    connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    try:
        return list(connection.iterdump())
    finally:
        connection.close()


@pytest.mark.medium  # The vault, its index and its vectors are files.
class TestOnDisk:
    """A search leaves every file as it was, also when it is refused."""

    @pytest.mark.parametrize("mode", ["keyword", "semantic"])
    @pytest.mark.usefixtures("one_note_folder", "get_model")
    def test_a_search_in_memory_writes_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_STATE_PATH", str(tmp_path / "s.json"))
        assert _found("--mode", mode) == ["a.md"]
        assert _files(tmp_path) == ["vault", "vault/a.md"]

    @pytest.mark.usefixtures("one_note_folder")
    def test_a_configured_place_for_vectors_is_only_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, get_model: Mock
    ) -> None:
        """An empty one stays empty: filling it is the server's work."""
        vectors = tmp_path / "shared" / "embeddings"
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH", str(vectors))
        assert _found("--mode", "semantic") == []
        get_model.assert_called_once()
        assert _files(tmp_path) == ["vault", "vault/a.md"]

    def test_an_index_opened_with_other_weights_is_unchanged(
        self, index_file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Even the ranking weights of this shell are not committed (#1758)."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_FTS_WEIGHTS", "title:2")
        before = _dump(index_file)
        server = sqlite3.connect(index_file)  # The server's open connection.
        try:
            version = server.execute("PRAGMA data_version").fetchone()
            assert _found() == ["a.md"]
            assert server.execute("PRAGMA data_version").fetchone() == version
        finally:
            server.close()
        assert _dump(index_file) == before

    def test_a_search_runs_beside_the_server_that_owns_the_index(
        self, index_file: Path
    ) -> None:
        """The commands that write are refused there (#1890)."""
        server = Holder(index_file)
        try:
            assert _found() == ["a.md"]
        finally:
            server.stop()

    @pytest.mark.parametrize("fault", ["another-dimension", "damaged"])
    @pytest.mark.usefixtures("one_note_folder")
    def test_vectors_that_cannot_be_used_are_left_as_they_are(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        get_model: Mock,
        fault: str,
    ) -> None:
        """The vault of a server would rebuild them (#1734)."""
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(tmp_path / "index.db"))
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH", str(tmp_path / "vectors")
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_STORE", "numpy")
        get_model.return_value = MockEmbeddingProvider(32, model="fixed")
        built = CliRunner().invoke(app, ["admin", "index"])
        assert built.exit_code == 0, built.output
        if fault == "damaged":
            next(tmp_path.glob("vectors*.npy")).write_bytes(b"")
        else:
            get_model.return_value = MockEmbeddingProvider(16, model="fixed")
        before = stored_vector_files(tmp_path)
        assert before
        result = CliRunner().invoke(app, ["search", "world", "--mode", "semantic"])
        assert result.exit_code == 1
        said = result.stderr.splitlines()[-1]
        assert said.startswith("ERROR: cannot search by meaning: ")
        assert stored_vector_files(tmp_path) == before

    def test_a_managed_checkout_is_read_without_its_repository(
        self, index_file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The folder is no checkout, which preparing it would refuse (#1999)."""
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GIT_REPO_URL", "https://example.com/vault.git"
        )
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_GIT_TOKEN", "synthetic-token")
        before = _dump(index_file)
        assert _found() == ["a.md"]
        assert _dump(index_file) == before

    def test_an_old_state_file_is_not_taken_over(
        self, index_file: Path, one_note_folder: Path
    ) -> None:
        """The server seeds its state from the old place at its next start (#1693)."""
        state = Path(f"{index_file}.state.json")
        old = one_note_folder / ".markdown_vault_mcp" / "state.json"
        old.parent.mkdir()
        state.replace(old)
        assert _found() == ["a.md"]
        assert old.is_file()
        assert not state.exists()

    @pytest.mark.usefixtures("get_model")
    def test_stored_vectors_answer_and_are_left_alone(self, index_file: Path) -> None:
        before = _dump(index_file)
        with patch.object(IndexFacet, "build_embeddings", autospec=True) as embed:
            assert _found("--mode", "semantic") == ["a.md"]
        embed.assert_not_called()
        assert _dump(index_file) == before


# The fixture marks this one large: the vectors are in a PostgreSQL server.
@pytest.mark.parametrize("stored", [True, False], ids=["populated", "empty"])
def test_vectors_in_postgres_are_only_read(
    one_note_folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    get_model: Mock,
    postgres_schema: PostgresSchema,
    stored: bool,
) -> None:
    """A store that lacks a note is not filled by a search (#1504)."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_STORE", "postgres")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_POSTGRES_DSN", postgres_schema.dsn)
    monkeypatch.setenv(
        "MARKDOWN_VAULT_MCP_EMBEDDING_POSTGRES_SCHEMA", postgres_schema.name
    )
    if stored:
        result = CliRunner().invoke(app, ["admin", "index"])
        assert result.exit_code == 0, result.output
        assert result.stdout.endswith("Embedded 1 chunks\n")
    (one_note_folder / "b.md").write_text("# Later\n\nanother world\n")
    assert _found("--mode", "semantic") == (["a.md"] if stored else [])
    assert get_model.called
