# Git

## `get_history`

**Note History.** Read-only. Idempotent.

List the revisions that changed a note, an attachment, a folder or the whole vault, newest first.

A vault that keeps no history returns no revisions.

**Parameters**

| Name    | Type             | Default | Description                                                                                                                                                                                                                                                                                                                 |
| ------- | ---------------- | ------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`  | `string \| null` | `null`  | A note or attachment path, such as `"notes/alpha.md"`, or a folder, such as `"guides"`; omit for the whole vault. Give a note's current name: history from before a rename is included.                                                                                                                                     |
| `since` | `string \| null` | `null`  | Earliest revision date, inclusive: an ISO date or date-time within 1970-2099, such as `"2026-04-01T00:00:00Z"`; `"now"`, `"today"` or `"yesterday"`; or whole numbers of seconds, minutes, hours, days, weeks, months or years followed by `"ago"`, such as `"1 week ago"` or `"2 days 3 hours ago"`. Omit for all history. |
| `until` | `string \| null` | `null`  | Latest revision date, inclusive, in the same forms as since; omit for no upper bound.                                                                                                                                                                                                                                       |
| `limit` | `integer`        | `20`    | Maximum revisions to return (default 20, at most 100).                                                                                                                                                                                                                                                                      |

**Returns**

Envelope dict with the following fields:

- revisions (list[dict]): One entry per revision, newest-first. Each entry contains:
  - revision (str): The revision's identifier. Pass it as given to `read(revision=...)` or `get_diff(since_revision=...)`.
  - timestamp (str): ISO 8601 timestamp of the revision.
  - author (str): Who recorded it, such as `"Name <email>"`.
  - message (str): First line of the revision's message.
  - `paths_changed` (list[str]): Files the revision changed. Populated for vault-wide queries (path=None) and folder queries (the subtree files the revision changed). Always empty for single-note queries, since the path is already determined by the query arguments; callers know which file the revision changed without needing it echoed back.
- total (int): Count of entries in `revisions` (always equals `len(revisions)`; does NOT indicate how many revisions exist beyond the `limit` cap).

**Outcomes and errors**

- ToolError: If the path or date filter is invalid, or the path uses an unsupported extension.

```
{"path": "notes/alpha.md", "since": "1 week ago", "limit": 5}
```

Pass a returned `revision` to `read` as `revision` to read the note as it stood then, or to `get_diff` as `since_revision` to see what changed since.

## `get_diff`

**Note Diff.** Read-only. Idempotent.

Return how a note or attachment changed from an earlier revision to now, as one unified diff or one per revision.

Pass exactly one of `since_revision` and `since_timestamp`; find revisions with `get_history`. A vault that keeps no history returns an empty diff.

**Parameters**

| Name              | Type              | Default  | Description                                                                                                                                                                                                                                                                                     |
| ----------------- | ----------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`            | `string`          | required | A note or attachment path, such as `"notes/alpha.md"`; a binary attachment returns a summary of size and renames instead of a patch.                                                                                                                                                            |
| `since_revision`  | `string \| null`  | `null`   | The revision to diff from: a `revision` value from `get_history`, passed as given.                                                                                                                                                                                                              |
| `since_timestamp` | `string \| null`  | `null`   | An ISO date or date-time within 1970-2099, such as `"2026-04-01T00:00:00Z"`; `"now"`, `"today"` or `"yesterday"`; or whole numbers of seconds, minutes, hours, days, weeks, months or years followed by `"ago"`, such as `"1 week ago"`. Diffs from the latest revision at or before that time. |
| `per_revision`    | `boolean`         | `false`  | True for one diff per revision since the starting point, newest first; default false for a single diff.                                                                                                                                                                                         |
| `limit`           | `integer \| null` | `null`   | With `per_revision`, how many of the most recent revisions to include, 1 to 100; omit for all.                                                                                                                                                                                                  |

**Returns**

Envelope dict whose shape depends on `per_revision`:

- When `per_revision`=False:
  - diff (str): Unified diff from the starting point to the note as it is now. Empty string when there are no changes. May include a truncation notice if the diff exceeds 50 KB.
- When `per_revision`=True:
  - revisions (list[dict]): One entry per revision, newest-first. Each contains:
    - revision (str): The revision's identifier.
    - timestamp (str): ISO 8601 timestamp of the revision.
    - message (str): First line of the revision's message.
    - diff (str): Unified diff for this revision.
  - total (int): Count of entries in `revisions` (always equals `len(revisions)`; does NOT indicate how many revisions exist beyond the `limit` cap).

