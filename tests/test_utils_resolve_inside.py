"""The path guards: a path stays inside the vault and can name a file."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.utils import resolve_inside, validate_path

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.small


@pytest.mark.parametrize(
    ("path", "resolved"),
    [("notes/a.md", "notes/a.md"), (".", ""), ("a/../b.md", "b.md")],
    ids=["below", "the base itself", "dot-dot that stays inside"],
)
def test_a_path_inside_the_base_is_resolved(
    absent_dir: Path, path: str, resolved: str
) -> None:
    assert resolve_inside(path, absent_dir) == (absent_dir / resolved).resolve()


def test_a_path_outside_the_base_is_refused(absent_dir: Path) -> None:
    with pytest.raises(InvalidRequestError, match=r"detected: \.\./escape\.md$"):
        resolve_inside("../escape.md", absent_dir)


def test_the_refusal_names_the_spelling_the_caller_sent(absent_dir: Path) -> None:
    with pytest.raises(InvalidRequestError, match=r"detected: /\.\./raw/$"):
        resolve_inside("../raw", absent_dir, original="/../raw/")


def test_a_nul_byte_is_refused_with_a_next_step(absent_dir: Path) -> None:
    """No final period: callers such as the transfer sink add their own sentence."""
    with pytest.raises(InvalidRequestError, match=r"NUL.*list_documents returns it$"):
        resolve_inside("a\x00.md", absent_dir)


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("x.txt", r"must end with '\.md': x\.txt"),
        ("x\x00", "NUL"),
        ("x\x00.txt", "NUL"),
        ("../x.md", "traversal"),
    ],
)
def test_a_path_that_can_be_no_note_is_refused(
    absent_dir: Path, path: str, message: str
) -> None:
    """A NUL is named before the extension, which would be the wrong thing to fix."""
    with pytest.raises(InvalidRequestError, match=message):
        validate_path(path, absent_dir)
