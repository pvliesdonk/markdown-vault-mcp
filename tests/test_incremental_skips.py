"""Dirty refreshes keep surfaced skips accurate without replacing scan state."""

from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from markdown_vault_mcp.managers import index as index_module
from markdown_vault_mcp.tracker import ChangeTracker
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.test_managers_index import _make_index_mgr

if TYPE_CHECKING:
    from os import stat_result


@settings(max_examples=40, deadline=None)
@example(["missing", "rename", "delete"])
@example(["valid", "missing", "parse", "valid"])
@given(
    st.lists(
        st.sampled_from(["missing", "parse", "valid", "delete", "rename"]),
        min_size=1,
        max_size=12,
    )
)
def test_dirty_skip_transitions_match_disk(operations: list[str]) -> None:
    """Every successful refresh reports current skips, retaining unrelated paths."""
    with TemporaryDirectory() as root:
        base = Path(root)
        vault = base / "vault"
        vault.mkdir()
        (vault / "good.md").write_text("---\ntitle: Good\n---\nbody\n")
        (vault / "other.md").write_text("untitled unrelated note\n")
        current = "note.md"
        (vault / current).write_text("untitled note\n")
        tracker = ChangeTracker(base / "state.json")
        mgr, fts, _ = _make_index_mgr(
            vault, base, tracker=tracker, required_frontmatter=["title"]
        )
        mgr.build_index()
        unrelated_hash = tracker._load_state()[0]["good.md"]
        category: str | None = "missing_frontmatter"
        for operation in operations:
            dirty = {current}
            if operation == "rename":
                destination = "moved/note.md" if current == "note.md" else "note.md"
                (vault / destination).parent.mkdir(exist_ok=True)
                if (vault / current).exists():
                    (vault / current).rename(vault / destination)
                dirty.add(destination)
                current = destination
            elif operation == "delete":
                (vault / current).unlink(missing_ok=True)
                category = None
            else:
                content = {
                    "missing": "untitled changed note\n",
                    "parse": "---\ntitle: [unclosed\n---\nbody\n",
                    "valid": "---\ntitle: Repaired\n---\nbody\n",
                }[operation]
                (vault / current).write_text(content)
                category = {
                    "missing": "missing_frontmatter",
                    "parse": "parse_error",
                    "valid": None,
                }[operation]
            mgr.process_dirty_paths(dirty)
            expected = {"other.md": "missing_frontmatter"}
            if category is not None:
                expected[current] = category
            assert {
                skip.path: skip.category for skip in mgr.skipped_files()
            } == expected
            assert {
                row["path"]: row["skip_category"] for row in fts.list_tombstones()
            } == expected
            for row in fts.list_tombstones():
                reason = tracker.skip_reasons()[row["path"]]
                assert reason == {
                    "category": row["skip_category"],
                    "detail": row["skip_detail"],
                }
                expected_hash = (
                    "" if row["skip_category"] == "parse_error" else row["content_hash"]
                )
                assert tracker._load_state()[1][row["path"]] == expected_hash
            assert tracker._load_state()[0]["good.md"] == unrelated_hash
            assert (
                ChangeTracker(base / "state.json").skip_reasons()
                == tracker.skip_reasons()
            )
        before = mgr.skipped_files()
        mgr.reindex()
        assert mgr.skipped_files() == before
        fts.close()


