"""The server's own files: a refused stat is a fault, not absence (#1625).

Part 2 of #1625: the vector sidecars, the OKF audit, the conventions listing,
user prompts and the configured vault directory.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root ignores permission bits",
)


@pytest.fixture
def shut(tmp_path: Path) -> Iterator[Path]:
    """A directory that exists but cannot be searched, restored afterwards."""
    d = tmp_path / "shut"
    d.mkdir()
    (d / "inner").mkdir()
    (d / "inner" / "a.md").write_text("# A\n", encoding="utf-8")
    d.chmod(0)
    yield d
    d.chmod(0o755)


@pytest.mark.medium
def test_vector_slot_refuses_instead_of_cold_building(shut: Path) -> None:
    """A cold build here would later overwrite the real store (#819)."""
    from markdown_vault_core.exceptions import StoreUnavailableError
    from markdown_vault_core.managers._vector_slot import VectorStoreSlot
    from markdown_vault_core.stores.numpy_sidecar import NumpySidecarBackend
    from tests.fixtures.embedding_provider import MockEmbeddingProvider

    rebuild = MagicMock()
    slot = VectorStoreSlot(
        backend=NumpySidecarBackend(),
        location=shut / "embeddings",
        provider=MockEmbeddingProvider(),
        text_format="v1",
    )
    with pytest.raises(StoreUnavailableError):
        slot.get(rebuild=rebuild)
    rebuild.assert_not_called()
    assert slot.current() is None


@pytest.mark.medium
def test_okf_audit_of_an_unstatable_vault_is_a_fault(shut: Path) -> None:
    from markdown_vault_core.okf import audit_bundle

    with pytest.raises(PermissionError):
        audit_bundle(shut / "inner")


@pytest.mark.medium
def test_conventions_listing_of_an_unreadable_vault_is_a_fault(shut: Path) -> None:
    from markdown_vault_core.conventions import ConventionsResolver

    with pytest.raises(PermissionError):
        ConventionsResolver(shut / "inner", filename="_conventions.md").list_folders()


@pytest.mark.medium
def test_prompts_folder_warning_names_the_real_reason(
    shut: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from markdown_vault_mcp.prompts import _load_user_prompt_defs

    with caplog.at_level(logging.WARNING):
        assert _load_user_prompt_defs(str(shut / "inner")) == {}
    assert any("reason=unreadable" in r.getMessage() for r in caplog.records)


@pytest.mark.medium
def test_source_dir_problem_tells_unreadable_from_missing(
    shut: Path, tmp_path: Path
) -> None:
    from markdown_vault_mcp.config_sections._assembly import source_dir_problem

    def config(path: Path) -> MagicMock:
        cfg = MagicMock()
        cfg.git.repo_url = None
        cfg.source_dir = path
        return cfg

    assert source_dir_problem(config(shut / "inner"))[0] == "unreadable"  # type: ignore[index]
    assert source_dir_problem(config(tmp_path / "nope"))[0] == "missing"  # type: ignore[index]
    assert source_dir_problem(config(tmp_path)) is None


@pytest.mark.medium
def test_unfinished_operation_check_that_cannot_stat_is_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cannot tell is never "no rebase": nothing is recorded or integrated."""
    import subprocess

    from markdown_vault_core.git import _cli_engine
    from markdown_vault_core.git._engine import EngineRefusal

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)

    def refused(_path: Path) -> bool:
        raise PermissionError("refused")

    monkeypatch.setattr(_cli_engine, "path_exists", refused)
    with pytest.raises(EngineRefusal, match=r"not recorded: cannot tell .* refused"):
        _cli_engine._recording_base(str(tmp_path))
    with pytest.raises(EngineRefusal, match=r"not integrated: cannot tell .* refused"):
        _cli_engine.GitCliEngine(tmp_path).integrate("HEAD", "HEAD")


@pytest.mark.medium
def test_cli_names_an_unreadable_source_dir(
    shut: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from markdown_vault_mcp.cli import app

    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(shut / "inner"))
    result = CliRunner().invoke(app, ["admin", "index"])
    assert result.exit_code == 1
    assert "cannot be accessed" in result.output
