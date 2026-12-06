"""A folder argument spelled as the vault's absolute path names that folder (#2700).

The note routes resolve ``<root>/open/x.md`` to ``open/x.md``; a route that
takes a folder answers ``<root>/open`` as it answers ``open``, and never
creates a folder tree spelling the vault's own location.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.exceptions import DocumentNotFoundError, InvalidRequestError
from markdown_vault_mcp.managers.text_replace import ReplaceRequest
from markdown_vault_mcp.vault import Vault

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

# Anchored at the vault root, so it cannot match a system path above it.
_NO_ACCESS = ["secret/**"]


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
    for folder in ("open", "secret"):
        (root / folder).mkdir(parents=True)
        (root / folder / "x.md").write_text(
            "---\ntype: Note\n---\n# X\n\nhello [[y]]\n", encoding="utf-8"
        )
        (root / folder / "y.md").write_text("# Y\n", encoding="utf-8")
    v = Vault(
        source_dir=root,
        settings=VaultSettings(
            no_access_patterns=_NO_ACCESS,
            read_only=False,
            write_protect_existing=False,
            okf_mode="on",
        ),
    )
    v.index.build_index()
    try:
        yield v
    finally:
        v.close()


def _replace(folder: str) -> ReplaceRequest:
    return ReplaceRequest(pattern="hello", replacement="bye", folders=(folder,))


# Each takes the folder as spelled.
_ROUTES: dict[str, Callable[[Vault, str], Any]] = {
    "okf_generate_index": lambda v, f: v.writer.okf_generate_index(folder=f),
    "okf_seed_log": lambda v, f: v.writer.okf_seed_log(folder=f),
    "okf_convert_links": lambda v, f: v.writer.okf_convert_links(folder=f),
    "replace preview": lambda v, f: v.writer.preview_replace(_replace(f)),
    "okf_navigation": lambda v, f: v.reader.okf_navigation(f),
    "list_served_content": lambda v, f: v.reader.list_served_content(folder=f),
}


def _answer(call: Callable[[], Any]) -> object:
    try:
        return call()
    except (InvalidRequestError, DocumentNotFoundError) as exc:
        return f"{type(exc).__name__}: {exc}"


def _absolute(v: Vault, folder: str) -> str:
    return f"{v.source_dir.absolute().as_posix()}/{folder}"


def _folders(v: Vault) -> set[str]:
    return {p.relative_to(v.source_dir).as_posix() for p in v.source_dir.rglob("*")}


@pytest.mark.parametrize("route", sorted(_ROUTES))
def test_an_absolute_folder_answers_as_the_relative_one(
    tmp_path: Path, route: str
) -> None:
    answers = []
    for spelling in ("relative", "absolute"):
        root = tmp_path / spelling
        root.mkdir()
        v = _build(root)
        try:
            before = _folders(v)
            folder = "open" if spelling == "relative" else _absolute(v, "open")
            answers.append(_answer(lambda v=v, f=folder: _ROUTES[route](v, f)))
            created = _folders(v) - before
            assert not any(not p.startswith("open/") for p in created), created
        finally:
            v.close()
    assert answers[0] == answers[1]


@pytest.mark.parametrize("route", sorted(_ROUTES))
def test_an_absolute_closed_folder_answers_as_the_relative_one(
    vault: Vault, route: str
) -> None:
    before = _folders(vault)
    relative = _answer(lambda: _ROUTES[route](vault, "secret"))
    absolute = _answer(lambda: _ROUTES[route](vault, _absolute(vault, "secret")))
    assert relative == absolute
    assert _folders(vault) == before


def _build(parent: Path) -> Vault:
    root = parent / "vault"
    for folder in ("open", "secret"):
        (root / folder).mkdir(parents=True)
        (root / folder / "x.md").write_text(
            "---\ntype: Note\n---\n# X\n\nhello [[y]]\n", encoding="utf-8"
        )
        (root / folder / "y.md").write_text("# Y\n", encoding="utf-8")
    v = Vault(
        source_dir=root,
        settings=VaultSettings(
            no_access_patterns=_NO_ACCESS,
            read_only=False,
            write_protect_existing=False,
            okf_mode="on",
        ),
    )
    v.index.build_index()
    return v
