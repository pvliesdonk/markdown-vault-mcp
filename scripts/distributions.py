#!/usr/bin/env python3
"""Read ``distributions.toml``, the list of what a release publishes (#3186).

Usage, from the repository root::

    python3 scripts/distributions.py projects       # each pyproject.toml
    python3 scripts/distributions.py release-files  # what a release commit stamps

Both print one path per line.  ``scripts/stamp_manifests.py`` imports
:func:`load`; the shell scripts of the release call the command.  It exits
non-zero when it cannot read the list.

Standard library only: the release runs it on the runner's own Python.
"""

from __future__ import annotations

import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

LIST = Path("distributions.toml")

# Stamped once per release, whatever the list holds.
_SHARED_FILES = ("uv.lock", "CHANGELOG.md")


class ListError(ValueError):
    """The order of the list, or a project's requirements, contradict it."""


@dataclass(frozen=True)
class Distribution:
    """One distribution of the set."""

    name: str
    project: Path
    depends_on: tuple[str, ...]
    manifests: tuple[Path, ...]
    artifacts: tuple[str, ...]


def normalized(name: str) -> str:
    """Return *name* as PEP 503 compares it."""
    return re.sub(r"[-_.]+", "-", name).lower()


def load(path: Path = LIST) -> list[Distribution]:
    """Return the distributions, each after the ones it depends on.

    Args:
        path: The list, relative to the repository root.

    Raises:
        ListError: A distribution is listed before one it depends on.  It
            would be published first, and an upload cannot be undone.
    """
    with path.open("rb") as fh:
        entries = tomllib.load(fh)["distribution"]
    distributions = [
        Distribution(
            name=entry["name"],
            project=Path(entry["project"]),
            depends_on=tuple(entry["depends-on"]),
            manifests=tuple(Path(manifest) for manifest in entry["manifests"]),
            artifacts=tuple(entry["artifacts"]),
        )
        for entry in entries
    ]
    earlier: set[str] = set()
    for distribution in distributions:
        for name in distribution.depends_on:
            if name not in earlier:
                raise ListError(
                    f"{path}: {distribution.name} depends on {name}, "
                    "which is not listed before it"
                )
        earlier.add(distribution.name)
    return distributions


def requirements_within(
    distribution: Distribution, distributions: list[Distribution]
) -> dict[str, list[str]]:
    """Return the requirements of *distribution* on others of the set, by name.

    Reads what its users install: the dependencies and every extra.

    Raises:
        ListError: It requires other distributions of the set than its
            ``depends-on`` says.
    """
    with distribution.project.open("rb") as fh:
        project = tomllib.load(fh)["project"]
    listed = {normalized(d.name): d.name for d in distributions}
    found: dict[str, list[str]] = {}
    extras = project.get("optional-dependencies", {}).values()
    for requirement in [
        *project.get("dependencies", []),
        *(r for e in extras for r in e),
    ]:
        name = listed.get(normalized(re.split(r"[^\w.-]", requirement.strip())[0]))
        # An extra may name its own distribution, to combine its extras.
        if name is not None and name != distribution.name:
            found.setdefault(name, []).append(requirement)
    if found.keys() != set(distribution.depends_on):
        raise ListError(
            f"{distribution.project}: requires {sorted(found)} of the set, "
            f"but its depends-on is {sorted(distribution.depends_on)}"
        )
    return found


def release_files(distributions: list[Distribution]) -> list[Path]:
    """Return every file that stamping a release may change."""
    return [
        *(d.project for d in distributions),
        *(Path(name) for name in _SHARED_FILES),
        *(manifest for d in distributions for manifest in d.manifests),
    ]


def main(argv: list[str]) -> int:
    """Print the paths *argv* asks for, one per line."""
    queries = {
        "projects": lambda found: [d.project for d in found],
        "release-files": release_files,
    }
    if len(argv) != 2 or argv[1] not in queries:
        print(f"usage: distributions.py {'|'.join(queries)}", file=sys.stderr)
        return 1
    try:
        paths = queries[argv[1]](load())
    except ListError as exc:
        print(f"distributions: {exc}", file=sys.stderr)
        return 1
    print("\n".join(path.as_posix() for path in paths))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