@pytest.mark.parametrize(
    "failure",
    [
        OSError("retry"),
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"),
        ValueError("chunker"),
        RuntimeError("bug"),
    ],
)
def test_failed_dirty_parse_preserves_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    """Retryable and unexpected failures never certify a changed skip state."""
    (tmp_path / "note.md").write_text("untitled\n")
    mgr, fts, _ = _make_index_mgr(tmp_path, tmp_path, required_frontmatter=["title"])
    mgr.build_index()
    before = mgr.skipped_files()
    refreshed: list[str] = []

    def fail(*_args: object, **_kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(index_module, "parse_note", fail)
    with pytest.raises(type(failure)):
        mgr.process_dirty_paths({"note.md"}, on_refreshed=refreshed.append)
    assert mgr.skipped_files() == before
    assert refreshed == []
    fts.close()


def test_append_created_skip_is_reported_after_refresh(tmp_path: Path) -> None:
    """An append's skip is reported after waiting for the native writer.

    The note arrives after the build, so only the append's dirty-path refresh
    can record it. Creating it through append is refused now (#1606); an
    append to an untitled note that already exists is allowed.
    """
    vault = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(read_only=False, required_frontmatter=["title"]),
    )
    try:
        vault.index.build_index()
        (tmp_path / "new.md").write_text("")
        result = vault.writer.append("new.md", "See [[target]].\n")
        assert result.created is False
        assert vault.index.wait_for_drain(timeout=5)
        status = vault.index.get_index_status()
        assert status["dirty_paths"] == 0
        assert status["skipped_files"] == [
            {
                "path": "new.md",
                "category": "missing_frontmatter",
                "detail": "missing: ['title']",
            }
        ]
        assert (tmp_path / "new.md").read_text() == "See [[target]].\n"
    finally:
        vault.close()


def test_dirty_skip_persists_before_graph_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later graph failure retains accurate completed per-path status."""
    (tmp_path / "note.md").write_text("untitled\n")
    mgr, fts, _ = _make_index_mgr(tmp_path, tmp_path, required_frontmatter=["title"])

    def fail() -> None:
        raise sqlite3.OperationalError("graph unavailable")

    monkeypatch.setattr(fts, "resolve_vault_wikilinks", fail)
    with pytest.raises(sqlite3.OperationalError, match="graph unavailable"):
        mgr.process_dirty_paths({"note.md"})
    assert [skip.path for skip in mgr.skipped_files()] == ["note.md"]
    fts.close()


@pytest.mark.parametrize("stage", ["hash", "stat", "tombstone"])
def test_failed_dirty_skip_recording_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    """Failed skip recording retains retry state without publishing a refresh."""
    path = tmp_path / "note.md"
    content = (
        "untitled\n" if stage == "tombstone" else "---\ntitle: [unclosed\n---\nbody\n"
    )
    path.write_text(content)
    tracker = ChangeTracker(tmp_path / "state.json")
    mgr, fts, _ = _make_index_mgr(
        tmp_path, tmp_path, tracker=tracker, required_frontmatter=["title"]
    )
    refreshed: list[str] = []
    error_type = sqlite3.OperationalError if stage == "tombstone" else OSError

    def fail(*_args: object, **_kwargs: object) -> None:
        raise error_type("synthetic recording failure")

    if stage == "hash":
        monkeypatch.setattr(index_module, "compute_file_hash", fail)
    elif stage == "stat":
        original_stat = Path.stat
        original_hash = index_module.compute_file_hash
        hashed = False

        def hash_and_arm(item: Path) -> str:
            nonlocal hashed
            digest = original_hash(item)
            hashed = True
            return digest

        def stat(item: Path, *args: object, **kwargs: object) -> stat_result:
            if item == path and hashed:
                raise OSError("synthetic recording failure")
            return original_stat(item, *args, **kwargs)

        monkeypatch.setattr(index_module, "compute_file_hash", hash_and_arm)
        monkeypatch.setattr(Path, "stat", stat)
    else:
        monkeypatch.setattr(fts, "upsert_tombstone", fail)
    with pytest.raises(error_type, match="synthetic recording failure"):
        mgr.process_dirty_paths({"note.md"}, on_refreshed=refreshed.append)
    assert mgr.skipped_files() == []
    assert refreshed == []
    fts.close()


@pytest.mark.parametrize(
    ("spelling", "pattern", "remains"),
    [
        ("note.md", "note.md", False),
        ("./note.md", "note.md", True),
        ("./note.md", "./*", True),
    ],
)
def test_excluding_dirty_skip_clears_status(
    tmp_path: Path, spelling: str, pattern: str, remains: bool
) -> None:
    """Dirty exclusions retain their lexical predicate and existing cleanup target."""
    (tmp_path / "note.md").write_text("untitled\n")
    tracker = ChangeTracker(tmp_path / "state.json")
    mgr, fts, _ = _make_index_mgr(
        tmp_path, tmp_path, tracker=tracker, required_frontmatter=["title"]
    )
    mgr.build_index()
    excluded, _, _ = _make_index_mgr(
        tmp_path,
        tmp_path,
        fts=fts,
        tracker=tracker,
        exclude_patterns=[pattern],
        required_frontmatter=["title"],
    )
    excluded.process_dirty_paths({spelling})
    assert [skip.path for skip in excluded.skipped_files()] == (
        ["note.md"] if remains else []
    )
    assert (fts.get_tombstone("note.md") is not None) is remains
    fts.close()


@pytest.mark.parametrize(
    ("pattern", "admitted"), [("blocked.md", False), ("other.md", True)]
)
def test_writer_dot_prefix_follows_canonical_exclusion(
    tmp_path: Path, pattern: str, admitted: bool
) -> None:
    """A ``./``-spelled write is excluded exactly as its canonical path is (#2605)."""
    vault = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(read_only=False, exclude_patterns=[pattern]),
    )
    try:
        vault.writer.write("./blocked.md", "---\ntitle: Written\n---\nbody\n")
        assert vault.index.wait_for_drain(timeout=5)
        assert (vault._fts.get_note("blocked.md") is not None) is admitted
    finally:
        vault.close()


