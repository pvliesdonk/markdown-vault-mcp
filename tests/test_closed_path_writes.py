"""A write route refuses a closed path by any spelling that reaches it (#2697).

``PathPolicy`` decides which path is closed (``tests/test_path_policy.py``);
each route is checked once here for asking it.
"""

from __future__ import annotations

import asyncio
import inspect
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from markdown_vault_core._path_policy import PathPolicy
from markdown_vault_core.exceptions import DocumentNotFoundError, InvalidRequestError
from markdown_vault_core.facets.writer import WriterFacet
from markdown_vault_core.managers.text_replace import ReplaceRequest
from markdown_vault_core.vault import Vault
from markdown_vault_core.vault_settings import VaultSettings
from markdown_vault_mcp._transfer_sink import VaultTransferSink
from markdown_vault_mcp.config import ProjectConfig

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

# Anchored at the vault root, so it can only match below it: a dot pattern
# would also close the stripped absolute spelling of a vault under a dot path.
_NO_ACCESS = ["secret/**"]
_CLOSED = "is closed to clients"
# How the folder is spelled: vault-relative, as the vault's own absolute path,
# or with a backslash, which the OKF folder tools fold to `/` after admission.
_SPELLINGS = ("relative", "absolute", "backslash")


def _build(root: Path) -> Vault:
    for folder in ("open", "secret"):
        (root / folder).mkdir(parents=True)
        (root / folder / "x.md").write_text("# X\n\nhello\n", encoding="utf-8")
        (root / folder / "a.png").write_bytes(b"png")
        (root / folder / "log.md").write_text("# Log\n", encoding="utf-8")
    v = Vault(
        source_dir=root,
        settings=VaultSettings(
            no_access_patterns=_NO_ACCESS,
            read_only=False,
            write_protect_existing=False,
            attachment_extensions=["png"],
        ),
    )
    v.index.build_index()
    return v


@pytest.fixture(scope="module")
def vault(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Vault]:
    """A built vault, shared by the module: every write under test is refused."""
    v = _build(tmp_path_factory.mktemp("closed_writes") / "vault")
    try:
        yield v
    finally:
        v.close()


def _upload(v: Vault, path: str) -> str:
    sink = VaultTransferSink(
        ProjectConfig(source_dir=v.source_dir, read_only=False),
        vault_provider=lambda: v,
    )
    return asyncio.run(sink.validate(path, "upload"))


def _replace(
    paths: tuple[str, ...] = (), folders: tuple[str, ...] = ()
) -> ReplaceRequest:
    return ReplaceRequest(
        pattern="hello", replacement="bye", paths=paths, folders=folders
    )


# Each takes the closed folder as spelled, relative or absolute. A facet
# route's name starts with the method it calls.
_WRITES: dict[str, Callable[[Vault, str], Any]] = {
    "write": lambda v, f: v.writer.write(f"{f}/y.md", "# Y\n"),
    "edit": lambda v, f: v.writer.edit(f"{f}/x.md", "hello", "bye"),
    "append": lambda v, f: v.writer.append(f"{f}/x.md", "more\n"),
    "delete": lambda v, f: v.writer.delete(f"{f}/x.md"),
    "rename, source": lambda v, f: v.writer.rename(f"{f}/x.md", "z.md"),
    "rename, target": lambda v, f: v.writer.rename("open/x.md", f"{f}/z.md"),
    "write_attachment": lambda v, f: v.writer.write_attachment(f"{f}/b.png", b"y"),
    "move_folder, source": lambda v, f: v.writer.move_folder(f, "moved"),
    "move_folder, target": lambda v, f: v.writer.move_folder("open", f"{f}/inner"),
    "preview_replace, paths": lambda v, f: v.writer.preview_replace(
        _replace(paths=(f"{f}/x.md",))
    ),
    "apply_replace, paths": lambda v, f: v.writer.apply_replace(
        _replace(paths=(f"{f}/x.md",)), "plan"
    ),
    "preview_replace, folders": lambda v, f: v.writer.preview_replace(
        _replace(folders=(f,))
    ),
    "okf_apply_log_repair": lambda v, f: v.writer.okf_apply_log_repair(
        f"{f}/log.md", etag="x"
    ),
    "okf_record_review": lambda v, f: v.writer.okf_record_review(
        f"{f}/x.md", etag="x", reviewer="alice"
    ),
    "okf_convert_links": lambda v, f: v.writer.okf_convert_links(folder=f),
    "okf_generate_index": lambda v, f: v.writer.okf_generate_index(folder=f),
    "okf_seed_log": lambda v, f: v.writer.okf_seed_log(folder=f),
    "check_target, note": lambda v, f: v.writer.check_target(f"{f}/y.md"),
    "check_target, attachment": lambda v, f: v.writer.check_target(f"{f}/b.png"),
    "upload link": lambda v, f: _upload(v, f"{f}/u.md"),
}


