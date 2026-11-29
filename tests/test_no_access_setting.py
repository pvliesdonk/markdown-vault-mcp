"""The operator decides what the server serves: MARKDOWN_VAULT_MCP_NO_ACCESS (#2602)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.exceptions import ConfigurationError, InvalidRequestError
from markdown_vault_mcp.vault import Vault

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

#: The #828 deployment: a vault at $HOME that serves `.claude/` memory notes.
_HOME_LIST = (".git/**", ".obsidian/**", ".trash/**", "private/**")


def test_the_env_var_sets_the_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_NO_ACCESS", ", ".join(_HOME_LIST))
    config = ProjectConfig.from_env()
    assert config.no_access == _HOME_LIST
    settings = VaultSettings.from_project_config(config)
    assert tuple(settings.no_access_patterns or ()) == _HOME_LIST


def test_unset_keeps_the_default() -> None:
    assert ProjectConfig().no_access is None
    assert VaultSettings().no_access_patterns is None


def test_a_bare_string_is_refused() -> None:
    with pytest.raises(ConfigurationError, match="no_access"):
        ProjectConfig(no_access="private/**")  # type: ignore[arg-type]


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "home"
    memory = root / ".claude" / "projects" / "x" / "memory"
    memory.mkdir(parents=True)
    (memory / "n.md").write_text("# Memory\n\nremembered\n")
    (root / ".obsidian").mkdir()
    (root / ".obsidian" / "workspace.md").write_text("# W\n")
    (root / "private").mkdir()
    (root / "private" / "secret.md").write_text("# S\n")
    (root / "notes").mkdir()
    (root / "notes" / "a.md").write_text("# A\n")
    (root / "notes" / "in").symlink_to(root / "private", target_is_directory=True)
    col = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, no_access_patterns=_HOME_LIST),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


def test_a_served_dot_path_is_read_and_written(home: Vault) -> None:
    assert home.reader.read(".claude/projects/x/memory/n.md") is not None
    home.writer.write(".claude/projects/x/memory/new.md", "# New\n")
    assert (home.source_dir / ".claude/projects/x/memory/new.md").exists()


def test_a_listed_path_is_not_served(home: Vault) -> None:
    assert home.reader.read(".obsidian/workspace.md") is None
    assert home.reader.read("private/secret.md") is None
    assert home.reader.read("notes/in/secret.md") is None
    with pytest.raises(InvalidRequestError, match="closed to clients") as exc:
        home.writer.write("notes/in/new.md", "# N\n")
    assert "private" not in str(exc.value).replace("notes/in/new.md", "")


def test_git_stays_closed_whatever_the_list(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "notes.md").write_text("# G\n")
    col = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, no_access_patterns=[]),
    )
    try:
        assert col.reader.read(".git/notes.md") is None
        with pytest.raises(InvalidRequestError, match="closed to clients"):
            col.writer.write(".git/x.md", "# X\n")
    finally:
        col.close()


@pytest.fixture
def cased(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "config").write_text("[core]\n")
    (root / "sub" / ".git").mkdir(parents=True)
    (root / "sub" / ".git" / "HEAD").write_text("ref\n")
    (root / "private").mkdir()
    (root / "private" / "x.md").write_text("# X\n")
    col = Vault(
        source_dir=root,
        settings=VaultSettings(
            read_only=False,
            no_access_patterns=["Private/**"],
            attachment_extensions=["*"],
        ),
    )
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


@pytest.mark.parametrize("path", [".GIT/config", "sub/.Git/HEAD"])
def test_git_in_another_case_is_not_served(cased: Vault, path: str) -> None:
    # A case-insensitive file system reaches the real `.git` this way.
    from markdown_vault_mcp.exceptions import DocumentNotFoundError

    with pytest.raises(DocumentNotFoundError):
        cased.reader.read_attachment(path)
    with pytest.raises(InvalidRequestError, match="closed to clients"):
        cased.writer.write_attachment(path, b"x")


def test_an_operator_pattern_closes_in_any_case(cased: Vault) -> None:
    assert cased.reader.read("private/x.md") is None
    assert cased.reader.read("PRIVATE/x.md") is None
    with pytest.raises(InvalidRequestError, match="closed to clients"):
        cased.writer.write("private/y.md", "# Y\n")


def _listed(vault: Vault) -> set[str]:
    return {doc.path for doc in vault.reader.list_documents(include_attachments=True)}


def test_the_index_serves_what_the_list_leaves_open(home: Vault) -> None:
    # The #828 case: `.claude/` memory notes are indexed and searchable.
    assert _listed(home) == {".claude/projects/x/memory/n.md", "notes/a.md"}
    hits = {hit.path for hit in home.reader.search("remembered", mode="keyword")}
    assert hits == {".claude/projects/x/memory/n.md"}


def test_a_link_into_a_listed_folder_is_never_indexed(home: Vault) -> None:
    (home.source_dir / "private" / "later.md").write_text("# L\n")
    home.index.reindex()
    assert not any("secret" in p or "later" in p for p in _listed(home))


def test_replace_covers_served_dot_paths_but_no_link_into_a_closed_one(
    home: Vault,
) -> None:
    from markdown_vault_mcp.managers.text_replace import ReplaceRequest

    (home.source_dir / "notes" / "b.md").write_text("# B\n\nremembered\n")
    (home.source_dir / "private" / "secret.md").write_text("# S\n\nremembered\n")
    covered = home.writer.preview_replace(
        ReplaceRequest(pattern="remembered", folders=("", "notes"))
    )
    assert sorted(n.path for n in covered.notes) == [
        ".claude/projects/x/memory/n.md",
        "notes/b.md",
    ]


def test_the_index_closes_in_any_case(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    for folder in (".GIT", "sub/.Git", "private", "PRIVATE", "notes"):
        (root / folder).mkdir(parents=True)
        (root / folder / "n.md").write_text("# N\n\nword\n")
    col = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, no_access_patterns=["Private/**"]),
    )
    try:
        col.index.build_index()
        assert _listed(col) == {"notes/n.md"}
        assert {h.path for h in col.reader.search("word", mode="keyword")} == {
            "notes/n.md"
        }
    finally:
        col.close()


def test_the_watcher_watches_what_the_list_leaves_open(home: Vault) -> None:
    from markdown_vault_mcp._file_watcher import _derive_watch_roots
    from markdown_vault_mcp._path_policy import closed_patterns
    from markdown_vault_mcp.utils.fs import ClosedPattern

    root = home.source_dir
    (root / ".git").mkdir()
    (root / "obs").symlink_to(root / ".obsidian", target_is_directory=True)
    closed = [ClosedPattern(p) for p in closed_patterns(_HOME_LIST)]
    roots = {r.path.name for r in _derive_watch_roots(root, closed) if r.recursive}
    # `.claude` is watched again (#828); `.obsidian`, `private`, `.git` and a
    # link into `.obsidian` are not.
    assert roots == {".claude", "notes"}


async def test_the_server_hands_the_list_to_the_watcher(tmp_path: Path) -> None:
    from unittest.mock import patch

    from fastmcp import Client

    from markdown_vault_mcp._file_watcher import VaultFileWatcher
    from tests.server_factory import make_server

    (tmp_path / "note.md").write_text("# n\n")
    config = ProjectConfig(source_dir=tmp_path, read_only=False, no_access=_HOME_LIST)
    with (
        patch.object(VaultFileWatcher, "start", autospec=True) as start,
        patch.object(VaultFileWatcher, "stop"),
    ):
        async with Client(make_server(transport="stdio", config=config)):
            pass
    from markdown_vault_mcp._path_policy import closed_patterns

    watcher = start.call_args.args[0]
    assert set(closed_patterns(_HOME_LIST)) <= set(watcher._exclude_patterns)
    assert ".*" not in watcher._exclude_patterns


async def test_the_watcher_shares_the_index_exclusion(tmp_path: Path) -> None:
    from unittest.mock import patch

    from fastmcp import Client

    from markdown_vault_mcp._file_watcher import VaultFileWatcher
    from tests.server_factory import make_server

    (tmp_path / "note.md").write_text("# n\n")
    config = ProjectConfig(
        source_dir=tmp_path,
        read_only=False,
        index_exclude=["drafts/**"],
        conventions_file="house-rules.md",
    )
    with (
        patch.object(VaultFileWatcher, "start", autospec=True) as start,
        patch.object(VaultFileWatcher, "stop"),
    ):
        async with Client(make_server(transport="stdio", config=config)):
            pass
    patterns = start.call_args.args[0]._exclude_patterns
    # The configured pattern and the conventions-file derivation the index uses.
    assert {"drafts/**", "house-rules.md", "**/house-rules.md"} <= set(patterns)


def test_the_watcher_closes_in_any_case(tmp_path: Path) -> None:
    from markdown_vault_mcp._file_watcher import _derive_watch_roots
    from markdown_vault_mcp._path_policy import closed_patterns
    from markdown_vault_mcp.utils.fs import ClosedPattern

    for name in (".GIT", "PRIVATE", ".claude", "notes"):
        (tmp_path / name).mkdir()
    closed = [ClosedPattern(p) for p in closed_patterns(["Private/**"])]
    roots = {r.path.name for r in _derive_watch_roots(tmp_path, closed) if r.recursive}
    assert roots == {".claude", "notes"}
