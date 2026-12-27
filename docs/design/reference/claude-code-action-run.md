---
type: Reference
title: "claude-code-action: how a run ends, subprocess isolation and the action's commits"
description: What anthropics/claude-code-action reports when a run ends or never starts, which Claude Code it installs, why a run with background agents ends early, what CLAUDE_CODE_SUBPROCESS_ENV_SCRUB and the sandbox do to a run, and which author and trailers the action's commits carry.
subject_version: "anthropics/claude-code-action at bbf0250c9672175517039bce8e01e0ec1dfc7b23 (v1), which installs Claude Code 2.1.345"
valid_for: "claude-code-action v1 at the pinned commit; a new pin of the action in .github/workflows/ or a new Claude Code release can change every claim"
generated:
  by: process:researching-references
  at: 2026-12-26T19:34:50+01:00
stale_after: 2027-06-26T19:34:50+01:00
verified:
  - by: process:researching-references
    at: 2026-12-26T19:37:24+01:00
  - by: process:researching-references
    at: 2026-12-26T19:47:06+01:00
  - by: process:researching-references
    at: 2026-12-26T20:14:01+01:00
  - by: process:researching-references
    at: 2026-12-26T21:08:21+01:00
  - by: process:researching-references
    at: 2026-12-26T22:35:23+01:00
  - by: process:researching-references
    at: 2026-12-26T23:13:31+01:00
status: stable
sources:
  - id: action-yml
    title: claude-code-action's action.yml at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/action.yml
    accessed: 2026-12-26
  - id: action-security
    title: claude-code-action's docs/security.md at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/docs/security.md
    accessed: 2026-12-26
  - id: run
    title: claude-code-action's src/entrypoints/run.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/entrypoints/run.ts
    accessed: 2026-12-26
  - id: run-sdk
    title: claude-code-action's base-action/src/run-claude-sdk.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/base-action/src/run-claude-sdk.ts
    accessed: 2026-12-26
  - id: detector
    title: claude-code-action's src/modes/detector.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/modes/detector.ts
    accessed: 2026-12-26
  - id: git-config
    title: claude-code-action's src/github/operations/git-config.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/github/operations/git-config.ts
    accessed: 2026-12-26
  - id: create-prompt
    title: claude-code-action's src/create-prompt/index.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/create-prompt/index.ts
    accessed: 2026-12-26
  - id: fetcher
    title: claude-code-action's src/github/data/fetcher.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/github/data/fetcher.ts
    accessed: 2026-12-26
  - id: issue-1499
    title: "anthropics/claude-code-action issue 1499, Background subagents orphaned (open when read)"
    resource: https://github.com/anthropics/claude-code-action/issues/1499
    accessed: 2026-12-26
  - id: cc-env-vars
    title: Claude Code documentation, Environment variables
    resource: https://code.claude.com/docs/en/env-vars
    accessed: 2026-12-26
  - id: cc-sandbox-setup
    title: Claude Code documentation, Set up the sandbox
    resource: https://code.claude.com/docs/en/sandbox-setup
    accessed: 2026-12-26
---

# claude-code-action: how a run ends, subprocess isolation and the action's commits

`.github/workflows/claude-code-review.yml` has to tell a review that came from
one that did not, and neither it nor `.github/workflows/claude.yml` sets
`CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` or a sandbox. This page records the
behaviour of the action and of Claude Code behind both, for #2930. Who may
start a run, forks, tokens and tools are on
[the first page](claude-code-action.md).

## Scope

- Covers: the outputs that say how a run ended; the Claude Code the action
  installs and the mode `track_progress` forces; whose comments the action
  shows Claude; why a run that puts agents in
  the background ends early; the subprocess environment scrub and the sandbox
  it brings; the author and trailers of the action's commits.
- Does not cover: what the sandbox allows of file writes and network, which
  neither workflow uses; commit signing.
- Depended on by: `.github/workflows/claude-code-review.yml`,
  `.github/workflows/claude.yml` and `tests/test_claude_review_workflow.py`.

The claims marked as seen elsewhere come from the page of the same name in the
work-lifecycle kit (`pvliesdonk/claude-plugins` at 1d27c2c), which recorded
runs in the repository that kit was developed in. None was repeated here, so
each carries `[unverified]` with what would settle it.

## Claims

### How a run ends

- The action describes its output `conclusion` as "Execution status of Claude
  Code ('success' or 'failure')" [source: action-yml] (`outputs.conclusion`)
  [pins: tests/test_claude_review_workflow.py::test_the_job_ends_by_saying_that_the_review_did_not_come]
