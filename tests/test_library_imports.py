"""What the library imports, and that it runs without the MCP server stack (#2018).

The library north star (``docs/design/library-north-star.md``) rules out any
import from library code to the server or its framework, "not even inside a
function". An import check at run time sees only what a given call reached, so
all but the last test read the source: they follow every first-party import from the
modules a library caller starts from, function-local ones and parent packages
included. Only the check on the server's configuration also reads what a type
checker reads, because an annotation is part of a signature. They cannot see a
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

if TYPE_CHECKING:
    from collections.abc import Iterable

PACKAGE = "markdown_vault_mcp"
REPO_ROOT = Path(__file__).resolve().parents[1]
ROOT = REPO_ROOT / "src" / PACKAGE

#: The modules a library caller imports from, per ``docs/reference/api/``,
#: without the server's configuration.
ENTRY_POINTS = (
    "exceptions",
    "facets",
    "git",
    "interfaces",
    "providers",
    "query_types",
    "stores",
    "types",
    "vault",
    "write_callback",
)

#: Library modules that only the server reaches today.
SERVER_REACHED = ("managers.embedding_import", "okf_bundle")

SERVER_STACK = {"fastmcp", "mcp", "starlette", "typer", "uvicorn"}

#: The modules that read the server's configuration from the environment.
SERVER_CONFIGURATION = {f"{PACKAGE}.config", f"{PACKAGE}.config_sections"}


def _source(module: str) -> Path | None:
    """Return the file that defines *module*, or ``None`` when it is no module."""
    base = ROOT.joinpath(*module.split(".")[1:])
    candidates = (base / "__init__.py", base.with_suffix(".py"))
    return next((path for path in candidates if path.is_file()), None)


def _type_checking_only(tree: ast.AST) -> set[ast.AST]:
    """Return every node under an ``if TYPE_CHECKING:`` body."""
    return {
        node
        for branch in ast.walk(tree)
        if isinstance(branch, ast.If) and ast.unparse(branch.test) == "TYPE_CHECKING"
        for statement in branch.body
        for node in ast.walk(statement)
    }


def _imported(module: str, path: Path, *, annotations: bool = False) -> set[str]:
    """Return the absolute names *module* imports when it runs.

    With *annotations*, the names it imports for a type checker as well.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped = set() if annotations else _type_checking_only(tree)
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    names: set[str] = set()
    for node in ast.walk(tree):
        if node in skipped:
            continue
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parents = package.split(".")
                kept = parents[: len(parents) - node.level + 1]
                base = ".".join([*kept, base] if base else kept)
            names.add(base)
            names.update(f"{base}.{alias.name}" for alias in node.names)
    return names


def _with_parents(name: str) -> list[str]:
    """Return *name* after its parent packages, which Python imports first."""
    parts = name.split(".")
    return [".".join(parts[:end]) for end in range(1, len(parts) + 1)]


def _library_imports() -> tuple[dict[str, str], dict[str, str]]:
    """Return what the library imports, from the package and from outside it.

    Returns:
        The package's own modules, then the names imported from elsewhere,
        each with the chain of modules that leads to it.
    """
    starts = (*ENTRY_POINTS, *SERVER_REACHED)
    chains = {PACKAGE: PACKAGE} | {f"{PACKAGE}.{name}": name for name in starts}
    pending = list(chains)
    external: dict[str, str] = {}
    while pending:
        module = pending.pop()
        path = _source(module)
        assert path is not None, f"{module} is not a module"
        for imported in sorted(_imported(module, path)):
            if imported.partition(".")[0] != PACKAGE:
                external.setdefault(imported, f"{chains[module]} -> {imported}")
                continue
            for name in _with_parents(imported):
                if name not in chains and _source(name):
                    chains[name] = f"{chains[module]} -> {name.partition('.')[2]}"
                    pending.append(name)
    return chains, external


def _normalized(requirement: str) -> str:
    """Return the distribution a requirement names, normalized as PEP 503 says."""
    name = re.split(r"[^A-Za-z0-9._-]", requirement, maxsplit=1)[0]
    return re.sub(r"[-_.]+", "-", name).lower()


def _declared_distributions() -> set[str]:
    """Return what ``pyproject.toml`` declares, the optional extras included."""
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    project = tomllib.loads(text)["project"]
    groups: Iterable[list[str]] = (
        project["dependencies"],
        *project["optional-dependencies"].values(),
    )
    return {_normalized(requirement) for group in groups for requirement in group}


@pytest.mark.medium  # parses every module of the library
def test_no_library_module_reaches_the_server_stack() -> None:
    """Report each offending import with the chain that leads to it."""
    _, external = _library_imports()
    offending = [
        chain
        for name, chain in external.items()
        if name.partition(".")[0] in SERVER_STACK
    ]
    assert not offending, "\n".join(offending)


@pytest.mark.medium  # parses every module of the library
def test_no_library_module_reaches_the_servers_configuration() -> None:
    """Reading the environment is the server's work (#3198).

    A signature that asks for the server's configuration counts too, so this
    one also reads the imports made for a type checker.
    """
    modules, _ = _library_imports()
    offending = [
        f"{chain} -> {imported}"
        for module, chain in modules.items()
        if (path := _source(module)) is not None
        for imported in sorted(_imported(module, path, annotations=True))
        if not SERVER_CONFIGURATION.isdisjoint(_with_parents(imported))
    ]
    assert not offending, "\n".join(offending)


@pytest.mark.medium  # parses every module of the library
def test_every_package_the_library_imports_is_declared() -> None:
    """A package that only arrives through another one can leave with it."""
    installed = packages_distributions()
    declared = _declared_distributions()
    _, external = _library_imports()
    undeclared = [
        chain
        for name, chain in external.items()
        if (top := name.partition(".")[0]) not in sys.stdlib_module_names
        and declared.isdisjoint(map(_normalized, installed.get(top, [])))
    ]
    assert not undeclared, "\n".join(undeclared)


#: One vault's life, run by an interpreter in which importing any module of the
#: server stack fails as it does where the stack is not installed.
_LIFECYCLE = """
    import sys
    from pathlib import Path

    sys.modules.update(dict.fromkeys(sys.argv[2:]))

    from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy
    from markdown_vault_mcp.vault import Vault, VaultSettings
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
