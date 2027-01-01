"""The prompts a server offers: the shipped ones, and those of the prompts folder."""

from __future__ import annotations

import io
import logging
import re
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client, FastMCP
from fastmcp.prompts.function_prompt import FunctionPrompt

from markdown_vault_mcp import prompts
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.prompts import register_domain_prompts, register_prompts
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp.types import Prompt

# Each shipped prompt: its arguments and whether each is required, and its tags.
_SHIPPED: dict[str, tuple[dict[str, bool], list[str]]] = {
    "compare": ({"path1": True, "path2": True}, []),
    "create_from_template": ({"template_name": False}, ["write"]),
    "discuss": ({"path": True}, ["write"]),
    "propose-links": ({"scope": False, "per_note_limit": False}, ["write"]),
    "related": ({"path": True}, []),
    "research": ({"topic": True}, ["write"]),
    "summarize": ({"path": True}, []),
    "summarize-subtree": ({"paths": True, "focus": False}, []),
}
_READING = {name for name, (_, tags) in _SHIPPED.items() if not tags}


def _server(
    folder: Path | None = None, *, summarize_tool_available: bool = False
) -> FastMCP:
    """A server with every prompt, on which a name taken twice is an error."""
    server = FastMCP("prompts", on_duplicate="error")
    register_prompts(server)
    register_domain_prompts(
        server,
        "_templates",
        None if folder is None else str(folder),
        summarize_tool_available=summarize_tool_available,
    )
    return server


async def _listed(server: FastMCP) -> dict[str, Prompt]:
    async with Client(server) as client:
        found = await client.list_prompts()
    names = [prompt.name for prompt in found]
    assert len(names) == len(set(names))
    return {prompt.name: prompt for prompt in found}


async def _text(server: FastMCP, name: str, **arguments: str) -> str:
    async with Client(server) as client:
        answer = await client.get_prompt(name, arguments)
    [message] = answer.messages
    return message.content.text  # type: ignore[union-attr]


async def _written(server: FastMCP, name: str, **arguments: str) -> str:
    """The text of a prompt, without the thread on which FastMCP asks for it."""
    prompt = await server.get_prompt(name)
    assert isinstance(prompt, FunctionPrompt)
    return prompt.fn(**arguments)  # type: ignore[no-any-return]


def _arguments(prompt: Prompt) -> dict[str, bool | None]:
    return {argument.name: argument.required for argument in prompt.arguments or []}


def _tags(prompt: Prompt) -> list[str]:
    assert prompt.meta is not None
    return prompt.meta["fastmcp"]["tags"]  # type: ignore[no-any-return]


