"""The server asks a vault only through its public operations (#3199).

The library north star (``docs/design/library-north-star.md``) makes the server
an ordinary caller of the library. This test reads the source and reports each
private attribute read from a vault, or from anything a vault hands out. It
knows a vault by its name: ``vault``, a name that ends in ``_vault``, and a call
of a function named so. A vault under another name escapes it.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "src" / "markdown_vault_mcp"

#: Library code that works inside the vault. The import of embeddings gets its
#: supported form in #3200.
INSIDE = {"vault.py", "managers/embedding_import.py"}

_VAULT = re.compile(r"(?:\w*_)?vault(?:_singleton)?")


def _comes_from_a_vault(node: ast.AST) -> bool:
    """Whether *node* is a vault, or an attribute, call or item of one."""
    while True:
        name = getattr(node, "attr", getattr(node, "id", ""))
        if _VAULT.fullmatch(name):
            return True
        if isinstance(node, ast.Attribute | ast.Subscript | ast.Await):
            node = node.value
        elif isinstance(node, ast.Call):
            node = node.func
        else:
            return False


def _private_reads(source: str) -> list[str]:
    """Return each private attribute *source* reads from a vault."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute):
            owner, name = node.value, node.attr
        elif (
            isinstance(node, ast.Call)
            and ast.unparse(node.func) in {"getattr", "hasattr", "setattr"}
            and isinstance(node.args[1], ast.Constant)
        ):
            owner, name = node.args[0], str(node.args[1].value)
        else:
            continue
        private = name.startswith("_") and not name.endswith("__")
        if private and _comes_from_a_vault(owner):
            found.append(f"{node.lineno}: {ast.unparse(node)}")
    return found


@pytest.mark.medium  # parses every module of the package
def test_no_server_module_reads_a_private_attribute_of_the_vault() -> None:
    reads = [
        f"{name}:{read}"
        for path in sorted(ROOT.rglob("*.py"))
        if (name := path.relative_to(ROOT).as_posix()) not in INSIDE
        for read in _private_reads(path.read_text(encoding="utf-8"))
    ]
    assert not reads, "\n".join(reads)


@pytest.mark.small
@pytest.mark.parametrize(
    "source",
    [
        "vault._git_strategy",
        "vault._validate_path(path)",
        "self._vault._doc_mgr",
        "get_vault()._doc_mgr",
        "get_vault_singleton()._doc_mgr",
        "service.vault._doc_mgr.refuse_folder_in_submodule(path)",
        "vault.writer._doc_mgr",
        "getattr(vault, '_git_strategy', None)",
    ],
)
def test_a_private_read_is_found(source: str) -> None:
    assert _private_reads(source)


@pytest.mark.small
@pytest.mark.parametrize(
    "source", ["vault.writer.write(path)", "self._vault", "vault.__class__", "a._b"]
)
def test_other_code_is_left_alone(source: str) -> None:
    assert not _private_reads(source)
