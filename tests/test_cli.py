"""Tests for cli.py — typer app, subcommand dispatch, and domain regressions."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from markdown_vault_mcp.cli import _ENV_PREFIX, _build_vault, _BuiltVault, app
from tests.conftest import MockEmbeddingProvider

if TYPE_CHECKING:
    from pathlib import Path


runner = CliRunner()


def _built(vault: MagicMock) -> _BuiltVault:
    """Wrap a mock vault the way _build_vault returns one, with mock collaborators."""
    return _BuiltVault(vault, MagicMock())


# ---------------------------------------------------------------------------
# Help / structure
# ---------------------------------------------------------------------------


def test_help_lists_all_subcommands() -> None:
    """`--help` lists serve, the read commands and the admin group (#2005)."""
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for cmd in ("serve", "search", "read", "admin"):
        assert cmd in result.output


def test_no_args_exits_nonzero() -> None:
    """Bare invocation exits with code 2 (missing required COMMAND argument)."""
    result = runner.invoke(app, [])
    assert result.exit_code == 2
    assert "serve" in result.output


def test_serve_help_exits_zero() -> None:
    """`serve --help` documents the transport flag."""
    result = runner.invoke(app, ["serve", "--help"])
    assert result.exit_code == 0
    assert "stdio" in result.output


# NOTE: these are smoke tests — they assert only that ``<cmd> --help`` exits 0
# (the command is registered and its typer.Options/Arguments are well-formed).
# We do NOT assert on the rendered help text: typer renders help via rich, whose
# wrapping/colour is terminal-width-dependent, so a long option name like
# ``--source-dir`` wraps inside the help box at CI's 80 columns. Option/argument
# behaviour is covered by the functional tests below.
def test_index_help_exits_zero() -> None:
    assert runner.invoke(app, ["admin", "index", "--help"]).exit_code == 0


def test_search_help_exits_zero() -> None:
    assert runner.invoke(app, ["search", "--help"]).exit_code == 0


def test_reindex_help_exits_zero() -> None:
    assert runner.invoke(app, ["admin", "reindex", "--help"]).exit_code == 0


def test_build_vault_valueerror_exits_nonzero() -> None:
    """A command whose _build_vault raises ValueError exits non-zero (shell $? contract)."""
    with patch(
        "markdown_vault_mcp.cli._build_vault",
        side_effect=ValueError("SOURCE_DIR not set"),
    ):
        result = runner.invoke(app, ["admin", "index"])
    assert result.exit_code != 0


# ---------------------------------------------------------------------------
# _build_vault field propagation (domain regressions)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("suffix", ["INDEX_EXCLUDE", "EXCLUDE"])
def test_build_vault_exclude_patterns_from_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    suffix: str,
) -> None:
    """INDEX_EXCLUDE, and its deprecated name EXCLUDE, reach Vault._exclude_patterns."""
    from markdown_vault_mcp.vault import Vault

    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv(f"{_ENV_PREFIX}_{suffix}", "**/*.log.md,.obsidian/**")

    result = _build_vault().vault
    assert isinstance(result, Vault)
    # Configured patterns plus the derived folder-conventions excludes.
    assert result._exclude_patterns == [
        "**/*.log.md",
        ".obsidian/**",
        ".conventions.md",
        "**/.conventions.md",
        "_conventions.md",
        "**/_conventions.md",
    ]


def test_build_vault_attachment_fields_from_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MARKDOWN_VAULT_MCP_ATTACHMENT_* env vars reach the Vault."""
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv(f"{_ENV_PREFIX}_ATTACHMENT_EXTENSIONS", "pdf,png,jpg")
    monkeypatch.setenv(f"{_ENV_PREFIX}_MAX_ATTACHMENT_SIZE_MB", "25")

    result = _build_vault().vault
    assert result._attachment_extensions == ("pdf", "png", "jpg")
    assert result._max_attachment_size_mb == 25.0


def test_build_vault_index_path_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``index_path`` kwarg override reaches the Vault._index_path."""
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    custom_index = tmp_path / "custom.sqlite"
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))

    result = _build_vault(index_path=str(custom_index)).vault
    assert result._index_path == custom_index


