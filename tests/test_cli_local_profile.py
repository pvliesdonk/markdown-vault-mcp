"""Local client profile selection and CLI integration."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from markdown_vault_mcp._cli_client import (
    _LOCAL_KEYS,
    ClientError,
    apply_local_profile,
)
from markdown_vault_mcp._config_surface import domain_env_suffixes
from markdown_vault_mcp.cli import app
from markdown_vault_mcp.config import ProjectConfig

if TYPE_CHECKING:
    from pathlib import Path

PREFIX = "MARKDOWN_VAULT_MCP_"


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Select a synthetic profile."""
    monkeypatch.delenv("OPENAI_EMBEDDING_MODEL", raising=False)
    path = tmp_path / "client.toml"
    monkeypatch.setenv(PREFIX + "CLIENT_CONFIG", str(path))
    return path


def test_keys_match_config_surface() -> None:
    assert {key.upper() for key in _LOCAL_KEYS} <= domain_env_suffixes(ProjectConfig)


def test_defaults_and_precedence(profile: Path, tmp_path: Path) -> None:
    profile.write_text(
        f'[local]\nsource_dir="{tmp_path}"\nindex_path="{tmp_path}/index.db"\nindex_exclude="private/**"\n'
    )
    with patch.dict(
        os.environ,
        {
            PREFIX + "SOURCE_DIR": str(tmp_path / "."),
            PREFIX + "INDEX_PATH": " ",
            PREFIX + "EXCLUDE": "old/**",
        },
    ):
        apply_local_profile()
        assert os.environ[PREFIX + "INDEX_PATH"] == str(tmp_path / "index.db")
        assert PREFIX + "INDEX_EXCLUDE" not in os.environ
    with patch.dict(os.environ, {PREFIX + "INDEX_PATH": "/override"}):
        apply_local_profile()
        assert os.environ[PREFIX + "INDEX_PATH"] == "/override"
        assert os.environ[PREFIX + "INDEX_EXCLUDE"] == "private/**"


def test_bare_openai_model_overrides_profile(profile: Path, tmp_path: Path) -> None:
    profile.write_text(
        f'[local]\nsource_dir="{tmp_path}"\nopenai_embedding_model="file-model"\n'
    )
    with patch.dict(os.environ, {"OPENAI_EMBEDDING_MODEL": "env-model"}):
        apply_local_profile()
        assert ProjectConfig.from_env().openai_embedding_model == "env-model"
    with patch.dict(os.environ, {"OPENAI_EMBEDDING_MODEL": "  "}):
        apply_local_profile()
        assert os.environ[PREFIX + "OPENAI_EMBEDDING_MODEL"] == "file-model"


@pytest.mark.parametrize("selection", ["flag", "env"])
def test_other_vault_ignores_profile(
    profile: Path, tmp_path: Path, selection: str
) -> None:
    profile.write_text(
        f'[local]\nsource_dir="{tmp_path}/first"\nindex_path="{tmp_path}/index.db"\n'
    )
    other = str(tmp_path / "other")
    with patch.dict(
        os.environ, {PREFIX + "SOURCE_DIR": other} if selection == "env" else {}
    ):
        before = dict(os.environ)
        apply_local_profile(other if selection == "flag" else None)
        assert dict(os.environ) == before


@pytest.mark.parametrize(
    "content",
    [
        '[local]\nsource_dir="/vault"\nunknown="x"',
        '[local]\nsource_dir="/vault"\ngit_token="secret"',
        '[local]\nsource_dir="/vault"\ngit_repo_url="x"',
        '[local]\nsource_dir="/vault"\nmax_chunk_words="1"',
        '[local]\nsource_dir="/vault"\nexclude="x"',
        '[local]\nsource_dir="/vault"\nindex_exclude=false',
        '[local]\nsource_dir="/vault"\nindex_exclude=1',
        '[local]\nsource_dir="/vault"\nindex_exclude=[]',
        '[local]\nsource_dir="/vault"\nindex_path="relative"',
        '[local]\nsource_dir="relative"',
        '[local]\nindex_exclude="x"',
        'local="bad"',
    ],
)
def test_invalid_local_profile_is_rejected_atomically(
    profile: Path, content: str
) -> None:
    profile.write_text(content)
    with patch.dict(os.environ):
        before = dict(os.environ)
        with pytest.raises(ClientError):
            apply_local_profile()
        assert dict(os.environ) == before


