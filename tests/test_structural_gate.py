"""The structural gate: strict on changed lines, lenient on the rest.

The rules it adds to the project's own ruff selection, that diff-quality hands
them to ruff, and that the pre-push hook, CI and ``AGENTS.md`` use the one
script.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

# Each test starts ruff, git or the script, or reads the repository's files.
pytestmark = pytest.mark.medium

# The rules the gate adds, as scripts/structural_gate.sh and AGENTS.md write
# them; test_the_script_and_the_instructions_add_the_same_rules holds both.
STRUCTURAL = "C901,PLR0911,PLR0912,PLR0913,PLR0915,S"

REPO_ROOT = Path(__file__).resolve().parents[1]

# A function whose cyclomatic complexity exceeds the mccabe default (10): a
# long if/elif chain. Written to a temp file and linted via subprocess so this
# test module itself stays simple (and never trips the gate it is testing).
OVER_COMPLEX = """
def tangled(n):
    if n == 1:
        return 1
    elif n == 2:
        return 2
    elif n == 3:
        return 3
    elif n == 4:
        return 4
    elif n == 5:
        return 5
    elif n == 6:
        return 6
    elif n == 7:
        return 7
    elif n == 8:
        return 8
    elif n == 9:
        return 9
    elif n == 10:
        return 10
    elif n == 11:
        return 11
    return 0
"""


def _ruff(args: list[str], target: Path) -> subprocess.CompletedProcess[str]:
    # --config pins THIS project's pyproject.toml. ruff otherwise discovers
    # config from the target file's directory (tmp_path here), which would test
    # ruff's defaults instead of the project's `select` — the base-config
    # assertion below must reflect the project's real selection.
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--config",
            str(REPO_ROOT / "pyproject.toml"),
            "--output-format",
            "concise",
            *args,
            str(target),
        ],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )


@pytest.mark.parametrize(
    ("rule", "code"),
    [
        ("C901", OVER_COMPLEX),
        # Outside tests/, whose per-file ignores would allow the assert.
        ("S101", "def check(x):\n    assert x\n    return x\n"),
    ],
    ids=["complexity", "security"],
)
def test_a_structural_rule_is_not_in_the_projects_own_selection(
    tmp_path: Path, rule: str, code: str
) -> None:
    """In the project's selection it would report the whole repository."""
    target = tmp_path / "snippet.py"
    target.write_text(code)

    assert rule in _ruff([f"--extend-select={STRUCTURAL}"], target).stdout
    assert rule not in _ruff([], target).stdout


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def _diff_quality(repo: Path, extend: bool) -> subprocess.CompletedProcess[str]:
    cmd = [
        sys.executable,
        "-m",
        "diff_cover.diff_quality_tool",
        "--violations=ruff.check",
        # `main`, NOT `origin/main` as the rendered pre-push hook and CI use:
        # the tmp_path repo this drives is `git init`-ed with no remote, so
        # `origin/main` does not resolve. Do not "fix" this to match the hook.
        "--compare-branch=main",
        "--fail-under=100",
    ]
    if extend:
        # EXACTLY the argv element a shell produces from the hook's
        # --options="--extend-select=..." — this is the splitting under test.
        cmd.append(f"--options=--extend-select={STRUCTURAL}")
    return subprocess.run(cmd, cwd=repo, capture_output=True, text=True)


def test_options_reach_ruff_and_gate_is_diff_scoped(tmp_path: Path) -> None:
    """A new over-complex function fails the gate ONLY with the structural
    overlay passed through diff-quality --options; a clean base run passes.

    Proves three things at once: (1) --options actually reaches ruff,
    (2) the diff scoping works, (3) without the overlay the same diff passes.
    """
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(["init", "-b", "main"], repo)
    (repo / "base.py").write_text("x = 1\n")
    _git(["add", "."], repo)
    _git(["commit", "-m", "base"], repo)

    _git(["checkout", "-b", "feature"], repo)
    (repo / "tangled.py").write_text(OVER_COMPLEX)
    _git(["add", "."], repo)
    _git(["commit", "-m", "add tangled"], repo)

    with_overlay = _diff_quality(repo, extend=True)
    without_overlay = _diff_quality(repo, extend=False)

    assert with_overlay.returncode != 0, (
        "structural overlay must fail the diff gate:\n"
        f"{with_overlay.stdout}\n{with_overlay.stderr}"
    )
    assert without_overlay.returncode == 0, (
        "base ruff (no structural overlay) must pass the same diff:\n"
        f"{without_overlay.stdout}\n{without_overlay.stderr}"
    )


