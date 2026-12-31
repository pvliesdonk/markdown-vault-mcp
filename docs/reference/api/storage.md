---
description: "How stores are opened, owned and closed: the backend registry, the open outcomes and the lifecycle every store shares."
kind: reference
---

# Storage

Nothing on this page is among the [supported names](supported-names.md). Implementing or opening a store of your own is not supported yet ([#2011](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2011)), and these protocols can change in any release. To choose between the built-in stores, set `embedding_store` on `VaultSettings`.

Every store the vault uses is opened by a named backend and closed by whoever opened it. The protocols are importable from `markdown_vault_core.interfaces`, the value types from `markdown_vault_core.types`, the backends from their modules under `markdown_vault_core.stores`.

```python { .fragment }
from markdown_vault_core.interfaces import StoreBackend, StoreLifecycle, SourceProbe
from markdown_vault_core.stores.registry import get_backend
from markdown_vault_core.stores.sqlite_keyword import SqliteKeywordBackend
```

## Opening a store

A backend carries its own configuration; `open()` takes only the location and whether this process owns the files. An open that fails raises one of five `StoreOpenError` subclasses (see [Exceptions](exceptions.md#store-open-outcomes)); none of them means the store is empty.

<!-- vale off -->
::: markdown_vault_core.interfaces.StoreBackend

::: markdown_vault_core.stores.registry.get_backend

::: markdown_vault_core.stores.registry.register_backend

::: markdown_vault_core.stores.registry.backend_names

::: markdown_vault_core.stores.sqlite_keyword.SqliteKeywordBackend
<!-- vale on -->

## Vector stores

A vector store takes query vectors, not text: the caller embeds. Publication is conditional on the token the caller saw; `ANY_TOKEN` skips the comparison.

<!-- vale off -->
::: markdown_vault_core.interfaces.VectorReader

::: markdown_vault_core.interfaces.VectorPublisher

::: markdown_vault_core.interfaces.EmbeddingStore

::: markdown_vault_core.interfaces.VectorBackend

::: markdown_vault_core.types.EmbeddingIdentity

::: markdown_vault_core.types.VectorRow

::: markdown_vault_core.types.DocumentRows

::: markdown_vault_core.stores.numpy_sidecar.NumpySidecarBackend

::: markdown_vault_core.stores.numpy_sidecar.NumpySidecarStore
<!-- vale on -->

## Lifecycle

<!-- vale off -->
::: markdown_vault_core.interfaces.StoreLifecycle
<!-- vale on -->

## Sources and revisions

<!-- vale off -->
::: markdown_vault_core.interfaces.SourceProbe

::: markdown_vault_core.types.SourceState
<!-- vale on -->

## Served content

A content store also says which content it serves: every note and
attachment, and whether its walk read every folder.

<!-- vale off -->
::: markdown_vault_core.interfaces.ContentEnumerator

::: markdown_vault_core.types.ContentListing

::: markdown_vault_core.ContentEntry
<!-- vale on -->

## Exact keyword queries

An open `FTSIndex` can query the entire matching note population without
semantic retrieval or a top-k approximation. Its page size bounds output;
counts and aggregates always describe the full filtered population.

```python { .fragment }
from markdown_vault_core import NoteGrouping, NoteQuery

request = NoteQuery(query="release", scope="body", folder="projects", limit=20)
page = index.query_documents(request)
count = index.count_documents_matching(request)
by_tag = index.aggregate_documents(request, NoteGrouping(by="tag", field="tags"))
```

Only configured indexed frontmatter fields support exact filters and tag
grouping; invalid fields raise `InvalidRequestError`, also a `ValueError`. Computed OKF filters require existing ranked search. Modification
bounds are RFC3339 instants with a timezone, inclusive `modified_after` and
exclusive `modified_before`. Metadata scope omits body sections. A lexical
query containing NUL is invalid; other malformed FTS expressions fall back to
literal terms within the same scope. See [query types](types.md#exact-query-types)
for defaults and bounds. This library surface reads indexed data only. The three methods below form the
optional `RunsExactQueries` protocol, and `FTSIndex` has all three. A custom
keyword backend without them keeps working for search; the exact-query reader
methods raise `InvalidRequestError` on it.
The MCP tools and reader methods share these predicates; internal `order` and
`pattern_mode` switches are available only to typed library callers.

<!-- vale off -->
::: markdown_vault_core.fts_index.FTSIndex.query_documents

::: markdown_vault_core.fts_index.FTSIndex.count_documents_matching

::: markdown_vault_core.fts_index.FTSIndex.aggregate_documents
<!-- vale on -->

## Build-state listing

A build's final sweep needs each live note's path, title, hash and
modification time, not its frontmatter. A keyword index that has the
optional `ListsNoteStates` protocol returns exactly those four fields, and
`FTSIndex` does. A custom keyword backend without it keeps working: the build
reads the same fields through `list_notes()`, at the cost of loading every
note's frontmatter.

<!-- vale off -->
::: markdown_vault_core.interfaces.ListsNoteStates
<!-- vale on -->

## Chunk traversal

`IteratesChunks` optionally yields the same grouped rows in the same order as
`list_chunks()`. Full embedding builds use it to release completed document
windows. The built-in FTS reader reads atomic whole-document pages in path order. Concurrent changes between pages may be observed or missed; convergence reconciles later edits. Custom indexes without it retain the eager `list_chunks()` fallback.
A custom index's non-scalar metadata stays resident through publication so its
objects retain their types and values; this applies to both reader paths.

<!-- vale off -->
::: markdown_vault_core.interfaces.IteratesChunks
<!-- vale on -->

## Values the protocols exchange

What a keyword index is given and returns, and what a build passes on.

<!-- vale off -->
::: markdown_vault_core.types.ParsedNote

::: markdown_vault_core.types.Chunk

::: markdown_vault_core.types.LinkInfo

::: markdown_vault_core.types.FTSResult

::: markdown_vault_core.types.ChangeSet
<!-- vale on -->
