"""Hash-based change detection for markdown-vault-core."""

from __future__ import annotations

import errno
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from markdown_vault_core._clock import SYSTEM_CLOCK
from markdown_vault_core.hashing import compute_file_hash
from markdown_vault_core.types import ChangeSet, ParsedNote
from markdown_vault_core.utils import is_path_excluded
from markdown_vault_core.utils.fs import (
    GLOB_SYMLINK_KWARGS,
    could_be_regular_file,
    iter_markdown_files,
    path_exists,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from markdown_vault_core._clock import Clock

logger = logging.getLogger(__name__)

# Current on-disk state file format version. Version 2 splits the flat
# path → digest map into separate "indexed" and "skipped" maps (#665).
_STATE_VERSION = 2

# File-descriptor exhaustion is transient: a scan of a large tree under a busy
# file watcher opens many files in quick succession, and the next open usually
# succeeds. Retry the hash read a few times for these errnos before giving up
# so a momentary spike does not silently drop a brand-new file for the whole
# scan. Permanent OSErrors (EACCES, ENOENT, …) are not retried — a
# retry cannot help and would only slow the scan.
_TRANSIENT_HASH_ERRNOS = frozenset({errno.EMFILE, errno.ENFILE})
_HASH_RETRY_SLEEPS_S = (0.05, 0.1, 0.2)


class ChangeTracker:
    """Detects file additions, modifications, and deletions using SHA256 hashes.

    State is persisted as a JSON file with two maps of relative document path
    to last-seen SHA256 hex digest: ``indexed`` (files that made it into the
    index) and ``skipped`` (files seen on disk but deliberately not indexed,
    e.g. missing required frontmatter). A skipped file is only re-reported as
    added when its content changes, so it can be re-evaluated. Legacy state
    files (a flat path-to-hash object) load fine; all entries are treated as
    indexed. On the first run (no state file), every file on disk is treated
    as newly added.

    Example::

        tracker = ChangeTracker(Path("/data/vault/.markdown_vault_mcp/state.json"))
        changes = tracker.detect_changes(Path("/data/vault"))
        # process changes ...
        tracker.update_state(notes, skipped=newly_skipped)
    """

    def __init__(self, state_path: Path | None, *, clock: Clock = SYSTEM_CLOCK) -> None:
        """Initialise the tracker.

        Args:
            state_path: Path to the JSON state file. The file need not exist
                yet; the parent directory is created on first write. ``None``
                keeps the state in memory for this tracker's lifetime, which
                is what an in-memory index needs (#1693).
            clock: The clock the waits between hash retries run on.
        """
        self._clock = clock
        self._state_path = state_path
        # The saved state when there is no file to hold it.
        self._memory_state: (
            tuple[dict[str, str], dict[str, str], dict[str, dict[str, str]]] | None
        ) = None
        # Skipped entries from the last detect_changes() that are still on
        # disk with unchanged content; carried forward by update_state().
        self._skipped_carry: dict[str, str] = {}
        # Reasons for the carried-forward unchanged skips (parallel to
        # _skipped_carry); loaded from state so a surfaced skip keeps its
        # reason across scans that do not re-observe the failure (#775).
        self._skip_reasons_carry: dict[str, dict[str, str]] = {}
        # Indexed paths the last detect_changes() kept under an unreadable
        # directory whose recorded hash is the empty "re-parse me" marker a
        # forced build leaves (#1929). update_state() writes the marker back
        # over the index's hash, so it survives the scans that cannot read
        # the note.
        self._reparse_carry: set[str] = set()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def detect_changes(
        self,
        source_dir: Path,
        glob_pattern: str = "**/*.md",
        exclude_patterns: Sequence[str] | None = None,
    ) -> ChangeSet:
        """Compare files on disk against stored state and return the delta.

        Algorithm:

        1. Load existing state (empty maps if state file does not exist).
        2. Scan *source_dir* for all files matching *glob_pattern*.
        3. Compute SHA256 of each file's raw bytes.
        4. Categorise each path:

           - present on disk but absent from state → **added**
           - in indexed state and hash differs → **modified**
           - in indexed state and hash matches → **unchanged** (counted only)
           - in skipped state and hash matches → **skipped_unchanged**
             (counted only; not re-reported)
           - in skipped state and hash differs → **added** (re-evaluated;
             it may now qualify for indexing)
           - in indexed state but absent from disk → **deleted**
           - in skipped state but absent from disk → dropped silently (it
             was never indexed, so nothing needs deleting)
           - matches *exclude_patterns* → **filtered before hashing**: absent
             from every result list, including **deleted**. A path that was
             previously indexed and is now excluded is *withheld* from
             ``deleted`` (it is excluded, not removed) so the reindex
             stale-purge (#255) — which loads vectors before purging — remains
             its sole remover; reporting it as deleted would leak its
             embedding (#257).

        5. Return a :class:`~markdown_vault_core.types.ChangeSet`.

        Args:
            source_dir: Root directory of the markdown vault.
            glob_pattern: Glob pattern used to discover files, relative to
                *source_dir*. Defaults to ``"**/*.md"``.
            exclude_patterns: Glob patterns (matched against the relative POSIX
                path via :func:`~markdown_vault_core.utils.is_path_excluded`,
                which uses :func:`fnmatch.fnmatch` — use a ``**`` suffix such as
                ``.obsidian/**`` to match a whole subtree). Matching files are
                skipped before hashing, so excluded subtrees are neither hashed
                nor reported as changes (#257). ``None`` excludes nothing.

        Returns:
            A :class:`~markdown_vault_core.types.ChangeSet` describing the delta.
        """
        indexed_state, skipped_state, skip_reasons_state = self._load_state()

        # Build a mapping of relative path → sha256 for current disk contents.
        # For the default pattern, walk with directory pruning so excluded
        # subtrees (node_modules, .venv, …) are never descended; a non-default
        # glob_pattern falls back to the raw glob to preserve its semantics.
        unreadable_dirs: list[str] = []
        if glob_pattern == "**/*.md":
            discovered: Iterable[Path] = iter_markdown_files(
                source_dir,
                exclude_patterns,
                on_error=lambda exc: unreadable_dirs.append(
                    _rel_dir(exc.filename, source_dir)
                ),
            )
        else:
            discovered = source_dir.glob(glob_pattern, **GLOB_SYMLINK_KWARGS)
        disk_state: dict[str, str] = {}
        for abs_path in sorted(discovered):
            if not could_be_regular_file(abs_path):
                continue
            try:
                rel_str = abs_path.relative_to(source_dir).as_posix()
            except ValueError:
                logger.warning("path_outside_source_dir path=%s", abs_path)
                continue
            # Skip excluded subtrees before hashing — saves the I/O and keeps
            # them out of the ChangeSet (#257).
            if is_path_excluded(rel_str, exclude_patterns):
                continue
            try:
                content_hash = self._hash_with_retry(abs_path)
            except OSError as exc:
                prior = indexed_state.get(rel_str)
                if prior is not None:
                    # Already indexed: a failed re-hash must NOT drop it, or the
                    # file would be absent from disk_state and look "deleted"
                    # below, purging a live document from FTS and its embedding
                    # on a merely-unreadable-right-now file (transient EMFILE, or
                    # a still-present EACCES). Carry the prior hash forward so it
                    # counts as unchanged this scan and is re-hashed next scan
                    # (#831). A genuinely deleted file is absent from discovery
                    # on the next scan and reported deleted then.
                    disk_state[rel_str] = prior
                    logger.warning(
                        "hash_read_failed_keeping_indexed path=%s errno=%s error=%s",
                        abs_path,
                        exc.errno,
                        exc,
                    )
                    continue
                if exc.errno in _TRANSIENT_HASH_ERRNOS:
                    # A brand-new (unindexed) file that failed even after
                    # retries: nothing to carry forward, so it is dropped from
                    # this scan and retried on the next one. Surface it at ERROR
                    # so it is not lost among a busy watcher's INFO reindex
                    # summaries.
                    logger.error(
                        "hash_read_failed_after_retry path=%s errno=%s error=%s",
                        abs_path,
                        exc.errno,
                        exc,
                    )
                else:
                    logger.warning("cannot_read_file path=%s error=%s", abs_path, exc)
                continue
            disk_state[rel_str] = content_hash
        # A walk that could not enter a directory saw nothing under it, which
        # is not the same as nothing being there: keep what was indexed there
        # (#1625), exactly as a failed re-hash keeps its prior entry (#831).
        carried = _keep_unwalked(
            indexed_state,
            skipped_state,
            disk_state,
            _prefixes(unreadable_dirs),
            exclude_patterns,
        )
        self._reparse_carry = {path for path, prior in carried.items() if not prior}

        added: list[str] = []
        modified: list[str] = []
        unchanged: int = 0
        skipped_unchanged: int = 0
        self._skipped_carry = {}
        self._skip_reasons_carry = {}

        for rel_path, current_hash in disk_state.items():
            if rel_path in indexed_state:
                if indexed_state[rel_path] != current_hash:
                    modified.append(rel_path)
                else:
                    unchanged += 1
            elif rel_path in skipped_state:
                if skipped_state[rel_path] != current_hash:
                    # Content changed since the skip — re-evaluate it.
                    added.append(rel_path)
                else:
                    skipped_unchanged += 1
                    self._skipped_carry[rel_path] = current_hash
                    if rel_path in skip_reasons_state:
                        self._skip_reasons_carry[rel_path] = skip_reasons_state[
                            rel_path
                        ]
            else:
                added.append(rel_path)

        # An excluded path that was previously indexed is filtered out of
        # disk_state above, so it would otherwise look "deleted". It is not
        # deleted — it is excluded — and the reindex stale-purge (#255) is the
        # designated remover (it lazy-loads vectors before purging). Reporting
        # it as deleted instead would route it through the delete loop, which
        # does not load vectors, leaking its embedding (#257).
        deleted: list[str] = [
            rel_path
            for rel_path in indexed_state
            if rel_path not in disk_state
            and not is_path_excluded(rel_path, exclude_patterns)
        ]

        logger.debug(
            "detect_changes added=%d modified=%d deleted=%d unchanged=%d skipped=%d",
            len(added),
            len(modified),
            len(deleted),
            unchanged,
            skipped_unchanged,
        )

        return ChangeSet(
            added=added,
            modified=modified,
            deleted=deleted,
            unchanged=unchanged,
            skipped_unchanged=skipped_unchanged,
            walk_complete=not unreadable_dirs,
        )

    def _merge_state(
        self,
        notes: list[ParsedNote],
        skipped: dict[str, str] | None,
        skip_reasons: dict[str, dict[str, str]] | None,
    ) -> tuple[dict[str, str], dict[str, str], dict[str, dict[str, str]]]:
        """Merge *notes* with the carried skip maps into the three state maps.

        Reads the carries without consuming them, so the caller decides
        whether its write ends the pass: :meth:`update_state` clears them
        afterwards, :meth:`checkpoint_state` does not.

        Args:
            notes: Parsed notes whose ``path`` and ``content_hash`` form the
                new indexed state.
            skipped: Newly observed skipped paths, or ``None``.
            skip_reasons: Newly observed skip reasons, or ``None``.

        Returns:
            Tuple of ``(indexed, skipped, skip_reasons)`` maps, with indexed
            paths removed from skipped and reasons clamped to the skipped keys.
        """
        new_indexed = {note.path: note.content_hash for note in notes}
        for path in self._reparse_carry & new_indexed.keys():
            new_indexed[path] = ""
        new_skipped = {
            path: content_hash
            for path, content_hash in {
                **self._skipped_carry,
                **(skipped or {}),
            }.items()
            if path not in new_indexed
        }
        merged_reasons = {
            **self._skip_reasons_carry,
            **(skip_reasons or {}),
        }
        new_skip_reasons = {
            path: reason
            for path, reason in merged_reasons.items()
            if path in new_skipped
        }
        return new_indexed, new_skipped, new_skip_reasons

    def update_state(
        self,
        notes: list[ParsedNote],
        skipped: dict[str, str] | None = None,
        skip_reasons: dict[str, dict[str, str]] | None = None,
    ) -> None:
        """Persist the current hash state derived from *notes*.

        Overwrites the entire state file. The indexed map comes from *notes*;
        the skipped map merges the unchanged skipped entries observed by the
        preceding :meth:`detect_changes` call with *skipped*. The
        ``skip_reasons`` map is maintained in lockstep: it merges the carried
        reasons with *skip_reasons* and is then restricted to exactly the keys
        of the new skipped map, so a path that indexes successfully or leaves
        the skipped set also loses its reason (#775).

        Args:
            notes: Parsed notes whose ``path`` and ``content_hash`` attributes
                form the new indexed state. Any indexed paths not in this list
                are dropped from state (treated as deleted on the next scan).
            skipped: Mapping of relative path to SHA256 hex digest for files
                seen during this scan but deliberately not indexed (missing
                required frontmatter, excluded, unparseable). Indexed paths
                always win: any path also present in *notes* is dropped.
            skip_reasons: Mapping of relative path to a ``{"category",
                "detail"}`` dict for the surfaced deterministic skips observed
                this scan. Merged with the carried reasons and clamped to the
                new skipped key set. ``None`` records no new reasons.
        """
        new_indexed, new_skipped, new_skip_reasons = self._merge_state(
            notes, skipped, skip_reasons
        )
        self._save_state(new_indexed, new_skipped, new_skip_reasons)
        # The carries are consumed by exactly one update_state call; clearing
        # them keeps a later call without a fresh detect_changes (e.g. a full
        # build_index) from merging stale entries into its snapshot.
        self.clear_carries()
        logger.debug(
            "update_state_wrote_state indexed=%d skipped=%d skip_reasons=%d",
            len(new_indexed),
            len(new_skipped),
            len(new_skip_reasons),
        )

    def checkpoint_state(
        self,
        notes: list[ParsedNote],
        skipped: dict[str, str] | None = None,
        skip_reasons: dict[str, dict[str, str]] | None = None,
    ) -> None:
        """Persist a mid-pass snapshot without ending the pass.

        The same write as :meth:`update_state`, except the carried skip maps
        survive it. A reindex writes several checkpoints and exactly one
        closing ``update_state``, and only that last call may consume the
        carries left by :meth:`detect_changes` — a checkpoint that consumed
        them would drop every unchanged skipped file from the final snapshot,
        which the next scan would then re-report as added (#1535).

        Args:
            notes: Parsed notes forming this snapshot's indexed state. For an
                in-progress reindex these come from the index's current
                contents, which is what has actually been committed so far
                (durable against process death; not against a power loss or
                kernel crash, since the FTS write and this state write are
                not fsynced together).
            skipped: Newly observed skipped paths so far, or ``None``.
            skip_reasons: Newly observed skip reasons so far, or ``None``.
        """
        new_indexed, new_skipped, new_skip_reasons = self._merge_state(
            notes, skipped, skip_reasons
        )
        self._save_state(new_indexed, new_skipped, new_skip_reasons)
        logger.debug(
            "checkpoint_state_snapshot indexed=%d skipped=%d",
            len(new_indexed),
            len(new_skipped),
        )

    def clear_carries(self) -> None:
        """Forget what the last :meth:`detect_changes` carried forward.

        A pass that ends without :meth:`update_state` (a refused reindex)
        leaves its carries behind; a full build, which runs no
        :meth:`detect_changes` of its own, clears them before it starts so
        its state write holds only what it saw (#1929).
        """
        self._skipped_carry = {}
        self._skip_reasons_carry = {}
        self._reparse_carry = set()

    def reset(self) -> None:
        """Delete the state file so the next scan treats all files as added.

        If the state file does not exist, this is a no-op. Without a state
        path, the in-memory state is dropped instead.

        Raises:
            OSError: If the state file cannot be statted or removed (#1625).
        """
        self.clear_carries()
        if self._state_path is None:
            self._memory_state = None
            return
        if path_exists(self._state_path):
            self._state_path.unlink()
            logger.debug("reset_deleted_state_file path=%s", self._state_path)
        else:
            logger.debug("reset_state_file_absent")

    def skip_reasons(self) -> dict[str, dict[str, str]]:
        """Return the persisted surfaced-skip reasons (path → category/detail).

        Reads the state file fresh on each call (best-effort, non-blocking:
        a missing or malformed file yields ``{}``), so callers see the reasons
        recorded by the latest build/reindex/dirty refresh, across restarts.

        Returns:
            Mapping of relative POSIX path to a ``{"category", "detail"}`` dict.
            Empty when nothing was skipped for a surfaced reason.
        """
        _indexed, _skipped, skip_reasons = self._load_state()
        return skip_reasons

    def update_skip(
        self,
        path: str,
        *,
        content_hash: str | None = None,
        reason: dict[str, str] | None = None,
        known_skips: set[str] | None = None,
    ) -> None:
        """Record or clear one dirty path's skip without replacing scan state.

        A recorded skip replaces that path's indexed hash. Clearing a skip
        leaves indexed hashes unchanged, so successful dirty refreshes keep
        their existing reindex and embedding lifecycle. Scan carries and
        pending reparse markers are untouched; the index writer serializes
        dirty refreshes with scans.

        Args:
            path: Vault-relative POSIX path successfully refreshed in FTS.
            content_hash: Hash of the skipped bytes, ``""`` to force a scan retry
                when their hash is unknown, or ``None`` to clear.
            reason: Surfaced category/detail for a recorded skip, if any.
            known_skips: Batch-local snapshot from :meth:`skipped_paths`, updated
                after successful persistence. Avoids reads for absent clears.

        Raises:
            OSError: If reading or persisting state fails; the dirty refresh
                logs it and marks skip status stale (#2616).
            ValueError: If existing state cannot safely be partially updated.
        """
        if content_hash is None and known_skips is not None and path not in known_skips:
            return
        indexed, skipped, reasons = self._load_state(strict=True)
        if content_hash is None and path not in skipped and path not in reasons:
            return
        skipped.pop(path, None)
        reasons.pop(path, None)
        if content_hash is not None:
            indexed.pop(path, None)
            skipped[path] = content_hash
            if reason is not None:
                reasons[path] = reason
        self._save_state(indexed, skipped, reasons)
        if known_skips is not None:
            if content_hash is None:
                known_skips.discard(path)
            else:
                known_skips.add(path)

    def skipped_paths(self) -> set[str]:
        """Read a strict skip-membership snapshot for one serialized dirty batch.

        Returns:
            Paths in either persisted skip map, including skips without reasons.

        Raises:
            OSError: If existing state cannot be read.
            ValueError: If existing state cannot safely be partially updated.
        """
        _indexed, skipped, reasons = self._load_state(strict=True)
        return skipped.keys() | reasons.keys()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _load_state(
        self,
        *,
        strict: bool = False,
    ) -> tuple[dict[str, str], dict[str, str], dict[str, dict[str, str]]]:
        """Load the persisted state from disk.

        Supports two formats: the current versioned object
        (``{"version": 2, "indexed": {...}, "skipped": {...},
        "skip_reasons": {...}}``) and the legacy flat mapping of path to
        digest, which is loaded with every entry treated as indexed.

        Args:
            strict: Refuse unreadable, malformed or unsupported snapshots before
                a partial mutation. Status and full-scan reads remain best effort.

        Returns:
            Tuple of ``(indexed, skipped, skip_reasons)``. ``indexed`` and
            ``skipped`` map relative document path to SHA256 hex digest;
            ``skip_reasons`` maps relative path to a ``{"category", "detail"}``
            dict for the surfaced deterministic skips (#775). All three are
            empty when the state file does not exist or is malformed; a
            version-2 file lacking ``skip_reasons`` loads it as ``{}``.
        """
        if self._state_path is None:
            if self._memory_state is None:
                return {}, {}, {}
            mem_indexed, mem_skipped, mem_reasons = self._memory_state
            return (
                dict(mem_indexed),
                dict(mem_skipped),
                {path: dict(reason) for path, reason in mem_reasons.items()},
            )
        try:
            present = path_exists(self._state_path)
        except OSError as exc:
            if strict:
                raise
            # Same outcome as an unreadable file below, and said at WARNING;
            # on 3.14 exists() would have called it missing at DEBUG (#1625).
            logger.warning(
                "state_file_read_failed path=%s error=%s outcome=all_added",
                self._state_path,
                exc,
            )
            return {}, {}, {}
        if not present:
            logger.debug(
                "state_file_missing path=%s outcome=all_added", self._state_path
            )
            return {}, {}, {}
        try:
            with self._state_path.open(encoding="utf-8") as fh:
                state = json.load(fh)
            if not isinstance(state, dict):
                if strict:
                    raise ValueError("Tracker state must be an object")
                logger.warning(
                    "state_file_malformed path=%s reason=not_object outcome=reset",
                    self._state_path,
                )
                return {}, {}, {}
            if state.get("version") == _STATE_VERSION:
                indexed = state.get("indexed", {})
                skipped = state.get("skipped", {})
                skip_reasons = state.get("skip_reasons", {})
                if (
                    not isinstance(indexed, dict)
                    or not isinstance(skipped, dict)
                    or not isinstance(skip_reasons, dict)
                ):
                    if strict:
                        raise ValueError("Malformed tracker state maps")
                    logger.warning(
                        "state_file_malformed path=%s reason=not_object_maps "
                        "outcome=reset",
                        self._state_path,
                    )
                    return {}, {}, {}
                if strict:
                    self._validate_mutation_entries(indexed, skipped, skip_reasons)
                reasons = (
                    skip_reasons
                    if strict
                    else self._sanitize_skip_reasons(skip_reasons)
                )
                return indexed, skipped, reasons
            # Legacy flat format: every entry is an indexed path → digest.
            if strict:
                if "version" in state:
                    raise ValueError("Unsupported tracker state version")
                self._validate_mutation_entries(state, {}, {})
            return state, {}, {}
        except (OSError, json.JSONDecodeError) as exc:
            if strict:
                raise
            logger.warning(
                "state_file_read_failed path=%s error=%s outcome=all_added",
                self._state_path,
                exc,
            )
            return {}, {}, {}

    @staticmethod
    def _validate_mutation_entries(
        indexed: dict[str, object],
        skipped: dict[str, object],
        reasons: dict[str, object],
    ) -> None:
        """Refuse malformed entries before a partial write of decoded maps."""
        for entries in (indexed, skipped):
            if any(
                not isinstance(path, str) or not isinstance(digest, str)
                for path, digest in entries.items()
            ):
                raise ValueError("Malformed tracker hash map")
        for reason in reasons.values():
            if (
                not isinstance(reason, dict)
                or not isinstance(reason.get("category"), str)
                or not isinstance(reason.get("detail"), str)
                or any(not isinstance(value, str) for value in reason.values())
            ):
                raise ValueError("Malformed tracker skip reason")

    @staticmethod
    def _sanitize_skip_reasons(
        raw: dict[str, object],
    ) -> dict[str, dict[str, str]]:
        """Drop malformed skip-reason entries, keeping only well-formed ones.

        A well-formed entry maps a path to a ``{"category": str, "detail":
        str}`` dict. Entries whose value is not such a dict — from
        format-version skew, a manual edit, or corruption — are dropped with a
        ``WARNING`` so a single bad entry cannot raise out of the
        never-blocking ``get_index_status`` read path (#775).

        Args:
            raw: The ``skip_reasons`` map as loaded from the state file; its
                values are untrusted.

        Returns:
            A map containing only entries with a valid ``{category, detail}``
            string dict.
        """
        clean: dict[str, dict[str, str]] = {}
        for path, reason in raw.items():
            if (
                isinstance(reason, dict)
                and isinstance(reason.get("category"), str)
                and isinstance(reason.get("detail"), str)
            ):
                clean[path] = {
                    "category": reason["category"],
                    "detail": reason["detail"],
                }
            else:
                logger.warning(
                    "skip_reason_malformed path=%s reason=%r outcome=dropped",
                    path,
                    reason,
                )
        return clean

    def _save_state(
        self,
        indexed: dict[str, str],
        skipped: dict[str, str],
        skip_reasons: dict[str, dict[str, str]],
    ) -> None:
        """Write the indexed, skipped, and skip_reasons maps to state as JSON.

        Creates parent directories if they do not exist. Without a state path
        the maps are kept in memory instead.

        Args:
            indexed: Mapping of relative document path to SHA256 hex digest
                for documents present in the index.
            skipped: Mapping of relative document path to SHA256 hex digest
                for files seen on disk but deliberately not indexed.
            skip_reasons: Mapping of relative document path to a
                ``{"category", "detail"}`` dict for the surfaced deterministic
                skips (#775). A strict subset of ``skipped``.
        """
        if self._state_path is None:
            self._memory_state = (
                dict(indexed),
                dict(skipped),
                {path: dict(reason) for path, reason in skip_reasons.items()},
            )
            return
        state = {
            "version": _STATE_VERSION,
            "indexed": indexed,
            "skipped": skipped,
            "skip_reasons": skip_reasons,
        }
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_path = tempfile.mkstemp(dir=self._state_path.parent, suffix=".tmp")
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, indent=2, sort_keys=True)
            Path(tmp_path).replace(self._state_path)
        except:
            Path(tmp_path).unlink(missing_ok=True)
            raise
        logger.debug(
            "state_saved indexed=%d skipped=%d skip_reasons=%d path=%s",
            len(indexed),
            len(skipped),
            len(skip_reasons),
            self._state_path,
        )

    def _hash_with_retry(self, path: Path) -> str:
        """Hash *path*, retrying briefly on transient file-descriptor exhaustion.

        A busy file watcher rescans the whole tree on every event, opening many
        files in quick succession; a momentary ``EMFILE``/``ENFILE`` should not
        drop a file for the entire scan when the next open would succeed (#558).
        Retries only the transient errnos in :data:`_TRANSIENT_HASH_ERRNOS`;
        every other ``OSError`` (``EACCES``, ``ENOENT``, …) propagates on the
        first failure, mirroring :func:`_retry_on_sqlite_locked`'s
        discriminate-then-retry idiom.

        Args:
            path: Absolute path to the file to hash.

        Returns:
            Lowercase hex-encoded SHA256 digest.

        Raises:
            OSError: The last error if a transient failure outlasts every
                retry, or immediately for any non-transient ``OSError``.
        """
        attempt = 0
        while True:
            try:
                return self._compute_hash(path)
            except OSError as exc:
                if exc.errno not in _TRANSIENT_HASH_ERRNOS:
                    raise
                if attempt >= len(_HASH_RETRY_SLEEPS_S):
                    raise
                sleep_s = _HASH_RETRY_SLEEPS_S[attempt]
                logger.debug(
                    "hash_read_retry path=%s errno=%s backoff_s=%s",
                    path,
                    exc.errno,
                    sleep_s,
                )
                self._clock.sleep(sleep_s)
                attempt += 1

    def _compute_hash(self, path: Path) -> str:
        """Compute the SHA256 hex digest of *path* using chunked reads.

        Delegates to :func:`~markdown_vault_core.hashing.compute_file_hash`.

        Args:
            path: Absolute path to the file to hash.

        Returns:
            Lowercase hex-encoded SHA256 digest.

        Raises:
            OSError: If the file cannot be opened or read.
        """
        return compute_file_hash(path)


