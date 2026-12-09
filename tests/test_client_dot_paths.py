"""No client route reads or changes a dot path (#2602)."""

from __future__ import annotations

import contextlib
import logging
import subprocess
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from markdown_vault_mcp._path_policy import PathPolicy
from markdown_vault_mcp._transfer_sink import VaultTransferSink
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.exceptions import DocumentNotFoundError, InvalidRequestError
from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.managers.text_replace import ReplaceRequest
from markdown_vault_mcp.types import SubtreeToc
from markdown_vault_mcp.vault import Vault
from tests.conftest import wait_for_writer_drain

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

_CLOSED = "closed to clients"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    (root / "sub").mkdir(parents=True)
    (root / ".obsidian" / "plugins" / "p").mkdir(parents=True)
    (root / "note.md").write_text("# Note\n\nbody\n", encoding="utf-8")
    (root / "sub" / "a.md").write_text("# A\n\nsee [[note]]\n", encoding="utf-8")
    (root / ".obsidian" / "workspace.md").write_text("# W\n\nsecret\n")
    (root / ".obsidian" / "plugins" / "p" / "data.json").write_text('{"k": 1}')
    (root / ".obsidian" / "community-plugins.json").write_text("[]")
    (root / "notes.md").write_text("# Notes\n")
    # A name without a dot that leads into the dot folder.
    (root / "alias").symlink_to(root / ".obsidian", target_is_directory=True)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "seed")
    strategy = GitWriteStrategy(GitWriteSettings(push_delay_s=0))
    col = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, write_protect_existing=False),
        git_strategy=strategy,
        on_write=strategy,
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


def _head(vault: Vault) -> str:
    return _git(vault.source_dir, "rev-parse", "HEAD")


# --- the rule ----------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        ".git/notes.md",
        ".obsidian/workspace.md",
        "sub/.hidden/x.md",
        ".conventions.md",
        "sub/.conventions.md",
        ".obsidian",
        ".git/config",
    ],
)
def test_a_dot_segment_closes_the_path(path: str) -> None:
    assert PathPolicy().closes(path)


@pytest.mark.parametrize("path", ["note.md", "sub/a.md", "a.b/c.md", "x..y.md", ""])
def test_a_plain_path_stays_open(path: str) -> None:
    assert not PathPolicy().closes(path)


@pytest.mark.parametrize(
    ("path", "closed"),
    [
        (".claude/projects/x/memory/n.md", False),
        (".obsidian/workspace.md", True),
        (".obsidian", True),
        ("private", True),
        ("private/a.md", True),
        (".git/HEAD", True),
        ("sub/.git/config", True),
        (".git", True),
        ("note.md", False),
    ],
)
def test_the_operator_list_replaces_the_default(path: str, closed: bool) -> None:
    policy = PathPolicy(no_access=[".obsidian/**", "private/**"])
    assert policy.closes(path) is closed


def test_git_stays_closed_with_an_empty_list() -> None:
    policy = PathPolicy(no_access=[])
    assert policy.closes(".git/HEAD")
    assert not policy.closes(".obsidian/workspace.md")


@pytest.mark.parametrize("path", [".GIT/config", "sub/.Git/HEAD", ".gIt"])
def test_git_is_closed_in_any_case(path: str) -> None:
    # A case-insensitive file system reaches the real `.git` through any case.
    assert PathPolicy(no_access=[]).closes(path)


@pytest.mark.parametrize("path", ["private/x.md", "PRIVATE/x.md", "Private"])
def test_an_operator_pattern_matches_in_any_case(path: str) -> None:
    assert PathPolicy(no_access=["Private/**"]).closes(path)


@pytest.mark.parametrize(
    ("pattern", "path", "closed"),
    [
        ("[pq]rivate/**", "Private/x.md", True),
        ("[!pq]rivate/**", "Private/x.md", False),
        ("[a-c]x/**", "Bx/y.md", True),
        ("x?y.md", "XAY.md", True),
    ],
)
def test_bracket_patterns_match_in_any_case(
    pattern: str, path: str, closed: bool
) -> None:
    assert PathPolicy(no_access=[pattern]).closes(path) is closed


def test_a_symlink_into_a_dot_folder_closes_the_alias(vault: Vault) -> None:
    assert vault.path_policy.closes("alias/workspace.md")
    assert vault.path_policy.closes("alias/new.md")
    assert not vault.path_policy.closes("sub/a.md")


