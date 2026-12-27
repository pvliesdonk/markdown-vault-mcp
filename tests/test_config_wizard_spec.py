"""Drift cross-check + schema validity for the docs config-wizard spec.

The wizard's env-var knowledge lives in
``docs/javascripts/config-wizard/wizard-spec.json``. This module enumerates the
canonical env-var inventory the codebase actually reads and enforces two-way
containment so the spec cannot silently drift from the configuration surface
(see the design spec
``docs/superpowers/specs/2026-06-16-config-generator-design.md``).

The inventory is every ``MARKDOWN_VAULT_MCP_*`` (and known-bare) env read across
the ``markdown_vault_mcp`` package.

The extractor recognizes three read forms: the ``env``/``env_int``/``env_float``
/``opt_int`` helper family (alias-resolved per file), full-literal
``os.environ.get("MARKDOWN_VAULT_MCP_X")``, and prefix f-strings
``os.environ.get(f"{_ENV_PREFIX}_X")``.
"""

from __future__ import annotations

import ast
import functools
import json
import re
from pathlib import Path

import pytest

import markdown_vault_mcp

PREFIX = "MARKDOWN_VAULT_MCP"

# Base names of the env-reading helpers (config_sections/_helpers.py). Files may
# import them directly or aliased (the extractor resolves aliases per file);
# config.py now imports ``env`` without an alias (#767).
_HELPER_BASENAMES = {"env", "env_int", "env_float", "opt_int", "env_weight_map"}

# Local names that stand in for the env prefix inside f-strings such as
# ``os.environ.get(f"{_ENV_PREFIX}_HTTP_PATH")``.
_PREFIX_NAMES = {"_ENV_PREFIX", "ENV_PREFIX", "PREFIX", "_PREFIX", "prefix"}

# Known bare (unprefixed) ecosystem-standard names read via os.environ.
_BARE_NAMES = {
    "OLLAMA_HOST",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_EMBEDDING_MODEL",
    "VOYAGE_API_KEY",
}

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = REPO_ROOT / "docs/javascripts/config-wizard/wizard-spec.json"
GENERATORS_JS_PATH = REPO_ROOT / "docs/javascripts/config-wizard/generators.js"

# Env-var names hardcoded in generators.js that are NOT part of the config
# inventory: FASTMCP_HOME is injected into the Docker container's environment to
# point FastMCP's state at the mounted volume; it is owned by FastMCP, not read
# by any config code here.
GENERATOR_INJECTED = {"FASTMCP_HOME"}


def _package_source_files() -> list[Path]:
    """All Python source files in the ``markdown_vault_mcp`` package."""
    pkg_dir = Path(markdown_vault_mcp.__file__).parent
    return sorted(pkg_dir.rglob("*.py"))


def _helper_alias_map(tree: ast.AST) -> dict[str, str]:
    """Map each locally-bound name to its helper base name for this source.

    Handles ``from ... import env`` (binds ``env``) and
    ``from ... import env as _env`` (binds ``_env``). Imports inside function
    bodies are included (``ast.walk`` is exhaustive).
    """
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in _HELPER_BASENAMES:
                    aliases[alias.asname or alias.name] = alias.name
    return aliases


