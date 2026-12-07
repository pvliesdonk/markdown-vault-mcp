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

from markdown_vault_mcp.git._engine import Change, StoredEntry
from markdown_vault_mcp.git._run import literal_pathspec, run_git_capturing

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

# Rename-detection threshold for every query that resolves a note across a
# rename — the single-note walks and the two-rev resolution alike.  One
# constant, because the disagreement is the bug: at git's 50% default a rename
# that also rewrote half the note reports as an unrelated add plus delete, so a
# walk pinned at 30% would serve a revision a walk left at the default never
# lists (#1297).  30% comes from #338: catch rename-with-edits without pairing
# unrelated notes from a shared template.  Passing it explicitly also overrides
# the operator's ``diff.renames`` (verified for true/false/copies), so rename
# detection is on regardless of their config — the same reason the limit below
# is pinned.  Copy detection is a different matter: ``--follow`` turns it on by
# itself, so ``C`` records reach the walks and are handled there.
_RENAME_THRESHOLD = "--find-renames=30"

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
            ValueError: If ``git rev-parse`` fails for another reason.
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
        raise ValueError(f"git rev-parse failed for {ref!r}: {result.stderr.strip()}")

    def has_history(self) -> bool:
        """True once the repository has a commit; False while HEAD is unborn.

        ``rev-parse --verify --quiet HEAD`` exits 1 both for an unborn HEAD and
        for an unreadable branch ref, so an exit 1 counts as unborn only when
        ``symbolic-ref -q HEAD`` still names a branch.

        Raises:
            ValueError: If HEAD cannot be read for any other reason.
        """
        head = self._git("rev-parse", "--verify", "--quiet", "HEAD")
        if head.returncode == 0:
            return True
        if head.returncode == 1:
            branch = self._git("symbolic-ref", "-q", "HEAD")
            if branch.returncode == 0:
                return False
            head = branch
        raise ValueError(f"git could not read HEAD: {head.stderr.strip()}")

    def is_ancestor(self, revision: str) -> bool:
        """Return whether HEAD descends from the commit *revision*.

        *revision* must be a full commit id, so that ``merge-base``'s exit 1
        means "not an ancestor" and any other failure is the repository's.

        Raises:
            ValueError: If ``git merge-base`` fails.
        """
        result = self._git("merge-base", "--is-ancestor", revision, "HEAD")
        if result.returncode == 1:
            return False
        if result.returncode != 0:
            raise ValueError(
                f"git merge-base failed for {revision!r}: {result.stderr.strip()}"
            )
        return True

    def is_recorded(self, path: str) -> bool:
        """Return whether git tracks the file at *path*.

        Raises:
            ValueError: If ``git ls-files`` fails.
        """
        result = self._git("ls-files", "--", literal_pathspec(path))
        if result.returncode != 0:
            raise ValueError(f"git ls-files failed: {result.stderr.strip()}")
        return bool(result.stdout.strip())

    def changes_since(self, revision: str, path: str) -> Iterator[Change]:
        """Yield git's records for *path* over ``revision..HEAD``, newest first.

        See :func:`_first_parent_records_args` for why the walk is shaped the
        way it is.  The command runs before the first record is asked for, so
        a failure is raised by this call and not by the iteration.

        Raises:
            ValueError: If ``git log`` fails.
        """
        result = run_git_capturing(
            self._root,
            *_first_parent_records_args(path, f"{revision}..HEAD"),
            preserve_newlines=True,
            env=self._env,
        )
        if result.returncode != 0:
            raise ValueError(
                f"Could not read history for revision {revision!r}: "
                f"{(result.stderr or '').strip()}"
            )
        return _iter_name_status(result.stdout)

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
            ValueError: If ``git ls-tree`` fails or prints what cannot be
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
            raise ValueError(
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
            raise ValueError(f"Could not read {path!r} at revision {revision!r}.")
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
            ValueError: If ``git cat-file`` fails.
        """
        blob = subprocess.run(
            ["git", "-C", str(self._root), "cat-file", "blob", object_id],
            capture_output=True,
            check=False,
            env=self._env,
        )
        if blob.returncode != 0:
            raise ValueError(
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