def _rel_dir(filename: object, source_dir: Path) -> str:
    """Return the vault-relative POSIX form of an unreadable directory.

    ``""`` stands for the vault root, which covers every path; a directory the
    walk reports outside *source_dir* (or none at all) is treated the same,
    since nothing narrower is known.
    """
    try:
        raw = os.fsdecode(filename)  # type: ignore[arg-type]
        return Path(raw).relative_to(source_dir).as_posix()
    except (TypeError, ValueError):
        return ""


def _keep_unwalked(
    indexed_state: dict[str, str],
    skipped_state: dict[str, str],
    disk_state: dict[str, str],
    prefixes: tuple[str, ...],
    exclude_patterns: Sequence[str] | None,
) -> dict[str, str]:
    """Carry recorded entries under an unreadable directory into *disk_state*.

    Mutates *disk_state* so those paths read as unchanged rather than deleted
    (#1625): indexed notes stay indexed, and skipped ones stay skipped with
    their reasons, so their tombstones keep the vectors they hold (#1929). A
    skipped path that is now excluded is not carried: excluded files are
    invisible (#257), and an indexed one is purged by the reindex instead.

    Returns:
        The carried indexed entries, path to recorded hash.
    """
    if not prefixes:
        return {}
    carried = _unwalked(indexed_state, disk_state, prefixes)
    disk_state.update(carried)
    disk_state.update(
        (path, prior)
        for path, prior in _unwalked(skipped_state, disk_state, prefixes).items()
        if not is_path_excluded(path, exclude_patterns)
    )
    return carried


