---
type: Reference
title: Git plumbing for a merge computed away from the working tree
description: "git command-line behaviour that integrating a diverged pull by merge depends on: merge-tree --write-tree and its -z output, the conflict types it reports, merge attributes and Git LFS, commit-tree with two parents, and merge --ff-only as the one step that moves the checkout"
subject_version: "git 2.56.0 manual pages as installed; observed on git 2.56.0 and git-lfs 3.8.1, Linux; git 2.38.0 release notes and manual page; git 2.37.0 source (builtin/merge-tree.c, usage.c)"
valid_for: "git 2.x from 2.38"
generated:
  by: process:researching-references
  at: 2026-12-07T22:40:00+01:00
verified:
  - by: process:researching-references-refute
    at: 2026-12-07T23:05:00+01:00
  - by: process:researching-references-refute
    at: 2026-12-07T23:45:00+01:00
stale_after: 2027-06-07T00:00:00+01:00
status: stable
sources:
  - id: git-merge-tree
    title: git-merge-tree(1)
    resource: https://git-scm.com/docs/git-merge-tree
    accessed: 2026-12-07
  - id: git-merge-tree-2.38
    title: git-merge-tree(1) as of git 2.38.0
    resource: https://github.com/git/git/blob/v2.38.0/Documentation/git-merge-tree.txt
    accessed: 2026-12-07
  - id: relnotes-2.38
    title: Git 2.38 Release Notes
    resource: https://github.com/git/git/blob/v2.38.0/Documentation/RelNotes/2.38.0.txt
    accessed: 2026-12-07
  - id: git-commit-tree
    title: git-commit-tree(1)
    resource: https://git-scm.com/docs/git-commit-tree
    accessed: 2026-12-07
  - id: git-merge
    title: git-merge(1)
    resource: https://git-scm.com/docs/git-merge
    accessed: 2026-12-07
  - id: githooks
    title: githooks(5)
    resource: https://git-scm.com/docs/githooks
    accessed: 2026-12-07
  - id: gitattributes
    title: gitattributes(5), "Performing a three-way merge"
    resource: https://git-scm.com/docs/gitattributes
    accessed: 2026-12-07
  - id: merge-tree-2.37
    title: builtin/merge-tree.c as of git 2.37.0
    resource: https://github.com/git/git/blob/v2.37.0/builtin/merge-tree.c
    accessed: 2026-12-07
  - id: usage-2.37
    title: usage.c as of git 2.37.0
    resource: https://github.com/git/git/blob/v2.37.0/usage.c
    accessed: 2026-12-07
---

# Git plumbing for a merge computed away from the working tree

How the git command line behaves when two diverged commits are merged
without touching the checkout: `merge-tree --write-tree` computes the result
and names the conflicts, a private index turns that result into the tree a
caller wants, `commit-tree` records it with two parents, and
`merge --ff-only` moves the checkout to it. The manual pages were read as
installed with git 2.56.0; the `resource` links name the same pages online.
The private index, `update-index --index-info` and `hash-object --path` are
in [git-recording-plumbing.md](git-recording-plumbing.md) and are not
repeated here.

## Scope

- Covers: `git merge-tree --write-tree -z` (output, exit status, the
  conflict types seen for nine kinds of divergence), merge attributes and
  merge drivers under it, Git LFS paths, reading its result tree into a
  private index, `git commit-tree` (parents, identity, signing, hooks),
  `git merge --ff-only <commit>` as the step that moves the checkout (what
  it refuses, what it leaves, which hooks it runs), unfinished operations
  and a detached `HEAD`, the minimum git version.
- Does not cover: `merge-tree --stdin` and `--merge-base`, submodule
  conflicts, criss-cross histories with several merge bases, Windows, git
  older than 2.56 by observation.
- Depended on by: `packages/markdown-vault-core/src/markdown_vault_core/git/_cli_engine.py` (`integrate`
  and `record_integration` of `GitCliEngine`),
  `packages/markdown-vault-core/src/markdown_vault_core/git/strategy.py` (`_integrate_diverged`),
  `docs/design/design.md` § "Write + Git Integration" (the exchange port
  and the shared pull pipeline).

## Claims

