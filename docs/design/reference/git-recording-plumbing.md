---
type: Reference
title: Git plumbing for recording handed bytes
description: "git command-line behaviour that recording a write from the bytes it stored depends on: hash-object with a path, a private index file, update-index --index-info, git commit against a private index, check-ignore, and what the live index and git status show afterwards"
subject_version: "git 2.56.0 manual pages as installed; observed on git 2.56.0 and git-lfs 3.8.1, Linux"
valid_for: "git 2.x"
generated:
  by: process:researching-references
  at: 2026-12-07T20:30:00+01:00
verified:
  - by: process:researching-references-refute
    at: 2026-12-07T20:55:00+01:00
stale_after: 2027-06-07T00:00:00+01:00
status: stable
sources:
  - id: git-hash-object
    title: git-hash-object(1)
    resource: https://git-scm.com/docs/git-hash-object
    accessed: 2026-12-07
  - id: git-update-index
    title: git-update-index(1)
    resource: https://git-scm.com/docs/git-update-index
    accessed: 2026-12-07
  - id: git-read-tree
    title: git-read-tree(1)
    resource: https://git-scm.com/docs/git-read-tree
    accessed: 2026-12-07
  - id: git-commit
    title: git-commit(1)
    resource: https://git-scm.com/docs/git-commit
    accessed: 2026-12-07
  - id: git-man
    title: git(1), environment variables
    resource: https://git-scm.com/docs/git
    accessed: 2026-12-07
  - id: githooks
    title: githooks(5)
    resource: https://git-scm.com/docs/githooks
    accessed: 2026-12-07
  - id: gitattributes
    title: gitattributes(5), "filter"
    resource: https://git-scm.com/docs/gitattributes
    accessed: 2026-12-07
  - id: git-check-ignore
    title: git-check-ignore(1)
    resource: https://git-scm.com/docs/git-check-ignore
    accessed: 2026-12-07
  - id: research-2728
    title: "Research #2728: what git guarantees between processes in one checkout"
    resource: https://github.com/pvliesdonk/markdown-vault-mcp/issues/2728
    accessed: 2026-12-07
---

# Git plumbing for recording handed bytes

How the git command line behaves when a commit is built from bytes a caller
hands over instead of from the working tree: storing a blob through the
path's filters, building the tree in an index file of the caller's own,
committing it with `git commit` so hooks and signing still apply, and
bringing the live index in line afterwards. The manual pages were read as
installed with git 2.56.0; the `resource` links name the same pages online.
It leaves out everything about concurrency between processes in one
checkout, which research #2728 records, and staging from the working tree,
which [git-staging-and-commits.md](git-staging-and-commits.md) covers.

## Scope

- Covers: `git hash-object -w --path --stdin` and clean filters, Git LFS
  included; `GIT_INDEX_FILE`; `read-tree` into a private index and what it
  costs `git commit`; `update-index --index-info`; which hooks `git commit`
  runs against a private index; an unborn `HEAD`; `MERGE_HEAD`; the live
  index, its timestamps and `git status` afterwards; `check-ignore`
  against `git add`;
  `commit --only` and a staged version of the same path; gc.
