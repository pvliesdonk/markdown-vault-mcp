"""The list of migrated subsystems and the size check it switches on (#2858)."""

from __future__ import annotations

import io
import re
import subprocess
import textwrap
from pathlib import Path

import pytest
from scripts.migrated_subsystems import (
    REGISTRY,
    Subsystem,
    is_migrated_test,
    main,
    parse,
    problems,
    source_files,
)

from tests.fixtures.migrated_subsystems import unsized

_REPO_ROOT = Path(__file__).resolve().parent.parent

_ENTRY = """
[[subsystem]]
name = "parsing"
issue = 2861
source = ["src/pkg/links.py", "src/pkg/text/*.py"]
tests = ["tests/test_links_*.py"]
"""

_PARSING = Subsystem(
    name="parsing",
    issue=2861,
    source=("src/pkg/links.py", "src/pkg/text/*.py"),
    tests=("tests/test_links_*.py",),
)


@pytest.mark.small
def test_a_list_of_comments_only_has_no_subsystems() -> None:
    assert parse("# nothing migrated yet\n") == []


@pytest.mark.small
def test_an_entry_reads_as_a_subsystem() -> None:
    assert parse(_ENTRY) == [_PARSING]


@pytest.mark.small
def test_an_entry_for_tests_of_the_repository_names_no_source() -> None:
    [entry] = parse('[[subsystem]]\nname = "x"\nissue = 1\ntests = ["tests/a.py"]\n')

    assert is_migrated_test("tests/a.py", [entry])
    assert source_files([entry], ["tests/a.py"]) == []
    assert problems([entry], ["tests/a.py"]) == []


@pytest.mark.small
@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[[subsystem]\n", "not valid TOML"),
        ("other = 1\n", "unknown top-level keys"),
        ("subsystem = 1\n", "must be an array"),
        ("subsystem = [1]\n", "must be a [[subsystem]] table"),
        ('[[subsystem]]\nissue = 1\nsource = ["a"]\ntests = ["b"]\n', "needs a name"),
        (
            '[[subsystem]]\nname = "x"\nissue = true\nsource = ["a"]\ntests = ["b"]\n',
            "issue must be",
        ),
        (
            '[[subsystem]]\nname = "x"\nissue = 1\nsource = []\ntests = ["b"]\n',
            "source must be a non-empty list",
        ),
        (
            '[[subsystem]]\nname = "x"\nissue = 1\nsource = ["a"]\ntests = [""]\n',
            "tests must be a non-empty list",
        ),
        (
            '[[subsystem]]\nname = "x"\nissue = 1\nsource = ["a"]\n',
            "tests must be a non-empty list",
        ),
        (
            '[[subsystem]]\nname = "x"\nissue = 1\nsource = ["a"]\ntests = ["b"]\n'
            "owner = 1\n",
            "unknown keys",
        ),
        (_ENTRY + _ENTRY, "appear more than once"),
    ],
    ids=[
        "invalid-toml",
        "unknown-top-level-key",
        "subsystem-not-an-array",
        "entry-not-a-table",
        "no-name",
        "issue-not-a-number",
        "empty-source",
        "empty-pattern",
        "no-tests",
        "unknown-entry-key",
        "duplicate-name",
    ],
)
def test_a_malformed_list_is_refused(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=re.escape(message)):
        parse(text)


@pytest.mark.small
def test_a_test_file_is_migrated_when_a_tests_pattern_matches_it() -> None:
    assert is_migrated_test("tests/test_links_rewrite.py", [_PARSING])
    assert not is_migrated_test("tests/test_scanner.py", [_PARSING])


@pytest.mark.small
def test_a_star_matches_across_folders() -> None:
    files = ["src/pkg/text/deep/a.py", "src/pkg/other.py", "src/pkg/links.py"]

    assert source_files([_PARSING], files) == [
        "src/pkg/links.py",
        "src/pkg/text/deep/a.py",
    ]


@pytest.mark.small
def test_a_sound_list_has_no_problems() -> None:
    files = ["src/pkg/links.py", "src/pkg/text/a.py", "tests/test_links_a.py"]

    assert problems([_PARSING], files) == []


@pytest.mark.small
def test_a_pattern_that_matches_no_file_is_a_problem() -> None:
    files = ["src/pkg/links.py", "tests/test_links_a.py"]

    assert problems([_PARSING], files) == [
        "subsystem 'parsing': source pattern 'src/pkg/text/*.py' matches no file"
    ]


@pytest.mark.small
def test_a_source_file_two_subsystems_claim_is_a_problem() -> None:
    other = Subsystem("text", 1, ("src/pkg/text/*.py",), ("tests/test_links_a.py",))
    files = ["src/pkg/links.py", "src/pkg/text/a.py", "tests/test_links_a.py"]

    assert problems([_PARSING, other], files) == [
        "src/pkg/text/a.py is claimed by more than one subsystem: ['parsing', 'text']"
    ]


