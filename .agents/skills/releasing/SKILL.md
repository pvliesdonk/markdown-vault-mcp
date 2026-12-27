---
name: releasing
description: >-
  Use before any release work: the trunk release model, the unstable edge channel, the prepare/release/promotion machinery, release-notes pages, the pre-release artifact smoke test, and, when the plugin channel is enabled, the Claude Code plugin channel.
---

# Releasing


## Claude Code plugin channel

`.claude-plugin/plugin/` ships this server as a Claude Code plugin: `.claude-plugin/plugin.json` (identity + version) and an exec-form `.mcp.json` that launches the released PyPI package with `uvx --from <pkg>==<version>`. Both manifests are version-coupled to the *stable* release stream — `scripts/stamp_manifests.py` stamps and stages them inside each stable release PR, so the marketplace entry published by the release workflow always installs the version it points at. That entry is written into the catalog's `.claude-plugin/marketplace.json`, the only path Claude Code loads a marketplace from — a manifest anywhere else is not a marketplace, and the publish job fails rather than bumping one. The marketplace entry is a rolling pointer, so on rc prepares the script leaves both files at the last published stable rather than pointing everyone browsing the catalog at a candidate (`tests/test_release_flow_contract.py` gates the invocation pairing and this skip). The `env` block in `.mcp.json`, the plugin README, and any `skills/` directories are hand-written content that no generator rewrites. Values in `env` may reference plugin `userConfig` entries as `${user_config.<id>}` declared in `plugin.json` — exec-form fields only; shell-form command strings reject the substitution.

To generate the plugin's configuration screen from the config surface instead of hand-editing it, declare a `files:` pair in `config-presentation.domain.yml`: the plugin.json path with `kind: claude-plugin-user-config` and a `fields:` map (same field specs as the mcpb install screen (see the `config-contract` skill)), plus the `.mcp.json` path with `kind: claude-plugin-env` and `fields_from:` naming the first entry. One fields map then drives both the `userConfig` object and the `${user_config.<id>}` env wiring, and `scripts/gen_config_surface.py --check` gates the pair against drift.

## Pre-release artifact smoke test

The `Pre-release check` workflow (Actions tab, `workflow_dispatch`) builds and validates the mcpb bundle from any branch at a caller-supplied version (default `0.0.0-dev`), uploads it as a workflow artifact for manual install testing, and can optionally attach it to a deletable `v<version>-rc` pre-release. It runs the exact same steps a real release runs — both call the shared `.github/actions/build-mcpb` composite — so a green pre-release check means the release path's bundle build is green too. A second composite, `.github/actions/setup-project-env`, holds the uv + interpreter-cache + `uv sync` sequence every job that runs `uv run` needs; `ci.yml`'s jobs call it, and a domain workflow added to this project should call it too rather than copying the steps — a copy freezes at today's uv pin, cache key, and sync flags while the composite moves on without it. It takes `python-version`, `sync` (set `"false"` for a job that only needs uv itself), and `sync-args`. Check out the repository first: a local composite resolves only after `actions/checkout`. Project-specific artifact assertions (extra bundles, plugin manifests) belong in `packaging/pre-release-checks.sh` — an executable script the workflow runs when present, with `VERSION` and `BUNDLE` exported; the file is project-owned, and template updates never touch it.

## Release model

`main` is trunk. Everything merges there, and **merging a feature is not releasing**: a merge feeds the rolling `edge` channel (next section), once its CI passes, and nothing else. A release is a separate, deliberate event — dispatching the **Release Prepare** workflow, reviewing the release PR it opens, and merging that PR, which is what tags and publishes — and the sections below say when and from where.

**The default release path is trunk.** When a release is wanted and trunk is quiescent (no atomic epic mid-flight — the cut criterion below), dispatch Release Prepare on `main` and merge the release PR it opens. That cuts a stable: no branch, no ceremony. Most releases should look like this.

