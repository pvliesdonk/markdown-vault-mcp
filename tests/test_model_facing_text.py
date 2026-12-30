"""The texts for the model go out clean, and fit the client that cuts them.

Three things go wrong without an error. FastMCP sends the docstring of a resource
whole, ``Returns:`` and ``Raises:`` included. It adds a sentence with a JSON schema to
each prompt argument that is not annotated as a bare ``str``, also when any text will
do. And Claude Code cuts each tool description and the instructions at 2,048
characters. ``docs/design/reference/mcp-model-facing-text.md`` is about all three; the
``writing-model-facing-text`` skill says what to write instead.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Annotated

import pytest
from fastmcp import FastMCP
from pydantic import Field

from markdown_vault_mcp._instructions_builder import utf16_code_units
from tests.fixtures.model_texts import ModelText, model_texts

if TYPE_CHECKING:
    from collections.abc import Iterable

# Claude Code's default cut, in JavaScript string units (UTF-16 code units).
CLAUDE_CODE_CUT = 2_048

# A heading, on a line of its own, that FastMCP strips when it parses a docstring.
_SECTION_RE = re.compile(
    r"^\s*(Args|Arguments|Parameters|Returns|Yields|Raises):\s*$", re.MULTILINE
)

# FastMCP's sentence for an argument that takes any text: it says nothing.
_STRING_SCHEMA_NOTE = re.compile(
    r'following JSON schema: \{(?:"description":"[^"]*",)?"type":"string"\}'
)


def _sections(texts: Iterable[ModelText]) -> set[tuple[str, str]]:
    return {
        (where, heading)
        for _, where, text in texts
        for heading in _SECTION_RE.findall(text)
    }


def _noisy_arguments(texts: Iterable[ModelText]) -> set[str]:
    return {where for _, where, text in texts if _STRING_SCHEMA_NOTE.search(text)}


def _over_the_cut(texts: Iterable[ModelText]) -> set[str]:
    return {
        where
        for kind, where, text in texts
        if kind in {"instructions", "tool"} and utf16_code_units(text) > CLAUDE_CODE_CUT
    }


@pytest.mark.small
async def test_what_fastmcp_adds_or_leaves_in_is_found() -> None:
    server = FastMCP("s")

    @server.resource("r://r")
    async def resource() -> str:
        """Tell it.

        Raises:
            ValueError: Never.
        """

    @server.prompt
    async def ask(
        noted: Annotated[str, "Any text."],
        described: Annotated[str, Field(description="Any text.")],
        number: int,
        bare: str = "",
    ) -> str: ...

    texts = await model_texts(server)
    assert _sections(texts) == {("r://r", "Raises")}
    assert _noisy_arguments(texts) == {"ask.noted", "ask.described"}


@pytest.mark.small
def test_a_text_that_claude_code_cuts_is_found() -> None:
    """An emoji counts for two; what no client cuts may be longer."""
    texts = [
        ModelText("instructions", "server", "é" * 2_049),
        ModelText("tool", "emoji", "😀" * 1_025),
        ModelText("tool", "fits", "😀" * 1_024),
        ModelText("parameter", "fits.path", "x" * 5_000),
    ]
    assert _over_the_cut(texts) == {"server", "emoji"}


@pytest.mark.medium  # Builds whole servers.
def test_descriptions_carry_no_docstring_sections(
    served_texts: list[ModelText],
) -> None:
    assert _sections(served_texts) == set(), (
        "pass description=, or keep the docstring to one line"
    )


@pytest.mark.medium  # Builds whole servers.
def test_every_tool_has_a_description(served_texts: list[ModelText]) -> None:
    tools = [(where, text) for kind, where, text in served_texts if kind == "tool"]
    assert tools
    assert [where for where, text in tools if not text.strip()] == []


@pytest.mark.medium  # Builds whole servers.
def test_prompt_arguments_carry_no_string_schema_note(
    served_texts: list[ModelText],
) -> None:
    assert _noisy_arguments(served_texts) == set(), (
        "annotate each as a bare str, and describe it in the docstring"
    )


@pytest.mark.medium  # Builds whole servers.
def test_descriptions_fit_the_claude_code_cut(served_texts: list[ModelText]) -> None:
    assert _over_the_cut(served_texts) == set(), (
        f"cut at {CLAUDE_CODE_CUT}: move out what is not needed at call time"
    )