def test_a_link_to_the_vault_root_is_not_closed(vault: Vault) -> None:
    (vault.source_dir / "up").symlink_to(vault.source_dir, target_is_directory=True)
    assert not vault.path_policy.closes("up")
    assert vault.path_policy.closes("up/.obsidian/workspace.md")


def test_a_link_out_of_the_vault_is_left_to_containment(
    vault: Vault, tmp_path: Path
) -> None:
    outside = tmp_path / ".elsewhere"
    outside.mkdir()
    (vault.source_dir / "out").symlink_to(outside, target_is_directory=True)
    assert not vault.path_policy.closes("out/x.md")
    assert not vault.path_policy.closes("bad\0name.md")


def test_a_vault_inside_a_dot_folder_is_not_closed(tmp_path: Path) -> None:
    root = tmp_path / ".config" / "vault"
    root.mkdir(parents=True)
    (root / "note.md").write_text("# N\n")
    col = Vault(source_dir=root, settings=VaultSettings(read_only=False))
    try:
        assert not col.path_policy.closes("note.md")
        assert col.reader.read("note.md") is not None
        col.writer.write("new.md", "# New\n")
    finally:
        col.close()


# --- reads answer as for a missing path -----------------------------------------

_MISSING_NOTE = "Document not found: {path!r}"
_MISSING_ATTACHMENT = "Attachment not found: {path!r}"


def _read_routes() -> dict[str, tuple[Callable[[Vault, str], Any], str]]:
    """Read routes and the not-found text a missing path of that kind gets."""
    return {
        "read section": (lambda v, p: v.reader.read(p, section="W"), "not found"),
        "toc": (lambda v, p: v.reader.get_toc(p), _MISSING_NOTE),
        "context": (lambda v, p: v.reader.get_context(p), _MISSING_NOTE),
        "read_etag": (lambda v, p: v.reader.read_etag(p), _MISSING_NOTE),
        "citations": (lambda v, p: v.reader.inspect_citations(p), _MISSING_NOTE),
        "backlinks": (lambda v, p: v.graph.get_backlinks(p), _MISSING_NOTE),
        "outlinks": (lambda v, p: v.graph.get_outlinks(p), _MISSING_NOTE),
        "connection": (
            lambda v, p: v.graph.get_connection_path(p, "note.md"),
            _MISSING_NOTE,
        ),
    }


@pytest.mark.parametrize("path", [".obsidian/workspace.md", "alias/workspace.md"])
@pytest.mark.parametrize("route", list(_read_routes()), ids=list(_read_routes()))
def test_a_note_read_answers_not_found(vault: Vault, path: str, route: str) -> None:
    call, text = _read_routes()[route]
    with pytest.raises(DocumentNotFoundError) as exc:
        call(vault, path)
    assert text.format(path=path) in str(exc.value)


@pytest.mark.parametrize("path", [".obsidian/workspace.md", "alias/workspace.md"])
def test_a_neighborhood_is_the_lone_centre_of_an_unindexed_path(
    vault: Vault, path: str
) -> None:
    view = vault.graph.get_neighborhood(path)
    assert view.edges == []
    assert [(n.id, n.label, n.group) for n in view.nodes] == [
        (path, "workspace", "orphan")
    ]


@pytest.mark.parametrize("path", [".obsidian/workspace.md", "alias/workspace.md"])
def test_a_revision_read_answers_as_unrecorded(vault: Vault, path: str) -> None:
    sha = _head(vault)
    with pytest.raises(InvalidRequestError) as exc:
        vault.reader.read_revision(path, sha)
    assert str(exc.value) == f"{path!r} is not present at revision {sha!r}."


@pytest.mark.parametrize(
    "call",
    [
        lambda v, p: v.reader.read_attachment(p),
        lambda v, p: v.reader.read_attachment_bytes(p),
        lambda v, p: v.reader.attachment_size(p),
        lambda v, p: v.reader.read_etag(p),
    ],
    ids=["read_attachment", "read_attachment_bytes", "attachment_size", "read_etag"],
)
@pytest.mark.parametrize(
    "path", [".obsidian/plugins/p/data.json", "alias/plugins/p/data.json"]
)
def test_an_attachment_read_answers_not_found(
    vault: Vault, call: Callable[[Vault, str], Any], path: str
) -> None:
    with pytest.raises(DocumentNotFoundError) as exc:
        call(vault, path)
    assert _MISSING_ATTACHMENT.format(path=path) in str(exc.value)


