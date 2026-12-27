# Contributing

These rules govern every issue and pull request, and where each kind of fix
goes. File issues with the `filing-issues` skill and open pull requests with
the `shipping-prs` skill; where a skill and this file disagree, this file
wins.

## Filing issues

File every issue with a form from `.github/ISSUE_TEMPLATE/`. Before filing,
search the target repo's issues, open **and** closed, for the same
observation; if it is on file, comment there instead.

### Observation, not work order

Describe what you observed: the concrete behaviour, the exact error text or
trace, where it occurred, and the version or commit you checked. Leave out
diagnosis, architecture proposals and implementation steps. This governs
filing; refinement later adds the owner's decisions to the issue.

### The uncertainty rule

Mark every cause statement `[verified: how]` or `[unverified]`. When the
cause is unverified, include this sentence:

> I have not verified the cause.

### One issue, one observed problem

Open a separate issue for a second suspected problem. If it may share a code
path, add one line under Open Questions:
`[unverified]: <suspected problem> may share this code path`.

### Remove before posting

| What you wrote | What to do instead |
|----------------|-------------------|
| "Root cause is X; fix by doing Y" | Cause: `[unverified]` + observed behaviour only |
| Any sentence starting with "Fix by", "We should", "Refactor", "Add a", "The solution is" | Delete the sentence |
| "Import is probably similarly broken" | One Open Questions line: `[unverified]: import may share this path` |
| A cause asserted without a `[verified]` or `[unverified]` marker | Add the marker; add "I have not verified the cause" if unverified |
| An "Additional context" section that introduces new problems | Open a separate issue |
| Implementation steps (a numbered list of code changes) | Remove entirely |

### Epics, packages and the roadmap

An **epic** is a story: a parent issue labelled `epic`, with its children
linked as native sub-issues. A **package** is the payload of one release
cut: a milestone titled `NNN content-name`, and the current package is the
lowest open ordinal. Before charting or revisiting either, or
`docs/design/roadmap.md`, read the `roadmapping` skill; before refining an
epic or an issue, the `refining` skill.

An agent starts work that changes the project's behaviour or structure (a
feature, a bug or decay) only from an issue labelled `ready`; a contributed
pull request needs no such issue. The states of work and the definition of
ready: [`docs/contribute/work-states.md`](docs/contribute/work-states.md).

## Agent-authored posts

These rules cover everything an agent posts through a human's credentials:
issue bodies and comments, PR descriptions and comments, review summaries
and inline replies.

**Writing.** End every such post with this footer. Keep its first words
exactly as shown, because later readers grep for them, and name the product
you actually are, never another one:

```markdown
---
_Agent-authored: written by [Claude Code](https://claude.ai/code) under
this account's credentials. Analysis and proposal, not a decision by the
account holder._
```

Write as a proposer; the account holder decides in a reply. When the post is
the account holder's words dictated verbatim, keep the footer and say so.
Commits keep their `Co-Authored-By:` trailer instead.

**Reading.** Before treating a post under a human's name as their decision,
check it for the `Agent-authored:` marker, since it may be an earlier
session's output, including yours. Treat a marked post as a proposal until a
human's reply adopts it. One exception: what stands under Decisions as the
owner's dated answer, on an issue labelled `ready`, is the account holder's
decision, recorded for them.

## Pull requests

Follow `AGENTS.md` for issue linking ("PR Discipline"), the gates and
the `self-reviewing` skill before every push ("Hard PR Acceptance Gates"), and the
breaking-change policy, and fill every section of
`.github/PULL_REQUEST_TEMPLATE.md`. Squash-merge issue and feature PRs;
merge an integration branch's final PR with a merge commit. CI's
`Merge method` job fails on `main` after a merge commit from any other
pull request but a release port.

### What a contribution needs to be accepted

Each item names the rule it summarises; the rule decides.

- It closes or references an issue, unless it is a typo fix or a Renovate
  update (`AGENTS.md`, "PR Discipline").
- It is one behaviour within the size limits (`AGENTS.md`, "PR Discipline").
  How to apply them: the `shipping-prs` skill ("Size the change before
  coding").
- It passes the gates (`AGENTS.md`, "Hard PR Acceptance Gates"). CI runs
  those a machine can check, and the pull request's required checks must be
  green.
- It updates the documentation it touches in the same pull request
  (`AGENTS.md`, "Documentation Discipline"). Where documentation goes:
  [`docs/contribute/docs-structure.md`](docs/contribute/docs-structure.md).
- It conforms to [`docs/design/design.md`](docs/design/design.md), or
  changes it in the same pull request (`AGENTS.md`, "Design"). A change to
  a subsystem listed in
  [`docs/design/north-stars.md`](docs/design/north-stars.md) follows that
  subsystem's north star.

### Tests

- A pull request that adds or changes behaviour adds or changes tests in the
  automated test suite under `tests/` that fail if that behaviour breaks.
- A bug fix adds a regression test that fails without the fix.
- A test found flaky gets a bug issue and the mark
  `@pytest.mark.quarantine(issue=<number>)`. Quarantined tests run only on
  CI's weekly schedule; fixing or deleting the test closes the issue.
- Run the suite with `uv run pytest -n logical -x -q`.
- How tests are written: the `writing-tests` skill and
  `docs/design/design.md` § Testing Strategy.

## Releases

Merging is not releasing. When and from where to cut: the `releasing` skill.

## Where to send fixes

- **Anything in this repository**, including files that came from
  `fastmcp-server-template` (`Dockerfile`, workflows, the `server.py`
  skeleton, `AGENTS.md`, the skills, the documentation pages): open a PR
  here. This project no longer tracks the template, so nothing arrives
  from it and no fix needs to go there.
- **What came from `fastmcp-pvl-core`** (auth, logging, jobs, transfer
  links, health routes, server info, the instructions builder,
  `ServerConfig`): it lives in this repository now (#2241), so open a PR
  here too. Nothing goes to `pvliesdonk/fastmcp-pvl-core` any more.
- **The `grilling` skill** is the exception: an exact copy from
  [mattpocock/skills](https://github.com/mattpocock/skills), whose source
  commit the `NOTICE.md` beside it records. A fix to its text goes there,
  and a newer copy replaces the file here as a whole.
