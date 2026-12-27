---
name: repository-protection
description: >-
  Use when changing branch or tag rulesets, required checks, or the bootstrap workflow: how repository protection is applied and kept in sync.
---

# Repository Protection

## Repository protection (rulesets)

`.github/rulesets/*.json` are the source of truth for this repository's branch and tag rulesets — required PRs + the `CI Success` check on `main`, `release/*` and `integration/*` (strict on `main` only: a PR to `main` must be up to date with it to merge, a PR to `release/*` or `integration/*` need not be), deletion/force-push protection for `v*` tags — and `bootstrap.yml` applies them (upsert by name) on pushes touching those files and on manual dispatch. Never adjust protection in the GitHub UI: the next bootstrap run resets it to the checked-in state. Change the JSON files instead. The release pipeline's `RELEASE_TOKEN` (a repository admin's PAT) bypasses these rules **by design** via the admin-role bypass entry — its remaining jobs are creating the `vX.Y.Z` tag + GitHub release after a release PR merges (the `v*` tag ruleset applies) and opening the release/notes/port PRs whose CI must run; direct release-commit and merge-back pushes to protected branches are gone with PSR. On `main` the admin role bypasses on a pull request only (`bypass_mode: pull_request`): a direct push to `main` is refused for the owner too, so open a pull request for every change to `main`; keep the mode unless the owner decides otherwise. Posture and bypass model: `docs/contribute/repository-protection.md`. Before changing a ruleset file, read how GitHub's rulesets behave (bypass modes, merge methods, ref patterns, the app behind a required check): `docs/design/reference/github-rulesets.md`.

A check that is not a job in `ci.yml` cannot join the `CI Success` aggregate — `needs:` only reaches jobs in the same workflow — so a domain workflow this project adds is advisory until its context is required outright. Add its context to `required_status_checks` in `.github/rulesets/protect-main.json` and `protect-release-branches.json`, next to `CI Success` (`integration/*` requires `CI Success` alone), and pin the entry to the app that reports it: `"integration_id": 15368` for a workflow job, the GitHub Actions app. Every context listed there must report on *every* PR to a protected branch: a `paths:` filter or a false job-level `if:` reports nothing, and the merge then waits forever for a check that is not coming. Details and the workflow shape that avoids it: `docs/contribute/repository-protection.md`.