def test_yaml_repaired_before_later_hash_is_reparsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later digest cannot certify repaired bytes as the earlier parse failure."""
    path = tmp_path / "note.md"
    path.write_text("---\ntitle: [unclosed\n---\nbody\n")
    mgr, fts, _ = _make_index_mgr(tmp_path, tmp_path)
    original_hash = index_module.compute_file_hash

    def repair_then_hash(item: Path) -> str:
        item.write_text("---\ntitle: Repaired\n---\nbody\n")
        return original_hash(item)

    monkeypatch.setattr(index_module, "compute_file_hash", repair_then_hash)
    mgr.process_dirty_paths({"note.md"})
    assert mgr.skipped_files()[0].category == "parse_error"
    mgr.reindex()
    assert mgr.skipped_files() == []
    assert fts.get_note("note.md") is not None
    fts.close()


@pytest.mark.parametrize(
    "operation", ["repair", "delete", "rename", "missing", "parse"]
)
def test_dot_prefixed_writer_path_clears_canonical_skip(
    tmp_path: Path, operation: str
) -> None:
    """A ``./`` writer spelling uses the scanner's status identity."""
    spelling = "./note.md"
    canonical = "note.md"
    # A write may not drop the title of a titled note (#1606), so the
    # "missing" case rewrites a note that already lacks it.
    initial = (
        "---\ntitle: Before\n---\nbody\n" if operation == "parse" else "untitled\n"
    )
    (tmp_path / canonical).write_text(initial)
    vault = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(read_only=False, required_frontmatter=["title"]),
    )
    try:
        vault.index.build_index()
        if operation == "repair":
            vault.writer.write(spelling, "---\ntitle: Repaired\n---\nbody\n")
        elif operation == "delete":
            vault.writer.delete(spelling)
        elif operation == "rename":
            vault.writer.rename(spelling, "moved.md")
        else:
            content = (
                "still untitled\n"
                if operation == "missing"
                else "---\ntitle: [unclosed\n---\nbody\n"
            )
            vault.writer.write(spelling, content)
        assert vault.index.wait_for_drain(timeout=5)
        expected = (
            [canonical]
            if operation in {"missing", "parse"}
            else ["moved.md"]
            if operation == "rename"
            else []
        )
        status = vault.index.get_index_status()
        assert [skip["path"] for skip in status["skipped_files"]] == expected
    finally:
        vault.close()