**Outcomes and errors**

- ToolError: If the call does not give exactly one starting point or names a path with an unsupported extension, and when its revision or date is invalid or matches no revision.

```
{"path": "notes/alpha.md", "since_revision": "9f2c1ab04e6d7c1b8a35f0d2e4c6a8b0d1e2f3a4", "per_revision": true, "limit": 3}
```

## `sync_now`

**Sync with Remote.** Changes state, not destructive. Tags: `git-managed`, `write`.

Pull from and push to the vault's remote now; returns what each leg did.

Call it when the user asks to sync, or after a result reports the vault is not reaching its remote: a write is saved without it. With direction "both" the pull runs first, and a failed pull skips the push.

**Parameters**

| Name        | Type                   | Default  | Description                                                                                                              |
| ----------- | ---------------------- | -------- | ------------------------------------------------------------------------------------------------------------------------ |
| `direction` | `pull \| push \| both` | `"both"` | `pull`, `push` or `both` (default).                                                                                      |
| `dry_run`   | `boolean`              | `false`  | Report what a pull would do without changing anything; the push leg reports applied false without contacting the remote. |

**Returns**

Dict with the following fields:

- direction (str): The requested direction, echoed back.
- revision (str): The vault's revision after the call; an empty string means the vault has nothing recorded yet.
- pull (dict | None): Payload from the pull leg, or `None` when direction is `"push"`. Contains:
- applied (bool): true when the pull ran or there was nothing to bring in.
- outcome (str): what the pull did. `"up_to_date"` (nothing to bring in), `"advanced"` (the remote's revisions were brought in; this copy had none of its own), `"merged"` (both sides had new revisions and were combined without conflict), `"conflicts_kept"` (both sides changed the same files: the remote's version stands and `conflict_files` lists the local versions kept beside them), `"blocked_by_unrecorded_changes"` (this copy had no revisions of its own, and a file with changes that are not recorded yet is where the remote's revisions would go; nothing moved), `"not_combined"` (the two sides could not be combined and nothing moved), `"unrelated_history"` (the remote's history shares nothing with this vault's; nothing moved), `"remote_unreachable"`, `"no_remote"`, `"no_history"` or `"pull_disabled"` (nothing was received), or, on a dry run only, `"would_advance"` or `"would_merge"`.
- `revisions_received` (int): revisions brought in.
- `revision_before` (str), `revision_after` (str): the vault's revision before and after the pull.
- `conflict_files` (list[str], optional): the `.conflict-mcp-*` files holding the local version of each file both sides changed.
- `would_change` (bool, dry run only): true when a real pull would move the vault to another revision.
- `reindex_failed` (bool, optional) and `reindex_hint` (str, optional): present when the search index could not be refreshed after the pull, so search serves stale results until the next reindex.
- push (dict | None): Payload from the push leg, or `None` when direction is `"pull"` or when the pull leg failed with direction `"both"`. Contains:
- applied (bool): true when the remote took the revisions or there was nothing to publish.
- outcome (str): what the push did. `"published"`, `"nothing_to_publish"` (the remote already had every revision), `"remote_has_newer"` (the remote holds revisions this vault has not received; nothing was published), `"failed"` (the remote did not accept the push), `"no_remote"` or `"no_history"` (there was nothing to publish to, or from), or, on a dry run, `"not_previewable"`.
- `revisions_published` (int): revisions the remote took.
- `remote_revision_before` (str), `remote_revision_after` (str): the remote's revision before and after the push.
- hint (str, optional): what to do next, present when the push was not applied.
- `dry_run` (bool): Only present when `dry_run` was true.

**Outcomes and errors**

- InvalidRequestError: If the vault is not synced with a remote, so `sync_now` has nothing to do.

A pull that met a real conflict and resolved it by keeping both versions:

```
{"direction": "pull", "revision": "4f1c2a9e0b7d3c5f8a6e2d1b9c0a7f3e5d4b2c1a",
 "pull": {"applied": true, "outcome": "conflicts_kept", "revisions_received": 1,
          "revision_before": "9d8c7b6a5f4e3d2c1b0a9f8e7d6c5b4a3f2e1d0c",
          "revision_after": "4f1c2a9e0b7d3c5f8a6e2d1b9c0a7f3e5d4b2c1a",
          "conflict_files": ["Notes/2026-05-09.conflict-mcp-20260511-114203.md"]},
 "push": null}
```

The remote's version keeps the note's path. Read the sibling file, merge what it adds, then delete it. [Git integration](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/git-integration/index.md) covers the sync modes.
