"""A closed path gets the answer a missing path of the same shape gets (#2684)."""

from __future__ import annotations

import contextlib
import subprocess
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from markdown_vault_mcp._cli_read import read_payload
from markdown_vault_mcp._transfer_sink import VaultTransferSink
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.exceptions import DocumentNotFoundError
from markdown_vault_mcp.git import RevisionReader
from markdown_vault_mcp.git.interfaces import UnrecordedPathAnswers
from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.managers.git_query import GitQueryManager
from markdown_vault_mcp.vault import Vault
from tests.server_factory import make_server
from tests.test_summarize import FakeSummarizer

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

_MISSING = "nope"
# Closed folders: one where the files exist, one where nothing is there.
_CLOSED = (".git", ".obsidian", ".GIT")
# Path shapes after the folder: no extension, an allowed and a refused
# extension, a note, and a folder.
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
# How the path starts: vault-relative, or with a leading '/' (#2696).
_LEADS = ("", "/")
_LEAD_IDS = ("relative", "absolute")


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _seed(root: Path) -> str:
    (root / "sub").mkdir(parents=True)
    (root / ".obsidian" / "sub").mkdir(parents=True)
    (root / "note.md").write_text("# Note\n\nsee [[sub/a]]\n", encoding="utf-8")
    (root / "sub" / "a.md").write_text("# A\n", encoding="utf-8")
    for name in ("config", "a.json", "a.exe"):
        (root / ".obsidian" / name).write_text("x", encoding="utf-8")
    (root / ".obsidian" / "w.md").write_text("# W\n\nbody\n", encoding="utf-8")
    (root / ".obsidian" / "log.md").write_text("# Log\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "seed")
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture(params=[None, ["*"]], ids=["default-extensions", "all-extensions"])
def vault(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Vault]:
    root = tmp_path / "vault"
    _seed(root)
    strategy = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
    v = Vault(
        source_dir=root,
        settings=VaultSettings(
            read_only=False,
            write_protect_existing=False,
            attachment_extensions=request.param,
        ),
        git_strategy=strategy,
        on_write=strategy,
        summarizer=FakeSummarizer(),
    )
    v.index.build_index()
    try:
        yield v
    finally:
        v.close()


def _routes(v: Vault) -> dict[str, Callable[[str], Any]]:
    sha = _git(v.source_dir, "rev-parse", "HEAD")
    return {
        "read": lambda p: read_payload(v, p),
        "read section": lambda p: read_payload(v, p, section="W"),
        "read etag": lambda p: read_payload(v, p, include_content=False),
        "read revision": lambda p: read_payload(v, p, revision=sha),
        "read unknown revision": lambda p: read_payload(v, p, revision=_NO_COMMIT),
        "read_attachment": v.reader.read_attachment,
        "read_attachment_bytes": v.reader.read_attachment_bytes,
        "attachment_size": v.reader.attachment_size,
        "facet read": v.reader.read,
        "get_metadata": v.reader.get_metadata,
        "get_toc": v.reader.get_toc,
        "get_context": v.reader.get_context,
        "get_similar": v.reader.get_similar,
        "inspect_citations": v.reader.inspect_citations,
        "get_history": v.reader.get_history,
        "get_diff": lambda p: v.reader.get_diff(p, since_revision=sha),
        "get_diff per commit": lambda p: v.reader.get_diff(
            p, since_revision=sha, per_revision=True
        ),
        "get_diff unknown sha": lambda p: v.reader.get_diff(
            p, since_revision=_NO_COMMIT
        ),
        "get_diff unknown sha per commit": lambda p: v.reader.get_diff(
            p, since_revision=_NO_COMMIT, per_revision=True
        ),
        "okf_navigation": v.reader.okf_navigation,
        "list_served_content": lambda p: v.reader.list_served_content(folder=p),
        "get_backlinks": v.graph.get_backlinks,
        "get_outlinks": v.graph.get_outlinks,
        "connection source": lambda p: v.graph.get_connection_path(p, "note.md"),
        "connection target": lambda p: v.graph.get_connection_path("note.md", p),
        "neighborhood": v.graph.get_neighborhood,
        "neighborhood depth 0": lambda p: v.graph.get_neighborhood(p, depth=0),
        "neighborhood no nodes": lambda p: v.graph.get_neighborhood(p, max_nodes=0),
        "neighborhood one node": lambda p: v.graph.get_neighborhood(
            p, include_semantic=True, max_nodes=1
        ),
        "summarize": lambda p: _summary(v, ["note.md", p]),
        "summarize alone": lambda p: _summary(v, [p]),
        "summarize first of one": lambda p: _summary(
            v, [p, "note.md"], mode="per_note", max_notes=1
        ),
        "okf_preview_log_repair": v.writer.okf_preview_log_repair,
    }


def _summary(v: Vault, paths: list[str], **kwargs: Any) -> Any:
    assert v.summarizer is not None
    return v.summarizer.summarize(paths, **kwargs)


def _answer(
    call: Callable[[str], Any], path: str, closed_folder: str, lead: str = ""
) -> str:
    """What *call* answers for *path*, with the folder spelled as *closed_folder*.

    *lead* is the prefix *path* starts with before the folder, when longer
    than a single ``/``.
    """
    try:
        result = call(path)
    except Exception as exc:  # the answer is what is compared, whatever it is
        text = f"{type(exc).__name__}: {exc}"
    else:
        text = f"returned {result!r}"
    folder = path.removeprefix(lead).lstrip("/").split("/")[0]
    return text.replace(f"{folder}/", f"{closed_folder}/").replace(
        f"'{folder}'", f"'{closed_folder}'"
    )


_ROUTE_NAMES = (
    "read",
    "read section",
    "read etag",
    "read revision",
    "read unknown revision",
    "read_attachment",
    "read_attachment_bytes",
    "attachment_size",
    "facet read",
    "get_metadata",
    "get_toc",
    "get_context",
    "get_similar",
    "inspect_citations",
    "get_history",
    "get_diff",
    "get_diff per commit",
    "get_diff unknown sha",
    "get_diff unknown sha per commit",
    "okf_navigation",
    "list_served_content",
    "get_backlinks",
    "get_outlinks",
    "connection source",
    "connection target",
    "neighborhood",
    "neighborhood depth 0",
    "neighborhood no nodes",
    "neighborhood one node",
    "summarize",
    "summarize alone",
    "summarize first of one",
    "okf_preview_log_repair",
)


def test_every_route_is_checked(vault: Vault) -> None:
    assert set(_routes(vault)) == set(_ROUTE_NAMES)


@pytest.mark.parametrize("route", _ROUTE_NAMES)
@pytest.mark.parametrize("shape", _SHAPES)
@pytest.mark.parametrize("closed", _CLOSED)
@pytest.mark.parametrize("lead", _LEADS, ids=_LEAD_IDS)
def test_a_closed_path_answers_as_a_missing_one(
    vault: Vault, lead: str, closed: str, shape: str, route: str
) -> None:
    call = _routes(vault)[route]
    missing = _answer(call, f"{lead}{_MISSING}/{shape}", closed)
    assert _answer(call, f"{lead}{closed}/{shape}", closed) == missing


@pytest.mark.parametrize("route", _ROUTE_NAMES)
@pytest.mark.parametrize("shape", ["w.md", "a.json", "config", "sub/"])
def test_the_vaults_absolute_spelling_answers_as_a_missing_one(
    vault: Vault, shape: str, route: str
) -> None:
    call = _routes(vault)[route]
    lead = f"{vault.source_dir}/"
    missing = _answer(call, f"{lead}{_MISSING}/{shape}", ".obsidian", lead)
    assert _answer(call, f"{lead}.obsidian/{shape}", ".obsidian", lead) == missing


def test_a_leading_slash_still_names_a_vault_folder_where_the_route_folds_it(
    vault: Vault,
) -> None:
    assert vault.reader.okf_navigation("/sub").folder == "sub"
    listed = vault.reader.list_served_content(folder="/sub")
    assert listed is not None
    assert [entry.path for entry in listed] == ["sub/a.md"]


@pytest.mark.parametrize(
    "route",
    [
        lambda v: v.reader.okf_navigation("/.obsidian/sub"),
        lambda v: v.reader.list_served_content(folder="/.obsidian/sub"),
    ],
    ids=["okf_navigation", "list_served_content"],
)
def test_a_closed_folder_with_a_leading_slash_is_not_listed(
    vault: Vault, monkeypatch: pytest.MonkeyPatch, route: Callable[[Vault], Any]
) -> None:
    asked: list[str] = []
    search = vault.reader._search_mgr

    def listing(**kwargs: Any) -> None:
        asked.append(str(kwargs))

    monkeypatch.setattr(search, "list_served_content", listing)
    monkeypatch.setattr(search, "list_served_notes", listing)
    with contextlib.suppress(DocumentNotFoundError):
        route(vault)
    assert asked == []


def test_the_vaults_absolute_spelling_of_a_closed_note_reads_as_missing(
    tmp_path: Path,
) -> None:
    root = tmp_path / "vault"
    (root / "secret").mkdir(parents=True)
    (root / "secret" / "x.md").write_text("# X\n\nsecret\n", encoding="utf-8")
    (root / "note.md").write_text("# Note\n", encoding="utf-8")
    v = Vault(source_dir=root, settings=VaultSettings(no_access_patterns=["secret/**"]))
    try:
        assert v.reader.read(f"{root}/secret/x.md") is None
        note = v.reader.read(f"{root}/note.md")
    finally:
        v.close()
    assert note is not None
    assert note.content == "# Note\n"


def test_a_closed_extensionless_read_is_not_a_folder(vault: Vault) -> None:
    for path in (".git/config", ".obsidian/config", ".obsidian/never"):
        with pytest.raises(Exception) as exc:
            read_payload(vault, path)
        assert "Folder not found" not in str(exc.value)


# --- the MCP tools ---------------------------------------------------------------


@pytest.fixture
def _server_env(
    _clear_env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "served"
    _seed(root)
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(root))


async def _tool_answer(client: Client, tool: str, args: dict[str, Any]) -> str:
    try:
        result = await client.call_tool(tool, args)
    except ToolError as exc:
        return f"error: {exc}"
    return f"result: {result.data!r}"


@pytest.mark.usefixtures("_server_env")
@pytest.mark.parametrize(
    ("tool", "extra"),
    [
        ("read", {}),
        ("read", {"section": "W"}),
        ("read", {"include_content": False}),
        ("get_toc", {}),
        ("get_context", {}),
        ("inspect_citations", {}),
        ("get_history", {}),
        ("get_backlinks", {}),
        ("read", {"revision": _NO_COMMIT}),
        ("get_diff", {"since_revision": _NO_COMMIT}),
    ],
)
@pytest.mark.parametrize(
    "closed", [".git/config", ".obsidian/never", ".git/a.json", ".obsidian/w.md"]
)
@pytest.mark.parametrize("lead", _LEADS, ids=_LEAD_IDS)
async def test_a_tool_answers_a_closed_path_as_a_missing_one(
    tool: str, extra: dict[str, Any], closed: str, lead: str
) -> None:
    folder, rest = closed.split("/", 1)
    missing = f"{lead}{_MISSING}/{rest}"
    async with Client(make_server()) as client:
        gone = await _tool_answer(client, tool, {"path": missing, **extra})
        got = await _tool_answer(client, tool, {"path": lead + closed, **extra})
    assert got == gone.replace(f"{_MISSING}/", f"{folder}/")


@pytest.mark.usefixtures("_server_env")
async def test_reading_a_closed_extensionless_path_answers_as_an_attachment() -> None:
    async with Client(make_server()) as client:
        got = await _tool_answer(client, "read", {"path": ".git/config"})
    assert "Folder not found" not in got
    assert "list_folders" not in got


# --- transfer links ---------------------------------------------------------------


@pytest.fixture(params=[None, ["*"]], ids=["default-extensions", "all-extensions"])
def sink(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[VaultTransferSink]:
    root = tmp_path / "linked"
    _seed(root)
    v = Vault(source_dir=root, settings=VaultSettings(read_only=False))
    config = ProjectConfig(
        source_dir=root,
        read_only=False,
        okf_mode="on",
        attachment_extensions=request.param,
    )
    try:
        yield VaultTransferSink(config, vault_provider=lambda: v)
    finally:
        v.close()


async def _link_answer(sink: VaultTransferSink, ref: str) -> str:
    try:
        return f"handle {await sink.validate(ref, 'download')}"
    except ToolError as exc:
        return f"{exc.log_level}: {exc}"


@pytest.mark.parametrize("shape", _SHAPES)
@pytest.mark.parametrize("closed", _CLOSED)
@pytest.mark.parametrize("lead", _LEADS, ids=_LEAD_IDS)
async def test_a_download_link_answers_as_for_a_missing_path(
    sink: VaultTransferSink, lead: str, closed: str, shape: str
) -> None:
    missing = await _link_answer(sink, f"{lead}{_MISSING}/{shape}")
    got = await _link_answer(sink, f"{lead}{closed}/{shape}")
    assert got == missing.replace(f"{_MISSING}/", f"{closed}/")


@pytest.mark.parametrize("scope", ["sub", "n\0ul"])
@pytest.mark.parametrize("closed", _CLOSED)
@pytest.mark.parametrize("lead", _LEADS, ids=_LEAD_IDS)
async def test_a_bundle_scope_answers_as_for_a_missing_folder(
    sink: VaultTransferSink, lead: str, closed: str, scope: str
) -> None:
    missing = await _link_answer(sink, f"okf-bundle:{lead}{_MISSING}/{scope}")
    got = await _link_answer(sink, f"okf-bundle:{lead}{closed}/{scope}")
    assert got == missing.replace(f"{_MISSING}/", f"{closed}/")


# --- routes whose missing answer is not decided by the path (#2686) ---------------


@pytest.mark.parametrize("spelling", ["relative", "absolute"])
@pytest.mark.parametrize("revision", ["head", _NO_COMMIT])
def test_a_revision_read_below_the_git_root_answers_as_for_a_missing_note(
    tmp_path: Path, revision: str, spelling: str
) -> None:
    repo = tmp_path / "repo"
    (repo / "vault" / ".obsidian").mkdir(parents=True)
    (repo / "vault" / "note.md").write_text("# Note\n", encoding="utf-8")
    (repo / "vault" / ".obsidian" / "w.md").write_text("# W\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "outer")
    sha = _git(repo, "rev-parse", "HEAD") if revision == "head" else revision
    strategy = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
    v = Vault(source_dir=repo / "vault", git_strategy=strategy, on_write=strategy)
    lead = f"{repo / 'vault'}/" if spelling == "absolute" else ""
    try:
        missing = _answer(
            lambda p: v.reader.read_revision(p, sha), f"{lead}nope/w.md", "nope", lead
        )
        got = _answer(
            lambda p: v.reader.read_revision(p, sha),
            f"{lead}.obsidian/w.md",
            "nope",
            lead,
        )
    finally:
        v.close()
    if revision == "head":
        assert "'vault/nope/w.md' is not present at revision" in missing
    assert got.replace(".obsidian/", "nope/") == missing


def test_a_closed_centre_is_not_looked_up(
    vault: Vault, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    search = vault.graph._search_mgr

    def lookup(path: str, **_kwargs: Any) -> None:
        asked.append(path)

    monkeypatch.setattr(search, "get_metadata", lookup)
    monkeypatch.setattr(search, "get_similar", lookup)
    vault.graph.get_neighborhood(".obsidian/w.md", include_semantic=True)
    assert asked == []


@pytest.mark.parametrize(
    "route",
    [
        lambda v, p: v.reader.read_revision(p, _NO_COMMIT),
        lambda v, p: v.reader.get_diff(p, since_revision=_NO_COMMIT),
    ],
    ids=["read revision", "get_diff"],
)
def test_a_store_outside_any_repository_answers_as_for_a_missing_path(
    tmp_path: Path, route: Callable[[Vault, str], Any]
) -> None:
    root = tmp_path / "plain"
    (root / ".obsidian").mkdir(parents=True)
    (root / ".obsidian" / "w.md").write_text("# W\n", encoding="utf-8")
    strategy = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
    v = Vault(source_dir=root, git_strategy=strategy, on_write=strategy)
    try:
        missing = _answer(lambda p: route(v, p), "nope/w.md", "nope")
        got = _answer(lambda p: route(v, p), ".obsidian/w.md", "nope")
    finally:
        v.close()
    assert got.replace(".obsidian/", "nope/") == missing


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


def test_a_store_without_unrecorded_answers_is_not_asked(tmp_path: Path) -> None:
    store = _RevisionOnlyStore()
    assert isinstance(store, RevisionReader)
    assert not isinstance(store, UnrecordedPathAnswers)
    manager = GitQueryManager(store, tmp_path)
    assert manager.diff_of_missing(".obsidian/w.md", since_revision=_NO_COMMIT) == ""
    answer = manager.missing_at_revision(".obsidian/w.md", _NO_COMMIT)
    assert str(answer).startswith("Document not found: '.obsidian/w.md'")


async def test_a_bundle_scope_with_okf_off_answers_as_a_missing_one(
    tmp_path: Path,
) -> None:
    root = tmp_path / "off"
    _seed(root)
    v = Vault(source_dir=root, settings=VaultSettings(read_only=False))
    config = ProjectConfig(source_dir=root, read_only=False, okf_mode="off")
    off = VaultTransferSink(config, vault_provider=lambda: v)
    try:
        missing = await _link_answer(off, f"okf-bundle:{_MISSING}/sub")
        got = await _link_answer(off, "okf-bundle:.git/sub")
    finally:
        v.close()
    assert got == missing