Every observed claim was run on git 2.56.0 with
`GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1` in throwaway
repositories; the scripts were not kept. The claims the engine and the pull
depend on carry pins since #2741, and the conflict-resolution claims since
#2742.

### `merge-tree --write-tree`: what it does and does not touch

- It "Performs a merge, but does not make any new commits and does not read
  from or write to either the working tree or index", using "the same
  features as the 'real' git-merge(1)", rename detection and "recursive
  ancestor consolidation" included. [source: git-merge-tree]
- "After the merge completes, a new toplevel tree object is created."
  [source: git-merge-tree] It is written to the object database, and
  `git for-each-ref` lists what it listed before. [observed: scratch
  repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_a_clean_integration_has_no_conflicts_and_touches_nothing]
- After some thirty runs in one repository, `git status` and the files
  under `.git` (no `MERGE_HEAD`, no `AUTO_MERGE`) were as before.
  [observed: scratch repository]
- **It does read attributes from the working tree**, despite the sentence
  above. With `log.md merge=union` in an uncommitted `.gitattributes` on
  disk, or in `.git/info/attributes`, two appended lines merged cleanly.
  With the attribute committed on both sides and the file deleted from
  disk, the same merge conflicted, and so it did when only the other side's
  commit carried the attribute. [observed: scratch repository]
  [pins: tests/test_git_merge_integration.py::test_a_union_attribute_joins_a_file_both_sides_appended_to]
- A merge driver configured as `merge.<name>.driver` and selected by a
  `merge=<name>` attribute is run, and its output is what the result tree
  holds. [observed: scratch repository] It is a command the repository's
  configuration names, run by the server's user.
- It runs while a rebase is stopped in the checkout, and answers as usual.
  [observed: scratch repository]

### Output and exit status

- "For a successful merge, the output from git-merge-tree is simply one
  line: `<OID of toplevel tree>`. Whereas for a conflicted merge, the output
  is by default of the form `<OID of toplevel tree>`, `<Conflicted file
  info>`, `<Informational messages>`." [source: git-merge-tree]
- "For a successful, non-conflicted merge, the exit status is 0. When the
  merge has conflicts, the exit status is 1. If the merge is not able to
  complete (or start) due to some kind of error, the exit status is
  something other than 0 or 1 (and the output is unspecified)."
  [source: git-merge-tree]
- **Exit status 1 is not only conflicts.** A revision that does not resolve
  exits 1 with nothing on standard output and `merge-tree: <name> - not
  something we can merge` on standard error. A caller tells the two apart by
  the tree id on standard output. [observed: scratch repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_a_revision_it_does_not_hold_is_a_failure_not_a_conflict]
- Histories with no common ancestor exit 128 with `fatal: refusing to merge
  unrelated histories`, unless `--allow-unrelated-histories` is given.
  [observed: scratch repository] [source: git-merge-tree]
  With `--write-tree -z` nothing is written to standard output, and
  `git merge-base <a> <b>` on the same two revisions exits 1 with nothing on
  either stream, where a revision that does not resolve makes it exit 128;
  the exit statuses tell the two apart without reading the message.
  [observed: git 2.56.0]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_histories_with_nothing_in_common_are_refused_as_unrelated]
- `-z`: "Do not quote filenames in the <Conflicted file info> section, and
  end each filename with a NUL character rather than newline. Also begin the
  messages section with a NUL character instead of a newline."
  [source: git-merge-tree] Without it a name with a non-ASCII byte is
  quoted and octal-escaped (`"sp ace \303\251.md"`). [observed: scratch
  repository]
