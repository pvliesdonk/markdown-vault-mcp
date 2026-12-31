"""INDEX_EXCLUDE and its deprecated name EXCLUDE (#2607)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.exceptions import ConfigurationError
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections import indexing as indexing_section
from markdown_vault_mcp.config_sections._assembly import to_vault_settings

if TYPE_CHECKING:
    from pathlib import Path

_PREFIX = "MARKDOWN_VAULT_MCP"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, absent_dir: Path) -> None:
    monkeypatch.setenv(f"{_PREFIX}_SOURCE_DIR", str(absent_dir))
    monkeypatch.delenv(f"{_PREFIX}_INDEX_EXCLUDE", raising=False)
    monkeypatch.delenv(f"{_PREFIX}_EXCLUDE", raising=False)
    monkeypatch.setattr(indexing_section, "_DEPRECATIONS_LOGGED", set())


def _deprecations(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.msg.startswith("exclude_env_deprecated")]


@pytest.mark.medium
def test_index_exclude_sets_the_patterns(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(f"{_PREFIX}_INDEX_EXCLUDE", ".obsidian/**, .trash/**")
    with caplog.at_level(logging.WARNING):
        config = ProjectConfig.from_env()
    assert config.indexing.exclude_patterns == (".obsidian/**", ".trash/**")
    assert to_vault_settings(config).exclude_patterns == (".obsidian/**", ".trash/**")
    assert _deprecations(caplog) == []


@pytest.mark.small
def test_the_old_name_still_works_and_logs_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(f"{_PREFIX}_EXCLUDE", ".obsidian/**,.trash/**")
    with caplog.at_level(logging.WARNING):
        config = ProjectConfig.from_env()
        # A CLI command may read the environment twice.
        ProjectConfig.from_env()
    assert config.indexing.exclude_patterns == (".obsidian/**", ".trash/**")
    records = _deprecations(caplog)
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert records[0].args == (2,)


@pytest.mark.small
def test_the_deprecation_survives_a_stricter_log_level(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(f"{_PREFIX}_EXCLUDE", ".obsidian/**")
    with caplog.at_level(logging.ERROR, logger="markdown_vault_mcp"):
        ProjectConfig.from_env()
    assert [r.levelno for r in _deprecations(caplog)] == [logging.ERROR]


@pytest.mark.small
@pytest.mark.parametrize("blank", ["", " , "])
def test_a_blank_old_name_is_unset_and_logs_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, blank: str
) -> None:
    monkeypatch.setenv(f"{_PREFIX}_EXCLUDE", blank)
    monkeypatch.setenv(f"{_PREFIX}_INDEX_EXCLUDE", "a/**")
    with caplog.at_level(logging.WARNING):
        config = ProjectConfig.from_env()
    assert config.indexing.exclude_patterns == ("a/**",)
    assert _deprecations(caplog) == []


@pytest.mark.small
def test_both_names_with_the_same_patterns_are_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(f"{_PREFIX}_INDEX_EXCLUDE", ".obsidian/**,.trash/**")
    monkeypatch.setenv(f"{_PREFIX}_EXCLUDE", " .obsidian/** , .trash/** ")
    config = ProjectConfig.from_env()
    assert config.indexing.exclude_patterns == (".obsidian/**", ".trash/**")


@pytest.mark.small
def test_both_names_with_different_patterns_fail_at_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(f"{_PREFIX}_INDEX_EXCLUDE", ".obsidian/**")
    monkeypatch.setenv(f"{_PREFIX}_EXCLUDE", ".trash/**")
    with pytest.raises(ConfigurationError) as excinfo:
        ProjectConfig.from_env()
    message = str(excinfo.value)
    assert "MARKDOWN_VAULT_MCP_INDEX_EXCLUDE" in message
    assert "MARKDOWN_VAULT_MCP_EXCLUDE" in message


@pytest.mark.small
def test_direct_construction_refuses_the_conflict_too(absent_dir: Path) -> None:
    with pytest.raises(ConfigurationError, match="INDEX_EXCLUDE"):
        ProjectConfig(source_dir=absent_dir, index_exclude=["a/**"], exclude=("b/**",))


@pytest.mark.small
def test_direct_construction_compares_lists_and_tuples_alike(absent_dir: Path) -> None:
    config = ProjectConfig(
        source_dir=absent_dir, index_exclude=["a/**"], exclude=("a/**",)
    )
    assert config.indexing.exclude_patterns == ("a/**",)


@pytest.mark.small
def test_direct_construction_with_the_old_field_still_works(absent_dir: Path) -> None:
    config = ProjectConfig(source_dir=absent_dir, exclude=["a/**"])
    assert config.indexing.exclude_patterns == ("a/**",)
