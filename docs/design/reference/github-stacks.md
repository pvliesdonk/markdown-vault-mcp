---
type: Reference
title: How GitHub stacks pull requests
description: What makes a chain of pull requests a GitHub stack, how one is linked, and what merging, rebasing and CI do with it.
subject_version: "gh-stack documentation and source at 80b6d6e (2026-11-16), the gh-stack extension 0.3.0, GitHub's product documentation at 4810584f (2026-12-31), and GitHub.com as observed on 2026-12-26, 2026-12-27 and 2026-12-31"
valid_for: "GitHub.com stacked pull requests as documented on 2026-12-31; re-research when GitHub's changelog announces a change to them"
generated:
  by: process:researching-references
  at: 2026-12-26T21:44:38+01:00
stale_after: 2027-06-26T21:44:38+01:00
verified:
  - by: process:researching-references
    at: 2026-12-26T22:11:14+01:00
  - by: process:researching-references
    at: 2026-12-26T22:31:51+01:00
  - by: process:researching-references
    at: 2026-12-26T23:09:28+01:00
  - by: process:researching-references
    at: 2026-12-27T18:11:27+00:00
  - by: process:researching-references
    at: 2026-12-31T18:45:01+00:00
status: stable
sources:
  - id: overview
    title: "GitHub Stacked PRs: Overview"
    resource: https://github.com/github/gh-stack/blob/80b6d6e910cc1b7eaa26b961d7721ade21084fed/docs/src/content/docs/introduction/overview.md
    accessed: 2026-12-26
  - id: questions
    title: "GitHub Stacked PRs: FAQ"
    resource: https://github.com/github/gh-stack/blob/80b6d6e910cc1b7eaa26b961d7721ade21084fed/docs/src/content/docs/faq.md
    accessed: 2026-12-26
  - id: web-guide
    title: "GitHub Stacked PRs: Stacked PRs in the GitHub UI"
    resource: https://github.com/github/gh-stack/blob/80b6d6e910cc1b7eaa26b961d7721ade21084fed/docs/src/content/docs/guides/ui.md
    accessed: 2026-12-26
  - id: rest-api
    title: "GitHub Stacked PRs: REST API"
    resource: https://github.com/github/gh-stack/blob/80b6d6e910cc1b7eaa26b961d7721ade21084fed/docs/src/content/docs/reference/rest-api.md
    accessed: 2026-12-26
  - id: merge-api
    title: "GitHub Stacked PRs: Merge API"
    resource: https://github.com/github/gh-stack/blob/80b6d6e910cc1b7eaa26b961d7721ade21084fed/docs/src/content/docs/reference/merge-api.md
    accessed: 2026-12-26
  - id: commands
    title: "GitHub Stacked PRs: CLI reference"
    resource: https://github.com/github/gh-stack/blob/80b6d6e910cc1b7eaa26b961d7721ade21084fed/docs/src/content/docs/reference/cli.md
    accessed: 2026-12-26
  - id: submit-go
    title: "gh-stack, cmd/submit.go"
    resource: https://github.com/github/gh-stack/blob/80b6d6e910cc1b7eaa26b961d7721ade21084fed/cmd/submit.go
    accessed: 2026-12-26
  - id: link-go
    title: "gh-stack, cmd/link.go"
    resource: https://github.com/github/gh-stack/blob/80b6d6e910cc1b7eaa26b961d7721ade21084fed/cmd/link.go
    accessed: 2026-12-26
  - id: merge-go
    title: "gh-stack, cmd/merge.go"
    resource: https://github.com/github/gh-stack/blob/80b6d6e910cc1b7eaa26b961d7721ade21084fed/cmd/merge.go
    accessed: 2026-12-26
  - id: git-rebase
    title: "git-rebase(1), read as `git help rebase` of git 2.98.0"
    resource: https://git-scm.com/docs/git-rebase
    accessed: 2026-12-26
  - id: docs-reference
    title: "GitHub Docs: Stacked pull requests (reference)"
    resource: https://github.com/github/docs/blob/4810584fb4e8cbac9a162cda0bdcad0b35de0dea/content/pull-requests/reference/stacked-pull-requests.md
    accessed: 2026-12-31
  - id: docs-merging
    title: "GitHub Docs: Merging stacked pull requests"
    resource: https://github.com/github/docs/blob/4810584fb4e8cbac9a162cda0bdcad0b35de0dea/content/pull-requests/how-tos/merge-and-close-pull-requests/merging-stacked-pull-requests.md
    accessed: 2026-12-31
  - id: docs-troubleshooting
    title: "GitHub Docs: Troubleshooting stacked pull requests"
    resource: https://github.com/github/docs/blob/4810584fb4e8cbac9a162cda0bdcad0b35de0dea/content/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-stacked-pull-requests.md
    accessed: 2026-12-31
  - id: docs-managing
    title: "GitHub Docs: Managing stacked pull requests"
    resource: https://github.com/github/docs/blob/4810584fb4e8cbac9a162cda0bdcad0b35de0dea/content/pull-requests/how-tos/create-pull-requests/managing-stacked-pull-requests.md
    accessed: 2026-12-31
  - id: docs-commands
    title: "GitHub Docs: Stacked pull requests CLI commands"
    resource: https://github.com/github/docs/blob/4810584fb4e8cbac9a162cda0bdcad0b35de0dea/content/pull-requests/reference/stacked-prs-cli-commands.md
    accessed: 2026-12-31
  - id: docs-graphql
    title: "GitHub Docs: GraphQL reference, pull requests"
    resource: https://docs.github.com/en/graphql/reference/pulls
    accessed: 2026-12-31
  - id: changelog
    title: "GitHub Changelog: Stacked pull requests generally available (2026-10-06)"
    resource: https://github.blog/changelog/2026-10-06-stacked-pull-requests-generally-available
    accessed: 2026-12-31
