---
description: "How to run an epic on an integration branch and bring it to main in one pull request."
kind: how-to
---

# Integration Branches

An integration branch parks an epic's pull requests until the whole epic is
done, then brings it to `main` in one pull request. A single pull request
and a short stack merge straight to `main`, as long as the agent has no
other pull request of its own open there.

Reach for one in three cases:

- **An epic whose pull requests have to ship together** while unrelated fixes
  keep landing on `main`. Without the branch the release model in the
  `releasing` skill treats an open atomic epic as a dirty trunk. A release
  then waits, or needs a `release/X.Y` branch cut from before the epic
  started. With the epic parked on `integration/<epic>`, trunk stays
  releasable throughout.
- **A stack planned at more than three pull requests.** `main` requires a
  branch to be up to date before it merges. Each merge to `main`, a Renovate
  update included, leaves the stack behind, and a longer stack has more
  branches to update and check again.
- **A second stream of an agent's own work.** An agent keeps one pull
  request, or one stack, that it built itself open to `main` at a time. The
  "PR Discipline" section of `AGENTS.md` has the rule with its reasons. Each
  further stream of its own work gets an integration branch of its own. No
  other pull request is counted. That goes for one that a subagent or
  another agent session built. It also goes for those from Renovate, a
  release or a contributor.

## What this repository provides

- `integration/*` branches are protected: child pull requests need a green
  `CI Success`, and force pushes are blocked. Checks added to the main and release
  rulesets' `required_status_checks` are required only on the final pull
  request to `main`. See
  [Repository Protection](repository-protection.md).
- The `integration/*` ruleset names no bypass. Every change is to reach
  the branch through a pull request, a merge of `main` included.
- `ci.yml`, `docs.yml` and `codeql.yml` run on pull requests that target an
  `integration/*` branch, and CI also runs on every push to one. The
  automatic review (`claude-code-review.yml`) runs on the child pull
  requests among them.
- The local structural gate measures a child branch
  against the integration branch it was cut from, not against `main`.
- The release workflows ignore integration branches. Nothing is released
  from one, and merging a child pull request releases nothing.

## Running an epic on an integration branch

1. **Create the branch** from `main` and push it. Status checks are not
   enforced on branch creation. GitHub's record of the integration
   branches created here shows the pull request rule passing as well. The
   account that created them held a bypass then, so the first branch
   created without one is still to confirm it
   (`docs/design/reference/github-rulesets.md`).

    ```bash
    git switch -c integration/<epic> origin/main
    git push -u origin integration/<epic>
    ```

