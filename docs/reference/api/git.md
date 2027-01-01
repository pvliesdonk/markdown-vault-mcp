---
description: "The git module: commit strategies, history and diffs for a vault under git."
kind: reference
---

# Git Integration

The `git` module provides:

- Auto-commit + deferred push for write operations (via `on_write`)
- Periodic pull (ff-only) primitives used by the server to keep the working tree up to date

## Quick Start

```python { .fragment }
from pathlib import Path
from markdown_vault_core import (
    GitWriteSettings,
    GitWriteStrategy,
    Vault,
    VaultSettings,
)

strategy = GitWriteStrategy(
    GitWriteSettings(token="ghp_your_token", push_delay_s=30),
)

vault = Vault(
    source_dir=Path("/path/to/vault"),
    settings=VaultSettings(read_only=False),
    on_write=strategy,
)

# Writes are now auto-committed and pushed
vault.writer.write("notes/new.md", "Hello world")

# Clean up on shutdown: the vault first, then the strategy you built
vault.close()
strategy.close()
```

## Settings object

`GitWriteStrategy` takes its configuration as one `GitWriteSettings` object, positionally or as `settings=`. The repository path is a separate keyword:

```python { .fragment }
from pathlib import Path
from markdown_vault_core import GitWriteSettings, GitWriteStrategy

settings = GitWriteSettings(token="ghp_your_token", push_delay_s=30)
strategy = GitWriteStrategy(settings, repo_path=Path("/path/to/vault"))
```

Omitting `settings` (or passing `None`) uses `GitWriteSettings()`. The settings object is frozen; use `dataclasses.replace` to derive a changed copy.

## Version control on or off

`GitWriteSettings.version_control` names what keeps the vault's history:

- `"git"`, the default, uses the repository the folder is in. A folder in no repository has no history.
- `"none"` keeps no history and runs no git command, even for a folder inside a repository.

Any other value raises `ConfigurationError`. Use the setting when your program decides per vault:

```python { .run data-expect="settings" }
from markdown_vault_core import GitWriteSettings

keep_history = False
settings = GitWriteSettings(version_control="git" if keep_history else "none")
```

