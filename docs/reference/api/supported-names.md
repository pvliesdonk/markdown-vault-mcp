---
description: "The library names a Python program can rely on, and what the compatibility promise covers."
kind: reference
---

# Supported names

A program that uses the library imports what it needs from `markdown_vault_core` itself:

```python { .fragment }
from markdown_vault_core import DocumentNotFoundError, Vault, VaultSettings
```

The names on this page are the library's supported surface. Removing or renaming one, or changing its behaviour incompatibly, happens only in a major release, and the release notes say so. That covers the methods, parameters, fields and allowed values the reference pages show. Defaults are covered too. New names and new optional parameters can arrive in any release.

## Classes, functions and exceptions

| Area | Names | Described in |
|---|---|---|
| The vault | `Vault`, `VaultSettings`, `ReaderFacet`, `WriterFacet`, `GraphFacet`, `IndexFacet`, `SummarizeFacet`, `change_author`, `okf_producer` | [Vault](vault.md), [Facets](facets.md) |
| Version control | `GitWriteSettings`, `GitWriteStrategy`, `PullResult`, `PushResult`, `SyncHealth` | [Git integration](git.md) |
| Embeddings and summaries | `EmbeddingProviderSettings`, `get_embedding_provider`, `OpenAIProvider`, `VoyageProvider`, `OllamaProvider`, `FastEmbedProvider`, `import_embeddings`, `EmbeddingSource`, `EmbeddingImportReport`, `SummarizerSettings`, `get_summarizer`, `EmbeddingProvider`, `Summarizer` | [Embedding providers](providers.md), [Vault](vault.md#moving-embeddings-to-another-store), [Facets](facets.md#summarizefacet) |
| Notes and attachments | `NoteContent`, `NoteParts`, `split_note`, `NoteInfo`, `DocumentMeta`, `RevisionContent`, `FileEtag`, `TocEntry`, `SubtreeToc`, `SubtreeNote`, `AttachmentContent`, `AttachmentInfo`, `ContentEntry`, `ConventionEntry`, `is_note` | [Types](types.md) |
| Search and links | `SearchResult`, `SectionHit`, `GroupedResult`, `NoteContext`, `BacklinkInfo`, `OutlinkInfo`, `BrokenLinkInfo`, `MostLinkedNote`, `GraphView`, `GraphNode`, `GraphEdge` | [Types](types.md) |
| Exact queries and paths | `NoteQuery`, `NoteQueryPage`, `NoteQueryItem`, `NoteSection`, `NoteCount`, `NoteGrouping`, `NoteAggregate`, `NoteBucket`, `PathQuery`, `PathSearchResult` | [Types](types.md) |
| Results of a change | `WriteResult`, `EditResult`, `DeleteResult`, `RenameResult`, `MoveFolderResult` | [Types](types.md) |
| Replacing text | `ReplaceRequest`, `ReplacePreview`, `PlannedNote`, `NoteRefusal`, `ReplaceResult`, `NoteOutcome`, `StalePlanError` | [Facets](facets.md#replacing-text-across-notes) |
| Index and state | `IndexStats`, `ReindexResult`, `SkippedFile`, `VaultStats`, `HistoryEntry`, `RevisionDiff` | [Types](types.md) |
| Summaries, citations and OKF | `SummaryResult`, `SummarySource`, `SummarySkip`, `CitationReport`, `Citation`, `OkfAuditReport`, `OkfBundleResult`, `OkfFinding`, `OkfRetrievalPolicy`, `OkfConvertResult`, `OkfIndexResult`, `OkfLogResult`, `OkfLogRepairPreview`, `OkfLogRepairResult`, `OkfReviewResult`, `OkfState`, `FolderNavigation`, `NavigationEntry`, `okf_annotation`, `build_okf_bundle` | [Types](types.md), [Vault](vault.md#reading-okf-records) |
| Exceptions | `ConcurrentModificationError`, `ConfigurationError`, `DocumentExistsError`, `DocumentNotFoundError`, `DocumentUnreadableError`, `EditConflictError`, `EmbeddingImportRefused`, `EmbeddingsNotConfiguredError`, `EmbeddingsNotPublishedError`, `EmbeddingsRebuildFailedError`, `ExactQueriesNotSupportedError`, `FolderMoveInterruptedError`, `IndexUnavailableError`, `InvalidRequestError`, `MarkdownMCPError`, `NoHistoryError`, `NoteTooLargeError`, `OkfLogRepairInterruptedError`, `ReadOnlyError`, `StoreBusyError`, `StoreCorruptError`, `StoreIncompatibleError`, `StoreNotConfiguredError`, `StoreOpenError`, `StoreUnavailableError`, `StoreUnsupportedSchemaError`, `SubmodulePathError`, `SummarizeTimeoutError`, `VaultUnavailableError` | [Exceptions](exceptions.md) |

## Type aliases

For annotations in your own code. Most name a fixed set of words.

| Name | Where it is used |
|---|---|
| `ContentKind` | `ContentEntry.kind` |
| `DefaultSearchMode` | the values of `VaultSettings.default_search_mode` |
| `EmbedInput` | `VaultSettings.embed_input` |
| `EmbeddingImportRefusal` | `EmbeddingImportRefused.reason` |
| `EmbeddingSourceKind` | `EmbeddingSource.kind` |
| `IndexUnavailableReason` | the reason of an `IndexUnavailableError` |
| `NoteStatus` | `NoteOutcome.status` |
| `PathCoverage` | `PathSearchResult` |
| `PathReason` | `PathSearchResult` |
| `PatternMode` | `NoteQuery.pattern_mode` |
| `PullOutcome` | `PullResult.outcome` |
| `PushOutcome` | `PushResult.outcome` |
| `QueryOrder` | `NoteQuery.order` |
| `QueryScope` | `NoteQuery.scope` |
| `ReconcileOutcome` | `Vault.reconcile_index_with_revision()` |
| `RevisionToken` | `ContentEntry` |
| `SearchColumn` | the keys of `VaultSettings.fts_weights` |
| `SummarySkipReason` | `SummarySkip.reason` |
| `VersionControl` | `GitWriteSettings.version_control` |
| `WriteCallback` | the `on_write` of a `Vault` |
| `WriteOperation` | the operation a `WriteCallback` is told |

## What is not supported

- **Any other import path.** A name in a module such as `markdown_vault_core.types` can move or go in any release, even when it is importable. The same goes for every name that starts with an underscore.
- **Your own backends.** The protocols for a store, an embedding provider, a summarizer or a chunking strategy are described under [Storage](storage.md), [Embedding providers](providers.md) and [Git integration](git.md#implementing-a-store), but writing one outside this repository is not supported yet ([#2011](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2011)).
- **A few members of supported classes.** `GitWriteSettings.engines` and `GitWriteSettings.clock` give access to parts of the library that are not on this list. Of `GitWriteStrategy`, the constructor, `flush` and `close` are supported. `EmbeddingProvider` and `Summarizer` are supported as names only: annotate with them and pass the objects on.
- **Constructing a facet.** Get one from a `Vault`.
- **The server's package.** `markdown_vault_mcp` is an application. Its Python modules carry no promise; its settings, command line and tools have their own rules.
