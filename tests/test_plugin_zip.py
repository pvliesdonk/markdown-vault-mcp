"""The scripts that make the plugin zip launch from its own wheels (#2019)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ACTION = Path(__file__).resolve().parents[1] / ".github/actions/build-plugin-zip"
CORE = "s_core-1.0.0-py3-none-any.whl"
SERVER = "s_server-1.0.0-py3-none-any.whl"
ROOT = "${CLAUDE_PLUGIN_ROOT}/wheels/"

pytestmark = pytest.mark.medium


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    """A staged plugin that launches ``s-server[all]`` from PyPI."""
    root = tmp_path / "plugin"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text('{"version": "0.9.0"}')
    args = ["--from", "s-server[all]==0.9.0", "s-server", "serve"]
    (root / ".mcp.json").write_text(json.dumps({"s": {"command": "uvx", "args": args}}))
    (root / "wheels").mkdir()
    for wheel in (CORE, SERVER):
        (root / "wheels" / wheel).touch()
    return root


def _run(script: str, plugin: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ACTION / script), plugin.name, "1.0.0-rc.1"],
        cwd=plugin.parent,
        capture_output=True,
        text=True,
        check=False,
    )


def _args(plugin: Path) -> list[str]:
    args = json.loads((plugin / ".mcp.json").read_text())["s"]["args"]
    assert isinstance(args, list)
    return args


def _set_args(plugin: Path, args: list[str]) -> None:
    (plugin / ".mcp.json").write_text(json.dumps({"s": {"args": args}}))


def test_the_plugin_launches_from_every_vendored_wheel(plugin: Path) -> None:
    result = _run("vendor.py", plugin)

    assert result.returncode == 0, result.stderr
    assert _args(plugin) == [
        "--from",
        f"{ROOT}{SERVER}[all]",
        "--with",
        f"{ROOT}{CORE}",
        "s-server",
        "serve",
    ]
    verified = _run("verify.py", plugin)
    assert verified.returncode == 0, verified.stderr


def test_a_plugin_without_the_wheel_it_launches_is_not_packed(plugin: Path) -> None:
    (plugin / "wheels" / SERVER).unlink()

    result = _run("vendor.py", plugin)

    assert result.returncode == 1
    assert "expected exactly one wheel of s-server, got []" in result.stderr


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        (["--from", ROOT + SERVER], f"nothing launches ['{CORE}']"),
        (["--from", ROOT + SERVER, "--with", "s-core==1.0.0"], "not pinned"),
        (["--from", ROOT + SERVER, "--with", ROOT + "x.whl"], "not a wheel in"),
        (["--from", f"{ROOT}../../{SERVER}"], "outside the archive"),
        (["--with", ROOT + CORE], "expected exactly one '--from' spec, found 0"),
    ],
)
def test_a_plugin_that_would_ask_pypi_is_not_published(
    plugin: Path, args: list[str], reason: str
) -> None:
    assert _run("vendor.py", plugin).returncode == 0
    _set_args(plugin, args)

    result = _run("verify.py", plugin)

    assert result.returncode == 1
    assert reason in result.stderr
