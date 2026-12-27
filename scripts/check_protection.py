#!/usr/bin/env python3
"""Report where the repository's live protection differs from its files.

The files are ``.github/repository-settings.json`` and the rulesets in
``.github/rulesets/``, read from the working directory. ``bootstrap.yml``
applies them whenever it runs: on a push to ``main`` that touches one of its
trigger paths, and on demand. A setting or a ruleset changed by hand in
GitHub's settings stays changed until that next run, which resets it without
a report. The ``Protection check`` workflow (``protection-check.yml``) runs
this script every week to report such a change (#2935).

The live state is what GitHub's API returns, given on standard input by that
workflow as one JSON object: ``settings``, the repository, and ``rulesets``,
every repository-level ruleset as fetched by its id. The script takes no path
from its caller, so it reads only those files, and it calls nothing: fetching
is the workflow's part.

GitHub adds fields of its own to what it returns (ids, links, timestamps,
defaults of parameters a file leaves out), so a value matches when every key
the file sets has the same value live; a key the file leaves out is not
compared. Lists are compared without regard to order, and must hold the same
number of items: an extra rule, bypass actor or required check set by hand is
a difference. A live ruleset that no file names is a difference too.

What GitHub returns for each key the files use, and what of it is still
unobserved: ``docs/design/reference/github-rulesets.md``.

Usage::

    python3 scripts/check_protection.py < live.json

Exits 0 when the live state matches the files, 1 when it differs, after
printing one line and one GitHub workflow error annotation for each
difference, and 2 when a file or the live state cannot be used.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import TextIO

Json: TypeAlias = "bool | int | float | str | list[Json] | dict[str, Json] | None"

_SETTINGS = Path(".github/repository-settings.json")
_RULESETS = Path(".github/rulesets")


def differences(expected: Json, live: Json, where: str) -> list[str]:
    """Compare one value from a file with its live counterpart.

    Args:
        expected: The value as the file sets it.
        live: The value as GitHub returns it.
        where: The value's place, used in the messages.

    Returns:
        One message per difference; an empty list when they match.
    """
    if isinstance(expected, dict):
        if not isinstance(live, dict):
            return [f"{where}: expected an object, found {json.dumps(live)}"]
        found: list[str] = []
        for key, value in expected.items():
            if key not in live:
                found.append(f"{where}.{key}: missing, expected {json.dumps(value)}")
            else:
                found.extend(differences(value, live[key], f"{where}.{key}"))
        return found
    if isinstance(expected, list):
        if not isinstance(live, list):
            return [f"{where}: expected a list, found {json.dumps(live)}"]
        return _list_differences(expected, live, where)
    if expected != live or type(expected) is not type(live):
        return [f"{where}: expected {json.dumps(expected)}, found {json.dumps(live)}"]
    return []


def evaluate(
    settings: Json,
    rulesets: Sequence[Json],
    live_settings: Json,
    live_rulesets: Json,
) -> list[str]:
    """Compare the settings and rulesets from the files with the live ones.

    Args:
        settings: The repository settings file.
        rulesets: The ruleset files.
        live_settings: The repository, as GitHub returns it.
        live_rulesets: Every repository-level ruleset, as GitHub returns each.

    Returns:
        One message per difference; an empty list when the live state matches.

    Raises:
        TypeError: If the live rulesets are not a list, or a ruleset has no name.
        ValueError: If two rulesets share a name.
    """
    found = differences(settings, live_settings, "settings")
    expected = _by_name(rulesets, "file")
    if not isinstance(live_rulesets, list):
        message = "the live rulesets are not a list"
        raise TypeError(message)
    live = _by_name(live_rulesets, "live")
    for name, ruleset in expected.items():
        if name not in live:
            found.append(f"ruleset {name}: not applied")
        else:
            found.extend(differences(ruleset, live[name], f"ruleset {name}"))
    unnamed = sorted(live.keys() - expected.keys())
    found.extend(f"ruleset {name}: live, but no file names it" for name in unnamed)
    return found


def main(*, root: Path | None = None, live: TextIO | None = None) -> int:
    """Compare the files with the live state on standard input.

    Args:
        root: The directory that holds ``.github``; the working directory
            when omitted.
        live: The live state; standard input when omitted.

    Returns:
        0 when the live state matches the files, 1 when it differs, 2 when a
        file or the live state cannot be used.
    """
    root = Path() if root is None else root
    live = sys.stdin if live is None else live
    try:
        settings = _read(root / _SETTINGS)
        rulesets = [_read(path) for path in sorted((root / _RULESETS).glob("*.json"))]
        live_settings, live_rulesets = _live_state(live.read())
        found = evaluate(settings, rulesets, live_settings, live_rulesets)
    except (TypeError, ValueError) as error:
        sys.stderr.write(f"{error}\n")
        sys.stdout.write(f"::error title=Protection check::{_escaped(str(error))}\n")
        return 2
    for message in found:
        sys.stderr.write(f"{message}\n")
        sys.stdout.write(f"::error title=Protection check::{_escaped(message)}\n")
    if not found:
        sys.stdout.write(
            f"The live settings and {len(rulesets)} ruleset(s) match the files.\n"
        )
    return 1 if found else 0


def _escaped(message: str) -> str:
    """Escape a message for a workflow command, which ends at a line break."""
    return message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _list_differences(expected: list[Json], live: list[Json], where: str) -> list[str]:
    """Match each expected item with a distinct live item, in any order.

    The pairing is a maximum matching, not a first fit: an item that fits
    several live items must not take the one that only another item fits.
    A rule left unmatched is compared with the one unmatched live rule of its
    type, when there is one, so that the message names the field.
    """
    if len(expected) != len(live):
        return [f"{where}: expected {json.dumps(expected)}, found {json.dumps(live)}"]
    fits = [
        [
            index
            for index, other in enumerate(live)
            if not differences(item, other, where)
        ]
        for item in expected
    ]
    partner = _match(fits)
    taken = set(partner.values())
    unmatched = [other for index, other in enumerate(live) if index not in taken]
    found: list[str] = []
    for index, item in enumerate(expected):
        if index in partner:
            continue
        kind = _rule_type(item)
        same_kind = [
            other
            for other in unmatched
            if kind is not None and _rule_type(other) == kind
        ]
        if len(same_kind) == 1:
            found.extend(differences(item, same_kind[0], f"{where}[{kind}]"))
            unmatched.remove(same_kind[0])
        else:
            found.append(f"{where}: no live item matches {json.dumps(item)}")
    return found


def _match(fits: list[list[int]]) -> dict[int, int]:
    """Pair expected items with live items they fit, as many as can be paired.

    Kuhn's augmenting paths: for each expected item, look for a free live
    item, moving earlier pairs to other live items they also fit.

    Args:
        fits: For each expected item, the indexes of the live items it fits.

    Returns:
        The pairs, from expected index to live index.
    """
    owner: dict[int, int] = {}  # live index -> expected index

    def place(item: int, seen: set[int]) -> bool:
        for other in fits[item]:
            if other in seen:
                continue
            seen.add(other)
            if other not in owner or place(owner[other], seen):
                owner[other] = item
                return True
        return False

    for item in range(len(fits)):
        place(item, set())
    return {item: other for other, item in owner.items()}


def _rule_type(value: Json) -> Json:
    """The type of a ruleset's rule; None for any other value."""
    return value.get("type") if isinstance(value, dict) else None