def _events(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    """The level and the event name of what the prompts module warned about."""
    return [
        (record.levelname, record.msg.split()[0])
        for record in caplog.records
        if record.name == prompts.__name__ and record.levelno >= logging.WARNING
    ]


# ---------------------------------------------------------------------------
# The shipped prompts
# ---------------------------------------------------------------------------


@pytest.mark.small
async def test_the_shipped_prompts_are_listed_with_an_icon() -> None:
    listed = await _listed(_server())
    assert {n: (_arguments(p), _tags(p)) for n, p in listed.items()} == _SHIPPED
    for prompt in listed.values():
        assert prompt.description
        assert prompt.icons
        assert prompt.icons[0].mime_type == "image/svg+xml"


@pytest.mark.small
@pytest.mark.parametrize(
    ("name", "arguments", "says"),
    [
        (
            "summarize",
            {"path": "n/a.md"},
            ["`read` tool with path='n/a.md'", "`get_conventions` with path='n/a.md'"],
        ),
        (
            "research",
            {"topic": "Horror Fiction!"},
            [
                "about: 'Horror Fiction!'",
                "Call `search`",
                "Call `write`",
                "Call `get_conventions`",
                "<folder>/horror-fiction.md",
            ],
        ),
        (
            "discuss",
            {"path": "n/a.md"},
            ["`read` with path='n/a.md'", "using `edit`", "Do not use `write`"],
        ),
        (
            "related",
            {"path": "n/a.md"},
            ["`read` with path='n/a.md'", "call `search`", "Do not edit any documents"],
        ),
        (
            "compare",
            {"path1": "a.md", "path2": "b.md"},
            ["Call `read` for both 'a.md' and 'b.md'"],
        ),
        (
            "propose-links",
            {"scope": "1-Projects", "per_note_limit": "7"},
            ["Interpret `1-Projects`", "limit=7)", "Call `get_conventions(path='')`"],
        ),
        (
            "summarize-subtree",
            {"paths": "p/a, n/b.md", "focus": "action items"},
            [
                "Target: p/a, n/b.md",
                'Focus: "action items"',
                "get_toc(path=<entry>)",
                "Path attribution must survive every stage",
                "Do not accumulate note bodies",
                "No subagents: process the batches yourself",
                "list_documents(folder=<entry>)",
                "never plan from a truncated listing",
            ],
        ),
    ],
    ids=lambda value: value if isinstance(value, str) else "its text",
)
async def test_a_shipped_prompt_asks_for_what_it_was_given(
    name: str, arguments: dict[str, str], says: list[str]
) -> None:
    text = await _written(_server(), name, **arguments)
    assert [part for part in says if part not in text] == []
    assert "$" not in text


@pytest.mark.small
@pytest.mark.parametrize("available", [True, False])
async def test_the_summarize_tool_is_named_only_where_there_is_one(
    available: bool,
) -> None:
    server = _server(summarize_tool_available=available)
    text = await _written(server, "summarize-subtree", paths="x")
    assert ("the `summarize` tool" in text) is available
    assert ("Prefer the tool" in text) is available
    assert "route_note" not in text


@pytest.fixture
def ship(monkeypatch: pytest.MonkeyPatch) -> Callable[[dict[str, bytes]], None]:
    """Ship other prompt files than the package's, from an archive in memory."""

    def _ship(files: dict[str, bytes]) -> None:
        archive = zipfile.ZipFile(io.BytesIO(), "w")
        for name, content in files.items():
            archive.writestr(f"{name}.md", content)
        monkeypatch.setattr(prompts, "_BUILTIN_PROMPTS_DIR", zipfile.Path(archive))

    return _ship


# Files that make no prompt, each with what the log calls it for a shipped prompt
# and for one of the prompts folder.
_BROKEN = {
    "frontmatter that does not parse": (
        b"---\n: invalid: yaml: [\n---\nx",
        ("WARNING", "builtin_prompt_parse_failed"),
        ("WARNING", "user_prompt_parse_failed"),
    ),
    "a keyword for a name": (
        b"---\narguments: [{name: class}]\n---\nx",
        ("WARNING", "prompt_arg_invalid"),
        ("WARNING", "prompt_arg_invalid"),
    ),
    "a name with a dash": (
        b"---\narguments: [{name: my-arg}]\n---\nx",
        ("WARNING", "prompt_arg_invalid"),
        ("WARNING", "prompt_arg_invalid"),
    ),
    "an optional argument first": (
        b"---\narguments: [{name: a}, {name: b, required: true}]\n---\nx",
        ("WARNING", "builtin_prompt_signature_invalid"),
        ("WARNING", "user_prompt_signature_invalid"),
    ),
    "a name twice": (
        b"---\narguments: [{name: a}, {name: a}]\n---\nx",
        ("WARNING", "builtin_prompt_signature_invalid"),
        ("WARNING", "user_prompt_signature_invalid"),
    ),
    "a name FastMCP refuses": (
        b"---\narguments: [{name: self}]\n---\nx",
        ("ERROR", "builtin_prompt_register_failed"),
        ("WARNING", "user_prompt_register_failed"),
    ),
}


@pytest.mark.small
@pytest.mark.parametrize("name", ["summarize", "summarize-subtree"])
@pytest.mark.parametrize(
    ("content", "event"),
    [
        *((content, event) for content, event, _ in _BROKEN.values()),
        (None, ("WARNING", "builtin_prompt_file_missing")),
    ],
    ids=[*_BROKEN, "no file"],
)
async def test_a_broken_shipped_prompt_costs_no_other(
    ship: Callable[[dict[str, bytes]], None],
    caplog: pytest.LogCaptureFixture,
    name: str,
    content: bytes | None,
    event: tuple[str, str],
) -> None:
    """One of those registered in a loop, and one that is registered on its own."""
    files = dict.fromkeys(_SHIPPED, b"fine")
    del files["create_from_template"]  # It has no file.
    if content is None:
        del files[name]
    else:
        files[name] = content
    ship(files)
    assert set(await _listed(_server())) == set(_SHIPPED) - {name}
    assert _events(caplog) == [event]
    assert name in caplog.text


@pytest.mark.small
async def test_a_shipped_file_is_read_past_a_byte_order_mark(
    ship: Callable[[dict[str, bytes]], None],
) -> None:
    ship({"summarize": b"\xef\xbb\xbf---\ndescription: Demo\n---\n\nbody\n"})
    server = _server()
    assert (await _listed(server))["summarize"].description == "Demo"
    assert await _written(server, "summarize") == "body"


@pytest.mark.small
async def test_a_shipped_file_with_no_lists_has_no_arguments_and_no_tags(
    ship: Callable[[dict[str, bytes]], None],
) -> None:
    ship({"summarize": b"---\narguments: 5\ntags: write\n---\nbody"})
    prompt = (await _listed(_server()))["summarize"]
    assert (_arguments(prompt), _tags(prompt)) == ({}, [])


# ---------------------------------------------------------------------------
# The prompts folder. These tests are medium: the prompts are files, which are
# read from the disk itself.
# ---------------------------------------------------------------------------


@pytest.mark.medium
async def test_a_file_of_the_folder_is_a_prompt(tmp_path: Path) -> None:
    (tmp_path / "read-it.md").write_text(
        "---\n"
        "description: Read a note\n"
        "arguments:\n"
        "  - {name: path, description: The note, required: true}\n"
        "  - {name: style, description: How to put it}\n"
        "  - {description: an argument without a name}\n"
        "  - name\n"
        "tags: [write, mine]\n"
        "---\n"
        "Read $path in [${style}] style for $5.\n"
    )
    (tmp_path / "notes.txt").write_text("no prompt")
    server = _server(tmp_path)
    listed = await _listed(server)
    assert set(listed) == {*_SHIPPED, "read-it"}
    prompt = listed["read-it"]
    assert prompt.description == "Read a note"
    assert _arguments(prompt) == {"path": True, "style": False}
    assert [a.description for a in prompt.arguments or []] == [
        "The note",
        "How to put it",
    ]
    assert _tags(prompt) == ["mine", "write"]
    assert await _text(server, "read-it", path="a.md", style="dry") == (
        "Read a.md in [dry] style for $5."
    )
    assert await _text(server, "read-it", path="a.md") == (
        "Read a.md in [] style for $5."
    )


@pytest.mark.medium
@pytest.mark.parametrize(
    ("content", "description"),
    [
        (b"body", "User-defined prompt: mine"),
        (b"\xef\xbb\xbf---\ndescription: Greeter\n---\n\nbody\n", "Greeter"),
        (b"---\ndescription: 5\n---\nbody", "5"),
        (b"---\narguments: 5\n---\nbody", "User-defined prompt: mine"),
        (b"---\ntags: write\n---\nbody", "User-defined prompt: mine"),
    ],
    ids=["no frontmatter", "a byte order mark", "a number", "no list", "one tag"],
)
async def test_a_plain_file_is_a_prompt_without_arguments_or_tags(
    tmp_path: Path, content: bytes, description: str
) -> None:
    (tmp_path / "mine.md").write_bytes(content)
    server = _server(tmp_path)
    prompt = (await _listed(server))["mine"]
    assert prompt.description == description
    assert (_arguments(prompt), _tags(prompt)) == ({}, [])
    assert await _text(server, "mine") == "body"


@pytest.mark.medium
@pytest.mark.parametrize("name", ["tmpl", "kwargs", "_x"])
async def test_any_identifier_can_name_an_argument(tmp_path: Path, name: str) -> None:
    """Such as the names that the code behind a prompt uses itself (#788)."""
    (tmp_path / "mine.md").write_text(
        f"---\narguments: [{{name: {name}, required: true}}]\n---\nHello ${name}."
    )
    assert await _text(_server(tmp_path), "mine", **{name: "you"}) == "Hello you."


@pytest.mark.medium
@pytest.mark.parametrize(
    ("content", "event"),
    [(content, event) for content, _, event in _BROKEN.values()],
    ids=[*_BROKEN],
)
async def test_a_broken_file_costs_no_other_prompt(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    content: bytes,
    event: tuple[str, str],
) -> None:
    (tmp_path / "broken.md").write_bytes(content)
    (tmp_path / "fine.md").write_text("fine")
    assert set(await _listed(_server(tmp_path))) == {*_SHIPPED, "fine"}
    assert _events(caplog) == [event]
    assert "broken" in caplog.text


@pytest.mark.medium
async def test_a_file_that_is_not_utf8_costs_no_other_prompt(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "broken.md").write_bytes(b"caf\xe9")
    (tmp_path / "fine.md").write_text("fine")
    assert set(await _listed(_server(tmp_path))) == {*_SHIPPED, "fine"}
    assert _events(caplog) == [("WARNING", "user_prompt_parse_failed")]
    assert "broken.md" in caplog.text
    assert "can't decode" in caplog.text


@pytest.mark.medium
@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("b: c", "line 2: mapping values are not allowed"),
        (f"!!float '{'1:' * 400}1'", "a value does not fit its type tag"),
    ],
    ids=["syntax", "a value the parser fails on"],
)
async def test_the_log_says_why_a_file_does_not_parse(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, value: str, reason: str
) -> None:
    (tmp_path / "broken.md").write_text(f"---\na: {value}\n---\nx")
    assert set(await _listed(_server(tmp_path))) == set(_SHIPPED)
    assert reason in caplog.text


