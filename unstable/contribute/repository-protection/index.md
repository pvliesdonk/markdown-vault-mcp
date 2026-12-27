# Repository Protection

This repository keeps GitHub repository rulesets that gate the branches a release can ship from. The rules live as JSON files in `.github/rulesets/` and the `bootstrap.yml` workflow applies them, so the effective protection state is checked in, reviewed, and re-applied rather than clicked together in the UI and forgotten.

## What ships

Four rulesets, one file each:

| Ruleset                        | Targets                  | Rules                                                                                                                            |
| ------------------------------ | ------------------------ | -------------------------------------------------------------------------------------------------------------------------------- |
| `protect-main`                 | the default branch       | pull request required (zero approvals), `CI Success` status check on a branch up to date with `main`, no deletion, no force push |
| `protect-release-branches`     | `release/*` branches     | same gates as the default branch, except that a branch need not be up to date                                                    |
| `protect-integration-branches` | `integration/*` branches | pull request required (zero approvals), `CI Success` status check, no force push                                                 |
| `protect-release-tags`         | `v*` tags                | no deletion, no force move (creation stays open)                                                                                 |

The reasoning per branch class:

- **`main`** requires a pull request and the aggregate `CI Success` check. Zero required approvals is deliberate: a solo-maintainer account has no second reviewer, and requiring one would deadlock the Renovate patch/minor auto-merge. The pull request requirement still routes every change through CI and the review tooling; the check requirement is what holds an auto-merge until CI is green.
- **`release/*`** stabilisation branches carry a shipped release for their lifetime, so backports get the same gate class as `main`. That is a pull request plus `CI Success`, with the CI structural gate measuring the diff against the release branch itself rather than `main`. The generated `ci.yml` runs on pull requests targeting `release/*` for exactly this reason. Status checks are not enforced on branch creation, which makes cutting `release/X.Y` a plain push.
- **`integration/*`** branches park an epic's child pull requests until the whole epic goes to `main` at once; the [integration branches](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/contribute/integration-branches/index.md) page covers the workflow. Child pull requests need a pull request and `CI Success`, and force pushes are blocked because a rebase would rewrite the commits every open child is based on. Deletion stays open, so GitHub's automatic head-branch deletion can remove the branch once its final pull request merges. The extra checks the main and release rulesets require (below) are not required here: they come from workflows the project owns, which may not run on `integration/*`, and the final pull request to `main` has to pass them anyway.
- **`v*` tags** are the identity of every shipped release. The package registries point at them, and so do the Docker tags and the install instructions. The ruleset blocks deleting or force-moving them. Creating tags stays unrestricted because the release workflow creates one per release.

### Pull requests to `main` must be up to date