---

# How GitHub stacks pull requests

#2689 had #2688's branch as its base and merged 46 seconds after it, and its
merge commit never reached `main`. This page records what GitHub treats as a
stack, so that the `stacking-prs` skill opens one that lands whole and tells
the owner only what GitHub does with it.

The documentation read here is the source of the `gh-stack` documentation
site, in the extension's repository, at the commit its default branch had on
2026-12-26. The observations come from this repository: the unlinked chain
#2688 and #2689, stack 2947 (pull requests #2938, #2946 and #2948), which
was linked, reviewed and merged on 2026-12-26, stack 2973, whose 23 pull
requests were merged into an integration branch on 2026-12-27, and stack 3261
(#3259, #3260 and #3263), which was rebased on GitHub and merged by auto-merge
on 2026-12-31.

GitHub's product documentation was read on 2026-12-31. It contradicts the FAQ
in the extension's own documentation, which still says that stacks have neither
auto-merge nor bypass. On auto-merge, the merge of stack 3261 agrees with the
product documentation. The other claims cited to that FAQ (`questions`) were
compared with the product documentation on the same day:

- It says the same on forks, reordering, the atomic merge, the squash commits,
  the rebase after a partial merge, the requirements on every lower pull
  request, a closed one in the middle, and rules and workflows running as if on
  the trunk. [source: docs-reference] [source: docs-merging] [source:
  docs-managing] [source: docs-troubleshooting]
- It was not found to cover the limit of 100, the drafts `link` creates, the
  `--onto` rebase on the server, or the `opened` event. Those rest on the
  extension's documentation.

## Scope

- Covers: linking a chain into a stack and reading it back, the extension's
  commands, merging, rebasing and CI.
- Does not cover: local work with `gh stack` beyond tracking a stack's
  branches and rebasing them (moving and reordering layers, for one),
  webhooks, and the merge queue, which no branch here uses.
- Depended on by: `.agents/skills/stacking-prs/SKILL.md`.
- Not pinned: no test here can open or merge a pull request.

## Claims

### What makes a chain a stack

- A stack is two or more pull requests in one repository. The bottom one
  targets the stack's trunk, which can be any branch. Each other one targets
  the branch of the pull request below it. [source: overview] (section "What
  Is a Stack?") [observed: stack 2973 has an integration branch as its
  trunk; `stack.base.ref` reads `integration/work-lifecycle` on #2968 and
  #2972, which held positions 1 and 2 of 2 when the stack was linked]
- A stack holds at most 100 pull requests, and forks cannot take part.
  [source: questions] (sections "How many PRs can a stack contain?" and "Can
  stacks be created across forks?")
- Chained bases alone do not make a stack. For open pull requests whose
  branches line up, GitHub shows a banner that offers to link them; they are
  stacked once someone confirms. [source: web-guide] (section "Turning Existing PRs into a
  Stack")
- A pull request in a stack has a `stack` object in the REST API, with the
  stack's number, its size and the pull request's position, where 1 is the
  bottom. For any other pull request the field is `null`. [source: rest-api]
  (section "The `stack` object on Pull Requests") [observed: `gh api
  repos/pvliesdonk/markdown-vault-mcp/pulls/2946 --jq .stack` gives number
  2947, position 2, size 3 and base `main`; the same call for #2689 and for
  #2958, which stands alone, gives nothing]
- A stack's number is never also a pull request's number. [source:
  commands] (`gh stack link`: "stack and PR numbers never overlap") Here a
  new stack took the next number of the issue and pull request sequence.
  [observed: stack 2947 was created between pull requests #2946 and #2948]
- **An unlinked chain merges as separate pull requests, each into its own
  base.** #2689 was never linked: its `stack` is `null`, its base is still
  #2688's branch, and its merge commit `40d813399` is not an ancestor of
  `main`. [observed: `gh pr view 2688` and `2689` for base and merge time;
  `git merge-base --is-ancestor 40d81339 origin/main` fails, 2026-12-26]

### Reading and linking through the REST API

- `GET /repos/{owner}/{repo}/stacks` lists stacks, newest first;
  `?pull_request=N` finds the one that holds a pull request.
  `GET .../stacks/{number}` reads one, with its pull requests from bottom to
  top and `open: false` once all of them are merged or closed. [source:
  rest-api] (sections "The Stacks API" and "The stack resource") [observed: both calls
  for stack 2947, before and after its merge]
- `POST .../stacks` with `{"pull_requests": [bottom, next]}` creates a
  stack from 2 to 100 numbers, bottom first. Each base must be the head
  branch of the one before. [source: rest-api] (section "Create a stack")
- `POST .../stacks/{number}/add` with `{"pull_requests": [N]}` puts pull
  requests on top; send only the new ones. [source: rest-api] (section "Add pull
  requests to a stack")
- `POST .../stacks/{number}/unstack`, without a body, takes the open, draft
  and closed pull requests out. Merged and queued ones stay. [source:
  rest-api] (section "Unstack") [source: web-guide] (section "Dissolving the Stack")
- The Stacks API has those five calls only, and none of them reorders a
  stack or removes one pull request. [source: rest-api]
- To reorder a stack, unstack it and create it again, or use
  `gh stack modify`, which opens an interactive terminal UI. [source:
  questions] (section "How can I modify my stack?")
- The create, add and unstack calls were not made from this repository.
  [unverified: stack 2947 was linked with the extension; one `POST` on a
  throwaway chain would settle each]

### The extension

- `gh stack link A B C` links existing pull requests or branches without
  local tracking, and only ever adds to a stack. For a branch it is given it
  pushes the branch and opens a draft when none exists; a base that does not
  match the chain is corrected. Given a stack number first, it puts the rest
  on top of that stack. [source: commands] (`gh stack link`) [source:
  questions] ("it creates draft PRs by default") [observed:
  `gh stack link 2938 2946` created stack 2947 from two open drafts, and
  `gh stack link 2947 2948` added a third; neither pull request's title,
  body or draft state changed]
- **Given pull requests or branches, `link` sets the base of the bottom
  one: to `--base`, or without the flag to the repository's default
  branch. It changes an existing pull request whose base differs.** That
  also holds when the list repeats a stack's members to extend it. For a
  stack on any trunk but the default branch, pass `--base <trunk>`.
  [source: commands] ("Base branch for the bottom of the stack (defaults to
  the repository's default branch); ignored when adding to an existing
  stack") [source: link-go] ("Fix base branches for existing PRs with wrong
  bases.") Stack 2947's trunk was the default branch, so no base changed
  there. Stack 2973 was created with `--base integration/work-lifecycle`,
  the base its bottom pull request had already. [observed: the base of
  #2968 read `integration/work-lifecycle` before and after `gh stack link
  --base integration/work-lifecycle 2968 2972`]
- Given a stack number first, `link` never changes the base of a pull
  request that is in the stack already. It ignores `--base`, and gives only
  the pull requests it puts on top their base. [source: link-go] ("its base
  is fixed by the existing stack")
- `link --open` marks the pull requests it is given ready for review.
  [source: commands] ("Mark new and existing PRs as ready for review")
- `gh stack init --base <trunk> <branch>` starts tracking a stack locally
  and adopts a branch that exists. `gh stack add <branch>` creates the
  branch at the current commit, puts it on top of the stack and checks it
  out; it has to be run from the stack's top branch. [source: commands]
  ("existing branches are adopted automatically" and "Must be run while on
  the topmost branch of a stack")
- `link` refuses a pull request that is merged, closed, queued or set to
  auto-merge. [source: link-go] ("Merged, closed, queued, and
  auto-merge-enabled PRs are rejected.")
- `gh stack submit --auto` pushes every active branch of the stack it tracks
  locally and links their pull requests, opening a draft for each branch
  that has none. [source: commands] (`gh stack submit`: "With `--auto`, new PRs are
  created as **drafts** unless you pass `--open`.") The title is the
  commit's subject when the branch has one commit, otherwise words made from
  the branch's name; the body is the repository's pull request template,
  unfilled, when there is one. [source: submit-go] (`defaultPRTitleBody`,
  `generatePRBody`)
- `gh stack submit --open` opens new pull requests as ready for review and
  marks the existing ones in the stack ready too. [source: commands] ("Create new
  PRs as ready for review instead of drafts, and mark existing PRs as ready
  for review")
- `gh stack push`, `submit`, `sync` and `link` each send several branches in
  one `git push`. [source: commands] ("Pushes every active branch (excluding
  merged and queued branches) in one atomic `git push`") This project's
  `self-review` pre-push check reads every branch of such a push
  ([pre-commit and the refs of a push](pre-commit-pre-push.md)).
- `gh stack sync` rebases the stack's branches when the trunk has moved, and
  then pushes them. [source: commands] (`gh stack sync`: "rebases all stack
  branches onto their updated parents (only if trunk moved)")

### Merging

- Merging a pull request in a stack merges every unmerged one below it too.
  A direct merge is one atomic operation: all of them land, or none. [source: questions] (section "Do all PRs get merged at once or one at a time?")
- A squash merge writes one commit for each pull request. [source: questions]
  (section "How does squash merge work?") [observed: stack 2947 was merged at the
  top; #2938, #2946 and #2948 show `mergedAt` 20:20:41Z, 20:20:42Z and
  20:20:43Z, and `main` gained three consecutive squash commits,
  `2b5a3d8aa`, `a4c946654` and `ba27a673d`, each the parent of the next]
- Pull requests merged together keep the base they had: only the lowest
  names the trunk. The base does not tell whether the work reached the
  trunk; the merge commit does. [observed: after that merge #2946 still
  has `ci/2931-owner-only-mention` as its base, and its merge commit
  `a4c946654` is on `main`]
- A closing keyword in each pull request's body closes its issue at that
  merge. [observed: #2931 closed at 20:20:42Z and #2930 at 20:20:44Z]
- A stack whose trunk is an integration branch leaves the same result: one
  squash commit for each pull request, with every base kept. Stack
  2973 had 23 pull requests on `integration/work-lifecycle`: `mergedAt` runs
  from 15:08:07Z for #2968 to 15:08:27Z for #3018 on 2026-12-27, and the
  branch gained 23 consecutive squash commits, `12b93a30d` to `c420593f2`,
  each the parent of the next. The 22 pull requests above the lowest kept
  the base they had, and all 23 head branches still exist. [observed: `gh pr
  view <n> --json mergedAt,mergeCommit,baseRefName,headRefName` for each,
  `git ls-remote origin` for each head and `git log --first-parent
  ba27a673d..c420593f2`, 2026-12-27T17:34Z]
- On such a trunk the closing keywords do nothing at the stack's merge. The
  18 issues those bodies name stayed open until merge commit `2b5b6146b`
  brought the squash commits to `main`, and closed then, between 17:29:26Z
  and 17:29:33Z. [observed: `gh issue view <n> --json closedAt` for each,
  2026-12-27T17:34Z; #3019 has `mergedAt` 17:29:24Z]
- GitHub recorded one rule suite on the trunk for each of the 23, each with
  `result` `pass`. Their 23 `before_sha` values are the trunk's tip and the
  heads of the 22 lower pull requests. No `after_sha` is a commit the branch
  holds or a ref names. Each is a commit with two parents, the suite's
  `before_sha` and the head of the pull request being merged, with the
  message `Merge <head> into <before_sha>` and the tree of that pull
  request's squash commit; their committer dates run from 15:07:36Z to
  15:07:56Z, before the first `mergedAt`. [observed: `gh api
  "repos/pvliesdonk/markdown-vault-mcp/rulesets/rule-suites?ref=refs/heads/integration/work-lifecycle&time_period=day"`,
  suite 6124095779, `gh api repos/pvliesdonk/markdown-vault-mcp/commits/<after_sha>`
  for each of the 23, `git log --first-parent --format=%T
  ba27a673d..c420593f2` and `git ls-remote origin`, 2026-12-27T18:11Z] Why a suite names that commit
  and not the squash commit is [unverified]; the documentation read here
  does not say.
- The head branches stay after the merge when the repository does not delete
  them. [observed: the three branches of stack 2947 still exist;
  `delete_branch_on_merge` is `false`]
- After a partial merge, GitHub points the lowest unmerged pull request at
  the trunk and runs a cascading rebase over the remaining branches.
  [source: questions] (section "Can I merge
  only part of a stack? What happens to the remaining unmerged PRs?") Not
  seen here: stack 2947 was merged whole. [unverified: the first partial
  merge of a stack here would show the base change and the force-push]
- After a squash merge that rebase runs as `git rebase --onto <squash commit>
  <old tip of the merged branch> <branch>`, in the extension and on the
  server alike. [source: questions] (section "How does squash merge work?")
- Every pull request being merged, and every one below it, must meet the
  rules of the stack's trunk. [source: questions] (section "Do all previous
  PRs need to be passing checks before I can merge?")
- The history between the branches of a stack must be linear before it can be
  merged. A stack whose trunk has moved ahead is not linear: the merge box
  shows "Rebase stack", "and you'll need to rebase the stack before you can
  merge". [source: docs-merging] (section "Merge requirements") [source:
  docs-reference] (section "Linear history": "a strict requirement for
  merging") Stack 3261 was rebased first and then merged. [observed: `main`
  moved from `ebdb45ccc` to `e51dbf35d` after the stack was cut, and GitHub
  gave all three pull requests the merge state `BEHIND`] [unverified: nobody
  tried to merge it before the rebase, so the refusal itself was not seen]
- **Auto-merge on a pull request in a stack covers that one and every one
  below it. They merge together, once all of them meet the requirements.**
  [source: docs-reference] (section "Auto-merge") [observed: the timelines of
  #3259, #3260 and #3263 each show `auto_squash_enabled` at 18:19:16Z; they
  show `mergedAt` 18:26:58Z, 18:26:59Z and 18:26:59Z, and `main` gained the
  squash commits `bb51de69b`, `046af33f3` and `5b41bdbd6`, each the parent of
  the next]
- "Rebase stack" does not switch auto-merge off. [observed: each of the three
  timelines shows `head_ref_force_pushed` at 18:19:23Z, seven seconds after
  auto-merge was set, and nobody set it again]
- `autoMergeRequest` was set on the top pull request only, and was `null` on
  the two below. To know whether a lower one will merge by itself, read the
  ones above it or its timeline. [observed: `gh pr view <n> --json
  autoMergeRequest` for the three, before their merge]
- In GraphQL, `enablePullRequestAutoMerge` takes `includeStack`: "Enable
  auto-merge for this pull request and any eligible pull requests below it in
  the stack." [source: docs-graphql] (`EnablePullRequestAutoMergeInput`) Not
  tried here, because merging is the owner's.
- While auto-merge waits, GitHub keeps trying the merge, and each failed try
  leaves rule suites on the trunk with `result` `bypass`. That word does not
  mean that a rule was skipped: nothing merged until `CI Success` had passed
  on all three. A try stops at the lowest pull request that fails, and the
  ones below that get `pass` although they do not merge. [observed:
  `gh api "repos/pvliesdonk/markdown-vault-mcp/rulesets/rule-suites?ref=refs/heads/main&time_period=day"`
  lists 24 suites with `bypass` between 18:19:18Z and 18:26:37Z, each with
  `required_status_checks` failed; the last try, at 18:26:58Z, left three,
  6218923291, 6218923300 and 6218923308, all `pass`] [unverified: why GitHub
  calls them `bypass`; the owner who set auto-merge does hold a bypass on
  `main`]
- Someone with bypass permission can use it to merge the lowest unmerged pull
  request, and not the whole stack. [source: docs-reference] (section "Merge
  requirements") [source: changelog] The page on the extension's commands says
  of `gh stack merge` that merge requirements cannot be bypassed. [source:
  docs-commands] (`gh stack merge`) Not tried here.
- A closed pull request in the middle blocks every one above it. [source: questions] (section "What happens if you close a PR in the middle of the stack?")
- `gh stack merge` merges the whole stack, or up to the pull request it is
  given. In an interactive terminal it asks first; in any other, or with
  `--yes`, it merges without asking. [source: commands] (`gh stack merge`) It
  refuses a pull request that is a draft or closed, and one of those partway
  up blocks everything above it. [source: merge-go] ("A draft or closed pull
  request partway up the stack blocks everything")
- The older merge calls, REST and GraphQL, do not merge a stack.
  `PUT .../pulls/{number}/merge-async` does. Without a `merge_method` it
  makes a merge commit, and a `pending` answer has to be polled, because the
  rules are checked only when the merge runs. [source: merge-api] Not tried
  here, because merging is the owner's.

### Rebasing and CI

- Rules, required checks and `pull_request` workflows are evaluated as if
  each pull request targets the stack's trunk, so a workflow limited to that
  branch runs for every layer. [source: questions] (sections "How are
  branch protection rules evaluated for Stacked PRs?" and "How do GitHub
  Actions work with Stacked PRs?") [observed: `ci.yml` runs on pull requests into `main`,
  `release/**` and `integration/**` only; on #2946, whose base was
  `ci/2931-owner-only-mention`, the workflows CI, CodeQL, Documentation and
  SPA Source Check all ran on the head `ecb0098a1` and succeeded]
- Joining a stack started those workflows on the pull request's head, with
  no push after the pull request opened. [observed: #2946 opened at
  18:23:38Z, its timeline shows `added_to_stack` at 18:23:55Z, and its
  first CI run was created at 18:23:57Z; for #2948 the three times are
  19:17:43Z, 19:18:03Z and 19:18:05Z; for #2972, in stack 2973 on an
  integration branch, they are 22:07:10Z, 22:08:13Z and 22:08:16Z]
- Joining stack 2973 started no new run on its bottom pull request, whose
  checks had already run. [observed: #2968 joined at 22:08:13Z; at 22:35Z
  the newest CI run on its head was still the one from 21:34:29Z]
- An unlinked chain gets none of that above its bottom pull request: its
  upper pull requests target a feature branch, which those filters do not
  name. [observed: the `pull_request` trigger of `ci.yml`]
- Joining a stack happens after a pull request is opened, so the `opened`
  event never carries the `stack` object; a `stacked` action fires when it
  joins. [source: questions] (section "Why isn't the `stack` object in my
  `pull_request.opened` webhook?")
- When the trunk or a lower branch has moved, "Rebase stack" in the merge
  box rebases every unmerged branch, bottom first, onto the latest trunk and
  force-pushes them; CI runs again on each. [source: web-guide] (section
  "Rebasing from the UI")
- The commits "Rebase stack" makes are signed by GitHub. [source:
  docs-reference] (section "Rebasing") [source: docs-merging] (section "Merge
  requirements") [observed: the heads it made in stack 3261, `ee2cb8994`,
  `4cf288801` and `847954e44`, are `verified` with committer `GitHub` in `gh
  api repos/pvliesdonk/markdown-vault-mcp/commits/<sha>`] Two other texts say
  that they are not signed. [source: docs-managing] (section "Rebasing from
  the GitHub website") [source: web-guide] (section "Rebasing from the UI")
- "Rebase stack" keeps an approval when the diff does not change, also under
  the rule that dismisses stale approvals. [source: docs-reference] (section
  "Rebasing") Not seen here: no rule on `main` asks for an approval.
- `gh stack rebase` does the same locally and pushes nothing. [source:
  web-guide] ("After rebasing locally, you can force push your updated
  branches with") With `--no-trunk` it only rebases the stack's branches
  onto each other: it fetches nothing and leaves the trunk out. [source:
  commands] (`gh stack rebase`)
- **`git rebase --update-refs` moves the branches that point into the
  rebased range, but not one that is checked out in another worktree. It
  reports nothing about a branch it left.** [source: git-rebase] ("Any branches
  that are checked out in a worktree are not updated in this way.")
  [observed: git 2.98.0, a throwaway repository with branches `a`, `b` and
  `c` in a chain and `b` checked out in a second worktree: after a new
  commit on `a`, `git rebase --update-refs a` from `c` exited 0 and moved
  `c`, and `b` kept its old commit]
- When a stack's base branch is deleted, GitHub moves the stack to a new
  base and does not rebase its branches. [source: commands] (`gh stack sync`)

## Where this project departs from the subject

- The documentation offers merging part of a stack. Here the owner merges a
  stack whole, from the top, when every layer is settled (#2932).
- `submit --open` is not used: a pull request leaves draft one at a time,
  when it is finished, because that is when its one automatic review runs
  (`AGENTS.md`, "PR Discipline").
- `gh stack submit` and `sync` are not used. Pull requests are opened one by
  one, each with its own description, and linked with `gh stack link`; and a
  settled pull request is not rebased unless the owner asks (#2932).

## Not covered

- How the owner started the merge of stack 2973. Only its result was read.
- What `gh stack submit` and `gh pr merge --auto` do with auto-merge on a
  stack. Neither is used here.
- What `delete_branch_on_merge` does to a stack or to an unlinked chain. The
  setting is off.
- Whether GitHub accepts a stack merge with a merge commit under this
  repository's rulesets. Stacks 2947, 2973 and 3261 were squash-merged.
