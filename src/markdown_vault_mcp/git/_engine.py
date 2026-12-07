"""The reading port a version-control engine implements.

The history policy decides *what* a revision read answers and which names a
note has carried: which revisions it accepts, how a note is followed back
through its renames, where its history begins, and what it refuses.  An engine
supplies the mechanism the policy is built from: resolving a revision, listing
what was recorded about a path, naming a revision's parents, and returning
stored content.  A second engine implements these operations, not a second
copy of the policy.

The port speaks in history-relative paths (``/``-separated, relative to
:attr:`ReadingPort.root`) and in revision identifiers the policy treats as
opaque.  An operation raises :class:`ValueError` when the engine itself fails;
it never raises a refusal, because whether an answer is a refusal is the
policy's decision.

An engine detects renames at :data:`RENAME_SIMILARITY_PERCENT`, in every
operation that reports one.

The module imports nothing at runtime beyond ``typing``, like
:mod:`markdown_vault_mcp.git.interfaces`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

__all__ = [
    "RENAME_SIMILARITY_PERCENT",
    "Change",
    "ReadingPort",
    "RevisionChanges",
    "StoredEntry",
]

# How alike two files must be for a removal and an addition to count as one
# note renamed.  It is product policy, so it is stated once, here, and every
# engine applies it in every operation that crosses a rename.  One value,
# because the disagreement is the bug: a walk that pairs a rename another walk
# reads as an unrelated add plus delete serves a revision the other never
# lists (#1297).  30% comes from #338: catch a rename that also edited the
# note without pairing unrelated notes made from a shared template.
RENAME_SIMILARITY_PERCENT = 30


class Change(NamedTuple):
    """One recorded change to a path.

    Attributes:
        status: The engine's change class, whose first letter is one of
            ``A`` (added), ``M`` (modified), ``T`` (type changed), ``D``
            (deleted), ``R`` (renamed) or ``C`` (copied).
        paths: The path the change is about; for a rename or a copy, the
            source followed by the destination.
    """

    status: str
    paths: tuple[str, ...]


class RevisionChanges(NamedTuple):
    """One revision of a path's history and what it recorded.

    Attributes:
        revision: The revision's full identifier.
        changes: The changes the walk reports for that revision, in the
            engine's order; empty when it reports none.
    """

    revision: str
    changes: tuple[Change, ...]


class StoredEntry(NamedTuple):
    """What a revision holds at a path.

    Attributes:
        kind: The engine's name for the kind of object; ``"blob"`` is a file.
        is_symlink: Whether the entry is a symbolic link, whose stored
            content is its target path.
        object_id: Identifier to pass to :meth:`ReadingPort.read_object`.
        size: Stored size in bytes, or ``None`` where the engine has none
            for this kind of entry.
    """

    kind: str
    is_symlink: bool
    object_id: str
    size: int | None


class ReadingPort(Protocol):
    """What reading a document's content and names needs from an engine."""

    @property
    def root(self) -> Path:
        """The directory the history's paths are relative to."""
        ...

    def resolve_revision(self, ref: str) -> str | None:
        """Return the full identifier of the revision *ref* names.

        Returns:
            The identifier, or ``None`` when *ref* names no revision.

        Raises:
            ValueError: When the engine fails.
        """
        ...

    def has_history(self) -> bool:
        """Return whether anything has been recorded yet.

        Raises:
            ValueError: When the engine fails.
        """
        ...

    def is_ancestor(self, revision: str) -> bool:
        """Return whether the current state descends from *revision*.

        Raises:
            ValueError: When the engine fails.
        """
        ...

    def is_recorded(self, path: str) -> bool:
        """Return whether the engine is recording the file now at *path*.

        Raises:
            ValueError: When the engine fails.
        """
        ...

    def changes_since(self, revision: str, path: str) -> Iterator[Change]:
        """Yield the changes recorded for *path* after *revision*, newest first.

        The walk follows the path through the renames the engine detects, so
        the records name the path as it was called at each change.

        Raises:
            ValueError: When the engine fails.
        """
        ...

    def revisions_changing(
        self,
        path: str,
        *,
        start: str | None = None,
        since: str | None = None,
        first_parent: bool = False,
    ) -> Sequence[RevisionChanges]:
        """Return the revisions that changed *path*, newest first.

        The walk follows the path through the renames the engine detects, so
        each revision's records name the path as it was called there.

        Args:
            path: The path as it is called where the walk starts.
            start: The revision to walk back from; ``None`` is the current
                state.
            since: A revision that bounds the walk: it and everything it
                descends from are left out.  ``None`` walks to the beginning.
            first_parent: Walk only each revision's first parent and report a
                merge by its difference from that parent, which is what
                surfaces a rename made while merging.  ``False`` walks every
                line and reports what the engine attributes to each revision.

        Raises:
            ValueError: When the engine fails.
        """
        ...

    def parents(self, revision: str) -> Sequence[str]:
        """Return the parents of *revision*, first parent first.

        Returns:
            The identifiers; empty for a revision with no parent.

        Raises:
            ValueError: When the engine fails.
        """
        ...

    def changes_between(self, earlier: str, later: str) -> Sequence[Change]:
        """Return every path's change from *earlier* to *later*.

        The two states are compared directly, whatever lies between them, and
        a rename is reported as one change naming both paths.

        Raises:
            ValueError: When the engine fails.
        """
        ...

    def entry_at(self, revision: str, path: str) -> StoredEntry | None:
        """Return what *revision* holds at *path*, or ``None`` for nothing.

        Raises:
            ValueError: When the engine fails.
        """
        ...

    def read_object(self, object_id: str) -> bytes:
        """Return the stored bytes of *object_id*.

        Raises:
            ValueError: When the engine fails.
        """
        ...

    def latest_revision(self, path: str) -> str | None:
        """Return the newest revision that changed *path*.

        Returns:
            The identifier, or ``None`` when there is none or the engine
            cannot say.
        """
        ...

    def matches_revision(self, revision: str, path: str) -> bool:
        """Return whether the file now at *path* is what *revision* holds."""
        ...
