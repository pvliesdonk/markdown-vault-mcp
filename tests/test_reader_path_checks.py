"""What ``check_file`` and ``check_folder`` accept and refuse (#2020).

That a closed path answers as a missing one is tested for every read route in
``test_closed_path_answers.py``. The checks look at the disk, so these tests
are medium.
"""

from __future__ import annotations

import operator
import os
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core import (
    DocumentNotFoundError,
    InvalidRequestError,
    Vault,
    VaultSettings,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from markdown_vault_core import ReaderFacet

pytestmark = pytest.mark.medium


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    (root / "sub" / "empty").mkdir(parents=True)
    (root / "sub" / "a.md").write_text("# A\n", encoding="utf-8")
    (root / "sub" / "pic.png").write_bytes(b"PNG")
    (root / "sub" / "tool.exe").write_bytes(b"MZ")
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "b.md").write_text("# B\n", encoding="utf-8")
    (root / "out").symlink_to(tmp_path / "outside")
    return root


@pytest.fixture
def vault(root: Path) -> Iterator[Vault]:
    vault = Vault(
        source_dir=root, settings=VaultSettings(attachment_extensions=["png"])
    )
    yield vault
    vault.close()


@pytest.fixture
def reader(vault: Vault) -> ReaderFacet:
    return vault.reader


@pytest.mark.parametrize("path", ["sub/a.md", "sub/pic.png"])
def test_a_file_is_accepted_under_its_canonical_spelling(
    reader: ReaderFacet, path: str
) -> None:
    assert reader.check_file(f"./{path.replace('/', '//')}") == path


@pytest.mark.parametrize(
    ("path", "answer"),
    [
        ("sub/none.md", "Document not found: 'sub/none.md'"),
        ("sub/none.png", "Attachment not found: 'sub/none.png'"),
    ],
)
def test_a_missing_file_is_not_found(
    reader: ReaderFacet, path: str, answer: str
) -> None:
    with pytest.raises(DocumentNotFoundError, match=answer):
        reader.check_file(path)


def test_a_folder_named_as_a_note_is_not_a_file(
    reader: ReaderFacet, root: Path
) -> None:
    (root / "folder.md").mkdir()
    with pytest.raises(DocumentNotFoundError):
        reader.check_file("folder.md")


@pytest.mark.parametrize("path", ["sub/tool.exe", "sub/none.exe"])
def test_a_refused_extension_does_not_say_whether_the_file_exists(
    reader: ReaderFacet, path: str
) -> None:
    with pytest.raises(InvalidRequestError, match="not in the attachment allowlist"):
        reader.check_file(path)


@pytest.mark.parametrize("check", ["reader.check_file", "writer.check_target"])
def test_a_link_to_a_refused_kind_of_file_is_refused(
    vault: Vault, root: Path, check: str
) -> None:
    (root / "tool.png").symlink_to(root / "sub" / "tool.exe")
    (root / "ok.png").symlink_to(root / "sub" / "pic.png")
    asks = operator.attrgetter(check)(vault)
    assert asks("ok.png") == "ok.png"
    with pytest.raises(InvalidRequestError, match=r"'\.exe' is not in the"):
        asks("tool.png")


@pytest.mark.parametrize("path", ["/etc/x.md", "out/b.md", "out/none.png"])
def test_a_file_outside_the_vault_is_refused(reader: ReaderFacet, path: str) -> None:
    with pytest.raises(InvalidRequestError, match="Path traversal detected"):
        reader.check_file(path)


@pytest.mark.parametrize(
    ("folder", "canonical"),
    [("", ""), (".", ""), ("sub", "sub"), ("/sub//empty/", "sub/empty")],
)
def test_a_folder_is_accepted_under_its_canonical_spelling(
    reader: ReaderFacet, folder: str, canonical: str
) -> None:
    assert reader.check_folder(folder) == canonical


@pytest.mark.parametrize("folder", ["none", "sub/a.md"])
def test_what_is_not_a_folder_is_not_found(reader: ReaderFacet, folder: str) -> None:
    with pytest.raises(DocumentNotFoundError, match="Folder not found"):
        reader.check_folder(folder)


@pytest.mark.parametrize(
    ("folder", "answer"),
    [("out", "Path traversal detected"), ("n\0ul", "NUL byte")],
)
def test_a_folder_that_cannot_be_in_the_vault_is_refused(
    reader: ReaderFacet, folder: str, answer: str
) -> None:
    with pytest.raises(InvalidRequestError, match=answer):
        reader.check_folder(folder)


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs POSIX permissions enforced for the current user",
)
def test_a_refused_look_is_not_an_answer(reader: ReaderFacet, root: Path) -> None:
    (root / "sub").chmod(0)
    try:
        with pytest.raises(PermissionError):
            reader.check_file("sub/a.md")
        with pytest.raises(PermissionError):
            reader.check_folder("sub/empty")
    finally:
        (root / "sub").chmod(0o700)
