"""The reading, recording and exchange ports a version-control engine implements.

The history policy decides *what* a revision read answers, which names a
note has carried, what a history listing holds and what a comparison shows:
which revisions it accepts, how a note is followed back through its renames,
where its history begins, which window and how many revisions a listing
covers, which two states are compared and under which names, and what it
refuses.  An engine supplies the mechanism the policy is built from: resolving
a revision, listing what was recorded about a path, naming a revision's
parents, describing revisions, returning stored content, and rendering the
difference between two states.  A second engine implements these operations,
not a second copy of the policy.

The port speaks in history-relative paths (``/``-separated, relative to
:attr:`ReadingPort.root`) and in revision identifiers the policy treats as
opaque.  An operation raises :class:`EngineError`, a :class:`ValueError`, when
the engine itself fails; it never raises a refusal, because whether an answer
is a refusal is the policy's decision.  Any other exception an operation lets
out is a fault, not a failure the policy falls back from.

A date bound (:class:`Window`'s two, and ``when``) is the caller's own text,
handed to the engine unread: the engine decides how it is understood, and
``None`` or an empty string is no bound.

An engine detects renames at :data:`RENAME_SIMILARITY_PERCENT`, in every
operation that reports one.

Recording has a port of its own, :class:`RecordingPort`.  The recording
policy decides *what* a tool call records: which changes form one revision,
what a change that fails costs the others, when there is nothing to record,
what the revision's message says and whom it is attributed to.  An engine
takes the changes on one at a time, says whether they differ from what is
already recorded, and records them as one revision.  Unlike the reading
operations, :meth:`RecordingPort.accept` takes absolute paths, as some
reading operations do.

Exchange has a port of its own too, :class:`ExchangePort`.  The sync policy
decides *when* history is exchanged with the other copy, what the two copies'
states mean for the vault (nothing to bring in, only ahead, behind, diverged),
what a dry run predicts, what is reported and logged, and when publishing is
retried.  An engine receives what the other copy recorded, says where each
copy stands and how two revisions relate, moves the vault forward to a
revision it holds, and publishes.  The policy also decides what a divergence
does: whether two lines are integrated, what stands where they conflict, and
what the revision that joins them says.  An engine integrates two revisions
away from the served files, names the conflicts it met, and records the
result as one revision that keeps both lines.

A vault may hold nested histories, and :class:`NestingPort` is how a policy
asks about them.  The write policy decides what a path inside a nested
history, or a folder holding one, means for a write: today it refuses.  An
engine says which paths its history records as nested histories, names a
file to watch for that record changing, and says whether a directory is the
root of a history of its own.

An :class:`Engine` implements all four ports for one history.  A policy
asks for the port it needs and is handed the engine.  It also answers the one
question that is about the engine and not about a history,
:meth:`Engine.keeps_history`: a vault with no version control has an engine
too, which records nothing and says so.

The module imports nothing at runtime beyond ``typing``, like
:mod:`markdown_vault_mcp.git.interfaces`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, NamedTuple, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from pathlib import Path

__all__ = [
    "RENAME_SIMILARITY_PERCENT",
    "Accepted",
    "Change",
    "Comparison",
    "Conflict",
    "Engine",
    "EngineCommandError",
    "EngineError",
    "EngineRefusal",
    "ExchangePort",
    "Integration",
    "NestingPort",
    "PendingChange",
    "ReadingPort",
    "RecordingPort",
    "RevisionChanges",
    "RevisionInfo",
    "Signatory",
    "Standing",
    "Stored",
    "StoredEntry",
    "UnrelatedHistory",
    "Window",
]

# How alike two files must be for a removal and an addition to count as one
# note renamed.  It is product policy, so it is stated once, here, and every
# engine applies it in every operation that crosses a rename.  One value,
# because the disagreement is the bug: a walk that pairs a rename another walk
# reads as an unrelated add plus delete serves a revision the other never
# lists (#1297).  30% comes from #338: catch a rename that also edited the
# note without pairing unrelated notes made from a shared template.
RENAME_SIMILARITY_PERCENT = 30


class EngineError(ValueError):
    """An engine could not carry out an operation.

    A :class:`ValueError`, which is what a caller of the policy is promised
    when the store itself fails.
    """


class EngineCommandError(EngineError):
    """A command an engine ran to carry out an operation failed.

    It carries the engine's own account of the failure, for the operator's
    log.  The policy reads it to decide nothing, with one exception it
    inherited: what a failed :meth:`ExchangePort.publish` wrote decides
    which reason a push reports.  The
    attributes are named as :class:`subprocess.CalledProcessError` names
    them, so one handler logs either.

    Attributes:
        cmd: The command, as the engine ran it.
        returncode: The command's exit status.
        stderr: What the command wrote to standard error, unredacted.
    """

    def __init__(self, cmd: object, returncode: int, stderr: str | None) -> None:
        super().__init__(f"Command {cmd!r} returned non-zero exit status {returncode}.")
        self.cmd = cmd
        self.returncode = returncode
        self.stderr = stderr


class EngineRefusal(EngineCommandError):
    """An engine declined an operation, for the reason it gives.

    Nothing was done: the store is as it was.  It is an
    :class:`EngineCommandError` with no command and the reason as its
    ``stderr``, so the handler that logs a failed command logs a refusal too.
    """

    def __init__(self, reason: str) -> None:
        EngineError.__init__(self, reason)
        self.cmd = ()
        self.returncode = 1
        self.stderr = reason


class UnrelatedHistory(EngineRefusal):
    """Two revisions share no history, so the engine does not integrate them."""


class PendingChange(NamedTuple):
    """One change to the vault that is to be recorded.

    Attributes:
        kind: ``"put"`` for a file that now holds new content, ``"remove"``
            for a file that is gone, ``"move"`` for a file that now has
            another path.
        path: The absolute path the change is about; for a move, the path the
            file has now.
        previous_path: For a move, the absolute path the file had before.
            ``None`` on a move means the previous path is unknown: the engine
            then takes on every change it can see to a file it is already
            recording, together with the file at *path*.
        content: The bytes the file at *path* holds, where the policy has
            them: what a put stored, or what a move stored when it also
            changed the file. ``None`` means the engine takes the file as it
            finds it, and says nothing else: a remove has none, a move that
            left the bytes as they were has none, and a change whose bytes
            were not kept has none either. An empty ``bytes`` is an empty
            file.
    """

    kind: Literal["put", "remove", "move"]
    path: Path
    previous_path: Path | None = None
    content: bytes | None = None


class Accepted(NamedTuple):
    """An engine's receipt for a change it has taken on.

    The policy hands receipts back to the engine that issued them, in the
    order it got them, and reads nothing in them.

    Attributes:
        handle: The engine's own names for what it took on.
        everything: Whether the engine took on every change it could see,
            which widens the revision to all of them.
    """

    handle: tuple[str, ...]
    everything: bool = False


class Signatory(NamedTuple):
    """A name and an address a revision is attributed to.

    Attributes:
        name: The name.
        email: The address.
    """

    name: str
    email: str


class Stored(NamedTuple):
    """What one revision holds at a path, as an integration names it.

    Attributes:
        object_id: Identifier to pass to :meth:`ReadingPort.read_object`.
        mode: The engine's name for the kind of file it is, which the policy
            hands back unread.
    """

    object_id: str
    mode: str


class Conflict(NamedTuple):
    """One path where two revisions could not be integrated.

    Attributes:
        path: The history-relative path.
        kind: ``"contents"`` when both sides hold a file there and the two
            differ; ``"removed"`` when one side changed the file and the
            other removed it; ``"other"`` for anything else, which
            *description* names.
        ancestor: What the two revisions' common ancestor holds at the path,
            or ``None`` for nothing.
        here: What this copy's revision holds there, or ``None``.
        there: What the other copy's revision holds there, or ``None``.
        description: The engine's own account of the conflict, for the
            operator's log.
    """

    path: str
    kind: Literal["contents", "removed", "other"]
    ancestor: Stored | None
    here: Stored | None
    there: Stored | None
    description: str = ""


class Integration(NamedTuple):
    """An engine's receipt for two revisions it has integrated.

    The policy hands it back to the engine that issued it, and reads only
    the conflicts.

    Attributes:
        handle: The engine's own names for the merged state and the two
            revisions it joins.
        conflicts: The paths that could not be integrated; empty when the
            merged state is complete.  At each of them the merged state
            holds something the engine chose, which is not to be served.
    """

    handle: tuple[str, ...]
    conflicts: tuple[Conflict, ...] = ()


class Standing(NamedTuple):
    """What the policy decides the merged state holds at one path.

    Attributes:
        path: The history-relative path.
        stored: What stands there, as a :class:`Conflict` named it.
        content: The bytes of a file to stand there, for content no
            revision holds yet; read only where *stored* is ``None``.
            Neither means nothing stands at the path.
    """

    path: str
    stored: Stored | None = None
    content: bytes | None = None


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


class RevisionInfo(NamedTuple):
    """One revision as a history listing describes it.

    Attributes:
        revision: The revision's full identifier.
        date: When the revision was authored, as an ISO 8601 timestamp.
        author: Who authored it, as ``Name <address>``; empty where the
            operation reports none.
        subject: The first line of what the author said about it.
        paths: The history-relative paths the listing reports the revision
            changed; empty where the operation reports none.
    """

    revision: str
    date: str
    author: str
    subject: str
    paths: tuple[str, ...]


class Window(NamedTuple):
    """How many revisions a listing returns, and from which dates.

    Attributes:
        limit: The most revisions to return, or ``None`` for all.
        from_date: Leave out revisions recorded before this date.
        to_date: Leave out revisions recorded after this date.
    """

    limit: int | None = None
    from_date: str | None = None
    to_date: str | None = None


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


class Comparison(NamedTuple):
    """Which two states of one document a comparison is between.

    Attributes:
        path: The document's path in the later state.
        earlier: The revision compared from; ``None`` is the first parent of
            the later one.
        later: The revision compared to; ``None`` is the current state.
        earlier_path: The path the document had in the earlier state, where
            that is another name: the two stored documents are then compared
            with each other, so a rename reads as one change.
        from_empty: Whether *earlier* is :meth:`ReadingPort.empty_state`
            rather than a revision.
    """

    path: str
    earlier: str | None
    later: str | None
    earlier_path: str | None = None
    from_empty: bool = False


class ReadingPort(Protocol):
    """What reading a document's content, names, history and changes needs."""

    @property
    def root(self) -> Path:
        """The directory the history's paths are relative to."""
        ...

    def resolve_revision(self, ref: str) -> str | None:
        """Return the full identifier of the revision *ref* names.

        Returns:
            The identifier, or ``None`` when *ref* names no revision.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def has_history(self) -> bool:
        """Return whether anything has been recorded yet.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def is_ancestor(self, revision: str) -> bool:
        """Return whether the current state descends from *revision*.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def is_recorded(self, path: str) -> bool:
        """Return whether the engine is recording the file now at *path*.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def changes_since(self, revision: str, path: str) -> Iterator[Change]:
        """Yield the changes recorded for *path* after *revision*, newest first.

        The walk follows the path through the renames the engine detects, so
        the records name the path as it was called at each change.

        Raises:
            EngineError: When the engine fails.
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
            EngineError: When the engine fails.
        """
        ...

    def revision_before(self, when: str) -> str | None:
        """Return the newest revision recorded at or before the date *when*.

        Returns:
            The identifier, or ``None`` when nothing was recorded by then.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def revisions_under(
        self,
        path: str,
        window: Window,
    ) -> Sequence[RevisionInfo]:
        """Return the revisions that changed anything at or under *path*.

        Newest first, each with the paths under *path* it changed.  No rename
        is followed.

        Args:
            path: A directory or a file.
            window: The cap and the dates the listing is held to.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def revisions_following(
        self,
        path: str,
        window: Window,
    ) -> Sequence[RevisionInfo]:
        """Return the revisions that changed the one file now at *path*.

        Newest first, following the file through the renames the engine
        detects, and reporting no paths.

        Args:
            path: A single file.
            window: The cap and the dates the listing is held to.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def revisions_touching(
        self,
        path: str,
        *,
        start: str | None = None,
        exclude: Sequence[str] = (),
        window: Window,
    ) -> Sequence[str]:
        """Return the identifiers of the revisions that changed *path*.

        Newest first, by that name alone: no rename is followed.

        Args:
            path: The path, by the name it has throughout the walk.
            start: The revision to walk back from; ``None`` is the current
                state.
            exclude: Revisions that bound the walk: each, and everything it
                descends from, is left out.
            window: The cap and the dates the walk is held to.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def describe_revisions(self, revisions: Iterable[str]) -> Sequence[RevisionInfo]:
        """Return a description of exactly *revisions*, newest first.

        The engine orders them; none carries paths.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def parents(self, revision: str) -> Sequence[str]:
        """Return the parents of *revision*, first parent first.

        Returns:
            The identifiers; empty for a revision with no parent.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def changes_between(
        self, earlier: str | None, later: str | None
    ) -> Sequence[Change]:
        """Return every path's change from *earlier* to *later*.

        The two states are compared directly, whatever lies between them, and
        a rename is reported as one change naming both paths.  ``None`` means
        what it means in a :class:`Comparison`.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def entry_at(self, revision: str, path: str) -> StoredEntry | None:
        """Return what *revision* holds at *path*, or ``None`` for nothing.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def read_object(self, object_id: str) -> bytes:
        """Return the stored bytes of *object_id*.

        Raises:
            EngineError: When the engine fails.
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

    def revisions_since(
        self, path: str, revision: str, limit: int | None
    ) -> Sequence[RevisionInfo]:
        """Return the revisions after *revision* that changed the file at *path*.

        Newest first, at most *limit*, following the file through the renames
        the engine detects.  Each names the path the file had there, and none
        an author.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def outline_revisions(self, revisions: Iterable[str]) -> Sequence[RevisionInfo]:
        """Return exactly *revisions*, with neither author nor paths.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def order_revisions(self, revisions: Iterable[str]) -> Sequence[str]:
        """Return the identifiers *revisions*, newest first.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def has_parent(self, revision: str) -> bool:
        """Return whether *revision* has a parent; ``False`` where it cannot say."""
        ...

    def empty_state(self) -> str:
        """Return the identifier of the state that holds no document.

        It is a :class:`Comparison`'s *earlier* for a document that did not
        exist before.
        """
        ...

    def is_binary(self, comparison: Comparison) -> bool:
        """Return whether *comparison* is of content that is not text.

        ``False`` where the engine cannot say: rendering the comparison is
        what reports a failure.
        """
        ...

    def render(self, comparison: Comparison, *, summary: bool = False) -> str:
        """Return *comparison* as a unified patch, or as a short summary.

        Raises:
            EngineError: When the engine fails, carrying only the engine's
                own account: the policy says what was being compared.
        """
        ...

    def render_first(self, revision: str, path: str, *, summary: bool = False) -> str:
        """Return what the parentless *revision* introduced at *path*.

        Raises:
            EngineError: As for :meth:`render`.
        """
        ...