- Does not cover: two processes committing in one checkout (#2728), rebase
  and merge mechanics, pushing.
- Depended on by: `packages/markdown-vault-core/src/markdown_vault_core/git/_cli_engine.py` (the recording
  operations of `GitCliEngine`), `docs/design/design.md` § "`on_write`
  callback", "Recording what was written".

## Claims

Every observed claim was run on git 2.56.0 with
`GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1` in throwaway
repositories; the scripts were not kept.

### Storing a blob from handed bytes

- `hash-object -w` "Actually write[s] the object into the object database";
  `--stdin` reads "the object from standard input instead of from a file".
  [source: git-hash-object]
- `--path` hashes the object "as if it were located at the given path ...
  the path is used to determine which Git filters should be applied to the
  object before it can be placed in the object database", and is "mainly
  useful for hashing temporary files located outside of the working
  directory or files read from stdin". Without it, standard input is stored
  unfiltered: `--no-filters` "is always implied, unless the --path option is
  given". [source: git-hash-object]
- A clean filter set in `.gitattributes` is applied to bytes given on
  standard input with `--path`: with `*.up filter=upper` and a clean command
  of `tr a-z A-Z`, `printf 'shout\n' | git hash-object -w --path=x.up
  --stdin` stores `SHOUT`, and the same bytes with `--path=x.md` store
  `shout`. [observed: scratch repository]
  [pins: tests/test_git_record_written_bytes.py::test_a_clean_filter_applies_to_the_handed_bytes]
- The path is read relative to the directory git runs in, and a
  `.gitattributes` in a subdirectory applies: run from the repository root,
  `--path=sub/y.up` is filtered by the root rule and left alone once
  `sub/.gitattributes` says `y.up -filter`. [observed: scratch repository]
  [pins: tests/test_git_record_written_bytes.py::test_a_clean_filter_applies_to_the_handed_bytes]
- The attributes come from the `.gitattributes` files in the working tree,
  as they do for `git add`: with the file deleted from disk but still in the
  index and in `HEAD`, the filter is no longer applied. [observed: scratch
  repository]
- End-of-line conversion is one of those filters: with `*.txt text`,
  `a\r\nb\r\n` on standard input is stored as `a\nb\n`. [observed: scratch
  repository]
- `--path` cannot be combined with `--no-filters`
  (`error: Can't use --path with --no-filters`). [observed: scratch
  repository]
- **Git LFS.** For a path tracked with `git lfs track '*.bin'` after
  `git lfs install --local`, `git hash-object -w --path=big.bin --stdin`
  stores the pointer text (`version https://git-lfs.github.com/spec/v1`,
  `oid sha256:...`, `size 3000`), writes the content under
  `.git/lfs/objects/`, and returns the same object id that `git add` of a
  file with those bytes puts in the index. [observed: git-lfs 3.8.1]
  [pins: tests/test_git_record_written_bytes.py::test_an_lfs_tracked_path_is_recorded_as_a_pointer]
- A clean command "should not try to access the file on disk, but only act
  as filters on the content provided to them on standard input".
  [source: gitattributes]

### A private index

- `GIT_INDEX_FILE` "specifies an alternate index file. If not specified, the
  default of $GIT_DIR/index is used." [source: git-man]
- A private index file that does not exist is an empty index: `update-index`
  and `read-tree` create it. A file that exists and is empty is not:
  reading it fails with `index file smaller than expected`. [observed:
  scratch repository]
- `git rev-parse --git-path <name>` answers relative to the directory git
  runs in (`.git/<name>`) unless `--path-format=absolute` is given; in a
  linked worktree it answers under `.git/worktrees/<id>/`, where that
  worktree's own `index` and `MERGE_HEAD` also live. [observed: scratch
  repository]
- `read-tree <tree-ish>` reads "the tree information given by <tree-ish>
  into the index, but does not actually update any of the files" it
  caches. [source: git-read-tree]
- **Cost.** An index made by `read-tree HEAD` alone carries no file
  timestamps, so the `git commit` that follows compares every tracked file
  with its blob: 1.5 s for a 600 MB tree of 3,000 files, against 6 ms for
  the same commit when the private index starts as a copy of the live index
  and is then reset with `read-tree --reset HEAD`. [observed: scratch
  repository; the slow form timed twice, the fast one once]
- That works because of the single-tree merge rule: "if the original index
  has an entry for a given pathname, and the contents of the path match with
  the tree being read, the stat info from the index is used", and `--reset`
  is the "Same as -m, except that unmerged entries are discarded instead of
  failing". [source: git-read-tree] After it, the private index equals
  `HEAD`: a path staged only in the live index is gone from the copy.
  [observed: scratch repository]
  [pins: tests/test_git_record_written_bytes.py::test_other_staged_work_stays_staged_and_out_of_the_revision]
- With `core.splitIndex` on, a copy of the live index placed under the git
  directory reads and commits normally. [observed: scratch repository]

### Changing index entries without files

- `--cacheinfo <mode>,<object>,<path>` "Directly insert[s] the specified
  info into the index"; it "is used to register a file that is not in the
  current working directory". `--force-remove` "Remove[s] the file from the
  index even when the working directory still has such a file".
  [source: git-update-index]
- `--index-info` is the batched form of both: it "lets you feed multiple
  entry definitions from the standard input, and [is] designed specifically
  for scripts". A line `mode SP sha1 TAB path` sets an entry, a path is
  "removed by feeding a mode=0 entry for the path", and with `-z` "paths are
  separated with NUL character instead of LF". [source: git-update-index]
- A `mode=0` line for a path the index does not hold exits 0. An entry whose
  path collides with an existing file or directory entry (`a.md/x` over
  `a.md`, `d` over `d/x.md`) replaces it, with or without `--replace`.
  [observed: scratch repository]
