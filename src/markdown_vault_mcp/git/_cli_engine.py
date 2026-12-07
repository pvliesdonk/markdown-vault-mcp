"""The git command line as a version-control engine.

:class:`GitCliEngine` implements :class:`~markdown_vault_mcp.git._engine.ReadingPort`
by running ``git``.  It owns the argv and the output framing of every command
it runs, so the history policy above it never builds a git argument or parses
git's output.

Subprocess calls are module-qualified (``subprocess.run``) so the test suite's
global monkeypatch still intercepts them.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from markdown_vault_mcp.git._engine import (
    RENAME_SIMILARITY_PERCENT,
    Change,
    Comparison,
    EngineError,
    RevisionChanges,
    RevisionInfo,
    StoredEntry,
    Window,
)
from markdown_vault_mcp.git._run import literal_pathspec, run_git_capturing

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from pathlib import Path

# The port's rename threshold as git's flag, for every query that resolves a
# note across a rename — the single-note walks and the two-rev resolution
# alike; why it is one value, and why 30%, is on the port's constant.  At git's
# 50% default a rename that also rewrote half the note reports as an unrelated
# add plus delete.  Passing the flag explicitly also overrides the operator's
# ``diff.renames`` (verified for true/false/copies), so rename detection is on
# regardless of their config — the same reason the limit below is pinned.
# Copy detection is a different matter: ``--follow`` turns it on by itself, so
# ``C`` records reach the walks and are handled there.
_RENAME_THRESHOLD = f"--find-renames={RENAME_SIMILARITY_PERCENT}"

# Rename-detection is capped per commit; a commit renaming more files than the
# cap degrades every rename to add+delete, which the walks then misread.
# Pinning the value keeps that boundary a property of this code rather than of
# whatever the operator has in their git config.
_RENAME_LIMIT = "diff.renameLimit=2000"

# \x1e (ASCII Record Separator) marks the start of each commit block in
# ``git log`` output.  Commit messages do not carry it, and while a POSIX
# filename legally may, git has no framing that would let a block boundary be
# found without a marker of some kind.
_HISTORY_SENTINEL = "\x1e"

# What a listing asks git to print for each commit: the five header fields of
# a :class:`RevisionInfo`, NUL-separated behind the block marker.
_REVISION_INFO_FORMAT = (
    f"--format={_HISTORY_SENTINEL}%H%x00%h%x00%aI%x00%aN <%aE>%x00%s"
)

# The same listing without the author, for the walks a comparison is built on.
_OUTLINE_FORMAT = f"--format={_HISTORY_SENTINEL}%H%x00%h%x00%aI%x00%s"

# Git's well-known empty-tree SHA: a real object in every repository.
# Used to diff a parent-less (root/orphan) commit against "nothing".
_EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

# Patch and ``--stat`` payloads name files in their own body.  Under git's
# default ``core.quotePath`` a non-ASCII name is rendered there octal-escaped
# inside double quotes, so the diff a caller reads back names a file they
# cannot then look up.  This is a rendering choice rather than the framing
# problem the log readers have (nothing parses these payloads — they are
# handed to the caller as text), so the config override is the right tool
# here where ``-z`` is the right tool there.
_READABLE_PATHS = ("-c", "core.quotePath=false")

# Git's file mode for a symlink.  The blob behind one holds the link *target*
# as text, not the linked note's content.
_SYMLINK_MODE = "120000"


def _first_parent_records_args(cur_rel: str, revs: str | None) -> list[str]:
    """Assemble Git arguments for the walk that resolves a note's names.

    ``-m --first-parent`` is load-bearing, not decoration: a rename performed
    *while resolving a merge* appears in no parent's diff, so a plain walk
    prints no record for it — before git 2.56 it returned nothing at all, and
    from 2.56 it crosses the merge without saying it did (#1779) — leaving the
    reader unable to say which name the note had before (#1306).
    Restricting to the first parent and asking for its diff surfaces that
    rename as an ordinary ``R`` record.

    ``-z`` frames paths by NUL, so a path containing a space, a quote or a
    newline survives intact and no ``core.quotePath`` unescaping is needed.

    Args:
        cur_rel: The note's path, repo-relative and posix.
        revs: What to walk: a range (``"<ref>..HEAD"``) or a single revision
            to walk back from, or ``None`` for ``HEAD`` without a bound.
    """
    cmd = [
        "-c",
        _RENAME_LIMIT,
        "log",
        "-m",
        "--first-parent",
        "--follow",
        "--name-status",
        "-z",
        _RENAME_THRESHOLD,
        f"--format={_HISTORY_SENTINEL}%H",
    ]
    if revs is not None:
        cmd.append(revs)
    return [*cmd, "--", literal_pathspec(cur_rel)]


def _follow_records_args(pathspec: str, revs: str | None) -> list[str]:
    """Assemble Git arguments for the plain ``--follow`` walk of one path.

    Unlike :func:`_first_parent_records_args` this walks every line of descent
    and reports each commit by git's own choice of diff, which is the walk the
    history listing runs and so the one its lineage boundary has to match.

    Args:
        pathspec: The path to follow.
        revs: What to walk: a range (``"<ref>..HEAD"``), a single revision to
            walk back from, or ``None`` for ``HEAD`` without a bound.
    """
    cmd = [
        "-c",
        _RENAME_LIMIT,
        "log",
        "-z",
        "--follow",
        "--name-status",
        _RENAME_THRESHOLD,
        f"--format={_HISTORY_SENTINEL}%H",
    ]
    if revs is not None:
        cmd.append(revs)
    return [*cmd, "--", literal_pathspec(pathspec)]


def _split_z_block(block: str, field_count: int) -> tuple[list[str], list[str]] | None:
    """Split one ``git log -z`` commit block into header fields and paths.

    ``-z`` terminates the ``--format`` output with NUL instead of a newline,
    then — when a file list follows — emits a single ``\\n`` before the first
    path and terminates every path with NUL.  So a block reads
    ``field1\\0...fieldN\\0`` optionally followed by ``\\npath1\\0path2\\0``.
    Paths arrive as git recorded them rather than octal-escaped: ``-z``
    suppresses the double-quoted rendering ``core.quotePath`` produces for
    non-ASCII names, and unlike ``-c core.quotePath=false`` it also covers the
    names git quotes unconditionally (a double quote, tab, or newline in the
    path). Path streams are captured without universal-newline translation,
    so CR and CRLF in names survive too (#1290).

    Exactly one trailing empty token is dropped — the one git's final NUL
    creates — rather than every trailing empty, because a commit with an empty
    subject contributes a legitimately empty field.  Likewise exactly one
    leading newline is removed from the first path token, since a filename may
    legally begin with one.

    Args:
        block: One commit block, sentinel already stripped.
        field_count: Number of ``--format`` fields the block's header carries.

    Returns:
        ``(header_fields, paths)``, or ``None`` when the block is empty or
        carries fewer than *field_count* header fields.
    """
    tokens = block.split("\0")
    if tokens and not tokens[-1]:
        tokens.pop()
    if len(tokens) < field_count:
        return None
    paths = tokens[field_count:]
    if paths and paths[0].startswith("\n"):
        paths[0] = paths[0][1:]
    return tokens[:field_count], paths


def _block_changes(path_tokens: list[str]) -> tuple[Change, ...]:
    """Return the records in one run of ``--name-status`` tokens.

    A record is a status token followed by one path, or two for ``R``/``C``.
    An empty padding token is skipped; a truncated record ends the scan.
    """
    changes: list[Change] = []
    i = 0
    while i < len(path_tokens):
        status = path_tokens[i]
        if not status:
            i += 1
            continue
        wanted = 2 if status[0] in ("R", "C") else 1
        paths = path_tokens[i + 1 : i + 1 + wanted]
        if len(paths) < wanted:
            break
        changes.append(Change(status, tuple(paths)))
        i += 1 + wanted
    return tuple(changes)


def _revision_changes(raw: str) -> list[RevisionChanges]:
    """Parse a ``-z --name-status --format=\\x1e%H`` stream, one entry a commit.

    A commit git printed no record for still yields an entry, with no changes:
    that it was listed is itself what the walk reported.
    """
    revisions: list[RevisionChanges] = []
    for block in raw.split(_HISTORY_SENTINEL):
        split = _split_z_block(block, 1)
        if split is None:
            continue
        (sha,), path_tokens = split
        revisions.append(RevisionChanges(sha, _block_changes(path_tokens)))
    return revisions


def _window_args(window: Window) -> list[str]:
    """Return the flags that cap a walk and bound it by date.

    ``--since`` and ``--until`` compare committer dates and include a commit
    dated exactly at the bound.  Git accepts any text for either without
    complaint, so a date it cannot read filters silently instead of failing.
    """
    args: list[str] = []
    if window.limit is not None:
        args.append(f"-n{window.limit}")
    if window.from_date:
        args.append(f"--since={window.from_date}")
    if window.to_date:
        args.append(f"--until={window.to_date}")
    return args


def _revision_info(block: str) -> RevisionInfo | None:
    """Parse one :data:`_REVISION_INFO_FORMAT` block of a ``-z`` stream.

    Args:
        block: One commit block, sentinel already stripped: five
            NUL-terminated header fields, then the block's paths (see
            :func:`_split_z_block`).

    Returns:
        The record, or ``None`` for an empty or malformed block.  The paths
        are the block's non-empty path tokens, otherwise byte-for-byte: in a
        ``-z`` stream leading and trailing whitespace is part of a filename.
    """
    split = _split_z_block(block, 5)
    if split is None:
        return None
    (sha, short_sha, date, author, subject), path_tokens = split
    paths = tuple(token for token in path_tokens if token)
    return RevisionInfo(sha, short_sha, date, author, subject, paths)


def _outline(block: str) -> RevisionInfo | None:
    """Parse one :data:`_OUTLINE_FORMAT` block of a ``-z`` stream.

    Returns:
        The record, with no author, or ``None`` for an empty or malformed
        block.  Its paths are the block's non-empty path tokens: the names git
        recorded rather than its quoted rendering of them, so one can be
        handed straight back as a pathspec (see :func:`_split_z_block`, #1290).
    """
    split = _split_z_block(block, 4)
    if split is None:
        return None
    (sha, short_sha, date, subject), path_tokens = split
    paths = tuple(token for token in path_tokens if token)
    return RevisionInfo(sha, short_sha, date, "", subject, paths)


def _outlines(raw: str) -> list[RevisionInfo]:
    """Parse an :data:`_OUTLINE_FORMAT` stream, one record a commit."""
    blocks = (_outline(block) for block in raw.split(_HISTORY_SENTINEL))
    return [info for info in blocks if info is not None]


def _revisions(earlier: str | None, later: str | None) -> tuple[str, str]:
    """Spell a comparison's two revisions: ``HEAD`` for now, ``^`` for a parent."""
    to_rev = "HEAD" if later is None else later
    return (f"{to_rev}^" if earlier is None else earlier), to_rev


def _comparison_args(comparison: Comparison) -> list[str]:
    """Return the ref/path portion of a ``git diff`` for *comparison*.

    One of three forms: two blob specs where the document changed name, so git
    pairs the rename instead of reporting delete plus add; the empty tree and
    a revision followed by a pathspec; or a range followed by a pathspec.  The
    pathspec is literal, and may be an absolute path inside the worktree.
    """
    earlier, later = _revisions(comparison.earlier, comparison.later)
    if comparison.earlier_path is not None:
        return [f"{earlier}:{comparison.earlier_path}", f"{later}:{comparison.path}"]
    pathspec = literal_pathspec(comparison.path)
    if comparison.from_empty:
        return [earlier, later, "--", pathspec]
    return [f"{earlier}..{later}", "--", pathspec]


def _revision_infos(raw: str) -> list[RevisionInfo]:
    """Parse a :data:`_REVISION_INFO_FORMAT` stream, one record a commit.

    The stream starts with the sentinel, so the first block is empty; it is
    dropped along with any other empty or malformed block.
    """
    blocks = (_revision_info(block) for block in raw.split(_HISTORY_SENTINEL))
    return [info for info in blocks if info is not None]


def _iter_name_status(raw: str) -> Iterator[Change]:
    """Yield the records of a ``-z --name-status`` stream, newest first.

    The stream interleaves ``\\x1e<sha>`` commit markers with records; a record
    is a status token followed by one path, or two for ``R``/``C``.  Only the
    status token is stripped of the newline git emits after a commit header —
    path tokens are yielded byte-for-byte, since a leading newline is legal in
    a filename.
    """
    tokens = raw.split("\0")
    i = 0
    while i < len(tokens):
        status = tokens[i].lstrip("\n")
        if not status or status.startswith(_HISTORY_SENTINEL):
            i += 1
            continue
        wanted = 2 if status[0] in ("R", "C") else 1
        paths = tokens[i + 1 : i + 1 + wanted]
        if len(paths) < wanted or not all(paths):
            # A short record, or one whose path slot is the stream's trailing
            # empty token: either way the record is incomplete, and half a
            # rename is not something to reason about.
            return
        yield Change(status, tuple(paths))
        i += 1 + wanted


class GitCliEngine:
    """Reads one git repository's history through the git command line.

    An instance is bound to a repository root and to the environment its
    commands run in, and holds no other state.

    Args:
        root: The repository's top-level directory.
        env: Environment for the git subprocesses, typically from
            :func:`~markdown_vault_mcp.git._run.git_env`; ``None`` inherits
            the server's.
    """

    def __init__(self, root: Path, env: dict[str, str] | None = None) -> None:
        self._root = root
        self._env = env

    @property
    def root(self) -> Path:
        """The repository's top-level directory."""
        return self._root

    def _git(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run ``git`` in the repository, capturing text output."""
        return subprocess.run(
            ["git", "-C", str(self._root), *args],
            capture_output=True,
            text=True,
            check=False,
            env=self._env,
        )

    def resolve_revision(self, ref: str) -> str | None:
        """Return the full id of the commit *ref* names, or ``None``.

        ``rev-parse --verify --quiet <ref>^{commit}`` exits 1, silently, for an
        unknown ref, a prefix no commit uniquely matches, or one naming another
        kind of object. Any other exit is the repository's failure.

        Raises:
            EngineError: If ``git rev-parse`` fails for another reason.
        """
        result = self._git(
            "rev-parse",
            "--verify",
            "--quiet",
            "--end-of-options",
            f"{ref}^{{commit}}",
        )
        if result.returncode == 0:
            return result.stdout.strip()
        if result.returncode == 1:
            return None
        raise EngineError(f"git rev-parse failed for {ref!r}: {result.stderr.strip()}")

    def has_history(self) -> bool:
        """True once the repository has a commit; False while HEAD is unborn.

        ``rev-parse --verify --quiet HEAD`` exits 1 both for an unborn HEAD and
        for an unreadable branch ref, so an exit 1 counts as unborn only when
        ``symbolic-ref -q HEAD`` still names a branch.

        Raises:
            EngineError: If HEAD cannot be read for any other reason.
        """
        head = self._git("rev-parse", "--verify", "--quiet", "HEAD")
        if head.returncode == 0:
            return True
        if head.returncode == 1:
            branch = self._git("symbolic-ref", "-q", "HEAD")
            if branch.returncode == 0:
                return False
            head = branch
        raise EngineError(f"git could not read HEAD: {head.stderr.strip()}")

    def is_ancestor(self, revision: str) -> bool:
        """Return whether HEAD descends from the commit *revision*.

        *revision* must be a full commit id, so that ``merge-base``'s exit 1
        means "not an ancestor" and any other failure is the repository's.

        Raises:
            EngineError: If ``git merge-base`` fails.
        """
        result = self._git("merge-base", "--is-ancestor", revision, "HEAD")
        if result.returncode == 1:
            return False
        if result.returncode != 0:
            raise EngineError(
                f"git merge-base failed for {revision!r}: {result.stderr.strip()}"
            )
        return True

    def is_recorded(self, path: str) -> bool:
        """Return whether git tracks the file at *path*.

        Raises:
            EngineError: If ``git ls-files`` fails.
        """
        result = self._git("ls-files", "--", literal_pathspec(path))
        if result.returncode != 0:
            raise EngineError(f"git ls-files failed: {result.stderr.strip()}")
        return bool(result.stdout.strip())

    def changes_since(self, revision: str, path: str) -> Iterator[Change]:
        """Yield git's records for *path* over ``revision..HEAD``, newest first.

        See :func:`_first_parent_records_args` for why the walk is shaped the
        way it is.  The command runs before the first record is asked for, so
        a failure is raised by this call and not by the iteration.

        Raises:
            EngineError: If ``git log`` fails.
        """
        result = run_git_capturing(
            self._root,
            *_first_parent_records_args(path, f"{revision}..HEAD"),
            preserve_newlines=True,
            env=self._env,
        )
        if result.returncode != 0:
            raise EngineError(
                f"Could not read history for revision {revision!r}: "
                f"{(result.stderr or '').strip()}"
            )
        return _iter_name_status(result.stdout)

    def revisions_changing(
        self,
        path: str,
        *,
        start: str | None = None,
        since: str | None = None,
        first_parent: bool = False,
    ) -> list[RevisionChanges]:
        """Return the commits ``git log --follow`` lists for *path*, newest first.

        *first_parent* selects between two commands that differ in more than
        the flag: see :func:`_first_parent_records_args` and
        :func:`_follow_records_args`.  *path* reaches git as a literal
        pathspec, which git also accepts as an absolute path inside the
        worktree.  *since* becomes the range ``<since>..<start or HEAD>`` and
        a *start* alone is passed as given.  With neither, the first-parent
        walk names ``HEAD`` and the plain one names no revision at all, which
        git reads as ``HEAD``: each argv is the one its caller always ran.

        Raises:
            EngineError: If ``git log`` fails.
        """
        revs: str | None
        if since is not None:
            revs = f"{since}..{start or 'HEAD'}"
        elif first_parent:
            revs = start or "HEAD"
        else:
            revs = start
        build = _first_parent_records_args if first_parent else _follow_records_args
        result = run_git_capturing(
            self._root, *build(path, revs), preserve_newlines=True, env=self._env
        )
        if result.returncode != 0:
            raise EngineError(
                f"Could not read the history of {path!r}: "
                f"{(result.stderr or '').strip()}"
            )
        return _revision_changes(result.stdout)

    def revision_before(self, when: str) -> str | None:
        """Return the newest commit on HEAD dated at or before *when*.

        ``rev-list --before=<when> -1 HEAD`` compares committer dates, and a
        commit dated exactly *when* is the answer.  No path filter:
        ``rev-list`` has no ``--follow``, so filtering by a note's current
        path would silently miss the commits before a rename.

        Raises:
            EngineError: If ``git rev-list`` fails.  Git reads any date text
                without complaint, so that is the repository's failure and
                never the date's.
        """
        try:
            result = subprocess.run(
                [
                    "git",
                    "-C",
                    str(self._root),
                    "rev-list",
                    f"--before={when}",
                    "-1",
                    "HEAD",
                ],
                capture_output=True,
                text=True,
                check=True,
                env=self._env,
            )
        except subprocess.CalledProcessError as exc:
            raise EngineError(
                f"git rev-list failed while resolving timestamp {when!r}: "
                f"{(exc.stderr or '').strip()}"
            ) from exc
        return result.stdout.strip() or None

    def _listing(self, *args: str) -> list[RevisionInfo]:
        """Run a windowed ``git log`` and return its records.

        Paths are captured without newline translation (#1290).

        Raises:
            EngineError: If ``git log`` fails.
        """
        try:
            result = run_git_capturing(
                self._root, *args, preserve_newlines=True, env=self._env
            )
            result.check_returncode()
        except subprocess.CalledProcessError as exc:
            raise EngineError(f"git log failed: {(exc.stderr or '').strip()}") from exc
        return _revision_infos(result.stdout)

    def revisions_under(
        self,
        path: str,
        window: Window,
    ) -> list[RevisionInfo]:
        """Return the commits ``git log --name-only`` lists for *path*.

        No ``--follow``, which works for a single file only, and no rename
        detection, which would alter the ``--name-only`` output.  Git filters
        that output to the pathspec, so no sibling path leaks in.  ``-z``
        frames the paths by NUL, so a non-ASCII name arrives as git recorded
        it instead of octal-escaped inside double quotes.  *path* reaches git
        as a literal pathspec, which git also accepts as an absolute path
        inside the worktree.

        Raises:
            EngineError: If ``git log`` fails.
        """
        return self._listing(
            "log",
            "-z",
            _REVISION_INFO_FORMAT,
            *_window_args(window),
            "--name-only",
            "--",
            literal_pathspec(path),
        )

    def revisions_following(
        self,
        path: str,
        window: Window,
    ) -> list[RevisionInfo]:
        """Return the commits ``git log --follow`` lists for the file *path*.

        The walk carries :data:`_RENAME_THRESHOLD` and :data:`_RENAME_LIMIT`,
        so it crosses the same renames every other rename-crossing query here
        does: without them it stopped at a rename git scored under its 50%
        default and listed no commit for a revision a read would serve
        (#1297).  *path* reaches git as a literal pathspec, which git also
        accepts as an absolute path inside the worktree.

        Raises:
            EngineError: If ``git log`` fails.
        """
        return self._listing(
            "-c",
            _RENAME_LIMIT,
            "log",
            "-z",
            _REVISION_INFO_FORMAT,
            *_window_args(window),
            "--follow",
            _RENAME_THRESHOLD,
            "--",
            literal_pathspec(path),
        )

    def revisions_touching(
        self,
        path: str,
        *,
        start: str | None = None,
        exclude: Sequence[str] = (),
        window: Window,
    ) -> list[str]:
        """Return the commits ``git log`` lists for *path* under that one name.

        No ``--follow``: leaving rename detection out is what lets git apply
        its ordinary merge simplification, so a merge is listed only where it
        changed the path relative to what it merged.  The walk starts at
        *start*, or ``HEAD``, and *exclude* follows ``--not``.

        Raises:
            EngineError: If ``git log`` fails.
        """
        revs = [start or "HEAD"]
        if exclude:
            revs += ["--not", *exclude]
        result = self._git(
            "log",
            "--format=%H",
            *_window_args(window),
            *revs,
            "--",
            literal_pathspec(path),
        )
        if result.returncode != 0:
            raise EngineError(
                f"Could not list the revisions of {path!r}: {result.stderr.strip()}"
            )
        return result.stdout.split()

    def describe_revisions(self, revisions: Iterable[str]) -> list[RevisionInfo]:
        """Return ``git log --no-walk`` records for exactly *revisions*.

        ``--no-walk`` formats the commits named and orders them by date, which
        puts commits gathered from several walks into one sequence without
        anything here comparing timestamps across time zones.  The ids are
        passed sorted, so the same set always makes the same command.

        Raises:
            EngineError: If ``git log`` fails.
        """
        result = self._git(
            "log", "--no-walk", "-z", _REVISION_INFO_FORMAT, *sorted(revisions), "--"
        )
        if result.returncode != 0:
            raise EngineError(
                f"Could not describe the revisions: {result.stderr.strip()}"
            )
        return _revision_infos(result.stdout)

    def parents(self, revision: str) -> list[str]:
        """Return the parents of the commit *revision*, first parent first.

        Raises:
            EngineError: If ``git rev-list`` fails.
        """
        result = self._git("rev-list", "--parents", "-n1", revision)
        if result.returncode != 0:
            raise EngineError(
                f"git rev-list failed for {revision!r}: {result.stderr.strip()}"
            )
        return result.stdout.split()[1:]

    def changes_between(
        self, earlier: str | None, later: str | None
    ) -> tuple[Change, ...]:
        """Return the records of ``git diff --name-status <earlier> <later>``.

        ``None`` is spelled ``<later>^`` for *earlier* and ``HEAD`` for *later*.

        A plain ``git diff`` with neither ``--find-copies`` nor ``--follow``
        prints no ``C`` record, but one would be parsed like any other.

        Raises:
            EngineError: If ``git diff`` fails.
        """
        earlier, later = _revisions(earlier, later)
        try:
            result = run_git_capturing(
                self._root,
                "diff",
                "--name-status",
                _RENAME_THRESHOLD,
                "-z",
                earlier,
                later,
                preserve_newlines=True,
                env=self._env,
            )
            result.check_returncode()
        except subprocess.CalledProcessError as exc:
            raise EngineError(
                f"git diff failed for {earlier!r} and {later!r}: "
                f"{(exc.stderr or '').strip()}"
            ) from exc
        # Stream: <status>\0<path>\0, with a second path for R*/C* records.
        return _block_changes(result.stdout.split("\0")[:-1])

    def entry_at(self, revision: str, path: str) -> StoredEntry | None:
        """Return the tree entry for *path* at the commit *revision*.

        Deliberately not ``git cat-file <ref>:<path>``.  That syntax is not a
        pathspec but a revision expression, and git resolves an unmatched one
        to whatever else it can parse: for a note named ``star*note.md`` it
        returns the *commit* object, so a size check passes against the wrong
        object and the subsequent blob read fails with a message on stderr and
        an exit status of **zero** — which reads as an empty note.  Asking the
        tree instead keeps the lookup a pathspec, and so glob-proof like every
        other in this package, and yields the mode, the object id, and the
        size in one call, with the blob then fetched by its own hash.

        Raises:
            EngineError: If ``git ls-tree`` fails or prints what cannot be
                parsed.
        """
        result = run_git_capturing(
            self._root,
            "ls-tree",
            "-l",
            "-z",
            revision,
            "--",
            literal_pathspec(path),
            preserve_newlines=True,
            env=self._env,
        )
        if result.returncode != 0:
            raise EngineError(
                f"git ls-tree failed for {path!r} at {revision!r}: "
                f"{result.stderr.strip()}"
            )
        entry = result.stdout.split("\0")[0].strip()
        if not entry:
            return None
        # ``<mode> SP <type> SP <sha> SP* <size> TAB <path>`` — the path may
        # hold anything, so split off the metadata by the single tab and no
        # further.
        meta = entry.split("\t", 1)[0].split()
        if len(meta) != 4:
            raise EngineError(f"Could not read {path!r} at revision {revision!r}.")
        mode, kind, sha, size = meta
        return StoredEntry(
            kind=kind,
            is_symlink=mode == _SYMLINK_MODE,
            object_id=sha,
            size=int(size) if size.isdigit() else None,
        )

    def read_object(self, object_id: str) -> bytes:
        """Return the bytes of the blob *object_id*.

        Raises:
            EngineError: If ``git cat-file`` fails.
        """
        blob = subprocess.run(
            ["git", "-C", str(self._root), "cat-file", "blob", object_id],
            capture_output=True,
            check=False,
            env=self._env,
        )
        if blob.returncode != 0:
            raise EngineError(
                f"Could not read object {object_id} from git history: "
                f"{blob.stderr.decode(errors='replace').strip()}"
            )
        return blob.stdout

    def latest_revision(self, path: str) -> str | None:
        """Return the newest commit that touched *path*, or ``None``."""
        found = self._git("log", "-1", "--format=%H", "--", literal_pathspec(path))
        sha = found.stdout.strip()
        if found.returncode != 0 or not sha:
            return None
        return sha

    def matches_revision(self, revision: str, path: str) -> bool:
        """Return whether the working tree's *path* equals the commit's.

        ``git diff`` is blind to an untracked file, so a caller that needs the
        file to be tracked asks :meth:`is_recorded` first.
        """
        clean = subprocess.run(
            [
                "git",
                "-C",
                str(self._root),
                "diff",
                "--quiet",
                revision,
                "--",
                literal_pathspec(path),
            ],
            capture_output=True,
            check=False,
            env=self._env,
        )
        return clean.returncode == 0

    def revisions_since(
        self, path: str, revision: str, limit: int | None
    ) -> list[RevisionInfo]:
        """Return the commits ``git log --follow`` lists in ``revision..HEAD``.

        ``--name-only`` gives each commit the name the file had there, and
        ``-z`` is what makes that name usable as a pathspec: without it a
        non-ASCII name arrives octal-escaped inside double quotes.  The walk
        pins :data:`_RENAME_THRESHOLD`, because at git's default it stopped at
        a rename it scored under 50% (#1297).  *path* reaches git as a literal
        pathspec, which git also accepts as an absolute path.

        Raises:
            EngineError: If ``git log`` fails.
        """
        cmd = [
            "-c",
            _RENAME_LIMIT,
            "log",
            "-z",
            "--follow",
            _RENAME_THRESHOLD,
            _OUTLINE_FORMAT,
            "--name-only",
        ]
        if limit is not None:
            cmd.append(f"-n{limit}")
        cmd += [f"{revision}..HEAD", "--", literal_pathspec(path)]
        try:
            result = run_git_capturing(
                self._root, *cmd, preserve_newlines=True, env=self._env
            )
            result.check_returncode()
        except subprocess.CalledProcessError as exc:
            raise EngineError(
                f"git log failed listing commits since {revision!r}: "
                f"{(exc.stderr or '').strip()}"
            ) from exc
        return _outlines(result.stdout)

    def outline_revisions(self, revisions: Iterable[str]) -> list[RevisionInfo]:
        """Return ``git log --no-walk`` records, without author, for *revisions*.

        Raises:
            EngineError: If ``git log`` fails.
        """
        result = self._git(
            "log", "--no-walk", "-z", _OUTLINE_FORMAT, *sorted(revisions), "--"
        )
        if result.returncode != 0:
            raise EngineError(
                f"Could not outline the revisions: {result.stderr.strip()}"
            )
        return _outlines(result.stdout)

    def order_revisions(self, revisions: Iterable[str]) -> list[str]:
        """Return *revisions* in ``git log --no-walk`` order, newest first.

        Raises:
            EngineError: If ``git log`` fails.
        """
        result = self._git("log", "--no-walk", "--format=%H", *sorted(revisions), "--")
        if result.returncode != 0:
            raise EngineError(f"Could not order the revisions: {result.stderr.strip()}")
        return result.stdout.split()

    def has_parent(self, revision: str) -> bool:
        """Return whether ``<revision>^`` resolves; ``False`` when git fails."""
        probe = subprocess.run(
            [
                "git",
                "-C",
                str(self._root),
                "rev-parse",
                "--verify",
                "--quiet",
                f"{revision}^",
            ],
            capture_output=True,
            env=self._env,
        )
        return probe.returncode == 0

    def empty_state(self) -> str:
        """Return this repository's empty-tree object id.

        Resolved rather than hardcoded because the well-known constant is a
        SHA-1 id and is not a valid object in a SHA-256 repository (#1286).
        Falls back to the constant when resolution fails, which keeps a SHA-1
        repository — every repository that predates the option — working
        unchanged.
        """
        try:
            result = subprocess.run(
                ["git", "-C", str(self._root), "hash-object", "-t", "tree", "--stdin"],
                input="",
                capture_output=True,
                text=True,
                env=self._env,
                check=True,
            )
        except subprocess.CalledProcessError:
            return _EMPTY_TREE_SHA
        return result.stdout.strip() or _EMPTY_TREE_SHA

    def is_binary(self, comparison: Comparison) -> bool:
        """True if git reports the diff target as binary.

        ``git diff --numstat`` prints ``-\\t-\\t<path>`` for binary and real
        counts for text; empty output (no change) is non-binary.  A non-zero
        exit (a bad ref, say) yields empty stdout, so it is classified
        non-binary and the error is surfaced by the checked ``git diff`` that
        follows.  This is a detection probe, not the final word.
        """
        result = subprocess.run(
            [
                "git",
                "-C",
                str(self._root),
                "diff",
                "--numstat",
                *_comparison_args(comparison),
            ],
            capture_output=True,
            text=True,
            check=False,
            env=self._env,
        )
        first = result.stdout.strip().split("\n", 1)[0]
        return first.startswith("-\t-")

    def _rendered(self, *args: str) -> str:
        """Run a checked ``git`` whose output names paths readably.

        Raises:
            EngineError: If the command fails; the text is git's own.
        """
        try:
            result = subprocess.run(
                ["git", *_READABLE_PATHS, "-C", str(self._root), *args],
                capture_output=True,
                text=True,
                check=True,
                env=self._env,
            )
        except subprocess.CalledProcessError as exc:
            raise EngineError((exc.stderr or "").strip()) from exc
        return result.stdout

    def render(self, comparison: Comparison, *, summary: bool = False) -> str:
        """Return ``git diff``, or ``git diff --stat``, for *comparison*.

        A commit against its parent is asked for with an explicit ``-p`` and
        any other comparison relies on git's default: the same patch, by the
        two commands this code has always run.

        Raises:
            EngineError: If ``git diff`` fails.
        """
        flags = ["--stat"] if summary else ["-p"] if comparison.earlier is None else []
        return self._rendered("diff", *flags, *_comparison_args(comparison))

    def render_first(self, revision: str, path: str, *, summary: bool = False) -> str:
        """Return ``git show`` of *path* at the parent-less commit *revision*.

        Raises:
            EngineError: If ``git show`` fails.
        """
        return self._rendered(
            "show",
            "--format=",
            "--stat" if summary else "-p",
            revision,
            "--",
            literal_pathspec(path),
        )
