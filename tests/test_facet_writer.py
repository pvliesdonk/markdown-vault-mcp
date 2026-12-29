"""What the writer facet asks of the document manager it is handed.

The document manager is a stub. Which paths the facet admits is tested in
``test_path_policy.py`` and ``test_closed_path_writes.py``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import create_autospec

import pytest

from markdown_vault_mcp.exceptions import ReadOnlyError
from markdown_vault_mcp.facets.writer import WriterFacet
from markdown_vault_mcp.managers.document import DocumentManager
from markdown_vault_mcp.types import WriteResult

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
