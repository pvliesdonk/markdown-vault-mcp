"""How ``scripts/published_examples.py`` reads the examples of a page.

``tests/test_published_examples.py`` runs the checks on the real pages, which
pass. Here each reader gets the text that makes it decide.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from scripts.published_examples import (
    Block,
    blocks,
    env_from_config,
    excluded,
    expectations,
    parse_info,
    published_pages,
    unquoted_extras,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.small
@pytest.mark.parametrize(
    ("info", "parsed"),
    [
        ("", ("", [], {})),
        ("python", ("python", [], {})),
        (
            'python { .run data-expect="results" }',
            ("python", ["run"], {"data-expect": "results"}),
        ),
        (
            "json { #setup .config data-expect='a=1' }",
            ("json", ["config"], {"id": "setup", "data-expect": "a=1"}),
        ),
        ("{ .fragment }", ("", ["fragment"], {})),
        ('json title="mcp.json"', ("json", [], {"title": "mcp.json"})),
        ("title=mcp.json", ("", [], {"title": "mcp.json"})),
    ],
)
def test_the_info_string_of_a_fence(
    info: str, parsed: tuple[str, list[str], dict[str, str]]
) -> None:
    assert parse_info(info) == parsed


@pytest.mark.small
def test_a_block_knows_its_line_and_the_headings_above_it() -> None:
    page = "# Page\n## Old\n### Deep\n## New\ntext\n```sh\nls\n```\n"

    assert blocks(page) == [Block("sh", [], {}, "ls\n", 6, ["Page", "New"])]


@pytest.mark.small
@pytest.mark.parametrize(
    ("page", "code"),
    [
        ("  ```py\n  if a:\n    b\n  ```\n", "if a:\n  b\n"),
        ("````md\n```py\n```\n````\n", "```py\n```\n"),
        ("~~~md\n```\n~~~\n", "```\n"),
        ("```py\na\n", "a\n"),
        ("```py\n```\n", ""),
    ],
    ids=["indented", "longer-fence", "other-fence", "never-closed", "empty"],
)
def test_the_code_of_a_block(page: str, code: str) -> None:
    (block,) = blocks(page)
    assert block.code == code


@pytest.mark.small
def test_inline_code_opens_no_block() -> None:
    assert blocks("```inline``` code\n") == []


@pytest.mark.small
def test_a_claim_may_hold_commas_inside_a_value() -> None:
    assert expectations("a=(1, 2), b='x,y', c=True") == {
        "a": (1, 2),
        "b": "x,y",
        "c": True,
    }


@pytest.mark.small
@pytest.mark.parametrize(
    ("claim", "message"),
    [
        ("read_only", "is not field=literal"),
        ("read_only=yes", "'yes' is not a Python literal"),
    ],
)
def test_a_claim_that_cannot_be_checked_is_refused(claim: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        expectations(claim)


def _config(lang: str, code: str) -> Block:
    return Block(lang, ["config"], {}, code, 1)


@pytest.mark.small
def test_a_client_configuration_gives_one_environment_per_server() -> None:
    code = '{"mcpServers": {"a": {"env": {"PORT": 8000}}, "b": {}}}'

    assert env_from_config(_config("json", code)) == [
        ("a", {"PORT": "8000"}),
        ("b", {}),
    ]


@pytest.mark.small
def test_a_shell_configuration_gives_the_variables_it_sets() -> None:
    code = (
        "# A=comment\n"
        "export NAME='my notes'  # the title\n"
        "PLAIN=value\n"
        "EMPTY=  # not set\n"
        "OPEN='never closed\n"
        "markdown-vault-mcp serve\n"
    )

    assert env_from_config(_config("bash", code)) == [
        (
            "env",
            {
                "NAME": "my notes",
                "PLAIN": "value",
                "EMPTY": "",
                "OPEN": "'never closed",
            },
        )
    ]


@pytest.mark.small
@pytest.mark.parametrize(
    ("lang", "code", "message"),
    [
        ("json", '{"command": "uvx"}', "needs an mcpServers object"),
        ("json", "[]", "needs an mcpServers object"),
        ("yaml", "a: 1", "not 'yaml'"),
    ],
)
def test_a_configuration_of_another_shape_is_refused(
    lang: str, code: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        env_from_config(_config(lang, code))


@pytest.mark.small
@pytest.mark.parametrize(
    ("code", "found"),
    [
        ("pip install pkg[all]", [(1, "pkg[all]", '"pkg[all]"')]),
        ("pip install -e .[dev]", [(1, ".[dev]", '".[dev]"')]),
        ('pip install "pkg[all]"', []),
        ("ls  # pkg[all]", []),
        ("echo ${files[0]}", []),
        ("echo 'a\npkg[all]\n' pkg[b]", [(3, "pkg[b]", '"pkg[b]"')]),
        ("cat <<'END'\npkg[all]\nEND\npkg[b]", [(4, "pkg[b]", '"pkg[b]"')]),
    ],
    ids=["name", "path", "quoted", "comment", "array", "quoted-lines", "heredoc"],
)
def test_the_extras_a_shell_would_expand(
    code: str, found: list[tuple[int, str, str]]
) -> None:
    assert unquoted_extras(code) == found


@pytest.mark.small
@pytest.mark.parametrize(
    ("page", "pattern", "left_out"),
    [
        ("design/a/b.md", "design/**", True),
        ("designs/a.md", "design/**", False),
        ("releases/next.md", "releases/next.md", True),
        ("releases/1.0.md", "releases/next.md", False),
        ("a/drafts/b.md", "drafts", True),
    ],
)
def test_the_pages_exclude_docs_names(page: str, pattern: str, left_out: bool) -> None:
    assert excluded(page, [pattern]) is left_out


@pytest.mark.medium
def test_the_published_pages_of_a_repository(tmp_path: Path) -> None:
    pages = ["README.md", "docs/index.md", "docs/design/x.md", "docs/.hidden/y.md"]
    for page in pages:
        (tmp_path / page).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / page).touch()
    assert published_pages(tmp_path) == [
        tmp_path / page for page in ("README.md", "docs/design/x.md", "docs/index.md")
    ]

    (tmp_path / "mkdocs.yml").write_text("exclude_docs: |\n  design/**\n")

    assert published_pages(tmp_path) == [
        tmp_path / page for page in ("README.md", "docs/index.md")
    ]
