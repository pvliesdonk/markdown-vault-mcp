"""Every public name of the library says what it is for."""

import importlib
import inspect

import pytest

pytestmark = pytest.mark.small

# The public API submodules (the package root is a bare skeleton since #903;
# consumers import from these directly). Every public class/function they
# export must carry a docstring.
_PUBLIC_API_MODULES = (
    "markdown_vault_mcp.config",
    "markdown_vault_core.exceptions",
    "markdown_vault_core.git",
    "markdown_vault_core.types",
    "markdown_vault_core.vault",
)


def _public_members(obj):
    """Return (name, member) pairs for public non-dunder members defined directly on obj."""
    return [
        (name, member)
        for name, member in vars(obj).items()
        if not name.startswith("_") and not inspect.ismodule(member)
    ]


def _is_method_or_property(member: object) -> bool:
    """Whether a member of a class can carry a docstring of its own."""
    return callable(member) or isinstance(member, property)


def test_all_exported_symbols_have_docstrings():
    """Every public class/function in the public-API submodules has a docstring."""
    missing = []
    for module_name in _PUBLIC_API_MODULES:
        module = importlib.import_module(module_name)
        for name, obj in _public_members(module):
            # Only check classes and functions; bare type aliases (Callable[...]
            # etc.) cannot carry docstrings.
            if not (inspect.isclass(obj) or inspect.isfunction(obj)):
                continue
            # Own this symbol if it is defined in this module OR a subpackage of
            # it (``markdown_vault_core.git`` is a package that re-exports
            # GitWriteStrategy / GitWriteSettings from ``git.strategy``), so a
            # bare ``__module__ == module_name`` filter would drop them. Symbols
            # merely imported from an unrelated module are checked where defined.
            owner = getattr(obj, "__module__", "") or ""
            if owner != module_name and not owner.startswith(module_name + "."):
                continue
            if obj.__doc__ is None:
                missing.append(f"{module_name}.{name}")
    assert not missing, f"Missing docstrings: {missing}"


def test_vault_public_methods_have_docstrings():
    """Every public Vault method and property must have a docstring."""
    from markdown_vault_core.vault import Vault

    missing = [
        name
        for name, member in _public_members(Vault)
        if _is_method_or_property(member) and member.__doc__ is None
    ]
    assert not missing, f"Vault methods missing docstrings: {missing}"


def test_gitwritestrategy_public_methods_have_docstrings():
    """Every public GitWriteStrategy method and property must have a docstring."""
    from markdown_vault_core.git import GitWriteStrategy

    missing = [
        name
        for name, member in _public_members(GitWriteStrategy)
        if _is_method_or_property(member) and member.__doc__ is None
    ]
    assert not missing, f"GitWriteStrategy methods missing docstrings: {missing}"
