---
name: shipping-prs
description: >-
  Use when sizing a change before coding, or opening a pull request for
  this repository. Sizes the change to one PR and applies CONTRIBUTING.md
  before anything is posted.
---

# Shipping pull requests

`CONTRIBUTING.md` holds the agent-post footer; `AGENTS.md` and
`.github/PULL_REQUEST_TEMPLATE.md` hold the PR rules. This skill adds the
order of operations and the sizing procedure behind the limits `AGENTS.md`
sets; it states none of the other rules itself.

## Procedure

### 1. Read CONTRIBUTING.md — now, not from memory

Read `CONTRIBUTING.md` (repository root) before drafting a single sentence,
even if you believe you remember it:

- "Pull requests" — which `AGENTS.md` sections and template govern a PR,
  and the merge style.
- "Agent-authored posts" — the footer every post ends with, and how to
  read earlier posts under the account holder's name (step 4).

Where this skill and `CONTRIBUTING.md` disagree, the file wins.

### 2. Size the change before coding

Estimate the pull request from the plan, before the first edit; a line
count arrives only after the author's focus has been spent, and a diff
split after the fact keeps the defects that grew in it. The limits are
`AGENTS.md`'s ("PR Discipline"); this step is how to apply them.

- **One behaviour.** Write the PR title now, as a conventional commit. If
  it needs `and`, or a refactoring rides with a behaviour change, that is
  two PRs; a local rename inside the change may stay. A new tool and its
  registration are one behaviour.
- **At most five source files.** Count the files whose logic the plan
  changes: code, scripts, workflows, config, and instruction files such as
  `AGENTS.md` and a `SKILL.md`. Leave out tests, docs pages, reference
  pages, generated files, lockfiles, and a file that only gains a pointer
  to the change (a skills-list line, a cross-reference). One mechanical
  edit repeated at every site (a rename, a signature update at each
  caller) counts as one file. A sixth file for one behaviour means the
  behaviour is bigger than one PR.
- **Past either limit**, file the work as an epic (the `filing-issues`
  skill, step 5) whose children
  each pass both tests, stacked when one depends on another. When the
  children have to ship together or a stack of them would be longer than
  three PRs, run the epic on `integration/<epic>`
  (`docs/contribute/integration-branches.md`).
- **One PR at a time.** Run the `self-reviewing` skill on the current PR
  and push it before starting the next. The `stacking-prs` skill runs a
  stack: there the next PR starts only when the one below is settled.
- **The line count is the backstop.** Count the changed lines in the files
  the file test counts, so tests, docs and reference pages stay out of it.
  Past 400, check the diff against the one-behaviour test and say in the
  PR body why it still passes; a single new module with its tests often
  does. Past 1,000, stop: re-plan the issue into children that pass the
  tests above and implement each on a fresh branch in a fresh session.
  Carving the existing diff into pieces keeps the problems that grew in
  it.

The numbers and their sources: `docs/design/reference/pull-request-size.md`.

### 3. Pull requests

Open the PR in the same repo as its issue (the `filing-issues` skill,
step 2), then follow
`CONTRIBUTING.md`'s "Pull requests" section: pass the gates and run the
`self-reviewing` skill first, and fill every section of the PR template.

Pick the base branch before creating the PR: when the epic the work
belongs to runs on an integration branch (its body names
`integration/<epic>`), pass `--base integration/<epic>`.

Write `Closes #N` in the body for each issue the PR completes, whatever
its base, and `Refs #N` for an issue it only advances. An issue or feature
PR is squash-merged, whatever its base, and the squash commit's message is
the PR body. An integration branch reaches `main` through a merge commit,
and GitHub closes an issue when a commit that names it with `Closes`
reaches `main`. So the final `integration/<epic>` → `main` PR writes
`Closes` only for an issue no child closes, and `Refs` for the epic, which
the owner closes (`docs/contribute/work-states.md`, "Epic");
`docs/contribute/integration-branches.md` has the whole workflow.

GitHub reads a closing keyword wherever it stands in the body. For an
issue the PR leaves open, write `#N is not fixed here`, never `Fix #N` or
`does not close: #N`.

### 4. Identify yourself on every post

`CONTRIBUTING.md`'s "Agent-authored posts" section is the rule; apply it
to every post this skill produces, not only bodies: the PR body, each
comment on a PR, and each review summary or inline reply.
End the post with the footer that section shows, verbatim in its fixed
`Agent-authored:` opening, naming the agent product you actually are and
its URL; never attribute a post to another agent. Write as a proposer, and
read earlier posts under the account holder's name as possibly your own
earlier output before treating them as a decision.
