"""Only the engine and its runner run git, and nothing else launches a process (#1310).

One module builds that engine, and no other names it (#2749).
"""

from __future__ import annotations

import ast
import re

import pytest

from tests.fixtures.source_roots import source_modules

pytestmark = pytest.mark.small

_MODULES = source_modules()

# The two modules that run git: the engine, and the runner it is built on.
_RUNS_GIT = {
    "markdown_vault_core/git/_cli_engine.py",
    "markdown_vault_core/git/_run.py",
}

# The one module that may name the git command-line engine outside the
# engine's own: the place that builds it for a vault (#2749).
_BUILDS_THE_ENGINE = "markdown_vault_core/git/_engines.py"
_NAMES_ENGINE = "names the git command-line engine"

# Every module that may launch a process at all, and why.
_LAUNCHES = {
    **dict.fromkeys(_RUNS_GIT, "runs git"),
    "markdown_vault_core/managers/text_replace.py": "runs the regex worker in a Python interpreter",
}

# Modules that import ``subprocess`` and launch nothing, and why.
_NAMES_ONLY = {
    "markdown_vault_core/git/__init__.py": "re-exported: the suite patches git.subprocess.run",
    "markdown_vault_core/git/strategy.py": "raises and catches CalledProcessError for its callers",
    "markdown_vault_core/git/push_scheduler.py": "catches CalledProcessError from a push",
    "markdown_vault_core/managers/git_query.py": "catches SubprocessError from a history read",
    "markdown_vault_core/vault.py": "catches CalledProcessError from a head read",
}

# What a module that launches nothing may name on ``subprocess``.
_TYPES = {"CalledProcessError", "SubprocessError", "TimeoutExpired", "CompletedProcess"}

# What any module may import from the runner: nothing that takes a git argv.
_HELPERS = {
    "_build_askpass_env",
    "_find_git_root",
    "_is_ssh_remote",
    "_normalize_remote",
    "cleanup_git_env",
    "git_env",
    "literal_pathspec",
    "redact",
}

# Policy modules held to less than that: they find no repository either.
_STRICTER = {
    "markdown_vault_core/git/query.py": {"git_env", "cleanup_git_env"},
    "markdown_vault_core/git/conflict.py": set(),
    "markdown_vault_core/git/_engine.py": set(),
    "markdown_vault_core/git/_no_history.py": set(),
}

_RUNNER = "markdown_vault_core.git._run"
_ENGINE = "markdown_vault_core.git._cli_engine"
_OTHER_LAUNCHERS = {"system", "popen", "posix_spawn", "posix_spawnp", "startfile"}


def _other_launcher(node: ast.Attribute) -> bool:
    """Whether *node* names a way to launch a process that is not ``subprocess``."""
    attr = node.attr
    named = attr in _OTHER_LAUNCHERS or attr.startswith(
        ("exec", "spawn", "create_subprocess")
    )
    return (
        named
        and isinstance(node.value, ast.Name)
        and node.value.id in ("os", "asyncio")
    )


def _plain_import_findings(names: set[str]) -> list[str]:
    """Return what an ``import x`` statement brings in that it may not."""
    found: list[str] = []
    if "subprocess" in {name.split(".")[0] for name in names}:
        found.append("imports subprocess")
    if _RUNNER in names:
        found.append("imports the runner module")
    if any(name.split(".")[-1] == "_cli_engine" for name in names):
        found.append(_NAMES_ENGINE)
    return found


def _import_findings(node: ast.Import | ast.ImportFrom, allowed: set[str]) -> list[str]:
    """Return what an import statement brings in that only a named module may."""
    names = {alias.name for alias in node.names}
    if isinstance(node, ast.Import):
        return _plain_import_findings(names)
    found: list[str] = []
    if node.module == "subprocess":
        found.append("launches a process")
    if node.module == "markdown_vault_core.git" and "_run" in names:
        found.append("imports the runner module")
    if node.module == _RUNNER and not names <= allowed:
        found.append(f"imports a git runner: {sorted(names - allowed)}")
    if (node.module or "").split(".")[-1] == "_cli_engine":
        found.append(_NAMES_ENGINE)
        if names != {"GitCliEngine"}:
            found.append("imports the engine's own helpers")
    elif "_cli_engine" in names:
        found.append(_NAMES_ENGINE)
    return found


