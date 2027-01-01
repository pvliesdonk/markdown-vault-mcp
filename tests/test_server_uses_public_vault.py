"""The server uses the library as any other caller does (#3199, #2020).

The library north star (``docs/design/library-north-star.md``) gives the server
the supported names and nothing else. These tests read the server's source.

One reports each private attribute read from a vault, or from anything a vault
hands out. It knows a vault by its name: ``vault``, a name that ends in
``_vault``, and a call of a function named so. A vault under another name
escapes it.

The other reports each import from the library that is not a supported name
taken from the package itself, and each use of a member the library does not
support. ``NOT_YET_SUPPORTED`` lists what the server still uses; nothing may be
added to it.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import markdown_vault_core
from tests.fixtures.library_surface import UNSUPPORTED_MEMBERS

ROOT = Path(__file__).resolve().parents[1] / "src" / "markdown_vault_mcp"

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
        f"{path.relative_to(ROOT).as_posix()}:{read}"
        for path in sorted(ROOT.rglob("*.py"))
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


_LIBRARY = markdown_vault_core.__name__

#: What the server still uses without support, until #2020 is finished. Each
#: entry leaves when the server stops using it or the library supports it.
NOT_YET_SUPPORTED = frozenset(
    [
        "GitWriteSettings.engines",
        "Vault.conventions",
        "Vault.okf",
        "Vault.path_policy",
        "markdown_vault_core._identity.Principal",
        "markdown_vault_core._okf_write.OkfWriteIntent",
        "markdown_vault_core._okf_write.okf_write_intent",
        "markdown_vault_core._okf_write.package_version",
        "markdown_vault_core._okf_write.resolve_human_subject",
        "markdown_vault_core._okf_write.resolve_verify_subject",
        "markdown_vault_core._path_policy.closed_patterns",
        "markdown_vault_core._scheduler.Debouncer",
        "markdown_vault_core.embed_text.check_embed_input",
        "markdown_vault_core.git._engines.engine_builder",
        "markdown_vault_core.git.interfaces.VersionedStore",
        "markdown_vault_core.git.types.PULL_OUTCOME_NO_HISTORY",
        "markdown_vault_core.git.types.PULL_OUTCOME_PULL_DISABLED",
        "markdown_vault_core.okf.OkfState",
        "markdown_vault_core.okf.derive_annotation",
        "markdown_vault_core.okf.is_bundle_member_path",
        "markdown_vault_core.okf_bundle.build_okf_bundle",
        "markdown_vault_core.providers.EmbeddingProvider",
        "markdown_vault_core.scanner.leading_block",
        "markdown_vault_core.scanner.parse_frontmatter",
        "markdown_vault_core.scanner.strip_frontmatter_block",
        "markdown_vault_core.summarizer.Summarizer",
        "markdown_vault_core.types.DEFAULT_SEARCH_MODES",
        "markdown_vault_core.types.FTS_COLUMNS",
        "markdown_vault_core.utils.artifact_suffix",
        "markdown_vault_core.utils.effective_attachment_extensions",
        "markdown_vault_core.utils.fs.ClosedPattern",
        "markdown_vault_core.utils.fs._dir_prune_rules",
        "markdown_vault_core.utils.fs._should_prune_dir",
        "markdown_vault_core.utils.fs.closed_by",
        "markdown_vault_core.utils.fs.is_directory",
        "markdown_vault_core.utils.fs.is_regular_file",
        "markdown_vault_core.utils.fs.path_exists",
        "markdown_vault_core.utils.is_allowed_artifact_suffix",
        "markdown_vault_core.utils.is_note",
        "markdown_vault_core.utils.reject_nul",
        "markdown_vault_core.utils.resolve_inside",
        "markdown_vault_core.utils.text.decode_utf8",
        "markdown_vault_core.utils.text.read_text_utf8",
        "markdown_vault_core.utils.validate_path",
        "markdown_vault_core.vault_settings.DEFAULT_CONVENTIONS_FILE",
        "markdown_vault_core.vault_settings.store_default_search",
    ]
)


def _unsupported_uses(source: str) -> set[str]:
    """Return what *source* uses of the library beyond its supported names."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and _in_library(node.module or ""):
            found |= {
                f"{node.module}.{alias.name}"
                for alias in node.names
                if node.module != _LIBRARY
                or alias.name not in markdown_vault_core.__all__
            }
        elif isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names if _in_library(alias.name)}
        elif isinstance(node, ast.Constant) and _names_a_module(node.value):
            found.add(str(node.value))
        elif isinstance(node, ast.Attribute) and _comes_from_a_vault(node.value):
            found |= {f"Vault.{node.attr}"} & UNSUPPORTED_MEMBERS.keys()
        elif isinstance(node, ast.Call):
            called = ast.unparse(node.func).rpartition(".")[2]
            found |= {f"{called}.{given.arg}" for given in node.keywords} & (
                UNSUPPORTED_MEMBERS.keys()
            )
    return found


def _in_library(module: str) -> bool:
    return module.partition(".")[0] == _LIBRARY


def _names_a_module(value: object) -> bool:
    """Whether *value* is the dotted path of a module, as a late import takes it."""
    return isinstance(value, str) and bool(re.fullmatch(rf"{_LIBRARY}(\.\w+)*", value))


@pytest.mark.medium  # parses every module of the package
def test_the_server_uses_only_supported_names_of_the_library() -> None:
    used = {
        name: path.relative_to(ROOT).as_posix()
        for path in sorted(ROOT.rglob("*.py"))
        for name in _unsupported_uses(path.read_text(encoding="utf-8"))
    }
    added = {name: path for name, path in used.items() if name not in NOT_YET_SUPPORTED}
    assert not added, "import a supported name from markdown_vault_core instead"
    assert not NOT_YET_SUPPORTED - used.keys(), "no longer used: remove the entry"


@pytest.mark.small
@pytest.mark.parametrize(
    ("source", "used"),
    [
        (
            "from markdown_vault_core.vault import Vault",
            "markdown_vault_core.vault.Vault",
        ),
        ("from markdown_vault_core import okf", "markdown_vault_core.okf"),
        ("from markdown_vault_core import *", "markdown_vault_core.*"),
        ("import markdown_vault_core.okf as okf", "markdown_vault_core.okf"),
        ("import_module('markdown_vault_core.okf')", "markdown_vault_core.okf"),
        ("vault.okf.state()", "Vault.okf"),
        ("GitWriteSettings(engines=e)", "GitWriteSettings.engines"),
    ],
)
def test_an_unsupported_use_is_found(source: str, used: str) -> None:
    assert _unsupported_uses(source) == {used}


@pytest.mark.small
@pytest.mark.parametrize(
    "source",
    [
        "from markdown_vault_core import Vault, VaultSettings",
        "from markdown_vault_mcp.config import ProjectConfig",
        "from .okf import state",
        "vault.reader.read(path)",
        "GitWriteSettings(token=t)",
    ],
)
def test_a_supported_use_is_left_alone(source: str) -> None:
    assert not _unsupported_uses(source)
