"""Recording a human review through the library (``okf_record_review``, #3200).

What the entry makes of a note's text is in ``test_okf_write_stamp.py``. Who may
be named as the reviewer, and the question to the user, belong to the server's
``okf_verify`` tool (``test_okf_write_tools.py``).
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, create_autospec

import pytest

from markdown_vault_core import (
    ConcurrentModificationError,
    DocumentNotFoundError,
    DocumentUnreadableError,
    InvalidRequestError,
    NoteContent,
    OkfReviewResult,
    ReadOnlyError,
    Vault,
    VaultSettings,
    WriteResult,
    WriterFacet,
)
from markdown_vault_core._okf_convention import ConventionMaintainer
from markdown_vault_core._okf_write import current_okf_intent
from markdown_vault_core.hashing import compute_etag
from markdown_vault_core.managers.document import DocumentManager
from markdown_vault_core.scanner import parse_frontmatter
from tests.fixtures.okf import (
    KEPT_VERIFIED,
    ROOT_INDEX,
    VERIFIED_NOTE,
    assert_recent_utc_stamp,
)

if TYPE_CHECKING:
    from pathlib import Path

_ETAG = compute_etag(VERIFIED_NOTE.encode())


@pytest.fixture
def documents() -> Mock:
    """A document manager that holds one note, ``VERIFIED_NOTE``."""
    manager: Mock = create_autospec(DocumentManager, instance=True)
    manager.read.return_value = NoteContent(
        path="note.md",
        title="Playbook",
        folder="",
        content=VERIFIED_NOTE,
        frontmatter=dict(parse_frontmatter(VERIFIED_NOTE).metadata),
        modified_at=0.0,
        etag=_ETAG,
    )
    manager.write.return_value = WriteResult(path="note.md", created=False)
    return manager


@pytest.mark.small
def test_the_review_is_added_to_the_text_that_was_read(documents: Mock) -> None:
    result = WriterFacet(documents).okf_record_review(
        "./note.md", etag=_ETAG, reviewer=" alice "
    )

    assert result == OkfReviewResult(
        path="note.md", verifier="human:alice", verified_count=2
    )
    path, content = documents.write.call_args.args
    *earlier, added = parse_frontmatter(content).metadata["verified"]
    assert path == "note.md"
    assert earlier == KEPT_VERIFIED
    assert added["by"] == "human:alice"
    assert_recent_utc_stamp(added["at"])
    # A change made after the read has to fail the write.
    assert documents.write.call_args.kwargs["if_match"] == _ETAG


@pytest.mark.small
def test_the_write_is_not_stamped_as_a_change_of_content(documents: Mock) -> None:
    suppressed: list[bool] = []

    def write(*_: Any, **__: Any) -> WriteResult:
        intent = current_okf_intent()
        suppressed.append(intent is not None and intent.suppress)
        return WriteResult(path="note.md", created=False)

    documents.write.side_effect = write
    WriterFacet(documents).okf_record_review("note.md", etag=_ETAG, reviewer="alice")
    assert suppressed == [True]


@pytest.mark.small
def test_a_note_changed_since_it_was_reviewed_is_refused(documents: Mock) -> None:
    writer = WriterFacet(documents)
    with pytest.raises(ConcurrentModificationError) as caught:
        writer.okf_record_review("note.md", etag="reviewed", reviewer="alice")

    assert (caught.value.expected, caught.value.actual) == ("reviewed", _ETAG)
    documents.write.assert_not_called()


@pytest.mark.small
@pytest.mark.parametrize(
    ("etag", "reviewer", "told"),
    [
        (_ETAG, " ", "reviewer"),
        ("", "alice", "whole note"),  # what a section read carries
        (None, "alice", "whole note"),
    ],
)
def test_a_review_without_a_reviewer_or_a_text_is_refused(
    documents: Mock, etag: str | None, reviewer: str, told: str
) -> None:
    writer = WriterFacet(documents)
    with pytest.raises(InvalidRequestError, match=told):
        writer.okf_record_review("note.md", etag=etag, reviewer=reviewer)

    documents.write.assert_not_called()


@pytest.mark.small
def test_a_read_only_vault_refuses_before_it_reads_the_note(documents: Mock) -> None:
    documents.ensure_writable.side_effect = ReadOnlyError("read-only")

    writer = WriterFacet(documents)
    with pytest.raises(ReadOnlyError):
        writer.okf_record_review("note.md", etag="reviewed", reviewer="alice")

    documents.read.assert_not_called()


@pytest.mark.small
def test_a_missing_note_takes_no_review(documents: Mock) -> None:
    documents.read.return_value = None

    writer = WriterFacet(documents)
    with pytest.raises(DocumentNotFoundError):
        writer.okf_record_review("note.md", etag=_ETAG, reviewer="alice")

    documents.write.assert_not_called()


@pytest.mark.small
def test_a_note_with_unread_frontmatter_takes_no_review(documents: Mock) -> None:
    documents.read.return_value = replace(
        documents.read.return_value,
        content="---\ntype: [Playbook\n---\nBody\n",
        frontmatter={},
        frontmatter_error="line 2: bad",
    )

    writer = WriterFacet(documents)
    with pytest.raises(DocumentUnreadableError, match="line 2: bad"):
        writer.okf_record_review("note.md", etag=_ETAG, reviewer="alice")

    documents.write.assert_not_called()


@pytest.mark.small
def test_a_generated_listing_takes_no_review(documents: Mock) -> None:
    maintainer = create_autospec(ConventionMaintainer, instance=True)
    maintainer.generated_listing_folder.return_value = ""
    writer = WriterFacet(documents, convention_maintainer=maintainer)

    with pytest.raises(InvalidRequestError, match=r"index\.md"):
        writer.okf_record_review("index.md", etag=_ETAG, reviewer="alice")

    documents.write.assert_not_called()


@pytest.mark.medium
def test_a_vault_that_stamps_and_keeps_a_log_changes_only_the_review(
    tmp_path: Path,
) -> None:
    files = {"index.md": ROOT_INDEX, "log.md": "# Log\n", "note.md": VERIFIED_NOTE}
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    settings = VaultSettings(
        read_only=False,
        okf_mode="on",
        okf_write=True,
        okf_maintain_log=True,
        okf_maintain_index=True,
        okf_generated_indexes=["**"],
    )
    vault = Vault(source_dir=tmp_path, settings=settings)
    try:
        vault.index.build_index()
        note = vault.reader.read("note.md")
        assert note is not None
        vault.writer.okf_record_review("note.md", etag=note.etag, reviewer="alice")
    finally:
        vault.close()

    before = parse_frontmatter(VERIFIED_NOTE)
    after = parse_frontmatter((tmp_path / "note.md").read_text(encoding="utf-8"))
    assert len(after.metadata["verified"]) == 2
    assert after.metadata["generated"] == before.metadata["generated"]
    assert after.content == before.content
    for name in ("index.md", "log.md"):
        assert (tmp_path / name).read_text(encoding="utf-8") == files[name]
