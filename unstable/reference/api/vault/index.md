# Vault

The `Vault` class is the primary public API for the library. MCP tools, CLI commands, and direct integrations all go through this class. It is a thin composition root: the read / write / graph / index operations live on the four facets, reached through the `reader` / `writer` / `graph` / `index` accessors (see [Facets](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/api/facets/index.md)).

## Quick Start

Construction uses `VaultSettings`: pass `source_dir` plus a `VaultSettings` carrying the configuration knobs. Collaborator objects (`embedding_provider`, `summarizer`, `git_strategy`, `on_write`, and `chunk_strategy`) stay explicit keywords.

```
from pathlib import Path
from markdown_vault_mcp.vault import Vault, VaultSettings

# Basic read-only vault (all settings at their defaults)
vault = Vault(source_dir=Path("/path/to/vault"))
stats = vault.index.build_index()
print(f"Indexed {stats.documents_indexed} documents")
vault.close()

# Configured vault: knobs travel on VaultSettings
vault = Vault(
    source_dir=Path("/path/to/vault"),
    settings=VaultSettings(
        read_only=False,
        index_path=Path("/path/to/index.db"),
        exclude_patterns=[".obsidian/**"],
    ),
)

# Build (or refresh) the index before the first search: construction never builds it
vault.index.build_index()

# Search (reader facet)
results = vault.reader.search("query text", limit=10)
for r in results:
    print(f"{r.path}: {r.title} (score: {r.score:.2f})")

# Read a document (reader facet)
note = vault.reader.read("Journal/note.md")
print(note.content)
vault.close()
```

## Ownership

`close()` releases what the vault opened: its index, its writer thread and the write-callback queue. The collaborators you pass in (`embedding_provider`, `summarizer`, `git_strategy`, `on_write`) stay yours. Close them after the vault, so a git push flush follows the drained commits.

## A vault without a store

Leave `git_strategy` out and the vault keeps no history. It builds its own store for that, the one a served vault has with `MARKDOWN_VAULT_MCP_VERSION_CONTROL=none`, and `close()` closes it. The store looks for no repository and runs no git command, even when the folder is inside one. Such a vault answers as that served vault does:

- `reader.get_history()` and `reader.get_diff()` check their arguments, then return nothing. A bad date, a bad revision, a path outside the vault, or both or neither of the diff bases raises `InvalidRequestError`.
- `reader.read_revision()` checks its arguments, then raises `InvalidRequestError`, because there is no revision to read.
- A write result carries no `previous_revision`.
- `current_revision()` returns `None`, and `reconcile_index_with_revision()` never reindexes: it returns `"current"`, or `"deferred"` while a reindex you handed to `adopt_boot_reindex()` is still running.
- `force_pull()` returns a `PullResult` with `applied=False` and the outcome `pull_disabled`; `force_push()` returns a `PushResult` with `applied=False` and the outcome `no_history`.
- `is_managed` is `False`, `sync_health()` returns `None`, `synchronizes` is `False` and `last_synchronized` is `None`.

To record writes, pass a `GitWriteStrategy` as both `git_strategy` and `on_write`.

Pass `vector_store=` to use a vector store you opened (the vault never closes or rebuilds it) or `vector_backend=` to choose the backend the vault opens and closes its store with.

## Synchronising with a remote

A vault whose store exchanges revisions with a remote does so on request too:

- `force_pull()` brings the remote's revisions in and `force_push()` publishes the vault's own. Both wait for the remote and return what happened. With `dry_run=True` neither changes the vault's files or the remote. A pull then reports what it would bring in. A push cannot be previewed and answers `not_previewable`.
- `reconcile_index_with_revision(source=...)` updates the index after a pull; `force_pull()` leaves that to you.
- `is_managed` says whether the vault made its copy from a remote it was given, as a served vault does with `MARKDOWN_VAULT_MCP_GIT_REPO_URL`.
- `sync_health()` returns a `SyncHealth` while changes are not recorded or do not reach the remote, and `None` otherwise.
- `synchronizes` says whether the vault pulls or pushes at all. `last_synchronized` is the UTC time when it last held everything its other copies had published, or `None` until it has synchronized since it was opened. The time stands still while the remote cannot be reached.
- `current_revision()` returns `None` when nothing is recorded yet and when the revision cannot be read. Pass `strict=True` to get the error in the second case.

## Migrating from 4.x

The 31 configuration keywords on `Vault` have been removed. Move each value to the same-named field on `VaultSettings`. Replace `Vault(source_dir=root, read_only=False, index_path=index)` with:

```
vault = Vault(
    source_dir=root,
    settings=VaultSettings(read_only=False, index_path=index),
)
```

