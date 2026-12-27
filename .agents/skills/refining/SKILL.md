---
name: refining
description: >-
  Use when asked to refine an epic or an issue, to judge whether an issue is
  ready, to settle what a feature must do before work on it starts, or to
  put an issue's open questions to the owner. Turns an epic into feature
  issues, and gets a filed issue ready to build.
---

# Refining

Two things to refine, one method: a whole epic, or one filed issue that
comes up next or that the owner names. The states, the definition of ready
and what makes a question major are in `docs/contribute/work-states.md`; the
model and the stop rules are in the `roadmapping` skill. Read both first.

## The method

1. **Read what is there:** the issue or, for an epic, its index entry, its
   "Done when", its closed research issues and the issues already filed
   under it.
2. **Look up the facts before you ask.** The evidence rule in `roadmapping`
   defers research while charting; refining is when it is done. A fact too
   big to look up now becomes a research issue.
3. **Put every major question to the owner** with the `grilling` skill, across
   the whole epic at once. Without a major question, skip this step.
4. **Record the answers** as below.
5. **Label the issue `ready`** when it meets the definition of ready. If you
   asked the owner anything, first get their confirmation that the
   understanding is shared; if no major question was open, label it and
   say so. Otherwise its open questions stay on it, without the label.

## Recording answers

The body of the issue is the current truth. Correct whatever the answers
contradict, and keep three sections:

- **Decisions:** only what the owner answered or confirmed. Open each entry
  with the date and "the owner", say where they answered (a link to their
  comment, or "answer in session"), and quote the owner where an answer
  changed your proposal. An entry without that opening is a proposal, not a
  decision.
- **Left to the implementer:** the smaller choices, with your proposal if you
  have one.
- **Open questions:** what still keeps the issue from `ready`. On an issue
  filed with the bug form, its "Open questions / scope" section is this
  one: keep that heading.

The answers live on the issue itself, never in `docs/superpowers/`, which is
gitignored scratch. For an epic, an answer goes on the feature issue it
settles, and one that holds for the whole epic on the epic; the refinement
issue stays a pointer. A decision that is costly to reverse also gets a
record in `docs/decisions/`.

What stands under Decisions as the owner's dated answer, on a `ready` issue,
is the owner's decision, so do not ask it again. When a major question
surfaces after the label, also halfway through the work, take `ready` off,
write the question under Open questions, and ask the owner before you build
on an answer. When their answer overturns an earlier decision, replace that
entry with the new dated one and say in it which answer it replaces.

## Refining an epic

Refinement turns an epic into a set of feature issues. File them with the
`authoring-issues-prs` skill once the questions are answered; each starts
without `ready` until it meets the definition. This is ordinary agile
refinement; calling it that helps reviewers.

Where a fact could not be looked up, hold the evidence rule: features may be
incomplete and left without `ready`; they may not be invented.

- Use the Feature form's headings (forms are enforced in the web UI only
  and bypassed by `gh issue create`; follow them deliberately, and never
  assume the fields are present when reading an issue back).
- Parent each feature to the epic with `--parent`; set dependencies with
  `--blocked-by` as you go.
- **Check for blockers outside this epic**, including in other packages.
  This is the most commonly missed step.
- **Check coverage against "Done when".** Would every feature here
  closing actually satisfy it? If there is a gap, add a feature or record
  the shortfall; never edit the criterion to fit.
- Close the refinement issue only once that coverage check holds and every
  major question that can be answered now has been.
- Slice each feature to one PR: one behaviour in at most five source
  files (`AGENTS.md`, "PR Discipline"). A feature that cannot be sliced
  that far is an epic of its own.
- For an atomic epic of many features, decide whether it runs on an
  integration branch so trunk stays releasable meanwhile
  (`docs/contribute/integration-branches.md`); record the choice on the
  epic, since it sets every child PR's base branch.
- Refinement may contradict the direction: the graph wins. Rewrite the
  argument in the index; never bend the graph to match the prose.

Then run the review in `../roadmapping/references/refinement-review.md`
before finishing. Its first two checks cover only what is still at direction
resolution, not the features whose facts you looked up.

## Handing off

When an issue is `ready`, this skill is finished with it. Building it starts
with the `authoring-issues-prs` skill ("Size the change before coding"), and
with a planning workflow such as `superpowers:writing-plans` when one is
installed and the change needs a plan. A design workflow such as
`superpowers:brainstorming` is optional and short: it starts from the
recorded decisions and reopens none. Do not require a plugin the project
has not installed. A spec written on the way is reviewed in session and
ships in the pull request's body, not as a committed file (`AGENTS.md`,
"Documentation Conventions").
