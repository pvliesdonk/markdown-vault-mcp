"""The file-backed answer to "is this note still there?" (#1785).

A ``stat`` classified by errno, as the spec's ``SourceProbe`` says: a path
that does not exist, or names something that is not a regular file, is
*absent*; a stat the file system refuses is *unavailable*, as is any path
under a source root that is not a statable, listable directory holding at
least one entry: an unmounted volume, or the empty mount point it leaves,
must remove nothing (#1791). *Present* carries the file's content hash, the
keyword index's token, so it reads the file; the deletion rule only asks
about paths the keyword index holds no rows for.

:class:`FileContentEnumerator` answers the other store question, which
content the server serves (#1442): every note and attachment within the
served set, never the vault metadata the file store keeps in files of
reserved names (the conventions files, the templates folder).
"""

from __future__ import annotations

import logging
import os
import stat as stat_module
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from markdown_vault_mcp._path_policy import PathPolicy, real_vault_path
from markdown_vault_mcp.config_sections.vault_settings import (
    DEFAULT_CONVENTIONS_FILE,
    conventions_filenames,
)
from markdown_vault_mcp.exceptions import VaultUnavailableError
from markdown_vault_mcp.hashing import compute_file_hash
from markdown_vault_mcp.types import (
    ContentEntry,
    ContentKind,
    ContentListing,
    SourceState,
)
from markdown_vault_mcp.utils.content_kind import (
    effective_attachment_extensions,
    has_md_suffix,
    is_allowed_artifact,
    is_note,
)
from markdown_vault_mcp.utils.fs import _WALK_FOLLOWLINKS, is_regular_file
from markdown_vault_mcp.utils.text import read_text_utf8

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from markdown_vault_mcp.types import RevisionToken

logger = logging.getLogger(__name__)


class FileSourceProbe:
    """Answers :class:`~markdown_vault_mcp.interfaces.SourceProbe` from a directory.

    Args:
        source_dir: The vault's root directory.
    """

    def __init__(self, source_dir: Path) -> None:
        self._source_dir = source_dir

    def probe(self, path: str) -> SourceState:
        """Return whether *path* is present (with its content hash), absent or unavailable.

        Args:
            path: Vault-relative path.

        Returns:
            The source's answer.
        """
        if not self._root_available():
            return SourceState("unavailable")
        target = self._source_dir / path
        try:
            st = target.stat()
        except (FileNotFoundError, NotADirectoryError):
            return SourceState("absent")
        except OSError as exc:
            logger.debug("source_probe_stat_refused path=%s err=%s", path, exc)
            return SourceState("unavailable")
        if not stat_module.S_ISREG(st.st_mode) or not self._named_exactly(path):
            return SourceState("absent")
        try:
            return SourceState("present", compute_file_hash(target))
        except OSError as exc:
            logger.debug("source_probe_read_refused path=%s err=%s", path, exc)
            return SourceState("unavailable")

    def _named_exactly(self, path: str) -> bool:
        """Whether every component of *path* is listed under its exact name.

        On a case-insensitive file system a stat of ``Notes/Foo.md`` succeeds
        after ``Notes/`` became ``notes/`` or ``Foo.md`` became ``foo.md``;
        only the listings tell the old name is gone, so its vectors are not
        kept as a keyword gap (#1785). One listing per component, and the
        probe only sees paths the keyword index holds no rows for.
        """
        current = self._source_dir
        for part in PurePosixPath(path).parts:
            try:
                if not any(entry.name == part for entry in current.iterdir()):
                    return False
            except OSError:
                return True  # the stat succeeded: a listing error is not absence
            current = current / part
        return True

    def _root_available(self) -> bool:
        """Whether the root is a directory that holds anything at all (see :func:`holds_entries`)."""
        return holds_entries(self._source_dir)