def _yaml(path: str) -> dict[Any, Any]:
    loaded = yaml.safe_load((REPO_ROOT / path).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_the_pre_push_hook_runs_the_script() -> None:
    config = _yaml(".pre-commit-config.yaml")
    hooks = {hook["id"]: hook for repo in config["repos"] for hook in repo["hooks"]}
    hook = hooks["structural-diff-gate"]

    assert config["default_install_hook_types"] == ["pre-commit", "pre-push"]
    assert hook["stages"] == ["pre-push"]
    assert hook["language"] == "system"
    assert hook["entry"] == "bash scripts/structural_gate.sh"
    # Without Python in the push there is nothing to measure.
    assert hook["types"] == ["python"]


def test_ci_runs_the_script_against_the_base_of_the_pull_request() -> None:
    jobs = _yaml(".github/workflows/ci.yml")["jobs"]
    job = jobs["structure"]
    step = job["steps"][-1]

    assert job["if"] == "github.event_name == 'pull_request'"
    assert step["run"] == "bash scripts/structural_gate.sh"
    assert step["env"] == {
        "STRUCTURAL_GATE_BASE": "origin/${{ github.base_ref }}",
    }
    assert "structure" in jobs["ci-success"]["needs"]


@pytest.mark.parametrize("path", ["scripts/structural_gate.sh", "AGENTS.md"])
def test_the_script_and_the_instructions_add_the_same_rules(path: str) -> None:
    text = (REPO_ROOT / path).read_text(encoding="utf-8")
    assert "diff-quality --violations=ruff.check" in text
    assert f'--options="--extend-select={STRUCTURAL}"' in text


def test_the_instructions_name_the_audit_and_the_decay_form() -> None:
    text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "radon cc" in text
    assert "vulture src/ packages/" in text
    assert "Why it compounds" in text


def _print_base(repo: Path, env: dict[str, str] | None = None) -> str:
    """Run the script's base-derivation seam and return the resolved base."""
    proc = subprocess.run(
        ["bash", str(REPO_ROOT / "scripts" / "structural_gate.sh")],
        cwd=repo,
        env={**os.environ, "STRUCTURAL_GATE_PRINT_BASE": "1", **(env or {})},
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _commit(repo: Path, name: str, stamp: str) -> None:
    (repo / name).write_text(name + "\n")
    _git(["add", "."], repo)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", name],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "GIT_AUTHOR_DATE": stamp,
            "GIT_COMMITTER_DATE": stamp,
        },
    )


def test_gate_script_derives_compare_branch(tmp_path: Path) -> None:
    """Base derivation: a branch off main compares against origin/main; a
    backport branch off release/X.Y compares against origin/release/X.Y and an
    epic's child branch off integration/<epic> against that integration
    branch (the branch each PR targets); an explicit STRUCTURAL_GATE_BASE
    always wins.

    The remote-tracking refs are created directly with update-ref — the
    derivation reads refs/remotes/origin/*, not a live remote.
    """
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(["init", "-b", "main"], repo)
    _commit(repo, "c1.py", "2026-01-01T10:00:00")
    _commit(repo, "c2.py", "2026-01-02T10:00:00")
    _git(["update-ref", "refs/remotes/origin/main", "HEAD"], repo)

    # Feature branch off main: only origin/main exists -> origin/main.
    _git(["checkout", "-b", "feature"], repo)
    _commit(repo, "f1.py", "2026-01-05T10:00:00")
    assert _print_base(repo) == "origin/main"

    # Cut release/4.0 from main's tip, advance it (newer merge-base than
    # main's for anything branched off it), publish as a remote ref.
    _git(["checkout", "-b", "release/4.0", "main"], repo)
    _commit(repo, "r1.py", "2026-01-03T10:00:00")
    _git(["update-ref", "refs/remotes/origin/release/4.0", "HEAD"], repo)

    # Backport branch off the release branch -> origin/release/4.0.
    _git(["checkout", "-b", "backport", "release/4.0"], repo)
    _commit(repo, "b1.py", "2026-01-04T10:00:00")
    assert _print_base(repo) == "origin/release/4.0"

    # Integration branch cut from main's tip, advanced by one merged sibling;
    # a child branch off it -> origin/integration/epic.
    _git(["checkout", "-b", "integration/epic", "main"], repo)
    _commit(repo, "i1.py", "2026-01-06T10:00:00")
    _git(["update-ref", "refs/remotes/origin/integration/epic", "HEAD"], repo)
    _git(["checkout", "-b", "child", "integration/epic"], repo)
    _commit(repo, "k1.py", "2026-01-07T10:00:00")
    assert _print_base(repo) == "origin/integration/epic"

    # The feature branch still resolves to origin/main: every merge-base lands
    # on the same cut commit, and the tie deliberately prefers origin/main...
    _git(["checkout", "feature"], repo)
    assert _print_base(repo) == "origin/main"
    # ...and the explicit override beats any derivation.
    assert (
        _print_base(repo, {"STRUCTURAL_GATE_BASE": "origin/somewhere"})
        == "origin/somewhere"
    )