def test_ordinary_dirty_batch_reads_tracker_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Multiple valid dirty notes share one tracker snapshot."""
    tracker = ChangeTracker(tmp_path / "state.json")
    mgr, fts, _ = _make_index_mgr(tmp_path, tmp_path, tracker=tracker)
    tracker._save_state(
        {"unrelated.md": "indexed-hash"}, {"skipped.md": "skip-hash"}, {}
    )
    paths = {f"note-{number}.md" for number in range(4)}
    for path in paths:
        (tmp_path / path).write_text("# Valid\nbody\n")
    load = Mock(wraps=tracker._load_state)
    monkeypatch.setattr(tracker, "_load_state", load)
    mgr.process_dirty_paths(paths)
    assert load.call_count == 1
    fts.close()


def test_unreadable_tracker_still_refreshes_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A snapshot failure leaves status alone but never fails the FTS refresh."""
    tracker = ChangeTracker(tmp_path / "state.json")
    (tmp_path / "note.md").write_text("untitled\n")
    mgr, fts, _ = _make_index_mgr(
        tmp_path, tmp_path, tracker=tracker, required_frontmatter=["title"]
    )
    monkeypatch.setattr(
        tracker,
        "skipped_paths",
        Mock(side_effect=PermissionError("synthetic tracker read failure")),
    )
    update = Mock(wraps=tracker.update_skip)
    monkeypatch.setattr(tracker, "update_skip", update)
    refreshed: list[str] = []
    with caplog.at_level("WARNING", logger=index_module.__name__):
        mgr.process_dirty_paths({"note.md"}, on_refreshed=refreshed.append)
    assert refreshed == ["note.md"]
    assert fts.get_tombstone("note.md") is not None
    assert update.call_count == 0
    assert [r.msg for r in caplog.records] == [
        "skip_status_read_failed err=%s outcome=status_not_updated"
    ]
    assert _is_utc_timestamp(mgr.skip_status_stale_since)
    fts.close()


def _is_utc_timestamp(value: str | None) -> bool:
    """Whether *value* is an ISO 8601 timestamp in UTC."""
    if value is None:
        return False
    return datetime.fromisoformat(value).utcoffset() == timedelta(0)


