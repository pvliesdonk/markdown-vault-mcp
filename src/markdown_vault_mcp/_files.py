"""Reading the server's own files: existence with ``stat``, text as UTF-8.

For what the server keeps or is pointed at itself (prompts, token files, state
folders). A note or attachment is read through the vault.

Existence is never decided with ``Path.is_file()``, ``is_dir()`` or
``exists()``: on Python 3.14 those answer ``False`` for a path the process
cannot stat, so a permission problem would read as "not there" (#1625). The
library keeps its own copy of these predicates for the files of the vault.
"""

from __future__ import annotations

import errno
import stat
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

# pathlib's own "not there" set, so only a refused stat changes meaning (#1625).
_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})


def _mode(path: Path) -> int | None:
    """Return *path*'s ``st_mode``, or ``None`` when nothing is there."""
    try:
        return path.stat().st_mode
    except OSError as exc:
        if exc.errno in _ABSENT_ERRNOS:
            return None
        raise


def is_regular_file(path: Path) -> bool:
    """Return whether *path* is a regular file.

    Raises:
        OSError: If the stat is refused, e.g. for a parent without search
            permission (#1625).
    """
    mode = _mode(path)
    return mode is not None and stat.S_ISREG(mode)


def is_directory(path: Path) -> bool:
    """Return whether *path* is a directory.

    Raises:
        OSError: If the stat is refused (#1625).
    """
    mode = _mode(path)
    return mode is not None and stat.S_ISDIR(mode)


def path_exists(path: Path) -> bool:
    """Return whether anything is at *path*.

    Raises:
        OSError: If the stat is refused (#1625).
    """
    return _mode(path) is not None


def read_text_utf8(path: Path) -> str:
    """Return the text of *path*, read as UTF-8 without a byte order mark (#673).

    Raises:
        OSError: If *path* cannot be read.
        UnicodeDecodeError: If *path* is not UTF-8.
    """
    return path.read_text(encoding="utf-8-sig")


def decode_utf8(data: bytes) -> str:
    """Decode *data* as UTF-8, without a leading byte order mark (#673).

    Raises:
        UnicodeDecodeError: If *data* is not UTF-8.
    """
    return data.decode("utf-8-sig")
