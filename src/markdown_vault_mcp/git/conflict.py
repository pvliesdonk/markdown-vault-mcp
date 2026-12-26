"""What a conflicted pull does: the policy, with no git behind it.

:func:`resolve_conflicts` is given the conflicts an engine met while
integrating two revisions, and decides what stands at each conflicted path
and what is kept beside it.  The other copy's version stands; this copy's
version is kept as a ``<stem>.conflict-mcp-<timestamp><suffix>`` sibling.

Nothing here runs a command or reads the served files: stored objects are
read through the callable the caller hands in, and the caller records the
decision through the engine.
"""

from __future__ import annotations

import logging
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, NamedTuple

import frontmatter

from markdown_vault_mcp._yaml12 import YAML12_HANDLER
from markdown_vault_mcp.git._engine import Standing
from markdown_vault_mcp.scanner import parse_frontmatter
from markdown_vault_mcp.utils.text import decode_utf8

if TYPE_CHECKING:
    import datetime
    from collections.abc import Callable, Sequence

    from markdown_vault_mcp.git._engine import Conflict, Stored

logger = logging.getLogger(__name__)


#: The frontmatter keys conflict marking writes. OKF 0.3 §4.1: "Producers
#: SHOULD name their own keys ``x-<producer>-<name>``", and future OKF
#: versions will not define keys that start with ``x-`` (#2455). They were
#: ``conflict_with`` and ``conflict_date`` before.
CONFLICT_WITH_KEY = "x-markdown-vault-mcp-conflict-with"
CONFLICT_DATE_KEY = "x-markdown-vault-mcp-conflict-date"


class ConflictNotResolved(ValueError):
    """A conflict the policy does not decide; its text is the engine's account."""


class Resolution(NamedTuple):
    """What the policy decided for the conflicts of one pull.

    Attributes:
        standing: What the merged state holds at each conflicted path and at
            each sibling.
        siblings: The sibling paths, history-relative, in the conflicts'
            order.
    """

    standing: tuple[Standing, ...]
    siblings: tuple[str, ...]


def conflict_message(siblings: Sequence[str]) -> str:
    """Return what the revision that keeps *siblings* says about itself."""
    return (
        f"conflict: saved {len(siblings)} MCP version(s) for manual "
        f"reconciliation\n\n{', '.join(siblings)}"
    )


def _sibling_path(path: str, timestamp: str, taken: Callable[[str], bool]) -> str:
    """Return the first free sibling name for *path*.

    ``<stem>.conflict-mcp-<timestamp><suffix>`` in the same directory; where
    that is taken, ``-2``, ``-3`` and so on follow the timestamp.
    """
    original = PurePosixPath(path)
    number = 1
    while True:
        mark = timestamp if number == 1 else f"{timestamp}-{number}"
        name = f"{original.stem}.conflict-mcp-{mark}{original.suffix}"
        candidate = str(original.parent / name)
        if not taken(candidate):
            return candidate
        number += 1


def _note_text(
    path: str, stored: Stored | None, read: Callable[[str], bytes]
) -> str | None:
    """Return what *stored* holds as the text of the Markdown note at *path*.

    ``None`` for a path that is no ``.md`` file, which is not read, and for
    bytes that are not UTF-8.  Nothing stored reads as an empty note.
    """
    if PurePosixPath(path).suffix != ".md":
        return None
    if stored is None:
        return ""
    try:
        return decode_utf8(read(stored.object_id))
    except UnicodeDecodeError:
        return None