@pytest.mark.parametrize("path", [".obsidian/workspace.md", "alias/workspace.md"])
def test_whole_note_reads_return_nothing(vault: Vault, path: str) -> None:
    assert vault.reader.read(path) is None
    assert vault.reader.get_metadata(path) is None


def test_history_and_diff_of_a_dot_note_are_empty(vault: Vault) -> None:
    sha = _head(vault)
    assert vault.reader.get_history(".obsidian/workspace.md") == []
    assert vault.reader.get_diff(".obsidian/workspace.md", since_revision=sha) == ""


def test_history_of_a_dot_folder_answers_as_a_missing_folder(vault: Vault) -> None:
    sha = _head(vault)
    for call in (
        lambda p: vault.reader.get_history(p),
        lambda p: vault.reader.get_diff(p, since_revision=sha, per_revision=True),
    ):
        with pytest.raises(InvalidRequestError) as gone:
            call("nowhere")
        with pytest.raises(InvalidRequestError) as exc:
            call(".obsidian")
        assert str(exc.value) == str(gone.value).replace("nowhere", ".obsidian")


def test_vault_history_never_names_a_dot_path(vault: Vault) -> None:
    (entry,) = vault.reader.get_history(None)
    assert entry.message == "seed"  # the commit itself still shows (a limit)
    assert sorted(entry.paths_changed) == ["note.md", "notes.md", "sub/a.md"]


def test_folder_history_never_names_a_dot_path(vault: Vault) -> None:
    (vault.source_dir / "sub" / ".draft.md").write_text("# D\n")
    (vault.source_dir / "sub" / "b.md").write_text("# B\n")
    _git(vault.source_dir, "add", "-A")
    _git(vault.source_dir, "commit", "-qm", "second")
    latest = vault.reader.get_history("sub")[0]
    assert latest.paths_changed == ["sub/b.md"]


def test_a_dot_folder_outline_is_empty(vault: Vault) -> None:
    assert vault.reader.get_toc(".obsidian") == SubtreeToc(
        path=".obsidian", notes=[], truncated=False
    )


def test_the_answer_does_not_depend_on_the_file_existing(vault: Vault) -> None:
    for path in (".obsidian/workspace.md", ".obsidian/never-there.md"):
        with pytest.raises(DocumentNotFoundError) as exc:
            vault.reader.read_etag(path)
        assert str(exc.value).startswith(f"Document not found: {path!r}")