class FileContentEnumerator:
    """Lists the content a directory serves: its notes and attachments (#1442).

    The walk stays within the served set: a folder or file the path policy
    closes, by its spelling or by where a link leads, is neither entered nor
    listed. Folder links are followed on the Python versions where the
    index's walk follows them (:data:`~markdown_vault_mcp.utils.fs.GLOB_SYMLINK_KWARGS`),
    and a link to a file is listed under its own path, as the file it names.
    Vault metadata is not content: no file named as a conventions file, at any
    depth, and nothing in the templates folder is listed, judged like the
    served set by the spelling and by where a link leads.

    Args:
        source_dir: The vault's root directory.
        policy: What the server serves; ``None`` serves the default set,
            every path but the dot paths and ``.git``.
        conventions_file: The configured conventions filename; every name
            :func:`~markdown_vault_mcp.config_sections.vault_settings.conventions_filenames`
            gives for it is metadata. ``None`` configures none.
        templates_folder: The vault-relative templates folder, or ``None``.
        attachment_extensions: The attachment allowlist, as configured
            (``None`` for the default set).
    """

    def __init__(
        self,
        source_dir: Path,
        *,
        policy: PathPolicy | None = None,
        conventions_file: str | None = DEFAULT_CONVENTIONS_FILE,
        templates_folder: str | None = None,
        attachment_extensions: Sequence[str] | None = None,
    ) -> None:
        self._source_dir = source_dir
        self._policy = policy if policy is not None else PathPolicy(source_dir)
        self._metadata_names = frozenset(conventions_filenames(conventions_file))
        self._templates = (templates_folder or "").strip("/")
        self._extensions = effective_attachment_extensions(attachment_extensions)

    def list_content(self, *, versions: bool = False) -> ContentListing:
        """Walk the served content and say whether every folder was read.

        Args:
            versions: Also read each entry's content version, which reads
                every file whole; off by default.

        Returns:
            The entries sorted by path. A root that is missing, not a folder,
            unlistable or empty (:func:`holds_entries`) gives no entries and
            an incomplete walk, as does any folder the walk could not read.
        """
        if not holds_entries(self._source_dir):
            return ContentListing((), complete=False)
        root = os.fspath(self._source_dir)
        failures: list[OSError] = []

        def _unreadable(exc: OSError) -> None:
            logger.warning(
                "content_walk_dir_unreadable path=%s error=%s", exc.filename, exc
            )
            failures.append(exc)

        entries: list[ContentEntry] = []
        for dirpath, dirnames, filenames in os.walk(
            root, onerror=_unreadable, followlinks=_WALK_FOLLOWLINKS
        ):
            rel_dir = PurePosixPath(os.path.relpath(dirpath, root)).as_posix()
            prefix = "" if rel_dir == "." else f"{rel_dir}/"
            dirnames[:] = [d for d in dirnames if self._serves_folder(prefix + d)]
            for name in filenames:
                entry = self._entry(prefix + name, versions=versions)
                if entry is not None:
                    entries.append(entry)
        entries.sort(key=lambda entry: entry.path)
        return ContentListing(tuple(entries), complete=not failures)

    def _serves_folder(self, rel: str) -> bool:
        """Whether the walk enters folder *rel*: served, and not the templates."""
        return not self._in_templates(self._spellings(rel)) and not (
            self._policy.closes(rel)
        )

    def _spellings(self, rel: str) -> tuple[str, ...]:
        """*rel* as spelled and, for a link, where it leads inside the vault."""
        real = real_vault_path(self._source_dir, rel)
        return (rel,) if real is None or real == rel else (rel, real)

    def _in_templates(self, spellings: tuple[str, ...]) -> bool:
        """Whether any of *spellings* is the templates folder or lies in it."""
        folder = self._templates
        return bool(folder) and any(
            p == folder or p.startswith(f"{folder}/") for p in spellings
        )

    def _is_metadata(self, rel: str) -> bool:
        """Whether file *rel*, or the file a link at *rel* names, is vault metadata."""
        spellings = self._spellings(rel)
        return self._in_templates(spellings) or any(
            PurePosixPath(p).name in self._metadata_names for p in spellings
        )

    def _kind(self, rel: str) -> ContentKind | None:
        """What *rel* is as content, or ``None`` when it is not content."""
        if is_note(rel):
            return "note"
        if not has_md_suffix(rel) and is_allowed_artifact(rel, self._extensions):
            return "attachment"
        return None

    def _entry(self, rel: str, *, versions: bool) -> ContentEntry | None:
        """The entry for file *rel*, or ``None`` when it is not served content.

        A dangling link and anything but a regular file are not content; a
        file whose stat is refused is seen but inaccessible, and is listed
        without facts.
        """
        kind = self._kind(rel)
        if kind is None or not self._serves_file(rel):
            return None
        path = self._source_dir / rel
        try:
            if not is_regular_file(path):
                return None
            stat = path.stat()
        except OSError as exc:
            logger.debug("content_entry_stat_refused path=%s err=%s", rel, exc)
            return ContentEntry(rel, kind, None)
        return ContentEntry(
            rel,
            kind,
            stat.st_size,
            self._version(path, rel) if versions else None,
            modified_at=stat.st_mtime,
        )

    def serves(self, path: str) -> bool:
        """Whether *path* names content this store would list, present or not.

        Judged as the walk judges a file: its kind, the served set and the
        metadata names, by spelling and by where a link leads. It lists no
        directory, so it answers for a path the walk could not reach, though
        it may resolve the links on the path to see where they lead.

        Args:
            path: A vault-relative path.

        Returns:
            ``True`` for a note or attachment path within the served set
            that is not vault metadata.
        """
        return self._kind(path) is not None and self._serves_file(path)

    def _serves_file(self, rel: str) -> bool:
        """Whether file *rel* lies in the served set and is not metadata."""
        return not self._policy.closes(rel) and not self._is_metadata(rel)

    def read_head(self, path: str, limit: int) -> str | None:
        """Read the start of a listed entry's text, as far as *limit* characters.

        A bounded read for a reader that needs only a note's frontmatter, as
        the conventions resolver reads its files; a leading byte order mark
        is dropped (:func:`~markdown_vault_mcp.utils.text.read_text_utf8`).

        Args:
            path: A vault-relative path the listing gave.
            limit: The most characters to read.

        Returns:
            The text read, or ``None`` when the entry cannot be read or is
            not UTF-8 within the bound.
        """
        try:
            return read_text_utf8(self._source_dir / path, limit=limit)
        except (OSError, UnicodeDecodeError) as exc:
            logger.debug("content_head_read_failed path=%s err=%s", path, exc)
            return None

    @staticmethod
    def _version(path: Path, rel: str) -> RevisionToken | None:
        """The content version of *path*, or ``None`` when it cannot be read."""
        try:
            return compute_file_hash(path)
        except OSError as exc:
            logger.debug("content_entry_read_refused path=%s err=%s", rel, exc)
            return None


