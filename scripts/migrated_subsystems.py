"""Read the list of subsystems whose tests are migrated to sizes (#2858).

The existing suite is migrated to small tests one subsystem at a time
(#2797). Once a subsystem is migrated, two rules apply to it
(``docs/design/design.md`` § Testing Strategy):

- every test in its test files declares a size, which
  ``tests/fixtures/migrated_subsystems.py`` checks at collection;
- the patch coverage of its source files counts small tests only, which CI's
  test job checks from a second, small-only coverage run.

``tests/migrated_subsystems.toml`` lists the migrated subsystems. Each entry
names the source files the subsystem owns and its test files; an entry for
tests of the repository itself, such as its scripts and workflows, leaves out
``source`` (#3118), and only the first rule applies to it. Both are patterns
matched with :func:`fnmatch.fnmatchcase` against repository-relative POSIX
paths, as ``scripts/test_selection.py`` matches them: ``*`` also matches
``/``.

Usage::

    git ls-files | python3 scripts/migrated_subsystems.py --source-files
    git ls-files | python3 scripts/migrated_subsystems.py --check

The repository's files arrive on standard input, one per line.
``--source-files`` prints the migrated subsystems' source files;
``--check`` prints each problem with the list and exits 1 when there is one.
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TextIO

#: The list, relative to the repository root.
REGISTRY = Path("tests/migrated_subsystems.toml")


@dataclass(frozen=True)
class Subsystem:
    """One migrated subsystem.

    Attributes:
        name: A short name, unique in the list.
        issue: The migration issue that added the subsystem.
        source: Patterns for the source files the subsystem owns; empty for
            tests of the repository itself.
        tests: Patterns for the subsystem's test files.
    """

    name: str
    issue: int
    source: tuple[str, ...]
    tests: tuple[str, ...]


def _patterns(entry: dict[str, object], key: str, name: str) -> tuple[str, ...]:
    """Return the non-empty list of patterns under *key* of one entry.

    Args:
        entry: One ``[[subsystem]]`` table.
        key: ``source`` or ``tests``.
        name: The entry's name, for the error message.

    Returns:
        The patterns.

    Raises:
        ValueError: When the value is not a non-empty list of strings.
    """
    value = entry.get(key)
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(p, str) and p for p in value)
    ):
        msg = f"subsystem {name!r}: {key} must be a non-empty list of path patterns"
        raise ValueError(msg)
    return tuple(value)


def _subsystem(entry: object) -> Subsystem:
    """Build one :class:`Subsystem` from its table.

    Args:
        entry: One element of the ``subsystem`` array.

    Returns:
        The subsystem.

    Raises:
        ValueError: When the table lacks a field or has one of the wrong type.
    """
    if not isinstance(entry, dict):
        msg = "each subsystem must be a [[subsystem]] table"
        raise ValueError(msg)
    name = entry.get("name")
    if not isinstance(name, str) or not name:
        msg = "each subsystem needs a name"
        raise ValueError(msg)
    issue = entry.get("issue")
    if not isinstance(issue, int) or isinstance(issue, bool):
        msg = f"subsystem {name!r}: issue must be the migration issue's number"
        raise ValueError(msg)
    unknown = set(entry) - {"name", "issue", "source", "tests"}
    if unknown:
        msg = f"subsystem {name!r}: unknown keys {sorted(unknown)}"
        raise ValueError(msg)
    return Subsystem(
        name=name,
        issue=issue,
        source=_patterns(entry, "source", name) if "source" in entry else (),
        tests=_patterns(entry, "tests", name),
    )


def parse(text: str) -> list[Subsystem]:
    """Parse the list of migrated subsystems.

    Args:
        text: The content of ``tests/migrated_subsystems.toml``.

    Returns:
        The subsystems, in the order the file lists them.

    Raises:
        ValueError: When the content is not valid TOML, an entry is malformed,
            or two entries share a name.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        msg = f"not valid TOML: {exc}"
        raise ValueError(msg) from exc
    unknown = set(data) - {"subsystem"}
    if unknown:
        msg = f"unknown top-level keys {sorted(unknown)}"
        raise ValueError(msg)
    entries = data.get("subsystem", [])
    if not isinstance(entries, list):
        msg = "subsystem must be an array of [[subsystem]] tables"
        raise ValueError(msg)
    subsystems = [_subsystem(entry) for entry in entries]
    names = [s.name for s in subsystems]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        msg = f"subsystem names appear more than once: {duplicates}"
        raise ValueError(msg)
    return subsystems


