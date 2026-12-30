---
type: Reference
title: GitHub Actions CI mechanics
description: How GitHub Actions and required status checks behave for a CI pipeline, as documented on 2026-12-09 — events and the tree each tests, skipped jobs and required checks, matrices, concurrency, runners and limits, caching, timeouts, reusable workflows, artifacts, schedules and merge queues.
subject_version: "GitHub Docs as of 2026-12-09"
valid_for: "GitHub Actions as documented 2026-12"
generated:
  by: process:researching-references
  at: 2026-12-09T15:47:00+00:00
stale_after: 2027-06-09T00:00:00+00:00
verified:
  - by: process:researching-references
    at: 2026-12-09T16:05:17+00:00
  - by: process:researching-references
    at: 2026-12-09T16:13:00+00:00
status: stable
sources:
  - id: gh-events
    title: 'GitHub Docs, "Events that trigger workflows"'
    resource: https://docs.github.com/en/actions/writing-workflows/choosing-when-your-workflow-runs/events-that-trigger-workflows
    accessed: 2026-12-09
  - id: gh-syntax
    title: 'GitHub Docs, "Workflow syntax for GitHub Actions"'
    resource: https://docs.github.com/en/actions/writing-workflows/workflow-syntax-for-github-actions
    accessed: 2026-12-09
  - id: gh-matrix
    title: 'GitHub Docs, "Running variations of jobs in a workflow"'
    resource: https://docs.github.com/en/actions/writing-workflows/choosing-what-your-workflow-does/running-variations-of-jobs-in-a-workflow
    accessed: 2026-12-09
  - id: gh-troubleshoot
    title: 'GitHub Docs, "Troubleshooting required status checks"'
    resource: https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/collaborating-on-repositories-with-code-quality-features/troubleshooting-required-status-checks
    accessed: 2026-12-09
  - id: gh-protected
    title: 'GitHub Docs, "About protected branches"'
    resource: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches
    accessed: 2026-12-09
  - id: gh-mq
    title: 'GitHub Docs, "Managing a merge queue"'
    resource: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue
    accessed: 2026-12-09
  - id: gh-concurrency
    title: 'GitHub Docs, "Control the concurrency of workflows and jobs"'
    resource: https://docs.github.com/en/actions/writing-workflows/choosing-what-your-workflow-does/control-the-concurrency-of-workflows-and-jobs
    accessed: 2026-12-09
  - id: gh-runners
    title: 'GitHub Docs, "Choosing the runner for a job"'
    resource: https://docs.github.com/en/actions/how-tos/write-workflows/choose-where-workflows-run/choose-the-runner-for-a-job
    accessed: 2026-12-09
  - id: gh-limits
    title: 'GitHub Docs, "Actions limits"'
    resource: https://docs.github.com/en/actions/reference/limits
    accessed: 2026-12-09
  - id: gh-cache
    title: 'GitHub Docs, "Dependency caching reference"'
    resource: https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching
    accessed: 2026-12-09
  - id: gh-reuse-ref
    title: 'GitHub Docs, "Reusing workflow configurations"'
    resource: https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations
    accessed: 2026-12-09
  - id: gh-artifacts
    title: 'GitHub Docs, "Store and share data with workflow artifacts"'
    resource: https://docs.github.com/en/actions/tutorials/store-and-share-data
    accessed: 2026-12-09
  - id: setup-python
    title: 'actions/setup-python README'
    resource: https://github.com/actions/setup-python/blob/main/README.md
    accessed: 2026-12-09
  - id: setup-uv
    title: 'astral-sh/setup-uv README'
    resource: https://github.com/astral-sh/setup-uv/blob/main/README.md
    accessed: 2026-12-09
---

# GitHub Actions CI mechanics

This reference records how GitHub Actions and GitHub's required status
checks behave, as GitHub's documentation and two setup actions' READMEs
state them on 2026-12-09: which tree each event tests, how skipped jobs and
workflows count against required checks, matrix and concurrency semantics,
runner sizes and platform limits, caching scope, timeouts, reusable
workflows, artifacts, schedules and merge-queue settings. It is the
platform half of [ci-pipeline-design.md](ci-pipeline-design.md), which
records pipeline practice; each page stands on its own sources.

## Scope

