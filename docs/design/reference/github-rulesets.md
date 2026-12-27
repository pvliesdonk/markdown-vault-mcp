---
type: Reference
title: GitHub repository rulesets, as the protection files use them
description: Bypass modes, allowed merge methods, ref patterns and the app behind a required status check in GitHub repository rulesets, with what the ruleset endpoints return.
subject_version: "GitHub's REST reference for repository rules at API version 2026-03-10 and its ruleset guides, as read on 2026-12-27; observations made through API version 2022-11-28"
valid_for: "GitHub.com repository rulesets, REST API versions 2022-11-28 and 2026-03-10"
generated:
  by: process:researching-references
  at: 2026-12-27T06:02:00+00:00
stale_after: 2027-06-27T06:02:00+00:00
verified:
  - by: process:researching-references
    at: 2026-12-27T06:15:34+00:00
status: stable
sources:
  - id: rest-rules
    title: REST API endpoints for rules (repository rulesets)
    resource: https://docs.github.com/en/rest/repos/rules
    accessed: 2026-12-27
  - id: available
    title: Available rules for rulesets
    resource: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets
    accessed: 2026-12-27
  - id: creating
    title: Creating rulesets for a repository
    resource: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository
    accessed: 2026-12-27
---

# GitHub repository rulesets, as the protection files use them

This page records how GitHub's repository rulesets behave, as far as the files under `.github/rulesets/` and the step of `bootstrap.yml` that applies them depend on it. It follows the page of the same name in the work-lifecycle kit (`pvliesdonk/claude-plugins` at 1d27c2c, written 2026-12-17). Every claim kept from that page was read against its source again on 2026-12-27, and every observation was made again on this repository.

## Scope

- Covers: bypass actors and their modes; the calling account's bypass; the app behind a required status check; allowed merge methods; which refs a ruleset targets; the list, read and update endpoints.
- Does not cover: the up-to-date requirement on a required check. [GitHub and git behaviour behind integration branches](github-integration-branches.md) records it.
- Does not cover either: push rulesets and organization rulesets. Code scanning merge protection is left out because no ruleset here uses it.
- Depended on by: the four files under `.github/rulesets/`; the "Apply repository rulesets" step of `.github/workflows/bootstrap.yml`; `scripts/check_merge_method.py`; `docs/contribute/repository-protection.md` ("Merge methods", "Who bypasses, and how" and "Requiring a check outside `ci.yml`").
- Pinned: the allowed merge methods, the bypass mode of the `main`, release-branch and tag rulesets, and the app of each required check, by `tests/test_branch_protection_contract.py`.
- Not pinned: the bypass of the `integration/*` ruleset, which #2934 decides.
- `tests/test_branch_protection_contract.py` asserts the check names and the up-to-date requirement. It also asserts the integration ruleset's include pattern as a string, without asserting which branch names that pattern matches.

## Claims

### Bypass list

- A bypass actor has an `actor_type`, one of `Integration`, `OrganizationAdmin`, `RepositoryRole`, `Team`, `DeployKey` or `User`, an `actor_id`, and a `bypass_mode`, one of `always`, `pull_request` or `exempt`. The default is `always`. [source: rest-rules] ("Create a repository ruleset" body parameter `bypass_actors`)
- "`pull_request` means that an actor can only bypass rules on pull requests." The same text calls it "only applicable to branch rulesets" and not applicable to the `DeployKey` actor type. [source: rest-rules] (`bypass_mode`) That rules it out for a tag ruleset. [pins: tests/test_branch_protection_contract.py::test_the_admin_role_alone_bypasses_and_only_main_needs_a_pull_request]
- The web form offers "For pull requests only" in order "to grant bypass to an actor without allowing them to push directly to a repository" and says of the result: "The selected actor is now required to open a pull request to make changes to a repository, creating a clear trail of their changes in the pull request and audit log. The actor can then choose to bypass any branch protections and merge that pull request." [source: creating] ("Granting bypass permissions for your branch or tag ruleset" step 3) That leaves an admin with this mode able to merge a pull request whose required check failed, while a direct push to the branch is refused. `protect-main.json` uses this mode; whether GitHub then refuses the owner's direct push to `main` is [unverified] until bootstrap applies the file from `main`; the read of `current_user_can_bypass` below then shows the mode GitHub holds for the owner.
- "When `bypass_mode` is `exempt`, rules will not be run for that actor and a bypass audit entry will not be created." [source: rest-rules] (`bypass_mode`)
- Eligible for bypass are repository admins, organization owners and enterprise owners; the maintain or write role, or custom repository roles based on the write role; teams, excluding secret teams; GitHub Apps; and Dependabot. [source: creating] ("Granting bypass permissions for your branch or tag ruleset")
- The REST enum has `User` and the guide's list of eligible actors names no user account. Whether a `User` entry is accepted on a repository owned by a personal account is [unverified]; a ruleset created with one on a scratch repository settles it.
- `actor_id` 5 with `actor_type` `RepositoryRole` is the repository admin role. The three sources give no table of role ids. [observed: GraphQL `repository.rulesets.nodes.bypassActors.nodes` returned `repositoryRoleDatabaseId` 5 with `repositoryRoleName` `admin` for each of the four rulesets, 2026-12-27] [pins: tests/test_branch_protection_contract.py::test_the_admin_role_alone_bypasses_and_only_main_needs_a_pull_request]

