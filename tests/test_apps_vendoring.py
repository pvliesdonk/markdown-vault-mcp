"""Tests for the MCP Apps SPA vendoring."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# Both tests run the script as CI does.
pytestmark = pytest.mark.medium


def test_vendor_check_is_clean() -> None:
    """The committed app.html matches app.src.html (offline --check)."""
    repo = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [sys.executable, str(repo / "scripts" / "vendor_spa.py"), "--check"],
        capture_output=True,
        text=True,
        cwd=repo,
    )
    assert result.returncode == 0, result.stderr


def test_vendor_check_detects_drift(tmp_path: Path) -> None:
    """Mutating app.src.html makes --check fail (anti-drift gate works).

    Mirrors the script and the static dir into ``tmp_path`` and drifts the COPY
    rather than editing the committed ``app.src.html`` in place.  An in-place
    edit with a try/finally restore leaves the working tree dirty if the test
    is SIGKILLed mid-run, and two ``pytest-xdist`` workers hitting it
    concurrently would race on the same file.

    ``vendor_spa.py`` finds its tree via ``Path(__file__).parent.parent / "src"``,
    so copying the script alongside a ``src/`` mirror is what redirects it — the
    subprocess boundary puts ``monkeypatch`` out of reach.
    """
    repo = Path(__file__).resolve().parent.parent
    static_src = repo / "src" / "markdown_vault_mcp" / "static"

    script = tmp_path / "scripts" / "vendor_spa.py"
    script.parent.mkdir(parents=True)
    shutil.copy2(repo / "scripts" / "vendor_spa.py", script)

    static_copy = tmp_path / "src" / "markdown_vault_mcp" / "static"
    static_copy.mkdir(parents=True)
    for name in ("app.src.html", "app.html"):
        shutil.copy2(static_src / name, static_copy / name)

    # Sanity: the untouched mirror is clean, so a failure below is the drift we
    # introduced and not a broken copy.
    clean = subprocess.run(
        [sys.executable, str(script), "--check"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert clean.returncode == 0, clean.stderr

    drifted = static_copy / "app.src.html"
    drifted.write_text(
        drifted.read_text(encoding="utf-8") + "\n<!-- drift -->\n", encoding="utf-8"
    )
    result = subprocess.run(
        [sys.executable, str(script), "--check"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert result.returncode == 1

    # The committed source is untouched — the whole point of the tmp mirror.
    assert "<!-- drift -->" not in (static_src / "app.src.html").read_text(
        encoding="utf-8"
    )