- Covers: `pull_request`, `merge_group` and `schedule` semantics; required
  checks against skipped jobs and workflows; strict and loose up-to-date
  modes on classic branch protection; merge-queue settings and failure
  handling; matrices; concurrency groups; hosted runner sizes and
  concurrency limits; job and workflow limits; dependency caching and its
  scoping; reusable-workflow limits; artifacts between jobs.
- Does not cover: what
  [github-integration-branches.md](github-integration-branches.md) already
  establishes (the ruleset up-to-date parameter, the merge queue giving
  "the same benefits" as the up-to-date requirement, the need for
  `merge_group`, merge-queue availability, `pull_request` branch filters
  matching the base branch); larger and self-hosted runners; private
  repository billing rates; GitHub Enterprise Server. The skipped-workflow
  claim below gives a primary GitHub source for that page's `unverified`
  claim that a required check whose workflow never runs blocks the merge.
- Depended on by: No module depends on it; it records established practice
  as the basis for this project's test and CI guidance. This project's
  `.github/workflows/` run on this platform; the page makes no claim about
  those files.

## Claims

### Events and the tree each run tests

- For `pull_request`, `GITHUB_SHA` is the "Last merge commit on the
  `GITHUB_REF` branch" and `GITHUB_REF` is the PR merge branch
  `refs/pull/PULL_REQUEST_NUMBER/merge`. [source: gh-events]
- By default a `pull_request` workflow runs only on `opened`, `synchronize`
  or `reopened`, and "Workflows will not run on `pull_request` activity if
  the pull request has a merge conflict." [source: gh-events]
- When a pull request is created or updated by a workflow using
  `GITHUB_TOKEN`, `pull_request` events with the `opened`, `synchronize` or
  `reopened` activity types "create workflow runs that require approval"; other events triggered with `GITHUB_TOKEN`, except
  `workflow_dispatch` and `repository_dispatch`, "do not create workflow
  runs at all." [source: gh-events]
- `merge_group` "Runs your workflow when a pull request is added to a merge
  queue"; its `GITHUB_SHA` is the "SHA of the merge group".
  [source: gh-events]
- "The `merge_group` event is separate from the `pull_request` and `push`
  events"; without it "The merge will fail as the required status check
  will not be reported." [source: gh-events]
- Scheduled workflows "run on the latest commit on the default branch", at
  most "once every 5 minutes". [source: gh-events]
- Schedules run in UTC by default; "You can optionally specify a timezone
  using an IANA timezone string", and a time skipped by a daylight-saving
  change advances to the next valid time. [source: gh-events]
- The `schedule` event "can be delayed during periods of high loads", high
  load includes "the start of every hour", and "some queued jobs may be
  dropped." [source: gh-events]
- "In a public repository, scheduled workflows are automatically disabled
  when no repository activity has occurred in 60 days."
  [source: gh-events]

### Required checks, skipped jobs and skipped workflows

- A workflow skipped by path filtering, branch filtering or a commit
  message leaves its checks "in a 'Pending' state" that blocks merging;
  GitHub's remedy is "Avoid requiring workflows that can be skipped."
  (Handling skipped but required checks) [source: gh-troubleshoot]
- A job skipped by an `if:` conditional "reports 'Success'". (Handling
  skipped but required checks) [source: gh-troubleshoot]
- A job whose dependency failed is skipped "and may not block merging";
  GitHub advises "Use `always()` with `needs` for required checks that
  depend on other jobs." (Handling skipped but required checks)
  [source: gh-troubleshoot]
- "Successful check statuses are `success`, `skipped`, and `neutral`", and
  required checks "must pass on the latest commit SHA."
  [source: gh-troubleshoot]
- When the test merge commit has a status, it must pass; otherwise the head
  commit must. (Conflicts between head commit and test merge commit)
  [source: gh-troubleshoot]
- A check run created through the API with `GITHUB_TOKEN` can attach to an
  older check suite and not count, because "required status checks only
  evaluate the latest check suite for each workflow"; GitHub recommends a
  commit status, a GitHub App token or a dedicated job instead. (Check runs
  created with `GITHUB_TOKEN` stay "Expected") [source: gh-troubleshoot]
- Checks from a `workflow_dispatch` run on a pull request's head branch "do
  not satisfy a required status check in a branch ruleset"; the eligible
  events are `push`, `pull_request`, `pull_request_review`,
  `pull_request_target`, `deployment` and `deployment_status`, plus
  `merge_group` for merge queues. [source: gh-troubleshoot]
