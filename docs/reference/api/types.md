---
description: "The data types the Vault API returns."
kind: reference
---

# Types

These are the types the operations of a [`Vault`](vault.md) take and return. Import them from `markdown_vault_core`, as every [supported name](supported-names.md).

```python { .fragment }
from markdown_vault_core import NoteContent, GroupedResult, SectionHit, NoteContext
```

## Document Types

<!-- vale off -->
::: markdown_vault_core.NoteContent

::: markdown_vault_core.NoteParts

::: markdown_vault_core.RevisionContent

::: markdown_vault_core.FileEtag

::: markdown_vault_core.NoteInfo

::: markdown_vault_core.DocumentMeta

::: markdown_vault_core.TocEntry

::: markdown_vault_core.SubtreeToc

::: markdown_vault_core.SubtreeNote

::: markdown_vault_core.ContentEntry

::: markdown_vault_core.ConventionEntry
<!-- vale on -->

## Search & Link Types

<!-- vale off -->
::: markdown_vault_core.SearchResult

::: markdown_vault_core.SectionHit

::: markdown_vault_core.GroupedResult

::: markdown_vault_core.BacklinkInfo

::: markdown_vault_core.OutlinkInfo

::: markdown_vault_core.BrokenLinkInfo

::: markdown_vault_core.NoteContext

::: markdown_vault_core.MostLinkedNote

::: markdown_vault_core.GraphView

::: markdown_vault_core.GraphNode

::: markdown_vault_core.GraphEdge
<!-- vale on -->

## Operation Results

<!-- vale off -->
::: markdown_vault_core.WriteResult

::: markdown_vault_core.EditResult

::: markdown_vault_core.DeleteResult

::: markdown_vault_core.RenameResult

::: markdown_vault_core.MoveFolderResult

::: markdown_vault_core.IndexStats

::: markdown_vault_core.ReindexResult

::: markdown_vault_core.SkippedFile

::: markdown_vault_core.VaultStats
<!-- vale on -->

## Attachment Types

<!-- vale off -->
::: markdown_vault_core.AttachmentContent

::: markdown_vault_core.AttachmentInfo

::: markdown_vault_core.is_note
<!-- vale on -->

## Git Types

Both types name a revision in `revision`, the value `reader.read_revision()` and `reader.get_diff(since_revision=...)` take as given. The 8.x names are listed under [Migrating from 8.x](git.md#history-and-comparison-names).

<!-- vale off -->
::: markdown_vault_core.HistoryEntry

::: markdown_vault_core.RevisionDiff
<!-- vale on -->

## Summary types

<!-- vale off -->
::: markdown_vault_core.SummaryResult

::: markdown_vault_core.SummarySource

::: markdown_vault_core.SummarySkip
<!-- vale on -->

## Citation types

<!-- vale off -->
::: markdown_vault_core.CitationReport

::: markdown_vault_core.Citation
<!-- vale on -->

## OKF types

<!-- vale off -->
::: markdown_vault_core.OkfAuditReport

::: markdown_vault_core.OkfFinding

::: markdown_vault_core.OkfRetrievalPolicy

::: markdown_vault_core.OkfConvertResult

::: markdown_vault_core.OkfIndexResult

::: markdown_vault_core.OkfLogResult

::: markdown_vault_core.OkfLogRepairPreview

::: markdown_vault_core.OkfLogRepairResult

::: markdown_vault_core.OkfReviewResult

::: markdown_vault_core.FolderNavigation

::: markdown_vault_core.NavigationEntry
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
| `accepts_principal` | A `principal` keyword: who made the write, when the write [named an author](vault.md#naming-who-makes-a-change). Its `display_name` and `email` are `None` where not given |
| `accepts_batch` | One `on_write_batch(items, tool_name)` call for the writes of one [group](vault.md#recording-several-writes-as-one-change), where `tool_name` is the group's label. All items of one call have the same author. The callback has to define that method |
| `accepts_primary_paths` | A `primary_paths` keyword on `on_write_batch` |
| `accepts_written_bytes` | A `written_bytes` keyword on both calls, described below |

A store is different. A `VersionedStore` object declares all five names and `on_write_batch`, because the protocol requires them. See [Implementing a store](git.md#implementing-a-store).

`content` is text, not the stored file: it is empty for an attachment, and a moved note's text is read back without its byte-order mark and carriage returns. A callback that needs the stored bytes sets `accepts_written_bytes = True` on itself. It then receives a `written_bytes` keyword on each call, and on `on_write_batch` a sequence with one entry per item. `None` means the write carries no bytes, so read the file if you need them. A delete and a move that did not change the file carry none. Neither does any write made while 64 MiB of bytes are already waiting for their callback. The `WrittenBytesAwareWriteCallback` and `WrittenBytesAwareBatchWriteCallback` protocols describe the two forms.

## Exact query types

<!-- vale off -->
::: markdown_vault_core.NoteQuery

::: markdown_vault_core.NoteQueryPage

::: markdown_vault_core.NoteQueryItem

::: markdown_vault_core.NoteSection

::: markdown_vault_core.NoteCount

::: markdown_vault_core.NoteGrouping

::: markdown_vault_core.NoteAggregate

::: markdown_vault_core.NoteBucket
<!-- vale on -->

## Path discovery types

<!-- vale off -->
::: markdown_vault_core.PathQuery

::: markdown_vault_core.PathSearchResult
<!-- vale on -->
