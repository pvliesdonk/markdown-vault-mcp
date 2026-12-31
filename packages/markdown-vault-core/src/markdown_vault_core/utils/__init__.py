"""Shared pure-function utilities for markdown-vault-core."""

from __future__ import annotations

import fnmatch
import functools
import os
import re
from typing import TYPE_CHECKING

from markdown_vault_core.exceptions import InvalidRequestError
from markdown_vault_core.utils.content_kind import (
    artifact_suffix,
    canonical_attachment_extensions,
    effective_attachment_extensions,
    has_md_suffix,
    is_allowed_artifact,
    is_allowed_artifact_suffix,
    is_note,
    names_attachment,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path
from markdown_vault_core.utils.fts import fts_row_to_note_info
from markdown_vault_core.utils.links import (
    apply_link_replacement,
    compute_new_raw_target,
    decode_link_target,
    decode_markdown_destination,
    is_anchor_destination,
    is_pointy_destination,
    split_markdown_fragment,
)
from markdown_vault_core.utils.text import (
    CHAR_SUBS,
    build_position_map,
    find_closest_match,
    normalize_text,
)


def is_path_excluded(path: str, exclude_patterns: Sequence[str] | None) -> bool:
    """Check whether *path* matches any configured exclude pattern.

    Args:
        path: Relative POSIX path string.
        exclude_patterns: Glob patterns to check against.  ``None`` or
            empty means nothing is excluded.

    Returns:
        ``True`` if the path matches any pattern in *exclude_patterns*.
    """
    if not exclude_patterns:
        return False
    return glob_matcher(tuple(exclude_patterns))(path)


@functools.lru_cache(maxsize=64)
def glob_matcher(patterns: tuple[str, ...]) -> Callable[[str], bool]:
    """Whether :func:`fnmatch.fnmatch` matches a name against any of *patterns*.

    The same answer as ``any(fnmatch.fnmatch(name, p) for p in patterns)``,
    from one compiled alternation, so a walk that checks every path against
    the same patterns pays for one regular-expression match per path, not
    one per pattern. Built once per pattern tuple.

    Args:
        patterns: ``fnmatch`` patterns.

    Returns:
        A predicate on a name, normalized as ``fnmatch.fnmatch`` normalizes
        it; it matches nothing without patterns.
    """
    if not patterns:
        return lambda _name: False
    match = re.compile(
        "|".join(fnmatch.translate(os.path.normcase(p)) for p in patterns)
    ).match
    return lambda name: match(os.path.normcase(name)) is not None


def normalize_folder(folder: str | None) -> str | None:
    """Fold a caller-supplied folder value to its canonical vault spelling.

    Folder values arrive from tool callers in whatever shape a human types:
    ``"X/"``, ``"/X"``, ``"X\\Y"``.  The stored ``folder`` column holds a
    slash-separated path with no surrounding slashes (``""`` for the vault
    root), so every folder-scoped surface folds its input through here
    before comparing.

    Three states stay distinct, and only the third is folded:

    - ``None`` -- no folder restriction at all.
    - ``""`` (and ``"/"``) -- root-level documents only.  Never collapsed to
      ``None``: an explicit empty folder is a restriction, not its absence.
    - anything else -- backslashes folded to slashes, surrounding slashes
      stripped, so ``"X/"`` and ``"/X"`` both select the same notes as
      ``"X"``.

    Args:
        folder: Folder value as received from the caller.

    Returns:
        ``None`` when *folder* is ``None``, else the canonical folder
        string.
    """
    if folder is None:
        return None
    return folder.replace("\\", "/").strip("/")


def folder_matches(row_folder: str, folder: str) -> bool:
    """Whether a stored folder value falls inside a normalized folder scope.

    Args:
        row_folder: The ``folder`` value stored for a row (``""`` for the
            vault root).
        folder: A scope already folded through :func:`normalize_folder`.

    Returns:
        ``True`` when the row is the scope itself or one of its
        sub-folders.  With *folder* ``""`` only root-level rows match,
        since no stored folder starts with ``"/"``.
    """
    return row_folder == folder or row_folder.startswith(folder + "/")


def folder_of(path: str) -> str:
    """Return the vault-relative folder holding *path*.

    Args:
        path: A vault-relative, slash-separated file or folder path.

    Returns:
        The parent folder, ``""`` for an entry at the vault root.
    """
    return path.rsplit("/", 1)[0] if "/" in path else ""


def reject_nul(path: str) -> None:
    """Refuse a path holding a NUL byte, which no file name can contain.

    ``Path.resolve()`` and every file-system call raise a plain ``ValueError``
    for one, which the tool layer would report as a server fault; the caller
    sent a path that cannot exist (#1636).

    Raises:
        InvalidRequestError: If *path* contains ``"\\x00"``.
    """
    if "\x00" in path:
        # No trailing period: callers such as the transfer sink append a hint.
        raise InvalidRequestError(
            f"Path {path!r} contains a NUL byte, which no file name can hold; "
            "pass the path as search or list_documents returns it"
        )


def resolve_inside(path: str, base: Path, *, original: str | None = None) -> Path:
    """Resolve *path* against *base* and verify the result stays inside it.

    The single path-traversal guard shared by every validator: resolve the
    joined path, then reject it unless it is *base* itself or one of its
    descendants. Callers that must also reject *base* itself (e.g. a folder
    scope that may not be the vault root) add that check locally.

    Args:
        path: Relative path to resolve (may contain ``..`` segments —
            that is exactly what the guard catches).
        base: Absolute base directory the result must stay inside.
        original: Spelling of the path to name in the error message, for
            callers that normalized *path* before resolving. Defaults to
            *path* itself.

    Returns:
        The resolved absolute path.

    Raises:
        InvalidRequestError: If *path* holds a NUL byte, or the resolved path
            escapes *base*.
    """
    reject_nul(path)
    abs_path = (base / path).resolve()
    if not abs_path.is_relative_to(base.resolve()):
        raise InvalidRequestError(
            f"Path traversal detected: {path if original is None else original}"
        )
    return abs_path


def validate_path(path: str, source_dir: Path) -> Path:
    """Resolve a relative path and validate it is inside *source_dir*.

    Args:
        path: Relative document path (must end with ``.md``).
        source_dir: Absolute path to the vault root directory.

    Returns:
        The resolved absolute path.

    Raises:
        InvalidRequestError: If the path escapes the source directory or
            does not end with ``.md``.
    """
    check_note_path(path)
    return resolve_inside(path, source_dir)


def check_note_path(path: str) -> None:
    """Refuse what :func:`validate_path` refuses from *path*'s spelling alone.

    Args:
        path: Relative document path.

    Raises:
        InvalidRequestError: If *path* holds a NUL byte or does not end with
            ``.md``.
    """
    reject_nul(path)
    if not is_note(path):
        raise InvalidRequestError(f"Path must end with '.md': {path}")


def validate_history_path(
    path: str, source_dir: Path, attachment_extensions: frozenset[str]
) -> Path:
    """Resolve a vault-relative path for read-only git history/diff queries.

    Unlike :func:`validate_path` (which is strictly ``.md`` and is used by the
    write/edit/read paths), this accepts a ``.md`` note OR a path whose suffix
    (lowercased, without the dot) is in *attachment_extensions* (or
    *attachment_extensions* contains ``"*"``, meaning all non-``.md`` files).
    Applies the same traversal guard. Does not require the path to exist —
    history of a since-deleted file is still queryable.

    Args:
        path: Vault-relative path (note or attachment).
        source_dir: Absolute vault root.
        attachment_extensions: Allowed attachment extensions (lowercase, no dot).
            The special value ``frozenset({"*"})`` accepts every non-``.md``
            extension.

    Returns:
        The resolved absolute path.

    Raises:
        InvalidRequestError: *path* is neither ``.md`` nor an allowed attachment
            extension, or it escapes *source_dir*.
    """
    check_history_path(path, attachment_extensions)
    return resolve_inside(path, source_dir)


def check_history_path(path: str, attachment_extensions: frozenset[str]) -> None:
    """Refuse what :func:`validate_history_path` refuses from the spelling alone.

    Args:
        path: Vault-relative path (note or attachment).
        attachment_extensions: Allowed attachment extensions, as
            :func:`validate_history_path` takes them.

    Raises:
        InvalidRequestError: *path* holds a NUL byte, or is neither ``.md``
            nor an allowed attachment extension.
    """
    reject_nul(path)
    if not (is_note(path) or is_allowed_artifact(path, attachment_extensions)):
        raise InvalidRequestError(
            f"Path must be a .md note or a configured attachment type: {path}"
        )


def validate_history_dir(path: str, source_dir: Path) -> Path:
    """Resolve a vault-relative *directory* path for read-only git-history queries.

    The directory analogue of :func:`validate_history_path`: applies the same
    traversal guard but imposes no extension requirement, since a folder scope
    (e.g. ``"guides"``) is not a file. Like the file variant it does not require
    the path to exist, so history of a since-removed subtree stays queryable.
    The empty string (the bundle root) is rejected — callers pass ``None`` for
    whole-vault history rather than routing the root through here.

    Args:
        path: Vault-relative directory path (e.g. ``"guides"`` or
            ``"guides/sub"``). Must be non-empty.
        source_dir: Absolute vault root.

    Returns:
        The resolved absolute directory path.

    Raises:
        InvalidRequestError: *path* is empty or escapes *source_dir*.
    """
    if not path.strip("/"):
        raise InvalidRequestError(
            "A directory history scope must name a folder; pass None for "
            "whole-vault history."
        )
    return resolve_inside(path, source_dir)


__all__ = [
    "CHAR_SUBS",
    "apply_link_replacement",
    "artifact_suffix",
    "build_position_map",
    "canonical_attachment_extensions",
    "check_history_path",
    "check_note_path",
    "compute_new_raw_target",
    "decode_link_target",
    "decode_markdown_destination",
    "effective_attachment_extensions",
    "find_closest_match",
    "fts_row_to_note_info",
    "glob_matcher",
    "has_md_suffix",
    "is_allowed_artifact",
    "is_allowed_artifact_suffix",
    "is_anchor_destination",
    "is_note",
    "is_path_excluded",
    "is_pointy_destination",
    "names_attachment",
    "normalize_text",
    "resolve_inside",
    "split_markdown_fragment",
    "validate_history_dir",
    "validate_history_path",
    "validate_path",
]
