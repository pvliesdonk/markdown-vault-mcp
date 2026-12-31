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
from markdown_vault_mcp.scanner import (
    frontmatter_handler,
    leading_block,
    parse_frontmatter,
)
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


def _loses_its_block(text: str, post: frontmatter.Post) -> bool:
    """Return whether *post*, parsed from *text*, lacks what its block says.

    A comment gives no key, and the parser drops it without an error. An
    opening line with no closing one gives none either. An empty block has
    nothing to lose, and a list or a sentence is part of the body.
    """
    if post.metadata or frontmatter_handler(text) is None:
        return False
    block = leading_block(text)
    return block is None or (block.kind == "empty" and bool(block.source.strip()))


def _marked(text: str, points_at: str, date: str) -> bytes | None:
    """Return the note *text* with the two conflict keys in its frontmatter.

    A note whose every line ends in CRLF keeps CRLF; any other comes out with
    LF.

    Args:
        text: The note.
        points_at: The path of the other file of the pair.
        date: The pull's time.

    Returns:
        The marked note, or ``None`` when marking it would lose or bury what
        its frontmatter block says (:func:`_loses_its_block`).

    Raises:
        Exception: Whatever parsing the frontmatter or writing it back raises,
            which is not only ``yaml.YAMLError``.
    """
    crlf = "\r\n" in text and "\n" not in text.replace("\r\n", "")
    text = text.replace("\r\n", "\n").removeprefix("\ufeff")
    post = parse_frontmatter(text)
    if _loses_its_block(text, post):
        return None
    post.metadata[CONFLICT_WITH_KEY] = points_at
    post.metadata[CONFLICT_DATE_KEY] = date
    marked = frontmatter.dumps(post, handler=YAML12_HANDLER, sort_keys=False)
    return (marked.replace("\n", "\r\n") if crlf else marked).encode("utf-8")


def _note_standing(
    path: str, stored: Stored | None, text: str, points_at: str, date: str
) -> Standing:
    """Return the note *text* at *path*, with the conflict keys where it can.

    A note whose frontmatter cannot be read or written back stands as
    *stored*: new keys would push the author's own into the body, or lose
    them (#2553).
    """
    failure: Exception | None = None
    marked: bytes | None = None
    try:
        marked = _marked(text, points_at, date)
    except Exception as exc:
        # Any error, not a list of them: another copy's note must never fail
        # the pull, and a malformed ``!!timestamp`` raises AttributeError.
        failure = exc
    if marked is None:
        logger.warning(
            "git_conflict_note_left_unmarked path=%s", path, exc_info=failure
        )
        return Standing(path, stored)
    return Standing(path, content=marked)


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

    Two Markdown notes that both read as UTF-8 get the conflict keys, except
    one whose frontmatter cannot be read, which is its stored object; any
    other pair is the two stored objects, unchanged.
    """
    here, there = conflict.here, conflict.there
    ours = _note_text(conflict.path, here, read)
    theirs = _note_text(conflict.path, there, read)
    if ours is None or theirs is None:
        return Standing(conflict.path, there), Standing(sibling, here)
    kept = _note_standing(sibling, here, ours, conflict.path, date)
    if there is None:
        return Standing(conflict.path), kept
    return _note_standing(conflict.path, there, theirs, sibling, date), kept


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