def holds_entries(folder: Path) -> bool:
    """Whether *folder* is a listable directory holding at least one entry.

    An empty one is what an unmounted volume's mount point, or a bind mount
    Docker created, looks like, as much as a vault whose notes were all
    deleted, and only the first is common: the keyword index and the vector
    store remove nothing under it, and an explicit forced rebuild empties a
    vault deliberately (#1791). A folder holding only non-note files
    (``.obsidian/``) is a vault whose notes are gone.

    Args:
        folder: The vault's root directory.

    Returns:
        ``False`` for a missing, unlistable, non-directory or empty folder.
    """
    try:
        if not stat_module.S_ISDIR(folder.stat().st_mode):
            return False
        with os.scandir(folder) as entries:
            return next(entries, None) is not None
    except OSError:
        return False


def require_vault_root(folder: Path, *, indexed: bool) -> None:
    """Refuse a write into an empty vault folder while the index holds notes.

    Args:
        folder: The vault's root directory.
        indexed: Whether the keyword index holds documents.

    Raises:
        VaultUnavailableError: If *indexed* and *folder* holds no entries
            (:func:`holds_entries`): one file written there would end the
            protection that keeps the index and the embeddings (#1791).
    """
    if indexed and not holds_entries(folder):
        raise VaultUnavailableError(
            "The vault folder is empty while the index holds notes, as when its "
            "volume is not mounted, so writes are refused until it is back. The "
            "request was fine; tell the user to check the vault's storage."
        )