Old keywords now raise `TypeError`, including when their values match the defaults or when `settings` is also supplied. `source_dir` and the five collaborator keywords remain on `Vault`.

Omitting `settings` (or passing `None`) uses `VaultSettings()`. Library defaults are unchanged: read-only, no chunk overlap, and no overwrite protection once writes are enabled. Server configuration continues to use its own defaults through [configuration assembly](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/api/config/index.md).

## Build completion

Synchronous, asynchronous, and legacy background builds use one build lifecycle. The Future from `vault.index.build_index_async()` completes after the scan, completion-marker write, and readiness update. Marker-write failures raise through this Future. Pending builds can be cancelled; running builds finish normally. The legacy `start_background_build_index()` method schedules work once on the same writer.

## Index freshness after writes

File writes complete before returning; index updates run on the background writer. For a following library search or graph read, use `vault.index.wait_for_drain(timeout=60)` and check whether it returns `True`. A disk `read` does not need this wait.

Link conversion, index generation, rename with `update_links=True`, and folder move perform their own queued refresh before reading index data. They fail before mutation if that refresh fails or exceeds 60 seconds. A timeout raised by the refresh job propagates as that job error; the generic refresh-timeout message is reserved for expiration of the wait budget. The wait covers prior writes; it does not isolate concurrent edits. The same 60-second budget covers the preceding build and its readiness update, including synchronous and background builds. A failed or cancelled build blocks these mutations; an index with no scheduled build still supports rename and folder move. OKF generators still reject an index that was never built. Healthy notes continue to receive vector updates when another note in their refresh batch fails. Retrying that batch reuses matching stored vectors, avoiding repeated provider requests for unchanged notes. Direct `DocumentManager` integrations can supply the `sync_index` callback to provide the same boundary.

## API Reference

## `VaultSettings(index_path=None, embeddings_path=None, embedding_store='sqlite', embedding_search='', embedding_search_workspace_bytes=1 << 20, embedding_postgres_dsn=None, embedding_postgres_schema=None, embedding_postgres_pool_size=4, embedding_postgres_statement_timeout_s=30.0, read_only=True, write_protect_existing=False, report_unresolved_links=False, state_path=None, indexed_frontmatter_fields=None, required_frontmatter=None, git_pull_interval_s=0, exclude_patterns=None, no_access_patterns=None, attachment_extensions=None, max_attachment_size_mb=1.0, max_note_read_bytes=262144, chunks_per_file=2, snippet_words=200, length_downweight_alpha=0.25, default_search_mode='auto', max_chunk_words=400, max_chunk_chars=None, max_chunk_chars_override=None, chunk_overlap_words=0, summarize_max_notes=50, summarize_max_input_chars=200000, title_field='title', searchable_frontmatter_fields=None, embed_context=False, embed_input=None, embedding_batch_size=4, folder_weights=None, fts_weights=None, conventions_file=DEFAULT_CONVENTIONS_FILE, templates_folder=None, okf_mode='auto', okf_write=False, okf_maintain_index=False, okf_maintain_log=False, okf_generated_indexes=None, okf_verify='elicit', owns_index_files=True)`

Config-derived construction settings for a :class:`~markdown_vault_mcp.vault.Vault`.

One field per configuration knob, preserving the names, types, and defaults of the constructor keywords removed in #1225, plus `owns_index_files`, which only a library caller sets. Construct directly for library use, or from a served config via :meth:`from_project_config` / :func:`~markdown_vault_mcp.config_sections._assembly.to_vault_settings`.

Attributes:

| Name                                     | Type               | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| ---------------------------------------- | ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `index_path`                             | \`Path             | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `embeddings_path`                        | \`Path             | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `embedding_store`                        | `str`              | The vector backend's registry name; "sqlite" (the default, #1900) keeps the vectors in one SQLite database at embeddings_path, "numpy" in files there, "postgres" in the PostgreSQL schema embedding_postgres_schema names (#1504).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `embedding_search`                       | `str`              | "resident" holds the vectors in memory; "streamed" keeps none resident and reads them in batches per search (#1377), and needs embedding_store="sqlite" or "postgres", which must be streamed. "" (the default) is the store's own: streamed for SQLite and PostgreSQL, resident for numpy. A store held in memory is always resident.                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `embedding_search_workspace_bytes`       | `int`              | The vector bytes one streamed batch may hold (default 1 MiB).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `embedding_postgres_dsn`                 | \`str              | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `embedding_postgres_schema`              | \`str              | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `embedding_postgres_pool_size`           | `int`              | The most connections the PostgreSQL store opens (default 4).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `embedding_postgres_statement_timeout_s` | `float`            | The longest one PostgreSQL query may run, in seconds (default 30; 0 sets none).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `owns_index_files`                       | `bool`             | When True (default), this vault owns the index files on disk: the SQLite index, the vector sidecar and the state file. False is for a process that reads files another one owns, such as the CLI search reading a running server's index, and leaves them as they are: an on-disk index opens read-only and ranks with the weights stored in it (#1758), a search that finds the vector store incompatible or corrupt raises :exc:~markdown_vault_mcp.exceptions.StoreIncompatibleError or :exc:~markdown_vault_mcp.exceptions.StoreCorruptError instead of rebuilding it (#1734, #1778), and a pre-#1693 state file is not copied into place. An in-memory index is this process's own and stays writable. A library setting with no configuration knob behind it. |
| `read_only`                              | `bool`             | When True (default), write operations raise :exc:~markdown_vault_mcp.exceptions.ReadOnlyError. This library default deliberately stays True even though the server's MARKDOWN_VAULT_MCP_READ_ONLY now defaults to False (#1113). They are separate tiers: the operator default is a product decision about what an installed server should do, while this one is a fail-safe for a downstream Python consumer who constructs a Vault without naming the argument. Keeping it costs nothing — the server path always passes the value explicitly through to_vault_settings — and moving it would be an independent breaking change to the public library interface.                                                                                                  |
| `write_protect_existing`                 | `bool`             | When True, a write that would overwrite an existing file without an if_match etag raises :exc:~markdown_vault_mcp.exceptions.DocumentExistsError (default False, i.e. writes overwrite unconditionally).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `report_unresolved_links`                | `bool`             | When True, the write / edit / append MCP tools add unresolved_links to their response: the links the call added that get_broken_links reports (default False, #1725). Read by the tool layer through :attr:~markdown_vault_mcp.vault.Vault.report_unresolved_links; library callers ask per call instead.                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `state_path`                             | \`Path             | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `indexed_frontmatter_fields`             | \`Sequence[str]    | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `required_frontmatter`                   | \`Sequence[str]    | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `git_pull_interval_s`                    | `int`              | Interval in seconds for periodic pulls. 0 disables the pull loop.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `exclude_patterns`                       | \`Sequence[str]    | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `no_access_patterns`                     | \`Sequence[str]    | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `attachment_extensions`                  | \`Sequence[str]    | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `max_attachment_size_mb`                 | `float`            | Attachment context-size cap in megabytes, enforced by the read / write / fetch MCP tools (not by the vault library). 0 disables the limit (default 1.0).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `max_note_read_bytes`                    | `int`              | Maximum bytes returned by full-document reads. 0 disables the limit (default 262144, i.e. 256 KB).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `chunks_per_file`                        | `int`              | Search results kept per file before grouping.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `snippet_words`                          | `int`              | Snippet truncation length in words.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `length_downweight_alpha`                | `float`            | Length-downweight exponent for ranking.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `default_search_mode`                    | `str`              | Mode used when search gets no mode.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `max_chunk_words`                        | `int`              | Word cap for the default heading chunker.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `max_chunk_chars`                        | \`int              | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `max_chunk_chars_override`               | \`int              | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `chunk_overlap_words`                    | `int`              | Overlap carried between split chunks.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| `summarize_max_notes`                    | `int`              | Cap on notes summarised per summarize call (subtree expansion is truncated to this many notes; default 50).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `summarize_max_input_chars`              | `int`              | Aggregate cap on note characters sent to the summarization backend per call (default 200000).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `title_field`                            | `str`              | Frontmatter key consulted first when resolving document titles (default "title"; falls back to title → first H1 → filename stem).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `searchable_frontmatter_fields`          | \`Sequence[str]    | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `embed_context`                          | `bool`             | Deprecated in favour of embed_input. Consulted only when embed_input is None, where True selects context+fields (default False).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `embed_input`                            | \`EmbedInput       | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `embedding_batch_size`                   | `int`              | Maximum number of chunk texts sent to the embedding provider per call in the cold-build, convergence, and inline-reindex paths (default 4).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `folder_weights`                         | \`dict[str, float] | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `fts_weights`                            | \`dict[str, float] | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `conventions_file`                       | \`str              | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `templates_folder`                       | \`str              | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `okf_mode`                               | `str`              | OKF (Open Knowledge Format) read-semantics mode — "auto" (default; follow the vault's okf_version declaration in the root index.md), "off", or "on". When read semantics are active at construction time, the OKF scalar keys (type / status / stale_after) extend the effective indexed_frontmatter_fields set. See :attr:~markdown_vault_mcp.vault.Vault.okf.                                                                                                                                                                                                                                                                                                                                                                                                     |
| `okf_write`                              | `bool`             | Grant OKF provenance stamping on writes of a concept. It stamps only (#2380).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `okf_maintain_index`                     | `bool`             | Grant the server's upkeep of folder index.md listings after writes, deletes, renames and folder moves.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `okf_maintain_log`                       | `bool`             | Grant the server's upkeep of a folder's log.md after writes and edits.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `okf_generated_indexes`                  | \`Sequence[str]    | None\`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `okf_verify`                             | `str`              | How the server's okf_verify tool attests a review ("elicit", "trust-auth" or "off"). The tool is registered by the MCP layer; the vault records the setting only for :meth:~markdown_vault_mcp.vault.Vault.okf_capabilities.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |

### `from_project_config(config, *, embedding_context_length=None)`

Map a served :class:`ProjectConfig` onto vault settings.

Maps server configuration names onto library setting names (`searchable_frontmatter` → `searchable_frontmatter_fields`, `default_mode` → `default_search_mode`) and the weight-map tuple → dict conversions (#639). The git pull interval resolves the same way the git-strategy assembly does: `config.git.pull_interval_s` only when the vault synchronises (`GitConfig.synchronises`), else `0`.

Parameters:

| Name                       | Type            | Description                       | Default                                                                                                                                                                                                                                                                                      |
| -------------------------- | --------------- | --------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `config`                   | `ProjectConfig` | The served project configuration. | *required*                                                                                                                                                                                                                                                                                   |
| `embedding_context_length` | \`int           | None\`                            | Token context length of the resolved embedding provider, used to derive max_chunk_chars (None — no provider — falls back to the bounded ceiling). Prefer :func:~markdown_vault_mcp.config_sections.\_assembly.to_vault_settings, which resolves the provider and threads this automatically. |

Returns:

| Type            | Description                      |
| --------------- | -------------------------------- |
| `VaultSettings` | The mapped :class:VaultSettings. |

### `effective_indexed_fields()`

Return the indexed-frontmatter set, OKF-extended unless OKF is off.

Under any `okf_mode` but `"off"`, the OKF scalar keys (`type` / `status` / `stale_after`) join the configured set so `document_tags` carries them (design okf.md §3). Under `"auto"` they are stored whether or not the vault declares OKF, so a bundle declared mid-run has them at once with no rebuild (#2487); storing a key gives it no OKF semantics, which still follow detection.

Returns:

| Type        | Description                                            |
| ----------- | ------------------------------------------------------ |
| `list[str]` | The effective field list (possibly empty, never None). |

### `effective_exclude_patterns()`

Return the exclusion patterns with the conventions-file derivation.

When a conventions file is configured, both fnmatch forms of each name :func:`conventions_filenames` returns for it are appended (`name` and `**/name` — the `**/` form alone does not match a root-level file) so convention files stay out of the index while remaining disk-readable. Without one, the configured patterns pass through unchanged (possibly `None`).

Returns:

| Type            | Description |
| --------------- | ----------- |
| \`Sequence[str] | None\`      |
| \`Sequence[str] | None\`      |

Raises:

| Type         | Description                                                                             |
| ------------ | --------------------------------------------------------------------------------------- |
| `ValueError` | If conventions_file contains fnmatch metacharacters (which would invert the exclusion). |

### `effective_embeddings_path()`

Return the embeddings sidecar base, defaulting beside the index (#1708).

Returns:

| Type   | Description |
| ------ | ----------- |
| \`Path | None\`      |
| \`Path | None\`      |
| \`Path | None\`      |
| \`Path | None\`      |
| \`Path | None\`      |

### `effective_state_path(source_dir)`

Return the hash-state path, defaulting beside the index (#1693).

The state records which notes the index holds, so it lives with the index and never inside the vault: with no on-disk index there is nothing for a state file to describe, and the state stays in memory.

Parameters:

| Name         | Type   | Description                                                                                           | Default    |
| ------------ | ------ | ----------------------------------------------------------------------------------------------------- | ---------- |
| `source_dir` | `Path` | The vault root. Unused since the default left the vault (#1693); kept so existing calls keep working. | *required* |

Returns:

| Type   | Description |
| ------ | ----------- |
| \`Path | None\`      |
| \`Path | None\`      |
| \`Path | None\`      |

## `Vault(*, source_dir, settings=None, embedding_provider=None, summarizer=None, git_strategy=None, on_write=None, chunk_strategy='heading', vector_store=None, vector_backend=None)`

Facade over FTS5 index, vector index, and change tracker.

Instantiate once per vault root. The read / write / graph / index operations live on the four facets, reached through the :attr:`reader` / :attr:`writer` / :attr:`graph` / :attr:`index` accessors (e.g. `vault.reader.search(...)`); this class itself exposes only construction, those accessors, and lifecycle.

Callers must invoke :meth:`IndexFacet.build_index` before bucket-3 relational/FTS-backed queries (:meth:`GraphFacet.get_backlinks`, :meth:`GraphFacet.get_outlinks`, :meth:`ReaderFacet.get_similar`, :meth:`ReaderFacet.get_context`, :meth:`GraphFacet.get_connection_path`, :meth:`ReaderFacet.get_toc`) or the bucket-4 coordinators :meth:`IndexFacet.reindex` and :meth:`IndexFacet.build_embeddings`; otherwise :exc:`~markdown_vault_mcp.exceptions.IndexUnavailableError` is raised. :meth:`IndexFacet.build_index` must also precede :meth:`start` — see :meth:`start` for the rationale. Bucket-1 file operations (:meth:`ReaderFacet.read`, :meth:`WriterFacet.write`, :meth:`WriterFacet.edit`, :meth:`WriterFacet.delete`, :meth:`WriterFacet.rename`, :meth:`WriterFacet.write_attachment`) and bucket-2 aggregate queries (:meth:`ReaderFacet.search`, :meth:`ReaderFacet.list_documents`, :meth:`ReaderFacet.stats`, …) work on an unbuilt index — bucket-1 hits disk directly; bucket-2 returns whatever is currently in the index (empty on cold start). See issue #525.

**Index lifecycle (issues #513, #526, #559).** The MCP server lifespan submits a :class:`~markdown_vault_mcp.indexing.BuildIndex` job to the single-owner :class:`~markdown_vault_mcp.indexing.IndexWriter` via :meth:`IndexFacet.build_index_async` and yields immediately. On a warm restart the persisted FTS completeness sentinel (PR #526) causes :meth:`IndexFacet.build_index_async` to return an already-resolved `Future` in O(1) without touching the writer queue. On a cold restart the writer thread runs the job asynchronously while the lifespan yields; bucket-3/4 MCP tool *clients* block on the :class:`markdown_vault_mcp._server_queryable.needs_queryable` decorator, which calls :meth:`IndexFacet.wait_until_queryable` with a bounded default timeout (`MARKDOWN_VAULT_MCP_BUILD_TIMEOUT_S`, default 60s). The library stays honest: bucket-3/4 *methods* keep the PR #525 raise-immediately contract via :meth:`_require_built`. Internal callers (lifespan, git pull loop, CLI, direct library users) get the raise contract and handle "not ready" with caller-appropriate logic — never block.

**Thread safety (issue #519):** every facet operation and lifecycle method is safe to call from any thread, concurrently with other reads and writes from any other thread. Index mutations (FTS + vector index) are serialised by the single-owner :class:`~markdown_vault_mcp.indexing.IndexWriter` thread (#559); file-mutation operations on disk are serialised via `_file_write_lock` (RLock) so two MCP write tools racing on the same path do not tear. `close()` is safe from any thread; after `close()` the vault must not be used. Cross-method atomicity (e.g. read-then-write without intervening concurrent write) is the caller's responsibility — pass `if_match=` to write methods for optimistic concurrency. `fork()` is not supported. See `docs/design/design.md` "Vault thread-safety contract" for the underlying per-thread SQLite-connection model.

**Construction (#1225).** Pass `source_dir` and optional :class:`~markdown_vault_mcp.config_sections.vault_settings.VaultSettings`. All configuration knobs belong on `settings`; the five collaborators remain explicit keyword arguments. Omitting settings uses `VaultSettings()`: read-only, with no chunk overlap. These library defaults remain independent of the server's operator defaults.

Parameters:

| Name                 | Type                | Description                           | Default                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| -------------------- | ------------------- | ------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `source_dir`         | `Path`              | Root directory of the markdown vault. | *required*                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `settings`           | \`VaultSettings     | None\`                                | Configuration settings. None uses VaultSettings().                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `embedding_provider` | \`EmbeddingProvider | None\`                                | Provider used to generate embeddings; semantic search is on whenever one is given. Its vectors persist beside the index, or at settings.embeddings_path, or in the PostgreSQL schema settings.embedding_postgres_schema names (embedding_store="postgres"), and stay in memory without any of them.                                                                                                                                                                                                                           |
| `summarizer`         | \`Summarizer        | None\`                                | Optional summarization backend. Without one the :attr:summarizer accessor raises.                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `git_strategy`       | \`VersionedStore    | None\`                                | The store that keeps the vault's history, started via :meth:start and stopped via :meth:stop. Injected, so :meth:close leaves closing it to the caller (#1765). None gives the vault a store that keeps no history, the one a served vault has with MARKDOWN_VAULT_MCP_VERSION_CONTROL=none (#2504): history and diff validate their arguments and answer empty, a revision read is refused, :meth:current_revision is None and :meth:force_pull reports pull_disabled. The vault built that store, so :meth:close closes it. |
| `on_write`           | \`WriteCallback     | None\`                                | Callback invoked after successful writes; see :obj:~markdown_vault_mcp.types.WriteCallback. Injected, so :meth:close leaves closing it to the caller (#1765).                                                                                                                                                                                                                                                                                                                                                                 |
| `chunk_strategy`     | \`str               | ChunkStrategy\`                       | "heading" (default), "whole", or a custom :class:~markdown_vault_mcp.scanner.ChunkStrategy instance.                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `vector_store`       | \`EmbeddingStore    | None\`                                | An open vector store to use instead of opening one; the caller owns it: the vault never rebuilds or closes it.                                                                                                                                                                                                                                                                                                                                                                                                                |
| `vector_backend`     | \`VectorBackend     | None\`                                | The backend the vault opens its vector store with, instead of the one settings.embedding_store names; the vault owns and closes the store it opens.                                                                                                                                                                                                                                                                                                                                                                           |

Raises:

| Type                    | Description                                                                                             |
| ----------------------- | ------------------------------------------------------------------------------------------------------- |
| `StoreBusyError`        | If another process owns the keyword index (#1890).                                                      |
| `StoreUnavailableError` | If the keyword index cannot be opened; so do StoreCorruptError and StoreUnsupportedSchemaError (#1766). |
| `ConfigurationError`    | If settings.embedding_store names no registered backend.                                                |
| `ValueError`            | If vector_store is given without an embedding_provider, or the chunk strategy is unknown.               |

### `path_policy`

The policy that admits every client-supplied vault path (#2605).

The facets call it on each path argument; a client route that takes a path without a facet, such as a transfer link, calls it the same way.

### `reader`

Read-only facet: search, read, list, toc, similar, stats, history.

### `writer`

Document-mutation facet: write/edit/append/delete/rename/attachments.

### `graph`

Link-graph facet: backlinks, outlinks, broken, orphans, paths.

### `index`

Index facet: build/reindex/embeddings, readiness, writer status.

### `summarizer`

Summarize facet: LLM-backed note/subtree summarization.

Raises:

| Type           | Description                                                                                                                         |
| -------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `RuntimeError` | If no summarization backend was configured (set OPENAI_API_KEY or an OpenAI-compatible base URL and install the [summarize] extra). |

### `conventions`

Folder-conventions resolver (disk-read, index-independent).

### `okf`

OKF detection probe (disk-read, index-independent).

### `exclude_patterns`

The effective exclusion patterns, including derived ones.

Contains the configured patterns plus the conventions-file patterns derived in `__init__`. The scanner, reconcile and incremental index paths enforce these and also leave out every path the server does not serve (#2602), which this list does not repeat.

### `source_dir`

The vault's root directory.

### `report_unresolved_links`

Whether the write tools report the unresolved links a write added.

Read by the `write` / `edit` / `append` MCP tools, which pass it as `report_unresolved_links` to the writer facet (#1725). The vault library itself reports only when a call asks.

### `max_attachment_size_mb`

The attachment context-size cap in MB (`0` = unlimited).

Enforced by the `read` / `write` / `fetch` MCP tools, not by the vault library itself.

### `is_managed`

Whether the vault is a copy of a remote that the vault itself keeps.

Such a vault made its copy from the remote it was given, so pulling and pushing on request always has a remote to work with.

### `synchronizes`

Whether the vault exchanges revisions with other copies of it.

`False` also for a store that does not say when it last did.

### `last_synchronized`

When the vault last held all its other copies had published, in UTC.

It stands still while the other copies cannot be reached. The vault's own unpublished revisions do not count against it; :meth:`sync_health` reports those. `None` until the vault has synchronized since it was opened, and on a vault that does not synchronize.

### `okf_write_state(*, active)`

Return configured and effective OKF provenance-stamping state.

Kept for compatibility: it is the `stamp` entry of :meth:`okf_capabilities`, which also reports index upkeep, log upkeep and `okf_verify`. `OKF_WRITE` grants stamping only (#2380).

Parameters:

| Name     | Type   | Description                                                                                                                                                       | Default    |
| -------- | ------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------- |
| `active` | `bool` | Whether the server's own OKF actions are on (:attr:~markdown_vault_mcp.okf.OkfState.server_actions_active); stamping is effective only when this is true as well. | *required* |

Returns:

| Type                | Description                                                  |
| ------------------- | ------------------------------------------------------------ |
| `tuple[bool, bool]` | Configured OKF_WRITE flag and whether stamping is effective. |

### `okf_capabilities(state=None)`

Report each OKF capability's configured and effective state (#1432).

Entries `stamp`, `maintain_index`, `maintain_log` and `verify` each carry `configured`, `effective` and a `reason` (`active`, `okf_mode_off`, `not_granted`, `verify_off`, `read_only` or `no_designation`); `maintain_index` also lists its `generated_indexes` patterns. `read_semantics` reports whether OKF read semantics apply, with `okf_mode_on`, `declared`, `not_declared` or `okf_mode_off` as the reason.

Parameters:

| Name    | Type       | Description | Default                                                                                                                                   |
| ------- | ---------- | ----------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `state` | \`OkfState | None\`      | The detection snapshot to report on; probed when None. Pass the snapshot a caller already holds so its other fields and the report agree. |

Returns:

| Type             | Description                                           |
| ---------------- | ----------------------------------------------------- |
| `dict[str, Any]` | The JSON-ready report config://vault and stats carry. |

### `okf_stats_report()`

Return the `okf` section of `stats`: capabilities, plus counts.

The `capabilities` key is always present, so an operator can see why read semantics or a capability is off. The OKF counts of :meth:`ReaderFacet.okf_stats <markdown_vault_mcp.facets.reader.ReaderFacet.okf_stats>` join it while read semantics are active. The report and the choice to add the counts come from one detection probe; read semantics stay on once on, so the probe the counts take themselves finds them on as well.

Returns:

| Type             | Description                                      |
| ---------------- | ------------------------------------------------ |
| `dict[str, Any]` | The section the stats tool and stats CLI report. |

### `pause_writes()`

Block file-mutation write operations until the context exits.

Holds the :attr:`_file_write_lock` so concurrent :class:`DocumentManager` document-mutation calls block on the lock until the context exits. Index mutations on the :class:`IndexWriter` thread continue unaffected — the writer thread does not contend on this lock. Reads and search remain unblocked at the Python level.

### `sync_from_remote_before_index()`

One-time git fetch + ff-only update before build_index().

Intended to run during server startup before the initial index build. No reindex is triggered here: on a cold start build_index() will scan the updated working tree, but on a warm restart build_index_async() short-circuits in O(1) on the existing FTS sentinel and scans nothing. In that case the boot reindex (gated by `config.boot_reindex`, see #1535) is what actually indexes the tree this pull just updated — with it disabled, the server accepts the index at the resulting HEAD and only reindexes once HEAD moves on.

### `start()`

Start background tasks for this Vault (e.g. git pull loop).

Call :meth:`IndexFacet.build_index` (or submit it) **before** :meth:`start`. The git pull loop reconciles the index with HEAD after every tick through :meth:`reconcile_index_with_revision` (#1532); a tick that finds the index still unbuilt defers to the next one.

### `current_revision(*, strict=False)`

Return the vault's current revision.

Parameters:

| Name     | Type   | Description                                                        | Default |
| -------- | ------ | ------------------------------------------------------------------ | ------- |
| `strict` | `bool` | Raise when the revision cannot be read, instead of answering None. | `False` |

Returns:

| Type  | Description |
| ----- | ----------- |
| \`str | None\`      |
| \`str | None\`      |
| \`str | None\`      |

Raises:

| Type                 | Description                         |
| -------------------- | ----------------------------------- |
| `CalledProcessError` | When strict and git cannot read it. |
| `OSError`            | When strict and git cannot be run.  |

### `reconcile_index_with_revision(*, source)`

Reindex when the index does not yet reflect the current revision.

Level-triggered (#1532): a reindex lost after a pull (the index still building, a writer error, a pull reported as not applied although HEAD advanced) is retried by the next call instead of waiting for the next pull that moves HEAD. Called by the pull loop on every tick, by webhook deliveries and by the `sync_now` tool.

Parameters:

| Name     | Type  | Description                           | Default    |
| -------- | ----- | ------------------------------------- | ---------- |
| `source` | `str` | Which caller asked, for the log line. | *required* |

Returns:

| Type               | Description                                        |
| ------------------ | -------------------------------------------------- |
| `ReconcileOutcome` | What happened; for a vault that keeps no history,  |
| `ReconcileOutcome` | "current", or "deferred" while a reindex handed to |
| `ReconcileOutcome` | meth:adopt_boot_reindex is still running.          |

### `adopt_boot_reindex(pending, head)`

Count the submitted boot reindex as the reconcile of *head*.

Reconciles defer until it finishes rather than pausing writes behind it and scanning twice; *head* is recorded once it succeeds.

Parameters:

| Name      | Type          | Description                                   | Default                                             |
| --------- | ------------- | --------------------------------------------- | --------------------------------------------------- |
| `pending` | `Future[Any]` | The boot reindex returned by reindex_async(). | *required*                                          |
| `head`    | \`str         | None\`                                        | The HEAD left by the startup sync, which it covers. |

### `mark_index_reconciled(head)`

Record that the index reflects *head* without reindexing.

Used by the server's startup once the boot reindex has covered the tree at *head*, or when that reindex is disabled by configuration.

Parameters:

| Name   | Type  | Description | Default                      |
| ------ | ----- | ----------- | ---------------------------- |
| `head` | \`str | None\`      | The HEAD the index reflects. |

### `sync_health()`

Report changes that are not recorded or do not reach the remote.

Returns:

| Type         | Description |
| ------------ | ----------- |
| \`SyncHealth | None\`      |
| \`SyncHealth | None\`      |

### `force_push(*, dry_run=False)`

Push the vault's own revisions to the remote now, and wait for it.

Parameters:

| Name      | Type   | Description                                                                                                                                   | Default |
| --------- | ------ | --------------------------------------------------------------------------------------------------------------------------------------------- | ------- |
| `dry_run` | `bool` | Push nothing and do not contact the remote. Whether the remote would accept a push cannot be previewed, so the result says no more than that. | `False` |

Returns:

| Type         | Description                                                     |
| ------------ | --------------------------------------------------------------- |
| `PushResult` | What the push did. A vault without history has nothing to push: |
| `PushResult` | its result is not applied and says so.                          |

### `force_pull(*, dry_run=False)`

Pull from the git remote synchronously.

Thin public facade over :meth:`~markdown_vault_mcp.git.Syncer.force_pull` used by the webhook handler and the `sync_now` tool so the store stays an implementation detail. It does not refresh the index: :meth:`reconcile_index_with_revision` does.

The strategy self-quiesces around its own merge: it pauses new writes (via the :meth:`pause_writes` callable wired in :meth:`__init__` through `set_write_quiescer`) and drains the deferred-commit queue before the merge, so a write that landed just before the pull is committed first and the merge runs on a clean tree (#571). This facade therefore no longer wraps `pause_writes` itself.

Parameters:

| Name      | Type   | Description                                             | Default |
| --------- | ------ | ------------------------------------------------------- | ------- |
| `dry_run` | `bool` | Report what a pull would do without changing the vault. | `False` |

Returns:

| Type         | Description                                                      |
| ------------ | ---------------------------------------------------------------- |
| `PullResult` | class:~markdown_vault_mcp.git.PullResult from the strategy. A    |
| `PullResult` | vault built without a store has no copy to pull from: its result |
| `PullResult` | is not applied and carries the outcome "pull_disabled".          |

### `retry_pending_push()`

Push what a write left pending, after a webhook delivery's pull.

Thin public facade over :meth:`~markdown_vault_mcp.git.Syncer.retry_pending_push`, called by the webhook handler after :meth:`force_pull` (#2506). A vault that syncs by webhook with the periodic pull off has no other moment at which a push the remote rejected as behind is tried again before the next write. It does nothing when no push is pending, when pushing is off, or when the vault keeps no history.

### `stop()`

Stop background tasks (e.g. git pull loop) without closing the vault.

Safe to call multiple times. A no-op if no pull loop was started. The SQLite connection and write callback remain open; only the pull loop thread is signalled to stop.

### `end_commit_scope(scope)`

Close a tool call's commit scope, grouping its writes into one commit.

Called by :class:`~markdown_vault_mcp._server_commit_scope.CommitScopeMiddleware` when a tool call returns. Never blocks: the marker is queued behind the writes that call fired, and the dispatcher flushes it in order.

Parameters:

| Name    | Type          | Description         | Default    |
| ------- | ------------- | ------------------- | ---------- |
| `scope` | `CommitScope` | The scope to close. | *required* |

### `close()`

Release what the vault opened.

Stops the pull loop :meth:`start` started, drains the index writer (deferred embeddings included) and the pending write callbacks, then closes the stores. A writer job still running after the drain timeout keeps the keyword index and the vector store open: closing either would cut the job's writes short (#1896). They then keep their connections and writer locks until the job ends and they are collected, or the process exits, and `index_close_skipped` is logged. A later `close()` closes them once the job has ended. The collaborators passed to the constructor (`git_strategy`, `on_write`, `embedding_provider`, `summarizer`) belong to whoever built them and are not closed here (#1765): close them after the vault, so a flushed push follows the drained commits. The store a vault built for itself, having been given none, is the vault's and is closed here (#2504).