- The object id on a `mode=0` line must still parse as one: it is written as
  zeros of the repository's hash length. [unverified] Only the 40-digit form
  was run; a SHA-256 repository would confirm the 64-digit one.

### `git commit` against a private index

- With `GIT_INDEX_FILE` set, `git commit` commits that index's tree on top
  of the current `HEAD` and does not write the live index: its checksum is
  unchanged. [observed: scratch repository]
  [pins: tests/test_git_record_written_bytes.py::test_other_staged_work_stays_staged_and_out_of_the_revision]
- `git commit` "can run commit-msg, prepare-commit-msg, pre-commit,
  post-commit and post-rewrite hooks". [source: git-commit] All four of the
  first run against a private index, each with `GIT_INDEX_FILE` naming it,
  and `git diff --cached` inside `pre-commit`, `prepare-commit-msg` and
  `commit-msg` lists exactly the changed paths. [observed: scratch
  repository]
  [pins: tests/test_git_record_written_bytes.py::TestHooks::test_a_pre_commit_hook_runs_and_can_veto]
- `pre-commit`: "Exiting with a non-zero status from this script causes the
  git commit command to abort before creating a commit." [source: githooks]
  The commit then exits 1 and `HEAD` does not move. [observed: scratch
  repository]
  [pins: tests/test_git_record_written_bytes.py::TestHooks::test_a_pre_commit_hook_runs_and_can_veto]
- A `pre-commit` hook that runs `git add` adds to the private index, so the
  file is in the commit and not in the live index, where it then shows as a
  staged deletion beside an untracked file. `git commit --only -- <path>`
  leaves the same state. [observed: scratch repository]
- `commit.gpgsign` applies: with a stub `gpg.program`, the commit calls it
  and fails when it fails. [observed: scratch repository]
- **Unborn `HEAD`.** With no commit yet, `git symbolic-ref -q HEAD` still
  names the branch and exits 0, `git rev-parse -q --verify HEAD^{commit}`
  exits 1, `git ls-tree HEAD` exits 128, and `git commit` against a private
  index creates the root commit. [observed: scratch repository]
  [pins: tests/test_git_record_written_bytes.py::test_the_first_revision_is_recorded_on_an_unborn_head]
- **Detached `HEAD`.** `git symbolic-ref -q HEAD` exits 1. [observed:
  scratch repository]
  [pins: tests/test_git_record_written_bytes.py::TestRefusals::test_recording_is_refused_on_a_detached_head]