def _unwalked(
    state: dict[str, str], disk_state: dict[str, str], prefixes: tuple[str, ...]
) -> dict[str, str]:
    return {
        rel_path: prior
        for rel_path, prior in state.items()
        if rel_path not in disk_state and is_under(rel_path, prefixes)
    }


def _prefixes(rel_dirs: Iterable[str]) -> tuple[str, ...]:
    return tuple("" if d in ("", ".") else d + "/" for d in rel_dirs)


def unread_prefixes(errors: Iterable[OSError], source_dir: Path) -> tuple[str, ...]:
    """Return the path prefixes a walk's unreadable directories cover.

    Args:
        errors: The directory errors the walk reported.
        source_dir: The vault root the walk started from.

    Returns:
        One prefix per error: ``""`` for the vault root (or a directory
        outside it), which covers every path, otherwise ``"<rel>/"``.
    """
    return _prefixes(_rel_dir(exc.filename, source_dir) for exc in errors)


def is_under(rel_path: str, prefixes: tuple[str, ...]) -> bool:
    """Return whether *rel_path* lies under one of *prefixes*.

    Args:
        rel_path: A vault-relative POSIX path.
        prefixes: Prefixes from :func:`unread_prefixes`.

    Returns:
        ``True`` when a prefix starts *rel_path*; ``False`` for no prefixes.
    """
    return any(rel_path.startswith(prefix) for prefix in prefixes)
