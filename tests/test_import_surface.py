"""Guard for the library's supported surface: `markdown_vault_core.__all__` (#1436).

Removing or renaming a supported name, or changing its members, parameters,
fields, defaults or allowed values, breaks programs that use the library. The
snapshot `tests/public_import_surface.txt` records them all, and a difference
fails here with what to do. Regenerate it with::

    uv run python -m tests.test_import_surface --update

It records shapes, not behaviour: an attribute that only `__init__` sets, such
as `DocumentUnreadableError.path`, is not in it.
"""

from __future__ import annotations

import inspect
import re
import sys
from typing import TYPE_CHECKING

import pytest

import markdown_vault_core
from markdown_vault_core import exceptions
from tests.fixtures.library_surface import (
    ONLY_MEMBERS,
    UNSUPPORTED_MEMBERS,
    signature,
    surface_lines,
    type_names,
)
from tests.fixtures.source_roots import REPO_ROOT

if TYPE_CHECKING:
    from collections.abc import Callable

SNAPSHOT = REPO_ROOT / "tests" / "public_import_surface.txt"
API_PAGES = REPO_ROOT / "docs" / "reference" / "api"
UPDATE_COMMAND = "uv run python -m tests.test_import_surface --update"

_HEADER = f"""\
# The library's supported surface: every name in `markdown_vault_core.__all__`
# with its members. Read by tests/test_import_surface.py. Regenerate with:
#
#     {UPDATE_COMMAND}
#
# Removing or changing a line is a breaking change to the public library
# interface when the last stable release has that line (AGENTS.md, "Breaking
# Changes and the `!` Marker"). Adding one is not.
"""

#: Types a supported signature names that are not supported themselves, because
#: a caller never has to name them.
_NOT_SUPPORTED_TYPES = {
    "ChunkStrategy": "implementing one: #2011; a caller names a strategy",
    "EmbeddingProvider": "implementing one: #2011; a caller uses a built-in one",
    "EmbeddingStore": "implementing one: #2011",
    "OkfState": "what `Vault.okf` hands out: #2020",
    "Summarizer": "implementing one: #2011; a caller uses `get_summarizer`",
    "VectorBackend": "implementing one: #2011",
    "VersionedStore": "implementing one: #2011; a caller uses `GitWriteStrategy`",
}
#: Types of the standard library.
_STANDARD_TYPES = {
    "AbstractContextManager",
    "Any",
    "Callable",
    "False",
    "Future",
    "Iterator",
    "Literal",
    "Mapping",
    "None",
    "NotRequired",
    "OSError",
    "Path",
    "RuntimeError",
    "Sequence",
    "True",
    "ValueError",
    "datetime",
}


def _snapshot_lines() -> list[str]:
    """Return the recorded lines, without comments and blank lines."""
    lines = SNAPSHOT.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line and not line.startswith("#")]


@pytest.mark.medium  # reads the snapshot
def test_the_supported_surface_is_the_recorded_one() -> None:
    actual, recorded = surface_lines(), _snapshot_lines()
    present, known = set(actual), set(recorded)
    changed = [
        *(f"  - {line}" for line in recorded if line not in present),
        *(f"  + {line}" for line in actual if line not in known),
    ]
    assert not changed, "\n".join(
        [
            "The library's supported surface changed.",
            *changed,
            "A line that is gone or changed breaks programs that use the library:",
            "restore it, or mark the pull request breaking (`feat!:` / `fix!:`)",
            "when the last stable release has it. A new line breaks nothing.",
            f"Then record the surface: {UPDATE_COMMAND}",
        ]
    )
    assert actual == recorded, f"The snapshot is out of order: {UPDATE_COMMAND}"


