"""What the library imports, and that it runs without the MCP server stack (#2018).

The library north star (``docs/design/library-north-star.md``) rules out any
import from library code to the server or its framework, "not even inside a
function". An import check at run time sees only what a given call reached, so
all but the last test read the source of every module of the library, imports
inside a function and imports for a type checker included. They cannot see a
module named in a string, such as an ``importlib.import_module`` argument. The
last test uses the library with the server stack out of reach.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
import textwrap
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests.fixtures.git import _run_git
from tests.fixtures.source_roots import source_modules

if TYPE_CHECKING:
    from collections.abc import Iterable

PACKAGE = "markdown_vault_core"
REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECT = REPO_ROOT / "packages" / "markdown-vault-core" / "pyproject.toml"

SERVER = "markdown_vault_mcp"
SERVER_STACK = {"fastmcp", "mcp", "starlette", "typer", "uvicorn"}


def _imported(source: str) -> set[str]:
    """Return the top-level packages *source* imports, itself left out."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module)
    return {name.partition(".")[0] for name in names} - {PACKAGE}


def _library_imports() -> list[tuple[str, str]]:
    """Return each module of the library with each package it imports."""
    modules = {
        name: path
        for name, path in source_modules().items()
        if name.startswith(f"{PACKAGE}/")
    }
    assert f"{PACKAGE}/vault.py" in modules
    return [
        (name, imported)
        for name, path in modules.items()
        for imported in sorted(_imported(path.read_text(encoding="utf-8")))
    ]


def _normalized(requirement: str) -> str:
    """Return the distribution a requirement names, normalized as PEP 503 says."""
    name = re.split(r"[^A-Za-z0-9._-]", requirement, maxsplit=1)[0]
    return re.sub(r"[-_.]+", "-", name).lower()


def _declared_distributions() -> set[str]:
    """Return what the library's project declares, the extras included."""
    project = tomllib.loads(PROJECT.read_text(encoding="utf-8"))["project"]
    groups: Iterable[list[str]] = (
        project["dependencies"],
        *project["optional-dependencies"].values(),
    )
    return {_normalized(requirement) for group in groups for requirement in group}


@pytest.mark.small
@pytest.mark.parametrize(
    "source",
    [
        "import fastmcp.server",
        "from fastmcp.server import Context",
        "def f():\n    from fastmcp import Client",
        "if TYPE_CHECKING:\n    from fastmcp import Client",
    ],
)
def test_an_import_is_found(source: str) -> None:
    assert _imported(source) == {"fastmcp"}


@pytest.mark.medium  # parses every module of the library
def test_no_library_module_imports_the_server_or_its_stack() -> None:
    """The server's configuration included: reading it is its own work (#3198)."""
    offending = [
        f"{module} -> {imported}"
        for module, imported in _library_imports()
        if imported in SERVER_STACK | {SERVER}
    ]
    assert not offending, "\n".join(offending)


@pytest.mark.medium  # parses every module of the library
def test_every_package_the_library_imports_is_declared() -> None:
    """A package that only arrives through another one can leave with it."""
    installed = packages_distributions()
    declared = _declared_distributions()
    undeclared = [
        f"{module} -> {imported}"
        for module, imported in _library_imports()
        if imported not in sys.stdlib_module_names
        and declared.isdisjoint(map(_normalized, installed.get(imported, [])))
    ]
    assert not undeclared, "\n".join(undeclared)


#: One vault's life, run by an interpreter in which importing any module of the
#: server stack fails as it does where the stack is not installed.
_LIFECYCLE = """
    import sys
    from pathlib import Path

    sys.modules.update(dict.fromkeys(sys.argv[2:]))

    from markdown_vault_core.git import GitWriteSettings, GitWriteStrategy
    from markdown_vault_core.vault import Vault, VaultSettings
    from tests.fixtures.embedding_provider import MockEmbeddingProvider

    root = Path(sys.argv[1])
    strategy = GitWriteStrategy(
        GitWriteSettings(enable_pull=False, enable_push=False), repo_path=root
    )
    vault = Vault(
        source_dir=root,
        settings=VaultSettings(
            read_only=False, embeddings_path=root.parent / "vectors"
        ),
        embedding_provider=MockEmbeddingProvider(),
        git_strategy=strategy,
        on_write=strategy,
    )
    vault.index.build_index()
    vault.index.build_embeddings()
    vault.writer.write("new.md", "# New\\n\\nA walrus, see [old](old.md).\\n")
    assert vault.index.wait_for_drain(timeout=30)
    for mode in ("keyword", "hybrid"):
        found = [hit.path for hit in vault.reader.search("walrus", mode=mode)]
        assert "new.md" in found, (mode, found)
    assert "walrus" in vault.reader.read("new.md").content
    links = vault.graph.get_backlinks("old.md")
    assert [link.source_path for link in links] == ["new.md"], links
    vault.close()
    strategy.close()
"""


@pytest.mark.medium
@pytest.mark.usefixtures("isolated_git")
def test_a_vault_lives_without_the_server_stack(tmp_path: Path) -> None:
    """Index, search, write, read, follow links, commit and close."""
    root = tmp_path / "vault"
    root.mkdir()
    (root / "old.md").write_text("# Old\n", encoding="utf-8")
    _run_git(root, "init", "-q")
    run = subprocess.run(
        [
            sys.executable,
            "-c",
            textwrap.dedent(_LIFECYCLE),
            str(root),
            *sorted(SERVER_STACK),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    assert run.returncode == 0, run.stderr
    assert _run_git(root, "log", "--format=", "--name-only").split() == ["new.md"]
