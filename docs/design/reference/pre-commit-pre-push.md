---
type: Reference
title: "pre-commit and the refs of a push"
description: What git gives a pre-push hook, how much of it pre-commit passes on to the hooks it runs, and the one hook that receives all of it.
subject_version: "pre-commit 4.7.0, the version uv.lock pins, and git 2.98.0"
valid_for: "pre-commit 3.0 to 4.x installed as a hook script in the hooks directory; re-research when uv.lock moves to 5.x"
generated:
  by: process:researching-references
  at: 2026-12-26T23:56:22+01:00
stale_after: 2027-06-26T23:56:22+01:00
verified:
  - by: process:researching-references
    at: 2026-12-26T23:57:56+01:00
  - by: process:researching-references
    at: 2026-12-27T00:19:03+01:00
  - by: process:researching-references
    at: 2026-12-27T00:45:09+01:00
status: stable
sources:
  - id: git-hooks
    title: "githooks(5), read as `man githooks` of git 2.98.0"
    resource: https://git-scm.com/docs/githooks
    accessed: 2026-12-26
  - id: pc-docs
    title: "pre-commit documentation"
    resource: https://pre-commit.com/
    accessed: 2026-12-26
  - id: hook-impl
    title: "pre-commit 4.7.0, pre_commit/commands/hook_impl.py"
    resource: https://github.com/pre-commit/pre-commit/blob/v4.7.0/pre_commit/commands/hook_impl.py
    accessed: 2026-12-26
  - id: hook-impl-3
    title: "pre-commit 3.0.0, pre_commit/commands/hook_impl.py"
    resource: https://github.com/pre-commit/pre-commit/blob/v3.0.0/pre_commit/commands/hook_impl.py
    accessed: 2026-12-27
  - id: install
    title: "pre-commit 4.7.0, pre_commit/commands/install_uninstall.py"
    resource: https://github.com/pre-commit/pre-commit/blob/v4.7.0/pre_commit/commands/install_uninstall.py
    accessed: 2026-12-26
  - id: run
    title: "pre-commit 4.7.0, pre_commit/commands/run.py"
    resource: https://github.com/pre-commit/pre-commit/blob/v4.7.0/pre_commit/commands/run.py
    accessed: 2026-12-26
  - id: pc-util
    title: "pre-commit 4.7.0, pre_commit/util.py"
    resource: https://github.com/pre-commit/pre-commit/blob/v4.7.0/pre_commit/util.py
    accessed: 2026-12-26
---

# pre-commit and the refs of a push

