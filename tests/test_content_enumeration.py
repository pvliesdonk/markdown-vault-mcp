"""The file store lists the content the server serves (#1442).

Content is notes and attachments. What the server does not serve is not
there (#2602), and vault metadata (the conventions files, the templates
folder) is never content (storage north star, "Content and metadata").
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, cast

import pytest

from markdown_vault_core._path_policy import PathPolicy
from markdown_vault_core.hashing import compute_file_hash
from markdown_vault_core.interfaces import ContentEnumerator
from markdown_vault_core.source_probe import FileContentEnumerator
from markdown_vault_core.types import ContentEntry

if TYPE_CHECKING:
    from pathlib import Path


def _write(root: Path, rel: str, text: str = "# Note\n") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _paths(enumerator: FileContentEnumerator) -> list[str]:
    return [entry.path for entry in enumerator.list_content().entries]


@pytest.mark.medium
def test_notes_and_attachments_are_listed_with_their_size(tmp_path: Path) -> None:
    _write(tmp_path, "b.md", "# B\n")
    _write(tmp_path, "sub/a.md", "# Sub A\n")
    (tmp_path / "img.png").write_bytes(b"\x89PNG")
    _write(tmp_path, "Makefile", "all:\n")
    _write(tmp_path, "SHOUT.MD", "# not a note\n")

    listing = FileContentEnumerator(tmp_path).list_content()

    assert listing.complete
    assert listing.entries == (
        ContentEntry("b.md", "note", 4),
        ContentEntry("img.png", "attachment", 4),
        ContentEntry("sub/a.md", "note", 8),
    )


@pytest.mark.medium
def test_content_versions_are_given_on_request(tmp_path: Path) -> None:
    note = _write(tmp_path, "a.md")

    (entry,) = FileContentEnumerator(tmp_path).list_content(versions=True).entries

    assert entry.version == compute_file_hash(note)


@pytest.mark.medium
def test_what_the_server_does_not_serve_is_not_listed(tmp_path: Path) -> None:
    _write(tmp_path, "open.md")
    _write(tmp_path, ".obsidian/workspace.md")
    _write(tmp_path, ".git/notes.md")
    _write(tmp_path, ".claude/memory.md")
    _write(tmp_path, "private/secret.md")
    (tmp_path / "linked.md").symlink_to(tmp_path / "private" / "secret.md")
    policy = PathPolicy(tmp_path, no_access=[".obsidian/**", "private/**"])

    listed = _paths(FileContentEnumerator(tmp_path, policy=policy))

    assert listed == [".claude/memory.md", "open.md"]


@pytest.mark.medium
def test_the_default_bound_closes_every_dot_path(tmp_path: Path) -> None:
    _write(tmp_path, "open.md")
    _write(tmp_path, ".claude/memory.md")
    _write(tmp_path, "sub/.draft.md")

    assert _paths(FileContentEnumerator(tmp_path)) == ["open.md"]


@pytest.mark.medium
def test_folder_links_are_followed_as_the_index_walk_follows_them(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "private/secret.md")
    _write(tmp_path, "real/n.md")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "in").symlink_to(tmp_path / "private", True)
    (tmp_path / "notes" / "real").symlink_to(tmp_path / "real", True)
    policy = PathPolicy(tmp_path, no_access=["private/**"])

    listed = _paths(FileContentEnumerator(tmp_path, policy=policy))

    # Never into the unserved folder; into a served one on 3.13+ only.
    followed = ["notes/real/n.md"] if sys.version_info >= (3, 13) else []
    assert listed == [*followed, "real/n.md"]


@pytest.mark.medium
def test_a_link_to_a_served_note_is_listed_as_the_note_it_names(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "real.md", "# Real\n")
    (tmp_path / "link.md").symlink_to(tmp_path / "real.md")

    listing = FileContentEnumerator(tmp_path).list_content()

    assert listing.entries == (
        ContentEntry("link.md", "note", 7),
        ContentEntry("real.md", "note", 7),
    )


@pytest.mark.medium
def test_a_dangling_link_or_a_non_file_is_not_content(tmp_path: Path) -> None:
    _write(tmp_path, "a.md")
    (tmp_path / "gone.md").symlink_to(tmp_path / "missing.md")
    os.mkfifo(tmp_path / "pipe.md")

    assert _paths(FileContentEnumerator(tmp_path)) == ["a.md"]


@pytest.mark.medium
@pytest.mark.parametrize(
    ("conventions_file", "metadata"),
    [
        (".conventions.md", ["_conventions.md", "sub/_conventions.md"]),
        ("AGENTS.md", ["AGENTS.md", "sub/AGENTS.md"]),
    ],
)
def test_conventions_files_are_metadata_not_content(
    tmp_path: Path, conventions_file: str, metadata: list[str]
) -> None:
    _write(tmp_path, "sub/note.md")
    for rel in metadata:
        _write(tmp_path, rel, "Write in English.\n")

    enumerator = FileContentEnumerator(tmp_path, conventions_file=conventions_file)

    assert _paths(enumerator) == ["sub/note.md"]


@pytest.mark.medium
def test_without_conventions_a_conventions_name_is_content(tmp_path: Path) -> None:
    _write(tmp_path, "_conventions.md")

    enumerator = FileContentEnumerator(tmp_path, conventions_file=None)

    assert _paths(enumerator) == ["_conventions.md"]


@pytest.mark.medium
def test_the_templates_folder_is_metadata_not_content(tmp_path: Path) -> None:
    _write(tmp_path, "meta/tpl/daily.md")
    (tmp_path / "meta" / "tpl" / "logo.png").write_bytes(b"png")
    _write(tmp_path, "meta/tpl-notes.md")
    _write(tmp_path, "meta/tplx/n.md")

    enumerator = FileContentEnumerator(tmp_path, templates_folder="meta/tpl")

    assert _paths(enumerator) == ["meta/tpl-notes.md", "meta/tplx/n.md"]


@pytest.mark.medium
def test_the_attachment_allowlist_decides_what_an_attachment_is(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.png").write_bytes(b"png")
    (tmp_path / "b.pdf").write_bytes(b"pdf")

    enumerator = FileContentEnumerator(tmp_path, attachment_extensions=["pdf"])

    assert _paths(enumerator) == ["b.pdf"]


@pytest.mark.medium
@pytest.mark.parametrize("make", ["missing", "empty", "file"])
def test_a_root_that_holds_nothing_is_an_incomplete_walk(
    tmp_path: Path, make: str
) -> None:
    root = tmp_path / "vault"
    if make == "empty":
        root.mkdir()
    elif make == "file":
        root.write_text("not a folder")

    listing = FileContentEnumerator(root).list_content()

    assert listing.entries == ()
    assert not listing.complete


@pytest.mark.medium
@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any folder")
def test_an_unreadable_folder_makes_the_walk_incomplete(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _write(tmp_path, "a.md")
    shut = tmp_path / "shut"
    _write(shut, "b.md")
    shut.chmod(0)
    try:
        listing = FileContentEnumerator(tmp_path).list_content()
    finally:
        shut.chmod(0o755)

    assert [entry.path for entry in listing.entries] == ["a.md"]
    assert not listing.complete
    assert any(r.msg.startswith("content_walk_dir_unreadable") for r in caplog.records)


@pytest.mark.medium
@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root stats anything"
)
def test_a_file_seen_but_unreadable_is_listed_without_size_or_version(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "locked/a.md")
    locked = tmp_path / "locked"
    locked.chmod(0o444)  # names are listed, every stat inside is refused
    try:
        listing = FileContentEnumerator(tmp_path).list_content(versions=True)
    finally:
        locked.chmod(0o755)

    assert listing.entries == (ContentEntry("locked/a.md", "note", None, None),)
    assert listing.complete


@pytest.mark.medium
def test_a_file_that_cannot_be_read_has_no_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import markdown_vault_core.source_probe as source_probe

    _write(tmp_path, "a.md")

    def refuse(path: Path) -> str:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(source_probe, "compute_file_hash", refuse)

    (entry,) = FileContentEnumerator(tmp_path).list_content(versions=True).entries

    assert entry == ContentEntry("a.md", "note", 7, None)


@pytest.mark.medium
def test_a_link_to_vault_metadata_is_not_content(tmp_path: Path) -> None:
    _write(tmp_path, "_templates/daily.md")
    _write(tmp_path, "_conventions.md", "Write in English.\n")
    _write(tmp_path, "notes/real.md")
    (tmp_path / "notes" / "daily.md").symlink_to(tmp_path / "_templates" / "daily.md")
    (tmp_path / "notes" / "rules.md").symlink_to(tmp_path / "_conventions.md")
    (tmp_path / "notes" / "tpl").symlink_to(tmp_path / "_templates", True)

    enumerator = FileContentEnumerator(tmp_path, templates_folder="_templates")

    assert _paths(enumerator) == ["notes/real.md"]


@pytest.mark.medium
def test_an_entry_carries_its_modification_time(tmp_path: Path) -> None:
    note = _write(tmp_path, "a.md")
    os.utime(note, (1_700_000_000, 1_700_000_000))

    (entry,) = FileContentEnumerator(tmp_path).list_content().entries

    assert entry.modified_at == 1_700_000_000
    assert entry == ContentEntry("a.md", "note", entry.size)


@pytest.mark.medium
def test_serves_answers_for_a_path_without_listing_it(tmp_path: Path) -> None:
    _write(tmp_path, "_templates/daily.md")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "tpl").symlink_to(tmp_path / "_templates", True)
    policy = PathPolicy(tmp_path, no_access=["private/**"])
    enumerator = FileContentEnumerator(
        tmp_path, policy=policy, templates_folder="_templates"
    )

    assert enumerator.serves("gone/note.md")
    assert enumerator.serves("img.png")
    assert not enumerator.serves("Makefile")
    assert not enumerator.serves("private/secret.md")
    assert not enumerator.serves(".git/notes.md")
    assert not enumerator.serves("_templates/daily.md")
    assert not enumerator.serves("notes/tpl/daily.md")
    assert not enumerator.serves("sub/.conventions.md")


@pytest.mark.small
def test_the_file_store_meets_the_content_contract(absent_dir: Path) -> None:
    assert isinstance(FileContentEnumerator(absent_dir), ContentEnumerator)


def _tree(root: Path) -> None:
    """A vault with links, closed paths and metadata at several depths."""
    for rel in (
        "a/one.md",
        "a/b/two.md",
        "a/b/pic.png",
        "a/.hidden/x.md",
        "private/secret.md",
        "_templates/daily.md",
        "c/three.md",
    ):
        _write(root, rel)
    (root / "a" / "b" / "_conventions.md").write_text("rules\n", encoding="utf-8")
    (root / "linked").symlink_to(root / "a", True)
    (root / "c" / "tpl").symlink_to(root / "_templates", True)
    (root / "c" / "out").symlink_to(root / "private", True)
    (root / "c" / "two.md").symlink_to(root / "a" / "b" / "two.md")


def _enumerator(root: Path) -> FileContentEnumerator:
    return FileContentEnumerator(
        root,
        policy=PathPolicy(root, no_access=[".*", "private/**"]),
        templates_folder="_templates",
    )


@pytest.mark.medium
@pytest.mark.parametrize(
    "folder",
    [
        "a",
        "a/b",
        "c",
        "linked",
        "linked/b",
        "a/.hidden",
        "private",
        "_templates",
        "c/tpl",
        "c/out",
        "missing",
        "a/one.md",
        "A",
    ],
)
def test_a_folder_walk_lists_what_the_whole_walk_lists_there(
    tmp_path: Path, folder: str
) -> None:
    _tree(tmp_path)
    enumerator = _enumerator(tmp_path)
    whole = enumerator.list_content()

    scoped = enumerator.list_content(folder=folder)

    assert scoped.entries == tuple(
        e for e in whole.entries if e.path.startswith(f"{folder}/")
    )
    assert scoped.complete


@pytest.mark.medium
def test_a_folder_walk_takes_any_spelling_of_the_folder(tmp_path: Path) -> None:
    _tree(tmp_path)
    enumerator = _enumerator(tmp_path)

    assert enumerator.list_content(folder="/a/b/") == enumerator.list_content(
        folder="a/b"
    )
    assert enumerator.list_content(folder="") == enumerator.list_content()


@pytest.mark.medium
@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads anything"
)
def test_a_folder_walk_through_an_unreadable_folder_is_incomplete(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "top.md")
    _write(tmp_path, "locked/inner/a.md")
    (tmp_path / "locked").chmod(0o311)  # enterable, not listable
    try:
        listing = FileContentEnumerator(tmp_path).list_content(folder="locked/inner")
    finally:
        (tmp_path / "locked").chmod(0o755)

    assert listing.entries == ()
    assert not listing.complete


@pytest.mark.medium
def test_only_links_are_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import markdown_vault_core.source_probe as source_probe

    _tree(tmp_path)
    resolved: list[str] = []
    real = source_probe.real_vault_path

    def counting(source_dir: Path, path: str) -> str | None:
        resolved.append(path)
        return real(source_dir, path)

    monkeypatch.setattr(source_probe, "real_vault_path", counting)
    _enumerator(tmp_path).list_content()

    assert sorted(resolved) == ["c/out", "c/tpl", "c/two.md", "linked"]


@pytest.mark.medium
@pytest.mark.skipif(
    sys.version_info < (3, 13), reason="the walk follows folder links from 3.13"
)
def test_a_folder_link_out_of_the_vault_is_judged_by_its_spelling(
    tmp_path: Path,
) -> None:
    vault = tmp_path / "vault"
    _write(vault, "in.md")
    _write(tmp_path / "outside", "note.md")
    _write(tmp_path / "outside", ".hidden.md")
    (vault / "ext").symlink_to(tmp_path / "outside", True)
    enumerator = FileContentEnumerator(vault)

    whole = [e.path for e in enumerator.list_content().entries]

    assert whole == ["ext/note.md", "in.md"]
    assert [e.path for e in enumerator.list_content(folder="ext").entries] == [
        "ext/note.md"
    ]


@pytest.mark.small
def test_a_refused_entry_check_is_treated_as_a_link_and_a_file() -> None:
    from markdown_vault_core.source_probe import _is_folder, _is_link

    class _Refusing:
        name = "x"

        def is_symlink(self) -> bool:
            raise PermissionError(13, "Permission denied")

        def is_dir(self) -> bool:
            raise PermissionError(13, "Permission denied")

    entry = cast("os.DirEntry[str]", _Refusing())
    assert _is_link(entry) is True
    assert _is_folder(entry) is False