@pytest.mark.small
def test_only_a_migrated_test_without_a_size_is_reported() -> None:
    tests = [
        (
            "tests/test_links_a.py::test_sized",
            "tests/test_links_a.py",
            frozenset({"small"}),
        ),
        (
            "tests/test_links_a.py::test_bare",
            "tests/test_links_a.py",
            frozenset({"parametrize"}),
        ),
        ("tests/test_scanner.py::test_bare", "tests/test_scanner.py", frozenset()),
    ]

    assert unsized(tests, [_PARSING]) == ["tests/test_links_a.py::test_bare"]


@pytest.mark.medium
def test_the_command_prints_source_files_and_reports_problems(tmp_path: Path) -> None:
    registry = tmp_path / "registry.toml"
    registry.write_text(_ENTRY, encoding="utf-8")
    listing = "src/pkg/links.py\nsrc/pkg/text/a.py\ntests/test_links_a.py\nREADME.md\n"
    out = io.StringIO()

    status = main(
        ["--source-files", "--registry", str(registry)], io.StringIO(listing), out
    )

    assert (status, out.getvalue()) == (0, "src/pkg/links.py\nsrc/pkg/text/a.py\n")
    out = io.StringIO()
    status = main(["--check", "--registry", str(registry)], io.StringIO("x\n"), out)
    assert status == 1
    assert "matches no file" in out.getvalue()


@pytest.mark.medium
def test_the_command_reports_a_malformed_list_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry = tmp_path / "registry.toml"
    registry.write_text("[[subsystem]]\nname = 'x'\n", encoding="utf-8")

    with pytest.raises(SystemExit) as exit_info:
        main(["--check", "--registry", str(registry)], io.StringIO(""), io.StringIO())

    assert exit_info.value.code == 2
    assert f"{registry}: " in capsys.readouterr().err


@pytest.mark.medium
def test_the_repositorys_list_is_sound() -> None:
    files = subprocess.run(
        ["git", "ls-files"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    subsystems = parse((_REPO_ROOT / REGISTRY).read_text(encoding="utf-8"))

    assert problems(subsystems, files) == []


#: Load the plugin under test and leave out the plugins whose state the inner
#: run would nest, as tests/test_large_tests.py does: playwright's soft
#: assertion scope cannot nest, and the inner runs need no event loop or
#: random order.
_PLUGIN = (
    "-p",
    "tests.fixtures.migrated_subsystems",
    "-p",
    "no:playwright",
    "-p",
    "no:asyncio",
    "-p",
    "no:randomly",
)

_INI = """
[pytest]
markers =
    small: s
    medium: m
    large: l
    browser: b
"""


@pytest.fixture
def migrated_root(pytester: pytest.Pytester) -> pytest.Pytester:
    """A pytester root whose list names ``tests/test_links_*.py`` as migrated."""
    pytester.makefile(".ini", pytest=_INI)
    pytester.mkdir("tests")
    (pytester.path / REGISTRY).write_text(
        textwrap.dedent(
            """
            [[subsystem]]
            name = "parsing"
            issue = 1
            source = ["tests/test_links_a.py"]
            tests = ["tests/test_links_*.py"]
            """
        ),
        encoding="utf-8",
    )
    return pytester


@pytest.mark.medium
def test_collection_fails_on_a_migrated_test_without_a_size(
    migrated_root: pytest.Pytester,
) -> None:
    (migrated_root.path / "tests" / "test_links_a.py").write_text(
        "import pytest\n\n"
        "@pytest.mark.small\ndef test_sized():\n    pass\n\n"
        "def test_bare():\n    pass\n",
        encoding="utf-8",
    )
    (migrated_root.path / "tests" / "test_other.py").write_text(
        "def test_unmigrated():\n    pass\n", encoding="utf-8"
    )

    result = migrated_root.runpytest(*_PLUGIN)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*no size marker*tests/test_links_a.py::test_bare"])
    assert "test_unmigrated" not in result.stderr.str()


@pytest.mark.medium
def test_a_sized_migrated_file_runs(migrated_root: pytest.Pytester) -> None:
    (migrated_root.path / "tests" / "test_links_a.py").write_text(
        "import pytest\n\npytestmark = pytest.mark.medium\n\n"
        "def test_sized_by_module():\n    pass\n",
        encoding="utf-8",
    )

    result = migrated_root.runpytest(*_PLUGIN)

    result.assert_outcomes(passed=1)


@pytest.mark.medium
def test_a_malformed_list_fails_collection(migrated_root: pytest.Pytester) -> None:
    (migrated_root.path / REGISTRY).write_text("[[subsystem]\n", encoding="utf-8")
    (migrated_root.path / "tests" / "test_links_a.py").write_text(
        "def test_x():\n    pass\n", encoding="utf-8"
    )

    result = migrated_root.runpytest(*_PLUGIN)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*migrated_subsystems.toml: not valid TOML*"])
