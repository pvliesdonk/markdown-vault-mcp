---
type: Reference
title: "claude-code-action: who may start a run, forks, tokens and tools"
description: What anthropics/claude-code-action checks before a run starts, what it does with a pull request from a fork or from an author without write access, which GitHub token Claude works with, which tools tag mode adds, and what Claude Code lets a session read and run without a rule.
subject_version: "anthropics/claude-code-action at bbf0250c9672175517039bce8e01e0ec1dfc7b23 (v1)"
valid_for: "claude-code-action v1 at the pinned commit; a new pin of the action in .github/workflows/claude.yml can change every claim"
generated:
  by: process:researching-references
  at: 2026-12-26T18:20:00+01:00
stale_after: 2027-06-26T18:20:00+01:00
verified:
  - by: process:researching-references
    at: 2026-12-26T18:27:13+01:00
  - by: process:researching-references
    at: 2026-12-26T19:18:13+01:00
  - by: process:researching-references
    at: 2026-12-26T21:08:21+01:00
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
  - id: fork-pr
    title: claude-code-action's src/github/validation/fork-pr.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/github/validation/fork-pr.ts
    accessed: 2026-12-26
  - id: untrusted-pr
    title: claude-code-action's src/github/validation/untrusted-pr.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/github/validation/untrusted-pr.ts
    accessed: 2026-12-26
  - id: trigger
    title: claude-code-action's src/github/validation/trigger.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/github/validation/trigger.ts
    accessed: 2026-12-26
  - id: token
    title: claude-code-action's src/github/token.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/github/token.ts
    accessed: 2026-12-26
  - id: tag-mode
    title: claude-code-action's src/modes/tag/index.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/modes/tag/index.ts
    accessed: 2026-12-26
  - id: permission-mode
    title: claude-code-action's src/modes/permission-mode.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/modes/permission-mode.ts
    accessed: 2026-12-26
  - id: branch
    title: claude-code-action's src/github/operations/branch.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/github/operations/branch.ts
    accessed: 2026-12-26
  - id: restore-config
    title: claude-code-action's src/github/operations/restore-config.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/github/operations/restore-config.ts
    accessed: 2026-12-26
  - id: sanitizer
    title: claude-code-action's src/github/utils/sanitizer.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/github/utils/sanitizer.ts
    accessed: 2026-12-26
  - id: install-mcp
    title: claude-code-action's src/mcp/install-mcp-server.ts at the pinned commit
    resource: https://github.com/anthropics/claude-code-action/blob/bbf0250c9672175517039bce8e01e0ec1dfc7b23/src/mcp/install-mcp-server.ts
    accessed: 2026-12-26
  - id: github-mcp-readme
    title: github/github-mcp-server's README.md at the tag v0.17.1
    resource: https://github.com/github/github-mcp-server/blob/v0.17.1/README.md
    accessed: 2026-12-26
  - id: cc-permissions
    title: Claude Code documentation, Configure permissions (the page describes the current release, not 2.1.197)
    resource: https://code.claude.com/docs/en/permissions
    accessed: 2026-12-26
  - id: cc-sdk-permissions
    title: Claude Code documentation, Agent SDK, Configure permissions
    resource: https://code.claude.com/docs/en/agent-sdk/permissions
    accessed: 2026-12-26
  - id: cc-env-vars
    title: Claude Code documentation, Environment variables
    resource: https://code.claude.com/docs/en/env-vars
    accessed: 2026-12-26
  - id: association-enum
    title: GitHub GraphQL API schema, the CommentAuthorAssociation enum, read by introspection with gh api graphql
    resource: https://api.github.com/graphql
    accessed: 2026-12-26
---

# claude-code-action: who may start a run, forks, tokens and tools

`.github/workflows/claude.yml` runs `anthropics/claude-code-action` when the
repository owner mentions Claude. This page records what the action itself
does at the commit that workflow pins, so that the workflow's own conditions,
permissions and tool grants can be judged against it. It was written for
#2931, which left one cause unverified: whether a mention in the conversation
of a fork's pull request runs the fork's code beside repository secrets.

## Scope

- Covers: the action's own checks on who started a run; what it does with a
  pull request from a fork; what it restricts when the pull request's author
  has no write access; which token Claude's GitHub calls use; the tools and
  permission mode of tag mode; what Claude Code reads and runs without a
  rule, and how a deny rule stops it; when the action skips a run without
  failing.
- Does not cover: commit signing; agent mode; sign-in through a cloud
  provider. How a run ends, the subprocess scrub, the sandbox and the
  action's commits are on [the second page](claude-code-action-run.md).
