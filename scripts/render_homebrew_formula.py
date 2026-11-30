#!/usr/bin/env python3
"""Render the Homebrew formula from a stable release's built sdist."""

from __future__ import annotations

import argparse
import hashlib
import re
from pathlib import Path
from string import Template

TEMPLATE = (
    Path(__file__).resolve().parents[1] / "packaging/homebrew/markdown-vault-mcp.rb.in"
)


def main() -> None:
    """Validate the release and write its formula to the requested path."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="stable release version (X.Y.Z)")
    parser.add_argument("sdist", type=Path, help="built source distribution")
    parser.add_argument("output", type=Path, help="formula to write")
    args = parser.parse_args()
    if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", args.version) is None:
        parser.error("version must be a stable X.Y.Z release")
    filename = f"markdown_vault_mcp-{args.version}.tar.gz"
    if args.sdist.name != filename:
        parser.error(f"sdist must be named {filename}")
    if not args.sdist.is_file():
        parser.error(f"sdist not found: {args.sdist}")
    digest = hashlib.sha256(args.sdist.read_bytes()).hexdigest()
    url = f"https://files.pythonhosted.org/packages/source/m/markdown-vault-mcp/{filename}"
    try:
        formula = Template(TEMPLATE.read_text(encoding="utf-8")).substitute(
            URL=url, SHA256=digest
        )
    except (KeyError, ValueError) as exc:
        parser.error(f"invalid formula template: {exc}")
    if "${" in formula:
        parser.error("formula contains an unresolved placeholder")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(formula, encoding="utf-8")


if __name__ == "__main__":
    main()