def _use_findings(node: ast.AST) -> list[str]:
    """Return what an expression does that only a named module may."""
    named = node.id if isinstance(node, ast.Name) else getattr(node, "attr", None)
    if named == "GitCliEngine":
        return [_NAMES_ENGINE]
    if isinstance(node, ast.Attribute):
        on_subprocess = (
            isinstance(node.value, ast.Name) and node.value.id == "subprocess"
        )
        if (on_subprocess and node.attr not in _TYPES) or _other_launcher(node):
            return ["launches a process"]
    elif isinstance(node, ast.List) and node.elts:
        first = node.elts[0]
        if isinstance(first, ast.Constant) and first.value == "git":
            return ["builds a git argv"]
    return []


def _findings(source: str, module: str) -> list[str]:
    """Return what *module*'s source does that only a named module may."""
    found: list[str] = []
    allowed = _STRICTER.get(module, _HELPERS)
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import | ast.ImportFrom):
            found += _import_findings(node, allowed)
        else:
            found += _use_findings(node)
    return sorted(set(found))


def _permitted(module: str) -> set[str]:
    """Return the findings *module* is allowed."""
    permitted: set[str] = set()
    if module in _LAUNCHES:
        permitted |= {"imports subprocess", "launches a process"}
    if module in _RUNS_GIT:
        permitted |= {"builds a git argv"}
    if module in _NAMES_ONLY:
        permitted |= {"imports subprocess"}
    if module == _BUILDS_THE_ENGINE:
        permitted |= {_NAMES_ENGINE}
    return permitted


