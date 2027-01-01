"""What a ``Vault``'s writes do under the OKF enforced-write layer (#964).

One test per path a write takes to the hook: a write over a note, a new note,
an edit, both appends and a rename, which skips the hook. What the hook and
the stamp make of the text is in ``test_okf_write_stamp.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core.vault import Vault, VaultSettings
from tests.conftest import wait_for_writer_drain
from tests.fixtures.okf import (
    KEPT_VERIFIED,
    ROOT_INDEX,
    VERIFIED_NOTE,
    assert_recent_utc_stamp,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def enforced_vault(tmp_path: Path) -> Iterator[Vault]:
    """A writable vault that declares OKF, stamps, and holds a verified note."""
    root = tmp_path / "vault"
    root.mkdir()
    (root / "index.md").write_text(ROOT_INDEX, encoding="utf-8")
    (root / "note.md").write_text(VERIFIED_NOTE, encoding="utf-8")
    vault = Vault(
        source_dir=root,
        settings=VaultSettings(read_only=False, okf_mode="on", okf_write=True),
    )
    try:
        vault.index.build_index()
        yield vault
    finally:
        vault.close()


def _meta(vault: Vault, path: str) -> dict[str, Any]:
    note = vault.reader.read(path)
    assert note is not None
    return dict(note.frontmatter)


def _assert_stamped_by_the_server(meta: dict[str, Any]) -> None:
    assert meta["generated"]["by"].startswith("markdown-vault-mcp/")
    assert_recent_utc_stamp(meta["generated"]["at"])


@pytest.mark.medium
class TestContentWriteMatrix:
    def test_body_write_keeps_verified_and_stamps(self, enforced_vault: Vault) -> None:
        # The written text drops `verified`; the stored history survives.
        enforced_vault.writer.write(
            "note.md", "---\ntype: Playbook\ntitle: Playbook\n---\n# New\n"
        )
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "note.md")
        assert meta["verified"] == KEPT_VERIFIED
        _assert_stamped_by_the_server(meta)

    def test_new_note_is_written_without_supplied_verified(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.write("fresh.md", VERIFIED_NOTE)
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "fresh.md")
        assert "verified" not in meta
        _assert_stamped_by_the_server(meta)

    def test_edit_keeps_the_stored_verified_and_stamps(
        self, enforced_vault: Vault
    ) -> None:
        # The edit adds a review, which only okf_verify may record.
        enforced_vault.writer.edit(
            "note.md",
            old_text="    at: 2026-01-01\n",
            new_text="    at: 2026-01-01\n  - by: human:alice\n"
            "    at: '2099-01-01T00:00:00Z'\n",
        )
        enforced_vault.writer.edit("note.md", old_text="Body.", new_text="Changed.")
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "note.md")
        assert meta["verified"] == KEPT_VERIFIED
        _assert_stamped_by_the_server(meta)

    def test_append_keeps_verified_and_stamps(self, enforced_vault: Vault) -> None:
        enforced_vault.writer.append("note.md", "Appended line.\n")
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "note.md")
        assert meta["verified"] == KEPT_VERIFIED
        _assert_stamped_by_the_server(meta)

    def test_append_to_a_new_note_drops_supplied_verified(
        self, enforced_vault: Vault
    ) -> None:
        enforced_vault.writer.append("fresh.md", VERIFIED_NOTE, create_if_missing=True)
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "fresh.md")
        assert "verified" not in meta
        _assert_stamped_by_the_server(meta)

    def test_write_over_a_non_utf8_note_drops_supplied_verified(
        self, enforced_vault: Vault
    ) -> None:
        # A stored file that is not text has no history to keep; the write
        # still lands, and the text's own `verified` does not.
        (enforced_vault.source_dir / "note.md").write_bytes(b"\xff\xfe\x00bad")
        enforced_vault.writer.write("note.md", VERIFIED_NOTE)
        wait_for_writer_drain(enforced_vault)
        assert "verified" not in _meta(enforced_vault, "note.md")

    def test_rename_preserves_verified(self, enforced_vault: Vault) -> None:
        enforced_vault.writer.rename("note.md", "renamed.md")
        wait_for_writer_drain(enforced_vault)
        meta = _meta(enforced_vault, "renamed.md")
        assert meta["verified"] == KEPT_VERIFIED
        # Rename bypasses the hook: generated is left untouched.
        assert meta["generated"] == {"by": "process:enrich"}


@pytest.mark.medium
def test_a_note_that_does_not_parse_lands_as_given(enforced_vault: Vault) -> None:
    """The stamp is for concepts, and refuses nothing: #2486 replaced #1454."""
    malformed = "{\n  not json,\n}\n# body\n"
    path = enforced_vault.source_dir / "bad.md"
    enforced_vault.writer.write("bad.md", malformed)
    assert path.read_text(encoding="utf-8") == malformed
    enforced_vault.writer.edit("bad.md", old_text="# body", new_text="# other")
    assert path.read_text(encoding="utf-8") == malformed.replace("# body", "# other")


@pytest.mark.medium
def test_a_write_is_byte_identical_when_okf_write_is_off(tmp_path: Path) -> None:
    (tmp_path / "index.md").write_text(ROOT_INDEX, encoding="utf-8")
    vault = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(read_only=False, okf_mode="on", okf_write=False),
    )
    try:
        vault.index.build_index()
        vault.writer.write("note.md", VERIFIED_NOTE)
        assert (tmp_path / "note.md").read_text(encoding="utf-8") == VERIFIED_NOTE
    finally:
        vault.close()