def test_build_vault_exclude_patterns_are_functional(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Behavioural regression: Vault built via _build_vault actually excludes.

    Previously the CLI path dropped exclude_patterns so
    Vault._is_path_excluded always returned False.
    """
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv(f"{_ENV_PREFIX}_INDEX_EXCLUDE", "**/*.log.md,.obsidian/**")

    vault = _build_vault().vault
    assert vault._doc_mgr._is_path_excluded("sessions/2026-04-09/chat.log.md") is True
    assert vault._doc_mgr._is_path_excluded(".obsidian/workspace.json.md") is True
    assert vault._doc_mgr._is_path_excluded("notes/alpha.md") is False
    assert vault._doc_mgr._is_path_excluded("decisions/2026-04-09-auth.md") is False


# ---------------------------------------------------------------------------
# index command
# ---------------------------------------------------------------------------


def test_index_prints_stats() -> None:
    """``index`` prints indexed documents and chunks."""
    mock_vault = MagicMock()
    mock_stats = MagicMock()
    mock_stats.vault_root_empty = False  # a real IndexStats's default
    mock_stats.documents_indexed = 42
    mock_stats.chunks_indexed = 128
    mock_vault.index.build_index.return_value = mock_stats

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "index"])

    assert result.exit_code == 0, result.output
    mock_vault.index.build_index.assert_called_once_with(force=False)
    assert "42 documents" in result.output
    assert "128 chunks" in result.output


def test_index_force_propagates() -> None:
    """``--force`` is forwarded to build_index and build_embeddings."""
    mock_vault = MagicMock()
    mock_stats = MagicMock()
    mock_stats.vault_root_empty = False  # a real IndexStats's default
    mock_stats.documents_indexed = 10
    mock_stats.chunks_indexed = 30
    mock_vault.index.build_index.return_value = mock_stats
    mock_vault.index.build_embeddings.return_value = 30

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "index", "--force"])

    assert result.exit_code == 0, result.output
    mock_vault.index.build_index.assert_called_once_with(force=True)
    mock_vault.index.build_embeddings.assert_called_once_with(force=True)


def test_index_closes_the_vault_then_its_collaborators_even_on_failure() -> None:
    """A command closes what _build_vault built, vault first, also when it fails (#1765)."""
    mock_vault = MagicMock()
    mock_vault.index.build_index.side_effect = RuntimeError("boom")
    instances = MagicMock()
    order = MagicMock()
    order.attach_mock(mock_vault.close, "vault_close")
    order.attach_mock(instances.close, "instances_close")

    with patch(
        "markdown_vault_mcp.cli._build_vault",
        return_value=_BuiltVault(mock_vault, instances),
    ):
        result = runner.invoke(app, ["admin", "index"])

    assert result.exit_code != 0
    assert [c[0] for c in order.mock_calls] == ["vault_close", "instances_close"]


def test_index_builds_embeddings_when_configured() -> None:
    """``index`` calls build_embeddings() after build_index() when configured."""
    mock_vault = MagicMock()
    mock_stats = MagicMock()
    mock_stats.vault_root_empty = False  # a real IndexStats's default
    mock_stats.documents_indexed = 5
    mock_stats.chunks_indexed = 20
    mock_vault.index.build_index.return_value = mock_stats
    mock_vault.index.build_embeddings.return_value = 20

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "index"])

    assert result.exit_code == 0, result.output
    mock_vault.index.build_embeddings.assert_called_once_with(force=False)
    assert "20 chunks" in result.output


def test_index_swallows_embeddings_not_configured_error() -> None:
    """Embedding graceful-degradation: EmbeddingsNotConfiguredError exits 0 (#774)."""
    from markdown_vault_mcp.exceptions import EmbeddingsNotConfiguredError

    mock_vault = MagicMock()
    mock_stats = MagicMock()
    mock_stats.vault_root_empty = False  # a real IndexStats's default
    mock_stats.documents_indexed = 5
    mock_stats.chunks_indexed = 20
    mock_vault.index.build_index.return_value = mock_stats
    mock_vault.index.build_embeddings.side_effect = EmbeddingsNotConfiguredError(
        "not configured"
    )

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "index"])

    assert result.exit_code == 0, result.output
    mock_vault.index.build_embeddings.assert_called_once()
    assert "5 documents" in result.output


def test_index_surfaces_internal_valueerror_from_embeddings() -> None:
    """An internal ValueError (not EmbeddingsNotConfiguredError) surfaces (#774)."""
    mock_vault = MagicMock()
    mock_stats = MagicMock()
    mock_stats.vault_root_empty = False  # a real IndexStats's default
    mock_stats.documents_indexed = 5
    mock_stats.chunks_indexed = 20
    mock_vault.index.build_index.return_value = mock_stats
    mock_vault.index.build_embeddings.side_effect = ValueError(
        "Failed to load vector index after _load_vectors()"
    )

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "index"])

    assert result.exit_code != 0