def test_a_closed_read_is_logged_for_the_operator(
    vault: Vault, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        vault.reader.read(".obsidian/workspace.md")
    closed = [r for r in caplog.records if r.msg.startswith("client_path_closed ")]
    assert [r.args for r in closed] == [(".obsidian/workspace.md", "read")]


# --- writes are refused ---------------------------------------------------------

_WRITES: dict[str, Callable[[Vault], Any]] = {
    "write": lambda v: v.writer.write(".obsidian/y.md", "# Y\n"),
    "write via alias": lambda v: v.writer.write("alias/y.md", "# Y\n"),
    "write conventions": lambda v: v.writer.write(".conventions.md", "# C\n"),
    "edit": lambda v: v.writer.edit(".obsidian/workspace.md", "secret", "x"),
    "append": lambda v: v.writer.append(".obsidian/workspace.md", "more"),
    "delete": lambda v: v.writer.delete(".obsidian/workspace.md"),
    "rename source": lambda v: v.writer.rename(".obsidian/workspace.md", "w.md"),
    "rename target": lambda v: v.writer.rename("note.md", ".obsidian/n.md"),
    "rename target via alias": lambda v: v.writer.rename("note.md", "alias/n.md"),
    "move_folder source": lambda v: v.writer.move_folder(".obsidian", "obs"),
    "move_folder target": lambda v: v.writer.move_folder("sub", ".trash/sub"),
    "plugin code": lambda v: v.writer.write_attachment(
        ".obsidian/plugins/evil/main.js", b"/*x*/"
    ),
    "plugin list": lambda v: v.writer.write_attachment(
        ".obsidian/community-plugins.json", b'["evil"]'
    ),
    "plugin settings": lambda v: v.writer.write_attachment(
        ".obsidian/plugins/p/data.json", b"{}"
    ),
    "git internals": lambda v: v.writer.write_attachment(".git/x.json", b"{}"),
    "replace paths": lambda v: v.writer.preview_replace(
        ReplaceRequest(pattern="secret", paths=(".obsidian/workspace.md",))
    ),
    "replace folders": lambda v: v.writer.preview_replace(
        ReplaceRequest(pattern="secret", folders=(".obsidian",))
    ),
    "okf index": lambda v: v.writer.okf_generate_index(folder=".obsidian"),
    "okf seed log": lambda v: v.writer.okf_seed_log(folder=".obsidian"),
    "okf convert links": lambda v: v.writer.okf_convert_links(folder=".obsidian"),
    # The OKF folder tools fold `\` to `/` after admission (normalize_folder).
    "okf index, backslash": lambda v: v.writer.okf_generate_index(folder="\\.obsidian"),
    "okf seed log, backslash": lambda v: v.writer.okf_seed_log(folder="sub\\.hidden"),
    "okf convert links, backslash": lambda v: v.writer.okf_convert_links(
        folder="\\.obsidian"
    ),
    "okf index, backslash alias": lambda v: v.writer.okf_generate_index(
        folder="alias\\plugins"
    ),
    "fetch destination (note)": lambda v: v._validate_path(".obsidian/f.md"),
    "fetch destination (attachment)": lambda v: v._validate_attachment_path(
        ".obsidian/f.json"
    ),
}


@pytest.mark.parametrize("call", _WRITES.values(), ids=_WRITES.keys())
def test_a_write_is_refused(vault: Vault, call: Callable[[Vault], Any]) -> None:
    with pytest.raises(InvalidRequestError, match=_CLOSED) as exc:
        call(vault)
    assert not isinstance(exc.value, DocumentNotFoundError)


def test_plugin_planting_writes_nothing(vault: Vault) -> None:
    obsidian = vault.source_dir / ".obsidian"
    with contextlib.suppress(InvalidRequestError):
        vault.writer.write_attachment(".obsidian/plugins/evil/main.js", b"/*x*/")
    with contextlib.suppress(InvalidRequestError):
        vault.writer.write_attachment(".obsidian/community-plugins.json", b'["e"]')
    assert not (obsidian / "plugins" / "evil").exists()
    assert (obsidian / "community-plugins.json").read_text() == "[]"


@pytest.mark.parametrize("dot_file", [".hidden/x.md", ".DS_Store", ".conventions.md"])
def test_a_folder_carries_its_dot_files_along(vault: Vault, dot_file: str) -> None:
    hidden = vault.source_dir / "sub" / dot_file
    hidden.parent.mkdir(parents=True, exist_ok=True)
    hidden.write_bytes(b"kept as is\n")
    vault.writer.move_folder("sub", "moved")
    wait_for_writer_drain(vault)
    assert (vault.source_dir / "moved" / dot_file).read_bytes() == b"kept as is\n"
    assert (vault.source_dir / "moved" / "a.md").exists()
    assert not (vault.source_dir / "sub").exists()


def test_a_folder_move_landing_in_a_dot_folder_is_refused(vault: Vault) -> None:
    (vault.source_dir / "dest").mkdir()
    (vault.source_dir / "dest" / "sub").symlink_to(
        vault.source_dir / ".obsidian", target_is_directory=True
    )
    with pytest.raises(InvalidRequestError, match=_CLOSED):
        vault.writer.move_folder("sub", "dest/sub")
    assert (vault.source_dir / "sub" / "a.md").exists()


def test_a_moved_file_landing_through_a_deeper_link_is_refused(vault: Vault) -> None:
    (vault.source_dir / "sub" / "inner").mkdir()
    (vault.source_dir / "sub" / "inner" / "b.md").write_text("# B\n")
    (vault.source_dir / "dest").mkdir()
    (vault.source_dir / "dest" / "inner").symlink_to(
        vault.source_dir / ".obsidian", target_is_directory=True
    )
    with pytest.raises(InvalidRequestError, match=r"^new_dir 'dest' would put"):
        vault.writer.move_folder("sub", "dest")
    assert not (vault.source_dir / ".obsidian" / "b.md").exists()


def test_a_dot_file_landing_through_a_deeper_link_is_refused(vault: Vault) -> None:
    (vault.source_dir / "sub" / "inner").mkdir()
    (vault.source_dir / "sub" / "inner" / ".DS_Store").write_bytes(b"x")
    (vault.source_dir / "dest").mkdir()
    (vault.source_dir / "dest" / "inner").symlink_to(
        vault.source_dir / ".obsidian", target_is_directory=True
    )
    with pytest.raises(InvalidRequestError, match=r"^new_dir 'dest' would put"):
        vault.writer.move_folder("sub", "dest")
    assert not (vault.source_dir / ".obsidian" / ".DS_Store").exists()
    assert (vault.source_dir / "sub" / "a.md").exists()


def test_an_open_folder_still_moves(vault: Vault) -> None:
    result = vault.writer.move_folder("sub", "moved")
    wait_for_writer_drain(vault)
    assert result.files_moved == 1
    assert (vault.source_dir / "moved" / "a.md").exists()


# --- server-internal reads are not client routes --------------------------------


def test_the_conventions_resolver_still_reads_a_dot_file(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    (root / ".conventions.md").write_text("Use sentence case.\n")
    (root / "note.md").write_text("# N\n")
    col = Vault(source_dir=root, settings=VaultSettings(read_only=False))
    try:
        assert col.reader.read(".conventions.md") is None
        resolved = col.conventions.for_path("note.md")
        assert [c.content for c in resolved] == ["Use sentence case."]
    finally:
        col.close()


# --- transfer links ---------------------------------------------------------------


@contextlib.contextmanager
def _rejected(match: str) -> Iterator[None]:
    with pytest.raises(ToolError, match=match) as exc:
        yield
    assert exc.value.log_level == logging.INFO


@pytest.fixture
def sink(vault: Vault) -> VaultTransferSink:
    config = ProjectConfig(source_dir=vault.source_dir, read_only=False, okf_mode="on")
    return VaultTransferSink(config, vault_provider=lambda: vault)


@pytest.mark.parametrize(
    ("closed", "missing"),
    [
        (".obsidian/workspace.md", "sub/gone.md"),
        (".obsidian/plugins/p/data.json", "sub/gone.json"),
        ("alias/workspace.md", "sub/gone.md"),
    ],
)
async def test_a_download_link_answers_as_for_a_missing_file(
    sink: VaultTransferSink, closed: str, missing: str
) -> None:
    with pytest.raises(ToolError) as gone:
        await sink.validate(missing, "download")
    with pytest.raises(ToolError) as exc:
        await sink.validate(closed, "download")
    assert exc.value.log_level == logging.INFO
    assert str(exc.value) == str(gone.value).replace(missing, closed)


async def test_a_bundle_scope_answers_as_for_a_missing_folder(
    sink: VaultTransferSink,
) -> None:
    with pytest.raises(ToolError) as gone:
        await sink.validate("okf-bundle:nowhere", "download")
    with pytest.raises(ToolError) as exc:
        await sink.validate("okf-bundle:.obsidian", "download")
    assert str(exc.value) == str(gone.value).replace("nowhere", ".obsidian")


@pytest.mark.parametrize(
    "ref", [".obsidian/plugins/evil/main.js", ".obsidian/x.md", "alias/x.md"]
)
async def test_an_upload_link_is_refused(sink: VaultTransferSink, ref: str) -> None:
    with _rejected(_CLOSED):
        await sink.validate(ref, "upload")


async def test_a_link_minted_before_a_path_closed_is_gone(
    sink: VaultTransferSink, vault: Vault
) -> None:
    from markdown_vault_mcp._transfer_contract import TransferResourceGoneError

    (vault.source_dir / "later.md").write_text("# L\n")
    handle = await sink.validate("later.md", "download")
    (vault.source_dir / "later.md").unlink()
    (vault.source_dir / "later.md").symlink_to(
        vault.source_dir / ".obsidian" / "workspace.md"
    )
    with pytest.raises(TransferResourceGoneError):
        await sink.read(handle)


@pytest.fixture
def titled_vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "titled"
    root.mkdir()
    v = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, required_frontmatter=["title"]),
    )
    v.index.build_index()
    yield v
    v.close()


def test_admission_runs_before_the_required_fields_guard(titled_vault: Vault) -> None:
    with pytest.raises(InvalidRequestError, match=_CLOSED):
        titled_vault.writer.write(".obsidian/x.md", "No title.\n")
    result = titled_vault.writer.write("./new//note.md", "No title.\n")
    assert result.missing_required_fields == ["title"]
    assert (titled_vault.source_dir / "new" / "note.md").is_file()
