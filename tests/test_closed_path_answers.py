"""A closed path gets the answer a missing path of the same shape gets (#2684).

``PathPolicy`` decides which path is closed (``tests/test_path_policy.py``).
A route tells it two answers: what the route refuses before it looks for the
file, and what it says when nothing is there. So each route is checked once
here, over the path shapes those two answers depend on.
"""

from __future__ import annotations

import inspect
import logging
import subprocess
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from markdown_vault_core.facets.graph import GraphFacet
from markdown_vault_core.facets.reader import ReaderFacet
from markdown_vault_core.facets.summarize import SummarizeFacet
from markdown_vault_core.git import RevisionReader
from markdown_vault_core.git.interfaces import UnrecordedPathAnswers
from markdown_vault_core.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_core.managers.git_query import GitQueryManager
from markdown_vault_core.vault import Vault
from markdown_vault_core.vault_settings import VaultSettings
from markdown_vault_mcp._transfer_sink import VaultTransferSink
from markdown_vault_mcp.config import ProjectConfig
from tests.fixtures.summarizer import stub_summarizer
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

_MISSING = "nope"
_CLOSED = ".obsidian"
# Path shapes after the folder: no extension, an allowed and a refused
# extension, a note, a log, a folder, and a NUL byte in an attachment and in
# a note.
_SHAPES = (
    "config",
    "a.json",
    "a.exe",
    "w.md",
    "log.md",
    "sub/",
    "n\0ul.json",
    "n\0ul.md",
)
# A revision no commit has.
_NO_COMMIT = "abcd1234"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _commit_all(root: Path) -> str:
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "seed")
    return _git(root, "rev-parse", "HEAD")


def _seed(root: Path) -> None:
    (root / "sub").mkdir(parents=True)
    (root / _CLOSED / "sub").mkdir(parents=True)
    (root / "note.md").write_text("# Note\n\nsee [[sub/a]]\n", encoding="utf-8")
    (root / "sub" / "a.md").write_text("# A\n", encoding="utf-8")
    for name in ("config", "a.json", "a.exe"):
        (root / _CLOSED / name).write_text("x", encoding="utf-8")
    (root / _CLOSED / "w.md").write_text("# W\n\nbody\n", encoding="utf-8")
    (root / _CLOSED / "log.md").write_text("# Log\n", encoding="utf-8")


def _versioned() -> dict[str, Any]:
    strategy = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
    return {"git_strategy": strategy, "on_write": strategy}


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Vault, str]]:
    """A built vault with files in a closed folder, and its one commit.

    Shared by the module: the routes under test only read.
    """
    root = tmp_path_factory.mktemp("closed") / "vault"
    _seed(root)
    sha = _commit_all(root)
    v = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, write_protect_existing=False),
        summarizer=stub_summarizer(),
        **_versioned(),
    )
    v.index.build_index()
    try:
        yield v, sha
    finally:
        v.close()


@pytest.fixture
def vault(served: tuple[Vault, str]) -> Vault:
    return served[0]


def _summary(v: Vault, paths: list[str], **kwargs: Any) -> Any:
    assert v.summarizer is not None
    return v.summarizer.summarize(paths, **kwargs)


