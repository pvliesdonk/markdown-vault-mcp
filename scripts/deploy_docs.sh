#!/usr/bin/env bash
# deploy_docs: publish the documentation of a stable release with mike (#3196).
#
# release.yml runs this once the release can be installed.  It deploys the
# checked-out tree as the version's minor series (`X.Y`, titled `X.Y.Z`) and
# moves the `latest` alias, which the site opens by default, only when that
# series is not older than the one holding it.
#
# What the site already shows decides, never the tags: a tag exists before
# its release can be installed.  A series that already shows a newer patch is
# left alone, so finishing an older release late never takes it back.
#
# Usage: deploy_docs.sh X.Y.Z
#   Run it in a checkout of the release's tag, with the docs dependencies
#   installed and a git identity configured.
#
# Exits 1 with an ::error:: annotation after three failed attempts.
set -euo pipefail

version="${1:?usage: deploy_docs.sh X.Y.Z}"
if ! [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "::error::'${version}' is not a stable version; only a stable release has documentation of its own" >&2
  exit 1
fi
minor="${version%.*}"

mike() { uv run --no-sync --no-build mike "$@"; }

# True when $1 is the same version as $2 or a newer one.
not_older() {
  local candidate="$1" other="$2"
  [[ "$(printf '%s\n%s\n' "$candidate" "$other" | sort -V | tail -1)" == "$candidate" ]]
}

# deploy runs as an `if` condition, where bash suspends errexit: every step
# that can fail passes its failure on itself.
deploy() {
  local versions='[]' holder shown
  if git cat-file -e refs/heads/gh-pages:versions.json 2>/dev/null; then
    versions="$(git cat-file -p refs/heads/gh-pages:versions.json)" || return 1
  fi
  holder="$(jq -r 'map(select(.aliases | index("latest")))[0].version // ""' <<<"$versions")" || return 1
  shown="$(jq -r --arg minor "$minor" 'map(select(.version == $minor))[0].title // ""' <<<"$versions")" || return 1

  if [[ -n "$shown" ]] && ! not_older "$version" "$shown"; then
    echo "::notice::the documentation of ${minor} already shows ${shown}; ${version} leaves it alone"
    return 0
  fi
  if [[ -n "$holder" ]] && ! not_older "$minor" "$holder"; then
    mike deploy --push --title "$version" "$minor"
    return
  fi
  mike deploy --push --update-aliases --title "$version" "$minor" latest \
    && mike set-default --push latest
}

# Another deploy can push gh-pages first (docs.yml, release-notes-publish.yml).
# A rejected push starts again from the branch as it is then.
for _ in 1 2 3; do
  git fetch origin gh-pages || true
  if git rev-parse -q --verify refs/remotes/origin/gh-pages >/dev/null; then
    git update-ref refs/heads/gh-pages refs/remotes/origin/gh-pages
  fi
  if deploy; then
    exit 0
  fi
done
echo "::error::the documentation of ${version} was not deployed after 3 attempts" >&2
exit 1