@pytest.mark.small
def test_a_supported_signature_names_only_supported_types() -> None:
    """A caller can import every type it gets from, or hands to, the library."""
    named = set().union(*map(type_names, surface_lines()))
    supported = set(markdown_vault_core.__all__)
    assert named - supported - _STANDARD_TYPES == _NOT_SUPPORTED_TYPES.keys()
    assert not supported & _NOT_SUPPORTED_TYPES.keys()


@pytest.mark.small
@pytest.mark.parametrize(
    ("line", "names"),
    [
        ("Page.items: tuple[Item, ...] = ()", {"Item"}),
        ("Page.policy: Policy = Other(count=0)", {"Policy"}),
        ("Page.find(query: Query = None) -> Hit", {"Query", "None", "Hit"}),
        ("Page(Base)", {"Base"}),
        ("Mode = 'Fast' | 'slow'", set()),
    ],
)
def test_the_types_of_a_line_are_found(line: str, names: set[str]) -> None:
    assert type_names(line) == names


def _separators(a: int, /, b: int, *, c: int) -> None: ...
def _only_positional(a: int, /) -> None: ...
def _variadic(*args: int, c: int, **more: int) -> None: ...
def _sentinel(a: object = object()) -> None: ...


@pytest.mark.small
@pytest.mark.parametrize(
    ("function", "shown"),
    [
        (_separators, "(a: int, /, b: int, *, c: int) -> None"),
        (_only_positional, "(a: int, /) -> None"),
        (_variadic, "(*args: int, c: int, **more: int) -> None"),
        (_sentinel, "(a: object = <object object>) -> None"),
    ],
)
def test_a_signature_shows_how_each_parameter_is_passed(
    function: Callable[..., None], shown: str
) -> None:
    assert signature(function) == shown


@pytest.mark.small
def test_every_exception_of_the_library_is_supported() -> None:
    raised = {
        name
        for name, value in vars(exceptions).items()
        if inspect.isclass(value)
        and issubclass(value, Exception)
        and value.__module__ == exceptions.__name__
    }
    assert raised <= set(markdown_vault_core.__all__)


@pytest.mark.small
def test_every_exempt_member_exists() -> None:
    """An exemption that outlives its member would hide a later one."""
    members = [
        *UNSUPPORTED_MEMBERS,
        *(f"{name}.{member}" for name, only in ONLY_MEMBERS.items() for member in only),
    ]
    missing = []
    for exempt in members:
        name, member = exempt.split(".")
        cls = getattr(markdown_vault_core, name)
        if not hasattr(cls, member) and member not in cls.__annotations__:
            missing.append(exempt)
    assert not missing


@pytest.mark.medium  # reads the page
def test_the_page_of_supported_names_lists_each_one() -> None:
    page = (API_PAGES / "supported-names.md").read_text(encoding="utf-8")
    rows = [row.split("|") for row in page.splitlines() if row.startswith("| ")]
    listed = [
        name
        for row in rows
        # A name is in the second column, or in the first of the aliases' table.
        for name in re.findall(r"`(\w+)`", row[1] + (row[2] if len(row) == 5 else ""))
    ]
    assert sorted(listed) == sorted(markdown_vault_core.__all__)


@pytest.mark.medium  # reads the pages
def test_every_supported_class_and_function_has_a_reference_entry() -> None:
    pages = "\n".join(
        page.read_text(encoding="utf-8") for page in sorted(API_PAGES.glob("*.md"))
    )
    missing = [
        name
        for name in markdown_vault_core.__all__
        if inspect.isroutine(value := getattr(markdown_vault_core, name))
        or (inspect.isclass(value) and value is not str)
        if f"::: markdown_vault_core.{name}\n" not in pages
    ]
    assert not missing, f"no `::: markdown_vault_core.<name>` for {missing}"


if __name__ == "__main__":
    if sys.argv[1:] != ["--update"]:
        sys.exit(f"usage: {UPDATE_COMMAND}")
    SNAPSHOT.write_text(
        _HEADER + "".join(f"{line}\n" for line in surface_lines()), encoding="utf-8"
    )
