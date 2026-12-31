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
            lines.append(f"{name}{signature(value)}")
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
        shown = _shown(field.default)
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
                    found[member] = signature(value)
            elif member.startswith("_"):
                continue
            elif isinstance(value, property):
                assert value.fget is not None
                found[member] = f": {_returns(value.fget)}"
            elif isinstance(value, staticmethod | classmethod):
                found[member] = signature(value.__func__)
            elif inspect.isfunction(value):
                found[member] = signature(value)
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


def signature(function: Any) -> str:
    """Return *function*'s parameters, defaults and return type as written."""
    parts: list[str] = []
    before = None
    for parameter in inspect.signature(function).parameters.values():
        if parameter.name in ("self", "cls"):
            continue
        parts += _marker(before, parameter.kind)
        before = parameter.kind
        stars = {parameter.VAR_POSITIONAL: "*", parameter.VAR_KEYWORD: "**"}
        part = f"{stars.get(before, '')}{parameter.name}: {parameter.annotation}"
        if parameter.default is not parameter.empty:
            part += f" = {_shown(parameter.default)}"
        parts.append(part)
    parts += _marker(before, None)
    return f"({', '.join(parts)}) -> {_returns(function)}"


def _marker(before: Any, kind: Any) -> list[str]:
    """Return the bare `/` or `*` that separates two kinds of parameter."""
    markers = []
    if before is inspect.Parameter.POSITIONAL_ONLY and kind is not before:
        markers.append("/")
    if kind is inspect.Parameter.KEYWORD_ONLY and before not in (
        kind,
        inspect.Parameter.VAR_POSITIONAL,
    ):
        markers.append("*")
    return markers


def _shown(value: object) -> str:
    """Return the `repr` of *value* without a memory address."""
    return re.sub(r" at 0x[0-9a-fA-F]+", "", repr(value))


def type_names(line: str) -> set[str]:
    """Return the names of types in *line*'s annotations and bases."""
    shape = re.sub(r"^[\w.]+", "", line)
    if shape.startswith(":"):
        shape, _, _ = shape.partition(" = ")
    without_strings = re.sub(r"'[^']*'|\"[^\"]*\"", "", shape)
    return set(re.findall(r"\b[A-Z]\w*[a-z]\w*", without_strings))
