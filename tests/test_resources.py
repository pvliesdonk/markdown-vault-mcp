"""The resources: what each asks of the vault and answers.

What the vault finds is tested with the facets. ``test_server_queryable.py`` has
the resources that wait for the index, ``test_stats_remote_health.py`` the state
of the git remote, and ``test_okf_capabilities.py`` the report on OKF.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import DEFAULT, call

import pytest
from fastmcp import Client
from mcp.shared.exceptions import MCPError

from markdown_vault_core.exceptions import DocumentNotFoundError
from markdown_vault_core.types import (
    GroupedResult,
    NoteInfo,
    SectionHit,
    SubtreeNote,
    SubtreeToc,
    TocEntry,
    VaultStats,
)
from markdown_vault_mcp.config import ProjectConfig
from tests.conftest import _meta_stale, wait_for_mcp_writer_drain
from tests.server_factory import make_server

if TYPE_CHECKING:
    from mcp.types import ReadResourceResult

    from tests.fixtures.stub_tools import StubTools

_STATS = VaultStats(4, 7, 2, True, ["cluster", "tags"], ["png"], 3, 1, 2)
_TAGS = {"cluster": ["fiction"], "tags": ["x", "y"]}
_NOTE = NoteInfo("n/a.md", "A", "n", {"tags": ["x"]}, 1.5, content_chars=3)
_HIT = GroupedResult(
    "c.md", "C", "", 0.5, "semantic", {}, [SectionHit("H", "text", 0.5)]
)
_HEADINGS = [TocEntry("A", 1), TocEntry("Part", 2)]
_SUBTREE = SubtreeToc("n", [SubtreeNote("n/a.md", "A", _HEADINGS, 3)], truncated=True)

_CAPABILITIES = {"stamp": {"configured": True, "effective": False}}
_VERIFY = {"configured": True, "effective": False, "reason": "read_only"}
_CONFIG = ProjectConfig(
    source_dir=Path("/vault"),
    read_only=True,
    indexed_fields=("cluster", "tags"),
    required_fields=("title",),
    templates_folder="_t",
    conventions_file=".c.md",
)

#: A resource, what it then calls on the reader with the answer, and its body.
_RESOURCES: dict[str, tuple[Any, Any, Any]] = {
    "stats://vault": (call.stats(), _STATS, asdict(_STATS)),
    "tags://vault/cluster": (call.list_tags("cluster"), ["x"], ["x"]),
    "folders://vault": (call.list_folders(), ["", "n"], ["", "n"]),
    "recent://vault": (
        call.get_recent(limit=20),
        [_NOTE],
        [{**asdict(_NOTE), "modified_at_iso": "1970-01-01T00:00:01.500000+00:00"}],
    ),
    "similar://vault/a.md": (
        call.get_similar("a.md", limit=10),
        [_HIT],
        [asdict(_HIT)],
    ),
    "toc://vault/a.md": (
        call.get_toc("a.md"),
        _HEADINGS,
        [asdict(entry) for entry in _HEADINGS],
    ),
    "toc://vault/n": (call.get_toc("n"), _SUBTREE, asdict(_SUBTREE)),
    # An encoded path names one note below a folder, and not two segments.
    "toc://vault/n%2Fdeep%2Fa.md": (call.get_toc("n/deep/a.md"), [], []),
}
#: The resources that ask the reader for more than one thing.
_COMPOSED = ["config://vault", "tags://vault"]


def _prepare(stub_tools: StubTools) -> None:
    """Give the vault an answer for every resource."""
    reader = stub_tools.vault.reader
    for asked, answer, _ in _RESOURCES.values():
        getattr(reader, asked[0]).return_value = answer
    reader.list_tags.side_effect = _TAGS.__getitem__
    stub_tools.vault.conventions.list_folders.return_value = ["", "n"]
    stub_tools.vault.exclude_patterns = ["*.tmp"]
    state = stub_tools.vault.okf.state.return_value
    state.mode, state.active, state.declared_version = "auto", True, "0.3"
    stub_tools.vault.okf_capabilities.return_value = _CAPABILITIES
    stub_tools.service.config = _CONFIG


def _body(result: ReadResourceResult) -> Any:
    """The JSON document a resource holds, under the type it declares."""
    (content,) = result.contents
    assert content.mime_type == "application/json"
    return json.loads(content.text)


@pytest.mark.small
@pytest.mark.parametrize("uri", _RESOURCES)
async def test_a_resource_holds_what_the_vault_answers(
    stub_tools: StubTools, uri: str
) -> None:
    asked, answer, body = _RESOURCES[uri]
    reader = stub_tools.vault.reader
    getattr(reader, asked[0]).return_value = answer
    result = await stub_tools.read(uri)
    assert _body(result) == body
    assert reader.mock_calls == [asked]


@pytest.mark.small
async def test_the_tags_of_every_indexed_field_come_under_its_name(
    stub_tools: StubTools,
) -> None:
    _prepare(stub_tools)
    assert _body(await stub_tools.read("tags://vault")) == _TAGS


@pytest.mark.small
async def test_the_settings_come_with_what_is_in_force(stub_tools: StubTools) -> None:
    """The exclusions are the vault's, which adds its own to the configured ones."""
    _prepare(stub_tools)
    assert _body(await stub_tools.read("config://vault")) == {
        "source_dir": "/vault",
        "read_only": True,
        "indexed_fields": ["cluster", "tags"],
        "required_fields": ["title"],
        "exclude_patterns": ["*.tmp"],
        "templates_folder": "_t",
        "conventions_file": ".c.md",
        "convention_folders": ["", "n"],
        "okf_mode": "auto",
        "okf_active": True,
        "okf_declared_version": "0.3",
        "okf_write_configured": True,
        "okf_write_effective": False,
        "okf_capabilities": {**_CAPABILITIES, "verify": _VERIFY},
        "semantic_search_available": True,
        "attachment_extensions": ["png"],
    }
    state = stub_tools.vault.okf.state.return_value
    assert stub_tools.vault.okf_capabilities.mock_calls == [call(state)]