def test_failed_skip_status_save_does_not_hold_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A failed skip-status save is logged and the refresh still completes (#2616)."""
    tracker = ChangeTracker(tmp_path / "state.json")
    (tmp_path / "note.md").write_text("untitled\n")
    mgr, fts, _ = _make_index_mgr(
        tmp_path, tmp_path, tracker=tracker, required_frontmatter=["title"]
    )
    assert mgr.skip_status_stale_since is None

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError("synthetic save failure")

    monkeypatch.setattr(tracker, "_save_state", fail)
    refreshed: list[str] = []
    with caplog.at_level("WARNING", logger=index_module.__name__):
        mgr.process_dirty_paths({"note.md"}, on_refreshed=refreshed.append)
    assert refreshed == ["note.md"]
    assert fts.get_tombstone("note.md") is not None
    assert mgr.skipped_files() == []
    assert [(r.msg, r.args[0]) for r in caplog.records] == [
        (
            "skip_status_update_failed path=%s err=%s outcome=status_not_updated",
            "note.md",
        )
    ]
    assert _is_utc_timestamp(mgr.skip_status_stale_since)
    fts.close()


def test_stale_skip_status_keeps_first_failure_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later failure does not move the time the status went stale."""
    tracker = ChangeTracker(tmp_path / "state.json")
    mgr, fts, _ = _make_index_mgr(tmp_path, tmp_path, tracker=tracker)
    monkeypatch.setattr(
        tracker, "skipped_paths", Mock(side_effect=OSError("synthetic read failure"))
    )
    (tmp_path / "note.md").write_text("# Note\n")
    mgr.process_dirty_paths({"note.md"})
    first = mgr.skip_status_stale_since
    monkeypatch.setattr(
        index_module, "_utc_now", lambda: datetime(2099, 1, 1, tzinfo=UTC)
    )
    mgr.process_dirty_paths({"note.md"})
    assert mgr.skip_status_stale_since == first
    fts.close()


@pytest.mark.parametrize("scan", ["reindex", "build_index"])
def test_full_scan_brings_stale_skip_status_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scan: str
) -> None:
    """A full scan records the skip the failed save missed and clears the marker."""
    tracker = ChangeTracker(tmp_path / "state.json")
    (tmp_path / "note.md").write_text("---\ntitle: Note\n---\nbody\n")
    mgr, fts, _ = _make_index_mgr(
        tmp_path, tmp_path, tracker=tracker, required_frontmatter=["title"]
    )
    mgr.build_index()
    (tmp_path / "note.md").write_text("untitled\n")
    with monkeypatch.context() as patch:
        patch.setattr(tracker, "_save_state", Mock(side_effect=OSError("full")))
        mgr.process_dirty_paths({"note.md"})
    assert mgr.skip_status_stale_since is not None
    getattr(mgr, scan)()
    assert mgr.skip_status_stale_since is None
    assert [skip.path for skip in mgr.skipped_files()] == ["note.md"]
    fts.close()


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root ignores permission bits",
)
@pytest.mark.parametrize("scan", ["reindex", "build_index"])
def test_incomplete_scan_keeps_skip_status_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scan: str
) -> None:
    """A scan that could not read a folder does not clear the marker."""
    tracker = ChangeTracker(tmp_path / "state.json")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "note.md").write_text("# Note\n")
    mgr, fts, _ = _make_index_mgr(tmp_path, tmp_path, tracker=tracker)
    mgr.build_index()
    with monkeypatch.context() as patch:
        patch.setattr(
            tracker,
            "skipped_paths",
            Mock(side_effect=OSError("synthetic read failure")),
        )
        mgr.process_dirty_paths({"sub/note.md"})
    stale = mgr.skip_status_stale_since
    assert stale is not None
    sub.chmod(0)
    try:
        getattr(mgr, scan)()
    finally:
        sub.chmod(0o755)
    assert mgr.skip_status_stale_since == stale
    fts.close()


def test_failed_scan_save_keeps_skip_status_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scan whose own state save fails leaves the marker set."""
    tracker = ChangeTracker(tmp_path / "state.json")
    mgr, fts, _ = _make_index_mgr(tmp_path, tmp_path, tracker=tracker)
    monkeypatch.setattr(
        tracker, "skipped_paths", Mock(side_effect=OSError("synthetic read failure"))
    )
    (tmp_path / "note.md").write_text("# Note\n")
    mgr.process_dirty_paths({"note.md"})
    stale = mgr.skip_status_stale_since
    monkeypatch.setattr(tracker, "_save_state", Mock(side_effect=OSError("full")))
    with pytest.raises(OSError, match="full"):
        mgr.reindex()
    assert mgr.skip_status_stale_since == stale
    fts.close()


def test_corrupt_tracker_state_does_not_stop_indexing(tmp_path: Path) -> None:
    """Writes still reach the index while the tracker state file is malformed."""
    source = tmp_path / "vault"
    source.mkdir()
    state = tmp_path / "state.json"
    vault = Vault(
        source_dir=source,
        settings=VaultSettings(
            read_only=False, required_frontmatter=["title"], state_path=state
        ),
    )
    try:
        vault.index.build_index()
        assert state.exists()
        state.write_text("{not json")
        vault.writer.write("good.md", "---\ntitle: Good\n---\nbody\n")
        # Created on disk and changed through the writer: a write may not
        # create a note without its title (#1606).
        (source / "untitled.md").write_text("")
        vault.writer.append("untitled.md", "no title\n")
        assert vault.index.wait_for_drain(timeout=5)
        assert vault._fts.get_note("good.md") is not None
        assert vault._fts.get_tombstone("untitled.md") is not None
        assert vault.index.get_index_status()["dirty_paths"] == 0
        assert state.read_text() == "{not json"
        vault.index.reindex()
        assert [s["path"] for s in vault.index.get_index_status()["skipped_files"]] == [
            "untitled.md"
        ]
    finally:
        vault.close()