- **`MERGE_HEAD` present.** `git commit` against a private index succeeds
  and concludes the merge: the commit has two parents and `MERGE_HEAD` is
  gone. `commit --only` refuses in that state ("cannot do a partial commit
  during a merge"), so a caller that moves from one to the other has to
  refuse for itself. [observed: scratch repository]
  [pins: tests/test_git_record_written_bytes.py::TestRefusals::test_recording_is_refused_during_a_merge]
- With nothing changed against `HEAD`, the commit exits 1. [observed:
  scratch repository]
- Another commit landing between building the private index and starting
  `git commit` becomes the new commit's parent, with a tree that lacks it;
  `git commit` reads `HEAD` when it starts, so its own check passes.
  [source: research-2728] § A.6 (a). Comparing the new commit's first parent
  with the revision the index was built from detects it afterwards.
  [pins: tests/test_git_record_written_bytes.py::test_a_base_that_moved_is_logged]

### The live index afterwards

- After a commit made from a private index, the live index still holds the
  old entries, so `git status` shows each committed path as a staged
  reversal (`D ` for an added file, `MM` for one whose staged version
  differs). Feeding the same `--index-info` lines to the live index clears
  that: the path reads clean when the file on disk holds the committed
  bytes, ` M` when it has changed since, ` D` when it is gone. Entries for
  other paths, staged ones included, are untouched. [observed: scratch
  repository]
  [pins: tests/test_git_record_written_bytes.py::test_status_is_clean_after_a_write, tests/test_git_record_written_bytes.py::test_other_staged_work_stays_staged_and_out_of_the_revision]
- An entry set through `--index-info` has no file timestamps
  (`git ls-files --debug` shows `mtime: 0:0`), and nothing stamps it until
  the index is refreshed. A plain `git status` does that as a side effect;
  `git --no-optional-locks status` does not. [observed: scratch repository]
- **Cost of leaving them unstamped.** Every later `git commit` on a copy of
  that index compares each unstamped file with its blob again. Over 200
  records of a 1 MB file each, one record went from 162 ms (median of the
  first 20) to 636 ms (the last 20), with all 200 entries unstamped at the
  end; with a refresh after each record it stayed level, 137 ms and 125 ms,
  with none unstamped. [observed: `GitWriteStrategy` in a scratch
  repository, one run each, while a test suite ran on the same machine]
- `--refresh` "Looks at the current index and checks to see if merges or
  updates are needed by checking stat() information." `-q`: "If --refresh
  finds that the index needs an update, the default behavior is to error
  out. This option makes git update-index continue anyway." `--unmerged`
  says the same for unmerged entries, and `--ignore-missing` "Ignores
  missing files during a --refresh". [source: git-update-index]
- `git update-index -q --unmerged --ignore-missing --refresh` stamps each
  entry whose file holds the entry's content, leaves an entry whose file has
  changed or is gone unstamped, changes no entry's object, and exits 0.
  Without `-q` it prints `needs update` and exits 1; with unmerged entries
  and no `--unmerged` it exits 1. [observed: scratch repository]
  [pins: tests/test_git_record_written_bytes.py::test_recorded_entries_are_stamped_and_keep_their_objects]
- `--refresh` cannot share a command with `--index-info`
  (`error: option 'index-info' must be the last argument`). [observed:
  scratch repository]
- **A staged version of the same path.** `git commit --only -- b.md`, with
  one version of `b.md` staged and another on disk, commits the version on
  disk and leaves the index holding it too: the staged version is replaced.
  [observed: scratch repository] An `--index-info` line for the path
  replaces it likewise.
  [pins: tests/test_git_record_written_bytes.py::test_a_staged_version_of_the_same_path_is_replaced]

### Exclude rules

- `check-ignore`: "By default, tracked files are not shown at all since
  they are not subject to exclude rules"; `--no-index` does not "look in the
  index when undertaking the checks". [source: git-check-ignore]
- Plumbing asks no exclude rule: `hash-object` and `update-index
  --index-info` record an ignored path like any other. [observed: the
  pinned tests, which record paths under an ignored directory]
  [pins: tests/test_git_record_written_bytes.py::TestExcludedPaths::test_an_ignored_tracked_path_is_recorded, tests/test_git_record_written_bytes.py::TestExcludedPaths::test_an_ignored_path_staged_by_force_is_recorded]
- `git add -- <path>` on four kinds of path, with `ign/` and `*.log`
  ignored [observed: scratch repository]:

  | Path | `git add` | `check-ignore` | `check-ignore --no-index` |
  |---|---|---|---|
  | untracked, under an ignored directory | refuses (1) | ignored | ignored |
  | untracked, matching a file pattern | refuses (1) | ignored | ignored |
  | tracked, matching a file pattern | adds (0) | not ignored | ignored |
  | tracked, under an ignored directory | refuses (1) | not ignored | ignored |

  So "ignored and untracked" predicts `git add` for three of the four; a
  tracked file under an ignored directory is refused by `git add` although
  no probe calls it both.
  [pins: tests/test_git_record_written_bytes.py::TestExcludedPaths::test_an_ignored_untracked_path_is_nothing_to_record, tests/test_git_record_written_bytes.py::TestExcludedPaths::test_an_ignored_tracked_path_is_recorded]

### Objects not yet referenced

- A blob referenced only by a private index survives a default `git gc` and
  is pruned by `git gc --prune=now`: a private index is not a gc root, and
  only the grace period of `gc.pruneExpire` protects it. [observed: scratch
  repository] [source: research-2728] § A.3. The window between storing a
  blob and committing it is milliseconds.

## Where this project departs from the subject

- A put to a tracked file under an ignored directory is recorded, where
  `git add` refuses it: the engine's rule is "ignored and not tracked is
  nothing to record" (`docs/design/design.md` § "`on_write` callback", "Excluded paths").
- A new entry's mode follows the file on disk only when `core.fileMode` is
  not false; an existing entry keeps the mode `HEAD` records. `git add`
  would record a changed executable bit.

## Not covered

- A SHA-256 repository: the null object id on a removal line.
- Windows: none of this was run there.
- `fsmonitor` and the untracked cache in a copied index: not run.
- A sparse checkout or sparse index: not run.
