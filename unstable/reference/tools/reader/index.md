# Reader

## `search`

**Search Vault.** Read-only. Idempotent.

Search notes by keyword and meaning; returns notes ranked by score, each with its best-matching sections as snippets.

Use `list_documents` for a complete listing and read for a path you already know.

**Parameters**

| Name                      | Type                                    | Default  | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| ------------------------- | --------------------------------------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `query`                   | `string`                                | required | Words to match or a natural-language question.                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `limit`                   | `integer`                               | `10`     | Maximum notes to return (default 10).                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `mode`                    | `keyword \| semantic \| hybrid \| null` | `null`   | Omit for the best mode this vault serves. `"keyword"` suits exact terms, operators and filenames; `"semantic"` matches meaning only; `"hybrid"` combines both. `"semantic"` and `"hybrid"` need `semantic_search_available` from stats.                                                                                                                                                                                                                                                        |
| `folder`                  | `string \| null`                        | `null`   | Only notes under this folder, a value from `list_folders`; `""` for top-level notes only.                                                                                                                                                                                                                                                                                                                                                                                                      |
| `filters`                 | `object \| null`                        | `null`   | Frontmatter values to match, all of them, such as `{"tags": "pacing"}`; keys come from `indexed_frontmatter_fields` in stats, and a list field matches when it holds the value. On an OKF bundle, status (draft, stable or deprecated; stable includes notes with none), stale (`"true"` or `"false"`) and `trust_tier` (unverified, machine-confirmed or human-reviewed) filter too, and `{"type": null}` matches notes with no type, the `untyped_count` of stats, never index.md or log.md. |
| `chunks_per_file`         | `integer \| null`                       | `null`   | Maximum sections per note, at least 1; omit for the server default.                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `snippet_words`           | `integer \| null`                       | `null`   | Snippet width in words; omit for the server default, 0 for whole sections. read with section set to a result's heading returns that whole section.                                                                                                                                                                                                                                                                                                                                             |
| `wait_for_pending_writes` | `boolean`                               | `false`  | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false.                                                                                                                                                                                                                                                                                                                                                                         |

**Returns**

List of result dicts ranked by file relevance. Each contains:

- path (str): Relative path of the document.
- title (str): Document title.
- folder (str): Parent folder path.
- score (float): File-level score = max(section.score). Higher is a better match. BM25 (keyword) or cosine (semantic/ hybrid); not comparable across modes.
- `search_type` (str): `"keyword"`, `"semantic"`, or `"hybrid"`.
- frontmatter (dict): Parsed YAML frontmatter of the document.
- `frontmatter_error` (str | None): Why the frontmatter could not be read, as read gives it; frontmatter is then empty. Null for any other note. Such a hit has no `okf` dict.
- okf (dict, optional): OKF read annotation: present only when the vault is an active OKF bundle. Carries `type` (when declared), `status` (defaults to `"stable"`), `stale` (bool, `stale_after` reached or unparseable), `trust_tier` (`"unverified"` / `"machine-confirmed"` / `"human-reviewed"`, classifying recorded metadata rather than applicability to current content), `freshness`, `review`, `review_applicability`, `attribution` (`sources` in the shape of `review`), `generation` (`generated` as `{state, basis}`), `sources_count` (when the note cites sources), and, on a deprecated note, `superseded_by` (its replacement's vault path, or null).
- sections (list[dict]): Up to `chunks_per_file` best-matching sections, each with:
- heading (str | None): Section heading or null for intro.
- content (str): Matched snippet (or full chunk if `snippet_words`=0). Call read(path, section=heading) for the full section text.
- score (float): Chunk-level score for this section.

On an active OKF bundle, ranking demotes deprecated notes, stale notes less, and the reserved index.md and log.md below real notes.

An empty query returns an empty list in semantic and hybrid mode.

Index freshness rides in the response's `_meta.index_stale` field: True when the IndexWriter was non-idle, a write completed inside the read window, or `wait_for_pending_writes` timed out; False otherwise.

**Outcomes and errors**

- EmbeddingsNotConfiguredError: If mode is `"semantic"` or `"hybrid"` and no embedding provider is configured (a `ValueError` subclass).
- InvalidRequestError: If `chunks_per_file` is below 1.

Find craft notes on a topic, two sections per note:

```
{"query": "character development techniques", "limit": 5, "filters": {"tags": "craft"}}
```

To read a hit in full, pass its path and a section heading to `read`: `read(path=hit["path"], section=hit["sections"][0]["heading"])`.

## `read`

**Read Note.** Read-only. Idempotent.

Return a note's text, frontmatter and etag, or an attachment's bytes as base64.

Look paths up with search or `list_documents` first rather than guessing them.

**Parameters**

| Name              | Type             | Default  | Description                                                                                                                                                                                                                               |
| ----------------- | ---------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`            | `string`         | required | Path in the vault, such as `"Journal/note.md"` or `"assets/diagram.pdf"`; case-sensitive.                                                                                                                                                 |
| `section`         | `string \| null` | `null`   | A heading, such as the heading field of a search result; returns that section and its sub-sections instead of the whole note. Notes only.                                                                                                 |
| `revision`        | `string \| null` | `null`   | A revision from `get_history` or a write result's `previous_revision`; returns the note as it stood then, without an etag. Pass path as the note is named today. To restore that text, write it with the etag of a read without revision. |
| `include_content` | `boolean`        | `true`   | False returns only path, `size_bytes`, `modified_at` and etag, the SHA-256 of the whole file's raw bytes, at any file size.                                                                                                               |

**Returns**

For .md: dict with path, title, folder, content (the full raw file including frontmatter, or the section text when section= is given), frontmatter (dict: empty {} when section= is provided; call read(path) without section= to get the full document's frontmatter), `modified_at` (Unix timestamp), etag (SHA-256 hex str or null), and `frontmatter_error` (str or null): why the note's frontmatter block could not be read, such as `"line 2: mapping values are not allowed in this context"`. content then still holds the whole file, block included, frontmatter is empty, and there is no 'okf' dict. On an active OKF bundle, whole-document reads also carry an 'okf' dict (type, status, stale, `trust_tier` for recorded review metadata, freshness, review, `review_applicability`, recorded, the note's 'sources' list when present, and on a deprecated note `superseded_by`: its replacement's vault path, or null). `review_applicability`.state is "unknown" when verified has entries or is malformed (no snapshot binding) and "none" when it is absent, null, empty or an empty list. attribution reports `sources` in the shape of review, and generation reports `generated` as {state, basis}, judged like a verified entry (recorded actor; `at` a date or an offset date-time). Section reads omit the annotation because they carry no frontmatter to derive it from. For attachments: dict with path, `mime_type` (str or null), `size_bytes` (int), `content_base64` (str), `modified_at` (Unix timestamp), etag (SHA-256 hex str or null). The 'etag' value is the lowercase hex SHA-256 of the file's raw bytes, frontmatter and any byte-order mark included, so it is not a hash of 'content'. It can be passed as '`if_match`' to write, edit, delete, or rename to guard against concurrent modifications. With `include_content`=False: dict with path, `size_bytes`, `modified_at` and etag, the same etag a whole-file read returns, for notes and attachments of any size. Neither read size limit applies; the server hashes the whole file and returns none of it. With revision=: dict with path, `historical_path` (the name the note carried at that revision), revision, and content: the whole raw file, or just one section's body when section= is also given. No etag and no `modified_at` (both describe the note as it is now), and no 'okf' block for the same reason.

**Outcomes and errors**

- ValueError: If no file exists at the given path, the extension is not in the attachment allowlist, the file exceeds `MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB`, or the requested section heading is not found. A whole note over the size limit this server returns in one read (`MARKDOWN_VAULT_MCP_MAX_NOTE_READ_BYTES`) is refused; read it by `section`. With `revision`: if the vault keeps no history or the revision is unusable; if the path is an attachment; or if the history does not show the note existing at that revision (a name later reused by a different note is refused rather than answered with the other note's content). With `include_content=False`: if `section` or `revision` is also given.
- DocumentUnreadableError: If the file cannot be read or decoded, it is stored in Git LFS at that revision, or section= is given with revision= and the note's frontmatter there does not parse.

Read a note:

```
{"path": "Journal/note.md"}
```

returns

```
{
  "path": "Journal/note.md",
  "title": "My Note",
  "folder": "Journal",
  "content": "---\ntitle: My Note\ntags: [journal]\n---\n\nThe note body.\n",
  "frontmatter": {"title": "My Note", "tags": ["journal"]},
  "modified_at": 1791052994.65,
  "etag": "1f196a744076635e77bc55e674dcdd69a29d9d32614c516a51ced986a51aaebe",
  "frontmatter_error": null
}
```

`content` is the raw file, frontmatter included. Pass `etag` as `if_match` to `write`, `edit`, `delete` or `rename` to change the note you read.

When the server cannot read the note's frontmatter, `frontmatter_error` says why and `frontmatter` is empty. `content` still has the whole file. Correct the block with `edit`, and the next read has its properties.

Get a file's etag without its body, for a note or an attachment of any size:

```
{"path": "assets/recording.mp4", "include_content": false}
```

returns

```
{
  "path": "assets/recording.mp4",
  "size_bytes": 734003200,
  "modified_at": 1791052994.65,
  "etag": "9f2c3b0e8a1d4f5e6c7b8a9d0e1f2a3b4c5d6e7f8091a2b3c4d5e6f708192a3b"
}
```

`etag` is the lowercase hex SHA-256 of the file's raw bytes, the value a whole-file read returns. Compare it with a digest you stored earlier to tell whether the file changed. Neither read size limit applies to this call, because none of the file comes back. The server hashes it in fixed-size chunks, so its memory use stays flat, but it reads the whole file each time: a large file costs a full read on the server.

## `inspect_citations`

**Inspect Note Citations.** Read-only. Idempotent.

Join a note's literal footnote labels to its source records.

Use this for attribution in one known note, not navigation or evidence verification. Reports unmatched labels and duplicate-ID ambiguity without opening source resources; syntax coverage is limited and reported.

**Parameters**

| Name   | Type     | Default  | Description                                                         |
| ------ | -------- | -------- | ------------------------------------------------------------------- |
| `path` | `string` | required | Exact case-sensitive .md note path from search or `list_documents`. |

**Returns**

Literal sources, citation IDs with occurrence counts and zero-based source indices, source-shape issues, duplicate IDs, and indices of source entries without IDs. Matched means one exact ID, not that the source supports a claim. Unmatched labels may be ordinary footnotes. The scope and syntax fields describe coverage. `returned_text_sha256` hashes the LF-normalized returned text encoded as UTF-8; it is not a raw-file etag, a portable identity or a value to use for `if_match`.

Inspect one known note: `inspect_citations(path="research/note.md")`. For `Claim[^handbook]` and `sources: [{id: handbook, resource: team handbook}]`, the result reports `matched` with `source_indices: [0]`. The match records an exact ID join. Source support remains unchecked. See [syntax coverage](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/okf/#syntax-coverage).

## `find_citing_notes`

**Find Citing Notes.** Read-only. Idempotent.

Find the notes whose footnote labels cite an exact source resource.

Use `inspect_citations` for the sources one known note cites. The resource matches exactly, with no URL normalization; plain body links do not count.

**Parameters**

| Name                      | Type      | Default  | Description                                                                                                            |
| ------------------------- | --------- | -------- | ---------------------------------------------------------------------------------------------------------------------- |
| `resource`                | `string`  | required | Exact resource string of a source record in a note's sources.                                                          |
| `wait_for_pending_writes` | `boolean` | `false`  | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false. |

**Returns**

Citing notes with their titles, labels and occurrence counts; diagnostics for unmatched, ambiguous and invalid-resource labels in notes that declare the resource; `unconverted_notes`, the count of indexed notes not yet re-read under the current citation rules and so left out until a forced reindex; complete, false when a folder, or a note outside the index that declares the resource, was unreadable; and the syntax and scope fields describing coverage. A matched label is attribution, not evidence that the source supports a claim.

## `list_documents`

**List Documents.** Read-only. Idempotent.

List notes, and optionally attachments, with path, title and frontmatter but no body text.

Use search to find notes by what they say.

**Parameters**

| Name                      | Type             | Default | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ------------------------- | ---------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `folder`                  | `string \| null` | `null`  | Only notes in this folder and its sub-folders, such as `"Journal"`; `""` for top-level notes only; omit for the whole vault.                                                                                                                                                                                                                                                                                                                                                    |
| `pattern`                 | `string \| null` | `null`  | Glob matched against paths, such as `"Journal/*.md"` or `"**/*meeting*.md"`.                                                                                                                                                                                                                                                                                                                                                                                                    |
| `include_attachments`     | `boolean`        | `false` | Also list non-note files, marked kind=`"attachment"` with their `mime_type`. Default false.                                                                                                                                                                                                                                                                                                                                                                                     |
| `filters`                 | `object \| null` | `null`  | Frontmatter values to match, all of them, such as `{"tags": "craft"}`; any key works, a list field matches when it holds the value, and attachments never match. On an OKF bundle, status (draft, stable or deprecated; stable includes notes with none), stale (`"true"` or `"false"`) and `trust_tier` (unverified, machine-confirmed or human-reviewed) filter too, and `{"type": null}` matches notes with no type, the `untyped_count` of stats, never index.md or log.md. |
| `wait_for_pending_writes` | `boolean`        | `false` | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false.                                                                                                                                                                                                                                                                                                                                                          |

**Returns**

List of info dicts. Every entry has a 'kind' field. Notes: path, title, folder, frontmatter, `modified_at`, kind=`"note"`, `content_chars` (int): body length in characters, frontmatter excluded; 0 for a note indexed before the field existed or not indexed at all, and state: `"searchable"` when search can return the note, `"malformed"` when it can but the note's frontmatter does not parse, so its whole text is searched and it has no properties, otherwise why not: `"unreadable"` (not readable as text), `"not_indexed"` (not taken into the index yet), `"not_admitted"` (missing a frontmatter field the vault requires for search) or `"unavailable"` (the vault's storage could not be read where the note was). A `"searchable"` note carries the title and frontmatter the index holds, and an `"unavailable"` one those it last held. A `"not_indexed"` or `"not_admitted"` note carries the frontmatter read from its file and the title search will give it, and filters match it like any note. A note whose frontmatter does not parse has empty frontmatter and matches no filter, whatever its state. The same holds for an `"unreadable"` note, titled by its file name. Attachments (when `include_attachments`=True): path, folder, `mime_type`, `size_bytes`, `modified_at`, kind=`"attachment"`. Body content is not included in either case.

Index freshness rides in the response's `_meta.index_stale` field: True when the IndexWriter was non-idle, a write completed inside the read window, or `wait_for_pending_writes` timed out; False otherwise.

Stale notes on an OKF bundle, for a triage pass:

```
{"folder": "Playbooks", "filters": {"stale": "true"}}
```

## `list_folders`

**List Folders.** Read-only. Idempotent.

List every folder that holds notes; `""` stands for the top level.

Pass one as the folder argument of search, `list_documents` and the other folder-scoped tools.

**Parameters**

| Name                      | Type      | Default | Description                                                                                                            |
| ------------------------- | --------- | ------- | ---------------------------------------------------------------------------------------------------------------------- |
| `wait_for_pending_writes` | `boolean` | `false` | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false. |

**Returns**

Sorted list of folder paths, such as `["", "Journal", "Projects"]`. Pass any of these as the 'folder' argument to 'search' or '`list_documents`'.

Index freshness rides in the response's `_meta.index_stale` field: True when the IndexWriter was non-idle, a write completed inside the read window, or `wait_for_pending_writes` timed out; False otherwise.

## `list_tags`

**List Tags.** Read-only. Idempotent.

List the distinct values one indexed frontmatter field takes across the vault.

Use the values in the filters argument of search.

**Parameters**

| Name                      | Type      | Default  | Description                                                                                                            |
| ------------------------- | --------- | -------- | ---------------------------------------------------------------------------------------------------------------------- |
| `field`                   | `string`  | `"tags"` | A field from `indexed_frontmatter_fields` in stats (default `"tags"`).                                                 |
| `wait_for_pending_writes` | `boolean` | `false`  | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false. |

**Returns**

Sorted list of distinct string values, such as `["craft", "pacing", "worldbuilding"]`. Use these as values in the 'filters' dict when calling 'search'.

Index freshness rides in the response's `_meta.index_stale` field: True when the IndexWriter was non-idle, a write completed inside the read window, or `wait_for_pending_writes` timed out; False otherwise.

**Outcomes and errors**

- InvalidRequestError: If field is not an indexed frontmatter field; the message names the fields that are indexed.

## `stats`

**Vault Stats.** Read-only. Idempotent.

Report the vault's size, link health and capabilities: the search modes it serves and the frontmatter fields search can filter on. Also reports known problems recording changes or exchanging them with other copies of the vault, and when this copy last held all they had published. Neither confirms that the copies agree now, and an old time is not a fault by itself.

**Parameters**

| Name                      | Type      | Default | Description                                                                                                            |
| ------------------------- | --------- | ------- | ---------------------------------------------------------------------------------------------------------------------- |
| `wait_for_pending_writes` | `boolean` | `false` | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false. |

**Returns**

Dict with the following fields:

- `document_count` (int): Total number of indexed documents.
- `chunk_count` (int): Total number of indexed text chunks.
- `folder_count` (int): Total number of folders containing documents.
- `semantic_search_available` (bool): True if mode=`"semantic"` or mode=`"hybrid"` can be used in 'search'.
- `indexed_frontmatter_fields` (list[str]): Field names usable as 'filters' in 'search' and as 'field' in '`list_tags`'.
- `attachment_extensions` (list[str]): Allowed non-.md extensions, or `["*"]` when any extension is allowed.
- `link_count` (int): Total number of indexed links. 0 may mean no links exist or link tracking not yet built (call 'reindex').
- `broken_link_count` (int): Links pointing to missing documents. Call '`get_broken_links`' if non-zero.
- `orphan_count` (int): Notes with no inbound or outbound links. Call '`get_orphan_notes`' if non-zero.
- `last_synchronized` (str or null, optional): When this copy last held everything its other copies had published, in UTC (ISO 8601). It stands still while they cannot be reached. A vault that synchronizes only when it is notified of a change has an old time whenever nobody else writes. Changes of this copy that are not published do not affect it. Null until the vault has synchronized since the server started; absent on a vault that does not synchronize.
- remote (dict, optional): Present while the server knows of a problem recording this vault's changes or exchanging them with other copies of it. Carries state, reason, since and detail, a sentence to act on. Absent means no problem is known, not that the copies agree.
- okf (dict): OKF (Open Knowledge Format) state. Its capabilities entry is always present: `read_semantics` says whether the vault is read as an OKF bundle, and stamp, `maintain_index`, `maintain_log` and verify each carry configured, effective and a reason (active, `okf_mode_off`, `not_granted`, `verify_off`, `read_only` or `no_designation`); `maintain_index` also lists its `generated_indexes` patterns. `config://vault` carries the same report. While read semantics are active the section also carries mode, `declared_version`, a per-`type` histogram plus `untyped_count`, status and recorded-review trust-tier breakdowns, and `stale_count`. These counts cover indexed notes. '`okf_validate`' also audits retrieval-excluded files. The classifications do not establish review applicability to current content. The reserved `index.md` / `log.md` files are counted apart as `reserved_count`. `write_configured` and `write_effective`, kept for compatibility, repeat the stamp entry.

Index freshness rides in the response's `_meta.index_stale` field: True when the IndexWriter was non-idle, a write completed inside the read window, or `wait_for_pending_writes` timed out; False otherwise.

```
{"document_count": 42, "chunk_count": 156, "folder_count": 5, "semantic_search_available": true,
 "indexed_frontmatter_fields": ["tags", "cluster"], "attachment_extensions": ["pdf", "png", "jpg"],
 "link_count": 310, "broken_link_count": 3, "orphan_count": 7}
```

## `get_similar`

**Similar Notes.** Read-only. Idempotent.

Find the notes closest in meaning to a given note; returns them ranked by similarity with their closest sections, the note itself excluded.

Needs `semantic_search_available` from stats. A note whose embeddings are not built yet has no similar notes.

**Parameters**

| Name                      | Type              | Default  | Description                                                                                                                                                                                                                                                      |
| ------------------------- | ----------------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path`                    | `string`          | required | Path of the note to compare against, such as `"notes/topic.md"`; case-sensitive.                                                                                                                                                                                 |
| `limit`                   | `integer`         | `10`     | Maximum notes to return (default 10).                                                                                                                                                                                                                            |
| `chunks_per_file`         | `integer \| null` | `null`   | Maximum sections per note, at least 1; omit for the server default.                                                                                                                                                                                              |
| `folder`                  | `string \| null`  | `null`   | Only notes in this folder or below, such as `"3-Resources"`; `""` for top-level notes only.                                                                                                                                                                      |
| `filters`                 | `object \| null`  | `null`   | Frontmatter values to match, all of them, such as `{"type": "resource"}`; any key works and a list field matches when it holds the value. On an OKF bundle, status (stable includes notes with none), stale (`"true"` or `"false"`) and `trust_tier` filter too. |
| `wait_for_pending_writes` | `boolean`         | `false`  | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false.                                                                                                                                           |

**Returns**

List of result dicts ranked by file similarity. Each contains:

- path (str): Relative path of the similar document.
- title (str): Document title.
- folder (str): Parent folder path.
- score (float): File-level cosine similarity (max of section scores), 0.0-1.0; higher = more similar.
- `search_type` (str): Always `"semantic"`.
- frontmatter (dict): Parsed YAML frontmatter.
- `frontmatter_error` (str | None): Why the frontmatter could not be read, as read gives it; frontmatter is then empty. Null for any other note.
- sections (list[dict]): Up to `chunks_per_file` best-matching sections, each with:
- heading (str | None): Section heading or null for intro.
- content (str): Matched chunk text.
- score (float): Chunk-level score for this section.

Index freshness is reported out-of-band in the response's `_meta.index_stale` field: True when the IndexWriter had pending or in-flight work at any of three observation points (`wait_for_pending_writes` timing out, a write completing inside the read window, or non-idle at response time), False otherwise.

**Outcomes and errors**

- DocumentNotFoundError: If no document exists at the given path.
- EmbeddingsNotConfiguredError: If the vault has no embeddings.
- InvalidRequestError: If `chunks_per_file` is below 1.
- ToolError: If the index is busy or still building; retry shortly.
- IndexUnavailableError: If the index build failed or the index is broken; `get_index_status` reports the error.

```
{"path": "3-Resources/okf.md", "folder": "3-Resources", "filters": {"type": "resource"}, "chunks_per_file": 1}
```

## `get_toc`

**Table of Contents.** Read-only. Idempotent.

Return the heading outline of a note, or of every note under a folder.

For a note: a list of {heading, level}, the title first as level 1. For a folder: {path, notes, truncated}, each note with its path, title and headings.

**Parameters**

| Name                      | Type              | Default  | Description                                                                                                            |
| ------------------------- | ----------------- | -------- | ---------------------------------------------------------------------------------------------------------------------- |
| `path`                    | `string`          | required | A note path ending in .md, such as `"a/b.md"`, or a folder, such as `"a/b"`.                                           |
| `max_level`               | `integer \| null` | `null`   | Deepest heading level to keep, such as 2 for H1 and H2; omit for all. The title always stays.                          |
| `max_notes`               | `integer`         | `200`    | Folders only: notes to include, first by path (default 200); truncated is true when more exist.                        |
| `wait_for_pending_writes` | `boolean`         | `false`  | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false. |

**Returns**

Note mode: list of {heading (str), level (int)}. Folder mode: {path (str), notes (list\[{path, title, headings, `content_chars`}\]), truncated (bool)}. Empty/nonexistent folder → empty 'notes'. Each note's `content_chars` (int) is its body length in characters, frontmatter excluded; 0 for a note indexed before the field existed.

Index freshness is reported out-of-band in '\_meta.`index_stale`'.

**Outcomes and errors**

- ValueError: Note path with no document; invalid folder path.
- ToolError: If the index is busy or still building; retry shortly.
- IndexUnavailableError: If the index build failed or the index is broken; `get_index_status` reports the error.

```
{"path": "1-Projects/export", "max_level": 2, "max_notes": 50}
```

returns

```
{"path": "1-Projects/export", "notes": [{"path": "1-Projects/export/plan.md", "title": "Plan", "headings": [{"heading": "Plan", "level": 1}, {"heading": "Scope", "level": 2}], "content_chars": 4120}], "truncated": false}
```

## `get_recent`

**Recent Notes.** Read-only. Idempotent.

List the most recently modified notes, newest first.

Use it to pick up recent activity without a search query.

**Parameters**

| Name                      | Type             | Default | Description                                                                                                                  |
| ------------------------- | ---------------- | ------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `limit`                   | `integer`        | `20`    | Maximum notes to return (default 20).                                                                                        |
| `folder`                  | `string \| null` | `null`  | Only notes in this folder and its sub-folders, such as `"Journal"`; `""` for top-level notes only; omit for the whole vault. |
| `wait_for_pending_writes` | `boolean`        | `false` | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false.       |

**Returns**

One dict per note, each with: path, title, folder, frontmatter, `modified_at` (Unix timestamp), kind (`"note"`), and `content_chars` (int): body length in characters, frontmatter excluded; 0 for a note indexed before the field existed.

Index freshness rides in the response's `_meta.index_stale` field: True when the IndexWriter was non-idle, a write completed inside the read window, or `wait_for_pending_writes` timed out; False otherwise.

## `get_context`

**Note Context.** Read-only. Idempotent.

Return a note's metadata, backlinks, outlinks, similar notes, folder neighbours, indexed tags and applicable conventions in one call.

Use it instead of `get_backlinks`, `get_outlinks` and `get_similar` when you need more than one of them.

**Parameters**

| Name                      | Type      | Default  | Description                                                                                                               |
| ------------------------- | --------- | -------- | ------------------------------------------------------------------------------------------------------------------------- |
| `path`                    | `string`  | required | Path of the note, such as `"notes/topic.md"`; case-sensitive.                                                             |
| `similar_limit`           | `integer` | `5`      | Maximum similar notes (default 5); 0 skips them, which suits a vault where stats shows `semantic_search_available` false. |
| `link_limit`              | `integer` | `10`     | Maximum backlinks, and separately outlinks (default 10).                                                                  |
| `wait_for_pending_writes` | `boolean` | `false`  | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false.    |

**Returns**

Dict with the note context. Fields:

- path (str): Relative path of the document.
- title (str): Document title.
- folder (str): Parent folder path.
- frontmatter (dict): Parsed YAML frontmatter.
- `frontmatter_error` (str | None): Why the frontmatter could not be read, as read gives it; frontmatter is then empty. Null for any other note.
- `modified_at` (float): Unix timestamp of last modification.
- backlinks (list): Documents linking to this note. List of dicts, each with:
- `source_path` (str): Path of the document containing the link.
- `source_title` (str): Title of the source document.
- `link_text` (str): The clickable text of the link.
- `link_type` (str): One of `"markdown"`, `"wikilink"`, or `"reference"`.
- fragment (str | None): Heading anchor (such as `"#section"`), or null.
- `raw_target` (str): Literal link target as written in the source.
- outlinks (list): Links from this note. List of dicts, each with:
- `target_path` (str): Path of the linked document.
- `link_text` (str): The clickable text of the link.
- `link_type` (str): One of `"markdown"`, `"wikilink"`, or `"reference"`.
- fragment (str | None): Heading anchor (such as `"#section"`), or null.
- `raw_target` (str): Literal link target as written in the source.
- exists (bool): True if the target document is indexed.
- similar (list): Semantically similar notes, field-collapsed by file (`chunks_per_file`=1 for compact dossiers). List of dicts, each with:
- path (str): Relative path of the similar document.
- title (str): Document title.
- folder (str): Parent folder path.
- score (float): File-level cosine similarity 0.0-1.0 = score of the best matching section.
- `search_type` (str): Always `"semantic"`.
- frontmatter (dict): Parsed YAML frontmatter.
- `frontmatter_error` (str | None): Why the frontmatter could not be read, as read gives it; frontmatter is then empty. Null for any other note.
- sections (list): Single best-matching section, each with heading (str|null), content (str), score (float). Call `get_similar`(path, `chunks_per_file`=N) for more sections.
- `folder_notes` (list[str]): Paths of other notes in the same folder (up to 20). Plain strings, not dicts.
- tags (dict\[str, list[str]\]): Indexed frontmatter field → distinct values for this note.
- conventions (list, optional): the user's authoring conventions for the note's folder (root-first list of {folder, path, content}). Present only when convention files apply. Honor them when writing to or proposing links involving this note; some folders are self-contained by design.
- okf (dict, optional): OKF read annotation for this note (type, status, stale, `trust_tier` for recorded review metadata, freshness, review, `review_applicability`, attribution, generation, `sources_count`, and `superseded_by` on a deprecated note). Present only when the vault is an active OKF bundle and `frontmatter_error` is null.

Index freshness is reported out-of-band in the response's `_meta.index_stale` field: True when the IndexWriter had pending or in-flight work at any of three observation points (`wait_for_pending_writes` timing out, a write completing inside the read window, or non-idle at response time), False otherwise.

**Outcomes and errors**

- ValueError: If no document exists at the given path.
- ToolError: If the index is busy or still building; retry shortly.
- IndexUnavailableError: If the index build failed or the index is broken; `get_index_status` reports the error.

```
{"path": "3-Resources/okf.md", "similar_limit": 0, "link_limit": 5}
```

With `similar_limit` at `0` the similarity lookup is skipped, as for a vault without embeddings.

## `get_conventions`

**Folder Conventions.** Read-only. Idempotent.

Return the vault owner's authoring conventions for a note or folder, vault root first and the most specific last.

**Parameters**

| Name   | Type     | Default | Description                                                                                                                                                                                                 |
| ------ | -------- | ------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `path` | `string` | `""`    | A note or folder path, such as `"3-Resources/topic.md"` or `"3-Resources"`; a note takes its folder's conventions. `""` (the default) returns the root conventions and lists every folder that has its own. |

**Returns**

Dict with:

- path (str): The path that was queried.
- conventions (list): Applicable convention entries, root-first. Each has folder (str, `""` for vault root), path (str, the convention file's own path), and content (str, its markdown body).
- `convention_folders` (list[str], discovery mode only): all folders carrying a convention file (`""` = vault root), included only when path is `""`; it requires a vault-wide folder walk, so a call with a path skips it.

Convention files are left out of search and listings but can be read and edited like any note. This tool reads them from disk, so it answers while the index is still building.

**Outcomes and errors**

- ValueError: If the path escapes the vault root.

```
{"path": "3-Resources/topic.md"}
```

returns the conventions that apply, root first:

```
{"path": "3-Resources/topic.md", "conventions": [{"folder": "", "path": ".conventions.md", "content": "…"}, {"folder": "3-Resources", "path": "3-Resources/.conventions.md", "content": "Keep notes self-contained; do not link out to project notes."}]}
```

## `okf_validate`

**Validate OKF Bundle.** Read-only. Idempotent. Tags: `okf`.

Audit how far the vault conforms to the Open Knowledge Format, with example paths per rule; works on a vault not yet declared as a bundle.

**Parameters**

None.

**Returns**

Report dict. The audit reads the vault from disk, so it works before the index is built. Retrieval exclusions do not affect the audit. Every rule except `root_index_missing` is a finding with `count` (int) and up to 20 `examples` (list[str] of paths).

- mode (str), `declared_version` (str | None), active (bool): the detection state.
- `total_notes` (int), `conformant_notes` (int): the progress ratio. `conformant_notes` counts concepts, the files with a non-empty `type`; `total_notes` adds the files whose frontmatter does not parse. Reserved files and non-concepts are not counted.

Conformance rules, which the format requires:

- `unparseable_frontmatter`: files, index.md and log.md included, whose frontmatter does not parse as a mapping.
- `index_frontmatter`: folder index.md files carrying frontmatter, server-generated indexes included; the root index.md may carry any keys.
- `log_frontmatter`: log.md files carrying frontmatter.
- `log_heading_shape`: log.md files whose `##` headings are not YYYY-MM-DD dates.

Advisory rules, tolerated but worth fixing:

- `missing_type`: files with no frontmatter or no non-empty `type`. They are not concepts, so the audit skips them and they do not affect conformance.
- `unknown_status`: a `status` outside draft, stable and deprecated.
- `root_index_missing` (bool): true when the root index.md is absent.

Informational rules, not deviations:

- `wikilink_files`: notes containing wikilinks, which matter only when exporting.
- `missing_recommended`: notes without the recommended `title` or `description`.
- `missing_freshness`: assessed notes with no expiry supplied.

Evidence observations leave `conformant_notes` unchanged:

- `malformed_freshness`, `malformed_review`: assessed notes with unsupported expiry or malformed review records.
- `malformed_sources`: assessed notes whose `sources` has an entry without a `resource`; one entry may be written without a list.
- `malformed_generated`: assessed notes whose `generated` lacks a recognized actor or an `at` that is a date or an offset date-time, the rule `verified` entries follow.
- `evidence_unavailable`: discovered notes not assessed for evidence because reading/parsing failed or the read cap was exceeded.

Evidence findings cover discovered concepts, not complete traversal, truth, or editorial-policy compliance.

Structural problems, which change no count above:

- `nested_bundle_roots`: folder index.md files carrying frontmatter, which marks a bundle root inside the bundle. The same files are `index_frontmatter` findings.

Retrieval policy, kept apart from conformance:

- `retrieval_policy`.`index_excluded`: audited notes the server's exclude settings keep out of search. They stay bundle members and are audited like any other note.
- complete (bool): false when the server could not read every folder of the vault; the notes there are missing from every count above, so the report covers only part of the bundle.

## `okf_navigation`

**Read Folder Navigation.** Read-only. Idempotent. Tags: `okf`.

Return a folder's navigation: its index.md as written, or, when it has none, a listing of its notes and subfolders.

Use it to browse the vault one folder at a time; read opens a note.

**Parameters**

| Name     | Type     | Default | Description                                                                                         |
| -------- | -------- | ------- | --------------------------------------------------------------------------------------------------- |
| `folder` | `string` | `""`    | Folder path, such as `"guides"`; `""` for the top level. A folder entry's path goes one level down. |

**Returns**

dict with folder, source, content and entries. source is "authored" when the folder has an index.md: content is that file as written, frontmatter included, and entries is empty. source is "synthesized" when it has none: content is a markdown listing the server built from the notes it serves there, as a generated index.md lists them, and never wrote to disk; entries lists the same notes, then the subfolders holding notes, each a dict with path, kind ("note" or "folder"), title and description.

**Outcomes and errors**

- ValueError: If the folder holds no note the server serves and has no index.md, or the path has a `..` segment. An index.md over the size limit this server returns in one read (`MARKDOWN_VAULT_MCP_MAX_NOTE_READ_BYTES`) is refused too; read it by `section` with read. No listing replaces it.
- DocumentUnreadableError: If the folder's index.md exists but cannot be read or its frontmatter does not parse; no listing replaces it.
- VaultUnavailableError: If a listing is needed and part of the folder could not be read.

## `query_documents`

**Query Notes.** Read-only. Idempotent.

Page through all matching indexed notes with an exact total.

Queries with text rank by keyword score then path; blank queries rank by modification time descending then path. Pages are live views, so concurrent writes can move notes between pages. Use read to retrieve full note content.

**Parameters**

| Name                      | Type                      | Default | Description                                                                                                                              |
| ------------------------- | ------------------------- | ------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `query`                   | `string`                  | `""`    | FTS5 expression; blank selects all indexed notes. Malformed syntax matches its literal words.                                            |
| `scope`                   | `all \| metadata \| body` | `"all"` | Indexed columns to match: metadata (path, title, headings, summary), body, or all. Terms must match within one indexed section.          |
| `path`                    | `string \| null`          | `null`  | Case-sensitive exact vault-relative path, including .md.                                                                                 |
| `folder`                  | `string \| null`          | `null`  | Restrict to this folder and descendants; empty selects root notes.                                                                       |
| `pattern`                 | `string \| null`          | `null`  | Case-sensitive path glob; \*, ? and bracket classes are wildcards.                                                                       |
| `filters`                 | `object \| null`          | `null`  | AND equality over fields in `indexed_frontmatter_fields` from stats. List fields match a member; computed OKF fields use search instead. |
| `modified_after`          | `string \| null`          | `null`  | Inclusive RFC3339 modification instant with timezone.                                                                                    |
| `modified_before`         | `string \| null`          | `null`  | Exclusive RFC3339 modification instant with timezone.                                                                                    |
| `offset`                  | `integer`                 | `0`     | Notes to skip in this live view, at least 0.                                                                                             |
| `limit`                   | `integer`                 | `20`    | Maximum returned notes, 1-1000; total is independent of this cap.                                                                        |
| `chunks_per_file`         | `integer`                 | `2`     | Maximum matching sections per note, at least 1.                                                                                          |
| `snippet_words`           | `integer`                 | `200`   | Excerpt width in words, at least 0; 0 returns whole sections.                                                                            |
| `wait_for_pending_writes` | `boolean`                 | `false` | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false.                   |

**Returns**

Exact total, items, offset, limit, truncation and `index_stale`. Metadata scope omits sections; body/all include bounded snippets. Active OKF bundles annotate each item. `frontmatter_error` says why an item's frontmatter could not be read; it is null for any other note, and an item with a reason has no annotation. `index_stale` mirrors response \_meta.

Page through notes tagged `release`, with metadata only:

```
{"scope": "metadata", "filters": {"tags": "release"}, "offset": 20, "limit": 20}
```

Use the returned `total` and `truncated` to decide whether to request another page.

## `count_documents`

**Count Notes.** Read-only. Idempotent.

Count every matching indexed note without returning content.

The exact total is independent of search result caps and counts each note once.

**Parameters**

| Name                      | Type                      | Default | Description                                                                                                                              |
| ------------------------- | ------------------------- | ------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `query`                   | `string`                  | `""`    | FTS5 expression; blank selects all indexed notes. Malformed syntax matches its literal words.                                            |
| `scope`                   | `all \| metadata \| body` | `"all"` | Indexed columns to match: metadata (path, title, headings, summary), body, or all. Terms must match within one indexed section.          |
| `path`                    | `string \| null`          | `null`  | Case-sensitive exact vault-relative path, including .md.                                                                                 |
| `folder`                  | `string \| null`          | `null`  | Restrict to this folder and descendants; empty selects root notes.                                                                       |
| `pattern`                 | `string \| null`          | `null`  | Case-sensitive path glob; \*, ? and bracket classes are wildcards.                                                                       |
| `filters`                 | `object \| null`          | `null`  | AND equality over fields in `indexed_frontmatter_fields` from stats. List fields match a member; computed OKF fields use search instead. |
| `modified_after`          | `string \| null`          | `null`  | Inclusive RFC3339 modification instant with timezone.                                                                                    |
| `modified_before`         | `string \| null`          | `null`  | Exclusive RFC3339 modification instant with timezone.                                                                                    |
| `wait_for_pending_writes` | `boolean`                 | `false` | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false.                   |

**Returns**

Exact total and `index_stale`, also present in response \_meta.

Count all body matches under a folder without fetching note content:

```
{"query": "release", "scope": "body", "folder": "projects"}
```

## `aggregate_documents`

**Aggregate Notes.** Read-only. Idempotent.

Group every matching indexed note into bounded frequency buckets.

Counts cover the whole population. Multi-value tag buckets can sum above total; missing counts notes without a tag value. UTC months use YYYY-MM. Buckets rank by count descending then `key.casefold()` and raw key.

**Parameters**

| Name                      | Type                      | Default  | Description                                                                                                                              |
| ------------------------- | ------------------------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `by`                      | `folder \| tag \| month`  | required | Group by folder, configured tag field or UTC modification month.                                                                         |
| `query`                   | `string`                  | `""`     | FTS5 expression; blank selects all indexed notes. Malformed syntax matches its literal words.                                            |
| `scope`                   | `all \| metadata \| body` | `"all"`  | Indexed columns to match: metadata (path, title, headings, summary), body, or all. Terms must match within one indexed section.          |
| `path`                    | `string \| null`          | `null`   | Case-sensitive exact vault-relative path, including .md.                                                                                 |
| `folder`                  | `string \| null`          | `null`   | Restrict to this folder and descendants; empty selects root notes.                                                                       |
| `pattern`                 | `string \| null`          | `null`   | Case-sensitive path glob; \*, ? and bracket classes are wildcards.                                                                       |
| `filters`                 | `object \| null`          | `null`   | AND equality over fields in `indexed_frontmatter_fields` from stats. List fields match a member; computed OKF fields use search instead. |
| `modified_after`          | `string \| null`          | `null`   | Inclusive RFC3339 modification instant with timezone.                                                                                    |
| `modified_before`         | `string \| null`          | `null`   | Exclusive RFC3339 modification instant with timezone.                                                                                    |
| `field`                   | `string`                  | `"tags"` | Indexed field for tag grouping; ignored for folder/month.                                                                                |
| `limit`                   | `integer`                 | `50`     | Maximum returned buckets, 1-1000; never caps the input population.                                                                       |
| `wait_for_pending_writes` | `boolean`                 | `false`  | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false.                   |

**Returns**

Exact total, buckets, missing, truncation and `index_stale`, which also appears in response \_meta. Null tag buckets represent missing values.

Count the full body-match population by tag, returning at most ten buckets:

```
{"by": "tag", "field": "tags", "query": "release", "scope": "body", "limit": 10}
```

The bucket cap limits output, while `total` still describes every matching note.

## `search_paths`

**Discover Note Paths.** Read-only. Idempotent.

Discover note paths with direct matches before optional typo matches.

Returns metadata without bodies. Exact paths rank first, then case-insensitive literal prefix matches, followed by other literal matches and approximate matches. Coverage describes the approximate scan; truncated independently describes omitted results. Use read with a returned path to retrieve its content.

**Parameters**

| Name                      | Type             | Default  | Description                                                                                                                                                                                             |
| ------------------------- | ---------------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `query`                   | `string`         | required | Literal path text, 1-256 Unicode code points; whitespace alone is empty. Surrounding whitespace is ignored; wildcard characters are literal.                                                            |
| `folder`                  | `string \| null` | `null`   | Restrict to this folder and descendants; empty selects root notes.                                                                                                                                      |
| `filters`                 | `object \| null` | `null`   | AND equality over `indexed_frontmatter_fields` from stats; list fields match a member. Use search for computed OKF filters.                                                                             |
| `fuzzy`                   | `boolean`        | `false`  | Try ASCII alphanumeric tokens of length 3-64 within one edit; transposition costs two edits. Non-ASCII queries use direct matching. The approximate pass evaluates at most 10,000 candidates in 200 ms. |
| `limit`                   | `integer`        | `100`    | Maximum returned metadata items, 1-1000.                                                                                                                                                                |
| `wait_for_pending_writes` | `boolean`        | `false`  | Wait for recent index writes. On timeout, answer from the current index with \_meta.`index_stale`=true. Default false.                                                                                  |

**Returns**

Items, coverage (complete, limited or `not_run`), reasons, truncated and `index_stale`, also present in response metadata.

```
{"query": "releaze", "fuzzy": true, "folder": "projects", "limit": 10}
```

Read `items[].path` with `read` for content. A `limited` receipt means approximation stopped early; inspect `reasons` before concluding no note exists. `truncated` only describes known matches omitted from the output.
