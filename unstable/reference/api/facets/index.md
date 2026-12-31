# Facets

The read / write / graph / index operations live on four cohesive facets, reached through the `reader` / `writer` / `graph` / `index` accessors on the [`Vault`](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/api/vault/index.md) composition root.

Every path a facet method takes is vault-relative. A path with a `..` segment raises `InvalidRequestError`, even one that stays inside the vault; pass the plain path instead. A `.` segment or a repeated slash is dropped, so `./Journal//note.md` names `Journal/note.md`, and results carry that spelling.

A path the vault does not serve is closed to the facets: by default every dot path, one with a segment starting with `.` (`.obsidian/workspace.md`, `.conventions.md`), always `.git`, and a symbolic link into one of them. `VaultSettings(no_access_patterns=[...])` replaces the default list; `.git` is added whatever it holds. A read method answers for a closed path as for a missing path of the same spelling: the same refusal where the method refuses that spelling, such as a non-note path for `get_backlinks`, and otherwise the same not-found answer: `None` from `read` and `get_metadata`, an empty history or diff, the "not present at revision" refusal from `read_revision`, and `DocumentNotFoundError` elsewhere. `read_revision` and `get_diff` still refuse a revision that names no commit, as they do for any path. `get_neighborhood` returns the lone centre node a path the index does not hold gets, and `summarize` skips a closed note as `not_found` and expands a closed folder to no notes. A write method raises `InvalidRequestError`. A migration script that needs a closed path opens the file itself.

```
from pathlib import Path
from markdown_vault_mcp.vault import Vault, VaultSettings

# The library is read-only by default; writes need read_only=False.
vault = Vault(source_dir=Path("/path/to/vault"), settings=VaultSettings(read_only=False))
vault.index.build_index()

# Reader facet — search / read / list / metadata
results = vault.reader.search("query text", limit=10)
note = vault.reader.read("Journal/note.md")

# Writer facet — write / edit / delete / rename / attachments
vault.writer.write("Journal/new.md", "# New note")

# Graph facet — backlinks / outlinks / orphans / paths
backlinks = vault.graph.get_backlinks("Journal/note.md")

# Index facet — build / reindex / embeddings / readiness
vault.index.reindex()
```

## ReaderFacet

