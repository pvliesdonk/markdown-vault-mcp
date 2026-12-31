"""``[tool.uv]`` pins carry their exit condition (template-owned).

A pin under ``[tool.uv] override-dependencies`` / ``constraint-dependencies``
is a workaround that must go away once its reason does.  ``scripts/check_pins.py``
enforces ``# until: <issue URL>`` on every entry and, in CI, warns once that
issue is closed; this test runs its offline half against the committed
``pyproject.toml`` so an untracked pin never lands.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.check_pins import findings, main, member_documents, parse_pins

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


@pytest.mark.medium
def test_every_tool_uv_pin_has_an_exit_condition() -> None:
    members = member_documents(PYPROJECT)
    assert [member["project"]["name"] for member in members] == ["markdown-vault-core"]
    problems = findings(
        PYPROJECT.read_text(encoding="utf-8"), state_of=None, members=members
    )
    assert not problems, "\n".join(problems)


@pytest.mark.small
def test_untracked_pin_is_named() -> None:
    text = (
        '[project]\nname = "x"\nversion = "0"\ndependencies = ["numpy>=1.20"]\n\n'
        '[tool.uv]\nconstraint-dependencies = ["numpy<2.5.0"]\n'
    )
    problems = findings(text, state_of=None)
    assert any("no exit condition" in p and "numpy<2.5.0" in p for p in problems)
    assert any("also carries a version bound under" in p for p in problems)


@pytest.mark.medium
def test_a_bound_in_a_workspace_member_competes_with_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The library's extras are where numpy could get a second bound (#2019)."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        f'{_ONLINE}\n[tool.uv.workspace]\nmembers = ["packages/*"]\n', encoding="utf-8"
    )
    member = tmp_path / "packages" / "library"
    member.mkdir(parents=True)
    project = member / "pyproject.toml"
    project.write_text('[project]\ndependencies = ["pygments"]\n', encoding="utf-8")
    assert main(["--offline"]) == 0
    project.write_text('[project]\ndependencies = ["pygments>=2"]\n', encoding="utf-8")
    assert main(["--offline"]) == 1
    assert "'pygments' also carries a version bound" in capsys.readouterr().out


@pytest.mark.small
def test_tracked_transitive_pin_is_clean() -> None:
    text = (
        '[project]\nname = "x"\nversion = "0"\ndependencies = ["numpy>=1.20"]\n\n'
        "[tool.uv]\noverride-dependencies = [\n"
        '    "pygments<2.21",  # until: https://github.com/pygments/pygments/issues/1\n'
        "]\n"
    )
    assert findings(text, state_of=None) == []


_ONLINE = (
    '[project]\nname = "x"\nversion = "0"\n\n[tool.uv]\n'
    'override-dependencies = ["pygments<2.21"]  # until: https://github.com/o/r/issues/7\n'
)


@pytest.mark.small
def test_resolved_issue_warns_without_failing() -> None:
    """An upstream fix lands outside any PR, so it must not fail one (#825)."""
    warnings: list[str] = []
    assert findings(_ONLINE, state_of=lambda _url: "fixed", warn=warnings.append) == []
    assert warnings == [
        (
            "pyproject.toml:6 [tool.uv] override-dependencies 'pygments<2.21': outlived its "
            "reason — https://github.com/o/r/issues/7 is resolved; lift the pin"
        )
    ]
    open_warnings: list[str] = []
    assert (
        findings(_ONLINE, state_of=lambda _url: "open", warn=open_warnings.append) == []
    )
    assert open_warnings == []


@pytest.mark.small
def test_abandoned_issue_asks_for_a_live_one() -> None:
    warnings: list[str] = []
    assert (
        findings(_ONLINE, state_of=lambda _url: "abandoned", warn=warnings.append) == []
    )
    (warning,) = warnings
    assert "closed without a fix" in warning


@pytest.mark.medium
def test_resolved_issue_is_an_annotation_and_exit_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text(_ONLINE, encoding="utf-8")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr("scripts.check_pins.fetch_issue_state", lambda *_a: "fixed")
    assert main([]) == 0
    out = capsys.readouterr().out
    assert out.startswith("::warning::pyproject.toml:6 ")
    assert "lift the pin" in out
    assert "check_pins: OK (1 [tool.uv] pin(s), 1 warning(s) above)" in out


@pytest.mark.small
def test_lookup_failure_warns_but_does_not_fail() -> None:
    warnings: list[str] = []

    def boom(_url: str) -> str:
        raise OSError("403 rate limit")

    assert findings(_ONLINE, state_of=boom, warn=warnings.append) == []
    assert warnings and "assuming still open" in warnings[0]


@pytest.mark.small
def test_parser_edge_cases() -> None:
    text = (
        '[project]\nname = "x"\nversion = "0"\ndependencies = ["numpy", "foo>=1"]\n\n'
        "[tool.uv]\n"
        "constraint-dependencies = [\n"
        '    "a<1",  # until: https://github.com/o/r/issues/1 [see] "foo"\n'
        "    # until: https://github.com/o/r/issues/2\n"
        "    'b<1',\n"
        '    "numpy<2.5",  # until: https://github.com/o/r/issues/3\n'
        "]\n"
    )
    problems = findings(text, state_of=None)
    # `]` and a quoted word inside a comment do not end the array or invent a pin;
    # a single-quoted entry is parsed; a comment line above counts for the next entry;
    # a bare direct dependency ("numpy") is not a competing bound.
    assert problems == [], "\n".join(problems)


@pytest.mark.small
def test_until_on_the_opening_line_covers_the_array() -> None:
    text = (
        '[project]\nname = "x"\nversion = "0"\n\n[tool.uv]\n'
        "override-dependencies = [  # until: https://github.com/o/r/issues/4\n"
        '    "a<1",\n'
        '    "b<2",  # until: https://github.com/o/r/issues/5\n'
        "]\n"
    )
    assert findings(text, state_of=None) == []
    seen = dict.fromkeys(("issues/4", "issues/5"), 0)
    for pin in parse_pins(text):
        for key in seen:
            if pin.until and pin.until.endswith(key):
                seen[key] += 1
    assert seen == {"issues/4": 1, "issues/5": 1}


@pytest.mark.small
def test_until_on_the_closing_line_is_diagnosed() -> None:
    text = (
        '[project]\nname = "x"\nversion = "0"\n\n[tool.uv]\n'
        'override-dependencies = [\n    "a<1",\n]  # until: https://github.com/o/r/issues/6\n'
    )
    problems = findings(text, state_of=None)
    assert any("closing `]` line covers nothing" in p for p in problems), problems
    assert any("'a<1': no exit condition" in p for p in problems), problems


@pytest.mark.medium
def test_pyproject_option_reads_only_a_pyproject(tmp_path: Path) -> None:
    """`--pyproject` names the file this checker parses, nothing else (#694)."""
    secret = tmp_path / "secret.txt"
    secret.write_text("token\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        main(["--offline", "--pyproject", str(secret)])


@pytest.mark.medium
def test_pyproject_option_accepts_a_pyproject_in_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[project]\nname = 'x'\n", encoding="utf-8")
    assert main(["--offline", "--pyproject", str(pyproject)]) == 0


@pytest.mark.medium
def test_pyproject_option_refuses_a_path_outside_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "pyproject.toml"
    outside.write_text("[project]\nname = 'x'\n", encoding="utf-8")
    here = tmp_path / "repo"
    here.mkdir()
    monkeypatch.chdir(here)
    with pytest.raises(SystemExit):
        main(["--offline", "--pyproject", str(outside)])