# ---------------------------------------------------------------------------
# search command
# ---------------------------------------------------------------------------


def test_search_text_output() -> None:
    """``search`` prints path, score, and title in plain mode."""
    from markdown_vault_mcp.types import SearchResult

    mock_result = SearchResult(
        path="notes/test.md",
        title="Test Note",
        folder="notes",
        heading=None,
        content="test",
        score=0.9876,
        search_type="keyword",
        frontmatter={},
    )

    mock_vault = MagicMock()
    mock_vault.reader.search.return_value = [mock_result]

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["search", "test"])

    assert result.exit_code == 0, result.output
    assert "notes/test.md" in result.output
    assert "0.9876" in result.output
    assert "Test Note" in result.output


def test_search_json_output() -> None:
    """``search --json`` emits a valid JSON array."""
    from markdown_vault_mcp.types import SearchResult

    sr = SearchResult(
        path="a.md",
        title="Note A",
        folder="",
        heading=None,
        content="hello",
        score=1.0,
        search_type="keyword",
        frontmatter={},
    )
    mock_vault = MagicMock()
    mock_vault.reader.search.return_value = [sr]

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["search", "test", "--json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert len(data) == 1
    assert data[0]["path"] == "a.md"
    assert data[0]["score"] == 1.0


def test_search_json_multiple_results() -> None:
    """``search --json`` with multiple results emits them all."""
    from markdown_vault_mcp.types import SearchResult

    results = [
        SearchResult(
            path="notes/alpha.md",
            title="Alpha",
            folder="notes",
            heading=None,
            content="some text",
            score=0.75,
            search_type="keyword",
            frontmatter={},
        ),
        SearchResult(
            path="notes/beta.md",
            title="Beta",
            folder="notes",
            heading="Section",
            content="more text",
            score=0.55,
            search_type="keyword",
            frontmatter={"tag": "x"},
        ),
    ]
    mock_vault = MagicMock()
    mock_vault.reader.search.return_value = results

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["search", "alpha", "--json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert isinstance(data, list)
    assert len(data) == 2
    assert data[0]["path"] == "notes/alpha.md"
    assert data[1]["path"] == "notes/beta.md"


def test_search_json_empty_results() -> None:
    """``search --json`` with no results outputs an empty JSON array."""
    mock_vault = MagicMock()
    mock_vault.reader.search.return_value = []

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["search", "nothing", "--json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data == []


def test_search_passes_options() -> None:
    """``search`` forwards -n/-m/--folder to vault.reader.search."""
    mock_vault = MagicMock()
    mock_vault.reader.search.return_value = []

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(
            app,
            ["search", "query", "-n", "5", "-m", "semantic", "--folder", "Journal"],
        )

    assert result.exit_code == 0, result.output
    mock_vault.reader.search.assert_called_once_with(
        "query", limit=5, mode="semantic", folder="Journal"
    )


# ---------------------------------------------------------------------------
# reindex command
# ---------------------------------------------------------------------------


def test_reindex_prints_stats() -> None:
    """``reindex`` prints all five counters."""
    mock_result = MagicMock()
    mock_result.added = 3
    mock_result.modified = 1
    mock_result.deleted = 2
    mock_result.unchanged = 10
    mock_result.skipped = 4

    mock_vault = MagicMock()
    mock_result.vault_root_empty = False  # a real ReindexResult's default
    mock_vault.index.reindex.return_value = mock_result

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "reindex"])

    assert result.exit_code == 0, result.output
    assert "3 added" in result.output
    assert "1 modified" in result.output
    assert "2 deleted" in result.output
    assert "10 unchanged" in result.output
    assert "4 skipped" in result.output


def test_reindex_calls_build_index_first() -> None:
    """``reindex`` calls build_index() before reindex() (#525 contract)."""
    mock_vault = MagicMock()
    mock_result = MagicMock()
    mock_result.added = mock_result.modified = mock_result.deleted = 0
    mock_result.unchanged = mock_result.skipped = 0
    mock_result.vault_root_empty = False  # a real ReindexResult's default
    mock_vault.index.reindex.return_value = mock_result

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "reindex"])

    assert result.exit_code == 0, result.output
    # build_index must be called before reindex
    call_names = [c[0] for c in mock_vault.index.method_calls]
    assert call_names.index("build_index") < call_names.index("reindex")


