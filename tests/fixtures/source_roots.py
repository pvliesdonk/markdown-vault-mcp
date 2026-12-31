"""Where the source of every distribution is, for the tests that scan all of it.

``distributions.toml`` lists the distributions, and each project's wheel names
its import packages. A test that scans the source reads the folders here, so
that a distribution added to the list is scanned too.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from scripts.distributions import load

REPO_ROOT = Path(__file__).resolve().parents[2]


def package_roots(repo: Path = REPO_ROOT) -> tuple[Path, ...]:
    """Return the folder of every import package that *repo* publishes.

    Args:
        repo: A repository root, with its ``distributions.toml``.

    Raises:
        NotADirectoryError: A project names a package that is not there. A
            scan of it would pass, having read nothing.
    """
    roots: list[Path] = []
    for distribution in load(repo / "distributions.toml"):
        project = repo / distribution.project
        built = tomllib.loads(project.read_text(encoding="utf-8"))["tool"]["hatch"]
        for package in built["build"]["targets"]["wheel"]["packages"]:
            root = project.parent / package
            if not root.is_dir():
                raise NotADirectoryError(root)
            roots.append(root)
    return tuple(roots)


def source_modules(repo: Path = REPO_ROOT) -> dict[str, Path]:
    """Return every Python file of every package, by its import path.

    The key starts with the package's own name, as in
    ``markdown_vault_core/utils/fs.py``, because two packages may each have a
    file of the same name.

    Args:
        repo: A repository root, with its ``distributions.toml``.
    """
    return {
        path.relative_to(root.parent).as_posix(): path
        for root in package_roots(repo)
        for path in sorted(root.rglob("*.py"))
    }