**The cut criterion.** Judge quiescence from the **current package**: the lowest open `NNN content-name` milestone (see CONTRIBUTING.md's "Epics, packages and the roadmap"). Safe to cut means no open items in that package, including PRs; keep the release PR itself out of it. The **`ships-atomically` label** is the fallback when no package is committed or an atomic epic spans repositories. An open atomic epic with unclosed children means either release from before it started (a `release/X.Y` branch) or wait — unless the epic runs on an integration branch (`docs/contribute/integration-branches.md`): its children merge into `integration/<epic>`, not `main`, so trunk stays quiescent until the epic's final PR merges. Release Prepare surfaces both signals and retains the version-named milestone warning for projects still migrating. All are advisory, because a cut may be deliberate.

After a stable default-branch cut, Release records the computed version in the current package's title, returns open leftovers to backlog and lists them in the job summary, then closes the milestone. Failure leaves it open for recovery. Reassign leftovers deliberately. Branch cuts and prereleases leave trunk packages untouched. The `roadmapping` skill defines package membership and order. Intended major/minor/patch kind is an index claim, never a merge gate; a breaking change that lands determines the next computed release kind.

**Recover package bookkeeping directly.** From a checkout containing the
released helper, authenticate `gh` with issue/milestone write access and run:

```bash
python3 scripts/package_milestones.py close --repo OWNER/REPO --version X.Y.Z --resume
```

First verify that `X.Y.Z` was a stable default-branch cut. This resumes
only a milestone already reserved as `vX.Y.Z name`, and no-ops when
closed. With no reservation it warns and changes nothing, including when
the original cut had no package. If the first attempt failed before
reserving anything, verify the intended package against that cut before
starting an initial finalization without `--resume`; never select today's
package for an older cut by guess. Actions reruns automatically apply
this resume-only restriction through `GITHUB_RUN_ATTEMPT`. Do not rely
on rerunning the entire Release workflow for delayed recovery: its earlier
tag/release step can fail once a newer release exists.

**The `release/X.Y` branch is the exception tool**, for exactly two cases:

1. **Dirty trunk at cut time** — trunk carries unfinished work that must be excluded from the release. Cut the branch from the last quiescent commit behind HEAD, stabilise there (rcs), and finalize the stable.
2. **Patching a shipped release** — an already-released version needs a fix while `main` has moved on past it. The branch does not need to exist in advance: create it retroactively from the tag (`git branch release/X.Y vX.Y.Z`), land the fix, release.

Fixes flow trunk → branch only: land on `main` first, cherry-pick to the branch. There is no merge-back of features: after a branch release, the automated port-bookkeeping PR (see the release machinery section below) brings the release to `main` as an ordinary reviewed PR — a merge of the release commit when it is the newest stable, the changelog section and notes page alone for an older backport — and nothing deadlocks if it merges late.

**Branching cannot defer a structural refactor.** A refactor that changes existing behaviour makes every later cherry-pick across it conflict-prone, so a stabilisation branch buys no room for one. Land structural refactors early in a cycle, far from the next cut — not late, when a branch is about to be needed.

**Cadence: value-triggered, not time-boxed.** No fixed release train — a calendar cadence is wrong for a low-traffic project and adds nothing to a busy one. Release when unreleased user-visible work (features, fixes, and especially security patches) has accumulated, and never hold a release hostage to unfinished work: excluding that work is exactly what the branch tool is for. The failure mode to avoid is drift — weeks of unreleased commits held behind one open epic.

**The three channels and their promises:**

| Channel | Identity | Promise |
|---|---|---|
| `edge` | none — the commit is the identity | the newest merged code whose CI passed, rebuilt after each green CI run on `main`; rolling and disposable |
| rc | `vX.Y.Z-rc.N`, target computed and reviewed in the merged release PR | a stabilisation step toward exactly that version — normally cut from `release/X.Y`, or from quiescent trunk when continuing a series whose rc tags are reachable there. Its image also takes the rolling `rc` tag while the candidate is still ahead of the newest stable |
| stable | `vX.Y.Z` | a quiescent-trunk release (the default) or the promotion of an rc series (a plain, non-rc prepare over the same commits, guarded to a stamps-only diff) |

An rc is not "the latest build with a version number" — that job belongs to `edge`, which costs one build-and-push and leaves no tag, release, or version bump behind. Cut rcs only when genuinely stabilising a specific release.

## Unstable channel (rolling `edge` image)

The `Unstable channel` workflow (`.github/workflows/unstable.yml`) runs when a `CI` run on a push to `main` completes successfully (`workflow_run`, plus manual dispatch for seeding), never on the push itself, so `edge` lags `main` by one CI run and a red `main` is never published (#2789). It rebuilds its artifacts from the newest first-parent `main` commit whose `CI` push run concluded success, resolved by `scripts/edge_commit.sh` rather than taken from the triggering run, so CI runs finishing out of order can never move `edge` backwards; manual dispatch goes through the same resolver. The gate is the whole run's conclusion, so a failed Dependency Audit (outside `CI Success`) also holds `edge` back. The artifacts: the container image, pushed to `ghcr.io/pvliesdonk/markdown-vault-mcp:edge` — a fixed rolling tag whose contents each green merge replaces — and an mcpb bundle built through the same shared `.github/actions/build-mcpb` composite the release path uses, uploaded as the `mcpb-bundle-edge` workflow artifact at the constant version `0.0.0-dev`. The channel is deliberately versionless: no git tag, no GitHub release, no version bump, no manifest change. "Run the latest merged code" costs one build-and-push and leaves nothing behind; the image's `org.opencontainers.image.revision` label carries the exact commit. The docs site's rolling `unstable` version deploys from `docs.yml` on every push to `main`, without waiting for CI. Cutting a version-numbered pre-release (rc) remains the release-PR flow's job (see the release machinery section below); an rc image ships under its immutable `vX.Y.Z-rc.N` tag plus the rolling `rc` tag, which release.yml owns. The two rolling unstable tags answer different questions and have exactly one producer each — `edge` is the newest green merged commit, `rc` the newest candidate — and neither workflow writes the other's tag. `rc` is ordering-gated the way `latest` is: it moves only while the candidate's version is still ahead of the newest stable, so a candidate for an already-released version, or one cut on an older `release/X.Y`, never pulls it backwards.

## Release machinery (prepare, release PRs, promotion)

**A release is a pull request.** Dispatching **Release Prepare** on the ref to release from (`main`, or a `release/X.Y` branch) has knope compute the version from the conventional commits since the last release in that ref's ancestry, stamp the version-coupled files (`pyproject.toml` and `CHANGELOG.md` natively; `uv.lock`'s self-version entry — every prepare — and the install-channel manifests — stable prepares only — via `scripts/stamp_manifests.py`), and open — or refresh — a release PR against that ref. The dispatch's `channel` input picks rc or stable (`auto` = rc on `release/*`, stable elsewhere), and the optional `override_version` input replaces the whole computation with an explicit version — the escape hatch for ranges knope counts nothing in, never the default. Only the default branch and `release/*` can be dispatched on or merged into; both workflows refuse anything else. Merging the release PR is the release decision: the **Release** workflow tags the merge commit, creates the GitHub release, and runs the publish fan-out, with every gate derived from the reviewed version string (`-rc.` marks a pre-release) and tag ordering — there is no dispatch flag to desync.

**Prepare requires the commit's property-test run.** Release Prepare refuses unless the dispatched commit has a passing run of the `Property tests` workflow, which runs on every push to `main` and `release/**` (`scripts/check_property_test_run.py`, #2843). When it refuses, wait for a running run, re-run a failed one that was not the code, or fix the failure; then re-dispatch.

**Promotion is the plain run.** After an rc series, dispatching prepare with `channel: stable` on the same ref computes exactly `X.Y.Z` from the same commits — no finalize flag, no config override. The same-source guard (`scripts/promotion_guard.sh`) runs in **two layers**: at prepare time, inside `knope prepare-release` after the prep commit and before the push/PR steps, so a drifted promotion refuses without ever becoming a mergeable PR; and again **before** the tag is created, as the immutable-tag backstop for drift landing between prepare and merge. It refuses unless the diff since the last reachable rc touches only release stamps plus `docs/releases/**` (notes are release metadata); a refusal leaves no tag behind, and any other commit landing between rc and promotion forces a new rc.

Two operator rules are load-bearing: **never use GitHub's "Update branch" button on a release PR** — it merges the base into the prep branch behind the tool's back; the only refresh is re-dispatching Release Prepare, which recreates the prep branch from its base. And a stale release PR to `main` is hard-blocked by the `main` ruleset's strict required checks; `release/*` is not strict, so check the base there before merging. Either way, re-dispatch instead of merging around staleness.

Rolling channels are ordering-aware: Docker `latest`/`vX`/`vX.Y` (and `rc` on the pre-release side), the GitHub latest-release pointer, the docs `latest` alias, the marketplace entry, and the registry entry only follow a release that is the newest in the relevant series, so a backport patch cut from an old `release/X.Y` never repoints them backwards — and the guarantee survives overlapping releases, because each mutable channel rechecks tag ordering inside its own serialized publish job.

**There is no merge-back of features.** What `main` still wants from a branch release is the release itself: after a *stable* branch release, the `port-bookkeeping` job in `release.yml` runs `scripts/port_bookkeeping.sh`, which opens an ordinary PR against the default branch (rcs port nothing — knope's stable section is cumulative over the rc cycle) — reviewed CI-gated merge, no admin-bypass push, and nothing deadlocks if it merges late. Its shape follows one comparison. When the release is the newest stable, the PR is a **merge of the release commit** plus its version stamps: knope anchors the next version and the changelog range on the first stable tag it meets walking the log in date order, so only ancestry moves `main` past that release — a copied section never did (#588). **Merge that PR with a merge commit**; a squash or rebase discards the ancestry, and Release Prepare on `main` refuses the next release until it lands, naming the port PR as the remedy. When the release is an older backport (a higher stable exists in the repository — tagged, or merged from its release PR and not yet tagged), the PR carries the changelog section, notes page and index entry only: merging a later-dated older tag would make it knope's anchor and drag `main` backwards, so its ancestry and stamps stay on the branch. Conflicts inside the release bookkeeping (the stamps, the release's own notes page, the notes index and the staging file) resolve from `main`'s side and regenerate; any other conflict aborts the merge and the port falls back to files only, its body naming the conflicting files and the branch-only commits for a hand merge, which goes through a pull request from a `knope/port/` branch (`docs/contribute/release-process.md`). The invariant this protects — the stable knope would anchor on is the highest stable reachable — is asserted by the contract tests on every PR. When to cut a branch at all — and the default of releasing from a quiescent trunk without one — is the [release model](#release-model) above, not machinery.

## Release notes pages

`docs/releases/` is the canonical human-facing release narrative: one page per minor series, with undated patch-version sections. Before Release Prepare, invoke `.agents/skills/writing-release-notes/SKILL.md` and merge its ordinary pull request containing `docs/releases/next.md`. The skill researches through the GitHub API from linked issues and pull requests, never commit subjects. Release Prepare deterministically consumes staging into the target's canonical page after manifest stamping and before the release commit. The first rc consumes `next.md`; later rcs and stable promotion reuse the same stable `vX.Y.Z` entry. `main` accumulates canonical pages for all releases, including branch-cut bookkeeping ports, and the release body reads its summary and deep link from the tagged tree.

Rules for working with the notes:

- **The evidence contract governs the page.** Every causal claim must trace to a linked issue or PR; no evidence, no narrative. Reviewers compare `notes-range-end` with the release delta and follow each claim's evidence. Vale, including the `ai-tells` pack, and strict MkDocs gate prose and output.
- **There is no notes bypass.** Missing or ambiguous `next.md` state makes promotion refuse Release Prepare. If meaningful behavior is absent, invoke `refresh-known-target`, merge the normal notes pull request, and re-dispatch. Shipped-page backfills and redrafts use the same ordinary pull-request flow; **Release Notes Publish** remains deterministic.