Search, exact queries, read, listing, table-of-contents, similarity, context, history/diff, revision reads, and attachment reads. Use `read_attachment_bytes` for raw bytes; `read_attachment` returns base64 content and metadata. Exact query methods check library index readiness and raise `IndexUnavailableError` if unavailable; an unavailable index is never an exact zero. They accept the [query types](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/api/types/#exact-query-types) and return the same projections as the [keyword backend](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/api/storage/#exact-keyword-queries).

```
from markdown_vault_mcp.query_types import NoteGrouping, NoteQuery

request = NoteQuery(query="release", scope="body", limit=20)
page = vault.reader.query_documents(request)
count = vault.reader.count_documents_matching(request)
grouped = vault.reader.aggregate_documents(request, NoteGrouping(by="folder"))
```

Path discovery uses the same indexed metadata and readiness gate. It reports approximate coverage separately from output truncation:

```
from markdown_vault_mcp.query_types import PathQuery

paths = vault.reader.search_paths(PathQuery(query="releaze", fuzzy=True))
# Inspect paths.coverage and paths.reasons before treating an empty list as absence.
```

Exact paths rank first. Literal prefix matches rank ahead of matches within a path; both tiers use `str.casefold()` before comparing. Typo matches follow those tiers. Approximation is ASCII-only, bounded to 10,000 candidates and 200 ms; output defaults to 100 items (maximum 1000). Unicode retains direct matching with `str.casefold()`.

Invalid indexed fields raise `InvalidRequestError`. Existing ranked search continues to support computed OKF filters.

## `ReaderFacet(*, search_mgr, doc_mgr, git_query_mgr, require_built, citation_mgr=None, okf_audit=None, okf_write_state=None, path_policy=None, settle_history=None)`

Read-only queries over the shared managers.

Every path argument is admitted through the vault's `PathPolicy` first (#2605): one with a `..` segment raises :exc:`InvalidRequestError`, and the canonical spelling the policy returns is the path used from then on. A path the server does not serve (#2602), by default a dot path, gets the answer the route gives a missing path of the same spelling (#2684): the route's own refusals of that spelling, then its own not-found answer, such as `None` from :meth:`read` and :meth:`get_metadata`, an empty history, diff or folder outline, or :exc:`DocumentNotFoundError`.

Hold the managers the read methods delegate to.

Parameters:

| Name              | Type                                | Description                                                    | Default                                                                                                                                                                                       |
| ----------------- | ----------------------------------- | -------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `search_mgr`      | `SearchManager`                     | Search / list / similarity / context / recent / stats queries. | *required*                                                                                                                                                                                    |
| `doc_mgr`         | `DocumentManager`                   | Document and attachment reads, table-of-contents.              | *required*                                                                                                                                                                                    |
| `git_query_mgr`   | `GitQueryManager`                   | Git history / diff / revision reads.                           | *required*                                                                                                                                                                                    |
| `require_built`   | `Callable[[], None]`                | Index-readiness gate for the bucket-3 methods.                 | *required*                                                                                                                                                                                    |
| `citation_mgr`    | \`CitationManager                   | None\`                                                         | Reverse citation lookup manager, when wired.                                                                                                                                                  |
| `okf_audit`       | \`Callable\[[], OkfAuditReport\]    | None\`                                                         | Bound OKF conformance audit (#962), or None when the composition root does not provide one.                                                                                                   |
| `okf_write_state` | \`Callable\[[], tuple[bool, bool]\] | None\`                                                         | Configured and effective write-layer projection.                                                                                                                                              |
| `path_policy`     | \`PathPolicy                        | None\`                                                         | Admits every client path argument and returns its canonical spelling (#2605); None builds a default policy.                                                                                   |
| `settle_history`  | \`Callable\[[], object\]            | None\`                                                         | Blocks, bounded, until the revisions recorded for writes that already returned have landed, so a history read sees the caller's own writes (#2824); None when nothing records asynchronously. |

### `okf_validate()`

Run the OKF bundle-conformance audit (design §4; #962).

Disk-based and index-independent: usable before the index is built and before the vault declares itself a bundle (the audit is the "should I declare?" tool of the migration ratchet).

Returns:

| Type             | Description       |
| ---------------- | ----------------- |
| `OkfAuditReport` | The audit report. |

Raises:

| Type           | Description                                                                              |
| -------------- | ---------------------------------------------------------------------------------------- |
| `RuntimeError` | If no audit callable was wired (direct facet construction without the composition root). |

### `search_paths(request)`

Discover indexed paths with bounded optional typo matching.

Parameters:

| Name      | Type        | Description                                          | Default    |
| --------- | ----------- | ---------------------------------------------------- | ---------- |
| `request` | `PathQuery` | Literal query, population predicates and output cap. | *required* |

Returns:

| Type               | Description                                                         |
| ------------------ | ------------------------------------------------------------------- |
| `PathSearchResult` | Metadata matches with separate approximate coverage and truncation. |

### `query_documents(spec)`

Return a bounded exact query page after index readiness.

Parameters:

| Name   | Type        | Description                               | Default    |
| ------ | ----------- | ----------------------------------------- | ---------- |
| `spec` | `NoteQuery` | Indexed predicates and page presentation. | *required* |

Returns:

| Type            | Description                                        |
| --------------- | -------------------------------------------------- |
| `NoteQueryPage` | Page items and the exhaustive matching-note total. |

### `count_documents_matching(spec)`

Count all matching notes after index readiness.

Parameters:

| Name   | Type        | Description         | Default    |
| ------ | ----------- | ------------------- | ---------- |
| `spec` | `NoteQuery` | Indexed predicates. | *required* |

Returns:

| Type        | Description                |
| ----------- | -------------------------- |
| `NoteCount` | Exact matching-note total. |

### `aggregate_documents(spec, grouping)`

Group all matching notes after index readiness.

Parameters:

| Name       | Type           | Description                                           | Default    |
| ---------- | -------------- | ----------------------------------------------------- | ---------- |
| `spec`     | `NoteQuery`    | Indexed predicates.                                   | *required* |
| `grouping` | `NoteGrouping` | Grouping axis, field and bounded bucket presentation. | *required* |

Returns:

| Type            | Description                                       |
| --------------- | ------------------------------------------------- |
| `NoteAggregate` | Exact population total and bounded bucket counts. |

### `search(query, *, limit=10, mode=None, filters=None, folder=None, chunks_per_file=None, snippet_words=None)`

Search the vault.

Parameters:

| Name              | Type                                       | Description                                     | Default                                                                                                    |
| ----------------- | ------------------------------------------ | ----------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `query`           | `str`                                      | Search string.                                  | *required*                                                                                                 |
| `limit`           | `int`                                      | Maximum number of files (not chunks) to return. | `10`                                                                                                       |
| `mode`            | \`Literal['keyword', 'semantic', 'hybrid'] | None\`                                          | "keyword" for BM25 FTS5, "semantic" for cosine similarity, or "hybrid" for Reciprocal Rank Fusion of both. |
| `filters`         | \`Mapping\[str, str                        | None\]                                          | None\`                                                                                                     |
| `folder`          | \`str                                      | None\`                                          | If provided, restrict results to documents in this folder (and its sub-folders).                           |
| `chunks_per_file` | \`int                                      | None\`                                          | Maximum number of sections returned per file. None uses the server default configured at startup.          |
| `snippet_words`   | \`int                                      | None\`                                          | Width of the snippet window in words. 0 returns the full chunk. None uses the server default.              |

Returns:

| Type                  | Description                                                    |
| --------------------- | -------------------------------------------------------------- |
| `list[GroupedResult]` | List of :class:~markdown_vault_mcp.types.GroupedResult ordered |
| `list[GroupedResult]` | by descending file score (max of section scores). Each result  |
| `list[GroupedResult]` | wraps one document with up to chunks_per_file sections.        |

Raises:

| Type                           | Description                                                                |
| ------------------------------ | -------------------------------------------------------------------------- |
| `EmbeddingsNotConfiguredError` | If mode is "semantic" or "hybrid" but no embedding provider is configured. |

### `read(path, *, section=None)`

Read the full content of a document from disk.

Parameters:

| Name      | Type  | Description                                      | Default                                                                                                                                                                                                                                                                                                                   |
| --------- | ----- | ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`    | `str` | Relative document path (e.g. "Journal/note.md"). | *required*                                                                                                                                                                                                                                                                                                                |
| `section` | \`str | None\`                                           | When provided, return only the section whose heading matches section (case-sensitive; internal whitespace is collapsed before comparison). Pass the heading value from a search result unchanged for guaranteed match. None (the default) returns the whole document. Raises :exc:ValueError if the section is not found. |

Returns:

| Name | Type          | Description |
| ---- | ------------- | ----------- |
| `A`  | \`NoteContent | None\`      |
|      | \`NoteContent | None\`      |
|      | \`NoteContent | None\`      |
|      | \`NoteContent | None\`      |

Raises:

| Type                      | Description                                                                                            |
| ------------------------- | ------------------------------------------------------------------------------------------------------ |
| `DocumentUnreadableError` | If the file exists but cannot be read, or section is given and the frontmatter does not parse (#1608). |
| `DocumentNotFoundError`   | If section is given and there is no such note, or path is closed to clients.                           |
| `InvalidRequestError`     | If path holds a NUL byte (#1636) or a .. segment, or section is empty or names no heading.             |

### `find_citing_notes(resource)`

Find the served notes citing an exact resource (#1442).

Parameters:

| Name       | Type  | Description                   | Default    |
| ---------- | ----- | ----------------------------- | ---------- |
| `resource` | `str` | Exact source resource string. | *required* |

Returns:

| Type             | Description                                    |
| ---------------- | ---------------------------------------------- |
| `dict[str, Any]` | Citing notes and unresolved label diagnostics. |

### `inspect_citations(path)`

Inspect exact source attribution in one whole-note text snapshot.

Parameters:

| Name   | Type  | Description                         | Default    |
| ------ | ----- | ----------------------------------- | ---------- |
| `path` | `str` | Exact vault-relative .md note path. | *required* |

Returns:

| Type             | Description                                                         |
| ---------------- | ------------------------------------------------------------------- |
| `CitationReport` | Literal sources, label joins and explicit syntax limits. This reads |
| `CitationReport` | no source resources and makes no claim about evidentiary support.   |

Raises:

| Type                      | Description                                                                  |
| ------------------------- | ---------------------------------------------------------------------------- |
| `InvalidRequestError`     | If the path is not a .md note or exceeds the existing whole-note read limit. |
| `DocumentNotFoundError`   | If the existing reader finds no note.                                        |
| `DocumentUnreadableError` | If the existing reader cannot read it.                                       |

### `read_revision(path, revision, *, section=None)`

Read a document's content as it stood at a git revision (#1137).

Resolution is by note, not by path: pass the path the note has today, and git's own add/rename records are walked back to *revision*. Where they do not connect the two — a name since reused by a different note, a delete-and-recreate, a rename git cannot detect — this raises rather than returning content that belongs to another note.

A note that no longer exists on disk is still readable this way, which is how a deleted note is recovered.

Parameters:

| Name       | Type  | Description                                                                                            | Default                                                                                                      |
| ---------- | ----- | ------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------ |
| `path`     | `str` | Relative document path as it is named today.                                                           | *required*                                                                                                   |
| `revision` | `str` | A revision, from :meth:get_history or from an overwriting :meth:WriterFacet.write's previous_revision. | *required*                                                                                                   |
| `section`  | \`str | None\`                                                                                                 | When provided, return only that section of the historical content, matched as :meth:read matches it on disk. |

Returns:

| Name | Type              | Description                                                   |
| ---- | ----------------- | ------------------------------------------------------------- |
| `A`  | `RevisionContent` | class:~markdown_vault_mcp.types.RevisionContent. Unlike       |
|      | `RevisionContent` | meth:read it carries no etag: that describes the note as it   |
|      | `RevisionContent` | is now, and feeding one from a revision read back as if_match |
|      | `RevisionContent` | would assert a read the caller never made.                    |

Raises:

| Type                      | Description                                                                                                                                                                                                |
| ------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `InvalidRequestError`     | If the vault is not git-backed, revision is unusable, path is not a note, the note's identity cannot be traced to that revision, the content is over the read cap, or section is empty or not found there. |
| `DocumentUnreadableError` | If the content there is not valid UTF-8, or is a Git LFS pointer.                                                                                                                                          |
| `ValueError`              | If git itself fails.                                                                                                                                                                                       |

### `get_metadata(path)`

Return indexed metadata (title/folder/frontmatter) without a read.

Unlike :meth:`read`, this hits only the index — no file I/O, no `max_note_read_bytes` cap — so it is the right call for consumers that need a label rather than the document body (e.g. graph node rendering).

Parameters:

| Name   | Type  | Description             | Default    |
| ------ | ----- | ----------------------- | ---------- |
| `path` | `str` | Relative document path. | *required* |

Returns:

| Name | Type           | Description |
| ---- | -------------- | ----------- |
| `A`  | \`DocumentMeta | None\`      |
|      | \`DocumentMeta | None\`      |

### `list_documents(*, folder=None, pattern=None, include_attachments=False, filters=None)`

List the documents (and optionally attachments) the vault serves.

Delegates to :meth:`SearchManager.list`, which lists the content store, not the index (#1442): each note carries a `state` saying whether search can return it.

Parameters:

| Name                  | Type                | Description                                                                                                                                                                    | Default                                                                                            |
| --------------------- | ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------- |
| `folder`              | \`str               | None\`                                                                                                                                                                         | If provided, only return documents in this folder (and sub-folders).                               |
| `pattern`             | \`str               | None\`                                                                                                                                                                         | Unix glob matched against the relative path using :func:fnmatch.fnmatch. Example: "Journal/\*.md". |
| `include_attachments` | `bool`              | When True, also return non-.md files that match the attachment allowlist. Each :class:~markdown_vault_mcp.types.AttachmentInfo entry includes kind="attachment" and mime_type. | `False`                                                                                            |
| `filters`             | \`Mapping\[str, str | None\]                                                                                                                                                                         | None\`                                                                                             |

Returns:

| Name         | Type             | Description        |
| ------------ | ---------------- | ------------------ |
|              | \`list\[NoteInfo | AttachmentInfo\]\` |
| `optionally` | \`list\[NoteInfo | AttachmentInfo\]\` |
|              | \`list\[NoteInfo | AttachmentInfo\]\` |

### `list_served_content(*, folder=None)`

List the notes and attachments the content store serves, from one walk.

What exists, before any retrieval policy (#1442): unlike :meth:`list_documents`, the exclude patterns narrow nothing, and an entry whose facts the store could not read is kept. Delegates to :meth:`SearchManager.list_served_content`.

Parameters:

| Name     | Type  | Description | Default                                                                                                                                                                  |
| -------- | ----- | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `folder` | \`str | None\`      | A vault-relative folder, folded through :func:~markdown_vault_mcp.utils.normalize_folder; None or "" for the whole vault. The listing covers the folder's whole subtree. |

Returns:

| Type                       | Description |
| -------------------------- | ----------- |
| \`tuple[ContentEntry, ...] | None\`      |
| \`tuple[ContentEntry, ...] | None\`      |
| \`tuple[ContentEntry, ...] | None\`      |

Raises:

| Type                  | Description                 |
| --------------------- | --------------------------- |
| `InvalidRequestError` | If folder has a .. segment. |

### `okf_navigation(folder='')`

Return a folder's navigation: its `index.md` as written, or a listing.

An existing `index.md` is served as authored, frontmatter included. Where the folder has none, a listing is synthesized from the notes the content store serves under it, as a generated `index.md` lists them (:func:`~markdown_vault_mcp.okf_navigation.synthesize_navigation`), and nothing is written (#1442).

Parameters:

| Name     | Type  | Description                                     | Default |
| -------- | ----- | ----------------------------------------------- | ------- |
| `folder` | `str` | A vault-relative folder; "" for the vault root. | `''`    |

Returns:

| Name  | Type               | Description                                       |
| ----- | ------------------ | ------------------------------------------------- |
| `The` | `FolderNavigation` | class:~markdown_vault_mcp.types.FolderNavigation. |

Raises:

| Type                      | Description                                                                                                                                                  |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `InvalidRequestError`     | If folder has a .. segment.                                                                                                                                  |
| `DocumentNotFoundError`   | If no served note lies under folder, or it is closed to clients, and it has no index.md.                                                                     |
| `NoteTooLargeError`       | If the folder's index.md is over the whole-note read limit, which :meth:read refuses too; read it by section. It is never replaced by a synthesized listing. |
| `DocumentUnreadableError` | If the folder's index.md exists but cannot be read or its frontmatter does not parse; it is never replaced by a synthesized listing.                         |
| `VaultUnavailableError`   | If a listing is needed and the store could not read all of the folder.                                                                                       |

### `list_folders()`

Return all distinct folder values across the indexed vault.

Returns:

| Type        | Description                                            |
| ----------- | ------------------------------------------------------ |
| `list[str]` | Sorted list of folder strings ("" for the vault root). |

### `list_tags(field='tags')`

Return all distinct values indexed for a given frontmatter field.

Parameters:

| Name    | Type  | Description                                 | Default  |
| ------- | ----- | ------------------------------------------- | -------- |
| `field` | `str` | Frontmatter key to query (default: "tags"). | `'tags'` |

Returns:

| Type        | Description                            |
| ----------- | -------------------------------------- |
| `list[str]` | Sorted list of distinct value strings. |

Raises:

| Type                  | Description                                    |
| --------------------- | ---------------------------------------------- |
| `InvalidRequestError` | If field is not in indexed_frontmatter_fields. |

### `get_toc(path, *, max_level=None, max_notes=200)`

Return a table of contents for a note or a folder subtree.

Note paths (ending in `.md`) return a flat :class:`~markdown_vault_mcp.types.TocEntry` list with the title as a synthetic H1. Folder paths return a :class:`~markdown_vault_mcp.types.SubtreeToc`. The result depends on the FTS index, so cold-start callers must build the index first (bucket 3).

Parameters:

| Name        | Type  | Description                                      | Default                                           |
| ----------- | ----- | ------------------------------------------------ | ------------------------------------------------- |
| `path`      | `str` | Note path or folder prefix.                      | *required*                                        |
| `max_level` | \`int | None\`                                           | Drop headings with level above this (both modes). |
| `max_notes` | `int` | Folder mode cap on distinct notes (default 200). | `200`                                             |

Returns:

| Type             | Description  |
| ---------------- | ------------ |
| \`list[TocEntry] | SubtreeToc\` |
| \`list[TocEntry] | SubtreeToc\` |

Raises:

| Type                    | Description                                                                                                              |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `IndexUnavailableError` | If :meth:IndexFacet.build_index has not been called.                                                                     |
| `DocumentNotFoundError` | Note path with no document, or a closed note path (#2602). A closed folder gets the empty outline a missing folder gets. |
| `InvalidRequestError`   | Invalid folder path or argument.                                                                                         |

### `get_recent(*, limit=20, folder=None)`

Return the most recently modified documents.

Parameters:

| Name     | Type  | Description                            | Default                                                                               |
| -------- | ----- | -------------------------------------- | ------------------------------------------------------------------------------------- |
| `limit`  | `int` | Maximum number of documents to return. | `20`                                                                                  |
| `folder` | \`str | None\`                                 | If provided, restrict to documents in this folder (exact match or sub-folder prefix). |

Returns:

| Type             | Description                                               |
| ---------------- | --------------------------------------------------------- |
| `list[NoteInfo]` | List of :class:~markdown_vault_mcp.types.NoteInfo objects |
| `list[NoteInfo]` | ordered by modification time (most recent first).         |

### `get_similar(path, *, limit=10, chunks_per_file=None, folder=None, filters=None)`

Return semantically similar documents grouped by file.

See :meth:`SearchManager.get_similar` for details. Returns :class:`~markdown_vault_mcp.types.GroupedResult` objects ordered by descending file score; each result wraps one document with up to `chunks_per_file` sections.

Parameters:

| Name              | Type             | Description                              | Default                                                                                               |
| ----------------- | ---------------- | ---------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `path`            | `str`            | Relative path of the reference document. | *required*                                                                                            |
| `limit`           | `int`            | Maximum number of files to return.       | `10`                                                                                                  |
| `chunks_per_file` | \`int            | None\`                                   | Maximum sections per result file.                                                                     |
| `folder`          | \`str            | None\`                                   | Optional folder to restrict results to (exact match or sub-folder prefix).                            |
| `filters`         | \`dict[str, str] | None\`                                   | Optional {frontmatter_key: value} equality filters, ANDed; applied post-hoc against full frontmatter. |

Returns:

| Type                  | Description              |
| --------------------- | ------------------------ |
| `list[GroupedResult]` | List of grouped results. |

Raises:

| Type                           | Description                                          |
| ------------------------------ | ---------------------------------------------------- |
| `IndexUnavailableError`        | If :meth:IndexFacet.build_index has not been called. |
| `EmbeddingsNotConfiguredError` | If the vault has no embeddings.                      |

### `get_context(path, *, similar_limit=5, link_limit=10)`

Return a consolidated context dossier for a document.

Combines backlinks, outlinks, similar notes, folder peers, and indexed frontmatter tags into a single response, saving the caller multiple round trips.

Parameters:

| Name            | Type  | Description                                            | Default    |
| --------------- | ----- | ------------------------------------------------------ | ---------- |
| `path`          | `str` | Relative path of the document (e.g. "notes/topic.md"). | *required* |
| `similar_limit` | `int` | Maximum number of similar notes to include.            | `5`        |
| `link_limit`    | `int` | Maximum number of backlinks and outlinks to include.   | `10`       |

Returns:

| Name | Type          | Description                                                 |
| ---- | ------------- | ----------------------------------------------------------- |
| `A`  | `NoteContext` | class:~markdown_vault_mcp.types.NoteContext object. Its     |
|      | `NoteContext` | similar field is a list of                                  |
|      | `NoteContext` | class:~markdown_vault_mcp.types.GroupedResult entries, each |
|      | `NoteContext` | with exactly one section (chunks_per_file=1) so the dossier |
|      | `NoteContext` | stays compact.                                              |

Raises:

| Type                    | Description                                          |
| ----------------------- | ---------------------------------------------------- |
| `IndexUnavailableError` | If :meth:IndexFacet.build_index has not been called. |
| `DocumentNotFoundError` | If no document exists at the given path.             |

### `get_history(path=None, since=None, until=None, limit=20)`

Return commits that touched a note, attachment, folder, or the whole vault.

When *path* is `None`, queries the full vault history. Returns an empty list for vaults whose source directory is not inside a git repository.

Parameters:

| Name    | Type  | Description                                                               | Default                                                                                                                                                                                                                                                                                                                      |
| ------- | ----- | ------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`  | \`str | None\`                                                                    | A .md note or a configured attachment (e.g. assets/x.png) scopes to that file; an existing directory (e.g. "guides") scopes to its subtree; None returns vault-wide history.                                                                                                                                                 |
| `since` | \`str | None\`                                                                    | ISO calendar date/time within 1970-2099, now, today, yesterday, or integer second/minute/hour/day/week/month/year quantities ending in ago (e.g. "1 week ago"). Quantities use at most eight digits without leading zeros and must stay after 1970. today means local midnight. Passed as --since. None disables the filter. |
| `until` | \`str | None\`                                                                    | A supported date in the same forms as since, passed as --until to git log. None disables the filter. Both since and until boundaries are inclusive: a commit whose committer date equals either endpoint is included in the result.                                                                                          |
| `limit` | `int` | Maximum number of commits to return. Clamped to [1, 100]. Defaults to 20. | `20`                                                                                                                                                                                                                                                                                                                         |

Returns:

| Type                 | Description                                                      |
| -------------------- | ---------------------------------------------------------------- |
| `list[HistoryEntry]` | List of :class:~markdown_vault_mcp.types.HistoryEntry ordered    |
| `list[HistoryEntry]` | newest-first. Empty list when the vault has no git history or    |
| `list[HistoryEntry]` | the note has no commits in the given range. The                  |
| `list[HistoryEntry]` | paths_changed field on each entry is populated for vault-wide    |
| `list[HistoryEntry]` | queries (path=None) and directory queries (the subtree files     |
| `list[HistoryEntry]` | the commit touched); it is always empty for single-note queries, |
| `list[HistoryEntry]` | since the path is already determined by the query arguments —    |
| `list[HistoryEntry]` | callers know which file the commit touched without needing it    |
| `list[HistoryEntry]` | echoed back. A closed path (#2602) is never listed in            |
| `list[HistoryEntry]` | paths_changed, and a closed path argument gets what a            |
| `list[HistoryEntry]` | missing one gets: its spelling refusals, else no history.        |

Raises:

| Type                  | Description                                                                                                                      |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `InvalidRequestError` | If path is provided but fails path validation (a .. segment, unsupported extension or path traversal), or a date is unsupported. |

### `get_diff(path, since_revision=None, since_timestamp=None, per_revision=False, limit=None)`

Return the diff of a note or attachment between a ref and HEAD.

Exactly one of *since_revision* or *since_timestamp* must be supplied.

Parameters:

| Name              | Type   | Description                                                                                                                                                                             | Default                                                                                                                                                                                                                                                                                                         |
| ----------------- | ------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`            | `str`  | A .md note or a configured attachment (e.g. assets/x.png) to diff. Unsupported extensions raise ValueError.                                                                             | *required*                                                                                                                                                                                                                                                                                                      |
| `since_revision`  | \`str  | None\`                                                                                                                                                                                  | The revision to diff from, as :meth:get_history returns it (on a git-backed vault, 4-64 hex digits). Mutually exclusive with since_timestamp.                                                                                                                                                                   |
| `since_timestamp` | \`str  | None\`                                                                                                                                                                                  | A supported date in the same forms as since in :meth:get_history, resolved via git rev-list --before=<ts> -1 HEAD to the most recent commit at or before that instant. Boundary is inclusive: a commit whose committer date equals since_timestamp IS the resolved ref. Mutually exclusive with since_revision. |
| `per_revision`    | `bool` | When False (default), return a single unified diff string from the reference point to HEAD. When True, return one :class:~markdown_vault_mcp.types.RevisionDiff per intervening commit. | `False`                                                                                                                                                                                                                                                                                                         |
| `limit`           | \`int  | None\`                                                                                                                                                                                  | When per_revision is True, cap the number of intervening commits returned to the limit most recent ones. Clamped to [1, 100]. None (the default) means unbounded (still bounded by the underlying since..HEAD range). Silently ignored when per_revision is False.                                              |

Returns:

| Type  | Description          |
| ----- | -------------------- |
| \`str | list[RevisionDiff]\` |
| \`str | list[RevisionDiff]\` |
| \`str | list[RevisionDiff]\` |
| \`str | list[RevisionDiff]\` |
| \`str | list[RevisionDiff]\` |
| \`str | list[RevisionDiff]\` |
| \`str | list[RevisionDiff]\` |
| \`str | list[RevisionDiff]\` |
| \`str | list[RevisionDiff]\` |
| \`str | list[RevisionDiff]\` |

Raises:

| Type                  | Description                                                                                                                                                                                                            |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `InvalidRequestError` | If not exactly one of since_revision / since_timestamp is supplied, since_revision is not 4-64 lowercase hex digits or names no commit, or path has an extension that is neither .md nor a configured attachment type. |
| `ValueError`          | If a git subprocess fails for any other reason.                                                                                                                                                                        |

### `stats()`

Return vault-wide statistics.

Delegates to :meth:`SearchManager.stats`.

Returns:

| Type         | Description                                          |
| ------------ | ---------------------------------------------------- |
| `VaultStats` | class:~markdown_vault_mcp.types.VaultStats snapshot. |

### `okf_stats()`

Return the OKF statistics section, or `None` when inactive.

Adds the vault's write state to :meth:`SearchManager.okf_stats`.

Returns:

| Type             | Description |
| ---------------- | ----------- |
| \`dict[str, Any] | None\`      |
| \`dict[str, Any] | None\`      |
| \`dict[str, Any] | None\`      |
| \`dict[str, Any] | None\`      |

### `read_etag(path)`

Return a note's or attachment's etag without its body, at any size.

The etag is the lowercase hex SHA-256 of the file's raw bytes, equal to a whole-file :meth:`read` or :meth:`read_attachment` etag. No read cap applies: a large file is hashed in full on this side and none of its bytes are returned. Delegates to :meth:`DocumentManager.read_etag`.

Parameters:

| Name   | Type  | Description                               | Default    |
| ------ | ----- | ----------------------------------------- | ---------- |
| `path` | `str` | Relative note or allowed attachment path. | *required* |

Returns:

| Name | Type       | Description                               |
| ---- | ---------- | ----------------------------------------- |
| `A`  | `FileEtag` | class:~markdown_vault_mcp.types.FileEtag. |

### `attachment_size(path)`

Return an attachment's on-disk byte size without reading it.

Delegates to :meth:`DocumentManager.attachment_size`.

### `read_attachment(path)`

Read the binary content of a non-.md attachment.

Delegates to :meth:`DocumentManager.read_attachment`.

### `read_attachment_bytes(path)`

Read a non-.md attachment's raw bytes.

Unlike :meth:`read_attachment`, this returns the bytes alone, without base64 encoding, an etag or other metadata. Like it, it applies no size cap. Delegates to :meth:`DocumentManager.read_attachment_bytes`.

Parameters:

| Name   | Type  | Description               | Default    |
| ------ | ----- | ------------------------- | ---------- |
| `path` | `str` | Relative attachment path. | *required* |

Returns:

| Type    | Description           |
| ------- | --------------------- |
| `bytes` | The attachment bytes. |

Raises:

| Type                    | Description                                  |
| ----------------------- | -------------------------------------------- |
| `InvalidRequestError`   | If the path is invalid.                      |
| `DocumentNotFoundError` | If no regular file is at the path.           |
| `ValueError`            | If the file system refuses the stat or read. |

## WriterFacet

Create, edit, append, delete, rename, and attachment writes, and one text replacement across many notes. To find out whether a write could land at a path before doing the work that leads up to it, such as a download, call `check_target`. It writes nothing.

## `WriterFacet(doc_mgr, *, okf_migrate=None, convention_maintainer=None, previous_revision=None, link_reporter=None, path_policy=None)`

Document-mutation operations, backed by :class:`DocumentManager`.

Every path argument is admitted through the vault's `PathPolicy` first (#2605): one with a `..` segment raises :exc:`InvalidRequestError`, and the canonical spelling the policy returns is the path used from then on. A path the server does not serve (#2602), by default a dot path, is refused the same way. :meth:`move_folder` carries along unchanged the files in a folder that the server does not serve, and refuses a move that would land a file in a closed path through a link. A client change to an `index.md` the server generates is then refused (#1419, :meth:`refuse_generated_listing`); the `okf_*` migration methods and the server's own upkeep write through the document manager and are not.

Hold the managers the write operations delegate to.

Parameters:

| Name                    | Type                     | Description                                          | Default                                                                                                                                                                                                                                                                                                                       |
| ----------------------- | ------------------------ | ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `doc_mgr`               | `DocumentManager`        | The shared :class:DocumentManager owned by the root. | *required*                                                                                                                                                                                                                                                                                                                    |
| `okf_migrate`           | \`OkfMigrationManager    | None\`                                               | The OKF migration manager (#963); None leaves the okf\_\* migration methods unavailable.                                                                                                                                                                                                                                      |
| `convention_maintainer` | \`ConventionMaintainer   | None\`                                               | The OKF reserved-file upkeep maintainer (#964); None (the default, and whenever neither OKF_MAINTAIN_INDEX nor OKF_MAINTAIN_LOG is on, #2380) disables log.md / index.md upkeep on write / edit and on each note :meth:apply_replace writes. It also decides which listings refuse client changes (#1419); None refuses none. |
| `previous_revision`     | \`Callable\[[str], str   | None\]                                               | None\`                                                                                                                                                                                                                                                                                                                        |
| `link_reporter`         | \`UnresolvedLinkReporter | None\`                                               | Answers report_unresolved_links=True on :meth:write, :meth:edit and :meth:append (#1725). None (the default) makes such a call raise :exc:RuntimeError.                                                                                                                                                                       |
| `path_policy`           | \`PathPolicy             | None\`                                               | Admits every client path argument and returns its canonical spelling (#2605); None builds a default policy.                                                                                                                                                                                                                   |

### `check_target(path, argument='path')`

Check that a note or attachment could be written at *path*.

For a caller that has work to do before it writes, such as a download. It writes nothing, and it does not say whether *path* exists or whether the vault is read-only: the write itself answers those.

Parameters:

| Name       | Type  | Description                                         | Default    |
| ---------- | ----- | --------------------------------------------------- | ---------- |
| `path`     | `str` | Vault-relative path of a note or an attachment.     | *required* |
| `argument` | `str` | The caller's name for path, used in the error text. | `'path'`   |

Returns:

| Type  | Description                         |
| ----- | ----------------------------------- |
| `str` | The path in its canonical spelling. |

Raises:

| Type                  | Description                                                                                                                                                                                                                        |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `InvalidRequestError` | If the vault does not serve path, or a write there would be refused: the path leaves the vault, has an extension that is not allowed, lies inside a git submodule or nested repository, or names an index.md the server generates. |

### `refuse_generated_listing(path, argument='path')`

Refuse a client change to an `index.md` the server generates (#1419).

OKF north star, principle 3: "A client write to a reserved file is refused only while the server maintains it". The server maintains a listing while index upkeep is granted, its own OKF actions are on, the vault is writable and the operator designates the listing's resolved folder. A read-only vault is left to refuse the write itself.

Parameters:

| Name       | Type  | Description                                        | Default    |
| ---------- | ----- | -------------------------------------------------- | ---------- |
| `path`     | `str` | A path already admitted by the vault's PathPolicy. | *required* |
| `argument` | `str` | The parameter that named it, for the error text.   | `'path'`   |

Raises:

| Type                  | Description                         |
| --------------------- | ----------------------------------- |
| `InvalidRequestError` | If path resolves to such a listing. |

### `preview_replace(request)`

Preview one text replacement across many notes, writing nothing (#2031).

Matches cover each note's body; the frontmatter is never matched.

Parameters:

| Name      | Type             | Description                                                                    | Default    |
| --------- | ---------------- | ------------------------------------------------------------------------------ | ---------- |
| `request` | `ReplaceRequest` | The pattern, its replacement, and the paths and folders whose notes it covers. | *required* |

Returns:

| Type             | Description                                                      |
| ---------------- | ---------------------------------------------------------------- |
| `ReplacePreview` | class:~markdown_vault_mcp.managers.text_replace.ReplacePreview:  |
| `ReplacePreview` | the plan token, the notes it would change with their match       |
| `ReplacePreview` | counts and diffs for the first ten, and the notes it matches but |
| `ReplacePreview` | would not write.                                                 |

Raises:

| Type                    | Description                                                                                    |
| ----------------------- | ---------------------------------------------------------------------------------------------- |
| `DocumentNotFoundError` | A named note or folder does not exist.                                                         |
| `InvalidRequestError`   | The request is malformed, names a path that is not a note, or exceeds one of the fixed bounds. |

### `apply_replace(request, plan)`

Apply a previewed text replacement, note by note (#2031).

Refuses, writing nothing, when *plan* is not one a preview of *request* returned. Otherwise writes each previewed note still as the preview read it, as :meth:`edit` writes it, with the same upkeep after each write, and reports every note as applied, skipped (it changed since the preview, or the preview did not list it) or refused (#2592).

Parameters:

| Name      | Type             | Description                                  | Default    |
| --------- | ---------------- | -------------------------------------------- | ---------- |
| `request` | `ReplaceRequest` | The request :meth:preview_replace was given. | *required* |
| `plan`    | `str`            | The plan that preview returned.              | *required* |

Returns:

| Type            | Description                                                    |
| --------------- | -------------------------------------------------------------- |
| `ReplaceResult` | class:~markdown_vault_mcp.managers.text_replace.ReplaceResult. |

Raises:

| Type                    | Description                                                                                                                     |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `ReadOnlyError`         | If the vault is read-only.                                                                                                      |
| `DocumentNotFoundError` | A named folder does not exist, or a named path is no longer a file; a named note deleted since the preview is reported instead. |
| `InvalidRequestError`   | The request is malformed or exceeds a bound.                                                                                    |
| `StalePlanError`        | plan is not one a preview of request returned; preview again.                                                                   |

### `okf_preview_log_repair(path)`

Preview exact candidate bytes for an operator to review.

Parameters:

| Name   | Type  | Description                           | Default    |
| ------ | ----- | ------------------------------------- | ---------- |
| `path` | `str` | Vault-relative path ending in log.md. | *required* |

Returns:

| Type               | Description                                                        |
| ------------------ | ------------------------------------------------------------------ |
| `LogRepairPreview` | The exact candidate removal and the snapshot etag that applying    |
| `LogRepairPreview` | it requires, or an explanation that there is no candidate. A       |
| `LogRepairPreview` | closed path gets what a missing log of that spelling gets (#2686). |

### `okf_apply_log_repair(path, *, etag)`

Apply an operator-reviewed legacy repair, retaining the complete original.

Parameters:

| Name   | Type  | Description                                                                         | Default    |
| ------ | ----- | ----------------------------------------------------------------------------------- | ---------- |
| `path` | `str` | Exact log.md path used for the preview.                                             | *required* |
| `etag` | `str` | The etag of the preview the operator reviewed; a log changed since then is refused. | *required* |

Returns:

| Type              | Description                                                  |
| ----------------- | ------------------------------------------------------------ |
| `LogRepairResult` | The resulting byte etag and adjacent recovery artifact path. |

### `okf_convert_links(*, folder=None)`

Rewrite resolvable wikilinks as root-absolute markdown links (#963).

Parameters:

| Name     | Type  | Description | Default                                                       |
| -------- | ----- | ----------- | ------------------------------------------------------------- |
| `folder` | \`str | None\`      | Restrict to this folder subtree; None covers the whole vault. |

Returns:

| Name | Type               | Description                                     |
| ---- | ------------------ | ----------------------------------------------- |
| `An` | `OkfConvertResult` | class:~markdown_vault_mcp.okf.OkfConvertResult. |

### `okf_generate_index(*, folder='')`

Generate a reserved `index.md` listing from the served notes (#963, #1442).

Parameters:

| Name     | Type  | Description                                     | Default |
| -------- | ----- | ----------------------------------------------- | ------- |
| `folder` | `str` | Vault-relative folder ("" for the bundle root). | `''`    |

Returns:

| Name | Type             | Description                                   |
| ---- | ---------------- | --------------------------------------------- |
| `An` | `OkfIndexResult` | class:~markdown_vault_mcp.okf.OkfIndexResult. |

Raises:

| Type                    | Description                                                                  |
| ----------------------- | ---------------------------------------------------------------------------- |
| `VaultUnavailableError` | If the store could not read all of the folder's subtree; nothing is written. |

### `okf_seed_log(*, folder='')`

Seed a reserved `log.md` from git history (#963).

Parameters:

| Name     | Type  | Description                                     | Default |
| -------- | ----- | ----------------------------------------------- | ------- |
| `folder` | `str` | Vault-relative folder ("" for the bundle root). | `''`    |

Returns:

| Name | Type           | Description                                 |
| ---- | -------------- | ------------------------------------------- |
| `An` | `OkfLogResult` | class:~markdown_vault_mcp.okf.OkfLogResult. |

### `write(path, content, frontmatter=None, if_match=None, *, report_unresolved_links=False)`

Create or overwrite a document.

Creates intermediate directories as needed. If *frontmatter* is provided, it is serialised as a YAML header at the top of the file.

Parameters:

| Name                      | Type             | Description                                                                                       | Default                                                                                                                                                                                                                                      |
| ------------------------- | ---------------- | ------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`                    | `str`            | Relative document path (e.g. "notes/topic.md").                                                   | *required*                                                                                                                                                                                                                                   |
| `content`                 | `str`            | Markdown body (excluding frontmatter).                                                            | *required*                                                                                                                                                                                                                                   |
| `frontmatter`             | \`dict[str, Any] | None\`                                                                                            | Optional frontmatter dict serialised as a YAML header.                                                                                                                                                                                       |
| `if_match`                | \`str            | None\`                                                                                            | Optional etag from a previous :meth:ReaderFacet.read call. When provided, the write is only performed if the current file hash matches this value, preventing overwrites of concurrent modifications. Pass None (default) to skip the check. |
| `report_unresolved_links` | `bool`           | When True, wait for the index to take in the write and set the result's unresolved_links (#1725). | `False`                                                                                                                                                                                                                                      |

Returns:

| Type          | Description                                                       |
| ------------- | ----------------------------------------------------------------- |
| `WriteResult` | class:~markdown_vault_mcp.types.WriteResult. On an overwrite of   |
| `WriteResult` | a committed note in a git-backed vault, its previous_revision     |
| `WriteResult` | names the commit holding the replaced content, readable back with |
| `WriteResult` | meth:~markdown_vault_mcp.facets.reader.ReaderFacet.read_revision. |

Raises:

| Type                          | Description                                                                                                                     |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `SubmodulePathError`          | If path lies inside a git submodule or nested repository (#1564, #1949).                                                        |
| `ReadOnlyError`               | If the vault is read-only.                                                                                                      |
| `ConcurrentModificationError` | If if_match is provided and does not match the current file hash, or if_match is supplied for a file that does not yet exist.   |
| `DocumentExistsError`         | If write protection is enabled and path already exists while no if_match is supplied.                                           |
| `InvalidRequestError`         | If path has a .. segment, is closed to clients, escapes the source directory or names an index.md the server generates (#1419). |

### `edit(path, old_text=None, new_text='', if_match=None, line_start=None, line_end=None, *, report_unresolved_links=False)`

Patch a section of a document.

Replaces the first occurrence of *old_text* with *new_text*, or replaces the line range \[*line_start*, *line_end*\] when line numbers are given instead.

Parameters:

| Name                      | Type   | Description                                                                                      | Default                                                                                         |
| ------------------------- | ------ | ------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------- |
| `path`                    | `str`  | Relative document path.                                                                          | *required*                                                                                      |
| `old_text`                | \`str  | None\`                                                                                           | Exact text to replace (must occur exactly once). Mutually exclusive with line_start / line_end. |
| `new_text`                | `str`  | Replacement text (may be empty to delete old_text).                                              | `''`                                                                                            |
| `if_match`                | \`str  | None\`                                                                                           | Optional etag for optimistic concurrency; see :meth:WriterFacet.write.                          |
| `line_start`              | \`int  | None\`                                                                                           | 1-based start line for line-range mode.                                                         |
| `line_end`                | \`int  | None\`                                                                                           | 1-based end line (inclusive) for line-range mode.                                               |
| `report_unresolved_links` | `bool` | When True, wait for the index to take in the edit and set the result's unresolved_links (#1725). | `False`                                                                                         |

Returns:

| Type         | Description                                 |
| ------------ | ------------------------------------------- |
| `EditResult` | class:~markdown_vault_mcp.types.EditResult. |

Raises:

| Type                          | Description                                                                                                                     |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `SubmodulePathError`          | If path lies inside a git submodule or nested repository (#1564, #1949).                                                        |
| `EditConflictError`           | If old_text is not found or appears more than once.                                                                             |
| `ReadOnlyError`               | If the vault is read-only.                                                                                                      |
| `ConcurrentModificationError` | If if_match is provided and does not match.                                                                                     |
| `DocumentNotFoundError`       | If the file does not exist.                                                                                                     |
| `InvalidRequestError`         | If path has a .. segment, is closed to clients, escapes the source directory or names an index.md the server generates (#1419). |

### `append(path, content, if_match=None, *, create_if_missing=False, report_unresolved_links=False)`

Append text to the end of a document without reading it first (#980).

A newline is inserted between the existing content and *content* when the file does not already end with one.

Parameters:

| Name                      | Type   | Description                                                                                        | Default                                                                |
| ------------------------- | ------ | -------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| `path`                    | `str`  | Relative document path.                                                                            | *required*                                                             |
| `content`                 | `str`  | Text to append (must be non-empty).                                                                | *required*                                                             |
| `if_match`                | \`str  | None\`                                                                                             | Optional etag for optimistic concurrency; see :meth:WriterFacet.write. |
| `create_if_missing`       | `bool` | When True, create a missing document with content as its body instead of raising.                  | `False`                                                                |
| `report_unresolved_links` | `bool` | When True, wait for the index to take in the append and set the result's unresolved_links (#1725). | `False`                                                                |

Returns:

| Type          | Description                                  |
| ------------- | -------------------------------------------- |
| `WriteResult` | class:~markdown_vault_mcp.types.WriteResult. |

Raises:

| Type                          | Description                                                                                                                                          |
| ----------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| `SubmodulePathError`          | If path lies inside a git submodule or nested repository (#1564, #1949).                                                                             |
| `ReadOnlyError`               | If the vault is read-only.                                                                                                                           |
| `DocumentNotFoundError`       | If the file does not exist and create_if_missing is False.                                                                                           |
| `ConcurrentModificationError` | If if_match is provided and does not match.                                                                                                          |
| `InvalidRequestError`         | If content is empty, or path has a .. segment, is closed to clients, escapes the source directory or names an index.md the server generates (#1419). |

### `delete(path, if_match=None)`

Delete a document or attachment.

Removes the file from disk and purges its entries from the FTS and vector indices.

Parameters:

| Name       | Type  | Description                                            | Default                                                                |
| ---------- | ----- | ------------------------------------------------------ | ---------------------------------------------------------------------- |
| `path`     | `str` | Relative path of the document or attachment to remove. | *required*                                                             |
| `if_match` | \`str | None\`                                                 | Optional etag for optimistic concurrency; see :meth:WriterFacet.write. |

Returns:

| Type           | Description                                   |
| -------------- | --------------------------------------------- |
| `DeleteResult` | class:~markdown_vault_mcp.types.DeleteResult. |

Raises:

| Type                          | Description                                                                                                                     |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `SubmodulePathError`          | If path lies inside a git submodule or nested repository (#1564, #1949).                                                        |
| `ReadOnlyError`               | If the vault is read-only.                                                                                                      |
| `ConcurrentModificationError` | If if_match is provided and does not match.                                                                                     |
| `DocumentNotFoundError`       | If path does not exist.                                                                                                         |
| `InvalidRequestError`         | If path has a .. segment, is closed to clients, escapes the source directory or names an index.md the server generates (#1419). |

### `rename(old_path, new_path, if_match=None, *, update_links=False, tolerate_link_rewrites=False)`

Rename or move a document or attachment.

Moves the file on disk and updates the FTS / vector indices. When *update_links* is `True`, all wikilinks and markdown links in other documents that pointed to *old_path* are rewritten to *new_path*. For an attachment the flag does not apply (its references are not tracked as links) and the result's `hint` says so.

Parameters:

| Name                     | Type   | Description                                                                                                                                                                                                        | Default                                                                |
| ------------------------ | ------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------- |
| `old_path`               | `str`  | Current relative path of the document or attachment.                                                                                                                                                               | *required*                                                             |
| `new_path`               | `str`  | Desired relative path after the move.                                                                                                                                                                              | *required*                                                             |
| `if_match`               | \`str  | None\`                                                                                                                                                                                                             | Optional etag for optimistic concurrency; see :meth:WriterFacet.write. |
| `update_links`           | `bool` | When True, rewrite internal links across the vault to reflect the new path. Defaults to False.                                                                                                                     | `False`                                                                |
| `tolerate_link_rewrites` | `bool` | When True, accept a note's stale if_match when every change since it is a link rewrite this vault made (#1492); the result's link_rewrites_since_etag counts them. Defaults to False, the strict whole-file check. | `False`                                                                |

Returns:

| Type           | Description                                   |
| -------------- | --------------------------------------------- |
| `RenameResult` | class:~markdown_vault_mcp.types.RenameResult. |

Raises:

| Type                          | Description                                                                                                                                     |
| ----------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| `SubmodulePathError`          | If either path lies inside a git submodule or nested repository (#1564, #1949).                                                                 |
| `ReadOnlyError`               | If the vault is read-only.                                                                                                                      |
| `ConcurrentModificationError` | If if_match is provided and does not match, and tolerate_link_rewrites does not accept it.                                                      |
| `DocumentNotFoundError`       | If old_path does not exist.                                                                                                                     |
| `DocumentExistsError`         | If new_path already exists.                                                                                                                     |
| `InvalidRequestError`         | If old_path or new_path has a .. segment, is closed to clients, escapes the source directory or names an index.md the server generates (#1419). |

### `move_folder(old_dir, new_dir)`

Move a folder subtree to a new prefix, rewriting links vault-wide.

Moves every file under *old_dir* (notes, attachments, and other files) to the matching path under *new_dir* and rewrites all links across the vault that point into the moved subtree, including links between documents inside it.

The move is atomic at the gate (a destination-file collision aborts before anything moves); link rewrites are best-effort.

Parameters:

| Name      | Type  | Description                                          | Default    |
| --------- | ----- | ---------------------------------------------------- | ---------- |
| `old_dir` | `str` | Relative source folder prefix (e.g. "drafts").       | *required* |
| `new_dir` | `str` | Relative target folder prefix (e.g. "archive/2026"). | *required* |

Returns:

| Type               | Description                                       |
| ------------------ | ------------------------------------------------- |
| `MoveFolderResult` | class:~markdown_vault_mcp.types.MoveFolderResult. |

Raises:

| Type                    | Description                                                                                                                                                                                                                                         |
| ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `SubmodulePathError`    | If old_dir lies in or holds a git submodule or nested repository, or a moved file would land inside one (#1564).                                                                                                                                    |
| `ReadOnlyError`         | If the vault is read-only.                                                                                                                                                                                                                          |
| `DocumentNotFoundError` | If old_dir is missing, not a directory, or empty.                                                                                                                                                                                                   |
| `DocumentExistsError`   | If any destination file already exists.                                                                                                                                                                                                             |
| `InvalidRequestError`   | If either path has a .. segment, is closed to clients or escapes the vault, the two paths are nested, a moved file would land in a closed path through a link, or a moved index.md the server does not generate would land on one it does (#1419).  |
| `OSError`               | If the OS raises during the move phase (e.g. a permission error or full disk). The collision gate prevents pre-existing destination clashes, but a mid-move OS error leaves the subtree partially moved with the index unchanged; reindex recovers. |

### `write_attachment(path, content, if_match=None)`

Create or overwrite a non-.md attachment.

Delegates to :meth:`DocumentManager.write_attachment`.

Returns:

| Type          | Description                                  |
| ------------- | -------------------------------------------- |
| `WriteResult` | class:~markdown_vault_mcp.types.WriteResult. |

Raises:

| Type                          | Description                                                                                                                                                                      |
| ----------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `SubmodulePathError`          | If path lies inside a git submodule or nested repository (#1564, #1949).                                                                                                         |
| `ReadOnlyError`               | If the vault is read-only.                                                                                                                                                       |
| `ConcurrentModificationError` | If if_match is provided and does not match the current file hash, or if_match is supplied for a file that does not yet exist.                                                    |
| `DocumentExistsError`         | If write protection is enabled and path already exists while no if_match is supplied.                                                                                            |
| `InvalidRequestError`         | If the path has a .. segment, is closed to clients, escapes the source directory, has an extension not in the allowlist or resolves to an index.md the server generates (#1419). |

### Replacing text across notes

`preview_replace` computes one replacement across the notes a request covers and writes nothing. `apply_replace` takes the plan from that preview, recomputes it, and writes each planned note that is still as the preview read it. Matches cover each note's body and never its frontmatter. Each write behaves like `edit`, OKF stamping and upkeep included.

```
from markdown_vault_mcp.managers.text_replace import ReplaceRequest

request = ReplaceRequest(
    pattern=r"(\d{2})/(\d{2})/(\d{4})",
    replacement=r"\3-\2-\1",
    folders=("Journal",),
    regex=True,
)
preview = vault.writer.preview_replace(request)
# preview.notes: each note it would change, with a count and, for the first
# ten, a diff; preview.refused: notes it would leave alone, with the reason.
result = vault.writer.apply_replace(request, preview.plan)
# Each of result.notes is applied, skipped or refused.
```

`apply_replace` raises `StalePlanError` and writes nothing when the request differs from the previewed one, or the plan is not one a preview returned; preview again and apply the new plan. Otherwise it writes the notes that still match their preview and leaves the rest as they are:

- a previewed note that changed since the preview is reported `skipped`, with the reason `changed since the preview; preview again to include it`, as is one that changes between the check and its own write;
- a note that now matches but that the preview did not list is reported `skipped`, with the reason `not in the preview; preview again to include it`;
- `result.missing` counts the previewed notes the request no longer covers, such as a note deleted from a folder it walks.

Preview again to cover the skipped notes.

A request covers at most 1,000 notes, reads at most 256 KiB per note and 8 MiB in total, changes at most 200 notes and makes at most 10,000 replacements. Past a bound, the request is refused with `InvalidRequestError` rather than cut short. A regular expression gets 3 seconds across the whole selection. A preview shows diffs for the first 10 changed notes, each cut at 3,000 characters; narrow `paths` or `folders` to see the rest.

## `ReplaceRequest(pattern, replacement='', paths=(), folders=(), regex=False)`

One textual replacement and the notes it covers.

Attributes:

| Name          | Type              | Description                                                                       |
| ------------- | ----------------- | --------------------------------------------------------------------------------- |
| `pattern`     | `str`             | The text to find: exact text, or a Python regular expression when regex is true.  |
| `replacement` | `str`             | The text each match becomes. With regex, \\1 and \\g<name> insert capture groups. |
| `paths`       | `tuple[str, ...]` | Notes named one by one, vault-relative.                                           |
| `folders`     | `tuple[str, ...]` | Folders whose notes are all covered, recursively; "" is the whole vault.          |
| `regex`       | `bool`            | Whether pattern is a regular expression.                                          |

## `ReplacePreview(plan, notes, refused, replacements, scanned)`

What a replacement would do, computed from the notes as they are.

Attributes:

| Name           | Type                | Description                                                                                                                                                                                                                                            |
| -------------- | ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `plan`         | `str`               | The plan token: a seal over the pattern, replacement, mode, paths and folders, then one path tag and one path-and-etag tag per changed note. Two previews share it exactly when the same arguments would change the same notes from the same versions. |
| `notes`        | `list[PlannedNote]` | Every note it would change, in path order.                                                                                                                                                                                                             |
| `refused`      | `list[NoteRefusal]` | Every covered note it matches but would not write, and every covered note it cannot read as text, in path order.                                                                                                                                       |
| `replacements` | `int`               | Total matches across notes.                                                                                                                                                                                                                            |
| `scanned`      | `int`               | How many notes were read.                                                                                                                                                                                                                              |

## `PlannedNote(path, replacements, diff, diff_truncated=False)`

A note the previewed replacement would change.

Attributes:

| Name             | Type   | Description                                       |
| ---------------- | ------ | ------------------------------------------------- |
| `path`           | `str`  | Vault-relative note path.                         |
| `replacements`   | `int`  | How many matches the replacement changes in it.   |
| `diff`           | \`str  | None\`                                            |
| `diff_truncated` | `bool` | Whether diff was cut at :data:PREVIEW_DIFF_CHARS. |

## `NoteRefusal(path, reason)`

A covered note that matches, or cannot be read, and is not to be written.

Attributes:

| Name     | Type  | Description                 |
| -------- | ----- | --------------------------- |
| `path`   | `str` | Vault-relative note path.   |
| `reason` | `str` | Why the note is left alone. |

## `ReplaceResult(notes, applied, skipped, refused, missing)`

What an apply did, note by note.

Attributes:

| Name      | Type                | Description                                                                                                      |
| --------- | ------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `notes`   | `list[NoteOutcome]` | One outcome per previewed, newly matching or refused note, in path order.                                        |
| `applied` | `int`               | How many notes were written.                                                                                     |
| `skipped` | `int`               | How many notes changed since the preview or were not in it.                                                      |
| `refused` | `int`               | How many notes were not written by policy.                                                                       |
| `missing` | `int`               | How many previewed notes the selection no longer covers (deleted, or moved out of its folders); none is written. |

## `NoteOutcome(path, status, reason=None)`

What an apply did with one note.

Attributes:

| Name     | Type         | Description                                                                                                                                                                                                                        |
| -------- | ------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`   | `str`        | Vault-relative note path.                                                                                                                                                                                                          |
| `status` | `NoteStatus` | applied (written), skipped (not written: it changed since the preview, or the preview did not list it) or refused (not written: inside a nested repository, not UTF-8 text, or for any other reason the replacer's refusal gives). |
| `reason` | \`str        | None\`                                                                                                                                                                                                                             |

## `StalePlanError`

Bases: `InvalidRequestError`

The plan is not one a preview of this request returned; nothing was written.

## GraphFacet

Backlinks, outlinks, broken links, orphans, most-linked notes, and connection paths.

## `GraphFacet(*, link_mgr, search_mgr, require_built, okf_detector=None, path_policy=None)`

Link-graph queries, backed by :class:`LinkManager`.

Every path argument is admitted through the vault's `PathPolicy` first (#2605): one with a `..` segment raises :exc:`InvalidRequestError`, and the canonical spelling the policy returns is the path used from then on.

Hold the managers and the index-readiness gate.

Parameters:

| Name            | Type                 | Description                                                                                                                                                                             | Default                                                                                                                                                  |
| --------------- | -------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `link_mgr`      | `LinkManager`        | The shared :class:LinkManager owned by the root.                                                                                                                                        | *required*                                                                                                                                               |
| `search_mgr`    | `SearchManager`      | The shared :class:SearchManager; the graph-view assembly methods (#880) use it for node labels (:meth:SearchManager.get_metadata) and semantic edges (:meth:SearchManager.get_similar). | *required*                                                                                                                                               |
| `require_built` | `Callable[[], None]` | Raises :exc:IndexUnavailableError if the index has not been built; called by the bucket-3 query methods.                                                                                | *required*                                                                                                                                               |
| `okf_detector`  | \`OkfDetector        | None\`                                                                                                                                                                                  | Optional OKF detection probe; when read semantics are active, graph-view nodes carry the note's OKF type (#961). None leaves note_type unset everywhere. |
| `path_policy`   | \`PathPolicy         | None\`                                                                                                                                                                                  | Admits every client path argument and returns its canonical spelling (#2605); None builds a default policy.                                              |

### `get_backlinks(path, *, limit=None)`

Return all documents that link to the given document.

Parameters:

| Name    | Type  | Description                                                   | Default                                                              |
| ------- | ----- | ------------------------------------------------------------- | -------------------------------------------------------------------- |
| `path`  | `str` | Relative path of the target document (e.g. "notes/topic.md"). | *required*                                                           |
| `limit` | \`int | None\`                                                        | Maximum number of results to return. None (default) means unlimited. |

Returns:

| Type                 | Description                                                   |
| -------------------- | ------------------------------------------------------------- |
| `list[BacklinkInfo]` | List of :class:~markdown_vault_mcp.types.BacklinkInfo objects |
| `list[BacklinkInfo]` | for each document that contains a link pointing to path.      |

Raises:

| Type                    | Description                                          |
| ----------------------- | ---------------------------------------------------- |
| `IndexUnavailableError` | If :meth:IndexFacet.build_index has not been called. |
| `DocumentNotFoundError` | If no document exists at the given path.             |

### `get_outlinks(path, *, limit=None)`

Return all links from the given document to other documents.

The `exists` field on each :class:`~markdown_vault_mcp.types.OutlinkInfo` indicates whether the target document is currently indexed.

Parameters:

| Name    | Type  | Description                                                   | Default                                                              |
| ------- | ----- | ------------------------------------------------------------- | -------------------------------------------------------------------- |
| `path`  | `str` | Relative path of the source document (e.g. "notes/topic.md"). | *required*                                                           |
| `limit` | \`int | None\`                                                        | Maximum number of results to return. None (default) means unlimited. |

Returns:

| Type                | Description                                                      |
| ------------------- | ---------------------------------------------------------------- |
| `list[OutlinkInfo]` | List of :class:~markdown_vault_mcp.types.OutlinkInfo objects for |
| `list[OutlinkInfo]` | each link originating from path.                                 |

Raises:

| Type                    | Description                                          |
| ----------------------- | ---------------------------------------------------- |
| `IndexUnavailableError` | If :meth:IndexFacet.build_index has not been called. |
| `DocumentNotFoundError` | If no document exists at the given path.             |

### `get_broken_links(*, folder=None)`

Return all links whose target does not exist in the vault.

Parameters:

| Name     | Type  | Description | Default                                                                                      |
| -------- | ----- | ----------- | -------------------------------------------------------------------------------------------- |
| `folder` | \`str | None\`      | If provided, restrict to source documents in this folder (exact match or sub-folder prefix). |

Returns:

| Type                   | Description                                                      |
| ---------------------- | ---------------------------------------------------------------- |
| `list[BrokenLinkInfo]` | List of :class:~markdown_vault_mcp.types.BrokenLinkInfo objects. |

### `get_orphan_notes()`

Return all documents with no inbound or outbound links.

A document is an orphan if it has zero outlinks and is not referenced by any other document's links.

Returns:

| Type             | Description                                                |
| ---------------- | ---------------------------------------------------------- |
| `list[NoteInfo]` | List of :class:~markdown_vault_mcp.types.NoteInfo objects, |
| `list[NoteInfo]` | ordered by path.                                           |

### `get_most_linked(*, limit=10)`

Return the documents with the most inbound links.

Parameters:

| Name    | Type  | Description                                      | Default |
| ------- | ----- | ------------------------------------------------ | ------- |
| `limit` | `int` | Maximum number of results to return. Default 10. | `10`    |

Returns:

| Type                   | Description                                                     |
| ---------------------- | --------------------------------------------------------------- |
| `list[MostLinkedNote]` | List of :class:~markdown_vault_mcp.types.MostLinkedNote ordered |
| `list[MostLinkedNote]` | by backlink_count descending.                                   |

### `get_connection_path(source, target, max_depth=10)`

Return the shortest undirected path between two notes.

Treats the link graph as undirected — a link in either direction counts as a connection. Uses BFS with a configurable depth cap.

Parameters:

| Name        | Type  | Description                                                       | Default    |
| ----------- | ----- | ----------------------------------------------------------------- | ---------- |
| `source`    | `str` | Vault-relative path of the starting note.                         | *required* |
| `target`    | `str` | Vault-relative path of the destination note.                      | *required* |
| `max_depth` | `int` | Maximum path length in edges. Clamped to [1, 10]. Defaults to 10. | `10`       |

Returns:

| Type        | Description |
| ----------- | ----------- |
| \`list[str] | None\`      |
| \`list[str] | None\`      |

Raises:

| Type                    | Description                                          |
| ----------------------- | ---------------------------------------------------- |
| `IndexUnavailableError` | If :meth:IndexFacet.build_index has not been called. |
| `DocumentNotFoundError` | If source or target is not found in the index.       |

### `get_neighborhood(path, *, depth=1, include_semantic=False, max_nodes=200)`

Return the link neighborhood of a note as a node/edge graph.

Breadth-first traversal from *path*: interior nodes (within *depth* hops) contribute their backlink/outlink edges and orphan grouping; boundary nodes appear with `backlink_count=0`. Explicit edges are deduplicated per `(source, target)`.

Parameters:

| Name               | Type   | Description                                                                                                                                                                    | Default    |
| ------------------ | ------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------- |
| `path`             | `str`  | Center note path.                                                                                                                                                              | *required* |
| `depth`            | `int`  | How many hops to traverse (default 1).                                                                                                                                         | `1`        |
| `include_semantic` | `bool` | When True, add "semantic" similarity edges for each node (requires embeddings; silently omitted when unavailable).                                                             | `False`    |
| `max_nodes`        | `int`  | Soft cap on returned node count. Traversal and any semantic expansion both stop once the cap is hit, setting :attr:GraphView.truncated. Bounds dense-vault depth=2 traversals. | `200`      |

Returns:

| Name | Type        | Description                                                    |
| ---- | ----------- | -------------------------------------------------------------- |
| `A`  | `GraphView` | class:~markdown_vault_mcp.types.GraphView.                     |
|      | `GraphView` | A closed path (#2602) gets what a path the index does not hold |
|      | `GraphView` | gets, without the index being asked about it (#2686).          |

Raises:

| Type                    | Description                                          |
| ----------------------- | ---------------------------------------------------- |
| `IndexUnavailableError` | If :meth:IndexFacet.build_index has not been called. |

### `get_hub_graph(*, limit=20)`

Return the most-linked notes and their inbound links as a graph.

Hub nodes come from :meth:`get_most_linked`; each hub's backlink sources join as `"note"` nodes with edges deduplicated per `(source, hub)`.

Parameters:

| Name    | Type  | Description                             | Default |
| ------- | ----- | --------------------------------------- | ------- |
| `limit` | `int` | Maximum number of hub notes to include. | `20`    |

Returns:

| Name | Type        | Description                                             |
| ---- | ----------- | ------------------------------------------------------- |
| `A`  | `GraphView` | class:~markdown_vault_mcp.types.GraphView (truncated is |
|      | `GraphView` | always False — hub views have no node cap).             |

## IndexFacet

Index build / reindex / embeddings (sync + async), readiness, and writer status.

## `IndexFacet(*, coordinator, index_mgr)`

Index build, readiness, writer-status, and embeddings-status operations.

Delegates 1:1 to the :class:`IndexWriteCoordinator` (build / readiness / writer status) and to :class:`IndexManager` (:meth:`IndexFacet.embeddings_status`).

Hold the collaborators the index operations delegate to.

Parameters:

| Name          | Type                    | Description                                                                                              | Default    |
| ------------- | ----------------------- | -------------------------------------------------------------------------------------------------------- | ---------- |
| `coordinator` | `IndexWriteCoordinator` | The shared :class:IndexWriteCoordinator owned by the root. Only its public operations are surfaced here. | *required* |
| `index_mgr`   | `IndexManager`          | The shared :class:IndexManager, queried by :meth:IndexFacet.embeddings_status.                           | *required* |

### `is_queryable()`

Return True when the FTS index is queryable (precondition snapshot).

A captured build error does NOT demote queryability: it is diagnostic state surfaced via :meth:`IndexFacet.get_index_status`, not a gate.

### `start_background_build_index()`

Schedule a build once on the shared writer, without an extra thread.

.. deprecated:: 1.28 Superseded by :meth:`IndexFacet.build_index_async`. Retained for legacy tests.

### `should_use_background_build()`

Return True iff the lifespan should route to the background build.

.. deprecated:: 1.28 Retained for legacy tests; the lifespan no longer branches on it.

### `is_drained()`

Return True iff the IndexWriter has no pending or in-flight work.

Reflects the moment of call only; pair with :meth:`IndexFacet.write_generation` to detect a complete write cycle inside a read window.

### `write_generation()`

Return the writer's monotonic completion counter.

Increments once per completed job. Pair with :meth:`IndexFacet.is_drained` to detect a write cycle inside a read window.

### `wait_for_drain(timeout=None)`

Block until :meth:`IndexFacet.is_drained`; `True` if drained, `False` on timeout.

### `get_index_status()`

Return a non-blocking fourteen-key snapshot of build + writer state.

Keys: `status` (`"queryable"` | `"building"` | `"failed"`), `offline_changes` (`"reconciled"` | `"reconciling"` | `"not_reconciled"`: whether a build or reindex in this process has compared the index with every file, #1542), `documents_indexed`, `documents_indexed_error`, `error`, `last_reindex_error`, `last_build_embeddings_error`, plus `queue_depth`, `in_flight`, `dirty_paths`, `dirty_embeddings`, `write_generation` merged from the writer, and `skipped_files` — a list of `{path, category, detail}` dicts for files dropped from the index for a surfaced deterministic reason (parse / encoding / missing-frontmatter / internal-error), read from tracker state (#775, #802), and `skipped_files_stale_since`: `None` while `skipped_files` is current, else the UTC ISO 8601 time an incremental refresh first failed to read or save it, or a build or reindex failed to save tracker state, until a build or reindex that read every folder saves tracker state (#2616, #2617). A captured build error appears in `error` as diagnostic context without demoting a `queryable` status; `documents_indexed_error` carries a SQLite read failure (`documents_indexed` stays `0`) (#583).

### `wait_until_queryable(timeout=None)`

Block until the FTS index is queryable, or raise.

A captured build error does NOT block here; it surfaces as `IndexUnavailableError(reason="build_failed")` and is also readable via :meth:`IndexFacet.get_index_status`. Library bucket-3/4 methods use the root's `_require_built` instead, which raises immediately.

Raises:

| Type                    | Description                                                                                                                                |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `IndexUnavailableError` | timeout expired (reason="timeout"), a build ran and failed (reason="build_failed"), or no build was ever scheduled (reason="never_built"). |

### `use_existing_index()`

Adopt a completed shared index for reads without scanning or writing.

Raises:

| Type                    | Description                                       |
| ----------------------- | ------------------------------------------------- |
| `IndexUnavailableError` | The writer is active or no complete build exists. |

### `build_index(*, force=False)`

Scan source_dir and build the FTS index.

A warm restart (a complete, populated index whose provenance still matches, `force=False`) is an O(1) no-op keyed on FTS state. An index that cannot be reused (changed provenance, or no completion sentinel) gets a full build that drops the rows its walk did not find (#1965). `force=True` drops and rebuilds unconditionally.

Returns:

| Type         | Description                                                             |
| ------------ | ----------------------------------------------------------------------- |
| `IndexStats` | class:~markdown_vault_mcp.types.IndexStats describing what was indexed. |

### `reindex()`

Incrementally update the index based on file changes.

Returns:

| Type            | Description                                                        |
| --------------- | ------------------------------------------------------------------ |
| `ReindexResult` | class:~markdown_vault_mcp.types.ReindexResult with counts applied. |

Raises:

| Type                    | Description                                          |
| ----------------------- | ---------------------------------------------------- |
| `IndexUnavailableError` | If :meth:IndexFacet.build_index has not been called. |

### `build_embeddings(*, force=False)`

Build the vector index from all chunks currently in the FTS index.

Parameters:

| Name    | Type   | Description                                                                  | Default |
| ------- | ------ | ---------------------------------------------------------------------------- | ------- |
| `force` | `bool` | If True, rebuild from scratch even if a vector index already exists on disk. | `False` |

Returns:

| Type  | Description                      |
| ----- | -------------------------------- |
| `int` | Total number of chunks embedded. |

Raises:

| Type                           | Description                                             |
| ------------------------------ | ------------------------------------------------------- |
| `IndexUnavailableError`        | If :meth:IndexFacet.build_index has not been called.    |
| `EmbeddingsNotConfiguredError` | If embedding_provider is unset (a ValueError subclass). |

### `build_index_async(*, force=False)`

Submit a full FTS index build and return the Future.

Caller may `.result()` to wait or fire-and-forget. Warm-restart short-circuit returns an already-resolved Future without queuing a job, mirroring :meth:`IndexFacet.build_index`. The Future includes the completion-marker write and readiness publication; failure in either fails the build. Pending work can be cancelled before execution begins.

Parameters:

| Name    | Type   | Description                                            | Default |
| ------- | ------ | ------------------------------------------------------ | ------- |
| `force` | `bool` | When True, drop and rebuild the index unconditionally. | `False` |

Returns:

| Type                 | Description                                               |
| -------------------- | --------------------------------------------------------- |
| `Future[IndexStats]` | concurrent.futures.Future carrying the :class:IndexStats. |

### `reindex_async()`

Submit an incremental FTS reindex and return the Future.

Does not require :meth:`IndexFacet.build_index` first — the writer's FIFO queue orders any earlier :class:`BuildIndex` before this job. Writer-thread failures are surfaced via :meth:`IndexFacet.get_index_status` (#561).

### `build_embeddings_async(*, force=False)`

Submit a vector index build and return the Future.

Does not require :meth:`IndexFacet.build_index` first — FIFO ordering runs any earlier :class:`BuildIndex` first. Writer-thread failures are surfaced via :meth:`IndexFacet.get_index_status` (#561).

### `embeddings_status()`

Return status information about the vector index.

Returns:

| Type             | Description                                                                       |
| ---------------- | --------------------------------------------------------------------------------- |
| `dict[str, Any]` | The status dict described by                                                      |
| `dict[str, Any]` | meth:~markdown_vault_mcp.managers.embeddings.EmbeddingsManager.embeddings_status. |

### `skipped_files()`

Return files dropped from the index for a surfaced reason (#775).

Delegates to :meth:`IndexManager.skipped_files`; also merged, as plain dicts, into :meth:`IndexFacet.get_index_status`'s `skipped_files` key.

Returns:

| Type                | Description                                                       |
| ------------------- | ----------------------------------------------------------------- |
| `list[SkippedFile]` | Path-sorted list of :class:~markdown_vault_mcp.types.SkippedFile. |
