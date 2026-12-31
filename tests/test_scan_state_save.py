"""A full scan whose tracker-state save fails keeps what it indexed (#2617)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from markdown_vault_core.managers import index as index_module
from markdown_vault_core.tracker import ChangeTracker
from markdown_vault_core.types import IndexStats, ReindexResult
from markdown_vault_core.vault import Vault, VaultSettings
from tests.fixtures.index_manager import make_index_manager

if TYPE_CHECKING:
    from pathlib import Path

_SAVE_FAILED = "tracker_state_save_failed scan=%s err=%s outcome=status_not_updated"


def _seed(root: Path) -> None:
    (root / "good.md").write_text("---\ntitle: Good\n---\nbody\n")
    (root / "untitled.md").write_text("no title here\n")


@pytest.mark.medium
@pytest.mark.parametrize("scan", ["build_index", "reindex"])
def test_failed_save_returns_the_scan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    scan: str,
) -> None:
    """The scan's result comes back, its rows stay live and the save is logged."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _seed(vault)
    tracker = ChangeTracker(tmp_path / "state.json")
    mgr, fts, _ = make_index_manager(
        vault, tmp_path, tracker=tracker, required_frontmatter=["title"]
    )
    monkeypatch.setattr(tracker, "_save_state", Mock(side_effect=OSError("full")))
    with caplog.at_level("WARNING", logger=index_module.__name__):
        result = getattr(mgr, scan)()
    assert isinstance(result, IndexStats if scan == "build_index" else ReindexResult)
    assert fts.get_note("good.md") is not None
    assert fts.get_tombstone("untitled.md") is not None
    assert [(r.levelname, r.msg, r.args[0]) for r in caplog.records] == [
        ("WARNING", _SAVE_FAILED, scan)
    ]
    assert mgr.skip_status_stale_since is not None
    fts.close()


@pytest.mark.medium
@pytest.mark.parametrize("scan", ["build_index", "reindex"])
def test_next_scan_saves_and_clears_the_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scan: str
) -> None:
    """The next scan retries the save, records the skip and clears the marker."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _seed(vault)
    tracker = ChangeTracker(tmp_path / "state.json")
    mgr, fts, _ = make_index_manager(
        vault, tmp_path, tracker=tracker, required_frontmatter=["title"]
    )
    with monkeypatch.context() as patch:
        patch.setattr(tracker, "_save_state", Mock(side_effect=OSError("full")))
        getattr(mgr, scan)()
    assert mgr.skipped_files() == []
    result = mgr.reindex()
    # Nothing was saved, so the retry compares against an empty baseline.
    assert result.added == 1
    assert mgr.skip_status_stale_since is None
    assert [skip.path for skip in mgr.skipped_files()] == ["untitled.md"]
    assert set(tracker._load_state()[0]) == {"good.md"}
    fts.close()


@pytest.mark.medium
def test_next_reindex_redoes_only_the_unsaved_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With an older baseline saved, the retry repeats just what was not recorded."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _seed(vault)
    (vault / "other.md").write_text("---\ntitle: Other\n---\nbody\n")
    tracker = ChangeTracker(tmp_path / "state.json")
    mgr, fts, _ = make_index_manager(
        vault, tmp_path, tracker=tracker, required_frontmatter=["title"]
    )
    mgr.build_index()
    (vault / "good.md").write_text("---\ntitle: Good\n---\nchanged\n")
    with monkeypatch.context() as patch:
        patch.setattr(tracker, "_save_state", Mock(side_effect=OSError("full")))
        assert mgr.reindex().modified == 1
    retry = mgr.reindex()
    assert (retry.added, retry.modified, retry.deleted) == (0, 1, 0)
    assert mgr.reindex().modified == 0
    fts.close()


@pytest.mark.medium
def test_failed_save_keeps_the_scan_tombstones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A note skipped by the unsaved scan keeps the tombstone that scan wrote."""
    tracker = ChangeTracker(tmp_path / "state.json")
    (tmp_path / "note.md").write_text("---\ntitle: Note\n---\nbody\n")
    mgr, fts, _ = make_index_manager(
        tmp_path, tmp_path, tracker=tracker, required_frontmatter=["title"]
    )
    mgr.build_index()
    (tmp_path / "note.md").write_text("untitled\n")
    monkeypatch.setattr(tracker, "_save_state", Mock(side_effect=OSError("full")))
    mgr.reindex()
    assert fts.get_tombstone("note.md") is not None
    fts.close()


@pytest.mark.medium
def test_failed_save_keeps_an_earlier_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scan whose own save fails keeps the time skip status first went stale."""
    tracker = ChangeTracker(tmp_path / "state.json")
    mgr, fts, _ = make_index_manager(tmp_path, tmp_path, tracker=tracker)
    monkeypatch.setattr(
        tracker, "skipped_paths", Mock(side_effect=OSError("synthetic read failure"))
    )
    (tmp_path / "note.md").write_text("# Note\n")
    mgr.process_dirty_paths({"note.md"})
    stale = mgr.skip_status_stale_since
    assert stale is not None
    monkeypatch.setattr(tracker, "_save_state", Mock(side_effect=OSError("full")))
    mgr.reindex()
    assert mgr.skip_status_stale_since == stale
    fts.close()


@pytest.mark.medium
@pytest.mark.parametrize("scan", ["build_index", "reindex"])
def test_other_save_errors_propagate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scan: str
) -> None:
    """Only an OSError is a degraded save; anything else is still a failure."""
    tracker = ChangeTracker(tmp_path / "state.json")
    (tmp_path / "note.md").write_text("# Note\n")
    mgr, fts, _ = make_index_manager(tmp_path, tmp_path, tracker=tracker)
    monkeypatch.setattr(tracker, "_save_state", Mock(side_effect=TypeError("bug")))
    with pytest.raises(TypeError, match="bug"):
        getattr(mgr, scan)()
    assert mgr.skip_status_stale_since is None
    fts.close()


@pytest.mark.medium
def test_vault_build_and_boot_reindex_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the vault, the build is queryable and the boot reindex resolves."""
    _seed(tmp_path)
    vault = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(read_only=True, required_frontmatter=["title"]),
    )
    monkeypatch.setattr(
        vault._tracker, "_save_state", Mock(side_effect=OSError("full"))
    )
    try:
        stats = vault.index.build_index()
        assert stats.documents_indexed == 1
        result = vault.index.reindex_async().result(timeout=10)
        assert isinstance(result, ReindexResult)
        status = vault.index.get_index_status()
        assert status["status"] == "queryable"
        assert status["offline_changes"] == "reconciled"
        assert status["skipped_files_stale_since"] is not None
    finally:
        vault.close()