# Each takes the vault, its commit and the path. A name starts with the facet
# method it calls.
_ROUTES: dict[str, Callable[[Vault, str, str], Any]] = {
    "read": lambda v, _s, p: v.reader.read(p),
    "read, section": lambda v, _s, p: v.reader.read(p, section="W"),
    "read_etag": lambda v, _s, p: v.reader.read_etag(p),
    "check_file": lambda v, _s, p: v.reader.check_file(p),
    "check_folder": lambda v, _s, p: v.reader.check_folder(p),
    "read_revision": lambda v, s, p: v.reader.read_revision(p, s),
    "read_revision, unknown": lambda v, _s, p: v.reader.read_revision(p, _NO_COMMIT),
    "read_attachment": lambda v, _s, p: v.reader.read_attachment(p),
    "read_attachment_bytes": lambda v, _s, p: v.reader.read_attachment_bytes(p),
    "attachment_size": lambda v, _s, p: v.reader.attachment_size(p),
    "get_metadata": lambda v, _s, p: v.reader.get_metadata(p),
    "get_toc": lambda v, _s, p: v.reader.get_toc(p),
    "get_context": lambda v, _s, p: v.reader.get_context(p),
    "get_similar": lambda v, _s, p: v.reader.get_similar(p),
    "inspect_citations": lambda v, _s, p: v.reader.inspect_citations(p),
    "get_history": lambda v, _s, p: v.reader.get_history(p),
    "get_diff": lambda v, s, p: v.reader.get_diff(p, since_revision=s),
    "get_diff, per revision": lambda v, s, p: v.reader.get_diff(
        p, since_revision=s, per_revision=True
    ),
    "get_diff, unknown": lambda v, _s, p: v.reader.get_diff(
        p, since_revision=_NO_COMMIT
    ),
    "okf_navigation": lambda v, _s, p: v.reader.okf_navigation(p),
    "list_served_content": lambda v, _s, p: v.reader.list_served_content(folder=p),
    "get_backlinks": lambda v, _s, p: v.graph.get_backlinks(p),
    "get_outlinks": lambda v, _s, p: v.graph.get_outlinks(p),
    "get_connection_path, source": lambda v, _s, p: v.graph.get_connection_path(
        p, "note.md"
    ),
    "get_connection_path, target": lambda v, _s, p: v.graph.get_connection_path(
        "note.md", p
    ),
    "get_neighborhood": lambda v, _s, p: v.graph.get_neighborhood(p),
    "get_neighborhood, depth 0": lambda v, _s, p: v.graph.get_neighborhood(p, depth=0),
    "get_neighborhood, no nodes": lambda v, _s, p: v.graph.get_neighborhood(
        p, max_nodes=0
    ),
    "get_neighborhood, one node": lambda v, _s, p: v.graph.get_neighborhood(
        p, include_semantic=True, max_nodes=1
    ),
    "summarize": lambda v, _s, p: _summary(v, ["note.md", p]),
    "summarize, alone": lambda v, _s, p: _summary(v, [p]),
    "summarize, first of one": lambda v, _s, p: _summary(
        v, [p, "note.md"], mode="per_note", max_notes=1
    ),
    "okf_preview_log_repair": lambda v, _s, p: v.writer.okf_preview_log_repair(p),
}

# Parameters that carry a client's path.
_PATH_PARAMETERS = {"path", "paths", "folder", "source", "target"}
# Here `folder` filters what the index holds, which has no closed path in it.
_FOLDER_FILTERS = {
    "search",
    "list_documents",
    "get_recent",
    "get_broken_links",
}


@pytest.mark.small
def test_every_read_route_that_takes_a_path_is_listed() -> None:
    takes_a_path = {
        name
        for facet in (ReaderFacet, GraphFacet, SummarizeFacet)
        for name, method in inspect.getmembers(facet, inspect.isfunction)
        if not name.startswith("_")
        and _PATH_PARAMETERS & set(inspect.signature(method).parameters)
    }
    # The one writer route that only reads.
    listed = {name.split(",")[0] for name in _ROUTES} - {"okf_preview_log_repair"}
    assert listed == takes_a_path - _FOLDER_FILTERS


def _answer(call: Callable[[str], Any], path: str) -> str:
    try:
        return f"returned {call(path)!r}"
    except Exception as exc:  # the answer is what is compared, whatever it is
        return f"{type(exc).__name__}: {exc}"


def _renamed(answer: str) -> str:
    """*answer* to a missing path, with the closed folder's name in its place."""
    return answer.replace(f"{_MISSING}/", f"{_CLOSED}/").replace(
        f"'{_MISSING}'", f"'{_CLOSED}'"
    )


def _closed_reads(caplog: pytest.LogCaptureFixture) -> set[object]:
    """The paths admission closed to a read since the log was last cleared."""
    return {
        record.args[0]
        for record in caplog.records
        if record.msg == "client_path_closed path=%s access=%s"
        and isinstance(record.args, tuple)
        and record.args[1] == "read"
    }


