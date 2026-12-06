"""A write route refuses a closed path by any spelling that reaches it (#2697)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_mcp._transfer_sink import VaultTransferSink
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections.vault_settings import VaultSettings
from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.managers.text_replace import ReplaceRequest
from markdown_vault_mcp.vault import Vault

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

# Anchored at the vault root, so it can only match below it: a dot pattern
# would also close the stripped absolute spelling of a vault under a dot path.
_NO_ACCESS = ["secret/**"]
_CLOSED = "is closed to clients"
# How the path starts: vault-relative, or as the vault's own absolute path.
_SPELLINGS = ("relative", "absolute")


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[Vault]:
    root = tmp_path / "vault"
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


# Each takes the folder as spelled: "open" or "secret", relative or absolute.
_WRITES: dict[str, Callable[[Vault, str], Any]] = {
    "write": lambda v, f: v.writer.write(f"{f}/y.md", "# Y\n"),
    "edit": lambda v, f: v.writer.edit(f"{f}/x.md", "hello", "bye"),
    "append": lambda v, f: v.writer.append(f"{f}/x.md", "more\n"),
    "delete": lambda v, f: v.writer.delete(f"{f}/x.md"),
    "rename source": lambda v, f: v.writer.rename(f"{f}/x.md", "z.md"),
    "rename target": lambda v, f: v.writer.rename("open/x.md", f"{f}/z.md"),
    "write_attachment": lambda v, f: v.writer.write_attachment(f"{f}/b.png", b"y"),
    "move_folder source": lambda v, f: v.writer.move_folder(f, "moved"),
    "move_folder target": lambda v, f: v.writer.move_folder("open", f"{f}/inner"),
    "replace paths preview": lambda v, f: v.writer.preview_replace(
        _replace(paths=(f"{f}/x.md",))
    ),
    "replace paths apply": lambda v, f: v.writer.apply_replace(
        _replace(paths=(f"{f}/x.md",)), "plan"
    ),
    "replace folders": lambda v, f: v.writer.preview_replace(_replace(folders=(f,))),
    "okf_apply_log_repair": lambda v, f: v.writer.okf_apply_log_repair(
        f"{f}/log.md", etag="x"
    ),
    "okf_convert_links": lambda v, f: v.writer.okf_convert_links(folder=f),
    "okf_generate_index": lambda v, f: v.writer.okf_generate_index(folder=f),
    "okf_seed_log": lambda v, f: v.writer.okf_seed_log(folder=f),
    "fetch note": lambda v, f: v._validate_path(f"{f}/y.md"),
    "fetch attachment": lambda v, f: v._validate_attachment_path(f"{f}/b.png"),
    "upload link": lambda v, f: _upload(v, f"{f}/u.md"),
}


def _spelled(v: Vault, folder: str, spelling: str) -> str:
    return f"{v.source_dir}/{folder}" if spelling == "absolute" else folder


def _answer(v: Vault, route: str, folder: str) -> str:
    try:
        result = _WRITES[route](v, folder)
    except Exception as exc:  # the answer is what is compared, whatever it is
        return f"{type(exc).__name__}: {exc}"
    return f"returned {result!r}"


def _tree(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.mark.parametrize("spelling", _SPELLINGS)
@pytest.mark.parametrize("route", sorted(_WRITES))
def test_a_closed_path_is_refused_by_either_spelling(
    vault: Vault, route: str, spelling: str
) -> None:
    secret = vault.source_dir / "secret"
    before = _tree(secret)
    answer = _answer(vault, route, _spelled(vault, "secret", spelling))
    assert answer.startswith(("InvalidRequestError: ", "ToolError: ")), answer
    assert _CLOSED in answer
    assert _tree(secret) == before


@pytest.mark.parametrize("spelling", _SPELLINGS)
@pytest.mark.parametrize("route", sorted(_WRITES))
def test_an_open_path_is_not_refused_as_closed_by_either_spelling(
    vault: Vault, route: str, spelling: str
) -> None:
    assert _CLOSED not in _answer(vault, route, _spelled(vault, "open", spelling))


def test_the_absolute_spelling_of_an_open_note_is_still_written(vault: Vault) -> None:
    vault.writer.write(f"{vault.source_dir}/open/y.md", "# Y\n")
    assert (vault.source_dir / "open" / "y.md").read_text(encoding="utf-8") == "# Y\n"


# --- a closed name that is a link, and a link into a closed folder -------------


def _link(root: Path, name: str) -> None:
    if name == "secret":  # a closed name whose target is open
        (root / "secret").rename(root / "kept")
        (root / "secret").symlink_to(root / "open", target_is_directory=True)
    else:  # an open name whose target is closed
        (root / name).symlink_to(root / "secret", target_is_directory=True)


@pytest.mark.parametrize("name", ["secret", "alias"])
def test_the_absolute_spelling_is_closed_exactly_when_the_relative_one_is(
    vault: Vault, name: str
) -> None:
    root = vault.source_dir
    _link(root, name)
    for path in (f"{name}/y.md", f"{root}/{name}/y.md"):
        with pytest.raises(InvalidRequestError, match=_CLOSED):
            vault.writer.write(path, "# Y\n")
    assert vault.reader.read(f"{name}/x.md") is None
    assert vault.reader.read(f"{root}/{name}/x.md") is None


def test_a_folder_move_to_an_absolute_target_checks_where_files_land(
    vault: Vault,
) -> None:
    root = vault.source_dir
    (root / "open" / "inner").mkdir()
    (root / "open" / "inner" / "b.md").write_text("# B\n", encoding="utf-8")
    (root / "dest").mkdir()
    (root / "dest" / "inner").symlink_to(root / "secret", target_is_directory=True)
    for new_dir in ("dest", f"{root}/dest"):
        with pytest.raises(InvalidRequestError, match=r"would put a moved file"):
            vault.writer.move_folder("open", new_dir)
    assert not (root / "secret" / "b.md").exists()
