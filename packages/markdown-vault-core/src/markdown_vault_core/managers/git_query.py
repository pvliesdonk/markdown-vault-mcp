"""Git history, diff, and revision-read query manager.

Handles read-only git queries (commit history, diffs, a note's content at a
revision) with dependency injection — receives a
:class:`~markdown_vault_core.git.HistorySource`
(or ``None`` when the vault is not a git repository) and the ``source_dir``,
with no back-reference to :class:`Vault`. Sibling to
:class:`~markdown_vault_core.managers.link.LinkManager`. Extracted from
``Vault`` (#610) so the read facet stays thin.
"""

from __future__ import annotations

import logging
import re
import subprocess
from datetime import datetime
from typing import TYPE_CHECKING

import yaml

from markdown_vault_core.exceptions import DocumentNotFoundError, InvalidRequestError
from markdown_vault_core.git import RevisionQuery, RevisionReader
from markdown_vault_core.git.interfaces import UnrecordedPathAnswers
from markdown_vault_core.scanner import extract_section, list_section_headings
from markdown_vault_core.utils import (
    check_history_path,
    effective_attachment_extensions,
    is_note,
    reject_nul,
    resolve_inside,
    validate_history_dir,
    validate_history_path,
)
from markdown_vault_core.utils.fs import is_directory, is_regular_file

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from markdown_vault_core.git import HistorySource
    from markdown_vault_core.types import HistoryEntry, RevisionContent, RevisionDiff

logger = logging.getLogger(__name__)


#: Accepted shape of a caller-supplied commit SHA: a full or abbreviated object
#: ID, in either hash algorithm git supports.  The upper bound is 64 rather than
#: 40 because a repository created with ``git init --object-format=sha256``
#: yields 64-hex commit IDs, which is what ``get_history`` hands the caller
#: there (#1284).  The check exists to keep caller input out of the git argv,
#: not to prove the object exists — git reports an unknown ref itself.
_SHA_RE = r"[0-9a-f]{4,64}"


# Keep a closed grammar: git's approximate parser silently ignores unknown text.
_ISO_DATE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"(?:[Tt ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])?)?"
)
# Nine-digit quantities are read as absolute Unix timestamps by git before
# its relative parser runs; zero-padded quantities can be silently ignored.
_RELATIVE_QUANTITY = (
    r"(?:0|[1-9][0-9]{0,7}) (?:second|minute|hour|day|week|month|year)s?"
)
_RELATIVE_DATE = re.compile(
    rf"(?:now|today|yesterday|{_RELATIVE_QUANTITY}(?: {_RELATIVE_QUANTITY})* ago)",
    re.IGNORECASE | re.ASCII,
)


# Conservative upper bounds also protect git's signed-int duration arithmetic.
_UNIT_SECONDS = {
    "second": 1,
    "minute": 60,
    "hour": 3600,
    "day": 86400,
    "week": 604800,
    "month": 31 * 86400,
    "year": 366 * 86400,
}

_GIT_TIMESTAMP_MAX = 4102444799  # 2099-12-31T23:59:59Z (git's date.c).


def _valid_relative_date(value: str) -> bool:
    """Keep durations after the epoch and below git's signed-int arithmetic limit."""
    if not _RELATIVE_DATE.fullmatch(value):
        return False
    quantities = re.findall(r"([0-9]+) ([a-z]+)", value.lower())
    seconds = sum(int(n) * _UNIT_SECONDS[unit.rstrip("s")] for n, unit in quantities)
    # Calendar month/year shifts and local timezone offsets need a day's margin.
    return seconds <= min(2**31 - 1, datetime.now().timestamp() - 86400)


def _valid_calendar_date(value: str) -> bool:
    """Check the calendar and UTC bounds git's strict date parser supports."""
    if not _ISO_DATE.fullmatch(value):
        return False
    try:
        parsed = datetime.fromisoformat(value)
        # Date-only input keeps git's current local clock time on that date.
        # Require the whole day to be representable, rather than a clock race.
        end = (
            parsed.replace(hour=23, minute=59, second=59)
            if len(value) == 10
            else parsed
        )
        return (
            1970 <= parsed.year <= 2099
            and 0 <= parsed.timestamp() <= end.timestamp() <= _GIT_TIMESTAMP_MAX
        )
    except (ValueError, OverflowError, OSError):
        return False


