"""The checks that name the source by path reach every distribution (#2019).

Type checking, linting and coverage each repeat the folders they read. One that
misses a package still passes, so the places are compared with
``distributions.toml``.
"""

from __future__ import annotations

import re
import tomllib
from typing import TYPE_CHECKING

import pytest
import yaml

from tests.fixtures.source_roots import REPO_ROOT, package_roots, source_modules

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.medium  # reads the repository's configuration


def _project(repo: Path, folder: str, package: str) -> None:
    (repo / folder / "src" / package).mkdir(parents=True)
    (repo / folder / "src" / package / "__init__.py").touch()
    (repo / folder / "pyproject.toml").write_text(
        f'[tool.hatch.build.targets.wheel]\npackages = ["src/{package}"]\n',
        encoding="utf-8",
    )


@pytest.fixture
def two(tmp_path: Path) -> Path:
    """A repository of two distributions, the first in a folder of its own."""
    entry = (
        '[[distribution]]\nname = "{}"\nproject = "{}"\n'
        "depends-on = []\nmanifests = []\nartifacts = []\n"
    )
    (tmp_path / "distributions.toml").write_text(
        entry.format("core", "core/pyproject.toml")
        + entry.format("server", "pyproject.toml"),
        encoding="utf-8",
    )
    _project(tmp_path, "core", "s_core")
    _project(tmp_path, ".", "s_server")
    return tmp_path


def test_each_package_is_found_beside_its_own_project(two: Path) -> None:
    core, server = two / "core/src/s_core", two / "src/s_server"
    assert package_roots(two) == (core, server)
    assert source_modules(two) == {
        "s_core/__init__.py": core / "__init__.py",
        "s_server/__init__.py": server / "__init__.py",
    }


def test_a_package_that_is_not_there_is_refused(two: Path) -> None:
    (two / "core/src/s_core").rename(two / "core/src/other")
    with pytest.raises(NotADirectoryError, match="s_core"):
        package_roots(two)


def _missed(paths: list[str]) -> list[str]:
    """Return the packages that lie under none of *paths*."""
    folders = [REPO_ROOT / path for path in paths]
    return [
        root.name
        for root in package_roots()
        if not any(root.is_relative_to(folder) for folder in folders)
    ]


@pytest.mark.parametrize("command", ["ruff check", "ruff format --check", "mypy"])
def test_ci_checks_every_package(command: str) -> None:
    workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    steps = re.findall(rf"run: uv run .*\b{command} (.+)", workflow)
    assert len(steps) == 1, steps
    assert _missed(steps[0].split()) == []


def test_the_local_type_check_reads_every_package() -> None:
    config = (REPO_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    hooks = [h for repo in yaml.safe_load(config)["repos"] for h in repo["hooks"]]
    (mypy,) = [hook for hook in hooks if hook["id"] == "mypy"]
    assert _missed(mypy["args"]) == []


def test_coverage_measures_every_package() -> None:
    """Patch coverage passes a line that the report does not hold.

    From the folder above each package: the report names a file from there, and
    two packages would otherwise both hold an ``__init__.py``.
    """
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    source = tomllib.loads(text)["tool"]["coverage"]["run"]["source"]
    above = {
        root.parent.relative_to(REPO_ROOT).as_posix()
        for root in package_roots(REPO_ROOT)
    }
    assert set(source) == above