@pytest.mark.medium
async def test_a_prompts_folder_that_is_not_there_is_told(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert set(await _listed(_server(tmp_path / "gone"))) == set(_SHIPPED)
    assert _events(caplog) == [("WARNING", "prompts_folder_invalid")]
    assert "reason=missing_or_not_directory" in caplog.text


@pytest.mark.medium
@pytest.mark.parametrize(
    "name", ["summarize", "summarize-subtree", "create_from_template"]
)
async def test_a_file_replaces_the_shipped_prompt_of_its_name(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, name: str
) -> None:
    """One of those registered in a loop, and the two registered on their own."""
    (tmp_path / f"{name}.md").write_text("mine")
    server = _server(tmp_path)
    assert set(await _listed(server)) == set(_SHIPPED)
    assert await _text(server, name) == "mine"
    assert _events(caplog) == []


@pytest.mark.medium
async def test_a_file_can_replace_a_shipped_prompt_that_failed(tmp_path: Path) -> None:
    (tmp_path / "summarize.md").write_text("mine")
    server = FastMCP("without the shipped prompts")
    register_domain_prompts(server, None, str(tmp_path))
    assert await _text(server, "summarize") == "mine"


@pytest.mark.medium  # Builds a server on a vault of files, with its writer thread.
@pytest.mark.parametrize(
    ("read_only", "summarize_key"), [(True, "k"), (False, "k"), (False, None)]
)
async def test_a_read_only_server_hides_the_prompts_that_write(
    tmp_path: Path, read_only: bool, summarize_key: str | None
) -> None:
    """The settings are those of the configuration given; the environment has none."""
    (tmp_path / "looks.md").write_text("look")
    (tmp_path / "writes.md").write_text("---\ntags: [write]\n---\nwrite")
    config = ProjectConfig(
        source_dir=tmp_path,
        prompts_folder=str(tmp_path),
        read_only=read_only,
        summarize_openai_api_key=summarize_key,
    )
    server = make_server(config=config)
    shown = {*_READING, "looks"} if read_only else {*_SHIPPED, "looks", "writes"}
    assert set(await _listed(server)) == shown
    text = await _text(server, "summarize-subtree", paths="x")
    assert ("the `summarize` tool" in text) is (summarize_key is not None)


# ---------------------------------------------------------------------------
# Every shipped prompt reads the vault's conventions (#1709)
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PROMPT_FILES = sorted(
    [
        *(_REPO_ROOT / "examples").glob("*/prompts/*.md"),
        *(_REPO_ROOT / "src" / "markdown_vault_mcp" / "static" / "prompts").glob(
            "*.md"
        ),
    ]
)
# A call to a tool that creates, changes or moves a note.
_WRITES = re.compile(
    r"`(?:write|edit|append|rename|create_from_template)`"
    r"|\b(?:write|edit|append|rename|create_from_template)\("
)


def _ids(path: Path) -> str:
    return f"{path.parent.parent.name}/{path.name}"


@pytest.mark.medium  # Reads files of the repository, as the two tests below.
def test_prompt_files_are_found() -> None:
    assert len(_PROMPT_FILES) >= 10


@pytest.mark.medium
@pytest.mark.parametrize("prompt", _PROMPT_FILES, ids=_ids)
def test_every_prompt_reads_the_conventions(prompt: Path) -> None:
    """Where a vault has conventions, every shipped prompt uses them (#1709)."""
    assert "get_conventions" in prompt.read_text(encoding="utf-8")


@pytest.mark.medium
@pytest.mark.parametrize("prompt", _PROMPT_FILES, ids=_ids)
def test_a_prompt_that_writes_is_tagged_write(prompt: Path) -> None:
    """Read-only servers hide write prompts by the tag (#1717)."""
    text = prompt.read_text(encoding="utf-8")
    body = text.split("---", 2)[2]
    if _WRITES.search(body):
        assert re.search(r"^tags:.*write|^  - write$", text, re.MULTILINE)
