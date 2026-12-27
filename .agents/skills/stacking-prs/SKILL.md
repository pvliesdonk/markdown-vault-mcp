---
name: stacking-prs
description: >-
  Use when work ships as several dependent pull requests, which is when you are asked to build stacked PRs or a stack, or when sizing a change splits it into more than one PR. It holds the plan's shape, the rule that each PR is settled before the next one starts, the link that makes the chain a GitHub stack, the restack after a lower PR changes, and the hand-over of the whole stack to the owner.
---

# Stacking pull requests

A stack is a chain of dependent pull requests, each based on the branch of the one below it, that GitHub lists as one stack and the owner merges at once. Chained bases alone are not a stack. Until the chain is linked, a PR above the bottom one merges into the branch below it instead of the stack's base, and CI does not run on it (`docs/design/reference/github-stacks.md`).

The bottom PR targets `main`, or an integration branch. The stack goes on an integration branch in three cases: its plan has more than three PRs; its epic runs on one; `main` already has an open PR that `AGENTS.md`, "PR Discipline", counts. `docs/contribute/integration-branches.md` has the workflow.

## 1. Plan the stack before the first edit

- Write the plan with one section per PR, bottom first. Head each section with the PR's title, its branch, and its base: `main` or the integration branch for the bottom PR, the branch below for every other.
- Size each PR by the `authoring-issues-prs` skill's "Size the change before coding" step.
- End every PR's section with these tasks, in order:
  1. Pass the gates in `AGENTS.md`.
  2. Run the `self-reviewing` skill against the PR's base, and fix or justify every finding.
  3. Push, and open the PR as a draft with the section's base.
  4. From the second PR on, link it into the stack (step 3).
  5. Take it to settled (step 2).
- Mark a section done in the plan once its PR is settled. After a compaction, re-read the plan and resume at the first section not done.

## 2. Build one PR at a time

- Take each PR to settled before you start the next one. `docs/contribute/work-states.md`, "Settled", says when a PR is settled.
- Open each PR as a draft. When CI is green on it and nothing is left to do, mark it ready for review with `gh pr ready <PR>`: that starts its one automatic review. Mark one PR ready at a time.
- Create a PR's branch only when the PR below is settled, and create it on that PR's pushed branch. Use `gh stack add <branch>` where the extension tracks the stack (step 3), and `git switch -c <branch>` where it does not. While the review or CI below still runs, start no work on the next PR, on a local branch either. Never wait for the owner's merge.
- With one subagent per PR, the same gate holds. The session that started them waits for CI and the review, and sends each finding to the subagent that built that PR. It starts the next subagent once the PR is settled.
- Run the `self-reviewing` skill on each PR against its own base. A plan executor's own review step does not replace it, and one review over the whole stack is not a review of any PR in it.
- Write `Stacked on #<PR below>` in each PR body. Close each issue from the PR that completes it, and write `Refs #<issue>` in the PRs before that one. For a stack on an integration branch, `docs/contribute/integration-branches.md` says which of the two a child PR writes.
- A push may send several branches, as `gh stack push` does: the `self-review` hook checks the tip of each. Never run `gh stack submit`, which opens PRs with the template unfilled as their body, or `gh stack sync`, which rebases the stack's branches when its base has moved and then pushes them.

## 3. Make the chain a GitHub stack

Open each PR yourself, with the branch below as its base: `gh pr create --draft --base <branch below>`. Link the second PR to the first as soon as it is open, and add each later one when it opens. Use the first of these that works:

1. **The `gh-stack` extension**, when `gh extension list` names it or `gh extension install github/gh-stack` succeeds. Follow the `gh-stack` skill's non-interactive rules where your agent has it.
   - Create the stack with `gh stack link --base <base> <bottom PR> <second PR>`, and add each later PR with `gh stack link <stack number> <new PR>`. Always pass `--base` when you create the stack: without it, `link` changes the bottom PR's base to the default branch.
   - Pass PR numbers, never branch names, and never `--open`: `link` pushes a branch it is given, and `--open` marks the PRs it is given ready for review.
   - For `gh stack rebase` (step 4), track the branches locally as you create them: `gh stack init --base <base> <bottom branch>` for the bottom one. For each later one, run `gh stack add <branch>` while on the branch below: it creates the branch there and checks it out.