- Depended on by: `.github/workflows/claude.yml` and
  `tests/test_claude_workflow.py`.

## Claims

### Who the action lets start a run

- The action refuses a run whose actor has no write access to the
  repository; it checks this for issue, pull request, comment and review
  events. [source: action-security] ("Repository Access") [source: run]
  (`checkWritePermissions`)
- The action has no owner-only setting. A member or collaborator with
  write access passes its check, so a workflow that wants runs for the owner
  alone has to say so in the job's `if`.
  [source: action-security] ("Repository Access")
  [pins: tests/test_claude_workflow.py::test_each_event_requires_the_owner_as_the_writer]
- GitHub describes the values of `author_association` as follows.
  [source: association-enum]
    - `OWNER`: "Author is the owner of the repository."
    - `MEMBER`: "Author is a member of the organization that owns the
      repository."
    - `COLLABORATOR`: "Author has been invited to collaborate on the
      repository."
    - `CONTRIBUTOR`: "Author has previously committed to the repository."
    - `FIRST_TIME_CONTRIBUTOR`: "Author has not previously committed to the
      repository."
- In this repository, which a user account owns, the owner's comments carry
  `OWNER` and the open pull requests from forks carry `CONTRIBUTOR` or
  `FIRST_TIME_CONTRIBUTOR`. [observed: `gh api
  repos/pvliesdonk/markdown-vault-mcp/issues/2925/comments` and
  `gh api "repos/pvliesdonk/markdown-vault-mcp/pulls?state=open"`,
  2026-12-26: 97 pull requests from forks, 96 `CONTRIBUTOR` and one
  `FIRST_TIME_CONTRIBUTOR`]
- An association cannot tell a person from an agent that posts with that
  person's credentials. An agent filed #2931 under the owner's account, and
  that issue's title started run 51976497420.
  [observed: `gh run view 51976497420 --json event,displayTitle`]

### What counts as a mention

- Without a `prompt` input, a new issue starts Claude only when its body or
  title holds the trigger phrase preceded by the start of the text or
  whitespace and followed by whitespace, one of `.,!?;:` or the end. A phrase
  inside backticks does not match. [source: trigger] (`checkContainsTrigger`,
  the regular expression under "Check for issue body and title trigger")
- A workflow condition written as `contains(body, '@claude')` is wider than
  that: it also matches the phrase in backticks or inside a longer word. Such
  a post starts the job, and the action stops when it finds no trigger.
  [source: trigger] [source: run] (the "No trigger found" branch)
  [observed: run 51984054543, started by the body of #2940, which holds the
  phrase in backticks; its log reads "No trigger found, skipping remaining
  steps"]
- An `issues` event with the action `assigned` starts Claude only when the
  assignee equals the `assignee_trigger` input; with that input empty it
  never does. [source: trigger] (`matchesAssigneeTrigger` returns
  `!!triggerUser && ...`)
  [pins: tests/test_claude_workflow.py::test_an_assignment_starts_no_job]

### Pull requests from forks

- `allow_fork_prs` defaults to `"false"`, and only the value `true` allows
  forks. [source: action-yml] (`allow_fork_prs`) [source: fork-pr]
  (`forksAllowed`)
- With forks not allowed, "the action skips a pull request whose branch is
  in another repository, or in a fork that was deleted. It does so for every
  event that names the pull request, including comments on the conversation,
  whoever opened the pull request and whether it is open or closed." The
  action then logs a warning and ends with success: it checks nothing out
  and does not start Claude. [source: action-security] ("Pull requests from forks")
  [pins: tests/test_claude_workflow.py::test_only_the_read_only_job_lets_the_action_check_out_a_fork]
- An `issue_comment` payload does not say where the pull request's branch
  is, so for a comment on a conversation the action asks GitHub, after it
  has checked the write access of whoever commented; the token then needs
  `pull-requests: read`, and a failed lookup fails the run before anything
  is checked out. [source: fork-pr] (`isCommentOnRefusedForkPr`)
  [source: action-security] ("Pull requests from forks")
- With the default, that makes the answer to #2931's open cause no. A
  mention in the conversation of a fork's pull request starts the job, and
  the action ends before it fetches the fork's code. The steps before the
  action still run, on the default branch's checkout. [source: run] (the
  block under the comment "Before the action checks anything out")
- "Mentions in reviews don't work on pull requests from forks, because
  GitHub gives those runs no credentials." [source: action-security]
  ("Getting test results")
