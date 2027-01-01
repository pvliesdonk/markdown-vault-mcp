"""Assert an unpacked plugin zip is loadable and self-contained.

Run by the `build-plugin-zip` composite action against a freshly unzipped
copy of the artifact it just packed, so the assertions read the bytes that
will actually ship rather than the staging tree that produced them.

The checks that matter are the last ones.  A `--from` pin that survived the
repin, or a vendored wheel that nothing names, leaves a version to come from
PyPI, which installs fine from a stable tag and fails on every rc and edge
build — the exact class of failure this asset exists to remove, and one that
no structural check on the archive would otherwise catch.
"""

from __future__ import annotations

import itertools
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from vendor import VendorError, inside, servers_of, within_cwd

PLUGIN_ROOT_VAR = "${CLAUDE_PLUGIN_ROOT}/wheels/"


class VerifyError(RuntimeError):
    """An artifact that must not ship."""


def launch_specs(mcp: dict) -> list[str]:
    """Return the `--from` spec, then each `--with` spec."""
    specs: dict[str, list[str]] = {"--from": [], "--with": []}
    for server in servers_of(mcp).values():
        if not isinstance(server, dict):
            continue
        args = server.get("args", [])
        for flag, value in itertools.pairwise(args):
            if flag in specs:
                specs[flag].append(value)
    if len(specs["--from"]) != 1:
        raise VerifyError(
            ".mcp.json: expected exactly one '--from' spec, "
            f"found {len(specs['--from'])}"
        )
    return specs["--from"] + specs["--with"]


def vendored_wheel(root: pathlib.Path, spec: str) -> pathlib.Path:
    """Return the wheel in the archive that the launch spec *spec* names."""
    if not spec.startswith(PLUGIN_ROOT_VAR):
        raise VerifyError(f"not pinned to a vendored wheel: {spec}")
    # Strip the leading ${CLAUDE_PLUGIN_ROOT}/ and any trailing [extras].
    rel = spec[len("${CLAUDE_PLUGIN_ROOT}/") :].split("[", 1)[0]
    # The path comes from the archive itself: it must name a wheel inside
    # the archive's wheels/ directory, not a file `..` or a link reaches (#694).
    try:
        target = inside(root / "wheels", root / rel)
    except VendorError as exc:
        raise VerifyError(f".mcp.json names {rel}, outside the archive") from exc
    if target.suffix != ".whl" or not target.is_file():
        raise VerifyError(f".mcp.json names {rel}, not a wheel in the archive")
    return target


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        raise VerifyError(f"usage: {argv[0]} <unpacked-dir> <version>")
    try:
        root = pathlib.Path(within_cwd(argv[1]))
    except VendorError as exc:
        raise VerifyError(str(exc)) from exc
    version = argv[2]

    # `.claude-plugin/plugin.json` at the archive root is what makes the zip
    # loadable at all — by `claude --plugin-url`, by `--plugin-dir`, and by a
    # marketplace `archive` source.
    manifest_path = root / ".claude-plugin" / "plugin.json"
    if not manifest_path.is_file():
        raise VerifyError(".claude-plugin/plugin.json missing from the archive root")
    mcp_path = root / ".mcp.json"
    if not mcp_path.is_file():
        raise VerifyError(".mcp.json missing from the archive")

    packed = json.loads(manifest_path.read_text(encoding="utf-8")).get("version")
    if packed != version:
        raise VerifyError(f"plugin.json version {packed!r} != {version!r}")

    specs = launch_specs(json.loads(mcp_path.read_text(encoding="utf-8")))
    launched = [vendored_wheel(root, spec) for spec in specs]
    unused = {w.resolve() for w in (root / "wheels").glob("*.whl")} - set(launched)
    if unused:
        raise VerifyError(f"nothing launches {sorted(w.name for w in unused)}")

    names = ", ".join(wheel.name for wheel in launched)
    print(f"verify: plugin {packed} launches from {names}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except VerifyError as exc:
        print(f"verify: REFUSING to publish: {exc}", file=sys.stderr)
        sys.exit(1)