class RecordingPort(Protocol):
    """What recording a set of changes as one revision needs."""

    @property
    def root(self) -> Path:
        """The directory the history's paths are relative to."""
        ...

    def accept(self, change: PendingChange) -> Accepted | None:
        """Take on *change* for the next revision.

        The engine records the ``content`` a change carries.  Where it
        carries none and the change needs some, the engine reads the file as
        it is now.

        Returns:
            A receipt to hand to :meth:`differs` and :meth:`record`, or
            ``None`` when the engine has nothing to record for the change.

        Raises:
            EngineError: When the engine cannot take the change on.  Changes
                it accepted before stay accepted.
        """
        ...

    def differs(self, accepted: Sequence[Accepted]) -> bool:
        """Return whether *accepted* differs from what is already recorded.

        ``True`` where the engine cannot say: recording is what reports a
        failure.
        """
        ...

    def record(
        self,
        accepted: Sequence[Accepted],
        message: str,
        committer: Signatory,
        author: Signatory | None = None,
    ) -> None:
        """Record *accepted* as one revision.

        Args:
            accepted: The receipts of the changes the revision holds.
            message: What the revision says about itself.
            committer: Who records it.
            author: Who made the change; ``None`` when that is the committer.

        Raises:
            EngineRefusal: When the store is in a state the engine does not
                record into; nothing is recorded.
            EngineError: When the engine cannot record the revision.
        """
        ...

    def has_unrecorded_changes(self, timeout: float) -> bool:
        """Return whether the vault holds changes that are not recorded.

        A nested history is not the vault's to record: neither what changed
        inside one nor one the vault's history does not record counts.

        Args:
            timeout: How many seconds the engine may take to answer.

        Raises:
            EngineError: When the engine cannot tell, or not in time.
            OSError: When the engine cannot be run at all.

        The policy reads a failure as "not known" and decides nothing by
        it.  It catches these two and the git command line's own process
        errors, which that engine lets out unconverted.
        """
        ...