def test_reindex_force_drops_and_rebuilds() -> None:
    """``--force`` passes force through to build_index (#1124 escape hatch)."""
    mock_vault = MagicMock()
    mock_result = MagicMock()
    mock_result.added = mock_result.modified = mock_result.deleted = 0
    mock_result.unchanged = mock_result.skipped = 0
    mock_result.vault_root_empty = False  # a real ReindexResult's default
    mock_vault.index.reindex.return_value = mock_result

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "reindex", "--force"])

    assert result.exit_code == 0, result.output
    mock_vault.index.build_index.assert_called_once_with(force=True)


def test_reindex_without_force_keeps_warm_restart() -> None:
    """Without ``--force`` the build stays the cheap warm-restart no-op."""
    mock_vault = MagicMock()
    mock_result = MagicMock()
    mock_result.added = mock_result.modified = mock_result.deleted = 0
    mock_result.unchanged = mock_result.skipped = 0
    mock_result.vault_root_empty = False  # a real ReindexResult's default
    mock_vault.index.reindex.return_value = mock_result

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "reindex"])

    assert result.exit_code == 0, result.output
    mock_vault.index.build_index.assert_called_once_with(force=False)


def test_reindex_builds_embeddings_when_configured() -> None:
    """``reindex`` calls build_embeddings() (no force) when configured."""
    mock_vault = MagicMock()
    mock_result = MagicMock()
    mock_result.added = 1
    mock_result.modified = mock_result.deleted = mock_result.skipped = 0
    mock_result.unchanged = 5
    mock_result.vault_root_empty = False  # a real ReindexResult's default
    mock_vault.index.reindex.return_value = mock_result
    mock_vault.index.build_embeddings.return_value = 10

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "reindex"])

    assert result.exit_code == 0, result.output
    mock_vault.index.build_embeddings.assert_called_once_with()


def test_reindex_swallows_embeddings_not_configured_error() -> None:
    """Embedding graceful-degradation: EmbeddingsNotConfiguredError exits 0 (#774)."""
    from markdown_vault_mcp.exceptions import EmbeddingsNotConfiguredError

    mock_vault = MagicMock()
    mock_result = MagicMock()
    mock_result.added = mock_result.modified = mock_result.deleted = (
        mock_result.skipped
    ) = 0
    mock_result.unchanged = 5
    mock_result.vault_root_empty = False  # a real ReindexResult's default
    mock_vault.index.reindex.return_value = mock_result
    mock_vault.index.build_embeddings.side_effect = EmbeddingsNotConfiguredError(
        "not configured"
    )

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "reindex"])

    assert result.exit_code == 0, result.output
    mock_vault.index.build_embeddings.assert_called_once()


def test_reindex_surfaces_internal_valueerror_from_embeddings() -> None:
    """An internal ValueError (not EmbeddingsNotConfiguredError) surfaces (#774)."""
    mock_vault = MagicMock()
    mock_result = MagicMock()
    mock_result.added = mock_result.modified = mock_result.deleted = (
        mock_result.skipped
    ) = 0
    mock_result.unchanged = 5
    mock_result.vault_root_empty = False  # a real ReindexResult's default
    mock_vault.index.reindex.return_value = mock_result
    mock_vault.index.build_embeddings.side_effect = ValueError(
        "Failed to load vector index after _load_vectors()"
    )

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "reindex"])

    assert result.exit_code != 0


def test_reindex_never_forces_embedding_rebuild() -> None:
    """``reindex`` always calls build_embeddings() without force (#665)."""
    mock_vault = MagicMock()
    mock_result = MagicMock()
    mock_result.added = 2
    mock_result.modified = 1
    mock_result.deleted = mock_result.skipped = 0
    mock_result.unchanged = 10
    mock_result.vault_root_empty = False  # a real ReindexResult's default
    mock_vault.index.reindex.return_value = mock_result
    mock_vault.index.build_embeddings.return_value = 4

    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "reindex"])

    assert result.exit_code == 0, result.output
    # Must be called with no arguments (no force=True)
    mock_vault.index.build_embeddings.assert_called_once_with()