def _marked(
    text: str, note: Standing, points_at: str, date: str, *, sibling: bool = False
) -> Standing:
    """Mark a note with the two conflict keys when its frontmatter is readable.

    Keep the stored object on a parse failure. Writing a new block above
    the unreadable one would turn the author's frontmatter into body text.
    A marked note whose every line ends in CRLF keeps CRLF.

    Args:
        text: The decoded note.
        note: The stored note at its destination.
        points_at: The path of the other file of the pair.
        date: The pull's time.
        sibling: Whether *note* is the sibling, which decides the name of
            the line that reports unreadable frontmatter.
    """
    crlf = "\r\n" in text and "\n" not in text.replace("\r\n", "")
    text = text.replace("\r\n", "\n")
    try:
        post = parse_frontmatter(text)
    except Exception:
        if sibling:
            logger.warning(
                "git_conflict_frontmatter_parse_failed path=%s fallback=unchanged",
                note.path,
                exc_info=True,
            )
        else:
            logger.warning(
                "git_conflict_original_frontmatter_parse_failed "
                "path=%s fallback=unchanged",
                note.path,
                exc_info=True,
            )
        return note
    post.metadata[CONFLICT_WITH_KEY] = points_at
    post.metadata[CONFLICT_DATE_KEY] = date
    marked = frontmatter.dumps(post, handler=YAML12_HANDLER, sort_keys=False)
    content = (marked.replace("\n", "\r\n") if crlf else marked).encode("utf-8")
    return Standing(note.path, content=content)


def _undecided(conflict: Conflict) -> bool:
    """Return whether *conflict* is one the policy leaves alone."""
    if conflict.kind == "contents":
        return conflict.here is None or conflict.there is None
    if conflict.kind == "removed":
        return (conflict.here is None) == (conflict.there is None)
    return True


def _kept_beside(
    conflict: Conflict, sibling: str, read: Callable[[str], bytes], date: str
) -> tuple[Standing, Standing]:
    """Return what stands at *conflict*'s path, and this copy's side at *sibling*.

    When both sides read as UTF-8 Markdown, mark each readable side.
    Otherwise keep the two stored objects unchanged.
    """
    original = Standing(conflict.path, conflict.there)
    kept = Standing(sibling, conflict.here)
    ours = _note_text(conflict.path, conflict.here, read)
    theirs = _note_text(conflict.path, conflict.there, read)
    if ours is None or theirs is None:
        return original, kept
    kept = _marked(ours, kept, conflict.path, date, sibling=True)
    if conflict.there is not None:
        original = _marked(theirs, original, sibling, date)
    return original, kept


def resolve_conflicts(
    conflicts: Sequence[Conflict],
    read: Callable[[str], bytes],
    taken: Callable[[str], bool],
    when: datetime.datetime,
) -> Resolution:
    """Decide what stands at each conflicted path, and what is kept beside it.

    The other copy's version stands.  This copy's version is kept as a
    sibling named after the pull's time; where the other copy removed the
    file, the path is gone and the sibling remains.  Where this copy removed
    the file and the other changed it, the file stands and nothing is kept.
    Nothing is decided for a pull unless every conflict can be.

    Args:
        conflicts: The conflicts the engine met.
        read: Returns the bytes of a stored object, by its identifier.
        taken: Returns whether a history-relative path is already in use.
        when: The pull's time, in UTC.

    Returns:
        The standing entries to record, and the siblings among them.

    Raises:
        ConflictNotResolved: When a conflict is neither two differing files
            nor a file one side removed.
    """
    for conflict in conflicts:
        if _undecided(conflict):
            account = conflict.description or f"a conflict of kind {conflict.kind}"
            raise ConflictNotResolved(f"{conflict.path}: {account}")
    timestamp = when.strftime("%Y%m%d-%H%M%S")
    date = when.isoformat(timespec="seconds")
    standing: list[Standing] = []
    siblings: list[str] = []
    for conflict in conflicts:
        if conflict.here is None:
            standing.append(Standing(conflict.path, conflict.there))
            continue
        sibling = _sibling_path(
            conflict.path, timestamp, lambda path: path in siblings or taken(path)
        )
        siblings.append(sibling)
        standing.extend(_kept_beside(conflict, sibling, read, date))
    return Resolution(tuple(standing), tuple(siblings))
