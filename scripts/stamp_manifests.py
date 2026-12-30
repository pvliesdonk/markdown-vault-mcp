#!/usr/bin/env python3
"""Stamp a release version into what knope cannot stamp.

Successor of the PSR-era ``scripts/bump_manifests.py``, which the Phase-2
swap deleted together with python-semantic-release
(fastmcp-server-template#406).  knope's ``prepare-release`` workflow
(knope.toml) invokes this script as a Command step with the computed
``$version`` after ``PrepareRelease`` has bumped each ``pyproject.toml`` —
knope's only ``versioned_files``.  This script never touches their versions.
``distributions.toml`` says which distributions there are.

Three stamping tiers:

- The exact pins between the distributions move on EVERY release, rc
  included, in the canonical spelling described next.  knope cannot update a
  requirement in a ``pyproject.toml``, and ``uv lock`` does not report a stale
  one between members of a workspace, so this script refuses a requirement it
  cannot pin (docs/design/reference/python-packaging-boundaries.md).
- ``uv.lock``'s entry for each distribution moves on EVERY release, rc
  included, in the **PEP 440 canonical spelling** (``-rc.N`` becomes
  ``rcN``).  It is stamped here rather than as a knope versioned file because uv rewrites
  the entry to canonical form on any re-lock, while knope requires its
  versioned files to agree with pyproject.toml's SemVer spelling — a
  re-lock during an rc window would otherwise break every later
  ``PrepareRelease``.  Stamping canonical from the start means a re-lock
  changes nothing.
- The install-channel manifests are stable-only, per the per-surface
  resolvability rule (release-vision D12): ``server.json`` and the Claude
  Code plugin pair ARE the entries the MCP registry and the marketplace
  publish, and both of those surfaces are rolling pointers cut for stable
  releases alone, so a pre-release version leaves them at the last
  published stable.  rc wheels do reach PyPI — that is what keeps a
  candidate's .mcpb bundle installable — but a catalog entry pointing at a
  candidate would hand one to everyone browsing, which is a different
  question from whether the pin resolves.

Fail-loud and atomic (the markdown-vault-mcp#1083 lesson): an expected pin
that cannot be found and stamped exits non-zero naming the file and the
pattern — never warn-and-continue — and every rewrite goes through a
temp-file-plus-rename in the target's directory, so a failure part-way
leaves no half-written manifest behind.

To stamp another file on stable releases, give it a function in
``_MANIFEST_STAMPERS`` and list it in ``distributions.toml``.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

# For the tests, which import `scripts.stamp_manifests`; a run as a script has
# this directory on the path already.  Last, so that nothing here hides an
# installed module.
sys.path.append(str(Path(__file__).resolve().parent))
from distributions import (  # type: ignore[import-not-found]
    Distribution,
    ListError,
    load,
    normalized,
    requirements_within,
)

if TYPE_CHECKING:
    from collections.abc import Callable


class StampError(RuntimeError):
    """A required pin was missing or unstampable — the release must refuse."""


# The only two shapes the release flow emits: knope's `X.Y.Z`, and
# `X.Y.Z-rc.N` from `--prerelease-label rc` (release-prepare.yml).
_RELEASE_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?")


def _release_version(raw: str) -> str:
    """Return *raw* if it is a release version this flow emits, else refuse.

    The value is written into uv.lock and every published manifest, so a
    malformed invocation must stop before anything is rewritten (#694).  The
    result is rebuilt from the matched digits rather than passed through.
    """
    match = _RELEASE_VERSION.fullmatch(raw)
    if match is None:
        raise StampError(
            f"version {raw!r} is neither X.Y.Z nor X.Y.Z-rc.N — "
            "the only shapes the release flow emits"
        )
    major, minor, patch, rc = match.groups()
    return f"{major}.{minor}.{patch}" + (f"-rc.{rc}" if rc is not None else "")


def _load(path: Path) -> Any:
    if not path.is_file():
        raise StampError(f"{path}: not found — run from the repository root")
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _within_cwd(path: str | os.PathLike[str]) -> str:
    """*path* canonicalised, refusing one outside the working directory (#694).

    Every path this script touches lives in the checkout it runs from, so a
    path that resolves elsewhere (``..``, an absolute path, a symlink) is a
    broken or hostile invocation.  The realpath-then-prefix shape is the one
    SonarCloud's path-injection rules recognise.
    """
    resolved = os.path.realpath(path)
    base_dir = os.path.realpath(os.getcwd())  # noqa: PTH109 - the shape Sonar reads
    if resolved != base_dir and not resolved.startswith(base_dir + os.sep):
        raise StampError(f"path {path!r} is outside the working directory")
    return resolved


def _replace_atomically(path: Path, text: str) -> Path:
    """Replace *path*'s content with *text* atomically; return the path.

    The temp file is created in the target's own directory so the final
    ``rename`` is atomic on the same filesystem.  The text is written through
    an open handle rather than passed to ``Path.write_text``: SonarCloud reads
    every argument of that call as a path, so the file's own edited content
    counted as a path injection there, while the path itself stays checked
    here (#694).
    """
    path = Path(_within_cwd(path))
    tmp = path.parent / f".{path.name}.stamp-tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:  # noqa: PTH123 - see above
            fh.write(text)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return path


def _dump(path: Path, data: Any) -> None:
    """Write JSON atomically, in the byte format the toolchain expects.

    ``indent=2, ensure_ascii=False`` plus a trailing newline matches
    ``scripts/gen_config_surface.py``'s asserted format.
    """
    _replace_atomically(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _is_prerelease(version: str) -> bool:
    """Return True unless ``version`` is a plain stable ``X.Y.Z``.

    Deliberately conservative, exactly like the PSR-era bumper: anything that
    is not a plain three-component release keeps the published-manifest pins
    at the last published stable, so the rolling catalog entries never
    advertise a candidate.
    """
    return re.fullmatch(r"\d+\.\d+\.\d+", version) is None


def _pep440_canonical(version: str) -> str:
    """Return knope's SemVer spelling in PEP 440 canonical form.

    The release flow produces exactly two shapes: ``X.Y.Z`` (already
    canonical) and ``X.Y.Z-rc.N``, whose canonical spelling is
    ``X.Y.ZrcN``.  Anything else passes through unchanged — uv would
    canonicalize it on the next re-lock, and the stamp must not invent a
    normalization of its own beyond the shapes the flow can emit.
    """
    return re.sub(r"-rc\.(\d+)$", r"rc\1", version)


def _pinned(requirement: str, version: str) -> str:
    """Return *requirement* with its exact pin moved to *version*.

    Raises:
        StampError: The requirement is not a single exact pin, so a release
            would leave it open to another version.
    """
    pinned, n = re.subn(
        r"^([^=<>!~;]+==\s*)[^=*\s,;]+(?=\s*(?:;|$))", rf"\g<1>{version}", requirement
    )
    if n == 0:
        raise StampError(f"requirement {requirement!r} is not an exact '==' pin")
    return pinned


def _stamp_pins(distributions: list[Distribution], version: str) -> list[Path]:
    """Pin the distributions to each other at *version*, on every release.

    Every file is worked out before the first one is written.
    """
    canonical = _pep440_canonical(version)
    changed: list[tuple[Path, str]] = []
    for distribution in distributions:
        found = requirements_within(distribution, distributions)
        text = distribution.project.read_text(encoding="utf-8")
        for requirement in {r for group in found.values() for r in group}:
            pinned = _pinned(requirement, canonical)
            spelled = [q for q in "\"'" if f"{q}{requirement}{q}" in text]
            if not spelled:
                raise StampError(
                    f"{distribution.project}: requirement {requirement!r} is "
                    "written with escapes; write it out to have it stamped"
                )
            for q in spelled:
                text = text.replace(f"{q}{requirement}{q}", f"{q}{pinned}{q}")
        if found:
            changed.append((distribution.project, text))
    for path, text in changed:
        _replace_atomically(path, text)
        print(f"stamp_manifests: {path} pins -> {canonical}")
    return [path for path, _ in changed]


def _stamp_uv_lock(distributions: list[Distribution], version: str) -> list[Path]:
    """Stamp ``uv.lock``'s entry for each distribution, on every release.

    An entry is located by the PEP 503-normalized distribution name and
    rewritten to the PEP 440 canonical spelling of ``version``, whatever
    spelling (SemVer or canonical) it currently carries — so a legacy-spelled
    entry is simply restamped, and a later ``uv lock`` run rewrites nothing.
    A lockfile without the entry is broken and refuses the run.
    """
    path = Path("uv.lock")
    if not path.is_file():
        raise StampError(f"{path}: not found — run from the repository root")
    text = path.read_text(encoding="utf-8")
    canonical = _pep440_canonical(version)
    for distribution in distributions:
        name = normalized(distribution.name)
        text, n = re.subn(
            rf'(name = "{re.escape(name)}"\nversion = ")[^"]+(")',
            rf"\g<1>{canonical}\g<2>",
            text,
        )
        if n == 0:
            raise StampError(
                f"{path}: no 'name = \"{name}\"' entry with a version line to stamp"
            )
    path = _replace_atomically(path, text)
    print(f"stamp_manifests: uv.lock -> {canonical} (PEP 440 canonical)")
    return [path]


def _stamp_server_json(path: Path, version: str) -> None:
    """Stamp ``server.json``: top-level version, PyPI versions, OCI tag.

    Every expected pin must stamp or the whole run refuses: a missing
    ``packages`` array, a non-object package entry, or an OCI identifier
    without a ``:v<tag>`` suffix is a broken manifest, not a skippable one.
    """
    server = _load(path)
    if not isinstance(server, dict):
        raise StampError(f"{path}: top level must be a JSON object")
    server["version"] = version
    packages = server.get("packages")
    if not isinstance(packages, list):
        raise StampError(f"{path}: 'packages' must be a JSON array")
    for i, pkg in enumerate(packages):
        if not isinstance(pkg, dict):
            raise StampError(f"{path}: packages[{i}] must be a JSON object")
        if pkg.get("registryType") == "pypi":
            pkg["version"] = version
        elif pkg.get("registryType") == "oci":
            identifier = pkg.get("identifier") or ""
            new_id, n = re.subn(r":v[^:]+$", f":v{version}", identifier)
            if n == 0:
                raise StampError(
                    f"{path}: OCI identifier {identifier!r} has no "
                    "':v<tag>' suffix to stamp"
                )
            pkg["identifier"] = new_id
    _dump(path, server)


def _stamp_plugin_json(path: Path, version: str) -> None:
    """Stamp the ``version`` of the Claude Code plugin."""
    manifest = _load(path)
    if not isinstance(manifest, dict) or "version" not in manifest:
        raise StampError(f"{path}: no top-level 'version' field to stamp")
    manifest["version"] = version
    _dump(path, manifest)


def _stamp_mcp_json(path: Path, version: str) -> None:
    """Stamp the ``--from`` pin with which the plugin launches the server.

    An ``.mcp.json`` without a single ``--from pkg==version`` pin is a broken
    manifest and refuses the run.
    """
    mcp = _load(path)
    if not isinstance(mcp, dict):
        raise StampError(f"{path}: top level must be a JSON object")
    pins = 0
    for server in mcp.values():
        if not isinstance(server, dict):
            continue
        args = server.get("args", [])
        for i, arg in enumerate(args):
            if arg == "--from" and i + 1 < len(args) and "==" in args[i + 1]:
                spec = args[i + 1].split("==", 1)[0]
                args[i + 1] = f"{spec}=={version}"
                pins += 1
    if pins == 0:
        raise StampError(f"{path}: no '--from <pkg>==<version>' pin found to stamp")
    _dump(path, mcp)


_MANIFEST_STAMPERS: dict[str, Callable[[Path, str], None]] = {
    "server.json": _stamp_server_json,
    ".claude-plugin/plugin/.claude-plugin/plugin.json": _stamp_plugin_json,
    ".claude-plugin/plugin/.mcp.json": _stamp_mcp_json,
}


def _listed_manifests(distributions: list[Distribution]) -> list[Path]:
    """Return every listed manifest, refusing one that nothing here can stamp."""
    manifests = [m for d in distributions for m in d.manifests]
    for manifest in manifests:
        if manifest.as_posix() not in _MANIFEST_STAMPERS:
            raise StampError(f"{manifest}: listed, but no function here stamps it")
    return manifests


def _git_stage(paths: list[Path]) -> None:
    """Stage the stamped files so knope's follow-up commit picks them up.

    ``-f`` because ``.gitignore``'s any-depth ``.mcp.json`` pattern also
    matches the *tracked* plugin manifest; forcing an explicit path list is
    safe and keeps the stage from refusing on a fresh clone.
    """
    if not paths:
        return
    subprocess.run(
        ["git", "add", "-f", "--", *[str(p) for p in paths]],
        check=True,
    )


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not argv[1]:
        print(
            "usage: stamp_manifests.py <version> "
            "(knope passes $version from PrepareRelease)",
            file=sys.stderr,
        )
        return 1
    version = _release_version(argv[1])

    # Pins and uv.lock follow each pyproject.toml, not a published manifest,
    # so they move on EVERY release — before the pre-release skip below.
    distributions = load()
    manifests = _listed_manifests(distributions)
    stamped = _stamp_pins(distributions, version)
    stamped += _stamp_uv_lock(distributions, version)

    if _is_prerelease(version):
        # The MCP registry and the marketplace publish for stable releases
        # only, so the manifests that ARE those entries stay at the last
        # published stable; the next stable release re-stamps them.
        print(
            f"stamp_manifests: {version} is a pre-release — "
            "manifests left at the last published stable"
        )
        _git_stage(stamped)
        return 0

    for manifest in manifests:
        _MANIFEST_STAMPERS[manifest.as_posix()](manifest, version)
        print(f"stamp_manifests: {manifest} -> {version}")
        stamped.append(manifest)
    _git_stage(stamped)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except (StampError, ListError) as exc:
        print(f"stamp_manifests: REFUSING to stamp: {exc}", file=sys.stderr)
        sys.exit(1)
