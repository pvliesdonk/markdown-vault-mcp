#!/usr/bin/env bash
# edge_commit: print the commit the rolling `edge` channel publishes (#2789).
#
# That commit is the newest one in REV's first-parent history whose `CI`
# workflow push run concluded success.  unstable.yml calls this once per
# run and builds what it prints, never the commit that triggered the run:
# CI runs on main are never cancelled and can finish out of order, so the
# triggering commit can be older than one already green.  Every run that
# starts later sees the same or a larger set of green runs, so it resolves
# the same commit or a newer one, and `edge` never moves backwards.
#
# Usage: edge_commit.sh REV [GREEN_SHA]
#   REV        the history to search, e.g. HEAD after checking out main,
#              or origin/main in a local clone.
#   GREEN_SHA  optional commit known to be green (the triggering run's
#              head_sha), added in case the runs listing lags behind.
#
# Environment: GH_REPO (owner/repo) and a token gh can use (GH_TOKEN).
# EDGE_SEARCH_DEPTH bounds the history walked (default 200 commits).
# Read-only: it lists workflow runs and walks local history.  Exits 1 with
# an ::error:: annotation when no green commit is found; it never falls
# back to an unverified commit.
set -euo pipefail

rev="${1:?usage: edge_commit.sh REV [GREEN_SHA]}"
extra="${2:-}"
depth="${EDGE_SEARCH_DEPTH:-200}"
repo="${GH_REPO:?GH_REPO must name the repository (owner/repo)}"

# The 100 newest successful push runs of CI on main.  Only CI runs on main
# pushes count: a pull-request run tested a different tree.
green="$(gh api \
  "repos/${repo}/actions/workflows/ci.yml/runs?branch=main&event=push&status=success&per_page=100" \
  --jq '.workflow_runs[].head_sha')"
if [ -n "$extra" ]; then
  green="${green}"$'\n'"${extra}"
fi

for sha in $(git rev-list --first-parent --max-count="$depth" "$rev"); do
  if grep -qxF "$sha" <<<"$green"; then
    echo "$sha"
    exit 0
  fi
done

echo "::error::no commit in the last ${depth} of ${rev} has a successful CI push run; edge is left unchanged" >&2
exit 1
