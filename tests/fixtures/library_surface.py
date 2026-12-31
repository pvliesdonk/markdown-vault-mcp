"""Describe the library's supported surface, one line per name and member (#1436)."""

from __future__ import annotations

import dataclasses
import inspect
import re
from typing import Any, Literal, get_args, get_origin, is_typeddict

import markdown_vault_core

#: Members of a supported class that are not supported themselves. They hand
#: out, or take, an object of the library's own. The issue decides on each.
UNSUPPORTED_MEMBERS = {
    "GitWriteSettings.clock": "a seam for tests",
    "GitWriteSettings.engines": "choosing an engine of one's own: #2011",
    "Vault.conventions": "#2020",
    "Vault.end_commit_scope": "#3200",
    "Vault.okf": "#2020",
    "Vault.path_policy": "#2020",
    "WriterFacet.okf_apply_log_repair": "#3200",
    "WriterFacet.okf_preview_log_repair": "#3200",
}

#: Supported classes of which only some members are supported: the rest is the
#: protocol between a vault and its store.
ONLY_MEMBERS = {"GitWriteStrategy": frozenset({"__init__", "close", "flush"})}

#: Classes a caller gets from a vault and never constructs.
_FROM_A_VAULT = frozenset(
    {"GraphFacet", "IndexFacet", "ReaderFacet", "SummarizeFacet", "WriterFacet"}
)
_LONGEST_DEFAULT = 60
_PACKAGE = markdown_vault_core.__name__


def surface_lines() -> list[str]:
    """Return the supported surface, sorted by name, a class before its members."""
    lines: list[str] = []
    for name in sorted(markdown_vault_core.__all__):
        value = getattr(markdown_vault_core, name)
        if inspect.isclass(value) and value.__module__.startswith(_PACKAGE):
            lines += _class_lines(name, value)
        elif inspect.isfunction(value):
            lines.append(f"{name}{_signature(value)}")
        elif get_origin(value) is Literal:
            lines.append(f"{name} = {' | '.join(map(repr, get_args(value)))}")
        else:
            shown = value.__name__ if inspect.isclass(value) else repr(value)
            # Python versions differ in the module they name for `Path`.
            shown = re.sub(r"(?:\w+\.)+", "", shown)
            lines.append(f"{name} = {shown}")
    return lines


def _class_lines(name: str, cls: type) -> list[str]:
    """Return *cls* with its bases, then each supported member."""
    bases = ", ".join(
        base.__name__ for base in cls.__bases__ if base not in (object, Exception)
    )
    members = dict(sorted({**_fields(cls), **_attributes(name, cls)}.items()))
    only = ONLY_MEMBERS.get(name)
    return [
        f"{name}({bases})" if bases else name,
        *(
            f"{name}.{member}{shape}"
            for member, shape in members.items()
            if f"{name}.{member}" not in UNSUPPORTED_MEMBERS
            and (only is None or member in only)
        ),
    ]


def _fields(cls: type) -> dict[str, str]:
    """Return each public field of *cls*, or key of a typed dictionary, with its type."""
    if is_typeddict(cls):
        return {
            key: f": {getattr(annotation, '__forward_arg__', annotation)}"
            for key, annotation in cls.__annotations__.items()
        }
    if not dataclasses.is_dataclass(cls):
        return {}
    return {
        field.name: f": {field.type}{_default(field)}"
        for field in dataclasses.fields(cls)
        if not field.name.startswith("_")
    }


def _default(field: dataclasses.Field[Any]) -> str:
    if field.default is not dataclasses.MISSING:
        shown = repr(field.default)
        # A default that is prose may be reworded.
        return f" = {shown}" if len(shown) <= _LONGEST_DEFAULT else " = <text>"
    if field.default_factory is not dataclasses.MISSING:
        return " = <factory>"
    return ""


def _attributes(name: str, cls: type) -> dict[str, str]:
    """Return each public method and property the library defines on *cls*."""
    found: dict[str, str] = {}
    for owner in reversed(cls.__mro__):
        if not owner.__module__.startswith(_PACKAGE):
            continue
        for member, value in vars(owner).items():
            if member == "__init__":
                if _is_constructed(name, cls):
                    found[member] = _signature(value)
            elif member.startswith("_"):
                continue
            elif isinstance(value, property):
                assert value.fget is not None
                found[member] = f": {_returns(value.fget)}"
            elif isinstance(value, staticmethod | classmethod):
                found[member] = _signature(value.__func__)
            elif inspect.isfunction(value):
                found[member] = _signature(value)
    return found


def _is_constructed(name: str, cls: type) -> bool:
    """Whether a caller constructs *cls* by a constructor worth recording."""
    return not (
        name in _FROM_A_VAULT
        or dataclasses.is_dataclass(cls)
        or issubclass(cls, BaseException)
    )


def _returns(function: Any) -> str:
    return str(inspect.signature(function).return_annotation)


def _signature(function: Any) -> str:
    """Return *function*'s parameters, defaults and return type as written."""
    parts: list[str] = []
    keyword_only = False
    for parameter in inspect.signature(function).parameters.values():
        if parameter.name in ("self", "cls"):
            continue
        if parameter.kind is parameter.KEYWORD_ONLY and not keyword_only:
            keyword_only = True
            parts.append("*")
        part = f"{parameter.name}: {parameter.annotation}"
        if parameter.default is not parameter.empty:
            part += f" = {parameter.default!r}"
        parts.append(part)
    return f"({', '.join(parts)}) -> {_returns(function)}"


def type_names(line: str) -> set[str]:
    """Return the names of types in *line*'s annotations and bases."""
    subject, _, shape = line.partition("(") if "(" in line else line.partition(":")
    del subject
    without_strings = re.sub(r"'[^']*'|\"[^\"]*\"", "", shape)
    return set(re.findall(r"\b[A-Z]\w*[a-z]\w*", without_strings))