2. **Open the final pull request early**, as a draft from
   `integration/<epic>` to `main`. Its CI runs against `main` on every push,
   so a conflict or a broken build shows up while it is small, and its diff
   is the epic's running total. Its body needs `Closes` only for an issue
   that no child closes. It names the epic with `Refs`: the owner closes
   an epic ([The states of work](work-states.md#epic)).

3. **Target each child pull request at the integration branch** and squash
   merge it, as you would into `main`. The pull request title still has to
   be a conventional commit: the squash commit carries it to `main` later,
   where the changelog reads it.

    In a stack, only the bottom pull request targets the integration branch.
    Each other one targets the branch below it (the `stacking-prs` skill).

    Write `Closes #N` in a child's body for each issue it completes, as in
    a pull request to `main`, and `Refs #N` for an issue it only advances.
    On the child itself GitHub ignores the keyword, because the base is not
    the default branch. No issue shows as linked to the child, and the issue
    is still open after the child's merge. The keyword travels in the squash
    commit, whose message is the body. Once that commit is on `main`, after
    step 5, GitHub closes the issue.

    GitHub reads the keyword wherever it stands in the body. A line such as
    `Fix #N` or `does not close: #N` under what the pull request leaves
    out closes that issue too: write `#N is not fixed here`.

4. **Merge `main` in through a pull request; never rebase.** Bring `main`
   into the integration branch after each release and whenever a conflict
   appears. The `integration/*` ruleset names no bypass, so a push of that
   merge has none to use, from the owner or from anyone else. Make the
   merge on a `sync/<epic>` branch instead:

    ```bash
    git fetch origin
    git switch -C sync/<epic> origin/integration/<epic>
    git merge origin/main
    ```

    What the merge brings in was reviewed on its way into `main`, so the
    pull request gets no automatic review and the size limits do not apply
    to it. Before the push, self-review what nobody has read yet. That is
    the conflicts the merge resolved by hand, and later any commit added
    on top of the merge to turn its CI green. Git 2.36 and later shows
    both:

    ```bash
    git log --first-parent --remerge-diff -p origin/integration/<epic>..sync/<epic>
    ```

    Record the self-review, which the pre-push hook asks for. Then push
    the branch:

    ```bash
    git push -u origin sync/<epic>
    ```

    Open a draft pull request from `sync/<epic>` into
    `integration/<epic>`. Its title is a conventional commit such as
    `chore: bring main into integration/<epic>`, and its body names the epic
    with `Refs`. It is settled on green CI and on that self-review. The
    owner merges it with **Create a merge commit**. A squash would leave
    the commits of `main` out of the branch's history. The final pull
    request would then still be behind `main`, and the next merge of `main`
    would meet the same changes again.

    A rebase rewrites every child commit already on the branch, so each open
    child pull request would suddenly show its siblings' changes as its own,
    and the reviewed commits would no longer exist. A merge keeps them, and
    it records any conflict resolution where a reviewer can find it.

5. **Finish with a merge commit.** Check first that no child pull request
   is still open. GitHub retargets open children to `main` once the base
   branch is deleted. The `main` ruleset requires the final pull request to
   be up to date with `main`, so bring `main` in through the pull request
   of step 4. GitHub's **Update branch** button on the final pull request
   is no shortcut. It would put the merge on the integration branch with no
   pull request. The ruleset is there to refuse that. Then merge with
   **Create a merge commit** and never with squash.

    knope computes the next version and the changelog from every commit
    reachable from `main` since the last release, including the ones a merge
    commit brings in, and counts each commit once. With a merge commit, the
    changelog keeps one entry per child, and any child's `!` still decides
    the version bump. A squash would collapse the whole epic into the final
    pull request's single title, with the children's `Closes` lines left
    off `main`. It also keeps the project's rule that
    roughly every issue and pull request maps to one commit on `main`: an
    issue or feature pull request is squash-merged, whatever its base, and
    the final pull request is merged with a merge commit.

    CI checks the method after the merge: the `Merge method` job fails on
    `main` when a merge commit came from a pull request whose head is
    neither an `integration/...` branch nor a release port
    ([repository protection](repository-protection.md#merge-methods)).

6. **Delete the branch** through GitHub, or let automatic head-branch
   deletion do it. Deleting it with `git push --delete` while a child pull
   request is still open closes that pull request instead of retargeting
   it.

## Reviewing the final pull request

Every child was reviewed when it merged into the integration branch. The
final review covers what those reviews could not see:

- **Conflict resolutions.** Each merge of `main` into the branch may have
  resolved conflicts by hand. Git 2.36 and later shows exactly those
  resolutions, and nothing else:

    ```bash
    git log --remerge-diff --merges origin/main..origin/integration/<epic>
    ```

- **Semantic conflicts.** Changes on `main` that merged cleanly but break an
  assumption the epic relies on. The final pull request's CI is the
  mechanical check; the review is the other.
- **The epic as a whole.** Whether the children fit together, and whether
  docs, configuration and migration notes describe the finished result
  rather than an intermediate step.
- **Release impact.** The breaking markers among the children, and
  whether every issue of the epic gets closed. The final pull request lists
  only the issues its own body closes. This lists the ones the children
  close with a keyword and `#N`, the form the pull request template gives.
  It errs on the side of listing too much:

    ```bash
    git log --no-merges --format=%B origin/main..origin/integration/<epic> |
      grep -ioE '(close[sd]?|fix(e[sd])?|resolve[sd]?):? +#[0-9]+'
    ```

    An issue of the epic in neither list gets a `Closes` line in the final
    pull request's body.

The final pull request gets no automatic review: the whole diff against
`main` is too large to review, and each child was reviewed on its way in.
It is settled on green CI and on the self-review described above
([The states of work](work-states.md#settled)).

If the branch was rebased after all, the reviewed commits no longer exist
and GitHub's "changes since last review" view cannot be relied on. Compare the old series
with the new one instead, using the branch tip from before the rebase:

```bash
git range-diff <old-base>..<old-tip> origin/main..origin/integration/<epic>
```

It pairs each old commit with its rewritten form and shows only the ones
whose content changed, which is what needs a fresh look.
