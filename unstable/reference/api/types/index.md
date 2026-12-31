# Types

The existing `Vault` result types are importable from `markdown_vault_mcp.types`. Exact keyword query requests and results live in `markdown_vault_mcp.query_types`.

```
from markdown_vault_mcp.types import NoteContent, GroupedResult, SectionHit, NoteContext
```

## Document Types

## `NoteContent(path, title, folder, content, frontmatter, modified_at, etag=None, frontmatter_error=None)`

Full content of a document, returned by :meth:`~markdown_vault_mcp.facets.reader.ReaderFacet.read`.

Attributes:

| Name                | Type             | Description                                                                                                                                                                                       |
| ------------------- | ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`              | `str`            | Relative path from the vault root (e.g. Journal/note.md).                                                                                                                                         |
| `title`             | `str`            | Document title derived from the first H1 heading or filename.                                                                                                                                     |
| `folder`            | `str`            | Parent folder path (empty string for root-level documents).                                                                                                                                       |
| `content`           | `str`            | The note's raw file text, frontmatter block included. A caller rewriting this through write(body, frontmatter=...) takes the block off first, or the writer stacks a second one above it (#1391). |
| `frontmatter`       | `dict[str, Any]` | Parsed YAML frontmatter as a dict.                                                                                                                                                                |
| `modified_at`       | `float`          | Last-modified time as a Unix timestamp float.                                                                                                                                                     |
| `etag`              | \`str            | None\`                                                                                                                                                                                            |
| `frontmatter_error` | \`str            | None\`                                                                                                                                                                                            |

## `RevisionContent(path, historical_path, revision, content)`

A note's content at a git revision, returned by :meth:`~markdown_vault_mcp.facets.reader.ReaderFacet.read_revision`.

Deliberately carries neither `etag` nor `modified_at`: both describe the note as it is *now*, and an etag taken from a revision read and fed back as `if_match` would assert a read of the current file that the caller never made.

Attributes:

| Name              | Type  | Description                                                                                                                                                                                                                                                                                                                                                   |
| ----------------- | ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`            | `str` | Relative path the note has today — the one the caller asked for.                                                                                                                                                                                                                                                                                              |
| `historical_path` | `str` | Relative path the note carried at revision. Differs from path when the note has been renamed since.                                                                                                                                                                                                                                                           |
| `revision`        | `str` | The commit the content was read from.                                                                                                                                                                                                                                                                                                                         |
| `content`         | `str` | Raw markdown at that revision, frontmatter included — or, when a section was requested, just that section's body, matching what a section read of the note on disk returns. Either way this is the committed blob, so a repository with core.autocrlf or an eol attribute returns the normalised form rather than whatever line endings the file had on disk. |

## `FileEtag(path, size_bytes, modified_at, etag)`

A file's etag without its body, returned by :meth:`~markdown_vault_mcp.facets.reader.ReaderFacet.read_etag`.

Covers notes and allowed attachments alike, at any size: the read caps do not apply, because no bytes are returned.

Attributes:

| Name          | Type    | Description                                                                                                                                                                                                                             |
| ------------- | ------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`        | `str`   | Relative path from the vault root.                                                                                                                                                                                                      |
| `size_bytes`  | `int`   | File size in bytes.                                                                                                                                                                                                                     |
| `modified_at` | `float` | Last-modified time as a Unix timestamp float.                                                                                                                                                                                           |
| `etag`        | `str`   | Lowercase hex SHA-256 of the file's raw bytes, the same value a whole-file :meth:~markdown_vault_mcp.facets.reader.ReaderFacet.read or :meth:~markdown_vault_mcp.facets.reader.ReaderFacet.read_attachment returns and if_match checks. |

## `NoteInfo(path, title, folder, frontmatter, modified_at, kind='note', content_chars=0)`

Summary info for a document, returned by :meth:`~markdown_vault_mcp.facets.reader.ReaderFacet.list_documents`.

Attributes:

| Name            | Type             | Description                                                                                                                                                                                                                                                                              |
| --------------- | ---------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`          | `str`            | Relative path from the vault root.                                                                                                                                                                                                                                                       |
| `title`         | `str`            | Document title.                                                                                                                                                                                                                                                                          |
| `folder`        | `str`            | Parent folder path.                                                                                                                                                                                                                                                                      |
| `frontmatter`   | `dict[str, Any]` | Parsed YAML frontmatter.                                                                                                                                                                                                                                                                 |
| `modified_at`   | `float`          | Last-modified time as a Unix timestamp float.                                                                                                                                                                                                                                            |
| `kind`          | `str`            | Always "note" for markdown documents; distinguishes from :class:AttachmentInfo.                                                                                                                                                                                                          |
| `content_chars` | `int`            | Character count of the note body, frontmatter excluded, so a caller can budget batches without reading the note (#1039). 0 for a row indexed before this field existed, for rows from queries that select a narrower column set, and for a :class:ListedNote the index holds no row for. |

## `ParsedNote(path, frontmatter, title, chunks, content_hash, modified_at, links=list(), content_chars=0, headings=list(), citations=list(), frontmatter_error=None)`

A parsed markdown document with extracted structure.

Attributes:

| Name                | Type                 | Description                                                                                                                                                                                                                                                                                                                                                                          |
| ------------------- | -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `path`              | `str`                | Relative path from the vault root.                                                                                                                                                                                                                                                                                                                                                   |
| `frontmatter`       | `dict[str, Any]`     | Parsed YAML frontmatter as a dict.                                                                                                                                                                                                                                                                                                                                                   |
| `title`             | `str`                | Document title derived from the first H1 heading or filename.                                                                                                                                                                                                                                                                                                                        |
| `chunks`            | `list[Chunk]`        | Ordered list of content chunks split by heading.                                                                                                                                                                                                                                                                                                                                     |
| `content_hash`      | `str`                | SHA-256 hash of the raw file content for change detection.                                                                                                                                                                                                                                                                                                                           |
| `modified_at`       | `float`              | Last-modified time as a Unix timestamp float.                                                                                                                                                                                                                                                                                                                                        |
| `links`             | `list[LinkInfo]`     | All links extracted from the document body.                                                                                                                                                                                                                                                                                                                                          |
| `citations`         | `list[CitationEdge]` | Literal citation edges extracted from this note snapshot.                                                                                                                                                                                                                                                                                                                            |
| `content_chars`     | `int`                | Character count of the document body as parsed: frontmatter removed and surrounding whitespace normalised by the frontmatter parser, except that the first line keeps its indentation (:func:~markdown_vault_mcp.scanner.note_body, 2036). Measured before chunking, because chunk_overlap_words duplicates text across chunks and would inflate any count summed from :attr:chunks. |
| `headings`          | `list[TocEntry]`     | Every ATX heading in the body, in document order, as read(path, section=...) finds them. Kept apart from :attr:chunks because a chunk carries at most one heading and the chunker drops some (a short note, a heading with no body, a parent split at its sub-headings), so an outline read from chunks misses them (#2033).                                                         |
| `frontmatter_error` | \`str                | None\`                                                                                                                                                                                                                                                                                                                                                                               |

## `Chunk(heading, heading_level, content, start_line)`

A chunk of a document, typically a section under a heading.

Attributes:

| Name            | Type  | Description                                                |
| --------------- | ----- | ---------------------------------------------------------- |
| `heading`       | \`str | None\`                                                     |
| `heading_level` | `int` | Markdown heading level (1-6); 0 for intro chunks.          |
| `content`       | `str` | Plain text content of this chunk.                          |
| `start_line`    | `int` | 1-based line number where this chunk begins in the source. |

## Search & Link Types

## `SearchResult(path, title, folder, heading, content, score, search_type, frontmatter)`

A search result from :meth:`~markdown_vault_mcp.facets.reader.ReaderFacet.search`.

Attributes:

| Name          | Type                                       | Description                                                                                                                                                                                                                                                                                                           |
| ------------- | ------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`        | `str`                                      | Relative path of the document containing this chunk.                                                                                                                                                                                                                                                                  |
| `title`       | `str`                                      | Document title.                                                                                                                                                                                                                                                                                                       |
| `folder`      | `str`                                      | Parent folder path.                                                                                                                                                                                                                                                                                                   |
| `heading`     | \`str                                      | None\`                                                                                                                                                                                                                                                                                                                |
| `content`     | `str`                                      | Matched chunk text — a query-relevant snippet by default (approximately snippet_words words plus optional leading/trailing ellipsis markers, centred on matched terms). Pass snippet_words=0 to search for the full chunk verbatim, or recover the full chunk after seeing a snippet via read(path, section=heading). |
| `score`       | `float`                                    | Relevance score. Higher is better; not comparable across search types.                                                                                                                                                                                                                                                |
| `search_type` | `Literal['keyword', 'semantic', 'hybrid']` | "keyword" (BM25), "semantic" (cosine similarity), or "hybrid" (chunk appeared in both keyword and semantic channels).                                                                                                                                                                                                 |
| `frontmatter` | `dict[str, Any]`                           | Parsed YAML frontmatter of the parent document.                                                                                                                                                                                                                                                                       |

## `SectionHit(heading, content, score)`

One section's contribution to a :class:`GroupedResult`.

Attributes:

| Name      | Type    | Description                                                                                      |
| --------- | ------- | ------------------------------------------------------------------------------------------------ |
| `heading` | \`str   | None\`                                                                                           |
| `content` | `str`   | Matched snippet — query-relevant window by default, or full chunk if snippet_words=0 was passed. |
| `score`   | `float` | Chunk-level relevance score after length-downweight. Not comparable across search modes.         |

## `GroupedResult(path, title, folder, score, search_type, frontmatter, sections, frontmatter_error=None)`

A file-grouped search result.

Replaces the flat per-chunk :class:`SearchResult` across `search`, `get_similar`, and `get_context.similar`. See issue #469.

Attributes:

| Name                | Type                                       | Description                                                                                                                                                                                                                                                                                 |
| ------------------- | ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`              | `str`                                      | Relative path of the document.                                                                                                                                                                                                                                                              |
| `title`             | `str`                                      | Document title.                                                                                                                                                                                                                                                                             |
| `folder`            | `str`                                      | Parent folder path.                                                                                                                                                                                                                                                                         |
| `score`             | `float`                                    | File-level score = max(section.score for section in sections).                                                                                                                                                                                                                              |
| `search_type`       | `Literal['keyword', 'semantic', 'hybrid']` | "keyword", "semantic", or "hybrid".                                                                                                                                                                                                                                                         |
| `frontmatter`       | `dict[str, Any]`                           | Parsed YAML frontmatter.                                                                                                                                                                                                                                                                    |
| `sections`          | `list[SectionHit]`                         | Up to the per-file cap best-matching sections, sorted by (score DESC, start_line ASC, section_id ASC) so ties surface in document order — the section_id key gives a fully deterministic order even when chunks share a start_line (e.g. word-split fragments of one oversize source line). |
| `frontmatter_error` | \`str                                      | None\`                                                                                                                                                                                                                                                                                      |

## `FTSResult(path, title, folder, heading, content, score, chunk_count=1, start_line=0, section_id=0)`

A raw search result from the FTS5 index layer.

Attributes:

| Name          | Type    | Description                                                                                                                                                                                                                                                                                 |
| ------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`        | `str`   | Relative path of the document containing this chunk.                                                                                                                                                                                                                                        |
| `title`       | `str`   | Document title.                                                                                                                                                                                                                                                                             |
| `folder`      | `str`   | Parent folder path.                                                                                                                                                                                                                                                                         |
| `heading`     | \`str   | None\`                                                                                                                                                                                                                                                                                      |
| `content`     | `str`   | Matched chunk text — full chunk by default; truncated to a tokenizer-aware snippet when snippet_words is passed to the search call.                                                                                                                                                         |
| `score`       | `float` | BM25 relevance score (higher is better).                                                                                                                                                                                                                                                    |
| `chunk_count` | `int`   | Total number of chunks belonging to the parent document.                                                                                                                                                                                                                                    |
| `start_line`  | `int`   | Line number of the chunk's first line in the source document. Defaults to 0 for the document intro chunk and as a fallback when the underlying section row cannot be resolved.                                                                                                              |
| `section_id`  | `int`   | sections table rowid of the matched chunk, used as the final deterministic tie-break when chunks share both score and start_line (e.g. word-split fragments of one oversize source line). Defaults to 0 when the section row cannot be resolved (legacy index) or for non-keyword channels. |

## `BacklinkInfo(source_path, source_title, link_text, link_type, fragment=None, raw_target='')`

A document that links to a given path, returned by :meth:`~markdown_vault_mcp.facets.graph.GraphFacet.get_backlinks`.

Attributes:

| Name           | Type                                           | Description                                                                                    |
| -------------- | ---------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `source_path`  | `str`                                          | Relative path of the document containing the link.                                             |
| `source_title` | `str`                                          | Title of the linking document.                                                                 |
| `link_text`    | `str`                                          | Display text of the link.                                                                      |
| `link_type`    | `Literal['markdown', 'wikilink', 'reference']` | Link syntax: "markdown" ([text](path)), "wikilink" (\[[path]\]), or "reference" ([text][ref]). |
| `fragment`     | \`str                                          | None\`                                                                                         |
| `raw_target`   | `str`                                          | The unresolved link target exactly as written in the source.                                   |

## `OutlinkInfo(target_path, link_text, link_type, fragment=None, raw_target='', exists=False)`

A link from a document to another path, returned by :meth:`~markdown_vault_mcp.facets.graph.GraphFacet.get_outlinks`.

Attributes:

| Name          | Type                                           | Description                                          |
| ------------- | ---------------------------------------------- | ---------------------------------------------------- |
| `target_path` | `str`                                          | Resolved relative path of the link target.           |
| `link_text`   | `str`                                          | Display text of the link.                            |
| `link_type`   | `Literal['markdown', 'wikilink', 'reference']` | Link syntax: "markdown", "wikilink", or "reference". |
| `fragment`    | \`str                                          | None\`                                               |
| `raw_target`  | `str`                                          | The unresolved link target exactly as written.       |
| `exists`      | `bool`                                         | True if the target document exists in the vault.     |

## `BrokenLinkInfo(source_path, source_title, target_path, link_text, link_type, fragment=None, raw_target='')`

A link whose target does not exist, returned by :meth:`~markdown_vault_mcp.facets.graph.GraphFacet.get_broken_links`.

Attributes:

| Name           | Type                                           | Description                                                                                                      |
| -------------- | ---------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `source_path`  | `str`                                          | Relative path of the document containing the broken link.                                                        |
| `source_title` | `str`                                          | Title of the linking document.                                                                                   |
| `target_path`  | `str`                                          | Resolved path the link points to (does not exist); led by .. when it lies above the vault root (../x.md, #2416). |
| `link_text`    | `str`                                          | Display text of the link.                                                                                        |
| `link_type`    | `Literal['markdown', 'wikilink', 'reference']` | Link syntax: "markdown", "wikilink", or "reference".                                                             |
| `fragment`     | \`str                                          | None\`                                                                                                           |
| `raw_target`   | `str`                                          | The unresolved link target exactly as written.                                                                   |

## `LinkInfo(target_path, link_text, link_type, fragment=None, raw_target='')`

A link extracted from a markdown document.

Attributes:

| Name          | Type                                           | Description                                                                                    |
| ------------- | ---------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `target_path` | `str`                                          | Resolved relative path of the link target.                                                     |
| `link_text`   | `str`                                          | Display text of the link.                                                                      |
| `link_type`   | `Literal['markdown', 'wikilink', 'reference']` | Link syntax: "markdown" ([text](path)), "wikilink" (\[[path]\]), or "reference" ([text][ref]). |
| `fragment`    | \`str                                          | None\`                                                                                         |
| `raw_target`  | `str`                                          | The unresolved link target exactly as written in the source.                                   |

## `NoteContext(path, title, folder, frontmatter, modified_at, backlinks, outlinks, similar, folder_notes, tags, frontmatter_error=None)`

Consolidated context for a document, returned by :meth:`~markdown_vault_mcp.facets.reader.ReaderFacet.get_context`.

Attributes:

| Name                | Type                   | Description                                                                                                                                                    |
| ------------------- | ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`              | `str`                  | Relative path from the vault root.                                                                                                                             |
| `title`             | `str`                  | Document title.                                                                                                                                                |
| `folder`            | `str`                  | Parent folder path.                                                                                                                                            |
| `frontmatter`       | `dict[str, Any]`       | Parsed YAML frontmatter.                                                                                                                                       |
| `modified_at`       | `float`                | Last-modified time as a Unix timestamp float.                                                                                                                  |
| `backlinks`         | `list[BacklinkInfo]`   | Documents that link to this document.                                                                                                                          |
| `outlinks`          | `list[OutlinkInfo]`    | Links from this document with existence flags.                                                                                                                 |
| `similar`           | `list[GroupedResult]`  | Up to similar_limit semantically similar notes, field-collapsed. Each entry is a :class:GroupedResult with exactly one section (chunks_per_file=1 by default). |
| `folder_notes`      | `list[str]`            | Paths of other notes in the same folder (up to 20).                                                                                                            |
| `tags`              | `dict[str, list[str]]` | Tag values for each indexed frontmatter field.                                                                                                                 |
| `frontmatter_error` | \`str                  | None\`                                                                                                                                                         |

## `MostLinkedNote(path, title, folder, backlink_count)`

A document with its inbound backlink count, returned by :meth:`~markdown_vault_mcp.facets.graph.GraphFacet.get_most_linked`.

Attributes:

| Name             | Type  | Description                                                 |
| ---------------- | ----- | ----------------------------------------------------------- |
| `path`           | `str` | Relative path from the vault root.                          |
| `title`          | `str` | Document title.                                             |
| `folder`         | `str` | Parent folder path (empty string for root-level documents). |
| `backlink_count` | `int` | Number of other documents that link to this document.       |

## Operation Results

## `WriteResult(path, created, previous_revision=None, unresolved_links=None, missing_required_fields=None)`

Result of a write operation.

Attributes:

| Name                      | Type        | Description                                                   |
| ------------------------- | ----------- | ------------------------------------------------------------- |
| `path`                    | `str`       | Relative path of the document that was written.               |
| `created`                 | `bool`      | True if the document was newly created; False if overwritten. |
| `previous_revision`       | \`str       | None\`                                                        |
| `unresolved_links`        | \`list[str] | None\`                                                        |
| `missing_required_fields` | \`list[str] | None\`                                                        |

## `EditResult(path, replacements, match_type='exact', unresolved_links=None, missing_required_fields=None)`

Result of an edit operation.

Attributes:

| Name                      | Type        | Description                                                                                            |
| ------------------------- | ----------- | ------------------------------------------------------------------------------------------------------ |
| `path`                    | `str`       | Relative path of the document that was edited.                                                         |
| `replacements`            | `int`       | Number of text replacements made (always 1 for exact match).                                           |
| `match_type`              | `str`       | How the replacement was found: "exact" (verbatim match) or "normalized" (whitespace-normalised match). |
| `unresolved_links`        | \`list[str] | None\`                                                                                                 |
| `missing_required_fields` | \`list[str] | None\`                                                                                                 |

## `DeleteResult(path)`

Result of a delete operation.

Attributes:

| Name   | Type  | Description                                     |
| ------ | ----- | ----------------------------------------------- |
| `path` | `str` | Relative path of the document that was deleted. |

## `RenameResult(old_path, new_path, updated_links=0, hint=None, link_rewrites_since_etag=None)`

Result of a rename operation.

Attributes:

| Name                       | Type  | Description                                                                                                                                                           |
| -------------------------- | ----- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `old_path`                 | `str` | Original relative path.                                                                                                                                               |
| `new_path`                 | `str` | New relative path after the rename.                                                                                                                                   |
| `updated_links`            | `int` | Number of source documents whose links were actually rewritten. A source the rewrite left byte-identical is not counted, because it still names the old path (#1521). |
| `hint`                     | \`str | None\`                                                                                                                                                                |
| `link_rewrites_since_etag` | \`int | None\`                                                                                                                                                                |

## `IndexStats(documents_indexed, chunks_indexed, skipped, walk_complete=True, vault_root_empty=False)`

Statistics from :meth:`~markdown_vault_mcp.facets.index.IndexFacet.build_index`.

Attributes:

| Name                | Type   | Description                                                                                                                                                             |
| ------------------- | ------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `documents_indexed` | `int`  | Number of documents successfully indexed.                                                                                                                               |
| `chunks_indexed`    | `int`  | Total number of chunks indexed.                                                                                                                                         |
| `skipped`           | `int`  | Number of documents skipped due to parse errors.                                                                                                                        |
| `walk_complete`     | `bool` | False when a directory could not be read, so the scan may have missed notes; the keyword index records it, and no empty cold embedding build trusts that build (#1785). |
| `vault_root_empty`  | `bool` | The vault folder held no entries while the index held notes, as when its volume is not mounted, so the build changed nothing and every count is 0 (#1791).              |

## `ReindexResult(added, modified, deleted, unchanged, skipped=0, vault_root_empty=False, walk_complete=True)`

Result of :meth:`~markdown_vault_mcp.facets.index.IndexFacet.reindex`.

Attributes:

| Name               | Type   | Description                                                                                                                                                                                                             |
| ------------------ | ------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `added`            | `int`  | Documents added since the last index.                                                                                                                                                                                   |
| `modified`         | `int`  | Documents that changed since the last index.                                                                                                                                                                            |
| `deleted`          | `int`  | Documents removed since the last index.                                                                                                                                                                                 |
| `unchanged`        | `int`  | Documents with no changes.                                                                                                                                                                                              |
| `skipped`          | `int`  | Files present on disk that were deliberately not indexed (missing required frontmatter, matching an exclude pattern, or unparseable), whether newly skipped this scan or unchanged since they were last skipped (#665). |
| `vault_root_empty` | `bool` | The vault folder held no entries while the index held notes, as when its volume is not mounted, so the pass changed nothing and every count is 0 (#1791).                                                               |
| `walk_complete`    | `bool` | False when a directory could not be read, so the notes indexed under it were kept as they were (#1625).                                                                                                                 |

## `VaultStats(document_count, chunk_count, folder_count, semantic_search_available, indexed_frontmatter_fields=list(), attachment_extensions=list(), link_count=0, broken_link_count=0, orphan_count=0)`

Vault-wide statistics, returned by :meth:`~markdown_vault_mcp.facets.reader.ReaderFacet.stats`.

Attributes:

| Name                         | Type        | Description                                            |
| ---------------------------- | ----------- | ------------------------------------------------------ |
| `document_count`             | `int`       | Number of indexed markdown documents.                  |
| `chunk_count`                | `int`       | Total number of indexed sections (chunks).             |
| `folder_count`               | `int`       | Number of distinct folder paths.                       |
| `semantic_search_available`  | `bool`      | True if a vector index is loaded and ready.            |
| `indexed_frontmatter_fields` | `list[str]` | Frontmatter fields configured for tag indexing.        |
| `attachment_extensions`      | `list[str]` | File extensions recognised as attachments.             |
| `link_count`                 | `int`       | Total number of links extracted from all documents.    |
| `broken_link_count`          | `int`       | Number of links whose target does not exist.           |
| `orphan_count`               | `int`       | Number of documents with no inbound or outbound links. |

## `ChangeSet(added, modified, deleted, unchanged, skipped_unchanged=0, walk_complete=True)`

Documents that changed since the last index build.

Attributes:

| Name                | Type        | Description                                                                                                                                                         |
| ------------------- | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `added`             | `list[str]` | Paths of newly discovered documents.                                                                                                                                |
| `modified`          | `list[str]` | Paths of documents whose content changed.                                                                                                                           |
| `deleted`           | `list[str]` | Paths of documents that no longer exist on disk.                                                                                                                    |
| `unchanged`         | `int`       | Count of documents with no changes (not listed individually).                                                                                                       |
| `skipped_unchanged` | `int`       | Count of files previously recorded as skipped (never indexed) whose content has not changed since; they appear in no other bucket and need no re-evaluation (#665). |
| `walk_complete`     | `bool`      | False when a directory could not be read, so the notes indexed under it were kept as they were (#1625).                                                             |

## Attachment Types

## `AttachmentContent(path, mime_type, size_bytes, content_base64, modified_at, etag=None)`

Full content of an attachment, returned by :meth:`~markdown_vault_mcp.facets.reader.ReaderFacet.read_attachment` for non-.md files.

Attributes:

| Name             | Type    | Description                                   |
| ---------------- | ------- | --------------------------------------------- |
| `path`           | `str`   | Relative path from the vault root.            |
| `mime_type`      | \`str   | None\`                                        |
| `size_bytes`     | `int`   | File size in bytes.                           |
| `content_base64` | `str`   | Base64-encoded file content.                  |
| `modified_at`    | `float` | Last-modified time as a Unix timestamp float. |
| `etag`           | \`str   | None\`                                        |

## `AttachmentInfo(path, folder, mime_type, size_bytes, modified_at, kind='attachment')`

Summary info for an attachment, returned by :meth:`~markdown_vault_mcp.facets.reader.ReaderFacet.list_documents` when `include_attachments=True`.

Attributes:

| Name          | Type    | Description                                              |
| ------------- | ------- | -------------------------------------------------------- |
| `path`        | `str`   | Relative path from the vault root.                       |
| `folder`      | `str`   | Parent folder path.                                      |
| `mime_type`   | \`str   | None\`                                                   |
| `size_bytes`  | `int`   | File size in bytes.                                      |
| `modified_at` | `float` | Last-modified time as a Unix timestamp float.            |
| `kind`        | `str`   | Always "attachment"; distinguishes from :class:NoteInfo. |

## Git Types

Both types name a revision in `revision`, the value `reader.read_revision()` and `reader.get_diff(since_revision=...)` take as given. The 8.x names are listed under [Migrating from 8.x](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/api/git/#history-and-comparison-names).

## `HistoryEntry(revision, timestamp, author, message, paths_changed)`

A revision that changed a note or the vault, returned by :meth:`~markdown_vault_mcp.facets.reader.ReaderFacet.get_history`.

Attributes:

| Name            | Type        | Description                                                                                                                                                                                                                                                |
| --------------- | ----------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `revision`      | `str`       | The revision's identifier, opaque to the caller. Pass it as given to :meth:~markdown_vault_mcp.facets.reader.ReaderFacet.read_revision or as since_revision to :meth:~markdown_vault_mcp.facets.reader.ReaderFacet.get_diff.                               |
| `timestamp`     | `str`       | ISO 8601 timestamp of the revision.                                                                                                                                                                                                                        |
| `author`        | `str`       | Name and email of who recorded the revision.                                                                                                                                                                                                               |
| `message`       | `str`       | First line of the revision's message.                                                                                                                                                                                                                      |
| `paths_changed` | `list[str]` | Files the revision changed. Populated for vault-wide queries (path=None). Always empty for single-note queries, since the path is already determined by the query arguments — callers know which file the revision changed without needing it echoed back. |

## `RevisionDiff(revision, timestamp, message, diff)`

One revision's diff, returned by :meth:`~markdown_vault_mcp.facets.reader.ReaderFacet.get_diff` when `per_revision=True`.

Attributes:

| Name        | Type  | Description                                      |
| ----------- | ----- | ------------------------------------------------ |
| `revision`  | `str` | The revision's identifier, opaque to the caller. |
| `timestamp` | `str` | ISO 8601 timestamp of the revision.              |
| `message`   | `str` | First line of the revision's message.            |
| `diff`      | `str` | Unified diff text for the revision.              |

## Callbacks

**`WriteOperation`**

Type alias for the kind of write operation reported to callbacks. `WriteCallback` and the `op` argument below both reference it.

```
WriteOperation = Literal["write", "edit", "delete", "rename"]
```

**`WriteCallback`**

Type alias for the `on_write` callback passed to `Vault`. Called after each successful write operation.

```
WriteCallback = Callable[[Path, str, WriteOperation], None]
```

Arguments received by the callback:

| Argument  | Type             | Description                                                        |
| --------- | ---------------- | ------------------------------------------------------------------ |
| `path`    | `Path`           | Absolute path of the modified file                                 |
| `content` | `str`            | New file content (empty string for binary attachments and deletes) |
| `op`      | `WriteOperation` | Which write operation fired (see `WriteOperation` above)           |

A callback is any callable with those three parameters, and it opts into more by setting attributes on itself. Each attribute is optional, and a callback that sets none is called as the table shows, once per write.

| Attribute set to `True` | What the callback then receives                                                                                     |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `accepts_old_path`      | An `old_path` keyword on a rename: the path the file moved from                                                     |
| `accepts_principal`     | A `principal` keyword: the identity that made the write                                                             |
| `accepts_batch`         | One `on_write_batch(items, tool_name)` call for the writes of one tool call. The callback has to define that method |
| `accepts_primary_paths` | A `primary_paths` keyword on `on_write_batch`                                                                       |
| `accepts_written_bytes` | A `written_bytes` keyword on both calls, described below                                                            |

A store is different. A `VersionedStore` object declares all five names and `on_write_batch`, because the protocol requires them. See [Implementing a store](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/api/git/#implementing-a-store).

`content` is text, not the stored file: it is empty for an attachment, and a moved note's text is read back without its byte-order mark and carriage returns. A callback that needs the stored bytes sets `accepts_written_bytes = True` on itself. It then receives a `written_bytes` keyword on each call, and on `on_write_batch` a sequence with one entry per item. `None` means the write carries no bytes, so read the file if you need them. A delete and a move that did not change the file carry none. Neither does any write made while 64 MiB of bytes are already waiting for their callback. The `WrittenBytesAwareWriteCallback` and `WrittenBytesAwareBatchWriteCallback` protocols describe the two forms.

## Exact query types

## `NoteQuery(query='', scope='all', path=None, folder=None, pattern=None, filters=dict(), modified_after=None, modified_before=None, offset=0, limit=20, chunks_per_file=2, snippet_words=200, order='auto', pattern_mode='glob')`

One exhaustive keyword population with bounded page presentation.

Attributes:

| Name              | Type                | Description                                                    |
| ----------------- | ------------------- | -------------------------------------------------------------- |
| `query`           | `str`               | FTS5 expression; malformed syntax falls back to literal terms. |
| `scope`           | `QueryScope`        | Indexed all, metadata or body columns.                         |
| `path`            | \`str               | None\`                                                         |
| `folder`          | \`str               | None\`                                                         |
| `pattern`         | \`str               | None\`                                                         |
| `filters`         | `Mapping[str, str]` | AND equality predicates over configured indexed fields.        |
| `modified_after`  | \`str               | None\`                                                         |
| `modified_before` | \`str               | None\`                                                         |
| `offset`          | `int`               | Nonnegative live-view page offset.                             |
| `limit`           | `int`               | Page size,1-1000.                                              |
| `chunks_per_file` | `int`               | Maximum sections per body/all item, at least1.                 |
| `snippet_words`   | `int`               | Maximum excerpt words;0 returns the full section.              |
| `order`           | `QueryOrder`        | Internal storage ordering; not an MCP/CLI query parameter.     |
| `pattern_mode`    | `PatternMode`       | Internal literal lookup seam; not an MCP/CLI parameter.        |

## `NoteQueryPage(items, total, offset, limit, truncated)`

Distinct-note page and exact population size from one backend read view.

## `NoteQueryItem`

Bases: `TypedDict`

Note metadata; body/all projections additionally supply sections.

## `NoteSection`

Bases: `TypedDict`

A bounded physical indexed section with its keyword score.

## `NoteCount(total)`

Exact distinct-note population size, independent of presentation limits.

## `NoteGrouping(by, field='tags', limit=50)`

Bucket projection; limit bounds output buckets, never input notes.

Attributes:

| Name    | Type                                | Description                                          |
| ------- | ----------------------------------- | ---------------------------------------------------- |
| `by`    | `Literal['folder', 'tag', 'month']` | Folder, indexed tag value or UTC modification month. |
| `field` | `str`                               | Configured indexed field for tag grouping.           |
| `limit` | `int`                               | Maximum output buckets,1-1000.                       |

## `NoteAggregate(total, buckets, missing, truncated)`

Buckets over the full population; multi-value bucket sums may exceed total.

## `NoteBucket`

Bases: `TypedDict`

Distinct-note count for one value; null represents missing tags.

## Path discovery types

## `PathQuery(query, folder=None, filters=dict(), fuzzy=False, limit=100)`

Indexed path discovery with optional bounded ASCII approximation.

Attributes:

| Name      | Type                | Description                                                  |
| --------- | ------------------- | ------------------------------------------------------------ |
| `query`   | `str`               | Nonblank literal path text, at most 256 Unicode codepoints.  |
| `folder`  | \`str               | None\`                                                       |
| `filters` | `Mapping[str, str]` | AND equality over configured indexed frontmatter fields.     |
| `fuzzy`   | `bool`              | Evaluate eligible ASCII tokens at Levenshtein distance \<=1. |
| `limit`   | `int`               | Maximum returned metadata items, 1-1000.                     |

## `PathSearchResult(items, coverage, reasons, truncated)`

Metadata matches; approximate coverage is independent of output truncation.

Attributes:

| Name        | Type                  | Description                                                       |
| ----------- | --------------------- | ----------------------------------------------------------------- |
| `items`     | `list[NoteQueryItem]` | Exact, folded prefix, folded substring, then approximate matches. |
| `coverage`  | `PathCoverage`        | Whether the optional approximate population was evaluated.        |
| `reasons`   | `list[PathReason]`    | Stable reasons for limited or not-run coverage.                   |
| `truncated` | `bool`                | More known matches exist than fit the output limit.               |
