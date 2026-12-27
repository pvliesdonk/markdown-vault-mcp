"""A path for tests that carry one but never open it."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def absent_dir() -> Path:
    """Return an absolute path that no test creates.

    A settings object or a constructor often needs a path the test never
    reads. ``tmp_path`` creates a folder on disk for it, which a small test
    may not do; this fixture touches nothing.
    """
    return Path("/nonexistent/markdown-vault-mcp-tests")