The `self-review` hook checked one branch of a push that sent several, so a
branch without a recorded review reached the remote (#2937). The cause is in
pre-commit, which runs the hook. This page records what git gives a pre-push
hook and how much of it reaches a hook that pre-commit runs.

The four source files were downloaded at the tag `v4.7.0` and compared byte
for byte with the installed package. The observations come from a throwaway
clone with a bare repository as its remote, on git 2.98.0 with pre-commit
4.7.0.

## Scope

- Covers: the pre-push hook only, on Linux.
- Does not cover: pre-commit's other hook types, and Windows.
- Depended on by: `scripts/check_self_review.py`.

## Claims

### What git gives a pre-push hook

- git calls the hook with the name and the location of the remote, and
  writes one line per ref to its standard input: `<local-ref> SP
  <local-object-name> SP <remote-ref> SP <remote-object-name> LF`. [source:
  git-hooks] (section "pre-push") [observed: for `git push origin a b` the
  hook read two lines, one for `refs/heads/a` and one for `refs/heads/b`]
  [pins: tests/test_check_self_review.py::test_every_branch_of_a_push_is_read]
- For a ref that is deleted, the local ref reads `(delete)` and the local
  object name is all zeros. For a ref the remote does not have yet, the
  remote object name is all zeros. [source: git-hooks] (section "pre-push")
  [pins: tests/test_check_self_review.py::test_deleting_a_branch_needs_no_review]
- A local commit given as anything but a name that expands to a ref is
  passed on unchanged ("as it was originally given"). [source: git-hooks]
  (section "pre-push")
- When the hook exits with a status other than zero, "git push will abort
  without pushing anything": one refused ref stops every ref of the push.
  [source: git-hooks] (section "pre-push")
  [pins: tests/test_check_self_review.py::test_a_push_of_several_branches_has_each_of_them_checked]

### What pre-commit passes on

- The hook script that `pre-commit install` writes calls `pre-commit
  hook-impl`, which reads the whole standard input of a pre-push hook
  itself. [source: hook-impl] (`_run_legacy`: `stdin = sys.stdin.buffer.read()`)
- **pre-commit tells the hooks of its configuration about one ref of the
  push.** It walks the lines and returns at the first one that is not a
  deleted ref; a new branch whose commits the remote has already is passed
  over as well. [source: hook-impl]
  (`_pre_push_ns`, whose three `return _ns(` statements are inside the loop
  over the lines) That ref reaches a hook as `PRE_COMMIT_FROM_REF`,
  `PRE_COMMIT_TO_REF`, `PRE_COMMIT_LOCAL_BRANCH` and
  `PRE_COMMIT_REMOTE_BRANCH`. [source: pc-docs] (section "pre-push")
  [observed: for `git push origin a b` a configured hook saw
  `PRE_COMMIT_LOCAL_BRANCH=refs/heads/a` and no trace of `b`]
- A hook of the configuration gets an empty standard input. [source: pc-util]
  (`_setdefault_kwargs` gives a hook's process a pipe as its standard input,
  and nothing is written to it) [observed: `cat` in a configured pre-push
  hook read nothing]
  [pins: tests/test_check_self_review.py::test_a_push_of_several_branches_has_each_of_them_checked]
- For a push that sends the remote no new commit, pre-commit runs none of
  the hooks of its configuration. For a new branch it asks git which of the
  commits no branch of that remote holds, and passes the ref over when
  there are none. [source: hook-impl] (`_pre_push_ns`: `'--not',
  f'--remotes={remote_name}'` and `if not ancestors:`; `hook_impl`: `if ns
  is None:`) The legacy hook has run by then.
  [pins: tests/test_check_self_review.py::test_the_name_of_the_remote_reaches_the_check_through_pre_commit]

### The legacy hook

- `pre-commit install` moves a hook that is not its own to `<hook
  type>.legacy` and from then on runs both ("both your existing hooks and
  hooks for pre-commit"). The documentation calls this migration mode.
  [source: pc-docs] (section "Running in migration mode") [source: install]
  (`_install_hook_script`: "If we have an existing hook, move it to
  pre-commit.legacy")
- **Before its own hooks, pre-commit runs `pre-push.legacy` from the
  directory of its hook script, when that file is executable. It gives it
  git's two arguments and the whole standard input.** It also sets
  `PRE_COMMIT_RUNNING_LEGACY=1`. [source: hook-impl] (`_run_legacy`:
  `subprocess.run(cmd, input=stdin)`) [observed: a `pre-push.legacy` that
  printed what it was given showed git's two arguments and both lines of
  `git push origin a b`; its environment held `PRE_COMMIT_RUNNING_LEGACY=1`]
  [pins: tests/test_check_self_review.py::test_a_push_of_several_branches_has_each_of_them_checked, tests/test_check_self_review.py::test_a_push_of_reviewed_branches_passes]
- A legacy hook that fails makes the push fail. pre-commit still runs the
  hooks of its configuration and combines the two results. [source:
  hook-impl] (`hook_impl`: `return retv | run(config, store, ns)`)
- That directory is `hooks` in the git common directory, so every linked
  worktree of a clone shares one legacy hook. [source: install]
  (`_hook_paths`: `git.get_git_common_dir()`)
  [pins: tests/test_check_self_review.py::test_a_linked_worktree_shares_the_legacy_hook]
- `pre-commit install` leaves an existing legacy hook in place and says so
  ("Running in migration mode with existing hooks at" and the path). With
  `-f` or `--overwrite` it deletes the file. `pre-commit uninstall` puts the legacy
  hook back as the hook itself. [source: install] (`_install_hook_script`,
  `_uninstall_hook_script`) [source: pc-docs] (section "Running in migration
  mode")
- `SKIP` holds hook ids ("a comma separated list of hook ids"). pre-commit
  applies it to the hooks of its configuration. [source: pc-docs] (section
  "Temporarily disabling hooks") [source: run] (`_get_skips`) The legacy
  hook is no such hook: it runs whatever `SKIP` holds, and finds the
  variable in its environment. [observed: with `SKIP=self-review git push
  origin a b` the legacy hook ran and its environment held
  `SKIP=self-review`]
  [pins: tests/test_check_self_review.py::test_skip_reaches_the_check_through_pre_commit]
- pre-commit 3.0.0, the oldest version `pyproject.toml` allows, does the
  same: `_pre_push_ns` is the same text as in 4.7.0, and `_run_legacy`
  differs only in the branch for a call without `--hook-dir`.
  [source: hook-impl-3] (`_run_legacy`: `subprocess.run(cmd, input=stdin)`)
  `uv run pre-commit install` installs the locked 4.7.0.
- Called without `--hook-dir`, `hook-impl` runs no legacy hook; a comment in
  the source names that path ("git 2.54+ hooks"). [source: hook-impl]
  (`_run_legacy`: `if hook_dir is None`) The script that `pre-commit install` 4.7.0 writes
  passes `--hook-dir`. [observed: on git 2.98.0 the installed
  `.git/hooks/pre-push` holds `ARGS+=(--hook-dir "$HERE" -- "$@")`]
  [unverified: how pre-commit would be set up as a hook in git's
  configuration instead of a script; installing it that way and pushing
  would show whether any hook then receives every ref]

## Where this project departs from the subject

- The `self-review` check does not rely on what pre-commit exports. It runs
  as the legacy hook and reads git's lines; the hook of the same name in
  `.pre-commit-config.yaml` only makes sure the legacy hook is installed,
  and refuses the one push during which it installs it.
- pre-commit's `SKIP` does not reach a legacy hook's run, so the script reads
  `SKIP` itself and lets a push through when it names `self-review`.
- A branch whose tip a branch of the remote already holds needs no recorded
  review, as with pre-commit, which runs no hook for a push without new
  commits. Cutting `integration/<epic>` at the tip of `main` is such a
  push, and nobody recorded a review of a squash commit that GitHub made.
  The script asks git the question pre-commit asks, with the remote's name
  that the legacy hook receives as its first argument.
  [pins: tests/test_check_self_review.py::test_a_tip_the_remote_holds_needs_no_review, tests/test_check_self_review.py::test_a_tip_ahead_of_the_remote_needs_a_review]
- The legacy hook serves every worktree, also one with a commit checked out
  from before #2937. There it exits without running the script, and that
  checkout's own `self-review` hook checks the push as it did before.
  [pins: tests/test_check_self_review.py::test_the_legacy_hook_leaves_an_older_checkout_to_its_own_hook]

## Not covered

- The `structural-diff-gate` pre-push hook. It measures the branch that is
  checked out, whichever refs the push sends, and CI runs the same gate on
  every pull request.
- A clone with `core.hooksPath` set, where `pre-commit install` refuses to
  install.
- A pre-commit that is called without `--hook-dir` in a clone that has the
  legacy hook file. The configured hook finds the file and passes, and
  nothing reads the refs.
