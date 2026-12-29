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
    from collections.abc import Callable
    from pathlib import Path

# Anchored at the vault root, so it cannot match a system path above it.
_NO_ACCESS = ["secret/**"]


def _build(root: Path) -> Vault:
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


def _replace(folder: str) -> ReplaceRequest:
    return ReplaceRequest(pattern="hello", replacement="bye", folders=(folder,))


# Each takes the folder as spelled. The reads come first: a generated index
# changes what they answer.
_ROUTES: dict[str, Callable[[Vault, str], Any]] = {
    "okf_navigation": lambda v, f: v.reader.okf_navigation(f),
    "list_served_content": lambda v, f: v.reader.list_served_content(folder=f),
    "okf_generate_index": lambda v, f: v.writer.okf_generate_index(folder=f),
    "okf_seed_log": lambda v, f: v.writer.okf_seed_log(folder=f),
    "okf_convert_links": lambda v, f: v.writer.okf_convert_links(folder=f),
    "replace preview": lambda v, f: v.writer.preview_replace(_replace(f)),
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


@pytest.mark.medium
def test_an_absolute_folder_answers_as_the_relative_one(tmp_path: Path) -> None:
    # Two vaults, because some of the routes write: each runs all of them.
    answers: dict[str, dict[str, object]] = {}
    for spelling in ("relative", "absolute"):
        v = _build(tmp_path / spelling)
        try:
            before = _folders(v)
            folder = "open" if spelling == "relative" else _absolute(v, "open")
            answers[spelling] = {
                route: _answer(lambda v=v, r=route, f=folder: _ROUTES[r](v, f))
                for route in _ROUTES
            }
            created = _folders(v) - before
        finally:
            v.close()
        assert created
        assert all(path.startswith("open/") for path in created), created
    assert answers["absolute"] == answers["relative"]


@pytest.mark.medium
def test_an_absolute_closed_folder_answers_as_the_relative_one(tmp_path: Path) -> None:
    v = _build(tmp_path / "vault")
    try:
        before = _folders(v)
        relative, absolute = (
            {r: _answer(lambda r=r, f=folder: _ROUTES[r](v, f)) for r in _ROUTES}
            for folder in ("secret", _absolute(v, "secret"))
        )
        assert _folders(v) == before
    finally:
        v.close()
    assert absolute == relative