- Among the conditions to check when a required status check blocks
  merging: "A required status check must have completed successfully in the
  chosen repository during the past seven days", and
  "If a check and a commit status have the same name, both must pass when
  that name is required." [source: gh-troubleshoot]

### Up-to-date requirement (classic branch protection)

- In classic branch protection's strict mode the branch "**must** be up to
  date with the base branch before merging", and "This is the default
  behavior for required status checks." (Require status checks before
  merging) [source: gh-protected]
- In loose mode, "Status checks may fail after you merge your branch if
  there are incompatible changes with the base branch."
  [source: gh-protected]
- "Pull requests that are up-to-date and pass required status checks can be
  merged locally and pushed to the protected branch", "without running
  status checks on the merge commit itself." [source: gh-troubleshoot]

### Merge queue

- The queue ensures changes "pass all required status checks when applied
  to the latest version of the target branch and any pull requests already
  in the queue." (About merge queues) [source: gh-mq]
- Re-read on 2026-12-09, the availability banner is unchanged from the
  integration-branches page's reading: "available in any public repository
  owned by an organization, or in private repositories owned by
  organizations using GitHub Enterprise Cloud". [source: gh-mq]
- The banner names only repositories owned by an organization, so a
  repository owned by a personal account, public or private, is not among
  the repositories that can use a merge queue. The repository owner
  confirmed the same banner text on the live page on 2026-12-09. [source: gh-mq]
- "A merge queue will wait for required checks to be reported before it can
  proceed with merging. You must update your CI configuration to trigger
  and report on merge group events when requiring a merge queue."
  Merge-queue and pull-request checks "are coupled and configured under
  branch protection rules or rulesets." [source: gh-mq]
- "A merge queue cannot be enabled with branch protection rules that use
  wildcard characters (`*`) in the branch name pattern." [source: gh-mq]
- Settings include merge method, build concurrency (`merge_group` webhooks,
  between 1 and 100), minimum and maximum group size with a wait time,
  "Only merge non-failing pull requests", and a status-check timeout.
  [source: gh-mq]
- With "Only merge non-failing pull requests" off, a failed pull request can
  merge in a group whose last pull request passed, which "can be useful if
  you have intermittent test failures". [source: gh-mq]
- A queued pull request with "failed required status checks or conflicts
  with the base branch" "will be removed from the queue." (Failing CI)
  [source: gh-mq]
- Jumping to the top of the queue "will cause a full rebuild of all
  in-progress pull requests." [source: gh-mq]

### Matrices

- A matrix strategy creates "multiple job runs that are based on the
  combinations of the variables". [source: gh-matrix]
- `include` expands existing configurations or adds new ones; `exclude`
  removes configurations matching its entries. [source: gh-matrix]
- `strategy.fail-fast` cancels "all in-progress and queued jobs in the
  matrix if any job in the matrix fails. This property defaults to
  `true`." [source: gh-syntax]
- A matrix job with `continue-on-error: true` lets the other matrix jobs
  continue when it fails. [source: gh-syntax]
- Without `max-parallel`, "GitHub will maximize the number of jobs run in
  parallel depending on runner availability." [source: gh-syntax]
- GitHub "does not guarantee the order that matrix jobs will run in". The
  order of the variables decides only the order in which the jobs are
  created. Nothing is said about `max-parallel: 1`.
  Read on 2026-12-30. [source: gh-syntax]
- "A job matrix can generate a maximum of 256 jobs per workflow run", on
  hosted and self-hosted runners alike. [source: gh-limits]

### Concurrency groups

- A concurrency group allows "at most one running job or workflow" at a
  time; by default a newly queued run cancels any existing `pending` run in
  the group. (Using concurrency in different scenarios)
  [source: gh-concurrency]
- `cancel-in-progress: true` also cancels the running job or workflow;
  `queue: max` allows up to 100 pending runs, and combining it with
  `cancel-in-progress: true` "is not allowed and will result in a workflow
  validation error." [source: gh-concurrency]
- Group names are case-insensitive. Waiting runs are processed first in,
  first out by the time each started waiting, but GitHub says "ordering is
  not guaranteed." [source: gh-concurrency]

### Runners, concurrency limits and timeouts

- Public repositories: `ubuntu-latest` and `windows-latest` standard
  runners have 4 CPUs and 16 GB RAM, `macos-latest` (M1) 3 CPUs and 7 GB,
  `ubuntu-slim` 1 CPU and 5 GB; arm64 Linux and Windows have 4 CPUs and
  16 GB. [source: gh-runners]