def _string_arg(node: ast.expr) -> str | None:
    """Return the value of a string-constant node, else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _resolve_fstring_env(node: ast.JoinedStr) -> str | None:
    """Reconstruct ``f"{_ENV_PREFIX}_SUFFIX"`` -> ``MARKDOWN_VAULT_MCP_SUFFIX``.

    Returns None if any interpolation is not a recognized prefix name (so the
    f-string cannot be resolved to a concrete env-var name statically).
    """
    parts: list[str] = []
    for value in node.values:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            parts.append(value.value)
        elif isinstance(value, ast.FormattedValue):
            inner = value.value
            if isinstance(inner, ast.Name) and inner.id in _PREFIX_NAMES:
                parts.append(PREFIX)
            else:
                return None
        else:
            return None
    result = "".join(parts)
    return result if result.startswith(PREFIX) else None


def extract_env_vars_from_source(source: str) -> set[str]:
    """Extract env-var names referenced in a Python source string.

    Recognizes the ``env``/``env_int``/``env_float``/``opt_int`` helper family
    (alias-resolved; prefixed -> ``MARKDOWN_VAULT_MCP_SUFFIX``), full-literal
    ``os.environ.get("NAME")``, and prefix f-strings
    ``os.environ.get(f"{_ENV_PREFIX}_SUFFIX")``.
    """
    tree = ast.parse(source)
    helper_names = set(_helper_alias_map(tree))
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        # env(prefix, "SUFFIX", ...) family (alias-resolved).
        if (
            isinstance(func, ast.Name)
            and func.id in helper_names
            and len(node.args) >= 2
        ):
            suffix = _string_arg(node.args[1])
            if suffix is not None:
                found.add(f"{PREFIX}_{suffix}")
        # os.environ.get("NAME") / os.environ.get(f"{_ENV_PREFIX}_X").
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "get"
            and isinstance(func.value, ast.Attribute)
            and func.value.attr == "environ"
            and node.args
        ):
            target = node.args[0]
            lit = _string_arg(target)
            if lit is not None:
                found.add(lit)
            elif isinstance(target, ast.JoinedStr):
                resolved = _resolve_fstring_env(target)
                if resolved is not None:
                    found.add(resolved)
    return found


def _filter_config_vars(names: set[str]) -> set[str]:
    """Keep only prefixed or known-bare names (drop unrelated env reads)."""
    return {n for n in names if n.startswith(PREFIX) or n in _BARE_NAMES}


@functools.cache
def inventory() -> frozenset[str]:
    """The env vars the package reads; parsed once, as every test needs it."""
    out: set[str] = set()
    for path in _package_source_files():
        out |= extract_env_vars_from_source(path.read_text(encoding="utf-8"))
    return frozenset(_filter_config_vars(out))


def load_spec() -> dict:
    return json.loads(SPEC_PATH.read_text(encoding="utf-8"))


def spec_emitted_vars(spec: dict) -> set[str]:
    """All env vars the spec can emit: question ``var``s + option ``emit`` maps."""
    out: set[str] = set()
    for q in spec["questions"]:
        if "var" in q:
            out.add(q["var"])
        for opt in q.get("options", []):
            out.update(opt.get("emit", {}).keys())
    return out


# Canonical inventory vars deliberately NOT surfaced as wizard questions.
# Each entry MUST stay a real inventory var (a test asserts no stale entries).
NOT_IN_WIZARD = {
    # Outbound CLI client settings do not configure the deployed server.
    f"{PREFIX}_SERVER_URL": "outbound CLI endpoint, not the server's listening address",
    f"{PREFIX}_CLIENT_CONFIG": "local CLI profile location, not a deployment setting",
    f"{PREFIX}_CLIENT_TOKEN": "outbound CLI credential, separate from server authentication",
    # Transport/host/port are implied by the deployment target and the Docker
    # image CMD; the wizard never emits them as env vars.
    f"{PREFIX}_TRANSPORT": "implied by deployment target / image CMD",
    f"{PREFIX}_HOST": "bind host fixed per deployment (0.0.0.0 in Docker)",
    f"{PREFIX}_PORT": "default 8000; deployment-fixed",
    # Development-only debugger knobs, read by _debug.maybe_start_debugpy since
    # #2335; they do nothing unless the image was built with DEBUG=true, so
    # config-presentation.yml documents them without a wizard control.
    f"{PREFIX}_DEBUG_PORT": "development-only; needs a DEBUG=true image build",
    f"{PREFIX}_DEBUG_WAIT": "development-only; needs a DEBUG=true image build",
    # Upstream ServerConfig explicit auth-mode override; the wizard derives auth
    # from credential presence (BEARER_TOKEN / OIDC_*), not an explicit selector,
    # and AUTH_MODE is undocumented in this project's configuration surface.
    f"{PREFIX}_AUTH_MODE": "upstream explicit auth-mode override; wizard derives from credentials",
    # Bare OPENAI_* fallbacks -- the wizard emits the prefixed forms instead.
    "OPENAI_BASE_URL": "bare fallback; wizard emits MARKDOWN_VAULT_MCP_OPENAI_BASE_URL",
    "OPENAI_EMBEDDING_MODEL": "bare fallback; wizard emits MARKDOWN_VAULT_MCP_OPENAI_EMBEDDING_MODEL",
    # Deprecated alias / auto-computed / alternate auth mode.
    f"{PREFIX}_EVENT_STORE_URL": "deprecated alias for KV_STORE_URL",
    f"{PREFIX}_EMBED_CONTEXT": "deprecated alias; wizard emits EMBED_INPUT",
    f"{PREFIX}_EXCLUDE": "deprecated alias; wizard emits INDEX_EXCLUDE",
    f"{PREFIX}_APP_DOMAIN": "optional override; auto-computed from BASE_URL when unset",
    f"{PREFIX}_BEARER_TOKENS_FILE": "multi-token file auth; wizard covers single BEARER_TOKEN",
    f"{PREFIX}_BEARER_DEFAULT_SUBJECT": "multi-token file auth; wizard covers single BEARER_TOKEN",
}


# --------------------------------------------------------------------------- #
# Extractor tests
# --------------------------------------------------------------------------- #
@pytest.mark.small
@pytest.mark.parametrize(
    ("source", "found"),
    [
        ('from x import env\nenv(p, "GIT_TOKEN")', {f"{PREFIX}_GIT_TOKEN"}),
        ('from x import env_int as _i\n_i(p, "PORT", 1)', {f"{PREFIX}_PORT"}),
        ('env(p, "NOT_THE_HELPER")', set()),
        ('os.environ.get("OLLAMA_HOST")', {"OLLAMA_HOST"}),
        ('os.environ.get(f"{_ENV_PREFIX}_HTTP_PATH")', {f"{PREFIX}_HTTP_PATH"}),
        ('os.environ.get(f"{other}_HTTP_PATH")', set()),
    ],
    ids=["helper", "aliased", "unimported", "literal", "f-string", "unresolvable"],
)
def test_extractor_finds_each_form_of_env_read(source: str, found: set[str]) -> None:
    assert extract_env_vars_from_source(source) == found


# --------------------------------------------------------------------------- #
# Drift cross-check tests (two-way containment)
# --------------------------------------------------------------------------- #
@pytest.mark.medium
def test_every_emitted_var_exists_in_inventory() -> None:
    """Spec emits only vars that real config code reads (catches typos/removals)."""
    unknown = spec_emitted_vars(load_spec()) - inventory()
    assert not unknown, (
        f"spec emits vars not found in code inventory: {sorted(unknown)}"
    )


@pytest.mark.medium
def test_every_inventory_var_is_wired_or_allowlisted() -> None:
    """Adding a config var without wiring the wizard fails here."""
    emitted = spec_emitted_vars(load_spec())
    uncovered = inventory() - emitted - set(NOT_IN_WIZARD)
    assert not uncovered, (
        "config vars are neither in the wizard nor on the NOT_IN_WIZARD "
        f"allowlist: {sorted(uncovered)}"
    )


@pytest.mark.medium
def test_not_in_wizard_allowlist_has_no_stale_entries() -> None:
    """Allowlist entries must remain real inventory vars."""
    stale = set(NOT_IN_WIZARD) - inventory()
    assert not stale, (
        f"NOT_IN_WIZARD references vars no longer in code: {sorted(stale)}"
    )


@pytest.mark.medium
def test_generators_js_vars_are_known() -> None:
    """Env-var names hardcoded in generators.js must be real config vars.

    Extends the drift guarantee to the output generators: a typo'd or renamed
    container-path key (or a stale FASTMCP_HOME) fails here.
    """
    source = GENERATORS_JS_PATH.read_text(encoding="utf-8")
    tokens = set(re.findall(r"\b(?:MARKDOWN_VAULT_MCP|FASTMCP)_[A-Z_]+\b", source))
    known = inventory() | GENERATOR_INJECTED
    unknown = tokens - known
    assert not unknown, f"generators.js references unknown env vars: {sorted(unknown)}"