def test_reindex_against_real_vault(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end: ``reindex`` on a real (unbuilt) Vault must succeed.

    Regression for a crash where reindex() was called before build_index()
    (bucket-4 readiness contract, issue #525). Mock-based tests miss this
    because they replace Vault wholesale.
    """
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    (vault_dir / "a.md").write_text("# A\n\nhello\n")
    (vault_dir / "b.md").write_text("# B\n\nworld\n")

    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv(f"{_ENV_PREFIX}_INDEX_PATH", str(tmp_path / "fts.db"))
    monkeypatch.setenv(f"{_ENV_PREFIX}_STATE_PATH", str(tmp_path / "state.json"))

    result = runner.invoke(app, ["admin", "reindex"])

    assert result.exit_code == 0, result.output
    assert "Reindex" in result.output


def test_search_without_index_path_finds_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``search`` with an in-memory index builds it before querying (#1691)."""
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    (vault_dir / "a.md").write_text("# Hello\n\nworld of notes\n")

    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.delenv(f"{_ENV_PREFIX}_INDEX_PATH", raising=False)
    monkeypatch.delenv(f"{_ENV_PREFIX}_STATE_PATH", raising=False)

    result = runner.invoke(app, ["search", "--json", "world"])

    assert result.exit_code == 0, result.output
    assert [r["path"] for r in json.loads(result.stdout)] == ["a.md"]
    # The in-memory build keeps its state in memory: a server sharing the
    # vault keeps its own change tracking (#1693).
    assert sorted(p.name for p in vault_dir.rglob("*")) == ["a.md"]


@pytest.mark.parametrize("index_path", [None, ":memory:"])
def test_search_in_memory_leaves_a_shared_state_file_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, index_path: str | None
) -> None:
    """An explicit STATE_PATH may be a running server's; search keeps its own."""
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    (vault_dir / "a.md").write_text("# Hello\n\nworld of notes\n")
    state = tmp_path / "state.json"
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv(f"{_ENV_PREFIX}_STATE_PATH", str(state))
    if index_path is None:
        monkeypatch.delenv(f"{_ENV_PREFIX}_INDEX_PATH", raising=False)
    else:
        monkeypatch.setenv(f"{_ENV_PREFIX}_INDEX_PATH", index_path)

    result = runner.invoke(app, ["search", "--json", "world"])

    assert result.exit_code == 0, result.output
    assert [r["path"] for r in json.loads(result.stdout)] == ["a.md"]
    assert not state.exists()


class _CountingProvider(MockEmbeddingProvider):
    """Mock provider counting resolutions and embed calls."""

    built = 0
    calls = 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        type(self).calls += 1
        return super().embed(texts)


def _embedding_cli_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, embeddings_path: Path | None
) -> type[_CountingProvider]:
    """One-note vault, in-memory index, explicit provider; returns its class."""
    import markdown_vault_mcp.providers as providers_mod

    counting = type("_Counting", (_CountingProvider,), {"built": 0, "calls": 0})

    def _resolve(_config: object) -> _CountingProvider:
        counting.built += 1
        return counting()

    monkeypatch.setattr(providers_mod, "get_embedding_provider", _resolve)
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    (vault_dir / "a.md").write_text("# Hello\n\nworld of notes\n")
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.delenv(f"{_ENV_PREFIX}_INDEX_PATH", raising=False)
    monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDING_PROVIDER", "fastembed")
    if embeddings_path is None:
        monkeypatch.delenv(f"{_ENV_PREFIX}_EMBEDDINGS_PATH", raising=False)
    else:
        monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDINGS_PATH", str(embeddings_path))
    return counting


def test_search_by_meaning_on_an_in_memory_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With nothing to keep the vectors, semantic search embeds in memory."""
    counting = _embedding_cli_env(tmp_path, monkeypatch, None)

    result = runner.invoke(app, ["search", "--json", "-m", "semantic", "world"])

    assert result.exit_code == 0, result.output
    assert [r["path"] for r in json.loads(result.stdout)] == ["a.md"]
    assert counting.calls > 0
    assert sorted(p.name for p in tmp_path.rglob("*")) == ["a.md", "vault"]


def test_search_reads_a_configured_embeddings_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EMBEDDINGS_PATH vectors are only read, never re-embedded or written."""
    shared = tmp_path / "shared" / "embeddings"
    counting = _embedding_cli_env(tmp_path, monkeypatch, shared)

    result = runner.invoke(app, ["search", "--json", "-m", "semantic", "world"])

    assert result.exit_code == 0, result.output
    assert counting.calls == 0
    assert not shared.parent.exists()


@pytest.mark.parametrize("command", ["index", "reindex"])
def test_batch_commands_skip_embeddings_nothing_would_keep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    """Without an index or embeddings path, embedding would be paid for nothing."""
    counting = _embedding_cli_env(tmp_path, monkeypatch, None)

    result = runner.invoke(app, ["admin", command])

    assert result.exit_code == 0, result.output
    assert "Embedded" not in result.output
    assert counting.built == 0