- Private repositories: `ubuntu-latest` and `windows-latest` have 2 CPUs
  and 8 GB RAM; macOS sizes match the public table. [source: gh-runners]
- "Use of the standard GitHub-hosted runners is free and unlimited on public
  repositories." [source: gh-runners]
- Concurrent jobs on standard hosted runners: Free 20, Pro 40, Team 60
  (5 macOS each), Enterprise 500 (50 macOS). [source: gh-limits]
- A hosted-runner job runs "for up to 6 hours of execution time" (5 days on
  self-hosted); a workflow run is capped at 35 days. [source: gh-limits]
- `timeout-minutes` is "The maximum number of minutes to let a job run
  before GitHub automatically cancels it. Default: 360", within the
  runner's execution-time limit. [source: gh-syntax]
- A workflow run "can be re-run a maximum of 50 times"; a `queue: max`
  concurrency group holds up to 100 runs, beyond which further runs "will
  be rejected." [source: gh-limits]

### Caching

- GitHub removes "cache entries that have not been accessed in over 7
  days"; the default total is "10 GB per repository", beyond which caches
  are evicted oldest access first. [source: gh-cache]
- `actions/cache` searches the current branch first, then "retries the same
  steps on the default branch." (Cache key matching) [source: gh-cache]
- A cache saved by a `pull_request` run "is created for the merge ref
  (`refs/pull/.../merge`)" and "can only be restored by re-runs of the pull
  request. It cannot be restored by the base branch or other pull requests
  targeting that base branch." [source: gh-cache]
- Only `push`, `workflow_dispatch`, `repository_dispatch`, `delete`,
  `registry_package`, `page_build` and `schedule` can write caches in the
  default branch's scope; other events resolving to it (among them
  `pull_request_target`, `issue_comment`, `workflow_run`) can only read.
  GitHub advises a trusted workflow, "for example a CI build triggered by a
  `push` to the default branch", to keep that cache warm, and a
  `cache-mode` key (`read`, `write`, `write-only`, `none`) overrides the
  default. [source: gh-cache]
- "Forks of a repository can create pull requests on the base branch and
  access caches on the base branch." [source: gh-cache]
- Cache operations are rate-limited per repository to 200 uploads, 1,500
  downloads and 400 deletes a minute. [source: gh-limits]
- setup-python's built-in caching supports `pip`, `pipenv` and `poetry`,
  and "caching is turned off by default." [source: setup-python]
- setup-uv's `enable-cache: auto` uses the Actions cache on GitHub-hosted
  runners "except for release, tag push, pull_request_target, and
  workflow_run events"; `save-cache: auto` is "disabled for merge_group
  events". [source: setup-uv]

### Reusable workflows and artifacts

- "You can connect up to ten levels of workflows" and "call a maximum of 50
  unique reusable workflows from a single workflow file"; `GITHUB_TOKEN`
  permissions "can only be the same or more restrictive in nested
  workflows." [source: gh-reuse-ref]
- "Jobs that are dependent on a previous job's artifacts must wait for the
  dependent job to complete successfully", ordered with `needs`; artifacts
  "are considered immutable in `v4`", so the tutorial uploads the changed
  file under a different name.
  (Passing data between jobs in a workflow) [source: gh-artifacts]

## Disagreements between sources

- The up-to-date requirement: "About protected branches" calls strict mode
  "the default behavior for required status checks" on classic branch
  protection [source: gh-protected], while the ruleset form is an opt-in
  parameter, as recorded in
  [github-integration-branches.md](github-integration-branches.md).

## Where this project departs from the subject

Not assessed: this page records practice only.

## Not covered

- Default artifact and log retention and how it limits handing coverage
  data between jobs; "Configuring the retention period for GitHub Actions
  artifacts and logs" is the primary source.
- Fork pull requests: the first-time-contributor approval policy, the
  read-only `GITHUB_TOKEN` and the absence of secrets on `pull_request`
  from forks ("Approving workflow runs from forks", "Security hardening for
  GitHub Actions").
- Rulesets against classic branch protection for required checks (an
  expected source app, bypass lists); "Available rules for rulesets" is the
  primary source.
- Larger runners, self-hosted runners and billing rates for private
  repositories were not researched beyond the sizes and limits above.