def _validate_date(
    name: str, value: str | None, *, now: datetime | None = None
) -> str | None:
    """Refuse unsupported date text before git can silently reinterpret it.

    ISO calendar dates/times are checked for valid fields. Relative dates use
    an explicit subset of git's grammar. Accepted text is forwarded unchanged,
    preserving git's local-time, relative-date and inclusive-boundary
    semantics, except ``today``: git before 2.56 ignores that word and reads
    it as the current time, so it is sent as today's local midnight, the
    meaning git 2.56 gives it.

    Args:
        name: The argument's name, quoted in the refusal.
        value: The caller's date text, or ``None`` for no filter.
        now: The local time ``today`` is resolved against; defaults to now.

    Returns:
        The text to pass to git, or ``None`` when *value* is ``None``.

    Raises:
        InvalidRequestError: If *value* is not a supported date expression.
    """
    if value is not None and value.lower() == "today":
        midnight = (now or datetime.now()).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        return midnight.strftime("%Y-%m-%dT%H:%M:%S")
    if value is None or _valid_relative_date(value) or _valid_calendar_date(value):
        return value
    tool = "get_diff" if name == "since_timestamp" else "get_history"
    raise InvalidRequestError(
        f"{name} {value!r} is not a supported date. Call {tool} with {name} "
        "as an ISO calendar date/time within 1970-2099 "
        "(such as '2026-04-01T00:00:00Z'), "
        "'now', 'today', 'yesterday', or whole numbers of seconds to years "
        "followed by 'ago' (such as '1 week ago'), each number at most eight "
        "digits without leading zeros and the total reaching no further back "
        "than 1970."
    )


