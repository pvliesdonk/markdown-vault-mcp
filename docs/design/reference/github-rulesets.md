---
type: Reference
title: GitHub repository rulesets, as the protection files use them
description: Bypass modes, allowed merge methods, ref patterns, branch creation and the app behind a required status check in GitHub repository rulesets, with what the ruleset endpoints return and the merge settings of the repository itself.
subject_version: "GitHub's REST references for repository rules and for repositories at API version 2026-03-10 and its ruleset guides, as read on 2026-12-27; observations made through API version 2022-11-28"
valid_for: "GitHub.com repository rulesets, REST API versions 2022-11-28 and 2026-03-10"
generated:
  by: process:researching-references
  at: 2026-12-27T06:02:00+00:00
stale_after: 2027-06-27T06:02:00+00:00
verified:
  - by: process:researching-references
    at: 2026-12-27T06:15:34+00:00
  - by: process:researching-references
    at: 2026-12-27T12:10:41+00:00
  - by: process:researching-references
    at: 2026-12-27T13:37:53+00:00
  - by: process:researching-references
    at: 2026-12-27T14:29:41+00:00
  - by: process:researching-references
    at: 2026-12-27T17:58:34+00:00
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
  - id: rule-suites
    title: REST API endpoints for rule suites
    resource: https://docs.github.com/en/rest/repos/rule-suites
    accessed: 2026-12-27
  - id: rest-repos
    title: REST API endpoints for repositories
    resource: https://docs.github.com/en/rest/repos/repos
    accessed: 2026-12-27
---

# GitHub repository rulesets, as the protection files use them

This page records how GitHub's repository rulesets behave, as far as the files under `.github/rulesets/` and the step of `bootstrap.yml` that applies them depend on it. It also records the repository's own merge settings, as far as `.github/repository-settings.json` and the step that applies it depend on them. It follows the page of the same name in the work-lifecycle kit (`pvliesdonk/claude-plugins` at 1d27c2c, written 2026-12-17). Every claim kept from that page was read against its source again on 2026-12-27, and every observation was made again on this repository.

## Scope

- Covers: bypass actors and their modes; the calling account's bypass; the app behind a required status check; allowed merge methods, with the repository's own merge settings; which refs a ruleset targets; creating a branch a ruleset targets; the list, read and update endpoints; the record of rule evaluations.
- Does not cover: the up-to-date requirement on a required check. [GitHub and git behaviour behind integration branches](github-integration-branches.md) records it.
- Does not cover either: push rulesets and organization rulesets. Code scanning merge protection is left out because no ruleset here uses it.
- Depended on by: the four files under `.github/rulesets/`; `.github/repository-settings.json`; `scripts/check_protection.py` and `.github/workflows/protection-check.yml`, which compare both with the live state; the "Apply repository rulesets" and "Apply the merge settings" steps of `.github/workflows/bootstrap.yml`; `scripts/check_merge_method.py`; `docs/contribute/repository-protection.md` ("Merge methods", "Who bypasses, and how", "The files own the state" and "Requiring a check outside `ci.yml`"); steps 1, 4 and 5 of `docs/contribute/integration-branches.md`.
- Pinned: the allowed merge methods, the repository's merge settings, the bypass list of each of the four rulesets, the absence of a `creation` rule on the `integration/*` and `release/*` rulesets, and the app of each required check, by `tests/test_branch_protection_contract.py`.
- `tests/test_branch_protection_contract.py` asserts the check names and the up-to-date requirement. It also asserts the integration ruleset's include pattern as a string, without asserting which branch names that pattern matches.

## Claims

### Bypass list

