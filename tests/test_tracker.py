"""Unit tests for ChangeTracker (tracker.py)."""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from markdown_vault_core import tracker as tracker_module
from markdown_vault_core.tracker import ChangeTracker
from markdown_vault_core.types import Chunk, ParsedNote
from tests.fixtures.clock import FakeClock

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import IO, Any

_LOGGER = "markdown_vault_core.tracker"
_BOOM = {"category": "parse_error", "detail": "boom"}

needs_permission_bits = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root ignores permission bits",
)


def _write_md(directory: Path, name: str, content: str = "# Hello\n") -> Path:
    """Write a markdown file and return its path.

    Args:
        directory: Directory in which to create the file.
        name: Filename (relative to *directory*).
        content: File content. Defaults to a minimal markdown heading.

    Returns:
        Absolute path of the created file.
    """
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _sha(path: Path) -> str:
    """Return the SHA256 hex digest of *path*'s bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_note(path: str, content_hash: str) -> ParsedNote:
    """Create a minimal ParsedNote with the given path and hash.

    Args:
        path: Relative document path used as the state key.
        content_hash: SHA256 hex digest string.

    Returns:
        A :class:`ParsedNote` with one placeholder chunk.
    """
    return ParsedNote(
        path=path,
        frontmatter={},
        title="Title",
        chunks=[Chunk(heading=None, heading_level=0, content="body", start_line=0)],
        content_hash=content_hash,
        modified_at=1000.0,
    )


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    """An empty vault folder, beside the state file and not around it."""
    root = tmp_path / "vault"
    root.mkdir()
    return root


@pytest.fixture
def state_path(tmp_path: Path) -> Path:
    """Where the tracker keeps its state; the file does not exist yet."""
    return tmp_path / "state.json"


@pytest.fixture
def clock() -> FakeClock:
    """The clock :func:`tracker` waits on between reads."""
    return FakeClock()


@pytest.fixture
def tracker(state_path: Path, clock: FakeClock) -> ChangeTracker:
    """A tracker that keeps its state in a file."""
    return ChangeTracker(state_path, clock=clock)


def _state(state_path: Path) -> dict[str, Any]:
    """Return the saved state file, decoded."""
    state: dict[str, Any] = json.loads(state_path.read_text(encoding="utf-8"))
    return state


def _logged(caplog: pytest.LogCaptureFixture, level: int, *parts: str) -> bool:
    """Return whether one record at *level* holds every one of *parts*."""
    return any(
        r.levelno == level and all(part in r.getMessage() for part in parts)
        for r in caplog.records
    )


@pytest.mark.medium
class TestDetectChanges:
    def test_without_a_state_every_file_is_added(
        self, vault: Path, tracker: ChangeTracker
    ) -> None:
        for name in ("a.md", "sub/c.md", ".claude/test.md"):
            _write_md(vault, name)

        changes = tracker.detect_changes(vault)

        assert sorted(changes.added) == [".claude/test.md", "a.md", "sub/c.md"]
        assert changes.modified == []
        assert changes.deleted == []
        assert changes.unchanged == 0

    def test_non_default_glob_uses_raw_glob(
        self, vault: Path, tracker: ChangeTracker
    ) -> None:
        """A single-level ``*.md`` finds only the top-level file.

        The pruning walk serves the default ``**/*.md`` alone and would also
        return the nested file.
        """
        _write_md(vault, "top.md")
        _write_md(vault, "sub/deep.md")

        changes = tracker.detect_changes(vault, glob_pattern="*.md")

        assert changes.added == ["top.md"]

    def test_each_file_is_compared_with_its_saved_hash(
        self, vault: Path, tracker: ChangeTracker
    ) -> None:
        files = [_write_md(vault, n) for n in ("edit.md", "gone.md", "x.md", "y.md")]
        tracker.update_state([_make_note(f.name, _sha(f)) for f in files])
        files[0].write_text("modified content\n", encoding="utf-8")
        files[1].unlink()

        changes = tracker.detect_changes(vault)

        assert changes.added == []
        assert changes.modified == ["edit.md"]
        assert changes.deleted == ["gone.md"]
        assert changes.unchanged == 2


@pytest.mark.medium
class TestSavedState:
    def test_another_tracker_reads_the_saved_state(
        self, vault: Path, state_path: Path, tracker: ChangeTracker
    ) -> None:
        md = _write_md(vault, "persist.md")
        tracker.update_state([_make_note("persist.md", _sha(md))])

        changes = ChangeTracker(state_path).detect_changes(vault)

        assert changes.added == []
        assert changes.unchanged == 1

    def test_the_file_holds_versioned_maps(
        self, state_path: Path, tracker: ChangeTracker
    ) -> None:
        tracker.update_state([_make_note("check.md", "h1")], skipped={"skip.md": "h2"})

        assert _state(state_path) == {
            "version": 2,
            "indexed": {"check.md": "h1"},
            "skipped": {"skip.md": "h2"},
            "skip_reasons": {},
        }

    def test_missing_parent_folders_are_created(self, tmp_path: Path) -> None:
        deep = tmp_path / "a" / "b" / "c" / "state.json"

        ChangeTracker(deep).update_state([])

        assert deep.exists()

    def test_a_failed_save_leaves_no_temporary_file(
        self, tmp_path: Path, tracker: ChangeTracker, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("disk full")

        monkeypatch.setattr(json, "dump", fail)
        with pytest.raises(RuntimeError, match="disk full"):
            tracker.update_state([_make_note("a.md", "h")])

        assert list(tmp_path.iterdir()) == []

    def test_reset_removes_the_file(
        self, vault: Path, state_path: Path, tracker: ChangeTracker
    ) -> None:
        md = _write_md(vault, "reset.md")
        tracker.update_state([_make_note("reset.md", _sha(md))])

        tracker.reset()

        assert not state_path.exists()
        assert tracker.detect_changes(vault).added == ["reset.md"]

    def test_a_legacy_flat_map_loads_as_indexed(
        self, vault: Path, state_path: Path, tracker: ChangeTracker
    ) -> None:
        same = _write_md(vault, "same.md", "legacy content\n")
        _write_md(vault, "edited.md", "changed content\n")
        state_path.write_text(json.dumps({"same.md": _sha(same), "edited.md": "old"}))

        changes = tracker.detect_changes(vault)

        assert changes.added == []
        assert changes.modified == ["edited.md"]
        assert changes.unchanged == 1
        assert changes.skipped_unchanged == 0

    @needs_permission_bits
    def test_a_file_that_cannot_be_read_counts_as_no_state(
        self,
        vault: Path,
        state_path: Path,
        tracker: ChangeTracker,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        md = _write_md(vault, "a.md")
        tracker.update_state([_make_note("a.md", _sha(md))])
        state_path.chmod(0)

        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            changes = tracker.detect_changes(vault)

        assert changes.added == ["a.md"]
        assert _logged(caplog, logging.WARNING, "state_file_read_failed")

    @needs_permission_bits
    def test_a_refused_stat_warns_on_load_and_refuses_reset(
        self, vault: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A state that cannot be checked is not a missing one (#1625)."""
        _write_md(vault, "a.md")
        shut = tmp_path / "shut"
        shut.mkdir()
        shut.chmod(0)
        tracker = ChangeTracker(shut / "state.json")
        try:
            with caplog.at_level(logging.WARNING, logger=_LOGGER):
                assert tracker.detect_changes(vault).added == ["a.md"]
            with pytest.raises(PermissionError):
                tracker.reset()
        finally:
            shut.chmod(0o755)
        assert _logged(caplog, logging.WARNING, "state_file_read_failed")


@pytest.mark.medium
@pytest.mark.parametrize(
    "case",
    [
        pytest.param(("not json{{{", "state_file_read_failed"), id="not-json"),
        pytest.param(("[1, 2, 3]", "reason=not_object "), id="not-an-object"),
        *(
            pytest.param(
                (json.dumps({"version": 2, name: []}), "reason=not_object_maps"),
                id=f"{name}-not-an-object",
            )
            for name in ("indexed", "skipped", "skip_reasons")
        ),
    ],
)
def test_a_malformed_state_file_counts_as_no_state(
    vault: Path,
    state_path: Path,
    tracker: ChangeTracker,
    caplog: pytest.LogCaptureFixture,
    case: tuple[str, str],
) -> None:
    raw, logged = case
    _write_md(vault, "a.md")
    state_path.write_text(raw, encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        changes = tracker.detect_changes(vault)

    assert changes.added == ["a.md"]
    assert _logged(caplog, logging.WARNING, logged)


@pytest.mark.small
def test_reset_without_a_state_file_does_nothing(
    absent_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger=_LOGGER):
        ChangeTracker(absent_dir / "state.json").reset()

    assert _logged(caplog, logging.DEBUG, "reset_state_file_absent")


@pytest.mark.medium
class TestInMemoryState:
    """With no state path the tracker keeps its state in memory (#1693)."""

    def test_state_survives_between_scans_without_a_file(
        self, vault: Path, tmp_path: Path
    ) -> None:
        md = _write_md(vault, "mem.md")
        tracker = ChangeTracker(None)

        tracker.update_state([_make_note("mem.md", _sha(md))])
        changes = tracker.detect_changes(vault)

        assert changes.added == []
        assert changes.unchanged == 1
        assert sorted(p.name for p in tmp_path.rglob("*")) == ["mem.md", "vault"]

    def test_reset_forgets_the_state(self, vault: Path) -> None:
        md = _write_md(vault, "mem.md")
        tracker = ChangeTracker(None)
        tracker.update_state([_make_note("mem.md", _sha(md))])

        tracker.reset()

        assert tracker.detect_changes(vault).added == ["mem.md"]


@pytest.mark.medium
class TestSkippedFiles:
    @pytest.fixture
    def skipped(self, vault: Path, tracker: ChangeTracker) -> Path:
        """``skip.md``, recorded as skipped with its reason."""
        md = _write_md(vault, "skip.md", "no frontmatter\n")
        tracker.update_state(
            [], skipped={"skip.md": _sha(md)}, skip_reasons={"skip.md": _BOOM}
        )
        return md

    @pytest.mark.usefixtures("skipped")
    def test_an_unchanged_skip_is_counted_not_reported(
        self, vault: Path, tracker: ChangeTracker
    ) -> None:
        changes = tracker.detect_changes(vault)

        assert changes.added == []
        assert changes.modified == []
        assert changes.deleted == []
        assert changes.unchanged == 0
        assert changes.skipped_unchanged == 1

    def test_a_changed_skip_is_added_again(
        self, vault: Path, tracker: ChangeTracker, skipped: Path
    ) -> None:
        skipped.write_text("---\nname: now valid\n---\nbody\n", encoding="utf-8")

        changes = tracker.detect_changes(vault)

        assert changes.added == ["skip.md"]
        assert changes.modified == []
        assert changes.skipped_unchanged == 0

    def test_a_deleted_skip_is_dropped_not_reported(
        self, vault: Path, state_path: Path, tracker: ChangeTracker, skipped: Path
    ) -> None:
        skipped.unlink()

        changes = tracker.detect_changes(vault)
        tracker.update_state([])

        assert changes.deleted == []
        assert changes.skipped_unchanged == 0
        assert _state(state_path)["skipped"] == {}

    def test_an_unchanged_skip_is_carried_into_the_next_save(
        self, vault: Path, state_path: Path, tracker: ChangeTracker, skipped: Path
    ) -> None:
        tracker.detect_changes(vault)
        tracker.update_state([])

        assert _state(state_path)["skipped"] == {"skip.md": _sha(skipped)}
        assert tracker.skip_reasons() == {"skip.md": _BOOM}

    def test_the_carry_is_used_by_one_save(
        self, vault: Path, state_path: Path, tracker: ChangeTracker, skipped: Path
    ) -> None:
        """A full build saves without a scan before it: nothing stale returns."""
        tracker.detect_changes(vault)
        tracker.update_state([])
        skipped.unlink()

        tracker.update_state([])

        assert _state(state_path)["skipped"] == {}

    @pytest.mark.usefixtures("skipped")
    def test_a_checkpoint_leaves_the_carry_for_the_closing_save(
        self, vault: Path, state_path: Path, tracker: ChangeTracker
    ) -> None:
        """Otherwise the next scan would report the skip as added (#1535)."""
        tracker.detect_changes(vault)
        tracker.checkpoint_state([_make_note("good.md", "h1")])
        assert _state(state_path)["indexed"] == {"good.md": "h1"}

        tracker.update_state([_make_note("good.md", "h2")])

        state = _state(state_path)
        assert state["indexed"] == {"good.md": "h2"}
        assert "skip.md" in state["skipped"]
        assert "skip.md" in state["skip_reasons"]

    @needs_permission_bits
    def test_an_excluded_skip_is_not_carried(
        self, vault: Path, state_path: Path, tracker: ChangeTracker
    ) -> None:
        """Excluded files are invisible, under an unreadable folder too (#257)."""
        shut = vault / "sub"
        shut.mkdir()
        tracker.update_state([], skipped={"sub/bad.md": "h", "sub/other.md": "h"})
        shut.chmod(0)
        try:
            tracker.detect_changes(vault, exclude_patterns=["sub/bad.md"])
            tracker.update_state([])
        finally:
            shut.chmod(0o755)
        assert set(_state(state_path)["skipped"]) == {"sub/other.md"}


@pytest.mark.small
def test_an_indexed_path_loses_its_skip_with_the_reason() -> None:
    tracker = ChangeTracker(None)
    tracker.update_state([], skipped={"a.md": "h"}, skip_reasons={"a.md": _BOOM})
    assert tracker.skip_reasons() == {"a.md": _BOOM}

    tracker.update_state(
        [_make_note("a.md", "h")], skipped={"a.md": "h"}, skip_reasons={"a.md": _BOOM}
    )

    assert tracker.skipped_paths() == set()
    assert tracker.skip_reasons() == {}


@pytest.mark.medium
class TestSkipReasons:
    """The reasons are saved beside the skipped map (#775)."""

    def test_they_round_trip_through_the_state_file(
        self, state_path: Path, tracker: ChangeTracker
    ) -> None:
        tracker.update_state(
            [], skipped={"skip.md": "h"}, skip_reasons={"skip.md": _BOOM}
        )

        assert ChangeTracker(state_path).skip_reasons() == {"skip.md": _BOOM}

    def test_a_state_file_without_the_map_has_none(
        self, state_path: Path, tracker: ChangeTracker
    ) -> None:
        state_path.write_text('{"version": 2, "indexed": {}, "skipped": {"a.md": "h"}}')

        assert tracker.skip_reasons() == {}

    @pytest.mark.parametrize(
        "bad", ["not-a-dict", {"category": "parse_error"}], ids=["text", "no-detail"]
    )
    def test_only_a_malformed_reason_is_dropped(
        self,
        state_path: Path,
        tracker: ChangeTracker,
        caplog: pytest.LogCaptureFixture,
        bad: object,
    ) -> None:
        state_path.write_text(
            json.dumps(
                {
                    "version": 2,
                    "skipped": {"bad.md": "h", "good.md": "h"},
                    "skip_reasons": {"bad.md": bad, "good.md": _BOOM},
                }
            )
        )

        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            assert tracker.skip_reasons() == {"good.md": _BOOM}
        assert _logged(caplog, logging.WARNING, "skip_reason_malformed", "bad.md")


def _failing_hash(
    monkeypatch: pytest.MonkeyPatch, code: int, *, times: int | None = None
) -> list[Path]:
    """Make the tracker's file hash fail with errno *code*.

    Args:
        monkeypatch: The test's patcher.
        code: The ``errno`` value the read fails with.
        times: How many reads fail before they succeed; ``None`` for all.

    Returns:
        The path of every read, filled in as they come.
    """
    reads: list[Path] = []
    real: Callable[[Path], str] = tracker_module.compute_file_hash

    def failing(path: Path) -> str:
        reads.append(path)
        if times is None or len(reads) <= times:
            raise OSError(code, os.strerror(code))
        return real(path)

    monkeypatch.setattr(tracker_module, "compute_file_hash", failing)
    return reads


@pytest.mark.medium
class TestUnreadableFiles:
    @needs_permission_bits
    def test_an_unreadable_new_file_is_left_out_with_a_warning(
        self, vault: Path, tracker: ChangeTracker, caplog: pytest.LogCaptureFixture
    ) -> None:
        _write_md(vault, "ok.md")
        _write_md(vault, "locked.md").chmod(0)

        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            changes = tracker.detect_changes(vault)

        assert changes.added == ["ok.md"]
        assert _logged(caplog, logging.WARNING, "cannot_read_file", "locked.md")

    def test_a_file_outside_the_source_folder_is_left_out(
        self,
        vault: Path,
        tracker: ChangeTracker,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        outside = _write_md(vault.parent, "outside.md")
        monkeypatch.setattr(
            tracker_module, "iter_markdown_files", lambda *_a, **_kw: iter([outside])
        )

        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            changes = tracker.detect_changes(vault)

        assert changes.added == []
        assert _logged(caplog, logging.WARNING, "path_outside_source_dir")

    def test_a_read_that_runs_out_of_descriptors_once_is_retried(
        self,
        vault: Path,
        tracker: ChangeTracker,
        clock: FakeClock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Dropping the file would hide it until some later scan (#558)."""
        _write_md(vault, "new.md")
        reads = _failing_hash(monkeypatch, errno.EMFILE, times=1)

        assert tracker.detect_changes(vault).added == ["new.md"]
        assert len(reads) == 2
        assert clock.sleeps == [0.05]

    def test_a_read_that_keeps_running_out_is_left_out_at_error(
        self,
        vault: Path,
        tracker: ChangeTracker,
        clock: FakeClock,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _write_md(vault, "stuck.md")
        reads = _failing_hash(monkeypatch, errno.EMFILE)

        with caplog.at_level(logging.ERROR, logger=_LOGGER):
            changes = tracker.detect_changes(vault)

        assert changes.added == []
        assert len(reads) == 4
        assert clock.sleeps == [0.05, 0.1, 0.2]
        assert _logged(caplog, logging.ERROR, "stuck.md")

    def test_an_indexed_file_that_cannot_be_read_is_kept(
        self,
        vault: Path,
        tracker: ChangeTracker,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Reported as deleted, a live note would lose its rows (#831)."""
        md = _write_md(vault, "keep.md")
        tracker.update_state([_make_note("keep.md", _sha(md))])
        reads = _failing_hash(monkeypatch, errno.EACCES)

        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            changes = tracker.detect_changes(vault)

        assert changes.deleted == []
        assert changes.modified == []
        assert changes.unchanged == 1
        assert len(reads) == 1  # only a lack of descriptors is retried (#836)
        assert _logged(
            caplog, logging.WARNING, "hash_read_failed_keeping_indexed", "keep.md"
        )

    @needs_permission_bits
    def test_an_unreadable_folder_keeps_only_what_is_under_it(
        self, vault: Path, tracker: ChangeTracker
    ) -> None:
        """``a/locked`` is kept; ``a/lockedx`` only shares its spelling (#1625)."""
        rels = ("a/locked/n.md", "a/open.md", "a/lockedx/m.md")
        files = [_write_md(vault, rel) for rel in rels]
        tracker.update_state(
            [_make_note(rel, _sha(f)) for rel, f in zip(rels, files, strict=True)]
        )
        files[1].unlink()
        files[2].unlink()
        (vault / "a/locked").chmod(0)
        try:
            changes = tracker.detect_changes(vault)
        finally:
            (vault / "a/locked").chmod(0o755)
        assert sorted(changes.deleted) == ["a/lockedx/m.md", "a/open.md"]


@pytest.mark.medium
class TestExcludePatterns:
    """Excluded files are left out before they are read (#257)."""

    def test_excluded_files_are_not_read(
        self, vault: Path, tracker: ChangeTracker, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A folder is pruned from the walk; a single file is filtered after it."""
        for name in ("note.md", "draft.md", ".obsidian/cache.md"):
            _write_md(vault, name)
        reads = _failing_hash(monkeypatch, errno.EACCES, times=0)

        changes = tracker.detect_changes(
            vault, exclude_patterns=[".obsidian/**", "draft.md"]
        )

        assert changes.added == ["note.md"]
        assert reads == [vault / "note.md"]

    def test_an_indexed_path_now_excluded_is_not_reported(
        self, vault: Path, tracker: ChangeTracker
    ) -> None:
        """The reindex purges it with its vectors; as deleted it would leak them."""
        _write_md(vault, ".claude/old.md")
        tracker.update_state([_make_note(".claude/old.md", "h")])

        changes = tracker.detect_changes(vault, exclude_patterns=[".claude/**"])

        assert (changes.added, changes.modified, changes.deleted) == ([], [], [])


@pytest.mark.medium
def test_clearing_an_absent_skip_saves_nothing(
    state_path: Path, tracker: ChangeTracker
) -> None:
    tracker.update_skip("live.md")

    assert not state_path.exists()


@pytest.mark.small
def test_dirty_skip_updates_preserve_scan_state() -> None:
    """Per-path skip transitions preserve unrelated maps, carries and reparse markers."""
    tracker = ChangeTracker(None)
    reason = {"category": "encoding_error", "detail": "unrelated decode failure"}
    tracker._save_state(
        {"live.md": "old-live", "pending.md": "", "changed.md": "old-changed"},
        {"other.md": "other-hash"},
        {"other.md": reason},
    )
    tracker._skipped_carry = {"other.md": "other-hash"}
    tracker._skip_reasons_carry = {"other.md": reason}
    tracker._reparse_carry = {"pending.md"}
    tracker.update_skip(
        "changed.md",
        content_hash="skipped-hash",
        reason={"category": "missing_frontmatter", "detail": "missing: title"},
    )
    indexed, skipped, reasons = tracker._load_state()
    assert indexed == {"live.md": "old-live", "pending.md": ""}
    assert skipped == {"other.md": "other-hash", "changed.md": "skipped-hash"}
    assert reasons["other.md"] == reason
    tracker.update_skip("changed.md")
    tracker.update_skip("live.md")
    assert tracker._load_state() == (
        indexed,
        {"other.md": "other-hash"},
        {"other.md": reason},
    )
    assert tracker._skipped_carry == {"other.md": "other-hash"}
    assert tracker._skip_reasons_carry == {"other.md": reason}
    assert tracker._reparse_carry == {"pending.md"}
    notes = [_make_note("live.md", "new-live"), _make_note("pending.md", "new-pending")]
    tracker.checkpoint_state(notes)
    tracker.update_state(notes)
    assert tracker._load_state() == (
        {"live.md": "new-live", "pending.md": ""},
        {"other.md": "other-hash"},
        {"other.md": reason},
    )


@pytest.mark.medium
@pytest.mark.parametrize(
    "raw",
    [
        "{broken",
        "[]",
        '{"version": 3, "indexed": {"good.md": "hash"}}',
        '{"version": 2, "indexed": []}',
        '{"version": 2, "skipped": {"bad.md": null}}',
        '{"version": 2, "skip_reasons": []}',
        '{"version": 2, "skip_reasons": {"old.md": {"category": 7}}}',
        '{"good.md": null}',
    ],
)
def test_partial_skip_refuses_invalid_snapshot(
    state_path: Path, tracker: ChangeTracker, raw: str
) -> None:
    """A partial writer never replaces a snapshot it cannot preserve."""
    state_path.write_text(raw)
    with pytest.raises(ValueError):
        tracker.update_skip("new.md", content_hash="hash")
    assert state_path.read_text() == raw
    tracker.skip_reasons()  # Status remains best effort even for malformed state.


@pytest.mark.medium
def test_partial_skip_preserves_legacy_snapshot(
    state_path: Path, tracker: ChangeTracker
) -> None:
    """The valid legacy flat map is still a supported mutation input."""
    state_path.write_text('{"good.md": "hash"}')
    tracker.update_skip("new.md", content_hash="")
    assert tracker._load_state() == ({"good.md": "hash"}, {"new.md": ""}, {})


@pytest.mark.small
def test_batch_skip_membership_follows_successful_persistence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Later equivalent paths see transitions, and failed writes retain membership."""
    tracker = ChangeTracker(None)
    known = tracker.skipped_paths()
    tracker.update_skip("note.md", content_hash="", known_skips=known)
    assert known == {"note.md"}

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError("synthetic save failure")

    with monkeypatch.context() as patcher:
        patcher.setattr(tracker, "_save_state", fail)
        with pytest.raises(OSError, match="synthetic save"):
            tracker.update_skip("note.md", known_skips=known)
    assert known == {"note.md"}
    tracker.update_skip("note.md", known_skips=known)
    assert known == set()
    assert tracker._load_state() == ({}, {}, {})


@pytest.mark.medium
@pytest.mark.parametrize("operation", ["stat", "read"])
def test_partial_skip_refuses_failed_state_stat(
    state_path: Path,
    tracker: ChangeTracker,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    """An inaccessible snapshot is not mistaken for an absent first-run file."""
    path = state_path
    tracker._save_state({"good.md": "hash"}, {}, {})
    before = path.read_bytes()

    def fail_stat(_path: Path) -> bool:
        raise PermissionError("synthetic state failure")

    original_open = Path.open

    def fail_read(item: Path, *args: object, **kwargs: object) -> IO[Any]:
        if item == path:
            raise PermissionError("synthetic state failure")
        return original_open(item, *args, **kwargs)

    with monkeypatch.context() as patcher:
        if operation == "stat":
            patcher.setattr(tracker_module, "path_exists", fail_stat)
        else:
            patcher.setattr(Path, "open", fail_read)
        with pytest.raises(PermissionError, match="synthetic state"):
            tracker.update_skip("note.md", content_hash="hash")
        assert tracker.skip_reasons() == {}
    assert path.read_bytes() == before