A vault that never keeps a history needs no strategy at all: see [A vault without a store](vault.md#a-vault-without-a-store).

## Migrating from 8.x

The configuration keywords on `GitWriteStrategy` have been removed: `token`, `username`, `repo_url`, `managed`, `enable_pull`, `enable_push`, `push_delay_s`, `commit_name`, `commit_email` and `git_lfs`. Move each value to the same-named field on `GitWriteSettings`. Replace `GitWriteStrategy(token=token, push_delay_s=30, repo_path=root)` with:

```python { .fragment }
strategy = GitWriteStrategy(
    GitWriteSettings(token=token, push_delay_s=30),
    repo_path=root,
)
```

Old keywords now raise `TypeError`, including when their values match the defaults or when `settings` is also supplied. The first positional argument is now the settings object, so a call that passed the token positionally must change too. `repo_path` remains a keyword on `GitWriteStrategy`. Defaults are unchanged.

The `git_write_strategy()` helper has been removed. Its `push_delay_s` defaulted to `0`, not `30`, so replace `git_write_strategy(token=token)` with:

```python { .fragment }
strategy = GitWriteStrategy(GitWriteSettings(token=token, push_delay_s=0))
```

### History and comparison names

History is named in revisions, the word the `read` tool's `revision` argument, `reader.read_revision()` and the `previous_revision` of a write result already use. The rename covers the `get_history` and `get_diff` tools, `ReaderFacet`, `GitWriteStrategy` and the `HistorySource` protocol of a custom store:

| 8.x | Now |
|---|---|
| `HistoryEntry.sha`, `CommitDiff.sha` | `revision` |
| `HistoryEntry.short_sha`, `CommitDiff.short_sha` | removed |
| `get_diff(since_sha=...)` | `get_diff(since_revision=...)` |
| `get_diff(per_commit=...)`, `get_file_diff(per_commit=...)` | `per_revision` |
| tool result key `commits` | `revisions` |

The abbreviated identifier has no replacement. A revision is opaque: pass it on as you received it, and shorten it yourself only for display. The old names are not accepted as aliases, so a library call that still passes one raises `TypeError`, and a tool call that does is refused as an unknown argument.

### What a pull did

`PullResult`, which `force_pull()` returns and the `sync_now` tool reports under `pull`, says what the pull did in one field, `outcome`. It is always present and takes one of the values of `PullOutcome`:

| 8.x | Now |
|---|---|
| `PullResult.from_sha`, `PullResult.to_sha` | `revision_before`, `revision_after` |
| `PullResult.commits_pulled` | `revisions_received` |
| `PullResult.fast_forward`, `PullResult.reason` | `outcome` |
| `PullResult.detail` | removed |
| `PullResult.head_unchanged_failure(from_sha, reason, detail)` | `head_unchanged_failure(revision_before, outcome)` |
| tool result key `would_apply` (dry run) | `would_change` |
| no reason, nothing new | `outcome="up_to_date"`, `PULL_OUTCOME_UP_TO_DATE` |
| no reason, `fast_forward=True` | `"advanced"`, `PULL_OUTCOME_ADVANCED` |
| no reason, `fast_forward=True` on a dry run | `"would_advance"`, `PULL_OUTCOME_WOULD_ADVANCE` |
| `PULL_REASON_DIVERGED`, `"diverged"` (dry run) | `PULL_OUTCOME_WOULD_MERGE`, `"would_merge"` |
| `PULL_REASON_MERGED`, `"merged"` | `PULL_OUTCOME_MERGED`, `"merged"` |
| `PULL_REASON_CONFLICTS_RESOLVED_WITH_SIBLINGS`, `"conflicts_resolved_with_siblings"` | `PULL_OUTCOME_CONFLICTS_KEPT`, `"conflicts_kept"` |
| `PULL_REASON_CONFLICT_RESOLUTION_FAILED`, `"conflict_resolution_failed"` | `PULL_OUTCOME_NOT_COMBINED`, `"not_combined"`; or `PULL_OUTCOME_UNRELATED_HISTORY`, `"unrelated_history"`; or `PULL_OUTCOME_BLOCKED_BY_UNRECORDED_CHANGES`, `"blocked_by_unrecorded_changes"` |
| `PULL_REASON_FETCH_FAILED`, `"fetch_failed"` | `PULL_OUTCOME_REMOTE_UNREACHABLE`, `"remote_unreachable"` |
| `PULL_REASON_NO_REMOTE`, `PULL_REASON_NO_HISTORY`, `PULL_REASON_PULL_DISABLED` | `PULL_OUTCOME_NO_REMOTE`, `PULL_OUTCOME_NO_HISTORY`, `PULL_OUTCOME_PULL_DISABLED`; the values are unchanged |
| `PULL_REASON_REBASED`, `PULL_REASON_NON_FAST_FORWARD_WITH_CONFLICTS` | removed; no pull produced them |

`outcome` is a required field, and constructing a `PullResult` with a word outside `PullOutcome` raises `ValueError`. A custom store that builds its own results must name one.

`unrelated_history` is new. A remote whose history shares no revision with the vault's was already refused, as `conflict_resolution_failed`; it now has an outcome of its own. A dry run does not attempt the merge, so it reports `would_merge` for such a remote.

`blocked_by_unrecorded_changes` is new as well. It is for a pull that only had to move the vault forward to the remote's revisions and met a file with unrecorded changes in their place. That pull reported `conflict_resolution_failed` although it had nothing to combine. The same file in the way of a merge of two diverged sides is still `not_combined`, and so is a pull stopped by a detached `HEAD` or another process's unfinished rebase or merge. A dry run does not attempt the move, so it reports `would_advance`.

`detail` carried what the engine said when a pull could not combine the two sides. Those words are in the server log, on the `git_integration_failed` line, and no longer on the result.

A write result's `remote` block, and the `stats` tool's, take the outcome as their `reason` ([Health and the last library names](#health-and-the-last-library-names)). The webhook endpoints answer a push before they pull, so their answer carries no outcome; the log line `webhook_force_pull_not_applied` has it as `reason`.

As above, the old names are not accepted as aliases.

### What a push did

`PushResult`, which `force_push()` returns and the `sync_now` tool reports under `push`, says what the push did in one field, `outcome`. It is always present and takes one of the values of `PushOutcome`:

| 8.x | Now |
|---|---|
| `PushResult.commits_pushed` | `revisions_published` |
| `PushResult.remote_sha_before`, `PushResult.remote_sha_after` | `remote_revision_before`, `remote_revision_after` |
| `PushResult.reason` | `outcome` |
| no reason, pushed | `outcome="published"`, `PUSH_OUTCOME_PUBLISHED` |
| no reason, nothing to push | `"nothing_to_publish"`, `PUSH_OUTCOME_NOTHING_TO_PUBLISH` |
| `PUSH_REASON_NON_FAST_FORWARD`, `"non_fast_forward"` | `PUSH_OUTCOME_REMOTE_HAS_NEWER`, `"remote_has_newer"` |
| `PUSH_REASON_PUSH_FAILED`, `"push_failed"` | `PUSH_OUTCOME_FAILED`, `"failed"` |
| `PUSH_REASON_NO_REMOTE`, `"no_remote"` | `PUSH_OUTCOME_NO_REMOTE`, `"no_remote"`; or, on a vault that keeps no history, `PUSH_OUTCOME_NO_HISTORY`, `"no_history"` |
| `PUSH_REASON_DRY_RUN_UNSUPPORTED`, `"dry_run_unsupported"` | `PUSH_OUTCOME_NOT_PREVIEWABLE`, `"not_previewable"` |
| `SyncHealthTracker.push_failed(reason, detail)` | `push_failed(outcome, detail)` |

`outcome` is a required field, and constructing a `PushResult` with a word outside `PushOutcome` raises `ValueError`. A custom store that builds its own results must name one. `health.push_failure_reason()` keeps its name and now returns a `PushOutcome`.

`no_history` is new for a push. A vault that keeps no history answered a push with `no_remote`; it now gives the answer its pull gives.

`hint` stays, and the server writes every one. On a failed push it held the first 200 characters of what git printed, which could include the remote's address. Those words are in the server log, on the `git_push_failed` line and as the `cause=` of the `git_remote_unsynced` line, and no longer on the result. The other hints are reworded: they name no branch and no git command.

A write result's `remote` block, and the `stats` tool's, take the outcome as their `reason` ([Health and the last library names](#health-and-the-last-library-names)).

### The sync tool

The tool that pulls and pushes on request is `sync_now`, and its result names the vault's revision in the words the history tools use:

| 8.x | Now |
|---|---|
| tool `git_sync` | `sync_now` |
| result `head_sha` | `revision`: the vault's revision after the call |
| result `branch` | removed |
| `Syncer.head_sha(git_root)`, `GitWriteStrategy.head_sha(git_root)` | `current_revision(git_root)` |
| `Syncer.branch_name(git_root)`, `GitWriteStrategy.branch_name(git_root)` | removed |
| no counterpart | `Syncer.retry_pending_push()`, `Vault.retry_pending_push()` |

`git_sync` is not kept as an alias: a call to it is answered as a call to any unknown tool is. A client finds the new name when it next lists the server's tools; a prompt or a script that names `git_sync` has to be changed by hand.

**Operators: change `git_sync` to `sync_now` in `MARKDOWN_VAULT_MCP_TOOLS_ALLOW` and `MARKDOWN_VAULT_MCP_TOOLS_DENY`.** Both settings match tool names, and the server does not rename an entry. A name that matches no tool only logs a warning at startup, `tool_denylist_unmatched` or `tool_allowlist_unmatched`, with `renamed=git_sync->sync_now`. An allow-list that still says `git_sync` hides the sync tool; a deny-list that still says `git_sync` no longer hides it, so `sync_now` is offered where the tool had been turned off.

`branch` and `branch_name` go without a replacement. Which line of history the engine keeps the vault on is the engine's own term, and nothing a caller does with a vault depends on it. A custom store written against `Syncer` renames `head_sha` to `current_revision` and drops `branch_name`. A store that still has only `head_sha` no longer passes `isinstance(store, Syncer)`, and `Vault` calls `current_revision` on it when it reads the vault's revision.

`retry_pending_push()` is new. A webhook delivery calls it after its pull, so that a push a write left pending goes out once the pull has merged the remote's commits, as it does after each periodic pull. A custom store written against `Syncer` adds it. The method pushes what is pending, and does nothing when nothing is. A push the remote refuses is reported through the store's sync health and is not raised. A store that lacks it no longer passes `isinstance(store, Syncer)`.

In the server log, the `source=` value on the lines a reindex after the tool's pull writes is `sync_now`, and the `cause=` of a `git_remote_unsynced` line for a push the remote rejected as behind is a new sentence. It no longer tells the operator to run a tool; it says which pull brings the remote's commits in. The `git_sync_branch_read_failed` warning is gone with the field it served.

### Health and the last library names

The `remote` block of a write result and of `stats`, which `SyncHealth.as_payload()` builds, names what opened the condition in the words a sync outcome uses. `SyncHealth.reason` holds the same word:

| 8.x `reason` | Now |
|---|---|
| `"push_failed"` | `"failed"` |
| `"non_fast_forward"` | `"remote_has_newer"` |
| `"conflict_resolution_failed"` | `"not_combined"`; or `"unrelated_history"` when the remote's history shares nothing with the vault's; or `"blocked_by_unrecorded_changes"` when a pull that only had to move the vault forward met a file with unrecorded changes |
| `"uncommitted_changes"`, `WORKTREE_REASON_UNCOMMITTED_CHANGES` | `"unrecorded_changes"`, `HEALTH_REASON_UNRECORDED_CHANGES` |

`state` and `since` are unchanged. The two `detail` sentences are reworded and name no engine. A client that compares `reason` to one of the old words has to be changed by hand.

**Operators: the log lines are unchanged.** `git_remote_unsynced`, `git_remote_still_unsynced` and `git_remote_unsynced_also` keep `reason=push_failed`, `reason=non_fast_forward` and `reason=conflict_resolution_failed`, and `git_worktree_dirty` keeps `reason=uncommitted_changes`. A search or an alert written against them keeps working; the word in a log line and the word in a result now differ.

The refusals of `read(revision=...)`, `get_history` and `get_diff` are reworded in the same way. Their exception classes are unchanged, so code that catches `InvalidRequestError` is unaffected; code that matches the message text is not.

Four library names follow:

| 8.x | Now |
|---|---|
| `CommitDiff` | `RevisionDiff` |
| `Vault.git_head()` | `Vault.current_revision()` |
| `Vault.reconcile_index_with_head(source=...)` | `Vault.reconcile_index_with_revision(source=...)` |
| `OkfLogResult.commits`, and the `okf_seed_log` tool's result key `commits` | `revisions` |

The old names are not accepted as aliases.

## Migrating from 4.x

`GitWriteStrategy` no longer accepts `commit_name_claim` or `commit_email_claim`. Remove these constructor arguments.

Programs that write through a `Vault` name the author with [`change_author()`](vault.md#naming-who-makes-a-change) around the write. Claim extraction belongs at the request boundary; the strategy does not read tokens.

Server operators keep using `MARKDOWN_VAULT_MCP_GIT_COMMIT_NAME_CLAIM` and `MARKDOWN_VAULT_MCP_GIT_COMMIT_EMAIL_CLAIM`. The server reads those claims when the tool call arrives. A configured claim that an authenticated token cannot supply still produces its warning and falls back to the static identity.

The older startup warning about missing `git config user.email` is removed. The strategy supplies its configured committer name and email, falling back to `markdown-vault-mcp <noreply@markdown-vault-mcp>`, so an empty checkout identity is supported.

## API Reference

<!-- vale off -->
::: markdown_vault_core.GitWriteSettings

::: markdown_vault_core.GitWriteStrategy
    options:
      members: [flush, close]

::: markdown_vault_core.PullResult

::: markdown_vault_core.PushResult

::: markdown_vault_core.SyncHealth
<!-- vale on -->

A program constructs a `GitWriteStrategy`, hands it to a `Vault` and closes it. Its other methods are what the vault calls on its store; use the vault's own operations instead.

Writing a subclass is not supported yet. `GitWriteStrategy` declares every flag of the store protocol below as true.
Its `accepts_written_bytes` is computed: a subclass that overrides
`on_write_batch` or `__call__` does not inherit it. Accept the
`written_bytes` keyword in both, then set `accepts_written_bytes = True`.

## Implementing a store

Implementing a store outside this repository is not supported yet ([#2011](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2011)). The protocol below can change in any release.

A store is an object that satisfies the `VersionedStore` protocol of
`markdown_vault_core.git`. Its write half is `Versioner`, and that half
declares everything the vault asks of a store when a write completes. Every
member is required. `isinstance(store, VersionedStore)` is false for an object
that lacks one, and a type checker rejects it where a `VersionedStore` is
expected.

| Member | What the store declares |
|--------|-------------------------|
| `accepts_batch` | `True`: the writes of one [group](vault.md#recording-several-writes-as-one-change) arrive together, in one `on_write_batch` call. `False`: every write arrives in its own `__call__`. |
| `accepts_old_path` | Whether `__call__` is given `old_path=` for a rename |
| `accepts_principal` | Whether `__call__` is given `principal=`, the identity that made the write |
| `accepts_primary_paths` | Whether `on_write_batch` is given `primary_paths=` |
| `accepts_written_bytes` | Whether both methods are given `written_bytes=`, the bytes each write stored |
| `__call__(path, content, operation, *, old_path=None, principal=None, written_bytes=None)` | Records one write |
| `on_write_batch(items, tool_name, *, primary_paths=None, written_bytes=None)` | Records the writes of one group as one change, all by the same author; `tool_name` is the group's label |

A flag is a `bool` the store exposes as a class attribute or as a read-only
property. The vault reads the flags once, when it is built, and passes a
keyword only where the matching flag is true. Both methods still declare every
keyword.

A store that does not batch sets `accepts_batch = False` and still defines
`on_write_batch`, which is then never called and can have an empty body. A
store that batches still receives `__call__` for a write made outside a
group.

The names are the same ones a plain `on_write` function can set as
attributes. For a function they stay optional. See
[`WriteCallback`](types.md).

<!-- vale off -->
::: markdown_vault_core.git.Versioner
<!-- vale on -->