- A bypass actor has an `actor_type`, one of `Integration`, `OrganizationAdmin`, `RepositoryRole`, `Team`, `DeployKey` or `User`, an `actor_id`, and a `bypass_mode`, one of `always`, `pull_request` or `exempt`. The default is `always`. [source: rest-rules] ("Create a repository ruleset" body parameter `bypass_actors`)
- "`pull_request` means that an actor can only bypass rules on pull requests." The same text calls it "only applicable to branch rulesets" and not applicable to the `DeployKey` actor type. [source: rest-rules] (`bypass_mode`) That rules it out for a tag ruleset. [pins: tests/test_branch_protection_contract.py::test_only_the_admin_role_bypasses_and_not_on_integration_branches]
- The web form offers "For pull requests only" in order "to grant bypass to an actor without allowing them to push directly to a repository" and says of the result: "The selected actor is now required to open a pull request to make changes to a repository, creating a clear trail of their changes in the pull request and audit log. The actor can then choose to bypass any branch protections and merge that pull request." [source: creating] ("Granting bypass permissions for your branch or tag ruleset" step 3) That leaves an admin with this mode able to merge a pull request whose required check failed, while a direct push to the branch is refused. `protect-main.json` uses this mode, and the live ruleset has held it since bootstrap run 52145250825 applied the file from `main` on 2026-12-27; the read of `current_user_can_bypass` below shows the mode GitHub holds for the owner. Whether GitHub then refuses the owner's direct push to `main` is [unverified]: no such push has been tried.
- "When `bypass_mode` is `exempt`, rules will not be run for that actor and a bypass audit entry will not be created." [source: rest-rules] (`bypass_mode`)
- Eligible for bypass are repository admins, organization owners and enterprise owners; the maintain or write role, or custom repository roles based on the write role; teams, excluding secret teams; GitHub Apps; and Dependabot. [source: creating] ("Granting bypass permissions for your branch or tag ruleset")
- The REST enum has `User` and the guide's list of eligible actors names no user account. Whether a `User` entry is accepted on a repository owned by a personal account is [unverified]; a ruleset created with one on a scratch repository settles it.
- `actor_id` 5 with `actor_type` `RepositoryRole` is the repository admin role. The sources give no table of role ids. [observed: GraphQL `repository.rulesets.nodes.bypassActors.nodes` returned `repositoryRoleDatabaseId` 5 with `repositoryRoleName` `admin` for each of the four rulesets, 2026-12-27] [pins: tests/test_branch_protection_contract.py::test_only_the_admin_role_bypasses_and_not_on_integration_branches]

### Reading the bypass the calling account holds

- `GET /repos/{owner}/{repo}/rulesets/{ruleset_id}` returns `current_user_can_bypass`, one of `always`, `pull_requests_only`, `never` or `exempt`. [source: rest-rules] (response schema) The schema describes it as "The bypass type of the user making the API request for this ruleset. This field is only returned when querying the repository-level endpoint." Reading it needs no push.
- With `bypass_actors` `[{"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}]`, the owner's token read `always` on each of the four rulesets, as they stood before bootstrap run 52145250825. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/rulesets/<id>` for each id, 2026-12-27]
- With `pull_request` the same token reads `pull_requests_only`, and with an empty bypass list `never`. `protect-main.json` has the first and `protect-integration-branches.json` the second. Since bootstrap run 52145250825 applied both from `main`, `protect-main` reads `pull_requests_only`, `protect-integration-branches` reads `never`, and the two release rulesets still read `always`. [observed: the same call for each id, 2026-12-27T17:31Z]
- The read endpoint returns `bypass_actors` only when the caller has write access to the ruleset. [source: rest-rules] ("Get a repository ruleset")

### Required status checks and the app that reports them

