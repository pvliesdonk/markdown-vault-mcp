"""Recording a human review through the library (``okf_record_review``, #3200).

What the entry makes of a note's text is in ``test_okf_write_stamp.py``. Who may
be named as the reviewer, and the question to the user, belong to the server's
``okf_verify`` tool (``test_okf_write_tools.py``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_core import (
    ConcurrentModificationError,
    DocumentNotFoundError,
    InvalidRequestError,
    OkfReviewResult,
    ReadOnlyError,
    Vault,
    VaultSettings,
)
from markdown_vault_core.facets import writer as writer_module
from markdown_vault_core.hashing import compute_etag
from markdown_vault_core.scanner import parse_frontmatter
from tests.fixtures.okf import (
    KEPT_VERIFIED,
    ROOT_INDEX,
    VERIFIED_NOTE,
    assert_recent_utc_stamp,
)

if TYPE_CHECKING:
    import datetime as _dt
    from collections.abc import Iterator
    from pathlib import Path

_ETAG = compute_etag(VERIFIED_NOTE.encode())
_LOG = "# Log\n"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A folder that declares OKF and holds a reviewed note and a log."""
    (tmp_path / "index.md").write_text(ROOT_INDEX, encoding="utf-8")
    (tmp_path / "log.md").write_text(_LOG, encoding="utf-8")
    (tmp_path / "note.md").write_text(VERIFIED_NOTE, encoding="utf-8")
    return tmp_path


@pytest.fixture
def vault(root: Path) -> Iterator[Vault]:
    """A vault on *root* that stamps writes and keeps the log and the index."""
    settings = VaultSettings(
        read_only=False,
        okf_mode="on",
        okf_write=True,
        okf_maintain_log=True,
        okf_maintain_index=True,
        okf_generated_indexes=["**"],
    )
    built = Vault(source_dir=root, settings=settings)
    try:
        built.index.build_index()
        yield built
    finally:
        built.close()


@pytest.mark.medium
def test_a_review_is_added_and_nothing_else_changes(vault: Vault, root: Path) -> None:
    result = vault.writer.okf_record_review("./note.md", etag=_ETAG, reviewer="alice")

    assert result == OkfReviewResult(
        path="note.md", verifier="human:alice", verified_count=2
    )
    before = parse_frontmatter(VERIFIED_NOTE)
    after = parse_frontmatter((root / "note.md").read_text(encoding="utf-8"))
    *earlier, added = after.metadata["verified"]
    assert earlier == KEPT_VERIFIED
    assert added["by"] == "human:alice"
    assert_recent_utc_stamp(added["at"])
    assert after.content == before.content
    # A review is not a generation: a stamping vault leaves `generated` alone.
    assert after.metadata["generated"] == before.metadata["generated"]
    assert (root / "log.md").read_text(encoding="utf-8") == _LOG
    assert (root / "index.md").read_text(encoding="utf-8") == ROOT_INDEX


@pytest.mark.medium
def test_a_note_changed_since_it_was_reviewed_is_refused(
    vault: Vault, root: Path
) -> None:
    changed = VERIFIED_NOTE.replace("Body.", "Another claim.")
    (root / "note.md").write_text(changed, encoding="utf-8")

    with pytest.raises(ConcurrentModificationError) as caught:
        vault.writer.okf_record_review("note.md", etag=_ETAG, reviewer="alice")

    assert caught.value.expected == _ETAG
    assert (root / "note.md").read_text(encoding="utf-8") == changed


@pytest.mark.medium
def test_a_change_while_recording_is_not_overwritten(
    vault: Vault, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The entry is computed between the read and the write, so a change made
    # there is one the operation has not seen.
    raced = "# Raced\n"
    append = writer_module.append_okf_verification

    def racing_append(text: str, *, subject: str, now: _dt.datetime) -> str:
        (root / "note.md").write_text(raced, encoding="utf-8")
        return append(text, subject=subject, now=now)

    monkeypatch.setattr(writer_module, "append_okf_verification", racing_append)
    with pytest.raises(ConcurrentModificationError):
        vault.writer.okf_record_review("note.md", etag=_ETAG, reviewer="alice")

    assert (root / "note.md").read_text(encoding="utf-8") == raced


@pytest.mark.medium
def test_a_missing_note_takes_no_review(vault: Vault, root: Path) -> None:
    with pytest.raises(DocumentNotFoundError):
        vault.writer.okf_record_review("missing.md", etag=_ETAG, reviewer="alice")

    assert not (root / "missing.md").exists()


@pytest.mark.medium
def test_a_generated_listing_takes_no_review(vault: Vault, root: Path) -> None:
    etag = compute_etag(ROOT_INDEX.encode())

    with pytest.raises(InvalidRequestError, match=r"index\.md"):
        vault.writer.okf_record_review("index.md", etag=etag, reviewer="alice")

    assert (root / "index.md").read_text(encoding="utf-8") == ROOT_INDEX


@pytest.mark.medium
def test_a_blank_reviewer_is_refused(vault: Vault, root: Path) -> None:
    with pytest.raises(InvalidRequestError, match="reviewer"):
        vault.writer.okf_record_review("note.md", etag=_ETAG, reviewer=" ")

    assert (root / "note.md").read_text(encoding="utf-8") == VERIFIED_NOTE


@pytest.mark.medium
def test_a_section_read_is_not_a_review_of_the_note(vault: Vault) -> None:
    section = vault.reader.read("note.md", section="Playbook")
    assert section is not None

    with pytest.raises(InvalidRequestError, match="whole note"):
        vault.writer.okf_record_review("note.md", etag=section.etag, reviewer="alice")


@pytest.mark.medium
def test_a_read_only_vault_takes_no_review(root: Path) -> None:
    vault = Vault(source_dir=root, settings=VaultSettings(read_only=True))
    try:
        with pytest.raises(ReadOnlyError):
            vault.writer.okf_record_review("note.md", etag=_ETAG, reviewer="alice")
    finally:
        vault.close()
    assert (root / "note.md").read_text(encoding="utf-8") == VERIFIED_NOTE
