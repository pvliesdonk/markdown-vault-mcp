"""The server's own file helpers (``markdown_vault_mcp._files``)."""

from __future__ import annotations

import errno
import os
import stat
from typing import TYPE_CHECKING, Any, cast

import pytest

from markdown_vault_mcp._files import (
    decode_utf8,
    is_directory,
    is_regular_file,
    path_exists,
    read_text_utf8,
)

if TYPE_CHECKING:
    from pathlib import Path

_CHECKS = (is_regular_file, is_directory, path_exists)


class _Stat:
    """A path whose ``stat`` gives a mode, or fails with an errno."""

    def __init__(self, *, mode: int = 0, error: int = 0) -> None:
        self._mode, self._error = mode, error

    def stat(self) -> os.stat_result:
        if self._error:
            raise OSError(self._error, os.strerror(self._error))
        return os.stat_result((self._mode, *[0] * 9))


def _answers(**stat_result: Any) -> list[bool]:
    return [check(cast("Path", _Stat(**stat_result))) for check in _CHECKS]


@pytest.mark.small
@pytest.mark.parametrize(
    ("mode", "answers"),
    [
        (stat.S_IFREG, [True, False, True]),
        (stat.S_IFDIR, [False, True, True]),
        (stat.S_IFIFO, [False, False, True]),
    ],
)
def test_each_check_goes_by_the_kind_of_file(mode: int, answers: list[bool]) -> None:
    assert _answers(mode=mode) == answers


@pytest.mark.small
@pytest.mark.parametrize(
    "error", [errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP]
)
def test_what_pathlib_calls_absent_is_absent(error: int) -> None:
    assert _answers(error=error) == [False, False, False]


@pytest.mark.small
@pytest.mark.parametrize("check", _CHECKS)
def test_a_refused_stat_is_a_fault(check: Any) -> None:
    """Never "not there", which is what pathlib answers on 3.14 (#1625)."""
    refused = _Stat(error=errno.EACCES)
    with pytest.raises(PermissionError):
        check(refused)


@pytest.mark.small
def test_decoding_drops_a_byte_order_mark() -> None:
    assert decode_utf8(b"\xef\xbb\xbfcaf\xc3\xa9") == "café"


@pytest.mark.medium
def test_reading_drops_a_byte_order_mark(tmp_path: Path) -> None:
    path = tmp_path / "prompt.md"
    path.write_bytes(b"\xef\xbb\xbfone\r\ntwo\n")
    assert read_text_utf8(path) == "one\ntwo\n"