- Conflicted file info is "a sequence of lines with the format `<mode>
  <object> <stage> <filename>`". [source: git-merge-tree] A tab precedes
  the filename; stage 1 is the common ancestor, 2 the first commit named, 3
  the second; a side that has no file at the path has no line. [observed:
  scratch repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_two_versions_of_one_file_conflict_as_contents, tests/test_git_exchange_port.py::TestCliIntegration::test_a_file_one_side_removed_conflicts_as_removed]
- With `-z` each informational record is `<number-of-paths> NUL <path1> NUL
  ... <pathN> NUL <conflict-type> NUL <conflict-message> NUL`, where the
  type "is a stable string explaining the type of conflict" and the message
  "often (but not always) embeds" it; without `-z` the messages "are
  non-stable strings that should not be parsed by scripts".
  [source: git-merge-tree] The manual also says of the type strings: "These
  strings may change in future Git versions."
- The whole `-z` output for one text conflict, NUL written as `␀`:
  `<tree>␀100644 <o1> 1⇥a.md␀100644 <o2> 2⇥a.md␀100644 <o3> 3⇥a.md␀␀1␀a.md␀Auto-merging␀Auto-merging a.md␀1␀a.md␀CONFLICT (contents)␀CONFLICT (content): Merge conflict in a.md␀`.
  The empty field after the last file line is the NUL that begins the
  messages; each message ends with a newline before its NUL. [observed:
  scratch repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_two_versions_of_one_file_conflict_as_contents]
- The whole `-z` output of a merge with no conflict is the tree id and one
  NUL. [observed: scratch repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_a_clean_integration_has_no_conflicts_and_touches_nothing]
- Messages are printed only when there is a conflict, unless `--messages`
  is given: "the default is to include these messages if there are merge
  conflicts, and to omit them otherwise". [source: git-merge-tree] A file
  both sides edited in different places merged with exit 0 and one line of
  output. [observed: scratch repository]
- A record of type `Auto-merging` does not mark a conflict: beside a
  conflicted file, a file both sides edited in different places got an
  `Auto-merging` record and no file line, and with `--messages` a merge
  that exited 0 printed one too. The file lines and the `CONFLICT (...)`
  types mark a conflict. [observed: scratch repository]
- "If there were conflicts, then files within this tree may have embedded
  conflict markers." [source: git-merge-tree] The result tree is therefore
  not a state to serve: at a conflicted path it holds `<<<<<<<` markers for
  text and the first commit's version for a binary file, and after a
  modify/delete the message says the modified version was "left in tree".
  [observed: scratch repository]
- `read-tree <result tree>` into a private index gives an index with no
  unmerged entries (the tree has one entry per path), which
  `update-index --index-info` then changes and `write-tree` writes.
  [observed: scratch repository]
  [pins: tests/test_git_conflicted_pull.py::test_a_conflicted_attachment_is_kept_byte_for_byte, tests/test_git_conflicted_pull.py::test_a_file_both_sides_added_keeps_both]

### Conflict types observed

`ours` is the first commit named, `theirs` the second. Each row is one run.
[observed: scratch repository]

| Divergence | Type string(s) on the path | File lines |
| --- | --- | --- |
| Both changed the same lines of a text file | `Auto-merging`, `CONFLICT (contents)` | stages 1, 2, 3 at the path |
| Both changed a binary file | `CONFLICT (binary)`, `Auto-merging`, `CONFLICT (contents)` | stages 1, 2, 3 |
| Both added different files at one path | `Auto-merging`, `CONFLICT (contents)`; the message says `CONFLICT (add/add)` | stages 2, 3, no stage 1 |
| Both added the same bytes at one path | none: exit 0 | |
| Ours modified, theirs deleted | `CONFLICT (modify/delete)` | stages 1, 2 |
| Ours deleted, theirs modified | `CONFLICT (modify/delete)` | stages 1, 3 |
| Theirs renamed, ours modified | none: exit 0 | |
| Theirs renamed and edited, ours edited the same lines | `Auto-merging`, `CONFLICT (contents)` | stages 1, 2, 3, all at the new path |
| Both renamed one file to different names | `CONFLICT (rename/rename)`, one record naming three paths | stage 1 at the old path, 2 at ours' name, 3 at theirs' |
| Theirs renamed, ours deleted | `CONFLICT (rename/delete)`, naming two paths | stages 1 and 3 at the new path |
| Theirs replaced a directory by a file, ours added a file in it | `CONFLICT (file/directory)`, naming `d~other` and `d` | stage 3 at `d~other` |
| One added a symbolic link, the other a file, at one path | `CONFLICT (distinct modes)`; the message says `distinct types` | stage 3 at the path, stage 2 at `lnk~main` |
| A text conflict where theirs also set the executable bit | `Auto-merging`, `CONFLICT (contents)` | stage 3 has mode 100755 |

- The file lines alone do not give the kind: a rename/delete has the same
  stages (1 and 3) as a modify/delete, at a path the ancestor never had.
  The type string does. [observed: scratch repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_every_other_conflict_is_other_with_the_engines_account]
- A path can carry more than one `CONFLICT` record (binary). [observed:
  scratch repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_two_versions_of_one_file_conflict_as_contents]
- A record can name a path that has no file line: the old name in a
  rename/delete, and the path a directory is in the way of in a
  file/directory conflict. [observed: scratch repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_every_other_conflict_is_other_with_the_engines_account]
- The suffix in `d~other` and `lnk~main` is the name the commit was given
  on the command line; given a commit id, the suffix is that id. [observed:
  scratch repository]

### Git LFS

- For a path tracked by Git LFS the three stages are pointer blobs, the
  conflict is typed `CONFLICT (contents)` (a pointer is text), and the
  result tree holds a pointer with conflict markers around the `oid` line,
  which is not a valid pointer. [observed: git-lfs 3.8.1]
- A tree that names the two sides' pointer blobs at two paths checks out as
  two files with their content when the objects are in the local LFS store.
  [observed: git-lfs 3.8.1] What `merge --ff-only` does when an object has
  not been fetched was not run. [unverified] A run in a clone that fetched
  with `GIT_LFS_SKIP_SMUDGE=1` would settle it.

### `commit-tree`

- It "Creates a new commit object based on the provided tree object and
  emits the new commit object id on stdout"; "Each -p indicates the id of a
  parent commit object"; "Having more than one parent makes the commit a
  merge between several lines of history." [source: git-commit-tree]
- Parents are recorded in the order of the `-p` options: `<commit>^1` is
  the first. [observed: scratch repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_the_recorded_revision_keeps_both_lines_and_moves_nothing]
- `-m` "can be given more than once and each <message> becomes its own
  paragraph." [source: git-commit-tree]
- It moves no ref: `HEAD` is unchanged afterwards. [observed: scratch
  repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_the_recorded_revision_keeps_both_lines_and_moves_nothing]
- Identity: with no `GIT_AUTHOR_*`/`GIT_COMMITTER_*` in the environment,
  `-c user.name=... -c user.email=...` sets both author and committer; with
  both given, the environment wins. With neither it exits 128 (`Author
  identity unknown`). [observed: scratch repository] The same rule as for
  `git commit`: see
  [git-staging-and-commits.md](git-staging-and-commits.md).
  `GIT_AUTHOR_NAME`/`GIT_AUTHOR_EMAIL` and
  `GIT_COMMITTER_NAME`/`GIT_COMMITTER_EMAIL` set separately give a commit
  whose author and committer differ; `commit-tree` has no `--author`.
  [observed: scratch repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_the_recorded_revision_keeps_both_lines_and_moves_nothing, tests/test_git_force_methods.py::TestForceMethodsErrorBranches::test_force_pull_integrates_without_any_repo_or_global_identity]
- **It does not read `commit.gpgSign`.** With `commit.gpgsign=true` and a
  signing program that always fails, `commit-tree` without `-S` exited 0
  and wrote an unsigned commit, where `git commit` exited 128. With `-S` it
  ran the program and exited 1 (`gpg failed to sign the data`).
  [observed: scratch repository] `-S[<keyid>]` "GPG-sign[s] commits".
  [source: git-commit-tree] A caller that wants the repository's setting
  honoured reads `git config --bool commit.gpgsign` (prints `true`, or
  exits 1 when unset) and passes `-S` itself.
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_it_signs_when_the_repository_signs_its_commits]
- It runs no hook: with every commit, merge and reference hook installed,
  none fired. [observed: scratch repository]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_no_commit_hook_runs] `read-tree`, `update-index`
  and `write-tree` on a private index fire `post-index-change` and nothing
  else. [observed: scratch repository]

### `merge --ff-only <commit>` as the step that moves the checkout

- "With --ff-only, resolve the merge as a fast-forward when possible. When
  not possible, refuse to merge and exit with a non-zero status."
  [source: git-merge] A fast-forward will "only update the branch pointer to
  match the merged branch; do not create a merge commit". [source: git-merge]
- Given a merge commit whose first parent is `HEAD`, it moves the branch to
  that commit, updates the index and the changed files, and exits 0. The
  commit keeps its two parents. The reflog reads `merge <id>:
  Fast-forward`; `ORIG_HEAD` is written; no `MERGE_HEAD` or `MERGE_MSG` is
  left. [observed: scratch repository]
  [pins: tests/test_git_merge_integration.py::test_a_clean_divergence_becomes_one_merge_revision]
- "git pull and git merge will stop without doing anything when local
  uncommitted changes overlap with files that git pull/git merge may need to
  update." [source: git-merge] Observed, each exiting 1 with `HEAD`, index
  and files unchanged: an unstaged change to a file the merge changes; one
  to a file the merge deletes; a staged change to a file the merge changes
  (`Your local changes to the following files would be overwritten by
  merge`); an untracked file where the merge adds one, identical bytes or
  not (`The following untracked working tree files would be overwritten by
  merge`). [observed: scratch repository]
  [pins: tests/test_git_merge_integration.py::test_an_unrecorded_change_the_merge_would_overwrite_moves_nothing]
- An untracked file that an exclude rule covers is not protected: the merge
  overwrote it and exited 0. [observed: scratch repository]
- A staged change to a file the merge does not touch does not stop a
  fast-forward, although the manual says "git pull and git merge will also
  abort if there are any changes registered in the index relative to the
  HEAD commit": it exited 0 and the change was still staged afterwards, as
  were an unstaged change and an untracked file elsewhere.
  [source: git-merge] [observed: scratch repository]
- With `.git/index.lock` present it exits 1 and moves nothing. [observed:
  scratch repository]
- **On a branch with no commit yet** it checks the commit out and points
  the branch at it, exiting 0; the reflog reads `initial pull`. An untracked
  file the commit does not name stays, and so does a staged one. An
  untracked file where the commit has a file, or a folder, stops it with
  exit 128 (`Untracked working tree file '<path>' would be overwritten by
  merge`, then `fatal: read-tree failed`), and a staged entry at such a path
  does too (`Entry '<path>' would be overwritten by merge. Cannot merge.`);
  the branch still has no commit, and the index and the files are as they
  were. [observed: git 2.56.0, a clone of an empty bare repository after
  another clone pushed to it]
  [pins: tests/test_git_scenarios_exchange.py::test_an_empty_copy_receives_the_first_revisions, tests/test_git_scenarios_exchange.py::test_an_empty_copy_moves_nothing_over_an_unrecorded_file]
- Two root commits, one on each side, are unrelated histories: `merge-base`
  exits 1 and prints nothing, `merge-base --is-ancestor <theirs> <ours>`
  exits 1, and `merge-tree --write-tree -z` exits 128 with no tree. [observed: git
  2.56.0]
  [pins: tests/test_git_scenarios_exchange.py::test_first_revisions_recorded_apart_share_no_history]
- **A write that fails part-way leaves the files half-updated.** The
  refusals above are checked before anything is written; a failure while
  writing is not undone. With one directory of the checkout made
  unwritable, it exited 1 (`unable to unlink old 'locked/x.md': Permission
  denied`) with `HEAD`, the branch and the index where they were, and the
  three other files the merge changes already holding their new content,
  which `git status` then showed as modified. [observed: scratch
  repository] The files are therefore written one after another, before the
  branch moves. What a reader of two files sees between the first write
  and the last of a successful run was not measured. [unverified]
- **Hooks.** A successful fast-forward runs `post-merge` (argument `0`),
  `reference-transaction` and `post-index-change`; it ran none of
  `pre-merge-commit`, `pre-commit`, `commit-msg`, `post-commit`,
  `post-checkout`, `pre-rebase`, `post-rewrite`. [observed: scratch
  repository] `post-merge` "cannot affect the outcome of git merge".
  [source: githooks]
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_no_commit_hook_runs]

### Unfinished operations and a detached `HEAD`

- On a detached `HEAD` `merge --ff-only <commit>` succeeds and moves only
  the detached `HEAD`; the branch stays behind. [observed: scratch
  repository]
- With unmerged paths in the index (a rebase stopped on a conflict, a
  pending merge) it exits 128, `Merging is not possible because you have
  unmerged files`, and moves nothing. [observed: scratch repository]
- A rebase stopped with no unmerged paths (an `edit` stop) leaves `HEAD`
  detached and the index clean, and nothing in git stops what follows:
  `merge-tree` of that `HEAD`, `commit-tree` on it and `merge --ff-only`
  all exited 0, and the detached `HEAD` moved with `rebase-merge` still
  present. [observed: scratch repository] A caller that must not act inside another
  process's operation has to look for it: the markers are in
  [git-staging-and-commits.md](git-staging-and-commits.md).
  [pins: tests/test_git_merge_integration.py::test_a_detached_head_is_refused, tests/test_git_merge_integration.py::test_an_unfinished_rebase_is_left_alone, tests/test_git_merge_integration.py::test_a_fast_forward_is_refused_on_a_detached_head, tests/test_git_exchange_port.py::TestCliEngine::test_advance_refuses_inside_an_unfinished_operation]

### Versions

- Git 2.38: "'git merge-tree' learned a new mode where it takes two commits
  and computes a tree that would result in the merge commit, if the
  histories leading to these two commits were to be merged."
  [source: relnotes-2.38]
- The 2.38.0 manual page documents `--write-tree`, `-z`, `--name-only`,
  `--[no-]messages` and `--allow-unrelated-histories`; `--stdin`,
  `--merge-base` and `-X` are not in it. [source: git-merge-tree-2.38]
- Git 2.37 has one form, `git merge-tree <base-tree> <branch1> <branch2>`,
  and parses no option: `cmd_merge_tree` begins `if (argc != 4)
  usage(merge_tree_usage);`. [source: merge-tree-2.37] `usage()` calls
  `usagef()`, whose routine `usage_builtin` ends in `exit(129)`.
  [source: usage-2.37]
  `merge-tree --write-tree -z <a> <b>` has five arguments, so git 2.37
  exits 129 with the usage on standard error. That was read, not run.
  [unverified] Running git 2.37 would settle it.
  [pins: tests/test_git_exchange_port.py::TestCliIntegration::test_a_git_too_old_to_integrate_names_the_version_it_needs]
- Git 2.56 exits 129 as well when it prints a command's usage: for an
  unknown option, and for `merge-tree --write-tree` with one commit.
  [observed: scratch repository] With `--write-tree -z` and two arguments it
  does not: a name that does not resolve exits 1 (above).
- Whether the `-z` record layout or the type strings changed between 2.38
  and 2.56 was not checked. [unverified] Diffing the manual page across
  those tags would settle the layout; the strings need a run per version.

## Where this project departs from the subject

- Every diverged pull goes through `merge-tree`, `commit-tree` and
  `merge --ff-only` as above; the server runs no `git rebase` (#2742). Where
  `merge-tree` reports conflicts, the tree that is committed is the result
  tree with the conflicted paths replaced: the other side's blob at the
  path, this side's at a sibling path.
  [pins: tests/test_git_conflicted_pull.py::test_a_conflicted_note_becomes_one_merge_revision_with_both_sides]
- The pull resolves the `contents` and `removed` kinds below and fails,
  moving nothing, on `other`.
  [pins: tests/test_git_conflicted_pull.py::test_a_file_removed_here_stands_as_the_remote_has_it, tests/test_git_conflicted_pull.py::test_a_rename_on_both_sides_fails_the_pull_and_moves_nothing]
- The engine maps the conflict types to three kinds: `CONFLICT (contents)`
  and `CONFLICT (binary)` are `contents`, `CONFLICT (modify/delete)` is
  `removed`, and every other `CONFLICT (...)` type is `other`. A path with
  file lines and no `CONFLICT` record is `other` too.
- The engine reads exit status 129 from `merge-tree` as "git older than
  2.38", by the status alone: the word `usage` on standard error is
  translated, and the engine passes no option a git from 2.38 rejects.
- The engine refuses to integrate, and to run `merge --ff-only`, on a
  detached `HEAD` or while a rebase or a merge is unfinished, where git
  itself would go ahead.

## Not covered

- `merge-tree --stdin`, `--merge-base`, `-X` strategy options.
- Submodule conflicts (`CONFLICT (submodule ...)` types).
- A conflict in a file under a renamed directory, and other directory
  rename cases.
- Timing on a large repository. On a 2,000-note scratch repository the
  sequence fetch, `merge-tree`, private index, `commit-tree`,
  `merge --ff-only` took a median 69 ms over 20 runs for one conflicted
  file.
