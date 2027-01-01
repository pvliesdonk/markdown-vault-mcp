"""The note templates of a vault: metadata with a channel of its own (#1442).

Templates are never listed or indexed as content. They are read from the disk,
the way ``conventions.py`` reads conventions files, so exclude patterns that
match their folder do not hide them (#2608).
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

from markdown_vault_core.utils import is_note, resolve_inside
from markdown_vault_core.utils.fs import is_directory, is_regular_file


def list_templates(source_dir: Path, folder: str | None) -> list[str] | None:
    """Return the templates in *folder*.

    Args:
        source_dir: Root directory of the vault.
        folder: The vault-relative templates folder, or ``None`` for none.

    Returns:
        What :meth:`markdown_vault_core.Vault.list_templates` returns.

    Raises:
        InvalidRequestError: If *folder* lies outside the vault.
        OSError: If *folder*, or one below it, cannot be read.
    """
    if folder is None:
        return None
    try:
        root = resolve_inside(folder, source_dir)
    except RuntimeError:
        # A symlink loop, before Python 3.13; later ones find no folder there.
        return None
    return _walk(root, folder) if is_directory(root) else None


def _walk(root: Path, folder: str) -> list[str]:
    """Collect the template paths under *root*, spelled under *folder*."""
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, onerror=_raise):
        dirnames[:] = sorted(name for name in dirnames if not name.startswith("."))
        base = Path(dirpath)
        found.extend(
            (PurePosixPath(folder) / path.relative_to(root)).as_posix()
            for path in (base / name for name in sorted(filenames))
            if _is_template(path, root)
        )
    return found


def _is_template(path: Path, root: Path) -> bool:
    """Whether *path* is a note that shows, and is no link out of *root*."""
    return (
        not path.name.startswith(".")
        and is_note(path.name)
        and is_regular_file(path)
        and path.resolve().is_relative_to(root)
    )


def _raise(err: OSError) -> None:
    """``os.walk`` skips a folder it cannot read unless this raises."""
    raise err