def test_home_expansion(
    profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    profile.write_text('[local]\nsource_dir="~/notes"\n')
    with patch.dict(os.environ):
        apply_local_profile()
        assert os.environ[PREFIX + "SOURCE_DIR"] == str(tmp_path / "notes")


def test_literal_home_in_selected_env_does_not_match_profile(
    profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    profile.write_text(
        f'[local]\nsource_dir="{tmp_path}/notes"\nindex_path="{tmp_path}/index.db"\n'
    )
    with patch.dict(os.environ, {PREFIX + "SOURCE_DIR": "~/notes"}):
        apply_local_profile()
        assert PREFIX + "INDEX_PATH" not in os.environ


def test_reader_empty_source_dir_does_not_use_profile_index(
    profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    (tmp_path / "note.md").write_text("# Cwd note\n")
    profile.write_text(
        f'[local]\nsource_dir="{vault}"\nindex_path="{tmp_path}/index.db"\n'
    )
    monkeypatch.chdir(tmp_path)
    with patch.dict(os.environ):
        result = CliRunner().invoke(app, ["read", "note.md", "--source-dir", ""])
        assert PREFIX + "INDEX_PATH" not in os.environ
    assert result.exit_code == 0, result.output
    assert "Cwd note" in result.output


def test_unknown_home_user_reports_local_key(profile: Path) -> None:
    profile.write_text('[local]\nsource_dir="~nosuchuser/notes"\n')
    with patch.dict(os.environ):
        result = CliRunner().invoke(app, ["read", "note.md"])
    assert result.exit_code == 2
    assert result.output.count("ERROR:") == 1
    assert "source_dir" in result.output
    assert len(result.output.splitlines()) == 1


def test_index_search_reindex_and_other_vault(
    profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "first.md").write_text("# First\n\nquartzneedle\n")
    index = tmp_path / "index.db"
    profile.write_text(f'[local]\nsource_dir="{vault}"\nindex_path="{index}"\n')
    runner = CliRunner()
    monkeypatch.chdir(tmp_path)

    # Each invocation is a separate shell; the CLI deliberately fills os.environ.
    def run(args: list[str]):
        with patch.dict(os.environ):
            return runner.invoke(app, args)

    result = run(["admin", "index"])
    assert result.exit_code == 0, result.output
    assert index.exists()
    result = run(["search", "quartzneedle", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)[0]["path"] == "first.md"
    (vault / "second.md").write_text("# Second\n\ntopazneedle\n")
    result = run(["admin", "reindex"])
    assert result.exit_code == 0, result.output
    result = run(["read", "second.md", "--json"])
    assert result.exit_code == 0, result.output
    assert "topazneedle" in result.stdout
    result = run(["search", "topazneedle", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)[0]["path"] == "second.md"
    other = tmp_path / "other"
    other.mkdir()
    (other / "other.md").write_text("# Other\n\nopalneedle\n")
    before = index.read_bytes()
    result = run(["search", "opalneedle", "--source-dir", str(other), "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)[0]["path"] == "other.md"
    result = run(["admin", "index", "--source-dir", str(other)])
    assert result.exit_code == 0, result.output
    assert index.read_bytes() == before


@pytest.mark.parametrize("args", [["admin", "index"], ["search", "word"]])
def test_cli_reports_bad_local_once(
    profile: Path, tmp_path: Path, args: list[str]
) -> None:
    profile.write_text(f'[local]\nsource_dir="{tmp_path}"\nunknown="x"\n')
    with patch.dict(os.environ):
        result = CliRunner().invoke(app, args)
    assert result.exit_code == 2
    assert result.output.count("ERROR:") == 1
    assert "Traceback" not in result.output