- The conclusion is `success` only when Claude Code's result message has the
  subtype `success` and is no error: `resultMessage.subtype === "success" &&
  !resultMessage.is_error`. [source: run-sdk] (`runClaudeWithSdk`)
- When Anthropic's token endpoint declines the exchange because the workflow
  is not the default branch's copy, the action's inner step `run` sets
  `skipped_due_to_workflow_validation_mismatch` to `true` and returns before
  it sets `conclusion`, so the step succeeds with an empty conclusion.
  [source: run] (`core.setOutput("skipped_due_to_workflow_validation_mismatch",
  "true");` in the `WorkflowValidationSkipError` branch)
  [observed: run 51997686430 of `claude-code-review.yml` on #2948, which
  changes that workflow: the action's log ends with "Exiting due to workflow
  validation skip", the step `Review` succeeded, the notice step ran and the
  job ended with success]
- A workflow cannot read that skip output. The action is composite and its
  `outputs` declare `conclusion`, `execution_file`, `branch_name`,
  `github_token`, `structured_output` and `session_id` only; the one reader
  of the skip output is the action's own step that revokes the app token. A
  caller sees the skip as a step that succeeded with an empty `conclusion`.
  [source: action-yml] (`outputs`; the `if` of "Revoke app token")
  [pins: tests/test_claude_review_workflow.py::test_the_job_ends_by_saying_that_the_review_did_not_come]
- `runClaudeWithSdk` returns only a `success`; each other ending throws,
  whether it is an SDK error, a missing result message, a result past the
  turn limit, a missing structured output or a result that is no success
  (`Claude execution failed`). [source: run-sdk] (from `catch (error)` to
  `return result;`)
- The action's entry point catches that error and calls `core.setFailed`:
  the step fails. `conclusion` is not set on that path. [source: run] (the
  `catch` of `run`; `conclusion` is set after a returned result and on
  cancellation only)
