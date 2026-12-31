# Git Integration

The `git` module provides:

- Auto-commit + deferred push for write operations (via `on_write`)
- Periodic pull (ff-only) primitives used by the server to keep the working tree up to date

## Quick Start

```
from pathlib import Path
from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy
from markdown_vault_mcp.vault import Vault, VaultSettings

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

```
from pathlib import Path
from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy

settings = GitWriteSettings(token="ghp_your_token", push_delay_s=30)
strategy = GitWriteStrategy(settings, repo_path=Path("/path/to/vault"))
```

Omitting `settings` (or passing `None`) uses `GitWriteSettings()`. The settings object is frozen; use `dataclasses.replace` to derive a changed copy.

## Migrating from 8.x

The configuration keywords on `GitWriteStrategy` have been removed: `token`, `username`, `repo_url`, `managed`, `enable_pull`, `enable_push`, `push_delay_s`, `commit_name`, `commit_email` and `git_lfs`. Move each value to the same-named field on `GitWriteSettings`. Replace `GitWriteStrategy(token=token, push_delay_s=30, repo_path=root)` with:

```
strategy = GitWriteStrategy(
    GitWriteSettings(token=token, push_delay_s=30),
    repo_path=root,
)
```

Old keywords now raise `TypeError`, including when their values match the defaults or when `settings` is also supplied. The first positional argument is now the settings object, so a call that passed the token positionally must change too. `repo_path` remains a keyword on `GitWriteStrategy`. Defaults are unchanged.

The `git_write_strategy()` helper has been removed. Its `push_delay_s` defaulted to `0`, not `30`, so replace `git_write_strategy(token=token)` with:

```
strategy = GitWriteStrategy(GitWriteSettings(token=token, push_delay_s=0))
```

### History and comparison names

History is named in revisions, the word the `read` tool's `revision` argument, `reader.read_revision()` and the `previous_revision` of a write result already use. The rename covers the `get_history` and `get_diff` tools, `ReaderFacet`, `GitWriteStrategy` and the `HistorySource` protocol of a custom store:

| 8.x                                                         | Now                            |
| ----------------------------------------------------------- | ------------------------------ |
| `HistoryEntry.sha`, `CommitDiff.sha`                        | `revision`                     |
| `HistoryEntry.short_sha`, `CommitDiff.short_sha`            | removed                        |
| `get_diff(since_sha=...)`                                   | `get_diff(since_revision=...)` |
| `get_diff(per_commit=...)`, `get_file_diff(per_commit=...)` | `per_revision`                 |
| tool result key `commits`                                   | `revisions`                    |

The abbreviated identifier has no replacement. A revision is opaque: pass it on as you received it, and shorten it yourself only for display. The old names are not accepted as aliases, so a library call that still passes one raises `TypeError`, and a tool call that does is refused as an unknown argument.

### What a pull did

`PullResult`, which `force_pull()` returns and the `sync_now` tool reports under `pull`, says what the pull did in one field, `outcome`. It is always present and takes one of the values of `PullOutcome`:

| 8.x                                                                                  | Now                                                                                                                                                                                           |
| ------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `PullResult.from_sha`, `PullResult.to_sha`                                           | `revision_before`, `revision_after`                                                                                                                                                           |
| `PullResult.commits_pulled`                                                          | `revisions_received`                                                                                                                                                                          |
| `PullResult.fast_forward`, `PullResult.reason`                                       | `outcome`                                                                                                                                                                                     |
| `PullResult.detail`                                                                  | removed                                                                                                                                                                                       |
| `PullResult.head_unchanged_failure(from_sha, reason, detail)`                        | `head_unchanged_failure(revision_before, outcome)`                                                                                                                                            |
| tool result key `would_apply` (dry run)                                              | `would_change`                                                                                                                                                                                |
| no reason, nothing new                                                               | `outcome="up_to_date"`, `PULL_OUTCOME_UP_TO_DATE`                                                                                                                                             |
| no reason, `fast_forward=True`                                                       | `"advanced"`, `PULL_OUTCOME_ADVANCED`                                                                                                                                                         |
| no reason, `fast_forward=True` on a dry run                                          | `"would_advance"`, `PULL_OUTCOME_WOULD_ADVANCE`                                                                                                                                               |
| `PULL_REASON_DIVERGED`, `"diverged"` (dry run)                                       | `PULL_OUTCOME_WOULD_MERGE`, `"would_merge"`                                                                                                                                                   |
| `PULL_REASON_MERGED`, `"merged"`                                                     | `PULL_OUTCOME_MERGED`, `"merged"`                                                                                                                                                             |
| `PULL_REASON_CONFLICTS_RESOLVED_WITH_SIBLINGS`, `"conflicts_resolved_with_siblings"` | `PULL_OUTCOME_CONFLICTS_KEPT`, `"conflicts_kept"`                                                                                                                                             |
| `PULL_REASON_CONFLICT_RESOLUTION_FAILED`, `"conflict_resolution_failed"`             | `PULL_OUTCOME_NOT_COMBINED`, `"not_combined"`; or `PULL_OUTCOME_UNRELATED_HISTORY`, `"unrelated_history"`; or `PULL_OUTCOME_BLOCKED_BY_UNRECORDED_CHANGES`, `"blocked_by_unrecorded_changes"` |
| `PULL_REASON_FETCH_FAILED`, `"fetch_failed"`                                         | `PULL_OUTCOME_REMOTE_UNREACHABLE`, `"remote_unreachable"`                                                                                                                                     |
| `PULL_REASON_NO_REMOTE`, `PULL_REASON_NO_HISTORY`, `PULL_REASON_PULL_DISABLED`       | `PULL_OUTCOME_NO_REMOTE`, `PULL_OUTCOME_NO_HISTORY`, `PULL_OUTCOME_PULL_DISABLED`; the values are unchanged                                                                                   |
| `PULL_REASON_REBASED`, `PULL_REASON_NON_FAST_FORWARD_WITH_CONFLICTS`                 | removed; no pull produced them                                                                                                                                                                |

`outcome` is a required field, and constructing a `PullResult` with a word outside `PullOutcome` raises `ValueError`. A custom store that builds its own results must name one.

`unrelated_history` is new. A remote whose history shares no revision with the vault's was already refused, as `conflict_resolution_failed`; it now has an outcome of its own. A dry run does not attempt the merge, so it reports `would_merge` for such a remote.

`blocked_by_unrecorded_changes` is new as well. It is for a pull that only had to move the vault forward to the remote's revisions and met a file with unrecorded changes in their place. That pull reported `conflict_resolution_failed` although it had nothing to combine. The same file in the way of a merge of two diverged sides is still `not_combined`, and so is a pull stopped by a detached `HEAD` or another process's unfinished rebase or merge. A dry run does not attempt the move, so it reports `would_advance`.

`detail` carried what the engine said when a pull could not combine the two sides. Those words are in the server log, on the `git_integration_failed` line, and no longer on the result.

A write result's `remote` block, and the `stats` tool's, take the outcome as their `reason` ([Health and the last library names](#health-and-the-last-library-names)). The webhook endpoints answer a push before they pull, so their answer carries no outcome; the log line `webhook_force_pull_not_applied` has it as `reason`.

As above, the old names are not accepted as aliases.

### What a push did

`PushResult`, which `force_push()` returns and the `sync_now` tool reports under `push`, says what the push did in one field, `outcome`. It is always present and takes one of the values of `PushOutcome`:

| 8.x                                                           | Now                                                                                                                      |
| ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `PushResult.commits_pushed`                                   | `revisions_published`                                                                                                    |
| `PushResult.remote_sha_before`, `PushResult.remote_sha_after` | `remote_revision_before`, `remote_revision_after`                                                                        |
| `PushResult.reason`                                           | `outcome`                                                                                                                |
| no reason, pushed                                             | `outcome="published"`, `PUSH_OUTCOME_PUBLISHED`                                                                          |
| no reason, nothing to push                                    | `"nothing_to_publish"`, `PUSH_OUTCOME_NOTHING_TO_PUBLISH`                                                                |
| `PUSH_REASON_NON_FAST_FORWARD`, `"non_fast_forward"`          | `PUSH_OUTCOME_REMOTE_HAS_NEWER`, `"remote_has_newer"`                                                                    |
| `PUSH_REASON_PUSH_FAILED`, `"push_failed"`                    | `PUSH_OUTCOME_FAILED`, `"failed"`                                                                                        |
| `PUSH_REASON_NO_REMOTE`, `"no_remote"`                        | `PUSH_OUTCOME_NO_REMOTE`, `"no_remote"`; or, on a vault that keeps no history, `PUSH_OUTCOME_NO_HISTORY`, `"no_history"` |
| `PUSH_REASON_DRY_RUN_UNSUPPORTED`, `"dry_run_unsupported"`    | `PUSH_OUTCOME_NOT_PREVIEWABLE`, `"not_previewable"`                                                                      |
| `SyncHealthTracker.push_failed(reason, detail)`               | `push_failed(outcome, detail)`                                                                                           |

`outcome` is a required field, and constructing a `PushResult` with a word outside `PushOutcome` raises `ValueError`. A custom store that builds its own results must name one. `health.push_failure_reason()` keeps its name and now returns a `PushOutcome`.

`no_history` is new for a push. A vault that keeps no history answered a push with `no_remote`; it now gives the answer its pull gives.

`hint` stays, and the server writes every one. On a failed push it held the first 200 characters of what git printed, which could include the remote's address. Those words are in the server log, on the `git_push_failed` line and as the `cause=` of the `git_remote_unsynced` line, and no longer on the result. The other hints are reworded: they name no branch and no git command.

A write result's `remote` block, and the `stats` tool's, take the outcome as their `reason` ([Health and the last library names](#health-and-the-last-library-names)).

### The sync tool

The tool that pulls and pushes on request is `sync_now`, and its result names the vault's revision in the words the history tools use:

| 8.x                                                                      | Now                                                         |
| ------------------------------------------------------------------------ | ----------------------------------------------------------- |
| tool `git_sync`                                                          | `sync_now`                                                  |
| result `head_sha`                                                        | `revision`: the vault's revision after the call             |
| result `branch`                                                          | removed                                                     |
| `Syncer.head_sha(git_root)`, `GitWriteStrategy.head_sha(git_root)`       | `current_revision(git_root)`                                |
| `Syncer.branch_name(git_root)`, `GitWriteStrategy.branch_name(git_root)` | removed                                                     |
| no counterpart                                                           | `Syncer.retry_pending_push()`, `Vault.retry_pending_push()` |

`git_sync` is not kept as an alias: a call to it is answered as a call to any unknown tool is. A client finds the new name when it next lists the server's tools; a prompt or a script that names `git_sync` has to be changed by hand.

**Operators: change `git_sync` to `sync_now` in `MARKDOWN_VAULT_MCP_TOOLS_ALLOW` and `MARKDOWN_VAULT_MCP_TOOLS_DENY`.** Both settings match tool names, and the server does not rename an entry. A name that matches no tool only logs a warning at startup, `tool_denylist_unmatched` or `tool_allowlist_unmatched`, with `renamed=git_sync->sync_now`. An allow-list that still says `git_sync` hides the sync tool; a deny-list that still says `git_sync` no longer hides it, so `sync_now` is offered where the tool had been turned off.

`branch` and `branch_name` go without a replacement. Which line of history the engine keeps the vault on is the engine's own term, and nothing a caller does with a vault depends on it. A custom store written against `Syncer` renames `head_sha` to `current_revision` and drops `branch_name`. A store that still has only `head_sha` no longer passes `isinstance(store, Syncer)`, and `Vault` calls `current_revision` on it when it reads the vault's revision.

`retry_pending_push()` is new. A webhook delivery calls it after its pull, so that a push a write left pending goes out once the pull has merged the remote's commits, as it does after each periodic pull. A custom store written against `Syncer` adds it. The method pushes what is pending, and does nothing when nothing is. A push the remote refuses is reported through the store's sync health and is not raised. A store that lacks it no longer passes `isinstance(store, Syncer)`.

In the server log, the `source=` value on the lines a reindex after the tool's pull writes is `sync_now`, and the `cause=` of a `git_remote_unsynced` line for a push the remote rejected as behind is a new sentence. It no longer tells the operator to run a tool; it says which pull brings the remote's commits in. The `git_sync_branch_read_failed` warning is gone with the field it served.

### Health and the last library names

The `remote` block of a write result and of `stats`, which `SyncHealth.as_payload()` builds, names what opened the condition in the words a sync outcome uses. `SyncHealth.reason` holds the same word:

| 8.x `reason`                                                   | Now                                                                                                                                                                                                                               |
| -------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `"push_failed"`                                                | `"failed"`                                                                                                                                                                                                                        |
| `"non_fast_forward"`                                           | `"remote_has_newer"`                                                                                                                                                                                                              |
| `"conflict_resolution_failed"`                                 | `"not_combined"`; or `"unrelated_history"` when the remote's history shares nothing with the vault's; or `"blocked_by_unrecorded_changes"` when a pull that only had to move the vault forward met a file with unrecorded changes |
| `"uncommitted_changes"`, `WORKTREE_REASON_UNCOMMITTED_CHANGES` | `"unrecorded_changes"`, `HEALTH_REASON_UNRECORDED_CHANGES`                                                                                                                                                                        |

`state` and `since` are unchanged. The two `detail` sentences are reworded and name no engine. A client that compares `reason` to one of the old words has to be changed by hand.

**Operators: the log lines are unchanged.** `git_remote_unsynced`, `git_remote_still_unsynced` and `git_remote_unsynced_also` keep `reason=push_failed`, `reason=non_fast_forward` and `reason=conflict_resolution_failed`, and `git_worktree_dirty` keeps `reason=uncommitted_changes`. A search or an alert written against them keeps working; the word in a log line and the word in a result now differ.

The refusals of `read(revision=...)`, `get_history` and `get_diff` are reworded in the same way. Their exception classes are unchanged, so code that catches `InvalidRequestError` is unaffected; code that matches the message text is not.

Four library names follow:

| 8.x                                                                        | Now                                               |
| -------------------------------------------------------------------------- | ------------------------------------------------- |
| `CommitDiff`                                                               | `RevisionDiff`                                    |
| `Vault.git_head()`                                                         | `Vault.current_revision()`                        |
| `Vault.reconcile_index_with_head(source=...)`                              | `Vault.reconcile_index_with_revision(source=...)` |
| `OkfLogResult.commits`, and the `okf_seed_log` tool's result key `commits` | `revisions`                                       |

The old names are not accepted as aliases.

## Migrating from 4.x

`GitWriteStrategy` no longer accepts `commit_name_claim` or `commit_email_claim`. Remove these constructor arguments.

Author identity is supplied per write as a resolved `Principal`, through the callback's `principal=` argument. Integrations writing through `Vault` can use `markdown_vault_mcp._identity.bound_principal` around the write. Claim extraction belongs at the request boundary; the strategy does not read tokens.

Server operators keep using `MARKDOWN_VAULT_MCP_GIT_COMMIT_NAME_CLAIM` and `MARKDOWN_VAULT_MCP_GIT_COMMIT_EMAIL_CLAIM`. Configuration assembly registers those keys with the identity layer, which resolves them when the tool call arrives. A configured claim that an authenticated token cannot supply still produces its warning and falls back to the static identity.

The older startup warning about missing `git config user.email` is removed. The strategy supplies its configured committer name and email, falling back to `markdown-vault-mcp <noreply@markdown-vault-mcp>`, so an empty checkout identity is supported.

## API Reference

## `GitWriteSettings(*, token=None, username='x-access-token', repo_url=None, managed=False, enable_pull=True, enable_push=True, push_delay_s=30.0, commit_name=None, commit_email=None, git_lfs=True, engines=GIT_COMMAND_LINE, clock=SYSTEM_CLOCK)`

The configuration a :class:`GitWriteStrategy` is built from.

It is the only way to configure the strategy: the constructor takes one instance and the repository path (#1569). Every field has a default, so `GitWriteSettings()` is the strategy's default configuration. The instance is frozen and its `repr` omits `token`, `engines` and `clock`.

Attributes:

| Name           | Type            | Description                                                                                                                                                                                                                                                       |
| -------------- | --------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `token`        | \`str           | None\`                                                                                                                                                                                                                                                            |
| `username`     | `str`           | Username used with token auth (GitHub-compatible default).                                                                                                                                                                                                        |
| `repo_url`     | \`str           | None\`                                                                                                                                                                                                                                                            |
| `managed`      | `bool`          | When True, the strategy clones into an empty repo_path or validates origin on an existing repository.                                                                                                                                                             |
| `enable_pull`  | `bool`          | Enable fetch + ff-only sync methods.                                                                                                                                                                                                                              |
| `enable_push`  | `bool`          | Enable deferred push behavior.                                                                                                                                                                                                                                    |
| `push_delay_s` | `float`         | Seconds of idle before pushing. 0 disables the timer (push only on close).                                                                                                                                                                                        |
| `commit_name`  | \`str           | None\`                                                                                                                                                                                                                                                            |
| `commit_email` | \`str           | None\`                                                                                                                                                                                                                                                            |
| `git_lfs`      | `bool`          | Run git lfs pull during lazy initialisation, so LFS pointers are resolved before the first write is committed. Requires git-lfs on PATH; a failure is logged at ERROR and never propagated.                                                                       |
| `engines`      | `EngineBuilder` | What builds the vault's engine, in place before the store asks its first question about the repository (#2516). The default runs the git command line; :func:~markdown_vault_mcp.git.\_engines.engine_builder maps the operator's version-control setting to one. |
| `clock`        | `Clock`         | The clock the wait before another look at the working tree is measured on.                                                                                                                                                                                        |

## `GitWriteStrategy(settings=None, *, repo_path=None)`

Stateful git strategy: commit per tool call, deferred push.

On each callback invocation:

1. Hands the change, with the bytes the write stored, to the engine.
1. Records it with an auto-generated message (`"operation: path"`).
1. Resets the push timer — push fires after `push_delay_s` of idle.

Writes fired by one MCP tool call are grouped by the dispatcher (#1264) and arrive at :meth:`on_write_batch`, which hands over every path the same scoped way and records them once as `"<tool>: N files"`. A call touching a single file ordinarily names that file instead; folder moves name their roots even for one file. A write with no owning tool call takes the per-write path above.

Push is deferred to an idle timer on a background thread that resets on each write. When the timer fires (no writes for `push_delay_s`), all accumulated local commits are pushed in a single `git push`.

On startup, any unpushed local commits (from a previous crash) are pushed immediately.

Parameters:

| Name        | Type               | Description | Default                                                                                                                                                                                                                                                                         |
| ----------- | ------------------ | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `settings`  | \`GitWriteSettings | None\`      | The strategy's configuration; None means GitWriteSettings(). It may be passed positionally or by keyword. :class:GitWriteSettings documents each field.                                                                                                                         |
| `repo_path` | \`Path             | None\`      | Optional repository path used for startup validation and reporting uncommitted files without modifying them. When set together with a token in settings, startup raises :class:~markdown_vault_mcp.exceptions.ConfigurationError if origin uses SSH transport instead of HTTPS. |

Configuration arrives only through `settings` (#1569): the constructor has no parameter per setting, so a keyword such as `token=` raises :exc:`TypeError`. A new setting is a new :class:`GitWriteSettings` field.

Author identity arrives per write as a resolved `principal`. OIDC claim-key registration belongs to :func:`markdown_vault_mcp._identity.configure_identity_claims`, not this constructor (#1236).

Whoever builds the strategy owns it: retain a reference and call :meth:`close` after `Vault.close()`, so the final push flushes behind the drained commits. `Vault.close()` stops the pull loop it started but never closes the strategy (#1765).

Example::

```
strategy = GitWriteStrategy(
    GitWriteSettings(token="ghp_...", push_delay_s=30)
)
vault = Vault(on_write=strategy, ...)
# ... writes happen, push deferred ...
vault.close()
strategy.close()  # final flush
```

### `accepts_written_bytes`

Whether this strategy takes the bytes each write stored (#2726).

The opt-in of :data:`~markdown_vault_mcp.types.ACCEPTS_WRITTEN_BYTES_ATTR`, so the bytes reach the recording port with the change. A subclass that overrides :meth:`on_write_batch` or :meth:`__call__` may not take the `written_bytes` keyword, so it is not opted in by inheritance: it sets `accepts_written_bytes = True` itself once both of its methods accept the keyword.

### `is_managed`

Whether this strategy owns a managed clone of a remote repository.

Part of the :class:`~markdown_vault_mcp.git.interfaces.Syncer` seam (#1229): the `sync_now` tool gates on it, and did so by reading the private attribute before the promotion.

### `synchronizes`

Whether this store pulls from or pushes to a remote at all.

### `last_synchronized`

When this copy last held all the other copies had published, in UTC.

A pull that brought in what there was dates it, and so does a push the remote took. Read without the strategy-wide lock, like :meth:`sync_health`.

### `submodule_guard(source_dir)`

Return the guard for writes into histories nested in this vault's.

It asks the builder this store asks, so a vault that keeps no history guards nothing.

Parameters:

| Name         | Type   | Description     | Default    |
| ------------ | ------ | --------------- | ---------- |
| `source_dir` | `Path` | The vault root. | *required* |

### `validate_startup(repo_path)`

Validate git settings and report uncommitted startup work.

### `on_write_batch(items, tool_name, *, primary_paths=None, written_bytes=None)`

Commit every write from one tool call as a single commit.

Mirrors :meth:`__call__`'s guards and push scheduling; only the commit boundary differs; an ordinary single-file call keeps its file subject, while a folder move names its roots — see :func:`_record_batch`. The author identity is taken from the first item's principal: one tool call has one acting principal, so the items cannot legitimately disagree.

Parameters:

| Name            | Type                       | Description                                           | Default                                                                                    |
| --------------- | -------------------------- | ----------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| `items`         | `Sequence[WriteBatchItem]` | The tool call's writes, in the order they were fired. | *required*                                                                                 |
| `tool_name`     | `str`                      | The MCP tool that produced them.                      | *required*                                                                                 |
| `primary_paths` | \`frozenset[Path]          | None\`                                                | Paths written outside secondary maintenance, or None to retain the ordinary batch subject. |
| `written_bytes` | \`Sequence\[bytes          | None\]                                                | None\`                                                                                     |

Raises:

| Type         | Description                               |
| ------------ | ----------------------------------------- |
| `ValueError` | If written_bytes is not as long as items. |

### `__call__(path, content, operation, *, old_path=None, principal=None, written_bytes=None)`

WriteCallback interface: record the write, then schedule push.

Parameters:

| Name            | Type             | Description                                                                           | Default                                                                                                                                                                                                                                                 |
| --------------- | ---------------- | ------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`          | `Path`           | Absolute path of the file the operation landed on. For a rename this is the new path. | *required*                                                                                                                                                                                                                                              |
| `content`       | `str`            | File content at write time; unused here, since the engine records written_bytes.      | *required*                                                                                                                                                                                                                                              |
| `operation`     | `WriteOperation` | The kind of write that occurred.                                                      | *required*                                                                                                                                                                                                                                              |
| `old_path`      | \`Path           | None\`                                                                                | For a rename, the absolute path the file moved from, so staging can be scoped to it and path (#894).                                                                                                                                                    |
| `principal`     | \`Principal      | None\`                                                                                | The identity performing the write, resolved at the MCP tool edge and snapshotted through the dispatcher queue (#1160). Its display name / email become the commit's --author; None fields (or no principal) fall back to the static committer identity. |
| `written_bytes` | \`bytes          | None\`                                                                                | The bytes the write stored, which travel to the engine with the change; None when it carries none.                                                                                                                                                      |

### `resolve_force_repo()`

Return the working tree path used by `force_*` methods.

Returns:

| Type   | Description                  |
| ------ | ---------------------------- |
| `Path` | The configured working tree. |

Raises:

| Type           | Description                                                                                                                                                                 |
| -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `RuntimeError` | When no repo_path was configured at construction time. The force\_\* methods require an explicit working tree because they cannot infer one from a per-write callback path. |

### `current_revision(git_root)`

Return the revision the vault at *git_root* is at.

Parameters:

| Name       | Type   | Description               | Default    |
| ---------- | ------ | ------------------------- | ---------- |
| `git_root` | `Path` | The working tree to read. | *required* |

Returns:

| Type  | Description                                                |
| ----- | ---------------------------------------------------------- |
| `str` | The full revision identifier, or an empty string while the |
| `str` | history holds no revision yet (#2771).                     |

Raises:

| Type                 | Description                                                                                    |
| -------------------- | ---------------------------------------------------------------------------------------------- |
| `NoHistoryError`     | When the vault keeps no history: it is at no revision, and no command is run to find that out. |
| `CalledProcessError` | When the engine cannot read it, which is what this method's callers are written against.       |

### `force_pull(*, dry_run=False)`

Pull from `origin` synchronously and return a structured result.

The remote-tracking branch is resolved as `origin/<current-branch>` (see :meth:`_tracking_ref`) so this method works even when branch tracking (`@{upstream}`) was never configured on the local clone — falling back to `origin/HEAD` for a detached checkout.

Acquires :attr:`_lock` for the duration so the periodic pull loop and the per-write commit path cannot race against the fetch / merge pipeline. This blocks writes for the network round-trip; that is acceptable for the interactive `sync_now` tool and mirrors what :meth:`sync_once` already does.

Before the merge it self-quiesces via :meth:`_quiesce_writes`: new writes are paused and the deferred-commit queue is drained (best-effort, time-bounded) so a write that landed just before the pull is committed first and the merge runs on a clean tree (#571). Skipped under `dry_run` (which only fetches and never touches the working tree).

Divergent history is detected before the merge (`git merge-base --is-ancestor`, #1292) and is integrated away from the served files (:meth:`_integrate_diverged`): with no conflict the pull records one merge revision, moves the vault to it in one step and reports `"merged"`. Where the two conflict, the same merge revision holds the remote's version at each conflicted path and the local version beside it as a `.conflict-mcp-*` sibling (:func:`~markdown_vault_mcp.git.conflict.resolve_conflicts`), and the pull reports `"conflicts_kept"` with :attr:`PullResult.applied` `True`. A working tree that refuses an otherwise available fast-forward fails the pull with nothing moved, as `"blocked_by_unrecorded_changes"` (#2502), and so does a copy on a detached `HEAD` or inside an unfinished rebase or merge, as `"not_combined"`, which it is for a divergence too (#2744).

After a successful HEAD advance — fast-forward, merge or sibling resolution — :meth:`_lfs_pull` runs so any LFS pointers in the new commits are materialised before the caller sees the working tree.

A strategy built without remote sync — unmanaged / commit-only mode, where `enable_pull` is `False` — has no remote to pull from, so this returns `applied=False` with outcome `"pull_disabled"` **before running any git command** (#1128). Without that gate the pipeline ran `git fetch origin` on a remoteless checkout (answering a failed fetch, which reads as retryable) and raised `CalledProcessError` out of `current_revision` on a vault that is not a git repository at all. `enable_pull` gated only the periodic loop before; it now gates every pull.

A copy with no revision yet, cloned from a remote that was empty, pulls like any other (#2771): `"up_to_date"` while the remote holds none either, and `"advanced"` from an empty `revision_before` once it does.

A vault that keeps no history has no other copy to receive from (#2748): the pull returns `applied=False` with outcome `"no_history"` and empty revisions. It runs no command, takes no lock, records nothing with the sync-health tracker and logs nothing.

Parameters:

| Name      | Type   | Description                                                                                                                                                                                                                                                                                    | Default |
| --------- | ------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------- |
| `dry_run` | `bool` | When True, runs git fetch and computes the would-be pull without modifying HEAD. A projection that predicts work returns applied=False with revisions_received set to the count that would have been pulled; one that finds nothing to pull returns the same applied=True the real call would. | `False` |

Returns:

| Type         | Description                                         |
| ------------ | --------------------------------------------------- |
| `PullResult` | class:PullResult describing the operation. See the  |
| `PullResult` | outcome field for the full enumeration of outcomes. |

Raises:

| Type           | Description                                          |
| -------------- | ---------------------------------------------------- |
| `RuntimeError` | When the strategy was constructed without repo_path. |

### `force_push(*, dry_run=False)`

Push local commits to `origin`, recording what the remote said.

Holds the strategy-wide lock across both the push (:meth:`_push_locked`) and the recording of its outcome, so the interactive push feeds the same sync-health tracker as the deferred one (#1287) and cannot publish out of order against it (PR #1300). The two observe the same remote, so a caller warned about stranded writes stops being warned as soon as either of them lands.

A vault that keeps no history has no revision to publish (#2748): the push returns `applied=False` with outcome `"no_history"` and a hint that says so, without running a command, taking the lock or recording anything.

Parameters:

| Name      | Type   | Description              | Default |
| --------- | ------ | ------------------------ | ------- |
| `dry_run` | `bool` | See :meth:\_push_locked. | `False` |

Returns:

| Name  | Type         | Description                                    |
| ----- | ------------ | ---------------------------------------------- |
| `The` | `PushResult` | class:PushResult the push produced, unchanged. |

Raises:

| Type           | Description                                          |
| -------------- | ---------------------------------------------------- |
| `RuntimeError` | When the strategy was constructed without repo_path. |

### `sync_health()`

Report uncommitted startup work or known replication failure.

Read without taking the strategy-wide lock, so a write response never blocks behind an in-flight pull.

Returns:

| Name | Type         | Description |
| ---- | ------------ | ----------- |
| `A`  | \`SyncHealth | None\`      |
|      | \`SyncHealth | None\`      |
|      | \`SyncHealth | None\`      |
|      | \`SyncHealth | None\`      |
|      | \`SyncHealth | None\`      |
|      | \`SyncHealth | None\`      |

### `sync_once(repo_path, *, timer_driven=False)`

Fetch and update once, returning True if HEAD advanced.

Thin adapter over :meth:`_pull_pipeline` (#879) — the periodic pull loop and the interactive `sync_now` tool now share one fetch → classify → ff-only → merge → sibling implementation, so the loop gets the pipeline's conflict handling: both sides integrated away from the served files, and nothing moved when that fails.

The pipeline self-quiesces before the merge via :meth:`_quiesce_writes` (pause new writes + drain the deferred-commit queue, best-effort/time-bounded) so a write racing the periodic pull is committed first and the merge runs on a clean tree (#571). The pause is held for the whole fetch + merge — including the network round-trip — so MCP writes block for the pull's duration; acceptable for a periodic background pull (default every 600 s) and a fast fetch.

Parameters:

| Name           | Type   | Description                                                                                                                                                                                                       | Default    |
| -------------- | ------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------- |
| `repo_path`    | `Path` | The vault directory; its git root is resolved once.                                                                                                                                                               | *required* |
| `timer_driven` | `bool` | True from the pull loop, whose tick repeats while a divergence stands, so the line quoting a failed integration logs at DEBUG rather than WARNING (#1362). The startup sync leaves it False: one attempt, caused. | `False`    |

### `set_commit_observer(observer)`

Wire a callable told about every commit of the server's own writes.

Called with `(parent, new_head)` from inside :attr:`_lock`, after a write or batch commit moved HEAD, so no pull can land between the two reads. The owner uses it to know that the index already holds what the commit records (#1532). The observer must not call back into this strategy: the lock is held.

Parameters:

| Name       | Type                         | Description                                    | Default    |
| ---------- | ---------------------------- | ---------------------------------------------- | ---------- |
| `observer` | `Callable[[str, str], None]` | Receives the HEAD before and after the commit. | *required* |

### `set_write_quiescer(pause_writes, drain_writes)`

Wire the write-quiescing callables used before a pull (#571).

Called once by the owner (`Vault`) after the write-callback dispatcher exists, so both the interactive `force_pull` and the periodic `sync_once` can pause new writes and drain pending commits before the merge — independent of whether the periodic pull loop is started.

Parameters:

| Name           | Type                                         | Description                                                                                                                                                                                             | Default    |
| -------------- | -------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------- |
| `pause_writes` | `Callable[[], AbstractContextManager[None]]` | Context manager that blocks new file mutations while held (acquires the shared file-write lock).                                                                                                        | *required* |
| `drain_writes` | `Callable[[], bool]`                         | Blocks until all already-queued write callbacks have been committed; returns True when the queue drained (or there was nothing to drain), False if it did not finish or the dispatcher worker has died. | *required* |

### `start(*, repo_path, pull_interval_s, on_pull=None, on_tick=None)`

Inspect startup changes and start a periodic fetch + ff-only loop.

Uncommitted startup work is reported even when pulling or the loop is disabled. A closed strategy performs neither operation.

Parameters:

| Name              | Type                     | Description                                            | Default                                                                                                                                          |
| ----------------- | ------------------------ | ------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| `repo_path`       | `Path`                   | The vault directory; its git root is resolved once.    | *required*                                                                                                                                       |
| `pull_interval_s` | `int`                    | Seconds between ticks; non-positive disables the loop. | *required*                                                                                                                                       |
| `on_pull`         | \`Callable\[[], object\] | None\`                                                 | Called, with writes paused, after a tick whose pull advanced HEAD.                                                                               |
| `on_tick`         | \`Callable\[[], object\] | None\`                                                 | Called after every tick, whether or not HEAD moved and without pausing writes, so the owner can retry work a failed on_pull left undone (#1532). |

### `retry_pending_push()`

Push what a write left pending, after a pull has run.

The pull loop calls this at the end of every tick (#957) and a webhook delivery calls it after its pull (#2506): a pull that merged the remote's commits is what lets a push the remote rejected as behind go through. :meth:`PushScheduler.do_push` does nothing when no push is pending or the vault keeps no history, and this does nothing when pushing is off. The attempt is marked as a retry, so one that keeps failing logs at DEBUG and not once per pull (#1330); sync health records either outcome. It never raises for a push the remote refuses.

### `stop()`

Stop the pull loop thread if it is running.

### `flush()`

Block until any pending push completes.

Cancels the idle timer and pushes immediately if there are pending local commits. Thin delegation to :meth:`PushScheduler.flush`, which owns the timer/pending-flag mechanics (#893).

### `close()`

Cancel timer, flush pending push, mark strategy as closed.

Sequencing: mark closed first (new writes become no-ops), stop the periodic pull thread, then flush the push scheduler so the final push happens with no pull tick racing it.

### `get_file_history(repo_path, path, since, limit, until=None, *, is_dir=False)`

Return commits that touched *path* (or the whole vault).

Parameters:

| Name        | Type   | Description                                                                                                            | Default                                                                                                                                                                                                                                                                                    |
| ----------- | ------ | ---------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `repo_path` | `Path` | Path inside the git repository (used to locate the root).                                                              | *required*                                                                                                                                                                                                                                                                                 |
| `path`      | \`Path | None\`                                                                                                                 | Absolute path of the file (or directory, when is_dir) to filter on, or None for the entire vault.                                                                                                                                                                                          |
| `is_dir`    | `bool` | When True, scope history to path's subtree instead of treating it as a single file (see :func:query.get_file_history). | `False`                                                                                                                                                                                                                                                                                    |
| `since`     | \`str  | None\`                                                                                                                 | Passed as --since to git log (ISO 8601 or git date expression such as "1 week ago"). None disables the filter.                                                                                                                                                                             |
| `limit`     | `int`  | Maximum number of commits to return (capped at 100).                                                                   | *required*                                                                                                                                                                                                                                                                                 |
| `until`     | \`str  | None\`                                                                                                                 | Passed as --until to git log (same format as since). None disables the filter. When both since and until are given the window is bounded on both sides, inclusive at both endpoints (git's --since / --until semantics: a commit whose committer date equals either boundary is included). |

Returns:

| Type                 | Description                                                |
| -------------------- | ---------------------------------------------------------- |
| `list[HistoryEntry]` | List of :class:HistoryEntry ordered from newest to oldest. |

Raises:

| Type         | Description                                                                                                     |
| ------------ | --------------------------------------------------------------------------------------------------------------- |
| `ValueError` | If git log exits non-zero; git accepts any since / until text without complaint, so a bad date never causes it. |

### `get_file_diff(repo_path, path, ref, per_revision, since_timestamp=None, limit=None, *, summarize_binary=False)`

Return a unified diff of *path* from *ref* to HEAD.

Exactly one of *ref* or *since_timestamp* must be supplied. When *since_timestamp* is given, it is resolved via `git rev-list --before=<ts> -1 HEAD` to the most recent commit at or before that instant. Boundary is **inclusive**: a commit whose committer date equals *since_timestamp* IS the resolved ref.

Parameters:

| Name               | Type   | Description                                                                                                        | Default                                                                                                                                                                                                                     |
| ------------------ | ------ | ------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `repo_path`        | `Path` | Path inside the git repository.                                                                                    | *required*                                                                                                                                                                                                                  |
| `path`             | `Path` | Absolute path of the file to diff.                                                                                 | *required*                                                                                                                                                                                                                  |
| `ref`              | \`str  | None\`                                                                                                             | The git ref (SHA or expression) to diff from. Mutually exclusive with since_timestamp.                                                                                                                                      |
| `per_revision`     | `bool` | When False, return a single unified diff string. When True, return one :class:RevisionDiff per intervening commit. | *required*                                                                                                                                                                                                                  |
| `since_timestamp`  | \`str  | None\`                                                                                                             | ISO 8601 datetime string resolved to a commit SHA via git rev-list --before. Mutually exclusive with ref.                                                                                                                   |
| `limit`            | \`int  | None\`                                                                                                             | When per_revision is True, cap the number of commits walked to the limit most recent ones (clamped to [1, 100]). Ignored when per_revision is False. None means unbounded (still capped by the underlying ref..HEAD range). |
| `summarize_binary` | `bool` | When True and the file is binary, return a --stat summary instead of a patch (#342).                               | `False`                                                                                                                                                                                                                     |

Returns:

| Type  | Description          |
| ----- | -------------------- |
| \`str | list[RevisionDiff]\` |
| \`str | list[RevisionDiff]\` |

Raises:

| Type                  | Description                                              |
| --------------------- | -------------------------------------------------------- |
| `InvalidRequestError` | If ref names no commit in this repository.               |
| `ValueError`          | If a git subprocess exits non-zero for any other reason. |

### `get_file_at_ref(query_)`

Return a note's content as it stood at a revision (#1137).

Resolution is by note identity, walked out of git's own add and rename records; where those records do not reach the revision asked for, this raises rather than returning another note's content.

Parameters:

| Name     | Type            | Description                                       | Default    |
| -------- | --------------- | ------------------------------------------------- | ---------- |
| `query_` | `RevisionQuery` | The note, revision, and read cap being asked for. | *required* |

Returns:

| Type              | Description                                                 |
| ----------------- | ----------------------------------------------------------- |
| `RevisionContent` | The content and the path the note carried at that revision. |

Raises:

| Type                      | Description                                                                                                                                                               |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `InvalidRequestError`     | If the vault is not git-backed, the revision is not a commit or not an ancestor of HEAD, the note's identity cannot be traced to it, or the content is over the read cap. |
| `DocumentUnreadableError` | If the content there is not valid UTF-8, or is a Git LFS pointer.                                                                                                         |
| `ValueError`              | If git itself fails.                                                                                                                                                      |

### `absent_at_ref(repo_path, path, ref)`

Return the refusal :meth:`get_file_at_ref` gives a path git never recorded.

Git is asked about *ref* only, never about *path* (#2686).

Parameters:

| Name        | Type   | Description                          | Default    |
| ----------- | ------ | ------------------------------------ | ---------- |
| `repo_path` | `Path` | The vault root.                      | *required* |
| `path`      | `str`  | Vault-relative path, never resolved. | *required* |
| `ref`       | `str`  | The revision asked for.              | *required* |

Returns:

| Type                  | Description                                     |
| --------------------- | ----------------------------------------------- |
| `InvalidRequestError` | The "not present at revision" refusal for path. |

Raises:

| Type                  | Description                                                                        |
| --------------------- | ---------------------------------------------------------------------------------- |
| `InvalidRequestError` | If the vault is not git-backed, or ref is not a commit or not an ancestor of HEAD. |
| `ValueError`          | If git itself fails.                                                               |

### `require_diff_base(repo_path, ref)`

Refuse a diff base as :meth:`get_file_diff` does, naming no path (#2686).

Parameters:

| Name        | Type   | Description                     | Default    |
| ----------- | ------ | ------------------------------- | ---------- |
| `repo_path` | `Path` | Path inside the git repository. | *required* |
| `ref`       | `str`  | The caller's diff base.         | *required* |

Raises:

| Type                  | Description                                |
| --------------------- | ------------------------------------------ |
| `InvalidRequestError` | If ref names no commit in this repository. |
| `ValueError`          | If git fails for another reason.           |

### `committed_revision(repo_path, path)`

Return the commit whose stored content for *path* is what is on disk.

Parameters:

| Name        | Type   | Description                     | Default    |
| ----------- | ------ | ------------------------------- | ---------- |
| `repo_path` | `Path` | Path inside the git repository. | *required* |
| `path`      | `Path` | Absolute path of the note.      | *required* |

Returns:

| Type  | Description |
| ----- | ----------- |
| \`str | None\`      |
| \`str | None\`      |
| \`str | None\`      |

`GitWriteStrategy` declares every flag of the store protocol below as true. Its `accepts_written_bytes` is computed: a subclass that overrides `on_write_batch` or `__call__` does not inherit it. Accept the `written_bytes` keyword in both, then set `accepts_written_bytes = True`.

## Implementing a store

A store is an object that satisfies the `VersionedStore` protocol of `markdown_vault_mcp.git`. Its write half is `Versioner`, and that half declares everything the vault asks of a store when a write completes. Every member is required. `isinstance(store, VersionedStore)` is false for an object that lacks one, and a type checker rejects it where a `VersionedStore` is expected.

| Member                                                                                     | What the store declares                                                                                                           |
| ------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------- |
| `accepts_batch`                                                                            | `True`: one tool call's writes arrive together, in one `on_write_batch` call. `False`: every write arrives in its own `__call__`. |
| `accepts_old_path`                                                                         | Whether `__call__` is given `old_path=` for a rename                                                                              |
| `accepts_principal`                                                                        | Whether `__call__` is given `principal=`, the identity that made the write                                                        |
| `accepts_primary_paths`                                                                    | Whether `on_write_batch` is given `primary_paths=`                                                                                |
| `accepts_written_bytes`                                                                    | Whether both methods are given `written_bytes=`, the bytes each write stored                                                      |
| `__call__(path, content, operation, *, old_path=None, principal=None, written_bytes=None)` | Records one write                                                                                                                 |
| `on_write_batch(items, tool_name, *, primary_paths=None, written_bytes=None)`              | Records one tool call's writes as one change                                                                                      |

A flag is a `bool` the store exposes as a class attribute or as a read-only property. The vault reads the flags once, when it is built, and passes a keyword only where the matching flag is true. Both methods still declare every keyword.

A store that does not batch sets `accepts_batch = False` and still defines `on_write_batch`, which is then never called and can have an empty body. A store that batches still receives `__call__` for a write made outside a tool call.

The names are the same ones a plain `on_write` function can set as attributes. For a function they stay optional. See [`WriteCallback`](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/api/types/index.md).

## `Versioner`

Bases: `Protocol`

Records the vault's writes: one at a time, or one tool call at a time.

The whole of what the write-callback dispatcher asks of a store, declared here so a store written to this protocol gets exactly the dispatch it declares (#1308). When to group writes is the dispatcher's decision; a store says what it can take. Every member is required: a store takes a position on each `accepts_*` flag, and provides both entry points whatever it answers. The dispatcher reads the flags once, when it is built, and passes a keyword only where the matching flag is true.

The flags are declared as read-only properties so that a plain class attribute (`accepts_batch = True`) and a computed property both satisfy them.

A plain function passed as `on_write` is not a `Versioner` and needs none of this: for it the same names are optional attributes, described in :mod:`markdown_vault_mcp.types`.

### `accepts_old_path`

Whether a rename's per-write call is given `old_path=`.

A store that answers false is told of a rename by its new path only. Batch items carry the old path whatever this says.

### `accepts_principal`

Whether a per-write call is given `principal=`.

The dispatcher runs the store on its own thread, where no request identity is bound; a store that answers false is not told who wrote. Batch items carry the principal whatever this says.

### `accepts_batch`

Whether one tool call's writes are recorded together.

True: the dispatcher holds the writes a tool call fires and hands them to :meth:`on_write_batch` once, when the call ends or a pull needs them recorded first. False: nothing is held, and every write reaches :meth:`__call__` as it arrives.

### `accepts_primary_paths`

Whether :meth:`on_write_batch` is given `primary_paths=`.

### `accepts_written_bytes`

Whether both entry points are given the bytes each write stored.

True: the dispatcher keeps those bytes in memory, up to its limit, until the store returns. False: none are kept or passed.

### `__call__(path, content, operation, *, old_path=None, principal=None, written_bytes=None)`

Record one write.

Called for every write when :attr:`accepts_batch` is false, and for a write outside any tool call when it is true.

Parameters:

| Name            | Type             | Description                                                                  | Default                                                                                                         |
| --------------- | ---------------- | ---------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| `path`          | `Path`           | The file that changed.                                                       | *required*                                                                                                      |
| `content`       | `str`            | Its new text; ignored by a store that reads the file or takes written_bytes. | *required*                                                                                                      |
| `operation`     | `WriteOperation` | Which kind of write occurred.                                                | *required*                                                                                                      |
| `old_path`      | \`Path           | None\`                                                                       | The previous path, for a rename. Passed only when :attr:accepts_old_path is true.                               |
| `principal`     | \`Principal      | None\`                                                                       | Who performed the write, for attribution. Passed only when :attr:accepts_principal is true.                     |
| `written_bytes` | \`bytes          | None\`                                                                       | The bytes the write stored, or None when it carries none. Passed only when :attr:accepts_written_bytes is true. |

### `on_write_batch(items, tool_name, *, primary_paths=None, written_bytes=None)`

Record every write one tool call fired, as one change.

Never called on a store whose :attr:`accepts_batch` is false; such a store still defines it, and may leave the body empty.

Parameters:

| Name            | Type                       | Description                                            | Default                                                                                                |
| --------------- | -------------------------- | ------------------------------------------------------ | ------------------------------------------------------------------------------------------------------ |
| `items`         | `Sequence[WriteBatchItem]` | The writes, in the order they were fired; never empty. | *required*                                                                                             |
| `tool_name`     | `str`                      | The tool that produced them.                           | *required*                                                                                             |
| `primary_paths` | \`frozenset[Path]          | None\`                                                 | The paths written outside secondary maintenance. Passed only when :attr:accepts_primary_paths is true. |
| `written_bytes` | \`Sequence\[bytes          | None\]                                                 | None\`                                                                                                 |