def test_keyword_search_never_resolves_the_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A keyword query on an in-memory index needs no vectors, so no model."""
    counting = _embedding_cli_env(tmp_path, monkeypatch, None)

    result = runner.invoke(app, ["search", "--json", "world"])

    assert result.exit_code == 0, result.output
    assert [r["path"] for r in json.loads(result.stdout)] == ["a.md"]
    assert counting.built == 0


def test_mistyped_mode_embeds_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An invalid mode fails before a provider is paid to embed the vault."""
    counting = _embedding_cli_env(tmp_path, monkeypatch, None)

    result = runner.invoke(app, ["search", "-m", "sematic", "world"])

    assert counting.calls == 0
    assert result.exit_code != 0


@pytest.mark.parametrize("command", ["index", "reindex"])
def test_batch_commands_embed_into_a_configured_embeddings_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    """EMBEDDINGS_PATH keeps the vectors, so the batch commands embed into it."""
    shared = tmp_path / "shared" / "embeddings"
    counting = _embedding_cli_env(tmp_path, monkeypatch, shared)

    result = runner.invoke(app, ["admin", command])

    assert result.exit_code == 0, result.output
    assert counting.calls > 0
    assert shared.with_suffix(".sqlite3").is_file()


@pytest.mark.parametrize("embeddings_path", [True, False], ids=["set", "default"])
@pytest.mark.parametrize("fault", ["other-provider", "dimension", "corrupt"])
@pytest.mark.parametrize("mode", ["semantic", "hybrid"])
def test_search_leaves_an_unusable_shared_sidecar_alone(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    embeddings_path: bool,
    fault: str,
    mode: str,
) -> None:
    """A sidecar beside an on-disk index may be a server's; search never rebuilds it."""
    import markdown_vault_mcp.providers as providers_mod

    dim = {"value": 32}
    # "dimension": the same model name at another dimension (#1904).
    model = "fixed" if fault == "dimension" else None
    monkeypatch.setattr(
        providers_mod,
        "get_embedding_provider",
        lambda _config: MockEmbeddingProvider(dim["value"], model=model),
    )
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    (vault_dir / "a.md").write_text("# Hello\n\nworld of notes\n")
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv(f"{_ENV_PREFIX}_INDEX_PATH", str(tmp_path / "index.db"))
    monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDING_PROVIDER", "fastembed")
    # The faults below are written into the numpy store's files.
    monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDING_STORE", "numpy")
    if embeddings_path:
        monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDINGS_PATH", str(tmp_path / "emb"))
    else:
        monkeypatch.delenv(f"{_ENV_PREFIX}_EMBEDDINGS_PATH", raising=False)
    assert runner.invoke(app, ["admin", "index"]).exit_code == 0
    if fault == "corrupt":
        next(tmp_path.glob("*.npy")).write_bytes(b"")
    else:
        dim["value"] = 16
    sidecars = sorted(tmp_path.glob("*.npy")) + sorted(tmp_path.glob("*.json"))
    sidecars = [p for p in sidecars if not p.name.endswith(".state.json")]
    before = [p.read_bytes() for p in sidecars]

    result = runner.invoke(app, ["search", "-m", mode, "world"])

    assert result.exit_code == 1
    assert "ERROR: cannot search by meaning" in result.stderr
    remedy = "run admin index" if fault == "corrupt" else "embedding settings"
    assert remedy in result.stderr
    assert [p.read_bytes() for p in sidecars] == before


def _index_dump(db: Path) -> list[str]:
    """Every row and schema statement of an index, through a read-only open."""
    import sqlite3

    conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


@pytest.mark.parametrize("cli_weights", ["title:5", "title:2", None])
def test_search_leaves_an_on_disk_index_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli_weights: str | None
) -> None:
    """Opening a server's index commits nothing, whatever this shell's weights (#1758)."""
    import sqlite3

    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    (vault_dir / "a.md").write_text("# Hello\n\nworld of notes\n")
    db = tmp_path / "index.db"
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv(f"{_ENV_PREFIX}_INDEX_PATH", str(db))
    monkeypatch.setenv(f"{_ENV_PREFIX}_FTS_WEIGHTS", "title:5")
    assert runner.invoke(app, ["admin", "index"]).exit_code == 0
    if cli_weights is None:
        monkeypatch.delenv(f"{_ENV_PREFIX}_FTS_WEIGHTS")
    else:
        monkeypatch.setenv(f"{_ENV_PREFIX}_FTS_WEIGHTS", cli_weights)
    before = _index_dump(db)
    server = sqlite3.connect(db)  # stands in for the server's open connection
    try:
        version = server.execute("PRAGMA data_version").fetchone()[0]

        result = runner.invoke(app, ["search", "--json", "world"])

        assert server.execute("PRAGMA data_version").fetchone()[0] == version
    finally:
        server.close()
    assert result.exit_code == 0, result.output
    assert [r["path"] for r in json.loads(result.stdout)] == ["a.md"]
    assert _index_dump(db) == before


