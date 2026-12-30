#!/usr/bin/env bash
# Check that the pinned PyPI publisher accepts the built distributions.
#
# Usage: scripts/check_publishable.sh <directory with the wheel and sdist>
#
# The metadata version hatchling emits and the twine that the pinned
# gh-action-pypi-publish bundles are one invariant across two files (#479):
# hatchling 1.32 began emitting Metadata-Version 2.5 before the publisher's
# twine knew it, and the first signal was a failed release.  The twine version
# is read out of the pinned publisher, never named here, so it cannot drift
# from the pin (#2259).  CI runs this on every pull request, and
# build-release.yml runs it on the files a release uploads.
set -euo pipefail

DIST="${1:?usage: check_publishable.sh <dist directory>}"

SHA=$(grep -oE 'pypa/gh-action-pypi-publish@[0-9a-f]{40}' \
  .github/workflows/release.yml | head -1 | cut -d@ -f2 || true)
[[ -n "$SHA" ]] \
  || { echo "::error::no pinned gh-action-pypi-publish SHA in release.yml"; exit 1; }

runtime=$(curl -fsSL --proto '=https' --tlsv1.2 --retry 3 \
  "https://raw.githubusercontent.com/pypa/gh-action-pypi-publish/${SHA}/requirements/runtime.txt")
# The file is hash-pinned: keep only the `name==version` token.
TWINE=$(grep -oE '^twine==[^[:space:];\\]+' <<<"$runtime" || true)
PACKAGING=$(grep -oE '^packaging==[^[:space:];\\]+' <<<"$runtime" || true)
[[ -n "$TWINE" && -n "$PACKAGING" ]] \
  || { echo "::error::no twine/packaging pin in the publisher's runtime.txt at $SHA"; exit 1; }
echo "publisher $SHA bundles $TWINE / $PACKAGING"

uv run --no-project --with "$TWINE" --with "$PACKAGING" twine check "$DIST"/*