class ExchangePort(Protocol):
    """What exchanging history with the other copy of a vault needs.

    The other copy's line of this vault's history is named by a *counterpart*:
    the engine's own name for it, which the policy gets from
    :meth:`counterpart`, hands back, and reads nothing in.
    """

    @property
    def root(self) -> Path:
        """The directory the history's paths are relative to."""
        ...

    def current_revision(self) -> str | None:
        """Return the identifier of the revision the vault is at.

        Returns:
            The identifier, or ``None`` while the history holds no revision
            yet.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def line_name(self) -> str:
        """Return the name of the line of history the vault is on.

        The engine's own name for it, which the policy reports and reads
        nothing in.

        Raises:
            EngineError: When the engine fails, or nothing is recorded yet.
        """
        ...

    def receive(self) -> None:
        """Bring in what the other copy has recorded, leaving the vault as it is.

        Raises:
            EngineError: When the other copy could not be reached or read.
        """
        ...

    def counterpart(self) -> str | None:
        """Return the engine's name for the other copy's line of this history.

        It answers from what was last received, and contacts nobody.  The
        other copy's line has a name before it holds a revision:
        :meth:`received_revision` then answers ``None`` for it.

        Returns:
            The name, or ``None`` when there is no line to exchange with.
        """
        ...

    def received_revision(self, counterpart: str) -> str | None:
        """Return the revision *counterpart* was at when last received.

        Returns:
            The identifier, or ``None`` when the engine cannot name one,
            which includes a line that holds no revision yet.
        """
        ...

    def descends(self, revision: str, ancestor: str) -> bool:
        """Return whether *revision* descends from *ancestor*.

        A revision descends from itself.

        Raises:
            EngineError: When the engine cannot tell.
        """
        ...

    def revisions_beyond(self, revision: str, base: str | None) -> int:
        """Return how many revisions *revision* has that *base* lacks.

        A *base* of ``None`` is no revision, which lacks them all.

        Raises:
            EngineCommandError: When the engine fails.
            EngineError: When the engine answered with something that is no
                number; the error's text is that answer.
        """
        ...

    def integrate(self, revision: str, other: str) -> Integration:
        """Integrate *other* into *revision*, away from the served files.

        Nothing the vault serves is read or changed, and no revision is
        recorded.  The first of the two is this copy's revision, the second
        the other copy's.

        Returns:
            A receipt for the merged state, with the conflicts met.

        Raises:
            UnrelatedHistory: When the two revisions share no history.
            EngineRefusal: When the store is in a state the engine does not
                integrate into, or the engine cannot integrate at all.
            EngineError: When the engine fails, which includes a revision it
                does not hold.
        """
        ...

    def record_integration(
        self,
        integration: Integration,
        message: str,
        committer: Signatory,
        author: Signatory | None = None,
        resolved: Sequence[Standing] = (),
    ) -> str:
        """Record *integration* as one revision that keeps both lines.

        Its parents are the two revisions integrated, this copy's first.
        The vault stays where it is: :meth:`advance` moves it.

        Args:
            integration: The receipt :meth:`integrate` returned.
            message: What the revision says about itself.
            committer: Who records it.
            author: Who it is attributed to; ``None`` when that is the
                committer.
            resolved: What stands at each conflicted path, and any further
                path the merged state is to hold.

        Returns:
            The new revision's identifier.

        Raises:
            EngineRefusal: When the store is in a state the engine does not
                record into, or a conflict has nothing in *resolved*;
                nothing is recorded.
            EngineError: When the engine cannot record the revision.
        """
        ...

    def advance(self, revision: str) -> None:
        """Move the vault forward to *revision*, which descends from where it is.

        A vault at no revision yet moves to any: every revision descends
        from none.

        Raises:
            EngineRefusal: When the store is in a state the engine does not
                move the vault in; nothing moves.
            EngineError: When the engine cannot, or will not because the move
                would overwrite a change that is not recorded.
        """
        ...

    def receive_content(self) -> str:
        """Bring in the content the engine keeps apart from the history.

        For the files the vault now holds whose content the other copy stores
        separately.

        Returns:
            What the engine said while doing so, for the operator's log.

        Raises:
            EngineError: When the content could not be brought in.
        """
        ...

    def has_unpublished(self, counterpart: str) -> bool:
        """Return whether the vault holds revisions *counterpart* lacks.

        It answers from what was last received, and contacts nobody.  A
        counterpart that holds no revision yet lacks every one the vault has.

        Raises:
            EngineError: When the engine fails.
        """
        ...

    def publish(self) -> None:
        """Send this copy's revisions to the other copy.

        Raises:
            EngineError: When the other copy could not be reached, or did not
                take them.
        """
        ...


class NestingPort(Protocol):
    """What deciding about the histories nested in a vault needs.

    Each path belongs to exactly one history.  The engine answers for the
    history at :attr:`root`; which paths a write may touch is the policy's.
    """

    @property
    def root(self) -> Path:
        """The directory the history's paths are relative to."""
        ...

    def nested_histories(self) -> Sequence[str]:
        """Return the paths this history records as nested histories.

        Each is history-relative, whether or not the nested history's
        content is present in the vault.

        Raises:
            EngineError: When the engine cannot list them.
            OSError: When the engine cannot be run at all.
        """
        ...

    def nesting_record(self) -> Path:
        """Return the file that changes whenever :meth:`nested_histories` may.

        A caller watches it to ask again only when the answer can differ.
        The file need not exist yet.

        Raises:
            EngineError: When the engine cannot name one.
            OSError: When the engine cannot be run at all.
        """
        ...

    def is_history_root(self, directory: Path) -> bool:
        """Return whether *directory* is the root of a history of its own.

        It asks about the directory alone, whatever this history records of
        it: a nested history the vault's history does not record is one too.

        Args:
            directory: An absolute path.

        Raises:
            OSError: When the directory cannot be inspected, or the engine
                cannot be run: a refused look is never read as "no".
        """
        ...


class Engine(ReadingPort, RecordingPort, ExchangePort, NestingPort, Protocol):
    """One history's engine: every port, over the same :attr:`root`."""

    def keeps_history(self) -> bool:
        """Return whether this engine keeps a history at all.

        ``False`` is the answer of the engine of a vault with no version
        control: it records nothing, and says so here.  It is another
        question than :meth:`ReadingPort.has_history`, which asks an engine
        that does keep one whether anything has been recorded in it yet.
        The policy asks it only where a vault without history has an answer
        of its own, which the engine's other answers would not produce.
        """
        ...