@pytest.mark.parametrize("mode", ["semantic", "hybrid"])
def test_search_by_meaning_reads_a_shared_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Stored vectors beside a read-only index answer, and the index stays as it was."""
    import markdown_vault_mcp.providers as providers_mod

    monkeypatch.setattr(
        providers_mod, "get_embedding_provider", lambda _c: MockEmbeddingProvider()
    )
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    (vault_dir / "a.md").write_text("# Hello\n\nworld of notes\n")
    db = tmp_path / "index.db"
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv(f"{_ENV_PREFIX}_INDEX_PATH", str(db))
    monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDING_PROVIDER", "fastembed")
    monkeypatch.delenv(f"{_ENV_PREFIX}_EMBEDDINGS_PATH", raising=False)
    assert runner.invoke(app, ["admin", "index"]).exit_code == 0
    before = _index_dump(db)

    result = runner.invoke(app, ["search", "--json", "-m", mode, "world"])

    assert result.exit_code == 0, result.output
    assert [r["path"] for r in json.loads(result.stdout)] == ["a.md"]
    assert _index_dump(db) == before


def test_search_without_the_index_file_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing on-disk index is reported, not created under a server (#1758)."""
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    (vault_dir / "a.md").write_text("# Hello\n\nworld of notes\n")
    db = tmp_path / "index.db"
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv(f"{_ENV_PREFIX}_INDEX_PATH", str(db))

    result = runner.invoke(app, ["search", "world"])

    assert result.exit_code == 1
    assert f"ERROR: no index at {db}" in result.stderr
    assert sorted(p.name for p in tmp_path.iterdir()) == ["vault"]


def test_search_leaves_a_legacy_state_file_where_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seeding a server's state file from the pre-#1693 copy is the server's job."""
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    (vault_dir / "a.md").write_text("# Hello\n\nworld of notes\n")
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv(f"{_ENV_PREFIX}_INDEX_PATH", str(tmp_path / "index.db"))
    assert runner.invoke(app, ["admin", "index"]).exit_code == 0
    state = tmp_path / "index.db.state.json"
    legacy = vault_dir / ".markdown_vault_mcp" / "state.json"
    legacy.parent.mkdir()
    legacy.write_bytes(state.read_bytes())
    state.unlink()

    result = runner.invoke(app, ["search", "world"])

    assert result.exit_code == 0, result.output
    assert not state.exists()


def test_search_never_builds_an_on_disk_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An on-disk index may be a running server's; search only reads it (#1691)."""
    from markdown_vault_mcp.facets.index import IndexFacet

    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    (vault_dir / "a.md").write_text("# Hello\n\nworld of notes\n")
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(vault_dir))
    monkeypatch.setenv(f"{_ENV_PREFIX}_INDEX_PATH", str(tmp_path / "fts.db"))
    assert runner.invoke(app, ["admin", "index"]).exit_code == 0

    calls: list[bool] = []

    def _record(*_args: object, **_kwargs: object) -> None:
        calls.append(True)

    monkeypatch.setattr(IndexFacet, "build_index", _record)
    result = runner.invoke(app, ["search", "--json", "world"])

    assert result.exit_code == 0, result.output
    assert calls == []
    assert [r["path"] for r in json.loads(result.stdout)] == ["a.md"]