@pytest.mark.medium
@pytest.mark.parametrize("spelling", ["relative", "absolute"])
@pytest.mark.parametrize("route", _ROUTES)
def test_a_closed_path_answers_as_a_missing_one(
    served: tuple[Vault, str],
    caplog: pytest.LogCaptureFixture,
    route: str,
    spelling: str,
) -> None:
    v, sha = served
    lead = f"{v.source_dir}/" if spelling == "absolute" else ""

    def call(path: str) -> Any:
        return _ROUTES[route](v, sha, path)

    missing = {s: _renamed(_answer(call, f"{lead}{_MISSING}/{s}")) for s in _SHAPES}
    caplog.clear()
    with caplog.at_level(logging.INFO):
        closed = {s: _answer(call, f"{lead}{_CLOSED}/{s}") for s in _SHAPES}
    assert closed == missing
    # The index holds no closed path, so an equal answer alone does not show
    # that the route asked. A folder route asks by the relative spelling.
    assert {f"{lead}{_CLOSED}/w.md", f"{_CLOSED}/w.md"} & _closed_reads(caplog)


@pytest.mark.medium
def test_every_read_route_refuses_a_parent_segment(served: tuple[Vault, str]) -> None:
    v, sha = served
    for name, route in _ROUTES.items():
        answer = _answer(lambda p, r=route: r(v, sha, p), "sub/../note.md")
        assert "InvalidRequestError: Path 'sub/../note.md' has a '..'" in answer, name


@pytest.mark.medium
@pytest.mark.parametrize("route", ["okf_navigation", "list_served_content"])
def test_a_folder_route_reads_a_leading_slash_as_the_vault_root(
    served: tuple[Vault, str], caplog: pytest.LogCaptureFixture, route: str
) -> None:
    v, sha = served

    def call(path: str) -> Any:
        return _ROUTES[route](v, sha, path)

    assert "sub/a" in _answer(call, "/sub")
    assert _answer(call, "/sub") == _answer(call, "sub")
    with caplog.at_level(logging.INFO):
        assert _answer(call, f"/{_CLOSED}/sub") == _answer(call, f"{_CLOSED}/sub")
    assert f"/{_CLOSED}/sub" in _closed_reads(caplog)


@pytest.mark.medium
def test_the_vaults_absolute_spelling_still_reads_an_open_note(vault: Vault) -> None:
    note = vault.reader.read(f"{vault.source_dir}/note.md")
    assert note is not None
    assert note.content == "# Note\n\nsee [[sub/a]]\n"


# --- the MCP tools ---------------------------------------------------------------


async def _tool_answer(client: Client, tool: str, args: dict[str, Any]) -> str:
    try:
        result = await client.call_tool(tool, args)
    except ToolError as exc:
        return f"error: {exc}"
    return f"result: {result.data!r}"


_TOOL_CALLS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("read", {}),
    ("read", {"section": "W"}),
    ("read", {"include_content": False}),
    ("read", {"revision": _NO_COMMIT}),
    ("get_toc", {}),
    ("get_context", {}),
    ("inspect_citations", {}),
    ("get_history", {}),
    ("get_diff", {"since_revision": _NO_COMMIT}),
    ("get_backlinks", {}),
)


@pytest.mark.medium
async def test_a_tool_answers_a_closed_path_as_a_missing_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "served"
    _seed(root)
    _commit_all(root)
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(root))
    missing: dict[str, str] = {}
    closed: dict[str, str] = {}
    async with Client(make_server()) as client:
        for tool, extra in _TOOL_CALLS:
            # A note, and the shape a tool could take for a folder.
            for shape in ("w.md", "config"):
                key = f"{tool} {extra} {shape}"
                missing[key] = _renamed(
                    await _tool_answer(
                        client, tool, {"path": f"{_MISSING}/{shape}", **extra}
                    )
                )
                closed[key] = await _tool_answer(
                    client, tool, {"path": f"{_CLOSED}/{shape}", **extra}
                )
    assert closed == missing
    # An extensionless path is answered as an attachment, never as a folder.
    assert "attachment allowlist" in closed["read {} config"]


# --- transfer links ---------------------------------------------------------------


def _sink(v: Vault, okf_mode: str = "on") -> VaultTransferSink:
    config = ProjectConfig(source_dir=v.source_dir, read_only=False, okf_mode=okf_mode)
    return VaultTransferSink(config, vault_provider=lambda: v)


