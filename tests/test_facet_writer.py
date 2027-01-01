"""What the writer facet asks of the document manager it is handed.

The document manager is a stub, except where the facet is asked whether a path
can be written: the manager holds that rule. Which paths the facet admits is tested in
``test_path_policy.py`` and ``test_closed_path_writes.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import create_autospec

import pytest

from markdown_vault_core._okf_convention import ConventionMaintainer
from markdown_vault_core.exceptions import (
    InvalidRequestError,
    ReadOnlyError,
    SubmodulePathError,
)
from markdown_vault_core.facets.writer import WriterFacet
from markdown_vault_core.git.submodules import SubmoduleGuard
from markdown_vault_core.managers.document import DocumentManager
from markdown_vault_core.types import WriteResult
from tests.fixtures.document_manager import document_manager

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.small

# Every option at once: the facet checks none of them, so it passes on even
# those the manager would refuse together.
_EDIT = {
    "old_text": "x",
    "new_text": "y",
    "if_match": "etag",
    "line_start": 2,
    "line_end": 3,
}
_RENAME = {"if_match": "etag", "update_links": True, "tolerate_link_rewrites": True}


@pytest.mark.parametrize(
    ("method", "args", "options"),
    [
        ("write", ("a.md", "x"), {"frontmatter": {"title": "A"}, "if_match": "etag"}),
        ("edit", ("a.md",), _EDIT),
        ("append", ("a.md", "x"), {"if_match": "etag", "create_if_missing": True}),
        ("delete", ("a.md",), {"if_match": "etag"}),
        ("rename", ("a.md", "b.md"), _RENAME),
        ("move_folder", ("old", "new"), {}),
        ("write_attachment", ("a.png", b"x"), {"if_match": "etag"}),
    ],
)
def test_a_request_and_its_answer_are_passed_on(
    method: str, args: tuple[Any, ...], options: dict[str, Any]
) -> None:
    documents = create_autospec(DocumentManager, instance=True)
    answer = getattr(WriterFacet(documents), method)(*args, **options)
    asked = getattr(documents, method)
    asked.assert_called_once_with(*args, **options)
    assert answer is asked.return_value


class TestTheBreadcrumbOfAnOverwrite:
    """How the facet uses the resolver it is handed (#1137)."""

    @pytest.mark.parametrize(("created", "named"), [(False, "abcd"), (True, None)])
    def test_only_an_overwrite_names_what_it_replaced(
        self, created: bool, named: str | None
    ) -> None:
        documents = create_autospec(DocumentManager, instance=True)
        documents.write.return_value = WriteResult(path="note.md", created=created)
        facet = WriterFacet(documents, previous_revision=lambda _path: "abcd")
        assert facet.write("note.md", "now").previous_revision == named

    def test_a_read_only_vault_refuses_before_it_looks_one_up(self) -> None:
        documents = create_autospec(DocumentManager, instance=True)
        documents.ensure_writable.side_effect = ReadOnlyError("read-only")
        looked_up: list[str] = []

        def resolver(path: str) -> str | None:
            looked_up.append(path)
            return None

        facet = WriterFacet(documents, previous_revision=resolver)
        with pytest.raises(ReadOnlyError):
            facet.write("note.md", "now")
        assert looked_up == []


class TestCheckTarget:
    """Whether a write could land at a path, asked before there is a write."""

    @pytest.mark.parametrize(
        ("asked", "named"),
        [("./n//new.md", "n/new.md"), ("n/./new.png", "n/new.png")],
    )
    def test_a_path_that_can_be_written_comes_back_in_its_one_spelling(
        self, absent_dir: Path, asked: str, named: str
    ) -> None:
        writer = WriterFacet(document_manager(absent_dir, {}, read_only=False))
        assert writer.check_target(asked) == named

    @pytest.mark.parametrize(
        ("path", "told"),
        [("../a.md", r"\.\."), (".git/a.md", "a.md"), ("a.exe", "allowlist")],
        ids=["outside the vault", "not served", "an extension that is not allowed"],
    )
    def test_a_path_that_cannot_be_written_is_refused(
        self, absent_dir: Path, path: str, told: str
    ) -> None:
        writer = WriterFacet(document_manager(absent_dir, {}, read_only=False))
        with pytest.raises(InvalidRequestError, match=told):
            writer.check_target(path)

    @pytest.mark.parametrize("path", ["sub/a.md", "sub/a.png"])
    def test_a_nested_repository_is_refused_by_the_callers_name_for_the_path(
        self, absent_dir: Path, path: str
    ) -> None:
        guard = create_autospec(SubmoduleGuard, instance=True)
        guard.refuse.side_effect = SubmodulePathError("in sub")
        writer = WriterFacet(document_manager(absent_dir, {}, submodule_guard=guard))
        with pytest.raises(SubmodulePathError):
            writer.check_target(path, "ref")
        guard.refuse.assert_called_once_with(
            absent_dir / path, "ref", path, holding=False
        )

    def test_a_listing_the_server_generates_is_refused(self, absent_dir: Path) -> None:
        maintainer = create_autospec(ConventionMaintainer, instance=True)
        maintainer.generated_listing_folder.return_value = "n"
        writer = WriterFacet(
            document_manager(absent_dir, {}, read_only=False),
            convention_maintainer=maintainer,
        )
        with pytest.raises(InvalidRequestError, match=r"n/index\.md"):
            writer.check_target("n/index.md")