def matches(path: str, patterns: tuple[str, ...]) -> bool:
    """Return whether *path* matches one of *patterns*.

    Args:
        path: A repository-relative POSIX path.
        patterns: Patterns from one entry's ``source`` or ``tests``.

    Returns:
        ``True`` when a pattern matches.
    """
    return any(fnmatchcase(path, pattern) for pattern in patterns)


def is_migrated_test(path: str, subsystems: list[Subsystem]) -> bool:
    """Return whether *path* is a test file of a migrated subsystem.

    Args:
        path: A repository-relative POSIX path.
        subsystems: The migrated subsystems.

    Returns:
        ``True`` when one subsystem's ``tests`` patterns match the path.
    """
    return any(matches(path, s.tests) for s in subsystems)


def source_files(subsystems: list[Subsystem], files: list[str]) -> list[str]:
    """Return the files among *files* that a migrated subsystem owns.

    Args:
        subsystems: The migrated subsystems.
        files: Repository-relative POSIX paths, such as ``git ls-files``
            prints.

    Returns:
        The matching paths, sorted.
    """
    return sorted(f for f in files if any(matches(f, s.source) for s in subsystems))


def problems(subsystems: list[Subsystem], files: list[str]) -> list[str]:
    """Return what is wrong with the list against the repository's files.

    A pattern that matches no file is stale, and a source file that two
    subsystems claim has no single owner.

    Args:
        subsystems: The migrated subsystems.
        files: Repository-relative POSIX paths, such as ``git ls-files``
            prints.

    Returns:
        One message per problem; empty when the list is sound.
    """
    found: list[str] = []
    for s in subsystems:
        for key, patterns in (("source", s.source), ("tests", s.tests)):
            found.extend(
                f"subsystem {s.name!r}: {key} pattern {p!r} matches no file"
                for p in patterns
                if not any(fnmatchcase(f, p) for f in files)
            )
    for f in files:
        owners = [s.name for s in subsystems if matches(f, s.source)]
        if len(owners) > 1:
            found.append(f"{f} is claimed by more than one subsystem: {owners}")
    return found


def main(argv: list[str], stdin: TextIO, stdout: TextIO) -> int:
    """Print the migrated source files, or check the list.

    Args:
        argv: Command-line arguments, without the program name.
        stdin: The repository's files, one per line.
        stdout: Where the output goes.

    Returns:
        The exit status: 1 when ``--check`` finds a problem, else 0.

    Raises:
        SystemExit: With status 2, through argparse, when the arguments are
            wrong or the registry is malformed.
    """
    parser = argparse.ArgumentParser(
        description="Print or check the migrated subsystems' files."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--source-files", action="store_true")
    mode.add_argument("--check", action="store_true")
    parser.add_argument("--registry", type=Path, default=REGISTRY)
    args = parser.parse_args(argv)
    try:
        subsystems = parse(args.registry.read_text(encoding="utf-8"))
    except ValueError as exc:
        parser.error(f"{args.registry}: {exc}")
    files = [line.strip() for line in stdin if line.strip()]
    if args.source_files:
        lines = source_files(subsystems, files)
    else:
        lines = problems(subsystems, files)
    stdout.writelines(f"{line}\n" for line in lines)
    return 1 if args.check and lines else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin, sys.stdout))