class GitQueryManager:
    """Read-only git history, diff, and revision queries.

    Holds a ``HistorySource`` for history and diff, and gates the revision
    surface on a separate ``isinstance`` check against ``RevisionReader``
    (#1229, #1137) — so it stays coupled to neither the commit nor the sync
    surface, and a backend offering only history is still a usable one.
    ``GitWriteStrategy`` is the implementation every vault supplies: one
    that keeps no history has a store too (#2504), and that store gives the
    empty history, the empty diff and the revision-read refusal itself.

    Args:
        git_strategy: The history source to query.
        source_dir: Absolute path to the vault root directory.
        attachment_extensions: Allowed attachment file extensions, in any
            case and with or without leading dots (e.g. ``["png", "pdf"]``).
            ``None`` uses the default set from
            :data:`~markdown_vault_core.types.DEFAULT_ATTACHMENT_EXTENSIONS`.
            Passed to :func:`~markdown_vault_core.utils.validate_history_path`
            so that history/diff queries accept attachments as well as notes.
        max_note_read_bytes: Read cap applied to a note fetched at a revision,
            matching the cap :class:`~markdown_vault_core.managers.document.DocumentManager`
            applies on disk.  ``0`` disables it.
    """

    def __init__(
        self,
        git_strategy: HistorySource,
        source_dir: Path,
        attachment_extensions: Sequence[str] | None = None,
        max_note_read_bytes: int = 0,
    ) -> None:
        self._git_strategy = git_strategy
        self._source_dir = source_dir
        self._attachment_extensions = effective_attachment_extensions(
            attachment_extensions
        )
        self._max_note_read_bytes = max_note_read_bytes

    def get_history(
        self,
        path: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 20,
    ) -> list[HistoryEntry]:
        """Return commits that touched a note, attachment, folder, or the whole vault.

        When *path* is ``None``, queries the full vault history.  Returns an
        empty list for vaults whose source directory is not inside a git
        repository.

        A *path* that resolves to an existing directory scopes history to that
        subtree (``git log -- <dir>``); a ``.md`` note or a configured
        attachment scopes to that single file, following its renames back and
        stopping where it was created — a name that was freed and reused does
        not carry its previous occupant's commits (#1285); ``None`` returns
        vault-wide history.

        Args:
            path: Vault-relative path to filter on. An existing directory
                (e.g. ``"guides"``) scopes to its subtree; a ``.md`` note or a
                configured attachment (e.g. ``"notes/alpha.md"``,
                ``"assets/x.png"``) scopes to that file. ``None`` returns
                vault-wide history.
            since: ISO calendar date/time or relative date (e.g.
                ``"1 week ago"``): integer second/minute/hour/day/week/month/year
                quantities ending in ``ago``, or ``now``, ``today``, ``yesterday``.
                Passed as ``--since`` to ``git log``.
                ``None`` disables the filter.
            until: ISO calendar date/time or relative date, passed as
                ``--until`` to ``git log``.  ``None`` disables the filter.
                Both ``since`` and ``until`` boundaries are **inclusive**: a
                commit whose committer date equals either endpoint is included
                in the result.
            limit: Maximum number of commits to return.  Clamped to
                ``[1, 100]``.  Defaults to ``20``.

        Returns:
            List of :class:`~markdown_vault_core.types.HistoryEntry` ordered
            newest-first.  Empty list when the vault has no git history or
            the note has no commits in the given range.  The
            ``paths_changed`` field on each entry is populated for vault-wide
            queries (``path=None``) and directory queries (the subtree files
            the commit touched); it is always empty for single-note queries,
            since the path is already determined by the query arguments —
            callers know which file the commit touched without needing it
            echoed back.

        Raises:
            InvalidRequestError: If *path* is provided but fails path
                validation (a file with an unknown extension, path traversal,
                a NUL byte), or *since* / *until* is not a supported date.
        """
        since = _validate_date("since", since)
        until = _validate_date("until", until)
        abs_path: Path | None = None
        is_dir = False
        if path is not None:
            # A path pointing at a real directory scopes to that subtree; only
            # non-directories are held to the note/attachment extension rule.
            # Validate (NUL, containment) before the stat, which would
            # otherwise fail on such a path as a fault (#1636, #1625).
            if is_directory(resolve_inside(path, self._source_dir)):
                abs_path = validate_history_dir(path, self._source_dir)
                is_dir = True
            else:
                abs_path = validate_history_path(
                    path, self._source_dir, self._attachment_extensions
                )
        return self._git_strategy.get_file_history(
            self._source_dir, abs_path, since, limit, until=until, is_dir=is_dir
        )

    def get_diff(
        self,
        path: str,
        since_revision: str | None = None,
        since_timestamp: str | None = None,
        per_revision: bool = False,
        limit: int | None = None,
    ) -> str | list[RevisionDiff]:
        """Return the diff of a note or attachment between a reference point and HEAD.

        Exactly one of *since_revision* or *since_timestamp* must be supplied.

        Args:
            path: Vault-relative path of the note or attachment to diff.
                A ``.md`` note or a configured attachment (e.g.
                ``assets/x.png``).  Unknown extensions raise ``ValueError``.
            since_revision: The revision to diff from, as :meth:`get_history`
                returns it (on a git-backed vault, 4-64 hex digits).  Mutually exclusive with
                *since_timestamp*.
            since_timestamp: A supported date in the same forms as ``since``
                in :meth:`get_history`, resolved via
                ``git rev-list --before=<ts> -1 HEAD`` to the most recent
                commit at or before that instant.  Boundary is
                **inclusive**: a commit whose committer date equals
                *since_timestamp* IS the resolved ref.  Mutually exclusive
                with *since_revision*.
            per_revision: When ``False`` (default), return a single unified diff
                string from the reference point to HEAD.  When ``True``,
                return one :class:`~markdown_vault_core.types.RevisionDiff` per
                intervening commit.
            limit: When *per_revision* is ``True``, cap the number of
                intervening commits returned to the *limit* most recent ones.
                Clamped to ``[1, 100]``.  ``None`` (the default) means
                unbounded (still bounded by the underlying ``since..HEAD``
                range).  Silently ignored when *per_revision* is ``False``.

        Returns:
            A unified diff string when *per_revision* is ``False``, or a list of
            :class:`~markdown_vault_core.types.RevisionDiff` when *per_revision* is
            ``True``.  For an attachment that git reports as binary, a
            ``--stat`` summary is returned (per-commit: ``--stat`` lines per
            commit) instead of a unified patch; a text attachment returns a
            full unified diff like a ``.md`` note.
            Returns an empty string / empty list when the file has no changes
            in the given range, or when the vault's source directory is not
            inside a git repository.  Per-revision (``per_revision=True``)
            attachment diffs are rename-aware (a copied file renders as an add).
            The diff describes the note the path names today: where that name
            was held by a different note earlier, a reference older than this
            note's creation renders as a creation rather than pairing the two
            notes' content (#1285).

        Raises:
            InvalidRequestError: If not exactly one of *since_revision* /
                *since_timestamp* is supplied, *since_revision* is not 4-64
                lowercase hex digits or names no commit, or *path* has an
                extension that is neither ``.md`` nor a configured attachment
                type, or *since_timestamp* is not a supported date.
            ValueError: If a git subprocess fails for any other reason.
        """
        since_timestamp = self._check_diff_request(
            path, since_revision, since_timestamp
        )
        abs_path = validate_history_path(
            path, self._source_dir, self._attachment_extensions
        )

        return self._git_strategy.get_file_diff(
            self._source_dir,
            abs_path,
            ref=since_revision,
            per_revision=per_revision,
            since_timestamp=since_timestamp,
            limit=limit if per_revision else None,
            # True for any non-.md path; get_file_diff only emits --stat if git also reports it binary — text attachments fall through to a full diff.
            summarize_binary=not is_note(path),
        )

    def _check_diff_request(
        self, path: str, since_revision: str | None, since_timestamp: str | None
    ) -> str | None:
        """Refuse what :meth:`get_diff` refuses before it asks git.

        Returns:
            *since_timestamp*, validated.

        Raises:
            InvalidRequestError: As :meth:`get_diff` documents, for the
                arguments and *path*'s spelling.
        """
        if (since_revision is None) == (since_timestamp is None):
            raise InvalidRequestError(
                "Exactly one of 'since_revision' or 'since_timestamp' must be provided"
            )
        since_timestamp = _validate_date("since_timestamp", since_timestamp)
        check_history_path(path, self._attachment_extensions)
        if since_revision is not None and not re.fullmatch(_SHA_RE, since_revision):
            raise InvalidRequestError(
                f"since_revision {since_revision!r} is not a revision this vault "
                "issued. Pass a revision from 'get_history' as given."
            )
        return since_timestamp

    def history_of_missing(
        self, path: str, since: str | None = None, until: str | None = None
    ) -> list[HistoryEntry]:
        """What :meth:`get_history` answers for *path* with nothing there.

        Git is not asked: the refusals :meth:`get_history` gives a path that
        is neither a folder nor a file are raised, and otherwise there is no
        history (#2684).

        Args:
            path: Vault-relative path, in canonical spelling.
            since: As :meth:`get_history` takes it.
            until: As :meth:`get_history` takes it.

        Returns:
            An empty list.

        Raises:
            InvalidRequestError: If a date is unsupported, or *path* holds a
                NUL byte or is neither ``.md`` nor an allowed attachment.
        """
        _validate_date("since", since)
        _validate_date("until", until)
        check_history_path(path, self._attachment_extensions)
        return []

    def diff_of_missing(
        self,
        path: str,
        since_revision: str | None = None,
        since_timestamp: str | None = None,
        per_revision: bool = False,
    ) -> str | list[RevisionDiff]:
        """What :meth:`get_diff` answers for *path* with nothing there.

        Git is never asked about *path*: the refusals :meth:`get_diff` gives
        before it asks git are raised, then the store refuses a *since_revision*
        that names no revision, as it does for any path (#2686), and
        otherwise there is no change (#2684).

        Args:
            path: Vault-relative path, in canonical spelling.
            since_revision: As :meth:`get_diff` takes it.
            since_timestamp: As :meth:`get_diff` takes it.
            per_revision: As :meth:`get_diff` takes it.

        Returns:
            ``[]`` when *per_revision*, else ``""``.

        Raises:
            InvalidRequestError: As :meth:`get_diff` raises it for the
                arguments and *path*'s spelling, or for a *since_revision* that
                names no revision.
        """
        self._check_diff_request(path, since_revision, since_timestamp)
        # Optional by design: a store that does not answer for unrecorded
        # paths has its diff base unchecked here.
        if since_revision is not None and isinstance(
            self._git_strategy, UnrecordedPathAnswers
        ):
            self._git_strategy.require_diff_base(self._source_dir, since_revision)
        return [] if per_revision else ""

    def missing_at_revision(self, path: str, revision: str) -> InvalidRequestError:
        """What :meth:`read_at_revision` refuses for *path* with nothing recorded.

        For a path the server does not serve, which version control never
        recorded (#2686). The store is asked about *revision* only, never
        about *path*; a store that cannot answer that gets the note
        not-found refusal.

        Args:
            path: Vault-relative path of the note, in canonical spelling,
                already through :meth:`check_revision_read`.
            revision: The revision asked for.

        Returns:
            The refusal to raise.

        Raises:
            InvalidRequestError: If *revision* is one a read refuses: not a
                commit, or not on the current history.
        """
        if isinstance(self._git_strategy, UnrecordedPathAnswers):
            return self._git_strategy.absent_at_ref(self._source_dir, path, revision)
        return DocumentNotFoundError.note(path)

    def check_revision_read(self, path: str, revision: str) -> None:
        """Refuse what :meth:`read_at_revision` refuses before it asks git.

        Args:
            path: Vault-relative path of the note.
            revision: The revision asked for.

        Raises:
            InvalidRequestError: If the vault is not git-backed, *path* is not
                a ``.md`` note, *revision* is not 4-64 lowercase hex digits,
                or *path* holds a NUL byte.
        """
        self._revision_reader()
        if not is_note(path):
            raise InvalidRequestError(
                f"Revision reads are for markdown notes; {path!r} is an "
                "attachment, whose content at a revision is binary. Use "
                "'get_history' and 'get_diff' to inspect its history."
            )
        if not re.fullmatch(_SHA_RE, revision):
            raise InvalidRequestError(
                f"revision {revision!r} is not a revision this vault issued. "
                "Pass one from 'get_history' or from a write result's "
                "'previous_revision', as given."
            )
        reject_nul(path)

    def _revision_reader(self) -> RevisionReader:
        """Return the store's revision-read facet, or explain its absence.

        Unlike :meth:`get_history` and :meth:`get_diff`, which degrade to an
        empty result without git, this raises: an empty string is
        indistinguishable from "the note was empty at that revision", and a
        caller about to restore content must not have to guess which it got.

        Raises:
            InvalidRequestError: When the vault has no git backing, or its
                store cannot serve revision reads: an operator's choice, not a
                fault (#1608).
        """
        if not isinstance(self._git_strategy, RevisionReader):
            raise InvalidRequestError(
                "Reading a note at a revision needs a vault that keeps a "
                "history; this vault keeps no history."
            )
        return self._git_strategy

    def read_at_revision(
        self, path: str, revision: str, *, section: str | None = None
    ) -> RevisionContent:
        """Return a note's content as it stood at *revision*.

        Resolution is by note, not by path: pass the path the note has today
        and git's own add/rename records are walked back.  Where they do not
        connect the note to that revision — a name since reused by a different
        note, a delete-and-recreate, a rename git cannot detect — this raises
        rather than returning content belonging to another note.

        Args:
            path: Vault-relative path of the note as it is named today.
                A note that no longer exists on disk is still readable, which
                is how a deleted note is recovered.
            revision: Commit SHA, as returned by :meth:`get_history` or by an
                overwriting write's ``previous_revision``.
            section: When provided, return only that section of the historical
                content, matched exactly as
                :meth:`~markdown_vault_core.managers.document.DocumentManager.read`
                matches it on disk.

        Returns:
            A :class:`~markdown_vault_core.types.RevisionContent`.

        Raises:
            InvalidRequestError: If the vault is not git-backed, *revision* is
                not a SHA or is not an ancestor of HEAD, *path* is not a
                ``.md`` note or escapes the vault, the note's identity cannot
                be traced to that revision, the content is over the read cap,
                or *section* is empty or not found there.
            DocumentUnreadableError: If the content at that revision is not
                valid UTF-8, or is a Git LFS pointer.
            ValueError: If git itself fails.
        """
        self.check_revision_read(path, revision)
        reader = self._revision_reader()
        abs_path = validate_history_path(
            path, self._source_dir, self._attachment_extensions
        )
        content = reader.get_file_at_ref(
            RevisionQuery(
                repo_path=self._source_dir,
                path=abs_path,
                ref=revision,
                # A section read is exempt from the whole-note cap, matching
                # DocumentManager.read, which returns the section before it
                # ever stats the file. The cap exists to bound what reaches
                # the model, and the escape hatch it points callers at is
                # precisely `section=`.
                max_bytes=0 if section is not None else self._max_note_read_bytes,
            )
        )
        if section is None:
            return content
        content.content = _section_of(content, section)
        return content

    def committed_revision(self, path: str) -> str | None:
        """Return the revision holding what is on disk for *path* right now.

        The breadcrumb an overwriting write hands back, read *before* the
        write lands.  Returns ``None`` rather than raising for every reason it
        might not be answerable — no git, no commit for the note yet, a
        working copy that has moved on, or git itself failing — because a
        write must never fail over a breadcrumb it could not compute.

        Args:
            path: Vault-relative path of the note.

        Returns:
            The commit SHA, or ``None`` when no revision provably holds the
            content currently on disk.
        """
        if not isinstance(self._git_strategy, RevisionReader):
            return None
        try:
            abs_path = validate_history_path(
                path, self._source_dir, self._attachment_extensions
            )
            # A note not on disk is being created, not overwritten: nothing is
            # replaced, and probing would walk the whole history to learn that
            # a never-seen path has no commit.
            if not is_regular_file(abs_path):
                return None
            return self._git_strategy.committed_revision(self._source_dir, abs_path)
        except (ValueError, OSError, subprocess.SubprocessError):
            logger.debug("previous_revision_unavailable path=%s", path, exc_info=True)
            return None


def _section_of(content: RevisionContent, section: str) -> str:
    """Return one section of a historical note, or explain why it is not there.

    Frontmatter is parsed to find the body, so a revision whose frontmatter
    was malformed surfaces as a caller-visible error rather than a YAML
    exception escaping the read.  Unlike the on-disk read, that is the
    caller's to change: the whole note at that revision is still readable.

    Raises:
        InvalidRequestError: If *section* is empty, the historical frontmatter
            cannot be parsed, or no heading matches (#1608).
    """
    if not section.strip():
        raise InvalidRequestError("section must be a non-empty heading")
    try:
        body = extract_section(content.content, section.strip())
        headings = list_section_headings(content.content)
    except yaml.YAMLError as exc:
        raise InvalidRequestError(
            f"{content.historical_path!r} had malformed frontmatter at revision "
            f"{content.revision!r}, so its sections cannot be resolved. Read the "
            "whole note at that revision instead."
        ) from exc
    if body is None:
        suggestions = ", ".join(repr(h) for h in headings[:10]) or "none"
        raise InvalidRequestError(
            f"Section {section!r} not found at revision {content.revision!r}. "
            f"Headings there: {suggestions}"
        )
    return body