### Reading the bypass the calling account holds

- `GET /repos/{owner}/{repo}/rulesets/{ruleset_id}` returns `current_user_can_bypass`, one of `always`, `pull_requests_only`, `never` or `exempt`. [source: rest-rules] (response schema) The source gives the name and the values without a description. The observations below read it as the bypass the calling account holds, which needs no push to find out.
- With `bypass_actors` `[{"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}]`, the owner's token reads `always` on each of the four rulesets. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/rulesets/<id>` for each id, 2026-12-27]
- With `pull_request`, the same token should read `pull_requests_only`, and with an empty bypass list `never`. [unverified] No live ruleset has either until bootstrap applies such a file from `main`; the same call then settles each.
- The read endpoint returns `bypass_actors` only when the caller has write access to the ruleset. [source: rest-rules] ("Get a repository ruleset")

### Required status checks and the app that reports them

- Each entry of `required_status_checks` has a `context`: "The status check context name that must be present on the commit." It may also have an `integration_id`: "The optional integration ID that this status check must originate from." Both the create and the update endpoints take it. [source: rest-rules] (`required_status_checks` rule parameters) [pins: tests/test_branch_protection_contract.py::test_every_required_check_names_the_github_actions_app]
- GitHub's page of rules says that "Any person or integration with write permissions to a repository can set the state of any status check in the repository" [source: available] ("Require status checks to pass before merging"). Taken with the `integration_id` claim above [source: rest-rules], a status of the required name from any such account or app satisfies a required check that names no `integration_id`. Neither source states that in one sentence.
- Of a check with an app selected as its expected source, the same passage says: "If the status is set by any other person or integration, merging won't be allowed." [source: available]
- The same passage asks two things of the app chosen in the web form: it is installed in the repository with the `statuses:write` permission and has recently submitted a check run. It also "must be associated with a pre-existing required status check in the ruleset" [source: available]. Whether the REST endpoints refuse an `integration_id` that fails one of these is [unverified]; a bootstrap run that applies a pinned file shows it.
- The read endpoint returns an unpinned check with no `integration_id` key: `[{"context": "CI Success"}, {"context": "SPA source up-to-date"}]`. [observed: the live `protect-main` ruleset, same call, 2026-12-27] A comparison of a checked-in file with the live ruleset has to read a missing key as a check that names no app.
- The GitHub Actions app has id 15368. [observed: `gh api /apps/github-actions`, fields `id` and `slug`, 2026-12-27] [pins: tests/test_branch_protection_contract.py::test_every_required_check_names_the_github_actions_app]
- The check runs `CI Success` and `SPA source up-to-date` on the head of `main` carry that app. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/commits/ba27a673d/check-runs --paginate`, field `app.id`, 2026-12-27]

### Merge methods

- The `pull_request` rule takes `allowed_merge_methods`: "Array of allowed merge methods. Allowed values include `merge`, `squash`, and `rebase`. At least one option must be enabled." [source: rest-rules] (`pull_request` rule parameters) [pins: tests/test_branch_protection_contract.py::test_rulesets_allow_the_merge_methods_the_branch_takes]
- A matching branch can then be merged with an allowed method only, and a merge is blocked when "the repository has disabled a merge method and the ruleset required a different method" [source: available] ("Require a pull request before merging")
- The rule's parameters name no head branch. They hold the allowed methods and the review requirements. [source: rest-rules] (`pull_request` rule parameters) The schema gives no way for one ruleset to allow a merge commit for pull requests from some branches and refuse it for the rest; no source states that as a limit. A branch that takes squash merges from most pull requests and merge commits from a few allows both methods for every account that holds no bypass. Which pull request used which is then a matter for a check outside the ruleset. [pins: tests/test_check_merge_method.py::test_a_merge_commit_from_another_branch_fails]

### Which refs a ruleset targets

- `conditions.ref_name.include` is an "Array of ref names or patterns to include. One of these patterns must match for the condition to pass. Also accepts `~DEFAULT_BRANCH` to include the default branch or `~ALL` to include all branches." [source: rest-rules] ("Create a repository ruleset" body parameter `conditions`)
- Patterns use `fnmatch` syntax in which "the `*` wildcard does not match directory separators (`/`)" [source: creating] (section on `fnmatch` syntax). The guide's example for any number of slashes is `qa/**/*`. It gives no example that ends in `/**`, the form the release and integration rulesets use.
- `refs/heads/integration/**` matches `integration/work-lifecycle`. It matches neither `integration/a/b` nor `integration`. `refs/heads/release/**` matches `release/9.9` and not `release/a/b`. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/rules/branches/<branch>` returned the matching ruleset's rules for the two names with one segment after the prefix and an empty list for the other three, 2026-12-27] A branch name with a second slash after the prefix is outside both rulesets. That endpoint "Returns all active rules that apply to the specified branch. The branch does not need to exist" [source: rest-rules] ("Get rules for a branch")
- `do_not_enforce_on_create` on the status check rule is described as "Allow repositories and branches to be created if a check would otherwise prohibit it." [source: rest-rules] (`required_status_checks` rule parameters)

### What the endpoints return and take

- `GET /repos/{owner}/{repo}/rulesets` returns a summary of each ruleset: `id`, `name`, `target`, `enforcement`, `source`, `source_type`, the timestamps, `node_id` and `_links`. It returns no `rules`, no `conditions` and no `bypass_actors`. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/rulesets`, 2026-12-27] The REST reference documents the list response with those three keys and with `current_user_can_bypass` [source: rest-rules] ("Get all repository rulesets" response schema), so the observation departs from it. Reading a ruleset's rules took one call to the read endpoint for each id.
- The list endpoint returns 30 rulesets a page unless `per_page` asks for more, up to 100. [source: rest-rules] ("Get all repository rulesets") `bootstrap.yml` asks for 100 and reads one page.
- The list endpoint's `includes_parents` parameter defaults to `true`, and its description reads "Include rulesets configured at higher levels that apply to this repository" [source: rest-rules] ("Get all repository rulesets") `bootstrap.yml` passes `includes_parents=false` to match by name among the repository's own rulesets.
- On `PUT /repos/{owner}/{repo}/rulesets/{ruleset_id}` each of the six top-level body parameters is optional: `name`, `target`, `enforcement`, `bypass_actors`, `conditions` and `rules`. [source: rest-rules] ("Update a repository ruleset") Whether an update that leaves `bypass_actors` out keeps the list the ruleset had is [unverified], and so is the effect of an empty list. A file that means to grant no bypass can state `"bypass_actors": []` to avoid depending on the first; the read endpoint after bootstrap applies it shows the second. Each of the four files here states all six keys, so the comment in `bootstrap.yml` that a PUT replaces the whole ruleset rests on nothing unverified today.
- `deletion` and `non_fast_forward` are rule types without parameters. Of the first: "Only allow users with bypass permissions to delete matching refs." Of the second: "Prevent users with push access from force pushing to refs." [source: rest-rules] (rule types) GitHub's page of rules describes both for "branches or tags" [source: available] (sections Restrict deletions and Block force pushes), and `protect-release-tags.json` uses both on tags.

## Where this project departs from the subject

Nowhere: the four files use documented keys and rule types only.

## Not covered

- Whether an account with a bypass can merge with a method the `pull_request` rule does not allow. A pull request merged that way by the owner would show it.
- The response codes of the create and update endpoints, which decide whether the bootstrap step fails. The REST reference lists them.