- The action also returns without error for a refused fork and for an event
  that holds no trigger. Neither occurs in `claude-code-review.yml`, whose
  job takes no fork and always passes a prompt. [source: run] (the returns
  after `core.warning(FORK_REFUSED);` and "No trigger found, skipping
  remaining steps")
- That leaves two endings in which its review step has no error and the pull
  request has no review: the skip above, and a `success` whose session
  posted nothing (see "A run that puts agents in the background ends
  early").
- A run can end with success and leave its comment unfinished. [observed:
  run 51997811633, a review asked for in a comment on #2948, so it ran the
  default branch's `claude.yml` at `0d3e1cc7d` with the pinned Claude Code
  2.1.197: the session's result was `"subtype": "success"` after 33 turns
  with `"permission_denials_count": 5`, the step and the job succeeded, and
  the comment still reads "Review in progress" with its last step, "Run
  full local gate, post findings", unchecked] Which calls were denied, and
  whether they are why the session stopped, is not in the log, which hides
  the session's output. [unverified: the run's
  `claude-execution-output.json` would show it; the workflow does not keep
  that file]
- Which of these a spent subscription or a revoked login token produces was
  not observed. [unverified: a run with an invalid
  `CLAUDE_CODE_OAUTH_TOKEN` would show it]

### The Claude Code a run uses, and its mode

- Without `path_to_claude_code_executable` the action installs Claude Code
  2.1.345: `const claudeCodeVersion = "2.1.345";`. [source: run]
  (`installClaudeCode`)
  [pins: tests/test_claude_review_workflow.py::test_the_review_runs_the_claude_code_the_action_installs]
- `track_progress` forces tag mode with tracking comments for `pull_request`
  and issue events: the detector returns `tag` for a pull request event when
  it is set. For `pull_request` it accepts the actions
  `opened`, `synchronize`, `ready_for_review`, `reopened` and `labeled`, and
  throws on any other. [source: action-yml] (`track_progress`)
  [source: detector] (`detectMode`, `validateTrackProgressEvent`)
  [pins: tests/test_claude_review_workflow.py::test_the_review_keeps_one_comment_and_reads_ci]
- In tag mode the `prompt` input is appended to the action's own prompt
  inside `<custom_instructions>`, so the workflow's prompt adds to the
  action's instructions and does not replace them. [source: create-prompt]
  (`generatePrompt`, the `<custom_instructions>` block)

### Whose comments Claude is shown

- `include_comments_by_actor` is a comma-separated list of the accounts
  whose comments to include; empty, the default, "includes all actors."
  The action applies it to the comments, reviews and review comments it
  fetches for the prompt. [source: action-yml] (`include_comments_by_actor`)
  [source: fetcher] (`filterCommentsByActor`)
  [pins: tests/test_claude_review_workflow.py::test_the_review_is_shown_only_the_owners_comments]
- The filter covers what the action puts in the prompt. It does not cover
  what a session fetches itself, with `gh pr view --comments` for one.
  [unverified: follows from the filter's place in `fetcher.ts`; not
  observed]

### A run that puts agents in the background ends early

- The action stops reading Claude Code's messages at the first result
  message: `if (message.type === "result")` ends in `break;`, with the
  comment that "by SDK contract no further messages follow a result, so the
  break is safe." [source: run-sdk] (`runClaudeWithSdk`)
- The issue reports: "Since the Agent SDK runs subagents as **background
  tasks by default** (Claude Code ≥ 2.1.198), breaking on the first result
  ends the run prematurely whenever the agent uses background subagents." It
  adds: "The run reports success (a result was recorded), so it fails
  silently." It was open when read. [source: issue-1499] ("Describe the bug")
- `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS` set to `1` removes the
  `run_in_background` parameter from the subagent tools, and "Claude Code
  then also stops moving subagents, long MCP tool calls, and timed-out shell
  commands to the background automatically." [source: cc-env-vars]
  (`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS`)
  [pins: tests/test_claude_review_workflow.py::test_the_review_keeps_one_comment_and_reads_ci]
- A review with this variable set ran to its report on Claude Code 2.1.345.
  [observed: runs 52005517539, 52011381327 and 52015618556 of
  `claude-code-review.yml`, on #2958, #2968 and #2971, 2026-12-26: each log
  shows "Installing Claude Code v2.1.345" and a result with `subtype`
  `success`, `num_turns` 6 and `permission_denials_count` 0, after 19.7,
  31.9 and 21.8 seconds; each pull request has one comment by the Claude
  app that opens with the reviewed commit and the verdict "Ready to merge"]

### The subprocess environment scrub and the sandbox

- The action passes `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` to Claude Code from
  the job's environment when it is set there, and sets it to `1` itself when
  `allowed_non_write_users` is set: `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB: ${{
  env.CLAUDE_CODE_SUBPROCESS_ENV_SCRUB || (inputs.allowed_non_write_users !=
  '' && '1') || '' }}`. [source: action-yml] (the `env` of the step that runs
  Claude)
  [pins: tests/test_claude_review_workflow.py::test_the_review_sets_no_scrub_and_no_sandbox]
- The action's step "Install subprocess isolation dependencies" runs only
  under `if: ${{ inputs.allowed_non_write_users != '' && runner.os == 'Linux'
  }}`. It installs `bubblewrap` and `socat` with `apt-get`, sets
  `kernel.apparmor_restrict_unprivileged_userns=0` where that setting exists,
  and is `continue-on-error`. A scrub set in the job's environment alone does
  not run it. [source: action-yml] (step "Install subprocess isolation
  dependencies")
- The action's security page ties the scrub to isolation: on Linux runners
  where `bubblewrap` is available, subprocesses also run with PID-namespace
  isolation. [source: action-security] ("Non-Write User Access")
- The scrub strips credentials from the environments of the subprocesses
  Claude Code starts (Bash commands, hooks and stdio MCP servers) and leaves
  GitHub tokens and proxy settings in place. [source: cc-env-vars]
  (`CLAUDE_CODE_SUBPROCESS_ENV_SCRUB`)
- "On Linux, the scrub also runs Bash subprocesses in an isolated PID
  namespace so they can't read host process environments through `/proc`."
  [source: cc-env-vars] ("What the subprocess environment scrub removes")
- The Linux sandbox needs `bubblewrap` and `socat`; on Debian and Ubuntu,
  `sudo apt-get install bubblewrap socat`. On Ubuntu, AppArmor can stop
  `bubblewrap` from starting. [source: cc-sandbox-setup] (the tab
  "Linux and WSL2" under "Prerequisites")
- By default Claude's commands run outside the sandbox when sandboxing is
  unavailable, as when `bubblewrap` is not installed;
  `sandbox.failIfUnavailable` set to `true` makes Claude Code refuse to start
  instead. [source: cc-sandbox-setup] ("Require a working sandbox")
- With the scrub set by the job and without `socat`, Claude Code 2.1.345 ran
  no Bash command at all, contrary to that default. Each command failed with
  `Sandbox is required but failed to initialize: Sandbox dependencies not
  available: socat not installed`, in a run that ended green. Seen elsewhere,
  in two runs of that repository's review workflow. [unverified: a run of
  `claude-code-review.yml` with the variable set in the job's `env` would
  repeat it]
- Neither documentation page says that the scrub's PID namespace is the
  sandbox, or that a missing sandbox dependency stops every command once the
  scrub is set. [unverified: both pages are silent on it; a run with the
  scrub and without the action would settle whether the action's settings
  play a part]
- With the scrub set, `/code-review` reported that REVIEW.md was not
  followed, because Claude Code could not confirm where the repository keeps
  its git data. Without the scrub it followed REVIEW.md from the default
  branch. Seen elsewhere, with `claude -p "/code-review low"` in a scratch
  clone on Claude Code 2.1.347. [unverified: the skill's check is not
  documented; the same command in a clone of this repository would repeat
  it]
- `/code-review` reads REVIEW.md from the default branch, which a checkout
  by `actions/checkout` does not record, so `claude-code-review.yml` runs
  `git remote set-head` first. Seen elsewhere, not here. [unverified: a
  review run without that step would show the report that REVIEW.md was not
  followed]
  [pins: tests/test_claude_review_workflow.py::test_the_review_reads_the_rules_after_the_default_branch_is_recorded]
- A review applied sections of REVIEW.md that the workflow's prompt does
  not name: the prompt names "CI result" and "Verdict" only. [observed: the
  report of run 52011381327 on #2968 ends with the sentence "The diff
  touches no subsystem in `docs/design/north-stars.md`, and it adds no
  tests." That answers the sections "Changes to a governed subsystem" and
  "Tests"] The log does not show whether the `code-review` skill carried
  those sections or the session's own reading of
  `git show origin/main:REVIEW.md` did.

### The action's commits

`claude.yml` lets Claude commit to a pull request's branch when the owner
asks it to. No such commit has been made in this repository; the claims are
read from the action's source.

- `use_commit_signing` defaults to `false` and `claude.yml` does not set it,
  so Claude commits with standard git commands. [source: action-yml]
  (`use_commit_signing`)
- In that mode the action sets git's author to the app's account:
  `user.name` is `bot_name` and `user.email` is
  `<bot_id>+<bot_name>@users.noreply.github.com`. The defaults are
  `claude[bot]` and `41898282`. [source: git-config] (`configureGitAuth`)
  [source: action-yml] (`bot_name`, `bot_id`)
- The action's prompt asks for a `Co-authored-by` trailer that names the
  user whose comment started the run, unless the action does not know that
  user (`Unknown`).
  [source: create-prompt] (`getCommitInstructions`, `coAuthorLine`)

## Where this project departs from the subject

- `claude-code-review.yml` does not rely on the step's result alone to know
  that a review came. It posts a notice when the step did not succeed or its
  `conclusion` is not `success`, which covers the skip. The run that ends
  with success and posts nothing is left to
  `docs/contribute/work-states.md` ("Settled") (#2930).
- Neither workflow sets the scrub. `claude.yml`'s `claude-contribution` job
  keeps the job's secrets from a contribution by refusing the shell
  altogether (#2931). `claude-code-review.yml` runs only on the owner's own
  pull requests and passes on only the owner's comments; that the pull
  request's own code can read the login token is accepted (#2930). It
  refuses `Read` under `/proc` and allows `git show` in one exact form.
- `claude.yml` pins Claude Code 2.1.197, which predates background agents by
  default, where `claude-code-review.yml` runs the action's 2.1.345 with
  `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS`: the `code-review` skill it calls is
  not in the older release. [unverified: that 2.1.197 lacks the skill was
  not checked against a 2.1.197 installation]

## Not covered

- Whether a review's session starts the agents of the `code-review` skill.
  The log hides the session's output; the three reviews observed here took
  six turns each. The report on #2971 speaks of the skill's own report ("The
  `code-review` skill said it did not check the run IDs and counts the
  reference page cites."). That says the skill ran, not whether its agents
  did.
- A review that ends in `Actions required` or `Waiting for CI`, and one
  that posts inline comments. The three reviews observed here gave `Ready
  to merge`, with nits in the one comment.
- What the sandbox allows of file writes and network.
- Whether a review that times out leaves its tracking comment in a state
  that reads as a report. `docs/contribute/work-states.md` ("Settled")
  counts a report only when it carries a verdict, for this reason.
