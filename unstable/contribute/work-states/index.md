# The states of work

This page says which states work goes through and how to recognise each one. The skills say how to move work from one state to the next: `roadmapping` for epics and packages, `refining` for getting an epic refined and an issue ready, `filing-issues` for filing issues, `shipping-prs` for a pull request from the start of work until it is settled, with `self-reviewing` before each push and `stacking-prs` for a stack.

## Epic

An epic is a parent issue labelled `epic`, with its children linked as native sub-issues. One of them, labelled `refinement`, is filed together with the epic.

| State   | How it is recognised                                                 | Moves on when                                                                                              | Who                             |
| ------- | -------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- | ------------------------------- |
| Charted | Its refinement issue is open                                         | Feature issues cover what its "Done when" asks, and every major question that can be answered now has been | Agent, with the owner's answers |
| Refined | It is open, its refinement issue is closed, and no other one is open | What its "Done when" asks is met                                                                           | Agent says so; owner closes it  |
| Closed  | Closed on GitHub                                                     |                                                                                                            |                                 |

- Refining again opens a new refinement issue, which puts the epic back in Charted.
- Feature issues filed early do not make an epic refined.
- An epic that never had a refinement issue counts as Charted. The agent that finds it files the missing issue.
- The `roadmapping` skill's word for a charted epic's resolution is **direction**.

## Package

A package is what one release ships. It is a milestone titled `NNN content-name`. A milestone without an ordinal, such as `work-lifecycle`, is not a package. No release closes such a milestone, so it is closed by hand.

| State    | How it is recognised                                                                                                                     | Moves on when                                                  | Who                  |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------- | -------------------- |
| Planned  | Open, while a package with a lower ordinal is open too                                                                                   | It has the lowest open ordinal                                 |                      |
| Current  | The open package with the lowest ordinal                                                                                                 | A stable release is cut from `main` after its last item closed | The release workflow |
| Released | Closed, with `Released in vX.Y.Z.` in its description. Up to 8.0.0, the version stands in front of its title instead (`v4.3.0 okf-read`) |                                                                |                      |

- An issue is in a package only when it is meant to ship in that release. Every other issue is in no package.
- The order is an intention. A stable release closes every package, whatever its ordinal, whose items were all closed by then, with at least one of them completed or merged.
- A package with an open item stays open and keeps it. To release a package without that item, move the item out of it first.
- The `roadmapping` skill has the rules for naming, ordering and filling a package. The `releasing` skill has those for the release.

## Issue

This covers an issue that changes the repository's behaviour or structure: a feature, a bug or decay.

| State       | How it is recognised                                                         | Moves on when                                  | Who             |
| ----------- | ---------------------------------------------------------------------------- | ---------------------------------------------- | --------------- |
| Filed       | Open, without the label `ready`                                              | It meets the definition of ready               | Agent labels it |
| Ready       | Open, labelled `ready`, and no pull request closes or refers to it yet       | A pull request closes or refers to it          | Agent           |
| In progress | A pull request closes or refers to it, and the change has not reached `main` | The pull request that closes it reaches `main` | Owner merges    |
| Done        | Closed as completed                                                          |                                                |                 |

- **An agent starts work on such an issue only when it is `ready`.**
- **Blocked is not a state.** GitHub's issue dependencies hold it. A `ready` issue can start once no blocker is left. A blocker counts as gone when it is closed, and also when its pull request is settled lower in the same stack or merged into the integration branch the work belongs to.
- **A major question that surfaces later takes `ready` off.** The agent writes the question on the issue and brings it to the owner.
- **An issue only the owner can do**, such as a check on their own phone, says so in its body and never gets `ready`.
- **On an integration branch the issue stays open** until the branch's final pull request merges: GitHub closes it once the child's commit, with `Closes #N` in its message, is on the default branch ([Integration branches](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/contribute/integration-branches/index.md)).

## Research and refinement issues

These are open, then closed. They never get `ready`. Each can start as soon as nothing blocks it, even when its answer ships as a pull request. The `roadmapping` skill says when each is done.

## Pull request

| State     | How it is recognised                   | Moves on when                                                                    | Who                             |
| --------- | -------------------------------------- | -------------------------------------------------------------------------------- | ------------------------------- |
| Draft     | GitHub's draft                         | The agent has finished: self-reviewed, pushed, CI green, title and body complete | Agent marks it ready for review |
| In review | Open, not a draft, and not yet settled | It is settled                                                                    | Agent                           |
| Settled   | As defined below                       | The owner merges it                                                              | Owner                           |
| Merged    | Merged on GitHub                       |                                                                                  |                                 |

### Settled

Claude reviews a pull request of the owner's account once, when that account opens it ready or marks it ready. The workflow is `.github/workflows/claude-code-review.yml`, and `AGENTS.md` ("PR Discipline") has the rule.

- A pull request is settled when every finding of that review is fixed or answered in a reply and CI is green on the latest commit.
- When the `Review` job of that workflow ran and ended, and no report with a verdict is on the pull request, the pull request is settled on green CI alone: say so in a comment on it, unless the job's own notice already does. A `Review` job that was skipped on a draft settles nothing: the review comes when the draft is marked ready.
- A pull request from a `knope/`, `integration/` or `sync/` head gets no review: it is settled on green CI, and one from an `integration/` or `sync/` head also on the self-review [Integration branches](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/contribute/integration-branches/index.md) describes for it.

Around that definition:

- **A stack is settled** when every pull request in it is settled and GitHub lists them as one stack.
- **A self-review that does not converge** leaves the pull request a draft, or unopened. The agent hands the remaining findings to the owner, as the `self-reviewing` skill says. It starts no pull request above that one.
- **A settled stack is left as it is when its base moves.** The agent rebases it only when the owner asks (the `stacking-prs` skill, steps 4 and 5).
- **A contributed pull request** needs no `ready` issue.

An issue is `ready`, and a pull request is "ready for review": these are different things.

## Definition of ready

An issue is `ready` when:

1. It holds one feature or problem, with an outcome someone can check.
1. Every major question is answered, not only asked.
1. The facts it relies on have been looked up.
1. Smaller choices are listed as left to the implementer.
1. Its blockers are recorded. They need not be closed.

**A question is major** when its answer changes what a user sees or does, what is stored, the API, a trust boundary, or the scope.

**The agent applies the label.** If it asked the owner anything, it first gets their confirmation that the understanding is shared. If no major question was open, it labels the issue and says so.

**Which issues need it.** A feature, bug or decay issue carries `ready` before an agent starts work on it. Research issues, refinement issues and contributed pull requests are exempt.

**No bulk labelling.** An open issue is checked against the definition when it comes up next, one issue at a time.
