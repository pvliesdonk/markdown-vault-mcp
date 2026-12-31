"""``distributions.toml`` and the pins it governs (#3186).

The release flow's use of the list (knope, the guard, the port) is tested in
``test_release_flow_contract.py``.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from scripts.distributions import ListError, load, requirements_within

REPO_ROOT = Path(__file__).resolve().parents[1]
STAMPER = REPO_ROOT / "scripts" / "stamp_manifests.py"

CORE = """\
[[distribution]]
name = "s-core"
project = "core/pyproject.toml"
depends-on = []
manifests = []
artifacts = []
"""
SERVER = """\
[[distribution]]
name = "s-server"
project = "pyproject.toml"
depends-on = ["s-core"]
manifests = []
artifacts = []
"""


@pytest.mark.medium
def test_the_projects_agree_with_the_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """One version in every project, and every pin inside the set exactly at it."""
    monkeypatch.chdir(REPO_ROOT)
    distributions = load()
    versions = {
        tomllib.loads(d.project.read_text(encoding="utf-8"))["project"]["version"]
        for d in distributions
    }
    assert len(versions) == 1, versions
    pin = "==" + versions.pop().replace("-rc.", "rc")
    for distribution in distributions:
        for found in requirements_within(distribution, distributions).values():
            assert all(r.split(";")[0].replace(" ", "").endswith(pin) for r in found), (
                found
            )


@pytest.mark.medium
def test_a_distribution_listed_before_its_dependency_is_refused(
    tmp_path: Path,
) -> None:
    path = tmp_path / "distributions.toml"
    path.write_text(SERVER + CORE, encoding="utf-8")
    with pytest.raises(ListError, match="s-core, which is not listed before it"):
        load(path)


@pytest.fixture
def two(tmp_path: Path) -> Path:
    """A repository of two distributions at 1.0.0, ready to be stamped."""
    (tmp_path / "distributions.toml").write_text(CORE + SERVER, encoding="utf-8")
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "pyproject.toml").write_text(
        '[project]\nname = "s-core"\nversion = "1.0.0"\n'
        '[project.optional-dependencies]\nall = ["s-core[pg]"]\npg = ["psycopg"]\n',
        encoding="utf-8",
    )
    _require(tmp_path, "\"S_Core[pg] == 1.0.0 ; python_version > '3'\"")
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname = "s-core"\nversion = "1.0.0"\n\n'
        '[[package]]\nname = "s-server"\nversion = "1.0.0"\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    return tmp_path


def _require(repo: Path, requirement: str) -> None:
    """Write the server's project, with *requirement* as TOML in its dependencies."""
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "s-server"\nversion = "1.0.0"\n'
        f'dependencies = ["httpx>=1.0.0", {requirement}]  # s-core==1.0.0\n'
        "[project.optional-dependencies]\nall = ['s-core[pg]==1.0.0']\n",
        encoding="utf-8",
    )


def _stamp(repo: Path, version: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(STAMPER), version],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.medium
@pytest.mark.parametrize("version", ["2.0.0-rc.1", "2.0.0"])
def test_every_release_moves_the_pins_and_the_lock_entries(
    two: Path, version: str
) -> None:
    """A candidate too: its server has to install the library built with it."""
    canonical = version.replace("-rc.", "rc")
    core = (two / "core" / "pyproject.toml").read_bytes()

    result = _stamp(two, version)

    assert result.returncode == 0, result.stderr
    project = tomllib.loads((two / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    assert project["dependencies"] == [
        "httpx>=1.0.0",
        f"S_Core[pg] == {canonical} ; python_version > '3'",
    ]
    assert project["optional-dependencies"] == {"all": [f"s-core[pg]=={canonical}"]}
    assert project["version"] == "1.0.0", "the version line is knope's"
    assert (two / "core" / "pyproject.toml").read_bytes() == core
    lock = tomllib.loads((two / "uv.lock").read_text(encoding="utf-8"))["package"]
    assert [entry["version"] for entry in lock] == [canonical, canonical]
    staged = subprocess.run(
        ["git", "diff", "--cached", "--name-only"],
        cwd=two,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert staged.split() == ["pyproject.toml", "uv.lock"]


@pytest.mark.medium
@pytest.mark.parametrize(
    ("requirement", "reason"),
    [
        ('"s-core"', "'s-core' is not an exact '==' pin"),
        ('"s-core>=1.0.0"', "is not an exact '==' pin"),
        ('"s-core===1.0.0"', "is not an exact '==' pin"),
        ('"s-core==1.*"', "is not an exact '==' pin"),
        ('"s-core==1.0.0,<2"', "is not an exact '==' pin"),
        ("\"s-core ; python_version == '3.11'\"", "is not an exact '==' pin"),
        ('"s-core\\u003d=1.0.0"', "written with escapes"),
    ],
    ids=[
        "open",
        "range",
        "identity",
        "wildcard",
        "two-clauses",
        "marker-only",
        "escaped",
    ],
)
def test_a_requirement_that_cannot_be_pinned_stops_the_release(
    two: Path, requirement: str, reason: str
) -> None:
    _require(two, requirement)
    before = [(two / name).read_bytes() for name in ("pyproject.toml", "uv.lock")]

    result = _stamp(two, "2.0.0")

    assert result.returncode == 1
    assert "REFUSING to stamp" in result.stderr
    assert reason in result.stderr
    after = [(two / name).read_bytes() for name in ("pyproject.toml", "uv.lock")]
    assert after == before


@pytest.mark.medium
def test_an_undeclared_dependency_stops_the_release(two: Path) -> None:
    """The list decides what is published first, so it has to know."""
    path = two / "distributions.toml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('["s-core"]', "[]"), encoding="utf-8")
    result = _stamp(two, "2.0.0")
    assert result.returncode == 1
    assert "requires ['s-core'] of the set, but its depends-on is []" in result.stderr


@pytest.mark.medium
def test_a_declared_dependency_has_to_be_required(two: Path) -> None:
    path = two / "pyproject.toml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text[: text.index("dependencies")], encoding="utf-8")
    result = _stamp(two, "2.0.0")
    assert result.returncode == 1
    assert "requires [] of the set, but its depends-on is ['s-core']" in result.stderr


@pytest.mark.medium
def test_a_listed_manifest_that_nothing_stamps_stops_the_release(two: Path) -> None:
    """A candidate already, although it stamps no manifest."""
    path = two / "distributions.toml"
    listed = (CORE + SERVER).replace("manifests = []", 'manifests = ["new.json"]', 1)
    path.write_text(listed, encoding="utf-8")
    before = (two / "pyproject.toml").read_bytes()
    result = _stamp(two, "2.0.0-rc.1")
    assert result.returncode == 1
    assert "new.json: listed, but no function here stamps it" in result.stderr
    assert (two / "pyproject.toml").read_bytes() == before


@pytest.mark.medium
def test_the_command_takes_only_its_two_questions() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/distributions.py", "names"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "usage: distributions.py projects|release-files" in result.stderr