def _by_name(rulesets: Sequence[Json], source: str) -> dict[str, Json]:
    """Index rulesets by name, the key the workflow applies them by."""
    named: dict[str, Json] = {}
    for ruleset in rulesets:
        name = ruleset.get("name") if isinstance(ruleset, dict) else None
        if not isinstance(name, str):
            message = f"a {source} ruleset has no name"
            raise TypeError(message)
        if name in named:
            message = f"two {source} rulesets are named {name}"
            raise ValueError(message)
        named[name] = ruleset
    return named


def _read(path: Path) -> Json:
    """Read one JSON file; every way it can fail becomes a ValueError naming it."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        message = f"{path}: {error.strerror}"
        raise ValueError(message) from error
    except UnicodeDecodeError as error:
        message = f"{path}: not JSON: {error}"
        raise ValueError(message) from error
    return _parse(text, str(path))


def _live_state(text: str) -> tuple[Json, Json]:
    """Split the live state into the repository and its rulesets."""
    state = _parse(text, "the live state")
    if not isinstance(state, dict):
        message = "the live state is not an object"
        raise TypeError(message)
    return state.get("settings"), state.get("rulesets")


def _parse(text: str, source: str) -> Json:
    """Parse JSON text; a ValueError names its source."""
    try:
        value: Json = json.loads(text)
    except ValueError as error:
        message = f"{source}: not JSON: {error}"
        raise ValueError(message) from error
    return value


if __name__ == "__main__":
    sys.exit(main())
