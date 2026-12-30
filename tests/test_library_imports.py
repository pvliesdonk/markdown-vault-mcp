"""The library never reaches the MCP server stack through an import (#2018).

The library north star (``docs/design/library-north-star.md``) rules out any
import from library code to the server or its framework, "not even inside a
function". An import check at run time sees only what a given call reached, so
this one reads the source: it follows every first-party import from the
modules a library caller starts from, function-local ones and parent packages
included. It leaves out what only a type checker reads, and it cannot see a
module named in a string, such as an ``importlib.import_module`` argument.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE = "markdown_vault_mcp"
ROOT = Path(__file__).resolve().parents[1] / "src" / PACKAGE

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

SERVER_STACK = {"fastmcp", "mcp", "starlette", "typer", "uvicorn"}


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


def _imported(module: str, path: Path) -> set[str]:
    """Return the absolute names *module* imports when it runs."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped = _type_checking_only(tree)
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


@pytest.mark.medium  # parses every module of the library
def test_no_library_module_reaches_the_server_stack() -> None:
    """Report each offending import with the chain that leads to it."""
    chains = {PACKAGE: PACKAGE} | {f"{PACKAGE}.{name}": name for name in ENTRY_POINTS}
    pending = list(chains)
    offending: list[str] = []
    while pending:
        module = pending.pop()
        path = _source(module)
        assert path is not None, f"{module} is not a module"
        for imported in sorted(_imported(module, path)):
            if imported.partition(".")[0] in SERVER_STACK:
                offending.append(f"{chains[module]} -> {imported}")
            elif imported.partition(".")[0] == PACKAGE:
                for name in _with_parents(imported):
                    if name not in chains and _source(name):
                        chains[name] = f"{chains[module]} -> {name.partition('.')[2]}"
                        pending.append(name)
    assert not offending, "\n".join(offending)