# The route that is not a method of the writer facet.
_OUTSIDE_THE_FACET = {"upload link"}
# Parameters that carry a client's path.
_PATH_PARAMETERS = {
    "path",
    "folder",
    "request",
    "old_path",
    "new_path",
    "old_dir",
    "new_dir",
}
# The first only reads (tests/test_closed_path_answers.py); the second takes a
# path that is already admitted.
_NOT_A_WRITE = {"okf_preview_log_repair", "refuse_generated_listing"}


@pytest.mark.small
def test_every_write_route_that_takes_a_path_is_listed() -> None:
    takes_a_path = {
        name
        for name, method in inspect.getmembers(WriterFacet, inspect.isfunction)
        if not name.startswith("_")
        and _PATH_PARAMETERS & set(inspect.signature(method).parameters)
    }
    listed = {name.split(",")[0] for name in _WRITES} - _OUTSIDE_THE_FACET
    assert listed == takes_a_path - _NOT_A_WRITE


def _tree(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.mark.medium
@pytest.mark.parametrize("spelling", _SPELLINGS)
@pytest.mark.parametrize("route", _WRITES)
def test_a_closed_path_is_refused_by_any_spelling(
    vault: Vault, route: str, spelling: str
) -> None:
    root = vault.source_dir
    before = _tree(root)
    folder = {
        "relative": "secret",
        "absolute": f"{root}/secret",
        "backslash": "\\secret",
    }[spelling]
    with pytest.raises((InvalidRequestError, ToolError), match=_CLOSED):
        _WRITES[route](vault, folder)
    assert _tree(root) == before


@pytest.mark.medium
def test_every_write_route_refuses_a_parent_segment(vault: Vault) -> None:
    before = _tree(vault.source_dir)
    for name, route in _WRITES.items():
        with pytest.raises((InvalidRequestError, ToolError)) as exc:
            route(vault, "open/../secret")
        assert "has a '..' segment" in str(exc.value), name
    assert _tree(vault.source_dir) == before


@pytest.mark.medium
@pytest.mark.parametrize("spelling", ["relative", "absolute"])
def test_no_write_route_calls_an_open_path_closed(
    tmp_path: Path, spelling: str
) -> None:
    v = _build(tmp_path / "vault")
    folder = f"{v.source_dir}/open" if spelling == "absolute" else "open"
    try:
        for name, route in _WRITES.items():
            # A route may refuse for a reason of its own, such as a stale etag.
            try:
                route(v, folder)
            except (ValueError, ToolError) as exc:
                assert _CLOSED not in str(exc), name
    finally:
        v.close()


@pytest.mark.medium
def test_the_absolute_spelling_of_an_open_note_is_still_written(tmp_path: Path) -> None:
    (tmp_path / "open").mkdir()
    settings = VaultSettings(no_access_patterns=_NO_ACCESS, read_only=False)
    v = Vault(source_dir=tmp_path, settings=settings)
    try:
        v.writer.write(f"{tmp_path}/open/y.md", "# Y\n")
    finally:
        v.close()
    assert (tmp_path / "open" / "y.md").read_text(encoding="utf-8") == "# Y\n"


# --- a closed name that is a link, and a link into a closed folder -------------


@pytest.mark.medium
@pytest.mark.parametrize(("name", "target"), [("secret", "open"), ("alias", "secret")])
def test_the_absolute_spelling_is_closed_exactly_when_the_relative_one_is(
    tmp_path: Path, name: str, target: str
) -> None:
    (tmp_path / target).mkdir()
    (tmp_path / name).symlink_to(tmp_path / target, target_is_directory=True)
    policy = PathPolicy(tmp_path, no_access=_NO_ACCESS)
    for path in (f"{name}/y.md", f"{tmp_path}/{name}/y.md"):
        with pytest.raises(InvalidRequestError, match=_CLOSED):
            policy.admit_write(path)
        with pytest.raises(DocumentNotFoundError):
            policy.admit_read(path, missing=DocumentNotFoundError.note)
