"""Every library name the documentation gives can be imported (#2019)."""

from __future__ import annotations

import pkgutil
import re

import pytest

from tests.fixtures.source_roots import REPO_ROOT

PAGES = [
    REPO_ROOT / "README.md",
    REPO_ROOT / "packages" / "markdown-vault-core" / "README.md",
    *sorted((REPO_ROOT / "docs" / "reference" / "api").glob("*.md")),
    *sorted((REPO_ROOT / "docs" / "get-started").glob("*.md")),
    *sorted((REPO_ROOT / "docs" / "upgrade").glob("*.md")),
    *sorted((REPO_ROOT / "docs" / "use").glob("*.md")),
]
_NAME = re.compile(r"\bmarkdown_vault_core(?:\.[A-Za-z_]\w*)+")
_IMPORT = re.compile(r"from (markdown_vault_core[\w.]*) import (?:\(([^)]*)\)|(.+))")


def _names(text: str) -> set[str]:
    """Return each dotted library name in *text*, imported ones included."""
    names = set(_NAME.findall(text))
    for module, several, one in _IMPORT.findall(text):
        names |= {
            f"{module}.{name}" for name in re.findall(r"[A-Za-z_]\w*", several or one)
        }
    return names


@pytest.mark.small
def test_the_names_of_an_import_are_found() -> None:
    text = "from markdown_vault_core.a import (\n    B,\n    C,\n)\n`markdown_vault_core.d.E.f`"
    assert _names(text) == {
        "markdown_vault_core.a",
        "markdown_vault_core.a.B",
        "markdown_vault_core.a.C",
        "markdown_vault_core.d.E.f",
    }


@pytest.mark.medium  # reads the pages and imports the library
def test_every_documented_library_name_exists() -> None:
    missing = []
    for page in PAGES:
        for name in sorted(_names(page.read_text(encoding="utf-8"))):
            try:
                pkgutil.resolve_name(name)
            except (ImportError, AttributeError):
                missing.append(f"{page.relative_to(REPO_ROOT)}: {name}")
    assert not missing, "\n".join(missing)
