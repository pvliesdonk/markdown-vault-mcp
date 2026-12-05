"""Smoke tests for the rendered Homebrew formula."""

from __future__ import annotations

import re
from pathlib import Path
from string import Template

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_homebrew_formula_template() -> None:
    """The rendered formula carries its release values and matching Python version."""
    template = (REPO_ROOT / "packaging/homebrew/markdown-vault-mcp.rb.in").read_text(
        encoding="utf-8"
    )
    assert set(re.findall(r"\$\{([^}]+)\}", template)) == {"URL", "SHA256"}

    url = "https://example.com/sentinel.tar.gz"
    sha256 = "a" * 64
    rendered = Template(template).safe_substitute(URL=url, SHA256=sha256)

    assert (
        f'  url "{url}"' in rendered.splitlines()
        and f'  sha256 "{sha256}"' in rendered.splitlines()
        and "${" not in rendered
    )

    dependency = re.search(r'^\s*depends_on "python@(\d+\.\d+)"$', rendered, re.M)
    interpreter = re.search(
        r'^\s*system "python(\d+\.\d+)", "-m", "venv", libexec$',
        rendered,
        re.M,
    )
    assert dependency is not None
    assert interpreter is not None
    assert dependency.group(1) == interpreter.group(1)