- Each entry of `required_status_checks` has a `context`: "The status check context name that must be present on the commit." It may also have an `integration_id`: "The optional integration ID that this status check must originate from." Both the create and the update endpoints take it. [source: rest-rules] (`required_status_checks` rule parameters) [pins: tests/test_branch_protection_contract.py::test_every_required_check_names_the_github_actions_app]
- GitHub's page of rules says that "Any person or integration with write permissions to a repository can set the state of any status check in the repository" [source: available] ("Require status checks to pass before merging"). Taken with the `integration_id` claim above [source: rest-rules], a status of the required name from any such account or app satisfies a required check that names no `integration_id`. Neither source states that in one sentence.
- Of a check with an app selected as its expected source, the same passage says: "If the status is set by any other person or integration, merging won't be allowed." [source: available]
- The same passage asks two things of the app chosen in the web form: it is installed in the repository with the `statuses:write` permission and has recently submitted a check run. It also "must be associated with a pre-existing required status check in the ruleset" [source: available]. The update endpoint took `integration_id` 15368 for `CI Success` and `SPA source up-to-date`, two checks that app had already reported on `main`: bootstrap run 52145250825 applied the three pinned files, and the read endpoint returns each check with the id since. [observed: `gh run view 52145250825 --json jobs` and `gh api repos/pvliesdonk/markdown-vault-mcp/rulesets/<id>` for each id, 2026-12-27T17:31Z] Whether the endpoints refuse an `integration_id` that fails one of the conditions is [unverified]: none was sent.
- The read endpoint returns an unpinned check with no `integration_id` key: `[{"context": "CI Success"}, {"context": "SPA source up-to-date"}]`. [observed: the live `protect-main` ruleset before that bootstrap run pinned its checks, same call, 2026-12-27] A comparison of a checked-in file with the live ruleset has to read a missing key as a check that names no app.
- The GitHub Actions app has id 15368. [observed: `gh api /apps/github-actions`, fields `id` and `slug`, 2026-12-27] [pins: tests/test_branch_protection_contract.py::test_every_required_check_names_the_github_actions_app]
- The check runs `CI Success` and `SPA source up-to-date` on the head of `main` carry that app. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/commits/ba27a673d/check-runs --paginate`, field `app.id`, 2026-12-27]

### Merge methods

- The `pull_request` rule takes `allowed_merge_methods`: "Array of allowed merge methods. Allowed values include `merge`, `squash`, and `rebase`. At least one option must be enabled." [source: rest-rules] (`pull_request` rule parameters) [pins: tests/test_branch_protection_contract.py::test_rulesets_allow_the_merge_methods_the_branch_takes]
- A matching branch can then be merged with an allowed method only, and a merge is blocked when "the repository has disabled a merge method and the ruleset required a different method" [source: available] ("Require a pull request before merging")
- The repository itself offers or withholds each method. `PATCH /repos/{owner}/{repo}` takes `allow_squash_merge` ("Either `true` to allow squash-merging pull requests, or `false` to prevent squash-merging."), `allow_merge_commit` and `allow_rebase_merge`, each with default `true`, and `allow_auto_merge` ("Either `true` to allow auto-merge on pull requests, or `false` to disallow auto-merge."), with default `false`. [source: rest-repos] ("Update a repository" body parameters) Read with the claim above, a ruleset narrows the methods the repository offers and adds none. `.github/repository-settings.json` keeps all three on, because the `release/*` ruleset allows all three. [pins: tests/test_branch_protection_contract.py::test_the_repository_offers_every_merge_method_a_ruleset_allows]
- The same endpoint sets what a squash commit is given by default; the source calls each "The default value". `squash_merge_commit_title` is "Required when using `squash_merge_commit_message`." and takes `PR_TITLE` ("default to the pull request's title") or `COMMIT_OR_PR_TITLE` ("default to the commit's title (if only one commit) or the pull request's title (when more than one commit)"). `squash_merge_commit_message` takes `PR_BODY` ("default to the pull request's body"), `COMMIT_MESSAGES` or `BLANK`. [source: rest-repos] ("Update a repository" body parameters) The settings file states `PR_TITLE` and `PR_BODY`. [pins: tests/test_branch_protection_contract.py::test_a_squash_commit_takes_the_title_and_body_of_its_pull_request]
- It sets the same for a merge commit. `merge_commit_title` is "Required when using `merge_commit_message`." and takes `PR_TITLE` or `MERGE_MESSAGE` ("default to the classic title for a merge message (e.g., Merge pull request #123 from branch-name)"). `merge_commit_message` takes `PR_BODY`, `PR_TITLE` or `BLANK`. [source: rest-repos] ("Update a repository" body parameters) The settings file states `PR_TITLE` and `PR_BODY`. The changelog reads a merge commit's subject on `main`: merge commit `26ccd98b0` has the subject `feat(okf)!: 024 okf-evidence (#2392)`, and `CHANGELOG.md` lists "024 okf-evidence (#2392)" under the breaking changes of 7.0.0. [observed: `git log -1 --format='%p %s' 26ccd98b0` and `CHANGELOG.md`, 2026-12-27] [pins: tests/test_branch_protection_contract.py::test_a_merge_commit_takes_the_title_and_body_of_its_pull_request]
- A fine-grained token needs the "Administration" repository permission with write access for that endpoint, and the page marks no body parameter as required outright: the two commit titles are required when their message setting is used. [source: rest-repos] ("Update a repository") Whether a setting left out of the body keeps the value it had is [unverified]: the page does not say. A read of the repository before and after a `PATCH` that names one setting shows it. One observation supports it without settling it: in bootstrap run 49144075437 the step that set `allow_auto_merge` finished at 2026-12-13T18:01:34Z and the step that sent the description and the homepage at 18:01:35Z, and `allow_auto_merge`, whose default is `false`, reads `true` on 2026-12-27. [observed: `gh run view 49144075437 --json jobs` and `gh api repos/pvliesdonk/markdown-vault-mcp --jq .allow_auto_merge`, 2026-12-27T13:57Z] Nobody read the setting in between, so a change by hand is not ruled out. `bootstrap.yml` relies on it: of its three `PATCH` calls to that endpoint, one names the eight settings of the file, one the About fields and one `security_and_analysis`. [pins: tests/test_branch_protection_contract.py::test_bootstrap_applies_the_merge_settings_from_their_file]
- Reading the settings takes more than the metadata permission: "To view merge-related settings, you must have the `contents:read` and `contents:write` permissions." [source: rest-repos] ("Get a repository") The owner's token reads `allow_auto_merge`, `allow_squash_merge`, `allow_merge_commit` and `allow_rebase_merge` as `true`, `squash_merge_commit_title` and `merge_commit_title` as `PR_TITLE`, and `squash_merge_commit_message` and `merge_commit_message` as `PR_BODY`, the eight values of the settings file. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp`, 2026-12-27T13:11Z and 13:37Z, and again at 17:31Z after bootstrap run 52145250825 had sent the file]
- The rule's parameters name no head branch. They hold the allowed methods and the review requirements. [source: rest-rules] (`pull_request` rule parameters) The schema gives no way for one ruleset to allow a merge commit for pull requests from some branches and refuse it for the rest; no source states that as a limit. A branch that takes squash merges from most pull requests and merge commits from a few allows both methods for every account that holds no bypass. Which pull request used which is then a matter for a check outside the ruleset. [pins: tests/test_check_merge_method.py::test_a_merge_commit_from_another_branch_fails]

### Which refs a ruleset targets

- `conditions.ref_name.include` is an "Array of ref names or patterns to include. One of these patterns must match for the condition to pass. Also accepts `~DEFAULT_BRANCH` to include the default branch or `~ALL` to include all branches." [source: rest-rules] ("Create a repository ruleset" body parameter `conditions`)
- Patterns use `fnmatch` syntax in which "the `*` wildcard does not match directory separators (`/`)" [source: creating] (section on `fnmatch` syntax). The guide's example for any number of slashes is `qa/**/*`. It gives no example that ends in `/**`, the form the release and integration rulesets use.
- `refs/heads/integration/**` matches `integration/work-lifecycle`. It matches neither `integration/a/b` nor `integration`. `refs/heads/release/**` matches `release/9.9` and not `release/a/b`. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/rules/branches/<branch>` returned the matching ruleset's rules for the two names with one segment after the prefix and an empty list for the other three, 2026-12-27] A branch name with a second slash after the prefix is outside both rulesets. That endpoint "Returns all active rules that apply to the specified branch. The branch does not need to exist" [source: rest-rules] ("Get rules for a branch")

### What the endpoints return and take

- `GET /repos/{owner}/{repo}/rulesets` returns a summary of each ruleset: `id`, `name`, `target`, `enforcement`, `source`, `source_type`, the timestamps, `node_id` and `_links`. It returns no `rules`, no `conditions` and no `bypass_actors`. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/rulesets`, 2026-12-27] The REST reference documents the list response with those three keys and with `current_user_can_bypass` [source: rest-rules] ("Get all repository rulesets" response schema), so the observation departs from it. Reading a ruleset's rules took one call to the read endpoint for each id.
- The list endpoint returns 30 rulesets a page unless `per_page` asks for more, up to 100. [source: rest-rules] ("Get all repository rulesets") `bootstrap.yml` asks for 100 and reads one page.
- The list endpoint's `includes_parents` parameter defaults to `true`, and its description reads "Include rulesets configured at higher levels that apply to this repository" [source: rest-rules] ("Get all repository rulesets") `bootstrap.yml` passes `includes_parents=false` to match by name among the repository's own rulesets.
- On `PUT /repos/{owner}/{repo}/rulesets/{ruleset_id}` each of the six top-level body parameters is optional: `name`, `target`, `enforcement`, `bypass_actors`, `conditions` and `rules`. [source: rest-rules] ("Update a repository ruleset") Whether an update that leaves `bypass_actors` out keeps the list the ruleset had is [unverified]; `protect-integration-branches.json` states the empty list, which avoids depending on it. No source says that an update with `"bypass_actors": []` removes the actors a ruleset has. It does: `protect-integration-branches` held the admin entry until bootstrap run 52145250825 sent the file with the empty list, and the read endpoint has returned `"bypass_actors": []` for it since. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/rulesets/24065114`, 2026-12-27T17:31Z] [pins: tests/test_branch_protection_contract.py::test_only_the_admin_role_bypasses_and_not_on_integration_branches] Each of the four files here states all six keys, so the comment in `bootstrap.yml` that a PUT replaces the whole ruleset does not depend on what an omitted key does. The apply step discards the response, so only a read shows what an update did.
- `deletion` and `non_fast_forward` are rule types without parameters. Of the first: "Only allow users with bypass permissions to delete matching refs." Of the second: "Prevent users with push access from force pushing to refs." [source: rest-rules] (rule types) GitHub's page of rules describes both for "branches or tags" [source: available] (sections Restrict deletions and Block force pushes), and `protect-release-tags.json` uses both on tags.

### Creating a branch a ruleset targets

- One rule restricts creation, "Restrict creations" in the web form: "If selected, only users with bypass permissions can create branches or tags whose name matches the pattern you specify." [source: available] (section Restrict creations) The REST name is `creation`: "Only allow users with bypass permission to create matching refs." [source: rest-rules] (rule types) Neither the `integration/*` nor the `release/*` ruleset has it; with an empty bypass list it would leave nobody able to create an integration branch. [pins: tests/test_branch_protection_contract.py::test_no_ruleset_restricts_creating_a_branch_of_its_pattern]
- The `pull_request` rule is described as "Require all commits be made to a non-target branch and submitted via a pull request before they can be merged." [source: rest-rules] (rule types) No source says whether creating a matching branch at a commit another branch already holds counts as a change that needs a pull request.
- It does not, as far as GitHub's own record shows. Each of the four integration branches created here in the month before 2026-12-27 has a rule suite with `before_sha` all zeros, `result` `pass`, and `pass` for the `pull_request`, `required_status_checks` and `non_fast_forward` rules of `protect-integration-branches`. Each was created at a commit `main` already held. [observed: `gh api "repos/pvliesdonk/markdown-vault-mcp/rulesets/rule-suites?time_period=month"` and the suite of each creation, among them 6112094167 for `integration/work-lifecycle`, 2026-12-27]
- A push of a merge commit to the same branches reads differently: the suite has `result` `bypass`, with `fail` for the `pull_request` rule. Six such pushes landed in that month, each a merge of `main` into an integration branch made under the owner's account. [observed: the same list filtered with `rule_suite_result=bypass`, and suites 5636829637 and 5723119389 among the six, 2026-12-27] With an empty bypass list that push has no bypass to use.
- What the two observations leave open: the account that created the branches held an `always` bypass. A suite result of `pass` is read here as a creation that needed none; the source gives the values `pass`, `fail` and `bypass` without describing them. [source: rule-suites] (`rule_suite_result`) The empty list is live since bootstrap run 52145250825, and the first integration branch created under it settles this. [unverified]
- `do_not_enforce_on_create` on the status check rule is described as "Allow repositories and branches to be created if a check would otherwise prohibit it." [source: rest-rules] (`required_status_checks` rule parameters) The integration ruleset sets it.
- GitHub's **Update branch** button on a pull request whose head is an integration branch would add a merge of the base to that branch with no pull request. Whether the `pull_request` rule refuses it for an account without a bypass is [unverified]; pressing it on a final pull request shows it, now that the empty list is live.

### Comparing the live state with the files

- The read endpoint returns more keys than a ruleset file states: `id`, `source`, `source_type`, `created_at`, `updated_at`, `node_id`, `_links` and `current_user_can_bypass` beside the six of the file. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/rulesets/20906673 --jq keys`, 2026-12-27] `scripts/check_protection.py` therefore compares only the keys a file sets. [pins: tests/test_check_protection.py::test_live_state_with_extra_fields_and_another_order_matches]
- With the files as they are on `main` at `ba27a673d` and the eight merge settings, the script reports no difference from the live state. With the files of the branch that carries #2934, #2936, #2941 and #2942 it reports nine: the empty bypass list of `protect-integration-branches`, the bypass mode of `protect-main`, the allowed merge methods of both, and the five required checks that gain an `integration_id`. [observed: `python3 scripts/check_protection.py` on the live state fetched with `GET` calls only, 2026-12-27T13:59Z] After bootstrap run 52145250825 applied those files from `main`, it reports no difference again. [observed: the script on the two fetches of `protection-check.yml`, made by hand with the owner's token, 2026-12-27T17:31Z] Whether `RELEASE_TOKEN` can make those two reads is [unverified] until the workflow's first run.
- For a ruleset whose bypass list is empty, the read endpoint returns `"bypass_actors": []` to a caller that may edit the ruleset; it does not leave the key out. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/rulesets/24065114 --jq 'has("bypass_actors"), .bypass_actors'` with the owner's token, 2026-12-27T17:31Z] The script reports a key the file sets and the live ruleset lacks as a difference, so the empty list of `protect-integration-branches.json` matches for that caller and fails for one that gets no list, as the next claim shows. [pins: tests/test_check_protection.py::test_a_missing_key_is_reported]
- A caller that may not edit the rulesets gets no `bypass_actors` at all: a request without a token returns the ruleset with neither that key nor `current_user_can_bypass`. [observed: `curl https://api.github.com/repos/pvliesdonk/markdown-vault-mcp/rulesets/20906673`, 2026-12-27T14:29Z] The script then reports the key as missing for each ruleset, so the check fails where it could not read the lists. [pins: tests/test_check_protection.py::test_a_missing_key_is_reported]

### The record of rule evaluations

- `GET /repos/{owner}/{repo}/rulesets/rule-suites` "Lists suites of rule evaluations at the repository level." It takes a `ref`, a `time_period` of `hour`, `day`, `week` or `month` (default `day`), an `actor_name` and a `rule_suite_result` of `pass`, `fail`, `bypass` or `all`. [source: rule-suites] ("List repository rule suites") `month` is the longest period it takes.
- `GET /repos/{owner}/{repo}/rulesets/rule-suites/{rule_suite_id}` returns the suite with one entry for each rule evaluated: the ruleset it came from, the rule type and a result. [observed: suite 6112094167, 2026-12-27] Both calls only read.
- A merge through a pull request whose required checks passed is recorded with `result` `pass`, also when the merging account holds an `always` bypass. The merge of #3019 into `main` is suite 6125745979, with `pass` for the `required_status_checks`, `pull_request`, `non_fast_forward` and `deletion` rules of `protect-main`; the bypass was `always` until bootstrap applied the new file 26 seconds later. The 25 merges into `integration/work-lifecycle` of that day are `pass` as well. [observed: the list for each ref with `time_period=day` and suites 6125745979 and 6124095779, 2026-12-27T17:32Z] That fits the reading above of `pass` as an evaluation that used no bypass; the source still does not describe the values.

## Where this project departs from the subject

Nowhere: the four ruleset files use documented keys and rule types only, and the settings file documented parameters only.

## Not covered

- Whether an account with a bypass can merge with a method the `pull_request` rule does not allow. A pull request merged that way by the owner would show it.
- The response codes of the create and update endpoints, which decide whether the bootstrap step fails. The REST reference lists them.