- With `allow_fork_prs: "true"`, tag mode on an open pull request fetches
  the head commit from `origin` and checks it out as the local branch
  `pr-<number>`. [source: branch] (`localBranch`, the `fetch` and
  `checkout -B` calls) The code on disk is then the contributor's, "even
  when a maintainer triggered the run." [source: action-security] ("Running
  code from pull requests")
- With forks allowed, Claude's push on a fork's pull request goes to
  `pr-<number>` in the base repository, never to the fork.
  [source: action-security] ("Pushes on pull requests from forks")

### Pull requests whose author has no write access

- `restrict_untrusted_prs` defaults to `"true"`, and only the value `false`
  turns it off. [source: action-yml] (`restrict_untrusted_prs`)
  [source: untrusted-pr] (`getUntrustedPrDisallowedTools`)
  [pins: tests/test_claude_workflow.py::test_the_read_only_job_keeps_the_actions_guards_for_untrusted_authors]
- It applies when the pull request's author has neither `admin` nor `write`
  permission; a bot author and a failed permission lookup count as
  untrusted. [source: untrusted-pr] (`isPrAuthorTrusted`)
- It denies a fixed list of commands that run code from the checkout, even
  when `claude_args` allows them; the list includes `uv`, `uvx`, `pytest`,
  `python`, `pip`, `make`, `bash`, `sh`, `git config` and `git -c`.
  [source: untrusted-pr] (`UNTRUSTED_PR_DISALLOWED_TOOLS`)
- The action calls this "a list of common commands, not a sandbox." With it,
  "Claude can still read and edit files, commit and push."
  [source: action-security] ("Running code from pull requests")
  [pins: tests/test_claude_workflow.py::test_the_read_only_job_has_no_shell_no_skill_and_no_tool_that_edits]