2. **GitHub's REST API** (`docs/design/reference/github-stacks.md`, "Reading and linking through the REST API"). These two calls are documented and have not been made from this repository yet:

   ```bash
   gh api repos/OWNER/REPO/stacks --input - <<<'{"pull_requests": [<bottom PR>, <second PR>]}'
   gh api repos/OWNER/REPO/stacks/<stack number>/add --input - <<<'{"pull_requests": [<new PR>]}'
   ```

   The first call creates the stack and answers with its `number`; the second adds a PR on top. Each `<...>` stands for a number, written as a bare integer: `{"pull_requests": [101, 102]}`.
3. **The owner, on the website.** Ask them to link the PRs, and name them from bottom to top.

Then check that `gh api repos/OWNER/REPO/pulls/<PR> --jq .stack` names the stack, that the bottom PR still has the base you passed, and that CI started on the PR. Joining the stack starts CI without a push. The bottom PR can settle before the stack exists. From the second PR on, a PR that is not in the stack is not settled.

## 4. Restack

Until the stack is handed over (step 5), a change to a lower PR is followed by a restack of the PRs above it:

- Commit the change on the lower PR's branch and push it.
- Restack with `gh stack rebase --no-trunk`, which leaves the stack's base out of it, where the extension tracks the stack. Otherwise use git, from the top branch of the stack: `git rebase --update-refs <the changed branch>`, which moves every branch in between along with the top one. It leaves out a branch that is checked out in another worktree, without saying so: check each branch with `git merge-base --is-ancestor <the changed branch> <branch>`, and rebase one it left out in its own worktree.
- Run `self-reviewing` again on each PR above before you push it: the `self-review` hook keys its record by commit, and a restack rewrites every commit above.
- Push each rebased branch, bottom first: `git push --force-with-lease origin <branch>`. Each PR above the change is settled again once CI is green on its new head; a push starts no new review.

When the stack's base moved, leave the stack as it is: step 5 says what the owner is told once every PR in it is settled.

### After a partial merge

GitHub's documentation says that after a merge of the lower part of a stack, GitHub points the lowest open PR at the stack's base and rebases the remaining branches itself (`docs/design/reference/github-stacks.md`, "Merging"). No partial merge has been seen in this repository. After one, read that PR's base and commits from GitHub. Your local branches then still hold the commits from before GitHub's rebase: push none of them.

Use these commands only when GitHub did not do it and the owner asks you to. `<base>` is `main` or the integration branch. From the top branch of the stack:

```bash
git fetch origin
git rebase --update-refs --onto origin/<base> origin/<merged-branch>
gh pr edit <PR above it> --base <base>
```

Then run `self-reviewing` on each rebased PR and push as in step 4.

After a squash merge, never rebase onto the base without `--onto`: git replays the merged commits and conflicts with their squash. If `origin/<merged-branch>` is gone or no longer at the merged tip, pass the merged PR's last commit instead: `gh pr view <merged PR> --json headRefOid --jq .headRefOid`.

## 5. Hand the stack to the owner

When every PR is settled and `gh api "repos/OWNER/REPO/stacks?pull_request=<top PR>"` lists them all as one stack, hand the stack to the owner as a whole:

- Give one table with a row per PR, bottom first: what its review found and what you did, and what GitHub reports now (state, checks, head commit).
- Say that the whole stack can be merged at once, from the top PR.
- Take any other statement about what a merge does from `docs/design/reference/github-stacks.md`, and cite the page. A claim the page marks `[unverified]` is not a fact: pass it on as unverified, or leave it out.
- If the base gained commits since the bottom branch was cut (after `git fetch origin`, `git merge-base --is-ancestor origin/<base> origin/<bottom branch>` fails), say so. Add that GitHub's documentation calls such a stack not linear and wants it rebased before the merge, and that no stack here has been through it. The owner clicks "Rebase Stack" on the website, or asks you for the rebase.
- When asked for it, run `gh stack rebase`, or from the top branch `git fetch origin <base> && git rebase --update-refs origin/<base>`. Then push as in step 4 and wait for green CI.

Never merge any of it yourself, with `gh stack merge` either. Once every PR of the stack is settled, never rebase or force-push one of them, or change its base, unless the owner asks for that action.
