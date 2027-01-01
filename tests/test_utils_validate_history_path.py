from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.utils import validate_history_dir, validate_history_path

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.small


def test_accepts_md(absent_dir: Path) -> None:
    assert (
        validate_history_path("notes/a.md", absent_dir, frozenset())
        == (absent_dir / "notes/a.md").resolve()
    )


def test_accepts_allowed_attachment(absent_dir: Path) -> None:
    exts = frozenset({"png", "pdf"})
    assert (
        validate_history_path("assets/x.png", absent_dir, exts)
        == (absent_dir / "assets/x.png").resolve()
    )


def test_attachment_extension_is_case_insensitive(absent_dir: Path) -> None:
    assert (
        validate_history_path("assets/X.PNG", absent_dir, frozenset({"png"}))
        == (absent_dir / "assets/X.PNG").resolve()
    )


def test_rejects_unknown_extension(absent_dir: Path) -> None:
    with pytest.raises(
        InvalidRequestError, match="\\.md note or a configured attachment"
    ):
        validate_history_path("a.exe", absent_dir, frozenset({"png"}))


def test_rejects_attachment_when_allowlist_empty(absent_dir: Path) -> None:
    with pytest.raises(
        InvalidRequestError, match="\\.md note or a configured attachment"
    ):
        validate_history_path("a.png", absent_dir, frozenset())


def test_rejects_traversal(absent_dir: Path) -> None:
    with pytest.raises(InvalidRequestError, match="traversal"):
        validate_history_path("../escape.png", absent_dir, frozenset({"png"}))


def test_accepts_any_attachment_under_wildcard(absent_dir: Path) -> None:
    assert (
        validate_history_path("assets/photo.heic", absent_dir, frozenset({"*"}))
        == (absent_dir / "assets/photo.heic").resolve()
    )


def test_rejects_extensionless_path(absent_dir: Path) -> None:
    """A path with no extension (suffix '') is rejected without a wildcard."""
    with pytest.raises(
        InvalidRequestError, match="\\.md note or a configured attachment"
    ):
        validate_history_path("README", absent_dir, frozenset({"png"}))


@pytest.mark.parametrize("path", ["x\x00", "x\x00.txt"])
def test_a_nul_is_named_before_the_extension(absent_dir: Path, path: str) -> None:
    with pytest.raises(InvalidRequestError, match="NUL"):
        validate_history_path(path, absent_dir, frozenset({"png"}))


class TestValidateHistoryDir:
    def test_accepts_folder_without_extension_requirement(
        self, absent_dir: Path
    ) -> None:
        # No extension needed for a directory scope; existence not required.
        assert (
            validate_history_dir("guides", absent_dir)
            == (absent_dir / "guides").resolve()
        )

    def test_accepts_nested_folder(self, absent_dir: Path) -> None:
        assert (
            validate_history_dir("guides/sub", absent_dir)
            == (absent_dir / "guides/sub").resolve()
        )

    @pytest.mark.parametrize("empty", ["", "/", "///"])
    def test_rejects_empty_or_root(self, absent_dir: Path, empty: str) -> None:
        with pytest.raises(InvalidRequestError, match="must name a folder"):
            validate_history_dir(empty, absent_dir)

    def test_rejects_traversal(self, absent_dir: Path) -> None:
        with pytest.raises(InvalidRequestError, match="traversal"):
            validate_history_dir("../escape", absent_dir)