The required checks on `main` are *strict* (GitHub's **Require branches to be up to date before merging**). A pull request merges only when its branch contains the head of `main`, so the tree CI tested is the tree that lands (#2790). Without that rule two pull requests that each pass alone can break `main` together. Before the switch, 31 of 73 merges to `main` had never been tested in their merged form. A burst of six merges broke `main` for 87 minutes.

The cost is a round trip. Each merge to `main` makes every other open pull request to `main` stale; such a pull request waits for **Update branch** and a CI re-run before it can merge. Renovate sets `rebaseWhen` to `behind-base-branch`, which makes its pull requests rebase themselves when they fall behind. A release pull request is the exception to **Update branch**: re-dispatch Release Prepare instead (see the release process page). The final pull request of an integration branch merges `main` in first, as the integration branches page describes.

The `release/*` and `integration/*` rulesets are not strict: pull requests to them merge while their base has moved on. CI runs on every push to both, so a semantic conflict shows up on the merged commit, and an integration branch's final pull request passes the strict check on its way to `main`. On `release/*` a stale release pull request can merge, so check that the base has not moved before you merge it. GitHub's merge queue would test the merged form without the update chore, but it needs a `merge_group` trigger in every required workflow and is not available on repositories owned by a personal account.

### Merge methods

The `main` and `integration/*` rulesets allow two merge methods, a squash and a merge commit. Neither allows a rebase merge, which puts every commit of a pull request on the branch under its own subject: the changelog is built from those subjects. GitHub then refuses a rebase merge for an account that holds no bypass. Whether it refuses one for the repository admin on `main` has not been tried; that role holds a bypass there.

The `release/*` ruleset still allows all three. A pull request to a release branch carries commits cherry-picked from `main`. Each is already one squashed change with its own subject, and a rebase merge keeps them apart in that branch's changelog.

Which pull request gets which method is a convention a ruleset cannot hold, because its pull request rule names the allowed methods for the target branch and no head branch. On `main`:

- an integration branch's final pull request (head `integration/...`) and a release port pull request (head `knope/port/...`) are merged with a merge commit;
- every other pull request is squashed, a release pull request and the ones Renovate opens included.

The `Merge method` job of `ci.yml` checks this on every push to `main`. It reads the merge commits the push added to `main` itself and fails when one is the merge of a pull request from any other branch, from a fork, or of no pull request at all. Only merge commits are read: an integration or port pull request that was squashed by mistake passes this job, and so does a rebase merge.

The job runs after the merge, so it cannot prevent one. A failure turns that push's CI run red, which also keeps the `edge` channel from publishing that commit. The next push is checked on its own commits only, so `main` goes green again without the merge being undone. Read a red run before the next release: the changelog range then holds every commit of the merged branch under its own subject. When the job says a merge commit is no pull request's merge although it was merged as an integration or port pull request, re-run the job: it asks GitHub again.

## Who bypasses, and how

A ruleset bypass list names roles, teams, apps or deploy keys. The REST API also has a `User` actor type, which GitHub's guide to bypass permissions leaves out and this repository does not use. Three of the four shipped rulesets grant bypass to the **repository admin role** alone (`actor_id` 5, the one actor a checked-in file can name without knowing an account). The mode of that bypass differs by ruleset. The `integration/*` ruleset grants none. GitHub's wording for the `pull_request` mode is recorded in `docs/design/reference/github-rulesets.md`.

| Ruleset         | `bypass_mode`  | What the bypass allows                                                                        |
| --------------- | -------------- | --------------------------------------------------------------------------------------------- |
| `main`          | `pull_request` | Merging a pull request the rules hold back, such as one whose required checks have not passed |
| `release/*`     | `always`       | That merge, a push without a pull request, a force-push and deleting the branch               |
| `integration/*` | none           | Nothing: the list is empty                                                                    |
| `v*` tags       | `always`       | Deleting a tag or moving it                                                                   |

### `main`: on a pull request only

A direct push to `main` is refused for the owner as for everyone else. Every change reaches `main` through a pull request, a hotfix included. The owner keeps one override, which is merging a pull request whose required checks have not passed. It is there for the case where a broken check blocks its own fix. GitHub describes the mode more widely: the actor may set aside any rule of the branch to merge the pull request, which covers one whose branch is behind `main` as well.

With `always`, a push made by mistake gets through as well. A personal access token acts as its owner and holds the repository role of that owner. An agent session works under the owner's credentials. Under `always` either one pushes straight to `main` with no pull request and no CI run before the commit lands.

### Integration branches: nobody

The `integration/*` ruleset has an empty bypass list. A push without a pull request has no bypass to use, from the owner or from anyone else. Neither has the merge of a pull request whose `CI Success` has not passed. An integration branch has no release flow to serve, and the one push it used to take was a merge of `main`. That merge now arrives through a pull request from a `sync/<epic>` branch ([Integration branches](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/contribute/integration-branches/index.md), step 4), where CI runs on it before it lands.

Creating an integration branch needs no bypass. GitHub recorded each creation of one here as passing the ruleset, and each direct push of a merge as let through on the bypass alone (`docs/design/reference/github-rulesets.md`, "Creating a branch a ruleset targets"). The same section lists what GitHub has yet to show here now that the empty list is live.

### Release branches and tags: always

The release flow depends on the bypass of these two rulesets. `RELEASE_TOKEN` is a personal access token, classic or fine-grained, so it holds the admin role when its owner does. The release-PR flow shrank what the token does. Version bumps reach `main` through reviewed pull requests now, so no release commit or merge-back is ever pushed directly to a protected branch. One operation of the token still relies on the admin bypass. It is the `vX.Y.Z` tag and GitHub release that knope creates after a release pull request merges. Tag creation is open, but the token must satisfy the `v*` tag ruleset's other rules.

The token's other release-flow duties (pushing the `knope/prepare/*` preparation branches, and opening the release, notes, and port pull requests) need no bypass at all. They use a personal token rather than `GITHUB_TOKEN` only so the resulting pull requests trigger CI, which a `GITHUB_TOKEN`-created pull request never does.

Two clean-up operations the release model implies depend on this bypass too. `protect-release-branches` blocks deleting a `release/X.Y` branch, and `protect-release-tags` blocks deleting a `v*` tag, yet a stabilisation branch is short-lived, and the `Pre-release check` workflow describes its `v<version>-rc` pre-release as safe to delete. Both deletions are available only to the admin role, through the bypass of those two rulesets. A `RELEASE_TOKEN` that is not owned by a repository admin cannot perform them. Those spent branches and pre-release tags then accumulate until an admin removes them.

### Everyone else

Everyone below admin, including outside collaborators, write-role contributors, and any workflow using the default `GITHUB_TOKEN`, goes through a pull request with green CI.

If your release credential is a GitHub App installation token rather than a personal access token, the role-based entry does not cover it. Add a bypass actor with `actor_type: Integration` and the app id to each ruleset file that has an admin entry, in the mode of that entry. `tests/test_branch_protection_contract.py` holds the bypass list of every ruleset, the admin entry alone on three of them and none on `integration/*`, so that test changes in the same commit.

## The files own the state

`bootstrap.yml` upserts each ruleset by name. A ruleset whose name matches is replaced wholesale with the checked-in state; a missing one is created. The next run resets an edit made by hand in the GitHub UI, so change the JSON files instead. A push that touches `.github/rulesets/` or the bootstrap workflow re-applies automatically; `workflow_dispatch` re-applies on demand. Bootstrap never touches a ruleset with another name. The weekly check below reports one, because a ruleset belongs in a file.

The merge settings of the repository have a file too, `.github/repository-settings.json`, and the same workflow applies it on a push that changes the file. It holds auto-merge, the three merge methods, and the title and message that a squash commit and a merge commit get by default. The repository offers all three methods because a ruleset can only narrow them: the `release/*` ruleset allows a rebase merge, and GitHub blocks a merge whose method the repository has switched off. Both kinds of commit take their title and their message from the pull request. That is how a pull request title reaches the changelog and a `Closes` line reaches `main`. The workflow sends the settings the file names and no others. `tests/test_branch_protection_contract.py` holds the file against the rulesets.

Between two bootstrap runs nothing re-applies the files. A change made by hand in the GitHub UI stays until the next run, which resets it without a report. The `Protection check` workflow (`protection-check.yml`) reads the live rulesets and merge settings every Monday. It fails when one differs from its file and when a live ruleset has no file. The workflow only reads. When a scheduled run fails, a tracking issue with the `ci` label opens, and the run lists each difference. To reset the live state to the files, run `bootstrap.yml` by hand. To keep the change, put it in the file. A manual run of the check on a branch compares that branch's files, which shows what merging the branch would change.

The apply step needs `administration: write`, a permission the default `GITHUB_TOKEN` cannot be granted, so it runs with `RELEASE_TOKEN`, matching the permission set the README already asks for. The check reads with the same token. GitHub returns a ruleset's bypass list only to a caller who may edit the ruleset, and the merge settings only to a caller with write access to the repository's contents.

## Requiring a check outside `ci.yml`

`CI Success` is the one context every branch ruleset requires, and it is an aggregate. It passes when every job in the generated `ci.yml` passed, so adding a job there needs no ruleset change. A check that lives outside that workflow is a different matter. A workflow cannot list another workflow's job in its own `needs:`, so a domain workflow the project added itself cannot join the aggregate. Such a workflow runs and shows red on the pull request, and nothing stops the merge.

List its context in the `required_status_checks` array of `.github/rulesets/protect-main.json` and `protect-release-branches.json` instead, next to `CI Success`:

```
{ "context": "CI Success", "integration_id": 15368 },
{ "context": "SPA source up-to-date", "integration_id": 15368 }
```

The name then applies to `main` and `release/*` alike. Integration branches require `CI Success` alone.

Write each name as the check appears on the pull request. That is the job's `name:` when it has one and the job id otherwise, not the workflow's name, and not the file it lives in.

Pin each entry to the app that reports the check, with `integration_id`. A job of a workflow is reported by the GitHub Actions app, whose id is 15368 (`gh api /apps/github-actions --jq .id`). An entry without the key names no source. GitHub's page on ruleset rules says that any person or integration with write permission can set the state of any status check, and that with a source selected a status set by anyone else does not allow the merge. A status of the required name from another app or from a personal access token then does not count. `docs/design/reference/github-rulesets.md` holds both quotations.

`tests/test_branch_protection_contract.py` fails when a required check lacks the pin or names another app. A check that another app reports changes that test in the same commit.

The edited files reach GitHub the same way as any other ruleset change: commit them and push, and the `.github/rulesets/` path filter starts `bootstrap.yml`; a `workflow_dispatch` run applies them on demand.

A required check must report on every pull request

A required context that never reports blocks the merge forever. The pull request waits for a check that is not coming and no timeout ends the wait. This is easy to trigger by accident, because the natural way to write a domain workflow is to scope it:

- a `paths:` filter means the check reports on the pull requests that touch those files and no others,
- a job-level `if:` that evaluates false skips the job, which reports nothing,
- a workflow that runs only on `push` never reports on a pull request at all.

Let the workflow run on every pull request to a protected branch and decide inside the job whether there is work to do, exiting zero when there is not. Verify on a pull request that touches nothing the check cares about: the context must still appear, and pass.

### `coverage/patch`, if you require it

On a pull request, CI runs the full test suite on Python 3.11 and 3.14 in parallel, and `CI Success` requires both. On a push to `main`, `release/**` or `integration/**`, a manual dispatch and a weekly scheduled run, it runs the suite on Python 3.11 through 3.14 in parallel, so a failure that only 3.12 or 3.13 shows appears after merge, and is fixed forward. The scheduled `Python next` workflow runs the suite on Python 3.15 each week, outside pull requests. Each job runs the suite on one [pytest-xdist](https://pytest-xdist.readthedocs.io/en/stable/distribution.html) worker per logical CPU. Only the Python 3.14 job collects branch coverage, using `uv run pytest -n logical --cov --cov-report=xml --durations=20`. The other interpreters run `uv run pytest -n logical --durations=20`. The coverage job retains the 80% total and patch thresholds. Each job has a 20-minute timeout and reports its [slowest test durations](https://docs.pytest.org/en/stable/how-to/usage.html#profiling-test-execution-duration) when `pytest` finishes.

Python 3.14 supports branch measurement with coverage.py's [`sys.monitoring` core](https://coverage.readthedocs.io/en/latest/config.html#run-core). Python 3.12 and 3.13 cannot use that core for branch coverage.

`coverage/patch` is the one context this rule applies to that `ci.yml` itself posts, and it is worth knowing how it reaches a pull request before you add it to the rulesets' `required_status_checks`. It is a commit status that a workflow step posts, not a job. Whether such a status satisfies an entry pinned to the GitHub Actions app has not been observed here, so check that on a pull request before you require it.

Two workflows post it. `ci.yml` posts it directly for a pull request from a branch in this repository. A pull request from a fork gets a read-only token, so `ci.yml` cannot write the status there; `coverage-status.yml` posts it instead, from a `workflow_run` that executes in this repository's context after CI finishes.

Both post under every outcome, including an `error` state when the coverage result is missing. That is deliberate: an `error` is recoverable, because a maintainer can re-run the workflow, while a missing status is not. If you require this context and a fork pull request stalls on it, check the **Post Coverage Status** workflow's runs rather than the CI run: the status comes from there.

## Security reporting and alerts

The same workflow turns on three settings that GitHub otherwise leaves for someone to click, in a separate `security` job so a ruleset failure and a security-settings failure show up apart:

| Setting                         | Effect                                                                                                       | Applied when                                                                                   |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------- |
| Private vulnerability reporting | Adds **Report a vulnerability** to the Security tab, the channel the root `SECURITY.md` sends researchers to | Public repositories only; GitHub does not offer it on private ones                             |
| Dependabot alerts               | Lists known-vulnerable dependencies on the Security tab; Renovate still owns the update pull requests        | Every repository                                                                               |
| Secret scanning push protection | Blocks a push that contains a recognised secret                                                              | Public repositories, when the plan allows it; a refusal is a warning in the run, not a failure |

Without private vulnerability reporting, a researcher's only path is a public issue asking for a private one, which is how another project built from the same template was contacted. `SECURITY.md` at the repository root is the policy GitHub shows next to that button. It covers the reporting path, the response targets, the supported versions, and where a fix lands. The response targets and the scope live inside its `DOMAIN-SECURITY` block.

The job runs with `RELEASE_TOKEN`, the same `administration: write` the rulesets need. Each call is idempotent, so a re-run converges on the same enabled state. An organisation-level security configuration outranks these repository settings. Where one applies, GitHub may reject the job's calls, and the run log names the rejected one.

## Applying by hand

Without the bootstrap workflow (or when importing into another repository):

```
gh api -X POST "repos/OWNER/REPO/rulesets" \
  --input .github/rulesets/protect-main.json
```

or import each file in the UI under **Settings → Rules → Rulesets → New ruleset → Import a ruleset**. The JSON files use the same schema the UI exports.

## Plan limits

GitHub enforces rulesets on public repositories on every plan; private repositories need a paid plan. On a Free-plan private repository the ruleset API rejects the apply and the `settings` job fails; the labels job still runs, and the rulesets take effect once the repository is public or the plan allows enforcement.
