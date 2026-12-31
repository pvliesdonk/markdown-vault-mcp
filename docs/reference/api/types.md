---
description: "The data types the Vault API returns."
kind: reference
---

# Types

The existing `Vault` result types are importable from `markdown_vault_core.types`. Exact keyword query requests and results live in `markdown_vault_core.query_types`.

```python { .fragment }
from markdown_vault_core.types import NoteContent, GroupedResult, SectionHit, NoteContext
```

## Document Types

<!-- vale off -->
::: markdown_vault_core.types.NoteContent

::: markdown_vault_core.types.RevisionContent

::: markdown_vault_core.types.FileEtag

::: markdown_vault_core.types.NoteInfo

::: markdown_vault_core.types.ParsedNote

::: markdown_vault_core.types.Chunk
<!-- vale on -->

## Search & Link Types

<!-- vale off -->
::: markdown_vault_core.types.SearchResult

::: markdown_vault_core.types.SectionHit

::: markdown_vault_core.types.GroupedResult

::: markdown_vault_core.types.FTSResult

::: markdown_vault_core.types.BacklinkInfo

::: markdown_vault_core.types.OutlinkInfo

::: markdown_vault_core.types.BrokenLinkInfo

::: markdown_vault_core.types.LinkInfo

::: markdown_vault_core.types.NoteContext

::: markdown_vault_core.types.MostLinkedNote
<!-- vale on -->

## Operation Results

<!-- vale off -->
::: markdown_vault_core.types.WriteResult

::: markdown_vault_core.types.EditResult

::: markdown_vault_core.types.DeleteResult

::: markdown_vault_core.types.RenameResult

::: markdown_vault_core.types.IndexStats

::: markdown_vault_core.types.ReindexResult

::: markdown_vault_core.types.VaultStats

::: markdown_vault_core.types.ChangeSet
<!-- vale on -->

## Attachment Types

<!-- vale off -->
::: markdown_vault_core.types.AttachmentContent

::: markdown_vault_core.types.AttachmentInfo
<!-- vale on -->

## Git Types

Both types name a revision in `revision`, the value `reader.read_revision()` and `reader.get_diff(since_revision=...)` take as given. The 8.x names are listed under [Migrating from 8.x](git.md#history-and-comparison-names).

<!-- vale off -->
::: markdown_vault_core.types.HistoryEntry

::: markdown_vault_core.types.RevisionDiff
<!-- vale on -->

## Callbacks

**`WriteOperation`**

Type alias for the kind of write operation reported to callbacks. `WriteCallback` and the `op` argument below both reference it.

```python { .fragment }
WriteOperation = Literal["write", "edit", "delete", "rename"]
```

**`WriteCallback`**

Type alias for the `on_write` callback passed to `Vault`. Called after each successful write operation.

```python { .fragment }
WriteCallback = Callable[[Path, str, WriteOperation], None]
```

Arguments received by the callback:

| Argument | Type | Description |
|----------|------|-------------|
| `path` | `Path` | Absolute path of the modified file |
| `content` | `str` | New file content (empty string for binary attachments and deletes) |
| `op` | `WriteOperation` | Which write operation fired (see `WriteOperation` above) |

A callback is any callable with those three parameters, and it opts into more by setting attributes on itself. Each attribute is optional, and a callback that sets none is called as the table shows, once per write.

| Attribute set to `True` | What the callback then receives |
|-------------------------|---------------------------------|
| `accepts_old_path` | An `old_path` keyword on a rename: the path the file moved from |
| `accepts_principal` | A `principal` keyword: the identity that made the write |
| `accepts_batch` | One `on_write_batch(items, tool_name)` call for the writes of one tool call. The callback has to define that method |
| `accepts_primary_paths` | A `primary_paths` keyword on `on_write_batch` |
| `accepts_written_bytes` | A `written_bytes` keyword on both calls, described below |

A store is different. A `VersionedStore` object declares all five names and `on_write_batch`, because the protocol requires them. See [Implementing a store](git.md#implementing-a-store).

`content` is text, not the stored file: it is empty for an attachment, and a moved note's text is read back without its byte-order mark and carriage returns. A callback that needs the stored bytes sets `accepts_written_bytes = True` on itself. It then receives a `written_bytes` keyword on each call, and on `on_write_batch` a sequence with one entry per item. `None` means the write carries no bytes, so read the file if you need them. A delete and a move that did not change the file carry none. Neither does any write made while 64 MiB of bytes are already waiting for their callback. The `WrittenBytesAwareWriteCallback` and `WrittenBytesAwareBatchWriteCallback` protocols describe the two forms.

## Exact query types

<!-- vale off -->
::: markdown_vault_core.query_types.NoteQuery

::: markdown_vault_core.query_types.NoteQueryPage

::: markdown_vault_core.query_types.NoteQueryItem

::: markdown_vault_core.query_types.NoteSection

::: markdown_vault_core.query_types.NoteCount

::: markdown_vault_core.query_types.NoteGrouping

::: markdown_vault_core.query_types.NoteAggregate

::: markdown_vault_core.query_types.NoteBucket
<!-- vale on -->

## Path discovery types

<!-- vale off -->
::: markdown_vault_core.query_types.PathQuery

::: markdown_vault_core.query_types.PathSearchResult
<!-- vale on -->
