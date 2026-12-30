"""No client route reads or changes a dot path (#2602)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from markdown_vault_mcp._path_policy import PathPolicy
from markdown_vault_mcp._transfer_sink import VaultTransferSink
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.exceptions import DocumentNotFoundError, InvalidRequestError
from markdown_vault_mcp.git.strategy import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.vault import Vault
from tests.conftest import wait_for_writer_drain

if TYPE_CHECKING:
    from collections.abc import Iterator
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


# --- the rule ----------------------------------------------------------------


@pytest.mark.small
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


@pytest.mark.small
@pytest.mark.parametrize("path", ["note.md", "sub/a.md", "a.b/c.md", "x..y.md", ""])
def test_a_plain_path_stays_open(path: str) -> None:
    assert not PathPolicy().closes(path)


@pytest.mark.small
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


@pytest.mark.small
def test_git_stays_closed_with_an_empty_list() -> None:
    policy = PathPolicy(no_access=[])
    assert policy.closes(".git/HEAD")
    assert not policy.closes(".obsidian/workspace.md")


@pytest.mark.small
@pytest.mark.parametrize("path", [".GIT/config", "sub/.Git/HEAD", ".gIt"])
def test_git_is_closed_in_any_case(path: str) -> None:
    # A case-insensitive file system reaches the real `.git` through any case.
    assert PathPolicy(no_access=[]).closes(path)


@pytest.mark.small
@pytest.mark.parametrize("path", ["private/x.md", "PRIVATE/x.md", "Private"])
def test_an_operator_pattern_matches_in_any_case(path: str) -> None:
    assert PathPolicy(no_access=["Private/**"]).closes(path)


@pytest.mark.small
@pytest.mark.parametrize(
    ("pattern", "path", "closed"),
    [
        ("[pq]rivate/**", "Private/x.md", True),
        ("[!pq]rivate/**", "Private/x.md", False),
        ("[a-c]x/**", "Bx/y.md", True),
        ("[q]x.md", "QX.md", True),
        # Each set ends at its own bracket.
        ("[ab]x[cd].md", "AXC.md", True),
        # A first "]" belongs to the set.
        ("[]q]x.md", "QX.md", True),
        ("[]q]x.md", "]x.md", True),
        ("[]]x.md", "]x.md", True),
        ("[!]q]x.md", "ax.md", True),
        ("[!]q]x.md", "]x.md", False),
        # A "-" at either end of a set is a member, not a range.
        ("[-q]x.md", "QX.md", True),
        ("[-q]x.md", "ax.md", False),
        ("[!-q]x.md", "ax.md", True),
        # Behind a "-", a "!" does not negate.
        ("[-!q]x.md", "QX.md", True),
        ("[q-]x.md", "QX.md", True),
        ("[q-]x.md", "-x.md", True),
        # A range from a capital to a small letter.
        ("[Z-a]x.md", "zx.md", True),
        # A "[" that nothing closes is an ordinary character.
        ("[]q.md", "[]Q.MD", True),
        # Without a "[" before it, "]" is an ordinary character.
        ("ab]x.md", "AB]X.md", True),
        # The "!" that negates a set is not a member of it.
        ("[!q]x.md", "!x.md", True),
        ("x?y.md", "XAY.md", True),
    ],
)
def test_bracket_patterns_match_in_any_case(
    pattern: str, path: str, closed: bool
) -> None:
    assert PathPolicy(no_access=[pattern]).closes(path) is closed


@pytest.mark.small
@pytest.mark.parametrize(
    "path",
    ["sub\\.hidden", "\\.obsidian", "secret\\x", "sub/.hidden", ".conventions.md"],
)
def test_a_write_to_a_closed_path_is_refused_also_with_backslashes(path: str) -> None:
    # The OKF folder tools fold a backslash to `/` after admission.
    policy = PathPolicy(no_access=[".*", "*/.*", "secret/**"])
    with pytest.raises(InvalidRequestError, match=_CLOSED) as exc:
        policy.admit_write(path)
    assert not isinstance(exc.value, DocumentNotFoundError)


@pytest.mark.small
def test_a_vault_inside_a_dot_folder_is_not_closed(absent_dir: Path) -> None:
    policy = PathPolicy(absent_dir / ".config" / "vault")
    assert not policy.closes("note.md")
    assert policy.closes(".obsidian/w.md")


# --- links, judged by where they really lead -------------------------------------


@pytest.fixture
def linked(tmp_path: Path) -> Path:
    """A folder tree with plain names that lead into a dot folder and out."""
    root = tmp_path / "vault"
    outside = tmp_path / ".elsewhere"
    for folder in (outside, root / ".obsidian", root / "sub" / "inner", root / "dest"):
        folder.mkdir(parents=True)
    for name, target in (
        ("alias", root / ".obsidian"),
        ("dest/inner", root / ".obsidian"),
        ("up", root),
        ("out", outside),
    ):
        (root / name).symlink_to(target, target_is_directory=True)
    return root


@pytest.mark.medium
@pytest.mark.parametrize(
    ("path", "closed"),
    [
        ("alias/workspace.md", True),
        ("alias/never-there.md", True),
        ("sub/a.md", False),
        # The vault root itself is open, also through a link.
        ("up", False),
        ("up/.obsidian/workspace.md", True),
        # Outside the vault, the route's own containment guard decides.
        ("out/x.md", False),
        ("bad\0name.md", False),
    ],
)
def test_a_link_is_judged_by_where_it_leads(
    linked: Path, path: str, closed: bool
) -> None:
    assert PathPolicy(linked).closes(path) is closed


@pytest.mark.medium
def test_a_backslash_does_not_hide_a_link_into_a_dot_folder(linked: Path) -> None:
    with pytest.raises(InvalidRequestError, match=_CLOSED):
        PathPolicy(linked).admit_write("alias\\plugins")


@pytest.mark.medium
@pytest.mark.parametrize("name", ["b.md", ".DS_Store"])
def test_a_moved_file_may_not_land_in_a_dot_folder_through_a_link(
    linked: Path, name: str
) -> None:
    (linked / "sub" / "inner" / name).write_bytes(b"x")
    policy = PathPolicy(linked)
    ends = [
        ("sub", "dest"),
        ("sub", f"{linked}/dest"),
        ("/sub", "dest"),
        ("sub", "/dest"),
    ]
    for old_dir, new_dir in ends:
        with pytest.raises(InvalidRequestError, match=r"^new_dir .* would put a moved"):
            policy.admit_folder_move(old_dir, new_dir)
    assert policy.admit_folder_move("sub", "moved") == ("sub", "moved")


@pytest.mark.medium
def test_a_folder_may_not_move_onto_a_link_into_a_dot_folder(linked: Path) -> None:
    with pytest.raises(InvalidRequestError, match=_CLOSED):
        PathPolicy(linked).admit_folder_move("sub", "dest/inner")


# --- what the vault serves around a dot path -------------------------------------


@pytest.mark.medium
def test_vault_history_never_names_a_dot_path(vault: Vault) -> None:
    (entry,) = vault.reader.get_history(None)
    assert entry.message == "seed"  # the commit itself still shows (a limit)
    assert sorted(entry.paths_changed) == ["note.md", "notes.md", "sub/a.md"]


@pytest.mark.medium
def test_folder_history_never_names_a_dot_path(vault: Vault) -> None:
    (vault.source_dir / "sub" / ".draft.md").write_text("# D\n")
    (vault.source_dir / "sub" / "b.md").write_text("# B\n")
    _git(vault.source_dir, "add", "-A")
    _git(vault.source_dir, "commit", "-qm", "second")
    latest = vault.reader.get_history("sub")[0]
    assert latest.paths_changed == ["sub/b.md"]


@pytest.mark.medium
def test_a_folder_carries_its_dot_files_along(vault: Vault) -> None:
    dot_files = (".hidden/x.md", ".DS_Store", ".conventions.md")
    for name in dot_files:
        hidden = vault.source_dir / "sub" / name
        hidden.parent.mkdir(exist_ok=True)
        hidden.write_bytes(b"kept as is\n")
    vault.writer.move_folder("sub", "moved")
    wait_for_writer_drain(vault)
    for name in dot_files:
        assert (vault.source_dir / "moved" / name).read_bytes() == b"kept as is\n"
    assert (vault.source_dir / "moved" / "a.md").exists()
    assert not (vault.source_dir / "sub").exists()


# --- server-internal reads are not client routes --------------------------------


@pytest.mark.medium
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


@pytest.fixture
def sink(vault: Vault) -> VaultTransferSink:
    config = ProjectConfig(source_dir=vault.source_dir, read_only=False, okf_mode="on")
    return VaultTransferSink(config, vault_provider=lambda: vault)


@pytest.mark.medium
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


@pytest.mark.medium
def test_admission_runs_before_the_required_fields_guard(titled_vault: Vault) -> None:
    with pytest.raises(InvalidRequestError, match=_CLOSED):
        titled_vault.writer.write(".obsidian/x.md", "No title.\n")
    result = titled_vault.writer.write("./new//note.md", "No title.\n")
    assert result.missing_required_fields == ["title"]
    assert (titled_vault.source_dir / "new" / "note.md").is_file()
