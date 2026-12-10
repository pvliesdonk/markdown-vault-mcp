"""The git command line as a version-control engine.

:class:`GitCliEngine` implements :class:`~markdown_vault_mcp.git._engine.ReadingPort`,
:class:`~markdown_vault_mcp.git._engine.RecordingPort`,
:class:`~markdown_vault_mcp.git._engine.ExchangePort` and
:class:`~markdown_vault_mcp.git._engine.NestingPort` by running ``git``.
It owns the argv and the output framing of every command it runs, so the
policy above it never builds a git argument or parses git's output.  With
the runner, :mod:`markdown_vault_mcp.git._run`, it is the only module of the
server that runs ``git`` (#1310).

Three operations belong to no port, because only the git engine's own
startup asks them: :meth:`GitCliEngine.clone`,
:meth:`GitCliEngine.origin_address` and :meth:`GitCliEngine.runtime_version`.

Subprocess calls are module-qualified (``subprocess.run``) so the test suite's
global monkeypatch still intercepts them.

Recording builds each revision from the bytes it was handed, in an index of
its own; how the git commands it uses behave is in
``docs/design/reference/git-recording-plumbing.md``.  Integrating two
revisions computes the merge with ``merge-tree`` and records it with
``commit-tree``, neither of which touches the checkout; how those behave is
in ``docs/design/reference/git-merge-plumbing.md``.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import stat
import subprocess
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from markdown_vault_mcp.git._engine import (
    RENAME_SIMILARITY_PERCENT,
    Accepted,
    Change,
    Comparison,
    Conflict,
    EngineCommandError,
    EngineError,
    EngineRefusal,
    Integration,
    RevisionChanges,
    RevisionInfo,
    Stored,
    StoredEntry,
    UnrelatedHistory,
    Window,
)
from markdown_vault_mcp.git._run import (
    literal_pathspec,
    resolve_tracking_ref,
    run_git,
    run_git_capturing,
)
from markdown_vault_mcp.git.health import log_git_stderr
from markdown_vault_mcp.utils.fs import (
    file_bytes,
    is_directory,
    is_regular_file,
    path_exists,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from typing import Any, BinaryIO, Literal

    from markdown_vault_mcp.git._engine import PendingChange, Signatory, Standing


logger = logging.getLogger(__name__)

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

# What a listing asks git to print for each commit: the four header fields of
# a :class:`RevisionInfo`, NUL-separated behind the block marker.
_REVISION_INFO_FORMAT = f"--format={_HISTORY_SENTINEL}%H%x00%aI%x00%aN <%aE>%x00%s"

# The same listing without the author, for the walks a comparison is built on.
_OUTLINE_FORMAT = f"--format={_HISTORY_SENTINEL}%H%x00%aI%x00%s"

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

# Git's modes for an ordinary file and for one its owner may run.
_FILE_MODE = "100644"
_EXECUTABLE_MODE = "100755"
_REGULAR_MODES = (_FILE_MODE, _EXECUTABLE_MODE)

# Storing an object, as every recorded file is stored.
_HASH = ("hash-object", "-w")

# What another process's unfinished work leaves in the git directory, and
# what to call it when recording refuses because of it.
_UNFINISHED = {
    "rebase-merge": "a rebase",
    "rebase-apply": "a rebase",
    "MERGE_HEAD": "a merge",
}

# ``merge-tree``'s conflict types the policy has an answer for, as the kind
# the port names; every other ``CONFLICT (...)`` type is ``"other"``.  The
# strings are the stable ones of its ``-z`` messages
# (docs/design/reference/git-merge-plumbing.md).
_CONFLICT = "CONFLICT ("
_CONFLICT_KINDS: dict[str, Literal["contents", "removed"]] = {
    "CONFLICT (contents)": "contents",
    "CONFLICT (binary)": "contents",
    "CONFLICT (modify/delete)": "removed",
}

# What git exits with when it prints a command's usage.  ``merge-tree`` does
# so for ``--write-tree`` before git 2.38, which took exactly three trees.
_USAGE_EXIT = 129
_INTEGRATION_NEEDS = "integrating a diverged history needs git 2.38 or later"

# The most paths one ``git ls-tree`` is asked about, which keeps a folder
# move of any size inside the operating system's argument limit.
_PATHS_PER_COMMAND = 500

# The mode of an index entry that records another repository's commit.
_GITLINK_MODE = b"160000"

# Git's ``read_gitfile_gently`` limit: a larger ``.git`` file is no gitfile.
_MAX_GITFILE_BYTES = 1 << 20

# ``git --version`` is a diagnostic, so it gets no longer than this.
_VERSION_TIMEOUT_S = 5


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

    ``--topo-order`` is load-bearing: the reader stops at the record that
    creates the note, so that record has to come after every commit that
    descends from it.  Git's default order is by commit date, which prints a
    commit on a merged line *after* the creation it descends from whenever
    that commit is not dated later, as two writers with disagreeing clocks
    produce, and the reader then never sees it (#2767).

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
        "--topo-order",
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
    split = _split_z_block(block, 4)
    if split is None:
        return None
    (sha, date, author, subject), path_tokens = split
    paths = tuple(token for token in path_tokens if token)
    return RevisionInfo(sha, date, author, subject, paths)


def _outline(block: str) -> RevisionInfo | None:
    """Parse one :data:`_OUTLINE_FORMAT` block of a ``-z`` stream.

    Returns:
        The record, with no author, or ``None`` for an empty or malformed
        block.  Its paths are the block's non-empty path tokens: the names git
        recorded rather than its quoted rendering of them, so one can be
        handed straight back as a pathspec (see :func:`_split_z_block`, #1290).
    """
    split = _split_z_block(block, 3)
    if split is None:
        return None
    (sha, date, subject), path_tokens = split
    paths = tuple(token for token in path_tokens if token)
    return RevisionInfo(sha, date, "", subject, paths)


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


def _is_tracked(root: str, path: Path) -> bool:
    """Return whether git tracks *path* in the repository at *root*.

    ``git ls-files`` lists the index, so a file staged or committed earlier
    answers ``True`` even once it has been removed from the working tree —
    which is exactly the state the old side of a rename is in by the time
    staging runs.

    Args:
        root: Git repository root, as a string.
        path: Absolute path to probe.

    Returns:
        ``True`` when the path is in the index.
    """
    result = subprocess.run(
        ["git", "-C", root, "ls-files", "--", literal_pathspec(str(path))],
        capture_output=True,
        text=True,
        check=False,
    )
    return bool(result.stdout.strip())


def _ignored_paths(root: str, paths: Sequence[Path]) -> set[str]:
    """Return which of *paths* git's exclude rules would refuse to add.

    Asked once for every path rather than once per path (#1250):
    :func:`_move_entries` needs the answer for both sides of a rename, and
    ``move_folder`` fires it once per moved file, so process spawn — not the
    rule matching — dominates a large reorganization.

    ``--no-index`` is deliberate. Without it ``git check-ignore`` answers
    "not ignored" for anything already in the index, but ``git add`` refuses
    a pathspec naming a file under an ignored directory *even when that file
    is tracked* — so the default answer would not match the rule this probe
    exists to predict.

    The paths go over ``--stdin`` with ``-z`` rather than as arguments:
    ``-z`` is accepted *only* with ``--stdin`` (``git`` exits with
    ``fatal: -z only makes sense with --stdin`` otherwise), and the
    newline-delimited reply it would otherwise produce is ambiguous for a
    filename containing a newline. Git echoes each ignored path back
    **verbatim**, so the strings returned here compare equal to the strings
    that were sent.

    Git defines exactly two answers: 0 for "some of them" and 1 for "none",
    so 1 is an ordinary negative reply rather than a failure. Every other
    code is a failure and is answered as "none excluded" — the negative code
    POSIX reports for a signal included, which is why the guard tests
    membership rather than ordering.

    Args:
        root: Git repository root, as a string.
        paths: Absolute paths to probe.

    Returns:
        The subset of ``str(path)`` values matching an exclude rule.
    """
    if not paths:
        return set()
    result = run_git_capturing(
        Path(root),
        "check-ignore",
        "--no-index",
        "-z",
        "--stdin",
        input="".join(f"{path}\0" for path in paths),
        preserve_newlines=True,
    )
    if result.returncode not in (0, 1):
        # Warned rather than traced: when the paths turn out not to be excluded
        # after all, the ``git add`` that follows succeeds and this line is the
        # only record that the filter answered from a failure rather than from
        # the exclude rules. See the docstring for why the test is membership.
        logger.warning(
            "git_check_ignore_failed rc=%s stderr=%s",
            result.returncode,
            log_git_stderr(result.stderr or ""),
        )
        return set()
    return {entry for entry in result.stdout.split("\0") if entry}


def _stage_everything(root: str, path: Path) -> None:
    """Stage every tracked change in the repository, and the file at *path*.

    The staging of a move whose previous path is unknown, from a caller that
    predates #894.  It reads the working tree and sweeps unrelated tracked
    modifications into the commit, which is why a move that names its
    previous path never comes here.

    Raises:
        subprocess.CalledProcessError: If ``git add`` fails.
    """
    logger.debug("git_stage_rename_unscoped path=%s", path)
    for args in (["-u"], ["--", literal_pathspec(str(path))]):
        subprocess.run(
            ["git", "-C", root, "add", *args],
            capture_output=True,
            text=True,
            check=True,
        )


def _index_matches_head(root: str) -> bool:
    """Return whether nothing at all is staged in the live index.

    Asked only for a move whose previous path is unknown, whose staging is
    repository-wide; every other change is compared entry by entry (#1249).
    """
    result = subprocess.run(
        ["git", "-C", root, "diff", "--cached", "--quiet"],
        capture_output=True,
    )
    return result.returncode == 0


def _commit(
    root: str,
    message: str,
    signers: tuple[Signatory, Signatory | None],
    index: Path | None = None,
) -> None:
    """Run ``git commit`` on an index, as committer and author *signers*.

    It stays ``git commit``, not ``commit-tree``, so the repository's commit
    hooks run and its signing configuration applies.  The index is committed
    whole: the private one holds ``HEAD`` plus the revision's own entries,
    which is what keeps an operator's staged work out (#1273); the live one
    is committed only for a move whose previous path is unknown.

    Args:
        root: Git repository root, as a string for ``git -C``.
        message: The commit subject.
        signers: The committer, which overrides git config, and the author,
            or ``None`` where that is the committer.
        index: The private index file to commit; ``None`` is the live index.

    Raises:
        subprocess.CalledProcessError: If ``git commit`` fails.
    """
    committer, author = signers
    author_args = (
        [] if author is None else ["--author", f"{author.name} <{author.email}>"]
    )
    subprocess.run(
        [
            "git",
            "-C",
            root,
            "-c",
            f"user.name={committer.name}",
            "-c",
            f"user.email={committer.email}",
            "commit",
            "-m",
            message,
            *author_args,
        ],
        capture_output=True,
        text=True,
        check=True,
        env=_index_env(index),
    )


class _Entry(NamedTuple):
    """One path of a receipt, and what the revision is to hold there.

    Attributes:
        wanted: ``"<mode> <object>"``, or empty for a path to remove.
        path: The path, relative to the repository root.
    """

    wanted: str
    path: str


def _index_env(index: Path | None) -> dict[str, str] | None:
    """Return the environment that points git at the private *index*."""
    if index is None:
        return None
    return {**os.environ, "GIT_INDEX_FILE": str(index)}


def _plumb(
    root: str,
    *args: str,
    data: bytes | BinaryIO | None = None,
    index: Path | None = None,
) -> str:
    """Run a git plumbing command in *root* and return what it printed.

    Args:
        root: Git repository root, as a string for ``git -C``.
        *args: The command and its arguments.
        data: Bytes for its standard input, or an open file to stream there.
        index: A private index file to run against; ``None`` is the live one.

    Raises:
        subprocess.CalledProcessError: If the command fails.
    """
    stdin: dict[str, Any] = {"input": data} if isinstance(data, bytes) else {}
    if data is not None and not stdin:
        stdin = {"stdin": data}
    done = subprocess.run(
        ["git", "-C", root, *args],
        capture_output=True,
        check=True,
        env=_index_env(index),
        **stdin,
    )
    return os.fsdecode(done.stdout)


def _relative(root: str, path: Path) -> str:
    """Return *path* relative to the repository at *root*, ``/``-separated.

    Raises:
        EngineRefusal: If *path* is not inside the repository, by its own
            spelling or once symbolic links in its directory are resolved.
    """
    with contextlib.suppress(ValueError):
        return path.relative_to(root).as_posix()
    real = Path(os.path.realpath(path.parent), path.name)
    try:
        return real.relative_to(os.path.realpath(root)).as_posix()
    except ValueError:
        raise EngineRefusal(f"{path} is outside the repository at {root}") from None


def _recorded(root: str, paths: Sequence[str]) -> dict[str, str]:
    """Return what ``HEAD`` holds at each of *paths*, as ``"<mode> <object>"``.

    A path ``HEAD`` has no file at is left out, and so is every path while
    nothing has been recorded yet, or when ``git ls-tree`` fails: recording
    is what reports a failure.
    """
    found: dict[str, str] = {}
    for start in range(0, len(paths), _PATHS_PER_COMMAND):
        chunk = map(literal_pathspec, paths[start : start + _PATHS_PER_COMMAND])
        listed = subprocess.run(
            ["git", "-C", root, "ls-tree", "-z", "HEAD", "--", *chunk],
            capture_output=True,
            check=False,
        )
        if listed.returncode != 0:
            return {}
        for record in os.fsdecode(listed.stdout).split("\0"):
            # ``<mode> SP <type> SP <object> TAB <path>``.
            meta, _, path = record.partition("\t")
            fields = meta.split()
            if len(fields) == 3 and fields[1] == "blob":
                found[path] = f"{fields[0]} {fields[2]}"
    return found


def _mode(root: str, path: Path, recorded: str | None) -> str:
    """Return the file mode to record for *path*.

    The mode ``HEAD`` records for the file is kept.  A file ``HEAD`` does not
    hold takes the executable bit of the file on disk, unless the repository
    says not to trust it (``core.fileMode``), and is an ordinary file when it
    is not on disk at all.
    """
    mode = recorded.split()[0] if recorded else ""
    if mode in _REGULAR_MODES:
        return mode
    try:
        executable = bool(path.stat().st_mode & stat.S_IXUSR)
    except OSError:
        return _FILE_MODE
    if not executable:
        return _FILE_MODE
    trusted = subprocess.run(
        ["git", "-C", root, "config", "--type=bool", "core.fileMode"],
        capture_output=True,
        text=True,
        check=False,
    )
    return _FILE_MODE if trusted.stdout.strip() == "false" else _EXECUTABLE_MODE


def _stored(root: str, change: PendingChange, rel: str, recorded: str | None) -> str:
    """Store what *change* put at its path and return ``"<mode> <object>"``.

    The object is made from ``change.content``, through the clean filters
    the repository sets for the path, as ``git add`` would apply them
    (docs/design/reference/git-recording-plumbing.md).  A change that carries
    no bytes is the one place recording still reads the working tree: the
    file is streamed from disk as it is now.  A symbolic link is recorded as
    its target, which no write through it changes.

    Args:
        root: Git repository root, as a string for ``git -C``.
        change: The change, whose path the object is for.
        rel: That path, relative to *root*.
        recorded: What ``HEAD`` holds whose mode the entry keeps, if anything.

    Raises:
        subprocess.CalledProcessError: If ``git hash-object`` fails.
        OSError: If the file has to be read and cannot be.
    """
    path = change.path
    if path.is_symlink():
        target = os.fsencode(path.readlink())
        return f"{_SYMLINK_MODE} {_plumb(root, *_HASH, '--stdin', data=target).strip()}"
    args = (*_HASH, f"--path={rel}", "--stdin")
    if change.content is not None:
        blob = _plumb(root, *args, data=change.content)
    else:
        with path.open("rb") as file:
            blob = _plumb(root, *args, data=file)
    return f"{_mode(root, path, recorded)} {blob.strip()}"


def _put_entries(root: str, change: PendingChange) -> list[_Entry]:
    """Return the entry for a file that now holds new content.

    A path an exclude rule covers and git does not track is nothing to
    record; ``git add`` would refuse it, and plumbing asks no exclude rule.
    """
    path = change.path
    rel = _relative(root, path)
    recorded = _recorded(root, [rel]).get(rel)
    if (
        recorded is None
        and str(path) in _ignored_paths(root, (path,))
        and not _is_tracked(root, path)
    ):
        logger.debug("git_record_ignored path=%s", path)
        return []
    return [_Entry(_stored(root, change, rel, recorded), rel)]


def _move_entries(root: str, change: PendingChange, old_path: Path) -> list[_Entry]:
    """Return the entries for a file moved from *old_path*, either side or none.

    The previous path is removed when ``HEAD`` holds it, an exclude rule
    covering it or not: its deletion is real.  A new path an exclude rule
    covers is left out, as ``git add`` would refuse it (#1238).  Both sides
    are asked about in one ``check-ignore`` call (#1250).

    A move that carries no bytes keeps the object ``HEAD`` holds at the
    previous path.  Where ``HEAD`` holds none, a file that was never
    recorded, there is no object to keep, so the file is read from the
    working tree at its new path.
    """
    path = change.path
    rel = _relative(root, path)
    previous = None
    # A file moved in from outside the repository was never recorded here.
    with contextlib.suppress(EngineRefusal):
        old_rel = _relative(root, old_path)
        previous = _recorded(root, [old_rel]).get(old_rel)
    ignored = _ignored_paths(root, (old_path, path))
    entries: list[_Entry] = []
    if previous is None:
        logger.debug("git_stage_rename_old_untracked old_path=%s", old_path)
    else:
        entries.append(_Entry("", old_rel))
    if str(path) in ignored:
        logger.debug("git_stage_rename_new_ignored path=%s", path)
    elif change.content is None and previous is not None:
        entries.append(_Entry(previous, rel))
    else:
        entries.append(_Entry(_stored(root, change, rel, previous), rel))
    return entries


def _entries(root: str, change: PendingChange) -> list[_Entry]:
    """Return what the next revision is to hold for *change*; empty is nothing."""
    if change.kind == "move" and change.previous_path is not None:
        return _move_entries(root, change, change.previous_path)
    if change.kind == "put":
        return _put_entries(root, change)
    # A removed file needs no bytes; one ``HEAD`` does not hold is no change.
    rel = _relative(root, change.path)
    return [_Entry("", rel)] if rel in _recorded(root, [rel]) else []


def _final_entries(accepted: Sequence[Accepted]) -> list[_Entry]:
    """Return one entry per path of *accepted*: the last the policy handed over."""
    final: dict[str, _Entry] = {}
    for receipt in accepted:
        for text in receipt.handle:
            entry = _Entry(*text.split("\t", 1))
            final[entry.path] = entry
    return list(final.values())


def _changed(root: str, entries: Sequence[_Entry]) -> bool:
    """Return whether any of *entries* differs from what ``HEAD`` holds."""
    recorded = _recorded(root, [entry.path for entry in entries])
    return any(entry.wanted != recorded.get(entry.path, "") for entry in entries)


def _index_info(root: str, entries: Sequence[_Entry]) -> bytes:
    """Return *entries* as ``git update-index -z --index-info`` reads them.

    A removal is a mode of 0 beside a null object name, which has to be as
    long as the repository's own; hashing nothing gives that length.
    """
    null = ""
    if not all(entry.wanted for entry in entries):
        null = "0 " + "0" * len(
            _plumb(root, "hash-object", "--stdin", data=b"").strip()
        )
    return b"".join(
        os.fsencode(f"{entry.wanted or null}\t{entry.path}") + b"\0"
        for entry in entries
    )


def _update_index(root: str, info: bytes, index: Path | None = None) -> None:
    """Set the entries *info* names in the live index, or in a private *index*.

    An entry set this way carries no file timestamps, and ``git commit``
    compares every such file with its object.  The private index is used
    once; the live one is copied for every later revision, so its entries
    are stamped here (``update-index --refresh``), or each revision would
    read every file the server ever recorded.  The refresh compares files
    with the objects the entries already name and changes none of them; it
    is best effort, and a file that is gone or has changed since stays
    unstamped.

    Raises:
        subprocess.CalledProcessError: If the entries cannot be set.
    """
    if not info:
        return
    _plumb(
        root,
        "update-index",
        "-z",
        "--replace",
        "--index-info",
        data=info,
        index=index,
    )
    if index is None:
        stamp = ("-q", "--unmerged", "--ignore-missing", "--refresh")
        _git_status(root, "update-index", *stamp)


def _recording_base(
    root: str, undone: str = "recorded"
) -> tuple[str | None, Path, Path]:
    """Refuse where another process has work unfinished, and name the base.

    Recording into a rebase, a pending merge or a detached ``HEAD`` would put
    the revision inside another process's operation: ``git commit`` on a
    private index concludes a pending merge, and a commit made mid-rebase is
    lost when the rebase is aborted (#2728).  The server's own pull runs no
    rebase and no merge that stops, so recording never meets one of its own.
    Integrating and advancing refuse in the same states: moving the checkout
    there would move another process's operation with it (#2744).

    Args:
        root: Git repository root, as a string for ``git -C``.
        undone: What the refusal says was not done.

    Returns:
        The revision the next one is built on (``None`` while there is
        none), the live index file, and a private index file that does not
        exist yet, under the git directory and named for this call alone.

    Raises:
        EngineRefusal: If a rebase or a merge is in progress, ``HEAD`` is
            detached, or the git directory cannot be inspected to tell.
        subprocess.CalledProcessError: If git cannot describe the repository.
    """
    names = (*_UNFINISHED, "index", f"record-index-{uuid.uuid4().hex}")
    listed = _plumb(
        root, "rev-parse", *(arg for name in names for arg in ("--git-path", name))
    )
    # ``--git-path`` answers relative to *root* unless the git directory is
    # elsewhere; joining covers both.
    *unfinished, live, private = (Path(root, line) for line in listed.splitlines())
    for marker, what in zip(unfinished, _UNFINISHED.values(), strict=True):
        try:
            present = path_exists(marker)
        except OSError as exc:
            # Cannot tell is never "no unfinished operation" (#1625).
            raise EngineRefusal(
                f"not {undone}: cannot tell whether {what} is in progress "
                f"in {root}: {exc}"
            ) from exc
        if present:
            raise EngineRefusal(f"not {undone}: {what} is in progress in {root}")
    if _git_status(root, "symbolic-ref", "-q", "HEAD").returncode != 0:
        raise EngineRefusal(f"not {undone}: HEAD is detached in {root}")
    head = _git_status(root, "rev-parse", "-q", "--verify", "HEAD^{commit}")
    return (head.stdout.strip() or None, live, private)


def _git_status(root: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a git query in *root* whose exit status is the answer."""
    return subprocess.run(
        ["git", "-C", root, *args], capture_output=True, text=True, check=False
    )


def _record_entries(
    root: str,
    entries: Sequence[_Entry],
    message: str,
    signers: tuple[Signatory, Signatory | None],
) -> None:
    """Record *entries* as one commit that reads the working tree for nothing.

    The tree is built in a private index: ``HEAD``, with only *entries*
    changed.  The live index is touched afterwards, for exactly those paths,
    so they read as clean and whatever else is staged stays staged.  The
    private index starts as a copy of the live one because ``read-tree
    --reset`` then keeps the file timestamps of every unchanged entry;
    without them ``git commit`` compares every tracked file with its blob
    (docs/design/reference/git-recording-plumbing.md).

    A commit by another process that lands between reading ``HEAD`` and
    ``git commit`` starting becomes this commit's parent, with a tree built
    without it.  That takes a checkout shared with another process using
    git, which carries no guarantee (#2728): it is detected and logged, not
    prevented or repaired.

    Raises:
        EngineRefusal: See :func:`_recording_base`.
        subprocess.CalledProcessError: If a git command fails; nothing is
            committed, and the live index is as it was.
        OSError: If the live index cannot be copied.
    """
    base, live, private = _recording_base(root)
    info = _index_info(root, entries)
    try:
        if base is not None:
            with contextlib.suppress(FileNotFoundError):
                shutil.copyfile(live, private)
            _plumb(root, "read-tree", "--reset", base, index=private)
        _update_index(root, info, private)
        _commit(root, message, signers, private)
    finally:
        for leftover in (private, private.with_name(f"{private.name}.lock")):
            leftover.unlink(missing_ok=True)
    revision = _checked_against_base(root, base)
    try:
        _update_index(root, info)
    except subprocess.CalledProcessError as exc:
        # The revision exists; only the live index is behind it, so the
        # recorded paths read as staged reversals until it is refreshed.
        logger.error(
            "git_record_index_stale revision=%s error=%s",
            revision,
            log_git_stderr(os.fsdecode(exc.stderr or b"")),
        )


def _checked_against_base(root: str, base: str | None) -> str:
    """Return the revision just recorded, after checking what it was built on.

    The revision exists by the time this runs, so nothing here may fail the
    recording: a parent other than *base* is logged, and so is a check that
    cannot be made.

    Args:
        root: Git repository root, as a string for ``git -C``.
        base: The revision the recorded state was built from, or ``None``
            when there was none.

    Returns:
        The new revision, or ``"unknown"`` when it could not be read.
    """
    try:
        described = _plumb(root, "log", "-1", "--format=%H %P")
    except subprocess.CalledProcessError as exc:
        logger.error(
            "git_record_unverified base=%s error=%s",
            base,
            log_git_stderr(os.fsdecode(exc.stderr or b"")),
        )
        return "unknown"
    revision, _, parents = described.strip().partition(" ")
    parent = parents.split(" ")[0] or None
    if parent != base:
        logger.error(
            "git_record_base_moved base=%s parent=%s revision=%s",
            base,
            parent,
            revision,
        )
    return revision


def _conflict_kind(types: Sequence[str]) -> Literal["contents", "removed", "other"]:
    """Return the one kind *types* agree on, or ``"other"``.

    A path with file lines and no ``CONFLICT`` record is ``"other"`` too: it
    is not integrated, and nothing says how.
    """
    kinds = {_CONFLICT_KINDS.get(kind) for kind in types}
    return (kinds.pop() if len(kinds) == 1 else None) or "other"


def _conflicts(listing: str) -> tuple[Conflict, ...]:
    """Return the conflicts ``merge-tree -z`` listed after the tree id.

    *listing* is the file lines (``<mode> <object> <stage>\t<path>``), an
    empty field, then the messages, each ``<n>``, *n* paths, a type and a
    text.  The kind comes from the type strings, because the file lines of
    different kinds can be the same.  A path a ``CONFLICT`` message names is
    a conflict whether or not it has file lines.

    Raises:
        ValueError: If *listing* is not laid out that way.
    """
    fields = listing.split("\0")
    sides: dict[str, dict[str, Stored]] = {}
    said: dict[str, list[tuple[str, str]]] = {}
    at = 0
    while at < len(fields) and fields[at]:
        meta, _, path = fields[at].partition("\t")
        mode, object_id, stage = meta.split(" ")
        sides.setdefault(path, {})[stage] = Stored(object_id, mode)
        at += 1
    at += 1
    while at < len(fields) and fields[at]:
        named = fields[at + 1 : at + 1 + int(fields[at])]
        kind, text = fields[at + 1 + len(named) : at + 3 + len(named)]
        at += len(named) + 3
        for path in named if kind.startswith(_CONFLICT) else ():
            sides.setdefault(path, {})
            said.setdefault(path, []).append((kind, text.strip()))
    return tuple(
        Conflict(
            path,
            _conflict_kind([kind for kind, _ in said.get(path, ())]),
            stages.get("1"),
            stages.get("2"),
            stages.get("3"),
            " ".join(text for _, text in said.get(path, ())),
        )
        for path, stages in sides.items()
    )


def _standing(root: str, standing: Standing) -> str:
    """Return ``"<mode> <object>"`` for *standing*, or empty for nothing.

    Bytes are stored as an ordinary file, through the clean filters the
    repository sets for the path.

    Raises:
        subprocess.CalledProcessError: If ``git hash-object`` fails.
    """
    if standing.stored is not None:
        return f"{standing.stored.mode} {standing.stored.object_id}"
    if standing.content is None:
        return ""
    args = (*_HASH, f"--path={standing.path}", "--stdin")
    return f"{_FILE_MODE} {_plumb(root, *args, data=standing.content).strip()}"


def _resolved_tree(
    root: str, integration: Integration, resolved: Sequence[Standing]
) -> str:
    """Return the tree *integration* names, with *resolved* standing in it.

    The merged tree is read into a private index, where the resolved paths
    are set, and written back out; the live index and the working tree are
    not read.

    Raises:
        EngineRefusal: See :func:`_recording_base`; or if a conflict has
            nothing in *resolved*, since the merged tree holds conflict
            markers there.
        subprocess.CalledProcessError: If a git command fails.
    """
    _, _, private = _recording_base(root, "integrated")
    decided = {standing.path for standing in resolved}
    for conflict in integration.conflicts:
        if conflict.path not in decided:
            raise EngineRefusal(f"not integrated: {conflict.path} is in conflict")
    tree = integration.handle[0]
    if not resolved:
        return tree
    entries = [
        _Entry(_standing(root, standing), standing.path) for standing in resolved
    ]
    try:
        _plumb(root, "read-tree", tree, index=private)
        _update_index(root, _index_info(root, entries), private)
        return _plumb(root, "write-tree", index=private).strip()
    finally:
        for leftover in (private, private.with_name(f"{private.name}.lock")):
            leftover.unlink(missing_ok=True)


def _failed(exc: subprocess.CalledProcessError) -> EngineCommandError:
    """Return *exc* as the engine's own failure, its stderr as text."""
    stderr = exc.stderr
    if isinstance(stderr, bytes):
        stderr = os.fsdecode(stderr)
    return EngineCommandError(exc.cmd, exc.returncode, stderr)


def _has_uncommitted_changes(status: bytes, git_root: Path) -> bool:
    """Answer whether ``git status --porcelain=v1 -z`` output reports work.

    An untracked directory that is itself a plain nested repository is not
    uncommitted work: the server refuses writes into one (#1949), so the
    superproject keeps listing it however its owner commits.

    Args:
        status: The raw NUL-separated status records.
        git_root: The working-tree root the paths are relative to.

    Returns:
        ``True`` when any record names a change outside nested repositories.
    """
    if not status:
        return False
    records = iter(status.split(b"\0"))
    for record in records:
        if len(record) < 4:
            continue
        code, path = record[:2], os.fsdecode(record[3:])
        if code[:1] in (b"R", b"C"):
            # The rename or copy source follows as its own record.
            next(records, None)
        untracked_dir = code == b"??" and path.endswith("/")
        if not (untracked_dir and os.path.lexists(git_root / path / ".git")):
            return True
    return False


class GitCliEngine:
    """Reads, records and exchanges one git repository's history through the git CLI.

    An instance is bound to a repository root and to the environment its
    commands run in, and holds no other state.

    Args:
        root: The repository's top-level directory.
        env: Environment for the git subprocesses, typically from
            :func:`~markdown_vault_mcp.git._run.git_env`; ``None`` inherits
            the server's.  The recording operations do not use it: they run
            in the server's environment.  The exchange operations do, so the
            credentials :meth:`receive` and :meth:`publish` need reach them
            through it; the check and the private index that integrating
            shares with recording run in the server's environment as well.
    """

    def __init__(self, root: Path, env: dict[str, str] | None = None) -> None:
        self._root = root
        self._env = env

    @property
    def root(self) -> Path:
        """The repository's top-level directory."""
        return self._root

    def keeps_history(self) -> bool:
        """Return ``True``: a git repository keeps a history."""
        return True

    @staticmethod
    def runtime_version() -> str:
        """Return what ``git --version`` prints, vendor suffix included.

        It needs no repository.

        Raises:
            EngineError: If git fails or does not answer in time.
            OSError: If git cannot be run at all.
        """
        try:
            result = subprocess.run(
                ["git", "--version"],
                capture_output=True,
                text=True,
                check=True,
                timeout=_VERSION_TIMEOUT_S,
            )
        except subprocess.SubprocessError as exc:
            raise EngineError(str(exc)) from exc
        return result.stdout.strip()

    @staticmethod
    def clone(source: str, path: Path, env: dict[str, str] | None = None) -> None:
        """Run ``git clone <source> <path>``, which creates the repository.

        Args:
            source: The address to clone from.
            path: The directory to clone into: absent, or empty.
            env: Environment for the command, typically from
                :func:`~markdown_vault_mcp.git._run.git_env`.

        Raises:
            EngineCommandError: If the clone fails, with git's stderr.
            FileNotFoundError: If git is not installed.
        """
        try:
            subprocess.run(
                ["git", "clone", source, str(path)],
                capture_output=True,
                text=True,
                check=True,
                env=env,
            )
        except subprocess.CalledProcessError as exc:
            raise _failed(exc) from exc

    def origin_address(self) -> str | None:
        """Return what ``git remote get-url origin`` prints, or ``None``.

        ``None`` when git exits non-zero, as it does with no ``origin``.

        Raises:
            FileNotFoundError: If git is not installed.
        """
        result = subprocess.run(
            ["git", "-C", str(self._root), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return None
        return result.stdout.strip()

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

    def accept(self, change: PendingChange) -> Accepted | None:
        """Take on *change* as the entries the next revision is to hold.

        The bytes a change carries are stored as an object, through the
        repository's clean filters for the path; nothing is staged, and the
        working tree is read only for a change that carries no bytes.  A
        removal and a tracked move need none.  A put to a path an exclude
        rule covers and git does not track is nothing to record, and a move
        leaves out a side ``HEAD`` does not hold or an exclude rule covers.

        A move whose previous path is unknown is the exception: it stages
        every tracked change in the repository with ``git add``, and the
        receipt says so.

        Returns:
            The entries as a receipt, or ``None`` when there is nothing to
            record for the change.

        Raises:
            EngineCommandError: If a git command fails.
            EngineRefusal: If the path is outside the repository, or a file
                that has to be read cannot be.
        """
        root = str(self._root)
        try:
            if change.kind == "move" and change.previous_path is None:
                _stage_everything(root, change.path)
                return Accepted((), everything=True)
            entries = _entries(root, change)
        except subprocess.CalledProcessError as exc:
            raise _failed(exc) from exc
        except OSError as exc:
            raise EngineRefusal(f"cannot read {change.path}: {exc}") from exc
        if not entries:
            return None
        return Accepted(tuple("\t".join(entry) for entry in entries))

    def differs(self, accepted: Sequence[Accepted]) -> bool:
        """Return whether *accepted* differs from what ``HEAD`` holds.

        Where a path was accepted more than once, its last entry counts.  A
        receipt for everything also asks whether anything at all is staged.
        """
        root = str(self._root)
        if _changed(root, _final_entries(accepted)):
            return True
        widened = any(receipt.everything for receipt in accepted)
        return widened and not _index_matches_head(root)

    def record(
        self,
        accepted: Sequence[Accepted],
        message: str,
        committer: Signatory,
        author: Signatory | None = None,
    ) -> None:
        """Commit *accepted* from a private index; see :func:`_record_entries`.

        A receipt for everything keeps the earlier mechanism instead: the
        other receipts' entries join the live index, which is committed
        whole, with none of the refusals below.

        Raises:
            EngineRefusal: If a rebase or a merge is in progress or ``HEAD``
                is detached; nothing is committed.
            EngineCommandError: If a git command fails.
        """
        root = str(self._root)
        entries = _final_entries(accepted)
        signers = (committer, author)
        try:
            if any(receipt.everything for receipt in accepted):
                _update_index(root, _index_info(root, entries))
                _commit(root, message, signers)
            else:
                _record_entries(root, entries, message, signers)
        except subprocess.CalledProcessError as exc:
            raise _failed(exc) from exc
        except OSError as exc:
            raise EngineRefusal(f"not recorded: {exc}") from exc

    def has_unrecorded_changes(self, timeout: float) -> bool:
        """Read ``git status`` for work outside nested repositories.

        ``--no-optional-locks`` keeps the check from refreshing the index
        under another process.  Submodules are ignored: the server never
        writes into one, and a pull does not update one, so a lagging or
        dirty submodule is not leftover work of this server (#1564).

        Raises:
            subprocess.SubprocessError: If git fails or runs past *timeout*.
                It is let out as it is, not as an :class:`EngineError`: the
                policy's log line names the failure's type, and names the
                one it always did.
            OSError: If git cannot be run at all.
        """
        result = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "-C",
                str(self._root),
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=normal",
                "--ignore-submodules=all",
            ],
            capture_output=True,
            check=True,
            timeout=timeout,
        )
        return _has_uncommitted_changes(result.stdout, self._root)

    def _checked(self, *args: str) -> str:
        """Run ``git`` in the repository and return its output.

        Raises:
            EngineCommandError: If git exits non-zero.
        """
        try:
            return run_git(self._root, *args, env=self._env)
        except subprocess.CalledProcessError as exc:
            raise _failed(exc) from None

    def current_revision(self) -> str | None:
        """Return the commit id ``rev-parse HEAD`` prints, or ``None``.

        ``rev-parse HEAD`` exits 128 while HEAD is unborn, and for every
        other HEAD it cannot read; :meth:`has_history` is asked only then,
        and only its plain "no commit yet" makes the answer ``None``.

        Raises:
            EngineCommandError: If ``git rev-parse`` fails on a HEAD that is
                not merely unborn.
        """
        try:
            return self._checked("rev-parse", "HEAD").strip()
        except EngineCommandError:
            try:
                unborn = not self.has_history()
            except EngineError:
                unborn = False
            if not unborn:
                raise
            return None

    def line_name(self) -> str:
        """Return what ``rev-parse --abbrev-ref HEAD`` prints.

        The checked-out branch, or ``HEAD`` while it is detached.

        Raises:
            EngineCommandError: If ``git rev-parse`` fails, as it does while
                HEAD is unborn.
        """
        return self._checked("rev-parse", "--abbrev-ref", "HEAD").strip()

    def receive(self) -> None:
        """Run ``git fetch origin``.

        Raises:
            EngineCommandError: If the fetch fails.
        """
        self._checked("fetch", "origin")

    def counterpart(self) -> str | None:
        """Return the remote-tracking ref to exchange with, or ``None``.

        ``origin/<current branch>``, then ``origin/HEAD``: see
        :func:`~markdown_vault_mcp.git._run.resolve_tracking_ref`.  Where
        neither exists, the answer is ``origin/<current branch>`` all the
        same in the one state ``git clone`` of an empty repository leaves
        (#2771): the branch's upstream is ``origin``, which is what lets
        ``git push origin`` create it there, and nothing has been received
        from ``origin`` under any name.  That is the ref the first push or
        the next fetch creates
        (docs/design/reference/git-push-and-remotes.md).  Only a lookup that
        found neither ref runs a command beyond the two lookups.
        """
        found = resolve_tracking_ref(self._root, self._env)
        if found is not None or self.origin_address() is None:
            return found
        branch = self._git("symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()
        upstream = self._git("config", "--get", f"branch.{branch}.remote")
        if not branch or upstream.stdout.strip() != "origin":
            return None
        received = self._git("for-each-ref", "--count=1", "refs/remotes/origin/")
        if received.returncode or received.stdout.strip():
            return None
        return f"origin/{branch}"

    def received_revision(self, counterpart: str) -> str | None:
        """Return the commit id of the ref *counterpart*, or ``None``.

        ``None`` is a ref that does not exist, which is what the counterpart
        of a remote with no branch yet is.
        """
        try:
            return self._checked("rev-parse", counterpart).strip()
        except EngineCommandError:
            return None

    def descends(self, revision: str, ancestor: str) -> bool:
        """Return whether *ancestor* is reachable from *revision*.

        ``merge-base --is-ancestor`` answers by exit status: 0 yes, 1 no.

        Raises:
            EngineCommandError: On any other exit status.
        """
        args = ("merge-base", "--is-ancestor", ancestor, revision)
        proc = run_git_capturing(self._root, *args, env=self._env)
        if proc.returncode not in (0, 1):
            raise EngineCommandError(proc.args, proc.returncode, proc.stderr)
        return proc.returncode == 0

    def revisions_beyond(self, revision: str, base: str | None) -> int:
        """Return what ``rev-list --count <base>..<revision>`` prints.

        With no *base*, what ``rev-list --count <revision>`` prints.

        Raises:
            EngineCommandError: If ``git rev-list`` fails.
            EngineError: If it printed no number; the text is what it printed.
        """
        span = revision if base is None else f"{base}..{revision}"
        raw = self._checked("rev-list", "--count", span).strip()
        try:
            return int(raw)
        except ValueError:
            raise EngineError(raw) from None

    def integrate(self, revision: str, other: str) -> Integration:
        """Run ``git merge-tree --write-tree -z <revision> <other>``.

        It exits 0 for a clean merge and 1 for one with conflicts, printing
        the merged tree's id either way; exit 1 with no tree is a revision
        it could not resolve.  Two revisions with no common ancestor exit
        128 with no tree; ``git merge-base`` then tells them from any other
        failure by exiting 1 and printing nothing.

        Raises:
            UnrelatedHistory: If the two revisions share no history.
            EngineRefusal: If a rebase or a merge is in progress or ``HEAD``
                is detached, or git is older than 2.38.
            EngineCommandError: If a git command fails.
            EngineError: If git's listing of the conflicts cannot be read.
        """
        root = str(self._root)
        try:
            _recording_base(root, "integrated")
        except subprocess.CalledProcessError as exc:
            raise _failed(exc) from exc
        done = subprocess.run(
            ["git", "-C", root, "merge-tree", "--write-tree", "-z", revision, other],
            capture_output=True,
            check=False,
            env=self._env,
        )
        stderr = os.fsdecode(done.stderr)
        if done.returncode == _USAGE_EXIT:
            raise EngineRefusal(f"{_INTEGRATION_NEEDS}: {stderr.strip()}")
        tree, _, listing = os.fsdecode(done.stdout).partition("\0")
        if done.returncode not in (0, 1) or not tree:
            base = run_git_capturing(
                self._root, "merge-base", revision, other, env=self._env
            )
            if base.returncode == 1 and not base.stdout.strip():
                raise UnrelatedHistory(stderr.strip())
            raise EngineCommandError(done.args, done.returncode, stderr)
        try:
            return Integration((tree, revision, other), _conflicts(listing))
        except ValueError:
            raise EngineError(f"unreadable merge listing: {listing!r}") from None

    def record_integration(
        self,
        integration: Integration,
        message: str,
        committer: Signatory,
        author: Signatory | None = None,
        resolved: Sequence[Standing] = (),
    ) -> str:
        """Run ``git commit-tree`` on the merged tree, with two parents.

        ``commit-tree`` runs no hook and moves no ref.  The identity goes in
        the environment, where it outranks every other source, and the
        commit is signed when ``commit.gpgsign`` is set, which
        ``commit-tree`` does not read for itself.

        Raises:
            EngineRefusal: If a rebase or a merge is in progress or ``HEAD``
                is detached, or a conflict has nothing in *resolved*;
                nothing is committed.
            EngineCommandError: If a git command fails.
        """
        root = str(self._root)
        _, here, there = integration.handle
        author = author or committer
        env = {
            **(os.environ if self._env is None else self._env),
            "GIT_AUTHOR_NAME": author.name,
            "GIT_AUTHOR_EMAIL": author.email,
            "GIT_COMMITTER_NAME": committer.name,
            "GIT_COMMITTER_EMAIL": committer.email,
        }
        signs = self._git("config", "--bool", "commit.gpgsign").stdout.strip()
        args = ["-p", here, "-p", there, "-m", message]
        if signs == "true":
            args.append("-S")
        try:
            tree = _resolved_tree(root, integration, resolved)
            done = subprocess.run(
                ["git", "-C", root, "commit-tree", tree, *args],
                capture_output=True,
                text=True,
                check=True,
                env=env,
            )
        except subprocess.CalledProcessError as exc:
            raise _failed(exc) from exc
        return done.stdout.strip()

    def advance(self, revision: str) -> None:
        """Run ``git merge --ff-only <revision>``.

        On an unborn HEAD that checks *revision* out and points the branch at
        it, under the same protection of the files in its way
        (docs/design/reference/git-merge-plumbing.md).

        Raises:
            EngineRefusal: If a rebase or a merge is in progress or ``HEAD``
                is detached; nothing moves.
            EngineCommandError: If git does not fast-forward, which includes
                a working tree the merge would overwrite.
        """
        try:
            _recording_base(str(self._root), "advanced")
        except subprocess.CalledProcessError as exc:
            raise _failed(exc) from exc
        self._checked("merge", "--ff-only", revision)

    def receive_content(self) -> str:
        """Run ``git lfs pull`` and return what it printed.

        Raises:
            EngineCommandError: If the command fails.
        """
        return self._checked("lfs", "pull")

    def has_unpublished(self, counterpart: str) -> bool:
        """Return whether ``git log <counterpart>..HEAD`` lists any commit.

        A *counterpart* that does not exist yet lacks every commit HEAD has.

        Raises:
            EngineCommandError: If ``git log`` fails for another reason.
        """
        result = self._git("log", "--oneline", f"{counterpart}..HEAD")
        if result.returncode != 0:
            if self.received_revision(counterpart) is None:
                return self.current_revision() is not None
            raise EngineCommandError(result.args, result.returncode, result.stderr)
        return bool(result.stdout.strip())

    def publish(self) -> None:
        """Run ``git push origin``, which never forces.

        Raises:
            EngineCommandError: If the push fails, with git's stderr.
        """
        self._checked("push", "origin")

    def nested_histories(self) -> list[str]:
        """Return the gitlinks ``git ls-files --stage -z`` lists.

        A gitlink (mode ``160000``) is a registered submodule, initialised
        or not.  Names are decoded with ``surrogateescape``, so one that is
        not UTF-8 still names its path.

        Raises:
            EngineCommandError: If ``git ls-files`` fails.
            FileNotFoundError: If git is not installed.
        """
        try:
            result = subprocess.run(
                ["git", "-C", str(self._root), "ls-files", "--stage", "-z"],
                capture_output=True,
                check=True,
            )
        except subprocess.CalledProcessError as exc:
            raise _failed(exc) from exc
        names = []
        for entry in result.stdout.split(b"\0"):
            meta, _, name = entry.partition(b"\t")
            if meta.startswith(_GITLINK_MODE):
                names.append(name.decode("utf-8", "surrogateescape"))
        return names

    def nesting_record(self) -> Path:
        """Return the repository's index file.

        Asked of git (``rev-parse --absolute-git-dir``), because ``.git`` is
        a file pointing elsewhere in a linked worktree and in a vault that
        is itself a submodule.

        Raises:
            EngineCommandError: If ``git rev-parse`` fails.
            FileNotFoundError: If git is not installed.
        """
        try:
            result = subprocess.run(
                ["git", "-C", str(self._root), "rev-parse", "--absolute-git-dir"],
                capture_output=True,
                text=True,
                check=True,
            )
        except subprocess.CalledProcessError as exc:
            raise _failed(exc) from exc
        return Path(result.stdout.strip()) / "index"

    def is_history_root(self, directory: Path) -> bool:
        """Resolve *directory*'s ``.git`` as git does, by its structure.

        A ``.git`` directory or gitfile is confirmed with ``rev-parse
        --resolve-git-dir``.  A regular gitfile up to git's 1 MiB limit is
        first read strictly as bytes, with bounded allocation if it grows;
        a larger one is inert even when unreadable.

        Raises:
            OSError: If the inspection is refused or git cannot be run.
        """
        if not is_directory(directory):
            return False
        marker = directory / ".git"
        if not is_directory(marker):
            if not is_regular_file(marker):
                return False
            if file_bytes(marker) > _MAX_GITFILE_BYTES:
                return False
            with marker.open("rb") as stream:
                if len(stream.read(_MAX_GITFILE_BYTES + 1)) > _MAX_GITFILE_BYTES:
                    return False
        return (
            subprocess.run(
                ["git", "rev-parse", "--resolve-git-dir", str(marker)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            ).returncode
            == 0
        )
