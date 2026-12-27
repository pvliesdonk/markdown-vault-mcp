---
type: Reference
title: Which pull request GitHub lists for a commit
description: What the REST endpoint for the pull requests of a commit returns for a commit on the default branch, and which commit a merged pull request records as its merge.
subject_version: "GitHub's REST reference for commits and for pull requests at API version 2026-03-10, as read on 2026-12-27; observations made through API version 2022-11-28"
valid_for: "GitHub.com, REST API versions 2022-11-28 and 2026-03-10"
generated:
  by: process:researching-references
  at: 2026-12-27T07:37:54+00:00
stale_after: 2027-06-27T07:37:54+00:00
verified:
  - by: process:researching-references
    at: 2026-12-27T07:45:02+00:00
status: stable
sources:
  - id: rest-commits
    title: REST API endpoints for commits
    resource: https://docs.github.com/en/rest/commits/commits
    accessed: 2026-12-27
  - id: rest-pulls
    title: REST API endpoints for pull requests
    resource: https://docs.github.com/en/rest/pulls/pulls
    accessed: 2026-12-27
---

# Which pull request GitHub lists for a commit

This page records how GitHub tells which pull request was merged as a given commit, as far as `scripts/check_merge_method.py` depends on it. The script asks for each merge commit a push added to `main`.

## Scope

- Covers: the endpoint that lists the pull requests of a commit, for a commit on the default branch; the `merge_commit_sha` of a merged pull request.
- Does not cover: commits that are not on the default branch.
- Does not cover either: the GraphQL `associatedPullRequests` connection. The script does not use it.
- Depended on by: `scripts/check_merge_method.py` (`_pulls_of_commit` and `source_branch`); `docs/contribute/repository-protection.md` ("Merge methods").

## Claims

### The pull requests of a commit

- `GET /repos/{owner}/{repo}/commits/{commit_sha}/pulls` "Lists the merged pull request that introduced the commit to the repository. If the commit is not present in the default branch, it will return merged and open pull requests associated with the commit." [source: rest-commits] ("List pull requests associated with a commit")
- For a merge commit on `main`, the list held the one pull request that was merged as it, and none of the open pull requests whose branches contain the commit. [observed: `gh api repos/pvliesdonk/markdown-vault-mcp/commits/<sha>/pulls` on 2026-12-27 for `5f6dc321c` (#2834), `2766074e1` (#2208) and `35123c4f4` (#2871); a dozen open pull requests of that day had `5f6dc321c` in their history]
- For a merge commit on `main` that is no pull request's merge, the list was empty. [observed: the same call on 2026-12-27 for `7068c35df`, which was made by hand] [pins: tests/test_check_merge_method.py::test_a_commit_without_pull_request_has_no_source_branch]
- The endpoint returns 30 pull requests a page unless `per_page` says otherwise, with a maximum of 100. [source: rest-commits] (parameters of the endpoint) The script reads the first page only.
- Each entry is a pull request as the pull request endpoints give it, with `merge_commit_sha`, `head.ref` and `head.repo.full_name`. [observed: the same calls]
- `head.repo` is `null` when the fork a pull request came from has been deleted. [unverified] A call for the merge commit of such a pull request would show it; the script treats that case as a fork. [pins: tests/test_check_merge_method.py::test_a_branch_of_a_fork_is_named_as_a_fork]

### The merge commit of a merged pull request

- After a merge the value of `merge_commit_sha` depends on the method. For a pull request merged as a merge commit it is the SHA of that merge commit. [source: rest-pulls] ("Get a pull request") [pins: tests/test_check_merge_method.py::test_the_head_branch_of_the_pull_request_merged_as_the_commit, tests/test_check_merge_method.py::test_a_pull_request_merged_as_another_commit_is_not_the_source]
- For a squash it is the SHA of the squashed commit on the base branch. For a rebase merge it is the commit that the base branch was updated to. [source: rest-pulls] ("Get a pull request")
- In the three observed answers above, `merge_commit_sha` was the commit that was asked about. [observed: the same calls, comparing `.merge_commit_sha` with the commit]

## Where this project departs from the subject

Nowhere. The script keeps one guard the documentation does not ask for: it takes a listed pull request only when its `merge_commit_sha` is the commit.

## Not covered

- How soon after a merge the endpoint lists the pull request. The `Merge method` job asks within minutes of the push; a first run on `main` will show whether that is soon enough, and a re-run asks again.
- What the list holds for a merge commit that was made by hand and pushed, when GitHub then marks the pull request of the merged branch as merged.