@pytest.mark.small
async def test_settings_that_are_not_made_are_empty_lists(
    stub_tools: StubTools,
) -> None:
    _prepare(stub_tools)
    stub_tools.service.config = ProjectConfig(source_dir=Path("/vault"))
    stub_tools.vault.exclude_patterns = None
    settings = _body(await stub_tools.read("config://vault"))
    lists = ("indexed_fields", "required_fields", "exclude_patterns")
    assert [settings[name] for name in lists] == [[], [], []]


@pytest.mark.small
async def test_each_resource_is_listed_with_an_icon(stub_tools: StubTools) -> None:
    server = stub_tools.server
    listed = {str(r.uri): r.icons for r in await server.list_resources()}
    listed |= {r.uri_template: r.icons for r in await server.list_resource_templates()}
    assert set(listed) == {
        "config://vault",
        "folders://vault",
        "recent://vault",
        "similar://vault/{path}",
        "stats://vault",
        "tags://vault",
        "tags://vault/{field}",
        "toc://vault/{path}",
    }
    for icons in listed.values():
        assert icons
        assert icons[0].mime_type == "image/svg+xml"


@pytest.mark.small
@pytest.mark.parametrize("uri", [*_RESOURCES, *_COMPOSED])
async def test_a_resource_says_whether_it_may_be_old(
    stub_tools: StubTools, uri: str
) -> None:
    """Old is what is read while writes are pending, or while one is made."""
    _prepare(stub_tools)
    index = stub_tools.vault.index
    assert _meta_stale(await stub_tools.read(uri)) is False
    index.is_drained.return_value = False
    assert _meta_stale(await stub_tools.read(uri)) is True

    index.is_drained.return_value = True
    method = _RESOURCES.get(uri, (call.stats(),))[0][0]

    def read(*_: Any, **__: Any) -> Any:
        index.write_generation.return_value += 1
        return DEFAULT

    getattr(stub_tools.vault.reader, method).side_effect = read
    assert _meta_stale(await stub_tools.read(uri)) is True


@pytest.mark.small
@pytest.mark.parametrize(
    "asks",
    [
        ("tags://vault/author", "list_tags"),
        ("toc://vault/gone.md", "get_toc"),
        ("similar://vault/gone.md", "get_similar"),
    ],
    ids=lambda asks: asks[1],
)
@pytest.mark.parametrize(
    ("raised", "level"),
    [(DocumentNotFoundError("no such thing"), "INFO"), (OSError("bad"), "ERROR")],
    ids=["a request to change", "a fault"],
)
async def test_only_a_fault_is_logged_as_an_error(
    stub_tools: StubTools,
    caplog: pytest.LogCaptureFixture,
    asks: tuple[str, str],
    raised: Exception,
    level: str,
) -> None:
    uri, method = asks
    getattr(stub_tools.vault.reader, method).side_effect = raised
    with caplog.at_level(logging.INFO), pytest.raises(MCPError) as refused:
        await stub_tools.read(uri)
    told = [r.levelname for r in caplog.records if "reading resource" in r.getMessage()]
    assert told == [level]
    if level == "INFO":
        assert str(refused.value) == "no such thing"


@pytest.mark.small
@pytest.mark.parametrize("path", ["..%2Fetc", "%2Fetc", "n%2F..%2F..%2Fetc"])
async def test_a_path_out_of_the_vault_never_reaches_it(
    stub_tools: StubTools, path: str
) -> None:
    with pytest.raises(MCPError):
        await stub_tools.read(f"toc://vault/{path}")
    assert stub_tools.vault.reader.mock_calls == []


@pytest.mark.medium  # The server builds a vault of files, with its writer thread.
async def test_the_resources_of_a_vault_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "n" / "deep").mkdir(parents=True)
    (tmp_path / "n" / "deep" / "a.md").write_text("---\ntags: [x]\n---\n# A\n")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEXED_FIELDS", "tags")
    async with Client(make_server()) as client:
        await wait_for_mcp_writer_drain(client)
        # The app's page and the skill files are registered without an icon.
        bare = ("ui://markdown_vault_mcp/app.html", "skill://")
        no_icon = [str(r.uri) for r in await client.list_resources() if not r.icons]
        assert [uri for uri in no_icon if not uri.startswith(bare)] == []

        async def read(uri: str) -> Any:
            return _body(await client.read_resource_mcp(uri))

        assert (await read("config://vault"))["source_dir"] == str(tmp_path)
        assert (await read("stats://vault"))["document_count"] == 1
        assert (await read("tags://vault"))["tags"] == ["x"]
        assert await read("tags://vault/tags") == ["x"]
        assert await read("folders://vault") == ["n/deep"]
        assert [n["path"] for n in await read("recent://vault")] == ["n/deep/a.md"]
        outline = await read("toc://vault/n%2Fdeep%2Fa.md")
        assert [entry["heading"] for entry in outline] == ["A"]
        assert (await read("toc://vault/n"))["path"] == "n"
        with pytest.raises(MCPError, match="needs embeddings"):
            await read("similar://vault/n%2Fdeep%2Fa.md")