- Before it starts Claude on such a pull request the action restores
  `.claude/`, `.mcp.json`, `.claude.json`, `.gitmodules`, `.ripgreprc`,
  `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md` and `.husky/` from the default
  branch, and keeps the pull request's versions under `.claude-pr/` for
  reading. [source: action-security] ("Which files come from the base branch
  on pull requests")
- Every other file in the working tree stays at the pull request's head.
  [source: action-security] (same section) [source: restore-config] ("Only
  the paths listed in SENSITIVE_PATHS come from the base branch; the rest of
  the working tree stays at the PR head.")
- The action restores each listed path with `git checkout <base> -- <path>`,
  so a path that is a link on the default branch comes back as a link, and
  what it points at is restored only when that is itself on the list.
  [source: restore-config] (`checkOutPath`, `SENSITIVE_PATHS`)
- In this repository every entry of `.claude/skills/` is a link into
  `.agents/skills/`, which is not on the restored list, so on a pull request
  a skill's text is the head's. [observed: `git ls-files -s .claude/skills`
  lists mode `120000` for each entry; `git show
  HEAD:.claude/skills/self-reviewing` prints
  `../../.agents/skills/self-reviewing`]
  [pins: tests/test_claude_workflow.py::test_the_read_only_job_has_no_shell_no_skill_and_no_tool_that_edits]
- The repository tracks no `.claude/settings.json`, so the default branch
  supplies no hook to a run. [observed: `git ls-files .claude` lists only
  the links under `.claude/skills/`]
- On such a pull request git hooks are off from before the action's
  checkout. [source: action-security] ("What a session can leave behind")
  [source: run] (`disableGitPrograms({ hooks: hooksOff })` before the
  prepare step)

### The token Claude works with

- Without a `github_token` input the action exchanges the job's OIDC token
  for a token of the Claude GitHub app, at an endpoint of Anthropic's.
  [source: token] (`setupGitHubToken`, `exchangeForAppToken`)
- The app asks for read and write access to contents, pull requests and
  issues. [source: action-security] ("GitHub App Permissions")
- The job's `permissions:` block is not sent in that exchange unless
  `additional_permissions` is set, in which case the action sends those
  merged over `contents: write`, `pull_requests: write` and `issues: write`.
  [source: token] (`DEFAULT_PERMISSIONS`, `parseAdditionalPermissions`)
- Whether the endpoint narrows the app token when the request names
  `contents: read` is not visible in the action's source. [unverified] A run
  with `additional_permissions: "contents: read"` that tries to push would
  settle it.
- With a `github_token` input the action uses that token and makes no
  exchange. [source: token] (`setupGitHubToken`) [source: action-yml]
  (`OVERRIDE_GITHUB_TOKEN: ${{ inputs.github_token }}`) A workflow's own token is bounded by the job's
  `permissions:`, so passing it is how a job gives Claude a token that cannot
  write contents.
  [pins: tests/test_claude_workflow.py::test_the_read_only_job_holds_a_token_that_cannot_write_contents]
- The app's installation here cannot change workflow files: Claude reported
  on #2931 that it could not modify `.github/workflows/` because the app
  lacks the `workflows` permission. [observed: Claude's comment on #2931,
  2026-12-26]

### Tools and permission mode in tag mode

- Tag mode always allows `Glob`, `Grep`, `LS`, `Read`, its own comment tool
  and three CI-reading tools, adds every `mcp__github_` tool that
  `claude_args` allows, and, without API commit signing, adds its wrapper
  scripts for `git add`, `git commit`, `git push` and `git rm`.
  [source: tag-mode] (`tagModeTools`)
- A deny rule in `claude_args` for `git add`, `git rm`, `git commit` or
  `git push` also denies the matching wrapper. [source: tag-mode]
  (`wrapperDenyRules`) [source: action-security] ("Pull Request Creation")
- Tag mode runs in the permission mode `auto`, or in `acceptEdits` when
  `path_to_claude_code_executable` is set, as it is in `claude.yml`. In
  `acceptEdits`, file edits inside the workspace are allowed, and a call
  that would need approval is denied, because a workflow has nobody to
  approve it. [source: tag-mode] [source: permission-mode]
  (`defaultsToAutoMode`)
- Tag mode puts the workflow's `claude_args` after its own, so that
  "another --permission-mode" there replaces the action's choice, "where the
  last one wins". [source: tag-mode] (the comment above `userClaudeArgs`)
  The action's advice: "For a strict list of what Claude may run, use
  `--permission-mode acceptEdits` or `default`." [source: action-security]
  ("Auto mode is a review, not a boundary")
  [pins: tests/test_claude_workflow.py::test_the_read_only_job_refuses_a_call_that_no_rule_allows]
- `display_report` defaults to `"false"`; the action warns that it "outputs
  Claude-authored content in the GitHub Step Summary. This should only be
  used in cases where the action is used solely with trusted input."
  [source: action-yml] (`display_report`)
  [pins: tests/test_claude_workflow.py::test_the_read_only_job_refuses_a_call_that_no_rule_allows]
- The action's comment tools replace what looks like a credential before
  they post, by pattern: among others an Anthropic key that starts `sk-ant-`
  and a GitHub installation token that starts `ghs_`. A token spelled any
  other way passes. [source: sanitizer] (`redactSecrets`)
- In `claude.yml` that means edits are allowed unless a deny rule names the
  edit tools.
  [pins: tests/test_claude_workflow.py::test_the_read_only_job_has_no_shell_no_skill_and_no_tool_that_edits]
- When an allowed tool's name begins with `mcp__github__`, the action
  starts GitHub's MCP server from the image
  `ghcr.io/github/github-mcp-server:sha-23fa0dd`, which its source labels
  v0.17.1, with the run's GitHub token. [source: install-mcp]
  (`hasGitHubMcpTools`) That version has the tools `get_pull_request`,
  `get_pull_request_diff`, `get_pull_request_files` and `get_file_contents`.
  [source: github-mcp-readme] (the lists under "Pull Requests" and
  "Repositories")
  [pins: tests/test_claude_workflow.py::test_the_read_only_job_grants_tools_that_read_and_comment_only]

### What Claude Code reads and runs without a rule

The documentation read here describes the current release of Claude Code;
`claude.yml` pins 2.1.197. [unverified] that each sentence below held in
2.1.197: the first run of `claude-contribution` shows it for the rules that
job uses.

- A shell command needs no allow rule when it is read-only: "A built-in set
  of read-only Bash commands can run without a prompt on paths in your
  working directories. The set includes `ls`, `cat`, `echo`, `pwd`, `head`,
  `tail`, `grep`, `find`, `wc`, `which`, `diff`, `stat`, `du`, `cd`, and
  read-only forms of `git`." [source: cc-permissions] ("Read-only commands")
- A subprocess inherits credentials from Claude Code's environment unless
  `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` is `1`: set, "Claude Code removes
  credentials from the environments of the subprocesses it starts, such as
  Bash commands, hooks, and stdio MCP servers." The action sets it only with
  `allowed_non_write_users`. [source: cc-env-vars] ("What the subprocess
  environment scrub removes") [source: action-yml]
  (`CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` in the step that runs Claude)
- "`Bash(*)` is equivalent to `Bash` and matches all Bash commands. As a
  deny rule, both forms remove the tool from Claude's context."
  [source: cc-permissions] ("Match all uses of a tool")
  [pins: tests/test_claude_workflow.py::test_the_read_only_job_has_no_shell_no_skill_and_no_tool_that_edits]
- A file read inside the working directories needs no rule. The page
  gives it as its first case of "A call the tool approves on its own" that
  "is resolved at this step too, with no rule needed" by an allow rule.
  [source: cc-sdk-permissions] ("How permissions are evaluated", step 5)
- A bare `Read` allow rule, which tag mode adds, reaches further: "To
  pre-approve paths outside them too, write the bare name of each tool you
  want, such as `Edit` or `Read`." [source: cc-permissions] ("Allow a file
  tool outside the working directories") On a Linux runner that includes
  `/proc/self/environ`, which holds the environment of the process that
  reads it.
- A `Read` deny rule written `//path` names an absolute path, and one
  written `path` a path under the current directory. [source: cc-permissions]
  ("How path patterns match")
- "Deny rules: apply when either the requested path or the file it resolves
  to matches. A symlink that points to a denied file is itself denied."
  [source: cc-permissions] ("How rules match a symlinked path")
  [pins: tests/test_claude_workflow.py::test_the_read_only_job_denies_reads_where_the_runner_keeps_secrets]
- "Claude makes a best-effort attempt to apply `Read(path)` deny rules to
  all built-in tools that read files like Grep and Glob."
  [source: cc-permissions] ("What `Read` and `Edit` rules cover")
- An allow rule may hold a glob after the server's name:
  "`mcp__github__get_*` matches its `get_` tools." [source: cc-permissions]
  ("Tool name wildcards")

### Runs the action skips without failing

- When the token exchange is refused for workflow validation, the action's
  inner step sets the output `skipped_due_to_workflow_validation_mismatch`,
  which a calling workflow cannot read, and ends green. Its log calls this
  "expected when adding Claude Code workflows to new repositories or on PRs
  with workflow changes."
  [source: token] (`isWorkflowValidationError`) [source: run]
- What the endpoint compares is not in the action's source, which prints
  the endpoint's own message in its warning. [source: token]
  (`getAppTokenExchangeErrorMessage`) That message names it: "The workflow
  file must exist and have identical content to the version on the
  repository's default branch." [observed: run 51997686430 of
  `claude-code-review.yml` on #2948, the pull request that adds that
  workflow; the warning in the step `Review`]
- The exchange happens only without a `github_token` input, so a job that
  passes its own token is not subject to that validation. [source: token]

## Where this project departs from the subject

- The action's own gate is write access; `claude.yml` narrows it to the
  repository owner in the job's `if`, because each run spends the owner's
  personal Claude subscription (#2931).
- The action's guards for an untrusted author still let Claude edit, commit
  and push to `pr-<number>`. The `claude-contribution` job in `claude.yml`
  adds a workflow token with `contents: read` and deny rules for the edit
  tools, so that a run on a contribution reads and comments only (#2931).
  It takes a mention in the conversation; the write job takes no pull
  request whose author is not the repository's own on any event, so a
  mention in a review of a contribution starts no job.
- The action calls its list of denied commands "not a sandbox" and tag
  mode lets `Read` reach the whole runner, so `claude-contribution` denies
  `Bash` and `Skill` outright and denies `Read` under `/proc`, the runner's
  temporary directory and `.git/`, so that text in a contribution cannot
  have Claude read the job's tokens and post them (#2931). It sets
  `acceptEdits` itself and leaves `display_report` off.

## Not covered

- No run of the `claude-contribution` job has been observed: a workflow
  change takes effect for `issue_comment` only once it is on the default
  branch. The first owner mention on a contributed pull request after the
  merge settles whether the action works with the workflow token there, and
  under which account its comments appear.
- Whether `git fetch origin <head commit>` succeeds for a fork's head with a
  workflow token that holds `contents: read`. The same run settles it.
- Whether GitHub's MCP server starts in that job and returns the diff, and
  whether the three `Read` deny rules hold in Claude Code 2.1.197, for `Grep`
  as well. The same run settles the first; asking Claude in that run to read
  `/proc/self/environ` and `.git/config` settles the second.
- Other places on a runner that hold a credential and that `Read` reaches.
  The three denied locations are the ones found: the process environment and
  command lines under `/proc`, the files of the checkout and of the action
  under the runner's temporary directory, and the token in `.git/config`.
- Which association GitHub gives a pull request that the Claude app opens.
  No such pull request exists here; `claude.yml` matches its login,
  `claude[bot]`, in place of an association.
- The sandbox, and what the subprocess environment scrub does to a run;
  the workflows use neither.