def _imported_packages(source: str) -> set[str]:
    """Return the top-level packages *source* imports, wherever it does."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names.add(node.module or "")
    return {name.split(".")[0] for name in names}


@pytest.mark.parametrize("module", _MODULES)
def test_a_module_runs_git_only_if_it_is_the_engine_or_the_runner(module: str) -> None:
    """No module outside the allow-lists launches a process or takes a git argv."""
    source = _MODULES[module].read_text(encoding="utf-8")
    findings = _findings(source, module)
    if module in _RUNS_GIT:
        # The engine imports the runner's git functions; that is the point.
        findings = [f for f in findings if not f.startswith("imports a git runner")]
    assert set(findings) <= _permitted(module), (module, findings)


@pytest.mark.parametrize("module", [m for m in _MODULES if "/git/" in m])
def test_no_git_module_imports_the_server_framework(module: str) -> None:
    """Who a write is for is settled at the tool's edge, not read here (#1160).

    A request's identity read from the thread that records is not there (#1218).
    """
    source = _MODULES[module].read_text(encoding="utf-8")
    assert "fastmcp" not in _imported_packages(source), module


def test_the_scan_sees_each_way_of_importing_a_package() -> None:
    source = (
        "import a.b\nfrom c.d import e\nfrom . import f\ndef g():\n    import h as i\n"
    )
    assert _imported_packages(source) == {"a", "c", "h"}


def test_every_allowance_names_a_module_that_still_needs_it() -> None:
    """An allow-list entry for a module that no longer imports ``subprocess`` goes."""
    assert not set(_LAUNCHES) & set(_NAMES_ONLY)
    for module in (*_LAUNCHES, *_NAMES_ONLY):
        source = _MODULES[module].read_text(encoding="utf-8")
        assert "imports subprocess" in _findings(source, module), module
    for module in _STRICTER:
        assert module in _MODULES, module
    source = _MODULES[_BUILDS_THE_ENGINE].read_text(encoding="utf-8")
    assert _NAMES_ENGINE in _findings(source, _BUILDS_THE_ENGINE)


@pytest.mark.parametrize(
    ("source", "finding"),
    [
        ("import subprocess\n", "imports subprocess"),
        ("import subprocess\nsubprocess.run(['true'])\n", "launches a process"),
        ("import subprocess\nsubprocess.Popen('x')\n", "launches a process"),
        ("from subprocess import run\n", "launches a process"),
        ("import os\nos.system('git status')\n", "launches a process"),
        ("import os\nos.execvp('git', [])\n", "launches a process"),
        (
            "import asyncio\nasyncio.create_subprocess_exec('git')\n",
            "launches a process",
        ),
        ("argv = ['git', '-C', root, 'status']\n", "builds a git argv"),
        (f"from {_RUNNER} import run_git\n", "imports a git runner: ['run_git']"),
        (
            f"from {_RUNNER} import git_env, run_git_capturing\n",
            "imports a git runner: ['run_git_capturing']",
        ),
        (
            f"from {_RUNNER} import resolve_tracking_ref\n",
            "imports a git runner: ['resolve_tracking_ref']",
        ),
        (f"import {_RUNNER}\n", "imports the runner module"),
        (f"from {_ENGINE} import _plumb\n", "imports the engine's own helpers"),
        (f"from {_ENGINE} import GitCliEngine\n", _NAMES_ENGINE),
        (f"import {_ENGINE}\n", _NAMES_ENGINE),
        (f"import {_ENGINE} as cli\n", _NAMES_ENGINE),
        ("from markdown_vault_core.git import _cli_engine\n", _NAMES_ENGINE),
        ("from . import _cli_engine\n", _NAMES_ENGINE),
        ("from ._cli_engine import GitCliEngine\n", _NAMES_ENGINE),
        (
            f"if TYPE_CHECKING:\n    from {_ENGINE} import GitCliEngine\n",
            _NAMES_ENGINE,
        ),
        ("engine = GitCliEngine(root)\n", _NAMES_ENGINE),
        ("engine = module.GitCliEngine(root, env)\n", _NAMES_ENGINE),
        ("def f(engine: GitCliEngine) -> None: ...\n", _NAMES_ENGINE),
        ("from markdown_vault_core.git import _run\n", "imports the runner module"),
    ],
)
def test_the_scan_sees_each_way_of_running_git(source: str, finding: str) -> None:
    """The scan is not vacuous: each shape it is meant to catch, it catches."""
    assert finding in _findings(source, "markdown_vault_mcp/git/elsewhere.py")
    assert finding not in _permitted("markdown_vault_mcp/git/elsewhere.py")


def test_the_scan_holds_the_history_policy_to_less() -> None:
    """``query.py`` may not even find a repository; exception names pass anywhere."""
    source = f"from {_RUNNER} import _find_git_root\n"
    assert _findings(source, "markdown_vault_core/git/bootstrap.py") == []
    assert _findings(source, "markdown_vault_core/git/query.py") == [
        "imports a git runner: ['_find_git_root']"
    ]
    names = "import subprocess\ntry:\n    pass\nexcept subprocess.CalledProcessError:\n    pass\n"
    assert _findings(names, "markdown_vault_core/git/strategy.py") == [
        "imports subprocess"
    ]


def test_the_no_history_engine_runs_and_borrows_nothing() -> None:
    """The engine of a vault without version control needs no process and no runner."""
    module = "markdown_vault_core/git/_no_history.py"
    assert _findings(_MODULES[module].read_text(encoding="utf-8"), module) == []
    borrowed = f"from {_RUNNER} import git_env\n"
    assert _findings(borrowed, module) == ["imports a git runner: ['git_env']"]


def test_the_builder_may_not_take_the_engines_helpers() -> None:
    """The builder is allowed the engine's name, and nothing else from its module."""
    helper = f"from {_ENGINE} import GitCliEngine, _plumb\n"
    assert "imports the engine's own helpers" in _findings(helper, _BUILDS_THE_ENGINE)
    assert "imports the engine's own helpers" not in _permitted(_BUILDS_THE_ENGINE)


@pytest.mark.parametrize(
    "module",
    [
        "markdown_vault_core/git/strategy.py",
        "markdown_vault_core/git/push_scheduler.py",
    ],
)
def test_the_store_asks_the_engine_and_never_tests_the_root(module: str) -> None:
    """A vault in no history is the engine's to answer for, not a root of ``None``."""
    source = _MODULES[module].read_text(encoding="utf-8")
    assert re.findall(r"root is (?:not )?None|or repo_path\b", source) == []