async def _link_answer(sink: VaultTransferSink, ref: str) -> str:
    try:
        return f"handle {await sink.validate(ref, 'download')}"
    except ToolError as exc:
        return f"{exc.log_level}: {exc}"


@pytest.mark.medium
@pytest.mark.parametrize(
    ("scheme", "shapes"),
    [("", _SHAPES), ("okf-bundle:", ("sub", "n\0ul"))],
    ids=["file", "bundle"],
)
async def test_a_download_link_answers_as_for_a_missing_path(
    vault: Vault, scheme: str, shapes: tuple[str, ...]
) -> None:
    sink = _sink(vault)
    missing = {
        s: _renamed(await _link_answer(sink, f"{scheme}{_MISSING}/{s}")) for s in shapes
    }
    closed = {s: await _link_answer(sink, f"{scheme}{_CLOSED}/{s}") for s in shapes}
    assert closed == missing


@pytest.mark.medium
async def test_a_bundle_scope_with_okf_off_answers_as_a_missing_one(
    vault: Vault,
) -> None:
    off = _sink(vault, okf_mode="off")
    missing = await _link_answer(off, f"okf-bundle:{_MISSING}/sub")
    assert await _link_answer(off, f"okf-bundle:{_CLOSED}/sub") == _renamed(missing)


# --- routes whose missing answer is not decided by the path (#2686) ---------------


@pytest.mark.medium
def test_a_revision_read_below_the_git_root_answers_as_for_a_missing_note(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo" / "vault"
    _seed(root)
    sha = _commit_all(root.parent)
    v = Vault(source_dir=root, **_versioned())
    try:
        for lead in ("", f"{root}/"):
            missing, closed = (
                _answer(lambda p: v.reader.read_revision(p, sha), f"{lead}{f}/w.md")
                for f in (_MISSING, _CLOSED)
            )
            # Named from the git root, by either spelling (#2698).
            assert "'vault/nope/w.md' is not present at revision" in missing
            assert closed == _renamed(missing)
    finally:
        v.close()


@pytest.mark.medium
def test_a_store_outside_any_repository_answers_as_for_a_missing_path(
    tmp_path: Path,
) -> None:
    root = tmp_path / "plain"
    _seed(root)
    v = Vault(source_dir=root, **_versioned())
    try:
        for route in ("read_revision, unknown", "get_diff, unknown"):
            missing, closed = (
                _answer(lambda p, r=route: _ROUTES[r](v, "", p), f"{f}/w.md")
                for f in (_MISSING, _CLOSED)
            )
            assert closed == _renamed(missing)
    finally:
        v.close()


@pytest.mark.small
def test_a_closed_centre_is_not_looked_up() -> None:
    links, search = MagicMock(), MagicMock()
    graph = GraphFacet(link_mgr=links, search_mgr=search, require_built=lambda: None)
    view = graph.get_neighborhood(f"{_CLOSED}/w.md", include_semantic=True)
    assert [node.id for node in view.nodes] == [f"{_CLOSED}/w.md"]
    assert links.mock_calls == search.mock_calls == []


class _RevisionOnlyStore:
    """A store that reads revisions but cannot answer for an unrecorded path."""

    def get_file_history(self, *_args: Any, **_kwargs: Any) -> list[Any]:
        raise AssertionError("asked about a closed path")

    def get_file_diff(self, *_args: Any, **_kwargs: Any) -> str:
        raise AssertionError("asked about a closed path")

    def get_file_at_ref(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("asked about a closed path")

    def committed_revision(self, *_args: Any, **_kwargs: Any) -> str | None:
        raise AssertionError("asked about a closed path")


@pytest.mark.small
def test_a_store_without_unrecorded_answers_is_not_asked(absent_dir: Path) -> None:
    store = _RevisionOnlyStore()
    assert isinstance(store, RevisionReader)
    assert not isinstance(store, UnrecordedPathAnswers)
    manager = GitQueryManager(store, absent_dir)
    assert manager.diff_of_missing(".obsidian/w.md", since_revision=_NO_COMMIT) == ""
    answer = manager.missing_at_revision(".obsidian/w.md", _NO_COMMIT)
    assert str(answer).startswith("Document not found: '.obsidian/w.md'")
