"""Tests for rendering a Homebrew formula from a release sdist."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts/render_homebrew_formula.py"


def _render(
    script: Path, version: str, sdist: Path, output: Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), version, str(sdist), str(output)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_render_stable_formula(tmp_path: Path) -> None:
    """The URL and digest identify exactly the supplied release artifact."""
    sdist = tmp_path / "markdown_vault_mcp-7.1.0.tar.gz"
    sdist.write_bytes(b"fixture sdist")
    output = tmp_path / "Formula/markdown-vault-mcp.rb"
    result = _render(SCRIPT, "7.1.0", sdist, output)
    assert result.returncode == 0, result.stderr
    formula = output.read_text(encoding="utf-8")
    assert (
        'url "https://files.pythonhosted.org/packages/source/m/markdown-vault-mcp/markdown_vault_mcp-7.1.0.tar.gz"'
        in formula
    )
    assert f'sha256 "{hashlib.sha256(sdist.read_bytes()).hexdigest()}"' in formula
    assert "${" not in formula
    assert 'depends_on "python@3.14"' in formula
    assert '"#{buildpath}[all]"' in formula
    assert '"hybrid search"' in formula


@pytest.mark.parametrize(
    ("version", "filename", "create", "error"),
    [
        ("7.1.0-rc.1", "markdown_vault_mcp-7.1.0-rc.1.tar.gz", True, "stable X.Y.Z"),
        ("7.1.0", "wrong.tar.gz", True, "sdist must be named"),
        ("7.1.0", "markdown_vault_mcp-7.1.0.tar.gz", False, "sdist not found"),
    ],
)
def test_reject_invalid_release(
    tmp_path: Path, version: str, filename: str, create: bool, error: str
) -> None:
    """Invalid inputs fail before producing a formula."""
    sdist = tmp_path / filename
    if create:
        sdist.write_bytes(b"fixture")
    output = tmp_path / "formula.rb"
    result = _render(SCRIPT, version, sdist, output)
    assert result.returncode != 0
    assert error in result.stderr
    assert not output.exists()


def test_reject_unresolved_template_placeholder(tmp_path: Path) -> None:
    """A template needing another value cannot be published partially rendered."""
    script = tmp_path / "scripts/render_homebrew_formula.py"
    script.parent.mkdir()
    shutil.copy2(SCRIPT, script)
    template = tmp_path / "packaging/homebrew/markdown-vault-mcp.rb.in"
    template.parent.mkdir(parents=True)
    template.write_text("${URL} ${SHA256} ${MISSING}", encoding="utf-8")
    sdist = tmp_path / "markdown_vault_mcp-7.1.0.tar.gz"
    sdist.write_bytes(b"fixture")
    output = tmp_path / "formula.rb"
    result = _render(script, "7.1.0", sdist, output)
    assert result.returncode != 0
    assert "invalid formula template" in result.stderr
    assert not output.exists()