def test_index_refuses_an_absent_source_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch command over a missing directory exits 1 naming the variable."""
    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(tmp_path / "absent"))
    result = runner.invoke(app, ["admin", "index"])
    assert result.exit_code == 1
    assert "MARKDOWN_VAULT_MCP_SOURCE_DIR" in result.output


def test_unusable_vectors_message_names_the_remedy_for_each_fault() -> None:
    """A mismatch points at the settings that built the vectors; damage at a rebuild (#1778)."""
    from markdown_vault_mcp.cli import _unusable_vectors_message
    from markdown_vault_mcp.exceptions import StoreCorruptError, StoreIncompatibleError

    mismatch = StoreIncompatibleError("other model", backend="numpy", location="x")
    damage = StoreCorruptError("bad json", backend="numpy", location="x")
    assert "Search with the embedding settings" in _unusable_vectors_message(mismatch)
    assert "To rebuild them" in _unusable_vectors_message(damage)
    assert "bad json. The vectors" in _unusable_vectors_message(damage)


def test_postgres_keeps_the_vectors_for_the_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from markdown_vault_mcp.cli import _vectors_kept
    from markdown_vault_mcp.config import ProjectConfig

    monkeypatch.setenv(f"{_ENV_PREFIX}_SOURCE_DIR", str(tmp_path))
    monkeypatch.delenv(f"{_ENV_PREFIX}_INDEX_PATH", raising=False)
    monkeypatch.delenv(f"{_ENV_PREFIX}_EMBEDDINGS_PATH", raising=False)
    monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDING_STORE", "postgres")
    monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDING_POSTGRES_DSN", "host=db")
    monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDING_POSTGRES_SCHEMA", "vault_a")
    assert _vectors_kept(ProjectConfig.from_env(), None)


@pytest.mark.parametrize("seeded", [True, False], ids=["populated", "empty"])
def test_search_by_meaning_reads_a_postgres_store_without_an_index_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, postgres_schema: Any, seeded: bool
) -> None:
    """The vectors live in PostgreSQL: search reads them, it never embeds over them."""
    from markdown_vault_mcp.config_sections import VaultSettings
    from markdown_vault_mcp.vault import Vault

    counting = _embedding_cli_env(tmp_path, monkeypatch, None)
    settings = VaultSettings(
        index_path=tmp_path / "seed.db",
        read_only=False,
        embedding_store="postgres",
        embedding_search="streamed",
        embedding_postgres_dsn=postgres_schema.dsn,
        embedding_postgres_schema=postgres_schema.name,
    )
    if seeded:
        seed = Vault(
            source_dir=tmp_path / "vault",
            settings=settings,
            embedding_provider=counting(),
        )
        try:
            seed.index.build_index()
            seed.index.build_embeddings()
        finally:
            seed.close()
    # A note the store does not hold yet: reading must not try to embed it.
    (tmp_path / "vault" / "b.md").write_text("# Later\n\nanother world\n")
    monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDING_STORE", "postgres")
    monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDING_POSTGRES_DSN", postgres_schema.dsn)
    monkeypatch.setenv(f"{_ENV_PREFIX}_EMBEDDING_POSTGRES_SCHEMA", postgres_schema.name)

    result = runner.invoke(app, ["search", "--json", "-m", "semantic", "world"])

    assert result.exit_code == 0, result.output
    found = [r["path"] for r in json.loads(result.stdout)]
    assert found == (["a.md"] if seeded else [])  # what the store holds, no more


def test_index_reports_a_failed_model_change_rebuild() -> None:
    """#1946: a model change whose rebuild published nothing exits 1, no traceback."""
    from markdown_vault_mcp.exceptions import EmbeddingsRebuildFailedError

    mock_vault = MagicMock()
    mock_stats = MagicMock()
    mock_stats.vault_root_empty = False
    mock_stats.documents_indexed = 5
    mock_stats.chunks_indexed = 20
    mock_vault.index.build_index.return_value = mock_stats
    mock_vault.index.build_embeddings.side_effect = EmbeddingsRebuildFailedError()
    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "index", "--force"])
    assert result.exit_code == 1
    assert "Retry when the provider recovers" in result.output
    assert "Traceback" not in result.output


def test_index_reports_an_unpublished_rebuild() -> None:
    """#1505: a forced rebuild that kept the old embeddings exits non-zero, saying so."""
    from markdown_vault_mcp.exceptions import EmbeddingsNotPublishedError

    mock_vault = MagicMock()
    mock_stats = MagicMock()
    mock_stats.vault_root_empty = False  # a real IndexStats's default
    mock_stats.documents_indexed = 5
    mock_stats.chunks_indexed = 20
    mock_vault.index.build_index.return_value = mock_stats
    mock_vault.index.build_embeddings.side_effect = EmbeddingsNotPublishedError(
        failed_batches=1
    )
    with patch("markdown_vault_mcp.cli._build_vault", return_value=_built(mock_vault)):
        result = runner.invoke(app, ["admin", "index", "--force"])
    assert result.exit_code == 1
    assert "kept" in result.output
