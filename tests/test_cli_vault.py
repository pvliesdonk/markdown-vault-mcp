"""The vault that a command builds from its configuration and its options."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from unittest.mock import Mock, patch

import pytest
import typer

from markdown_vault_mcp.cli import _build_vault, _vectors_kept
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections._assembly import VaultInstances
from tests.fixtures.embedding_provider import MockEmbeddingProvider

if TYPE_CHECKING:
    from collections.abc import Iterator

    from markdown_vault_core.vault_settings import VaultSettings

pytestmark = pytest.mark.small

# A folder that exists. Nothing lists or reads it.
_FOLDER = Path(__file__).parent


class _Assembly(NamedTuple):
    """What a command resolves and constructs, neither of which does anything."""

    resolve: Mock
    construct: Mock

    @property
    def config(self) -> ProjectConfig:
        """The configuration that the collaborators were resolved from."""
        config = self.resolve.call_args.args[0]
        assert isinstance(config, ProjectConfig)
        return config

    @property
    def settings(self) -> VaultSettings:
        """The settings that the vault was given."""
        settings: VaultSettings = self.construct.call_args.kwargs["settings"]
        return settings


@pytest.fixture
def assembly(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Assembly]:
    """Build no vault, model or repository; the configuration is the real one."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(_FOLDER))
    with (
        patch(
            "markdown_vault_mcp.config_sections._assembly.to_vault_instances",
            autospec=True,
            return_value=VaultInstances(
                MockEmbeddingProvider(), Mock(), Mock(), Mock(), 0
            ),
        ) as resolve,
        patch("markdown_vault_core.vault.Vault", autospec=True) as construct,
    ):
        yield _Assembly(resolve, construct)


def test_the_vault_gets_its_settings_and_collaborators(
    assembly: _Assembly, monkeypatch: pytest.MonkeyPatch, absent_dir: Path
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(absent_dir / "i.db"))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_EXCLUDE", "drafts/**")
    built = _build_vault()
    assembly.resolve.assert_called_once()
    instances = assembly.resolve.return_value
    assembly.construct.assert_called_once_with(
        source_dir=_FOLDER,
        settings=built.settings,
        embedding_provider=instances.embedding_provider,
        summarizer=instances.summarizer,
        git_strategy=instances.git_strategy,
        on_write=instances.on_write,
    )
    assert built.vault is assembly.construct.return_value
    assert built.instances is instances
    assert assembly.settings.index_path == absent_dir / "i.db"
    assert "drafts/**" in (assembly.settings.exclude_patterns or ())
    assert assembly.settings.owns_index_files


def test_the_options_of_a_command_win_over_the_environment(
    assembly: _Assembly, monkeypatch: pytest.MonkeyPatch, absent_dir: Path
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(absent_dir))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(absent_dir / "i.db"))
    _build_vault(str(_FOLDER), "other.db")
    assert assembly.construct.call_args.kwargs["source_dir"] == _FOLDER
    assert assembly.settings.index_path == Path("other.db")


def test_a_scratch_state_ignores_the_configured_file(
    assembly: _Assembly, monkeypatch: pytest.MonkeyPatch, absent_dir: Path
) -> None:
    """The file may be a running server's (#1691)."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_STATE_PATH", str(absent_dir / "s.json"))
    _build_vault()
    assert assembly.settings.state_path == absent_dir / "s.json"
    _build_vault(scratch_state=True)
    assert assembly.settings.state_path is None


def test_shared_files_are_not_owned(assembly: _Assembly) -> None:
    """A running server may own them (#1734, #1758)."""
    _build_vault(shared_files=True)
    assert not assembly.settings.owns_index_files


@pytest.mark.parametrize("managed", [True, False], ids=["managed", "token-only"])
def test_shared_files_leave_a_synchronised_checkout_as_it_is(
    assembly: _Assembly, monkeypatch: pytest.MonkeyPatch, managed: bool
) -> None:
    """A read must not clone, pull or push for the server that does (#1999)."""
    if managed:
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GIT_REPO_URL", "https://example.com/vault.git"
        )
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_GIT_TOKEN", "synthetic-token")
    _build_vault()
    assert assembly.config.git.synchronises
    _build_vault(shared_files=True)
    assert not assembly.config.git.synchronises


def test_a_scratch_index_reads_the_vectors_beside_the_configured_one(
    assembly: _Assembly, monkeypatch: pytest.MonkeyPatch, absent_dir: Path
) -> None:
    """A dry run writes nothing, and still finds what an import would reuse (#1505)."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(absent_dir / "i.db"))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_STATE_PATH", str(absent_dir / "s.json"))
    _build_vault()
    beside = assembly.settings.effective_embeddings_path()
    assert beside is not None
    _build_vault(scratch_index=True)
    assert assembly.settings.index_path is None
    assert assembly.settings.state_path is None
    assert assembly.settings.embeddings_path == beside
    assert not assembly.settings.owns_index_files


@pytest.mark.parametrize(
    ("index", "in_memory_vectors", "resolved"),
    [(None, False, False), (None, True, True), ("i.db", False, True)],
    ids=["thrown-away", "wanted-in-memory", "kept"],
)
def test_a_model_is_resolved_only_for_vectors_that_are_used(
    assembly: _Assembly,
    monkeypatch: pytest.MonkeyPatch,
    index: str | None,
    in_memory_vectors: bool,
    resolved: bool,
) -> None:
    """Resolving one may download it (#1708)."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_PROVIDER", "fastembed")
    _build_vault(index_path=index, in_memory_vectors=in_memory_vectors)
    assert (assembly.config.embedding_provider == "fastembed") is resolved


@pytest.mark.parametrize(
    ("environment", "option", "kept"),
    [
        pytest.param({}, None, False, id="nowhere"),
        pytest.param({"INDEX_PATH": ":memory:"}, None, False, id="index-in-memory"),
        pytest.param({"INDEX_PATH": "i.db"}, None, True, id="index-on-disk"),
        pytest.param({}, "i.db", True, id="index-option"),
        pytest.param({"INDEX_PATH": "i.db"}, ":memory:", False, id="option-wins"),
        pytest.param({"EMBEDDINGS_PATH": "vectors"}, None, True, id="embeddings-path"),
        pytest.param(
            {
                "EMBEDDING_STORE": "postgres",
                "EMBEDDING_POSTGRES_DSN": "host=db",
                "EMBEDDING_POSTGRES_SCHEMA": "vault_a",
            },
            None,
            True,
            id="postgres",
        ),
    ],
)
def test_vectors_are_kept_where_something_names_a_place(
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    option: str | None,
    kept: bool,
) -> None:
    for name, value in environment.items():
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{name}", value)
    assert _vectors_kept(ProjectConfig.from_env(), option) is kept


def test_an_absent_folder_is_refused_before_anything_is_resolved(
    assembly: _Assembly, absent_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An index of nothing would look like a success."""
    with pytest.raises(typer.Exit) as stopped:
        _build_vault(str(absent_dir))
    assert stopped.value.exit_code == 1
    printed = capsys.readouterr()
    assert printed.err == (
        f"ERROR: configuration error: vault directory {absent_dir} does not exist. "
        "Set MARKDOWN_VAULT_MCP_SOURCE_DIR to the path of your markdown vault.\n"
    )
    assert printed.out == ""
    assembly.resolve.assert_not_called()
