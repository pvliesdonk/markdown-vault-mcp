"""No text for the model names what a model cannot act on (#1599).

The first gate of the ``writing-model-facing-text`` skill: a model chooses a call or
fills it in, and can do nothing with an environment variable, a Sphinx role, an
issue number, a git flag, a reST literal or an exception class. These are the leaks a
pattern can find. The shape of the texts is checked in ``test_model_facing_text.py``.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Annotated

import pytest
from fastmcp import FastMCP
from pydantic import BaseModel, Field

from tests.fixtures.model_texts import ModelText, model_texts

if TYPE_CHECKING:
    from collections.abc import Iterable

# Each pattern names one vocabulary the model cannot act on.
_LEAKS = {
    "environment variable or setting name": re.compile(
        r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b"
    ),
    "Sphinx role": re.compile(r":(?:meth|func|class|mod|attr|exc|data):"),
    "reST literal": re.compile(r"``"),
    "issue or PR reference": re.compile(r"(?<![\w&])#\d+\b"),
    "command-line flag": re.compile(r"(?<![\w-])--[a-z][\w-]*"),
    "exception class": re.compile(r"\b[A-Z]\w*(?:Error|Exception)\b"),
}


def _leaks(texts: Iterable[ModelText]) -> set[tuple[str, str, str]]:
    """Where a text has a leak, of which kind, and the words themselves."""
    return {
        (where, kind, match.group(0))
        for _, where, text in texts
        for kind, pattern in _LEAKS.items()
        for match in pattern.finditer(text)
    }


@pytest.mark.small
@pytest.mark.parametrize(
    ("text", "kind", "words"),
    [
        ("Set READ_ONLY.", "environment variable or setting name", "READ_ONLY"),
        ("See :func:`x`.", "Sphinx role", ":func:"),
        ("Pass ``path``.", "reST literal", "``"),
        ("As in #1599.", "issue or PR reference", "#1599"),
        ("Like --find-renames.", "command-line flag", "--find-renames"),
        ("Raises a ValueError.", "exception class", "ValueError"),
        ("Ends in a KeyException.", "exception class", "KeyException"),
    ],
)
def test_a_leak_is_found(text: str, kind: str, words: str) -> None:
    assert _leaks([ModelText("tool", "t", text)]) == {("t", kind, words)}


@pytest.mark.small
@pytest.mark.parametrize(
    "text",
    [
        "Pass `path`, an ISO 8601 date, or a JSON object.",
        "The heading `# Part 1` of a#1 and &#39;.",
        "A line `---` opens it; use well-known names--or none.",
        "An error tells what to do.",
    ],
    ids=["code", "number sign", "dashes", "error"],
)
def test_plain_words_are_no_leak(text: str) -> None:
    assert _leaks([ModelText("tool", "t", text)]) == set()


class _Item(BaseModel):
    name: str = Field(description="in a nested field #5")


@pytest.mark.small
async def test_every_place_a_text_can_stand_is_looked_at() -> None:
    server = FastMCP("s", instructions="in the instructions #1")

    @server.tool(description="in a tool #2")
    async def tool(
        plain: Annotated[str, Field(description="in a parameter #3")],
        items: list[_Item],
        either: Annotated[int, Field(description="in an option #4")] | str = "",
    ) -> None: ...

    @server.resource("r://r", description="in a resource #6")
    async def resource() -> str: ...

    @server.resource("r://{name}", description="in a template #7")
    async def template(name: str) -> str: ...

    @server.prompt(description="in a prompt #8")
    async def prompt(
        given: Annotated[str, Field(description="in an argument #9")],
    ) -> str: ...

    found = {words for _, _, words in _leaks(await model_texts(server))}
    assert found == {f"#{number}" for number in range(1, 10)}


@pytest.mark.medium  # Builds whole servers.
def test_surface_carries_no_operator_or_developer_vocabulary(
    served_texts: list[ModelText],
) -> None:
    assert _leaks(served_texts) == set(), "see the writing-model-facing-text skill"
