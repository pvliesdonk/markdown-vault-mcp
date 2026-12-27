#!/usr/bin/env python3
"""Require a recorded self-review of every commit a push sends.

The ``self-reviewing`` skill ends by recording its findings report for
``HEAD``, the commit it reviewed (``--record``, report on stdin).  The
pre-push check (``--hook``) then refuses a push when the tip commit of a
branch it sends has no record.  A record holds the report, so the check
cannot be satisfied by an empty file, and it is keyed by commit, so any
commit after the review needs a new one.  Records live in the git common
directory, outside the work tree and shared by every worktree of the clone.

git gives a pre-push hook one line per ref on stdin.  pre-commit reads those
lines itself, tells the hooks of ``.pre-commit-config.yaml`` about the first
ref only and gives them an empty stdin; the one hook it hands every line to
is ``pre-push.legacy`` in the hooks directory, which it runs before its own
(``docs/design/reference/pre-commit-pre-push.md``).  So ``--hook`` runs in
two places:

- as that legacy hook, with the refs on stdin: it checks every branch the
  push sends;
- as the ``self-review`` hook of ``.pre-commit-config.yaml``, with nothing on
  stdin: it makes sure the legacy hook is installed.  When it is not, it
  installs it and refuses the push once, because that push was checked by
  nobody.

A deleted branch, and a ref that is not a branch (a tag, a note), pass: a
release tag points at a commit already reviewed on its way to the branch.
So does a branch whose tip the remote already holds on another branch, such
as an integration branch cut at the tip of ``main``: that push sends the
remote no commit.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import TextIO

REPORT_HEADING = "## Self-review"
HOOK_ID = "self-review"
SKIP_HINT = f"SKIP={HOOK_ID} git push"
# The section of the self-reviewing skill that says when a push may skip.
SKIP_SECTION = "Pushing without a record"
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_ZERO = re.compile(r"0{40}|0{64}")
_FIELDS = 4

# The command of the legacy hook; a file that holds it is this script's own.
_LEGACY_COMMAND = "python3 scripts/check_self_review.py --hook"
# The hooks directory serves every worktree of the clone, and one of them may
# have a commit checked out whose script reads no refs from stdin, or has no
# script.  The legacy hook runs the script only where it holds this line.
_READS_REFS = "self-review-reads-refs-from-stdin"
LEGACY_HOOK = f"""\
#!/bin/sh
# Written by scripts/check_self_review.py.  pre-commit runs this file before
# its own pre-push hooks and gives it the refs of the push on stdin.
grep -qs {_READS_REFS} scripts/check_self_review.py || exit 0
exec {_LEGACY_COMMAND} "$@"
"""


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _common_dir() -> Path:
    path = Path(_git("rev-parse", "--git-common-dir"))
    return path if path.is_absolute() else Path.cwd() / path


def record_dir() -> Path:
    """The directory that holds the recorded reviews of this clone."""
    return _common_dir() / "self-review"


def record_path(sha: str) -> Path:
    """Where the review of commit ``sha`` is recorded.

    Raises:
        ValueError: ``sha`` is not a full object name.
    """
    if not _SHA.fullmatch(sha):
        message = f"not a commit object name: {sha!r}"
        raise ValueError(message)
    return record_dir() / f"{sha}.md"


def legacy_hook_path() -> Path:
    """The hook pre-commit runs before its own pre-push hooks.

    pre-commit installs into the ``hooks`` directory of the git common
    directory, and looks for the legacy hook beside its own.
    """
    return _common_dir() / "hooks" / "pre-push.legacy"


def pushed_commits(pre_push_input: str) -> list[tuple[str, str]]:
    """The ``(remote ref, commit)`` pairs a push sends that need a review.

    ``pre_push_input`` is what git writes to a pre-push hook's stdin: one
    line per ref, ``<local ref> <local sha> <remote ref> <remote sha>``.
    A deleted ref (local sha all zeros) and a ref that is not a branch need
    none.

    Raises:
        ValueError: a line is not in that form.
    """
    commits: list[tuple[str, str]] = []
    for line in pre_push_input.splitlines():
        # The local ref is what the user typed and may hold a space.
        fields = line.rsplit(maxsplit=3)
        if len(fields) != _FIELDS or not all(_SHA.fullmatch(f) for f in fields[1::2]):
            message = f"not a pre-push line: {line!r}"
            raise ValueError(message)
        _, local_sha, remote_ref, _ = fields
        if _ZERO.fullmatch(local_sha) or not remote_ref.startswith("refs/heads/"):
            continue
        commits.append((remote_ref, local_sha))
    return commits


def held_by_remote(sha: str, remote: str | None) -> bool:
    """Whether a branch of ``remote``, as this clone last saw it, holds ``sha``.

    ``remote`` is the first argument git gives a pre-push hook: the remote's
    name, or its URL when the push names none, and then no branch is known.
    """
    # The name given to git is one of git's own list, never the argument.
    known = [name for name in _git("remote").splitlines() if name == remote]
    if not known:
        return False
    new = _git("rev-list", "--max-count=1", sha, "--not", f"--remotes={known[0]}")
    return not new


def skipped(environ: dict[str, str]) -> bool:
    """Whether ``SKIP`` names this hook, read as pre-commit reads it."""
    names = {name.strip() for name in environ.get("SKIP", "").split(",")}
    return HOOK_ID in names


def record(report: str) -> int:
    """Record ``report`` as the review of ``HEAD``."""
    if REPORT_HEADING not in report:
        print(
            f"self-review: the report on stdin has no '{REPORT_HEADING}' "
            "heading; pipe in the findings block the self-reviewing skill "
            "produces.",
            file=sys.stderr,
        )
        return 1
    sha = _git("rev-parse", "--verify", "--end-of-options", "HEAD^{commit}")
    path = record_path(sha)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        handle.write(report)
    print(f"self-review: recorded the review of {sha[:12]}")
    return 0


def check_refs(pre_push_input: str, remote: str | None = None) -> int:
    """Refuse a push when the tip of a branch it sends has no recorded review.

    A tip that ``remote`` already holds needs none.
    """
    try:
        commits = pushed_commits(pre_push_input)
    except ValueError as error:
        print(f"self-review: {error}", file=sys.stderr)
        return 1
    missing = [
        (ref, sha)
        for ref, sha in commits
        if not record_path(sha).is_file() and not held_by_remote(sha, remote)
    ]
    for ref, sha in missing:
        print(
            f"self-review: no recorded self-review of {sha[:12]}, the commit "
            f"this push sends to {ref}.",
            file=sys.stderr,
        )
    if not missing:
        return 0
    print(
        "Run the self-reviewing skill on the branch's cumulative diff. Once "
        "every finding is fixed or justified and committed, it records the "
        "review of that commit, and the push passes.\n"
        "Only a person pushing without an agent skips this check (the "
        f'self-reviewing skill, "{SKIP_SECTION}"): {SKIP_HINT}',
        file=sys.stderr,
    )
    return 1


def ensure_legacy_hook() -> int:
    """Pass when the legacy hook is installed; else install it and refuse.

    A legacy hook that is not this script's own is left alone, and the push
    is refused until it is moved away.
    """
    path = legacy_hook_path()
    if path.is_file():
        text = path.read_text(encoding="utf-8", errors="replace")
        if text == LEGACY_HOOK and os.access(path, os.X_OK):
            return 0
        if _LEGACY_COMMAND not in text:
            print(
                f"self-review: {path} holds another hook, so the branches of "
                "this push cannot all be checked. Move that hook away and "
                "push again.",
                file=sys.stderr,
            )
            return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(LEGACY_HOOK, encoding="utf-8")
    path.chmod(0o755)
    print(
        f"self-review: installed {path}, which checks every branch a push "
        "sends. Nothing checked this push: push again.",
        file=sys.stderr,
    )
    return 1


def hook(
    pre_push_input: str, environ: dict[str, str], remote: str | None = None
) -> int:
    """Run the pre-push check in whichever of its two places this is."""
    if not pre_push_input.strip():
        return ensure_legacy_hook()
    if skipped(environ):
        return 0
    return check_refs(pre_push_input, remote)


def main(argv: list[str] | None = None, stdin: TextIO = sys.stdin) -> int:
    """Run the script; ``stdin`` is a parameter so that a test can give it."""
    parser = argparse.ArgumentParser(
        description="Require a recorded self-review of every pushed commit."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--hook",
        action="store_true",
        help="pre-push check: the refs git gives the hook on stdin",
    )
    mode.add_argument(
        "--record",
        action="store_true",
        help="record the findings report on stdin for HEAD",
    )
    parser.add_argument(
        "git_args",
        nargs="*",
        metavar="REMOTE",
        help="with --hook: the remote's name and URL, as git gives a pre-push hook",
    )
    args = parser.parse_args(argv)
    if args.record:
        return record(stdin.read())
    remote = args.git_args[0] if args.git_args else None
    return hook("" if stdin.isatty() else stdin.read(), dict(os.environ), remote)


if __name__ == "__main__":
    sys.exit(main())
