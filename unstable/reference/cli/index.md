# Command line

`serve` runs the server, and the `admin` group holds the commands that write: `admin index`, `admin reindex`, `admin embeddings import` and `admin repair-log`, which removes the frontmatter blocks old releases stacked in a `log.md` ([Repairing legacy log frontmatter](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/okf/#repairing-legacy-log-frontmatter)). The first three's former top-level names, `index`, `reindex` and `embeddings import`, still work and name the new form on stderr. Every other command only reads. `admin index`, `admin reindex` and `search` work on the vault and its index directly, without a server; `search` and the reader commands below can also query a hosted MCP endpoint (see [Search a hosted vault](#search-a-hosted-vault)). They read the same `MARKDOWN_VAULT_MCP_*` settings as `serve`, and `--source-dir` and `--index-path` override the vault and index locations. `admin index` and `admin reindex` also bring the embeddings up to date when an [embedding provider](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/embeddings/index.md) is configured and an index path, an embeddings path or a [PostgreSQL store](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/postgresql/index.md) keeps them. Only one process writes the embeddings at a time, so while a running server writes the same store they stop with an error saying the store "is being written by another process. Stop the server first, then run reindex again." (or `admin index`) and leave the embeddings as they were; for PostgreSQL the server's writer lease on the schema is what holds it. The keyword index is locked the same way, by `index.db.lock` beside it, so they stop with the same error before writing either store and leave both as they were, as `admin embeddings import` does. `admin reindex` also exits 1 without reindexing when the vault folder is empty while the index holds notes, as when its volume is not mounted, and so does `admin index` without `--force` when it has to rebuild the index, as after a settings change. `admin embeddings import` copies vectors from another store into the configured one ([Moving vectors between stores](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/embeddings/#moving-vectors-between-stores)). Without an index path, `search` indexes the vault in memory for that one query and writes no file, not even one `MARKDOWN_VAULT_MCP_STATE_PATH` names, and loads the vectors stored at `MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH` instead of embedding the vault for the query. With neither path set and no PostgreSQL store, `--mode semantic` or `hybrid` with an [embedding provider](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/embeddings/index.md) configured embeds the whole vault for the query, which a paid provider bills each time. With a PostgreSQL store, `search` reads the vectors from the database and embeds only the query. With an index path, `search` only reads the stored index and its vectors, which `admin index` and `admin reindex` keep current; it never rebuilds an index a running server may share, and writes nothing to it. It ranks with the `MARKDOWN_VAULT_MCP_FTS_WEIGHTS` stored in the index, not the shell's, and stops with an error when no index is at the path. Stored vectors are never rebuilt either: when they were built with other embedding settings than the shell's, or are damaged, `--mode semantic` or `hybrid` stops with an error and leaves them as they are.

### Search a hosted vault

```
markdown-vault-mcp search "release notes" --server https://vault.example/proxy/mcp --json
```

Use `--mode auto` to let the vault choose its configured search mode; the CLI still defaults to keyword. Explicit semantic or hybrid requests fail when vectors are unavailable. Repeat `--filter KEY=VALUE` for frontmatter predicates that all must match. Values are strings and can contain equals signs; duplicate keys fail. Filters use the vault's existing indexed-field and OKF rules. For the missing-type selector, use the [MCP tools or library](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/okf/index.md).

```
markdown-vault-mcp search "release notes" --filter tags=release --chunks-per-file 2 --snippet-words 40 --agent
```

`--chunks-per-file` requires at least one section; `--snippet-words` accepts zero for full indexed sections. Unset values use the vault's defaults. `--wait-for-pending-writes` asks a remote server to drain its writer within the client deadline. Local reads have no server writer to wait for and do not claim a fresh shared index.

`--json` keeps the grouped-result array, including sections, frontmatter and optional OKF annotations. `frontmatter_error` says why a note's frontmatter could not be read, and is `null` for any other note. A stale remote result adds a warning on stderr. `--agent` conflicts with `--json` and emits one `OK search` header followed by one escaped JSON record per note. The header includes count, requested mode, actual modes observed in hits, and `index_stale=true`, `false` or `unknown`. Empty results cannot establish an actual mode; local index freshness is unknown. Printable Unicode remains readable and control characters cannot inject terminal commands or extra records. Human output keeps the existing path, score and title layout.

Older servers can still accept the original search arguments. Requesting an option their tool schema lacks fails explicitly; the client never drops it or retries locally.

Pass the complete MCP URL, including its path. `--server` overrides `MARKDOWN_VAULT_MCP_SERVER_URL`, then the client profile's URL. `--local` bypasses that selection and conflicts with explicit `--server`. `--source-dir` requires local mode. Remote search never opens a local vault or resolves its embedding provider. `serve` and the `admin` commands remain local and reject `--server`.

The optional profile is `$XDG_CONFIG_HOME/markdown-vault-mcp/client.toml`, defaulting to `~/.config/markdown-vault-mcp/client.toml`. `MARKDOWN_VAULT_MCP_CLIENT_CONFIG` selects another file; a missing selected file, malformed TOML or unknown field fails. An absent default file is fine.

```
[remote]
url = "https://vault.example/proxy/mcp"
token_env = "VAULT_ACCESS_TOKEN"
timeout_seconds = 30
```

Inject the bearer token into the named environment variable before running the command; keep token values out of the profile. A nonempty `MARKDOWN_VAULT_MCP_CLIENT_TOKEN` overrides `token_env`. An empty or unset client-token variable leaves `token_env` in effect; a missing or empty named variable fails. Without a selected credential, unauthenticated servers work. The client never reuses the server's `BEARER_TOKEN` or provider keys. An already obtained OIDC access token works as a bearer token; interactive login and refresh are outside this CLI.

`--timeout` overrides the profile's positive finite deadline, default 30 seconds, including connection initialization. Interrupts close the transport and exit 130. Invalid options exit 2; connection, capability and server failures exit 1. A failed remote read never falls back locally. URLs must use HTTP(S). User information and query strings are refused, as are fragments. Certificate verification stays enabled and credentials stay on the endpoint's origin. See the [security model](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/security-model/index.md).

Search keeps keyword mode and the bare JSON result array by default. Unknown server arguments fail explicitly rather than dropping filters.

### Read and explore notes

The reader commands share `--server`, `--local`, `--source-dir`, `--timeout`, `--json` and `--agent`. A configured client profile or client environment selects the endpoint for every command. `--source-dir` needs local mode when a remote endpoint is configured.

```
markdown-vault-mcp read Journal/today.md --server https://vault.example/mcp
markdown-vault-mcp read Journal/today.md --section Decisions --json
markdown-vault-mcp list --folder Journal --filter tags=release --agent
markdown-vault-mcp folders --json
markdown-vault-mcp tags --field tags --json
markdown-vault-mcp stats --json
markdown-vault-mcp recent --limit 10 --folder Journal --json
markdown-vault-mcp toc Journal --max-notes 20 --max-level 2 --json
markdown-vault-mcp similar Journal/today.md --limit 5 --json
markdown-vault-mcp context Journal/today.md --similar-limit 0 --json
```

`read` accepts `--revision` for historical notes. Whole-note and attachment reads retain the server's size limits; use `--section` to read part of a large note. Only `read --json` returns attachment base64. Human and agent attachment reads show metadata, with no binary content. Whole-note OKF reads include sources, and context includes applicable conventions.

`list` supports `--pattern`, repeated frontmatter filters and `--include-attachments`. Empty `--folder ""` selects root notes; other folder values select a subtree. `toc` reports subtree truncation. `similar` requires stored vectors and never builds embeddings. Local indexed reads use an existing disk index without changing it, or build a temporary in-memory keyword index when no index path is configured. Local reads resolve relative or symlinked source directories before opening the existing checkout, without cloning or synchronizing a managed Git source. Indexed reader commands accept `--wait-for-pending-writes` for the remote server; local freshness remains unknown.

Graph commands use the same connection and output options:

```
markdown-vault-mcp links to Journal/today.md --server https://vault.example/mcp
markdown-vault-mcp links from Journal/today.md --limit 10 --json
markdown-vault-mcp links broken --folder Journal --json
markdown-vault-mcp links orphans --agent
markdown-vault-mcp links hubs --limit 10 --json
markdown-vault-mcp links path Journal/today.md Ideas/topic.md --max-depth 3 --json
```

Paths are exact and case-sensitive. Backlinks and outlinks return all links unless limited; hubs default to 10 notes. Broken-link folders select a subtree, while `--folder ""` selects root notes. Connection paths follow links in either direction, with depth clamped to 1 through 10. Disconnected notes return a successful object with `found: false`, an empty `path` and `hops: -1`; missing endpoints fail. All six commands accept `--wait-for-pending-writes` for remote reads.

### Query exact note populations

```
markdown-vault-mcp query metadata "release" --server https://vault.example/mcp --limit 20 --offset 20 --json
markdown-vault-mcp query body "release" --chunks-per-file 2 --snippet-words 40 --agent
markdown-vault-mcp query note Journal/today.md "release" --snippet-words 0 --json
markdown-vault-mcp query count "release" --scope body --filter tags=release --json
markdown-vault-mcp query aggregate "release" --scope body --by tag --field tags --limit 10 --json
```

These commands share the connection, authentication and output options above. They require a server exposing `query_documents`, `count_documents` and `aggregate_documents`. An older server fails explicitly; no remote failure retries against local files.

`query metadata` matches indexed paths, titles, headings and configured summaries, without body excerpts. Its query can be blank to enumerate notes. `query body` requires a keyword expression and returns bounded matching sections. `query note` requires an exact case-sensitive note path and a body expression; it has no document offset or limit. Section limits default to 2, excerpt limits to 200 words; zero words returns the full indexed section. Metadata and body pages default to 20 notes (range 1-1000). Their offset must be nonnegative.

Page envelopes retain `items`, `total`, `offset`, `limit` and `truncated`. Total counts distinct matching notes before pagination, even when several sections match. Pages are live views: concurrent writes can move notes between offsets. Use `read` for the complete note.

`query count` and `query aggregate` accept a blank query and `--scope all`, `metadata` or `body` (default `all`). Both require keyword mode; semantic and hybrid populations are refused. Their totals cover all matches, independently of output limits. Aggregate `--by folder`, `tag` or `month` groups by folder, indexed field value or UTC modification month. Its limit defaults to 50 buckets and never limits input notes. Tag grouping reports missing values separately and may return a null bucket; multi-value bucket counts can sum above total.

All five accept `--folder`, `--pattern`, repeated `--filter KEY=VALUE`, and RFC3339 `--modified-after` / `--modified-before` bounds with timezones. The lower bound is inclusive, the upper exclusive. Empty folder selects root notes; patterns use case-sensitive glob wildcards. Page, count and aggregate commands also accept exact `--path`; `query note` takes its path positionally. Filters require configured indexed fields. Computed OKF fields (`status`, `stale`, `trust_tier`) are refused here; existing ranked `search` keeps its OKF filter behavior.

JSON keeps the original native envelope, including optional OKF page annotations. Text shows escaped JSON. Agent output has one object record and header `count=1`, including when total is zero; matching population remains in that object's `total`. Remote freshness comes from one server observation in both payload and header. Local freshness is unknown and no false freshness value is inserted into the payload. Local queries adopt a configured completed disk index without rebuilding it; with no index path, they build a temporary in-memory keyword index. Exact local queries do not initialize embedding or summarization providers, including when provider settings are present.

Path discovery uses the same local or hosted connection:

```
markdown-vault-mcp query path "research/incentves" --fuzzy --server https://vault.example/mcp --agent
markdown-vault-mcp query path "topic" --folder research --filter tags=reference --limit 20 --json
```

`query path` validates the raw query between 1 and 256 Unicode code points. Exact paths precede literal prefixes and matches within a path, using Unicode case folding, followed by optional bounded ASCII typo matching. `--folder ""` selects root notes; repeated indexed-field filters use AND. Computed OKF fields are refused on this exact metadata surface. See [`search_paths`](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/tools/reader/#search_paths) for matching limits and coverage.

The full result remains one object with `items`, `coverage`, `reasons` and `truncated`; remote results also retain observed `index_stale`. Agent output has one object record and `count=1`, plus escaped typed coverage/truncation receipts. Coverage describes the approximate pass; truncation describes omitted known matches. A limited empty result does not establish absence. Local path reads use indexed metadata without constructing embedding or summarization providers or loading vector sidecars. Follow a returned path with `read`, `read --section`, `similar`, `context` or a graph command. Local freshness remains unknown.

Generic markdown vault MCP with hybrid search

## `markdown-vault-mcp serve`

Run the MCP server.

| Option        | Env var | Default | Description                                                               |
| ------------- | ------- | ------- | ------------------------------------------------------------------------- |
| `--transport` |         | stdio   | MCP transport (stdio / http / sse).                                       |
| `--host`      |         |         | Bind host (http only; default: $`MARKDOWN_VAULT_MCP_HOST` or 127.0.0.1).  |
| `--port`      |         |         | Bind port (http only; default: $`MARKDOWN_VAULT_MCP_PORT` or 8000).       |
| `--http-path` |         |         | Mount path (http only, default: $`MARKDOWN_VAULT_MCP_HTTP_PATH` or /mcp). |

## `markdown-vault-mcp search`

Search the local vault or a hosted MCP server.

| Argument | Description   |
| -------- | ------------- |
| `QUERY`  | Search query. |

| Option                      | Env var | Default | Description                                                          |
| --------------------------- | ------- | ------- | -------------------------------------------------------------------- |
| `--source-dir`              |         |         | Path to markdown vault (overrides $`MARKDOWN_VAULT_MCP_SOURCE_DIR`). |
| `-n`                        |         | 10      | Max results (default: 10).                                           |
| `-m`                        |         | keyword | keyword / semantic / hybrid / auto (default: keyword).               |
| `--folder`                  |         |         | Restrict to folder.                                                  |
| `--json`                    |         | False   | Output results as JSON.                                              |
| `--agent`                   |         | False   | Output an agent header and escaped JSON records.                     |
| `--filter`                  |         |         | Repeat KEY=VALUE frontmatter filters (AND).                          |
| `--chunks-per-file`         |         |         | Maximum matching sections per note.                                  |
| `--snippet-words`           |         |         | Snippet width in words; 0 returns full indexed sections.             |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes.                         |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.                                    |
| `--local`                   |         | False   | Use the local vault despite a client profile.                        |
| `--timeout`                 |         |         | Remote operation deadline in seconds (default 30).                   |

## `markdown-vault-mcp read`

Read a note, section, revision or allowed attachment.

| Argument | Description                             |
| -------- | --------------------------------------- |
| `PATH`   | Vault-relative note or attachment path. |

| Option         | Env var | Default | Description                                                          |
| -------------- | ------- | ------- | -------------------------------------------------------------------- |
| `--section`    |         |         | Read one note section.                                               |
| `--revision`   |         |         | Read a historical note revision.                                     |
| `--source-dir` |         |         | Local vault directory.                                               |
| `--server`     |         |         | Complete hosted MCP endpoint URL.                                    |
| `--local`      |         | False   | Override a configured remote endpoint.                               |
| `--timeout`    |         |         | Remote deadline in seconds.                                          |
| `--json`       |         | False   | Return the original structured payload, including attachment base64. |
| `--agent`      |         | False   | Return escaped agent records; omit attachment bytes.                 |

## `markdown-vault-mcp list`

List note metadata with optional folder, glob and frontmatter filters.

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--folder`                  |         |         | Folder subtree; empty selects root notes.    |
| `--pattern`                 |         |         | Path glob, such as Journal/\*.md.            |
| `--include-attachments`     |         | False   | Include allowed attachment metadata.         |
| `--filter`                  |         |         | Repeat KEY=VALUE predicates (AND).           |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return structured metadata.                  |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp folders`

List indexed vault folders.

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return structured values.                    |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp stats`

Inspect vault statistics and search capabilities.

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return structured values.                    |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp tags`

List values of an indexed frontmatter field.

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--field`                   |         | tags    | Indexed frontmatter field to enumerate.      |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return structured values.                    |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp recent`

List recently modified notes.

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--limit`                   |         | 20      | Maximum notes (default 20).                  |
| `--folder`                  |         |         | Folder subtree; empty selects root notes.    |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return structured metadata.                  |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp toc`

Inspect note headings or a bounded folder outline.

| Argument | Description                 |
| -------- | --------------------------- |
| `PATH`   | Note path or folder prefix. |

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--max-level`               |         |         | Maximum heading level.                       |
| `--max-notes`               |         | 200     | Maximum subtree notes (default 200).         |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return structured headings and truncation.   |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp similar`

Find neighbors using existing stored vectors; never build embeddings.

| Argument | Description     |
| -------- | --------------- |
| `PATH`   | Seed note path. |

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--limit`                   |         | 10      | Maximum notes (default 10).                  |
| `--folder`                  |         |         | Folder subtree; empty selects root notes.    |
| `--filter`                  |         |         | Repeat KEY=VALUE predicates (AND).           |
| `--chunks-per-file`         |         |         | Maximum sections per note.                   |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return structured neighbors and sections.    |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp context`

Collect note links, neighbors, folder peers and conventions.

| Argument | Description |
| -------- | ----------- |
| `PATH`   | Note path.  |

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--similar-limit`           |         | 5       | Similar notes; 0 skips them (default 5).     |
| `--link-limit`              |         | 10      | Backlink and outlink limits (default 10).    |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return the structured context dossier.       |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp links`

Follow and audit the links between notes.

## `markdown-vault-mcp links to`

List notes linking to an exact note path.

| Argument | Description                     |
| -------- | ------------------------------- |
| `PATH`   | Exact case-sensitive note path. |

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--limit`                   |         |         | Maximum links; omit for all.                 |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return native structured values.             |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp links from`

List a note's links, including missing targets.

| Argument | Description                     |
| -------- | ------------------------------- |
| `PATH`   | Exact case-sensitive note path. |

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--limit`                   |         |         | Maximum links; omit for all.                 |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return native structured values.             |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp links broken`

List links whose note targets are missing.

| Option                      | Env var | Default | Description                                    |
| --------------------------- | ------- | ------- | ---------------------------------------------- |
| `--folder`                  |         |         | Source folder subtree; empty means root notes. |
| `--source-dir`              |         |         | Local vault directory.                         |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.              |
| `--local`                   |         | False   | Override a configured remote endpoint.         |
| `--timeout`                 |         |         | Remote deadline in seconds.                    |
| `--json`                    |         | False   | Return native structured values.               |
| `--agent`                   |         | False   | Return escaped agent records.                  |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes.   |

## `markdown-vault-mcp links orphans`

List all notes without inbound or outbound links.

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return native structured values.             |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp links hubs`

List the notes with the most inbound links.

| Option                      | Env var | Default | Description                                  |
| --------------------------- | ------- | ------- | -------------------------------------------- |
| `--limit`                   |         | 10      | Maximum notes, ranked by backlink count.     |
| `--source-dir`              |         |         | Local vault directory.                       |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.            |
| `--local`                   |         | False   | Override a configured remote endpoint.       |
| `--timeout`                 |         |         | Remote deadline in seconds.                  |
| `--json`                    |         | False   | Return native structured values.             |
| `--agent`                   |         | False   | Return escaped agent records.                |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes. |

## `markdown-vault-mcp links path`

Find the shortest undirected link path between two notes.

| Argument | Description                                 |
| -------- | ------------------------------------------- |
| `SOURCE` | Exact case-sensitive starting note path.    |
| `TARGET` | Exact case-sensitive destination note path. |

| Option                      | Env var | Default | Description                                    |
| --------------------------- | ------- | ------- | ---------------------------------------------- |
| `--max-depth`               |         | 10      | Maximum hops; native traversal clamps to 1-10. |
| `--source-dir`              |         |         | Local vault directory.                         |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.              |
| `--local`                   |         | False   | Override a configured remote endpoint.         |
| `--timeout`                 |         |         | Remote deadline in seconds.                    |
| `--json`                    |         | False   | Return native structured values.               |
| `--agent`                   |         | False   | Return escaped agent records.                  |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes.   |

## `markdown-vault-mcp query`

Exact queries over every matching note, without ranking.

## `markdown-vault-mcp query metadata`

Query indexed note metadata without body excerpts.

| Argument | Description                                          |
| -------- | ---------------------------------------------------- |
| `QUERY`  | Metadata keyword expression; blank enumerates notes. |

| Option                      | Env var | Default | Description                                          |
| --------------------------- | ------- | ------- | ---------------------------------------------------- |
| `--path`                    |         |         | Case-sensitive exact note path.                      |
| `--offset`                  |         | 0       | Live-view note offset.                               |
| `--limit`                   |         | 20      | Maximum returned notes.                              |
| `--folder`                  |         |         | Folder subtree; empty selects root notes.            |
| `--pattern`                 |         |         | Case-sensitive path glob.                            |
| `--filter`                  |         |         | Repeat unique KEY=VALUE predicates (AND).            |
| `--modified-after`          |         |         | Inclusive modification bound, RFC3339 with timezone. |
| `--modified-before`         |         |         | Exclusive modification bound, RFC3339 with timezone. |
| `--source-dir`              |         |         | Local vault directory.                               |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.                    |
| `--local`                   |         | False   | Override a configured remote endpoint.               |
| `--timeout`                 |         |         | Remote deadline in seconds.                          |
| `--json`                    |         | False   | Return the original structured payload.              |
| `--agent`                   |         | False   | Return escaped agent records.                        |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes.         |

## `markdown-vault-mcp query body`

Query note bodies with bounded matching sections.

| Argument | Description              |
| -------- | ------------------------ |
| `QUERY`  | Body keyword expression. |

| Option                      | Env var | Default | Description                                          |
| --------------------------- | ------- | ------- | ---------------------------------------------------- |
| `--path`                    |         |         | Case-sensitive exact note path.                      |
| `--offset`                  |         | 0       | Live-view note offset.                               |
| `--limit`                   |         | 20      | Maximum returned notes.                              |
| `--chunks-per-file`         |         | 2       | Maximum matching sections per note.                  |
| `--snippet-words`           |         | 200     | Excerpt words; zero returns the full section.        |
| `--folder`                  |         |         | Folder subtree; empty selects root notes.            |
| `--pattern`                 |         |         | Case-sensitive path glob.                            |
| `--filter`                  |         |         | Repeat unique KEY=VALUE predicates (AND).            |
| `--modified-after`          |         |         | Inclusive modification bound, RFC3339 with timezone. |
| `--modified-before`         |         |         | Exclusive modification bound, RFC3339 with timezone. |
| `--source-dir`              |         |         | Local vault directory.                               |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.                    |
| `--local`                   |         | False   | Override a configured remote endpoint.               |
| `--timeout`                 |         |         | Remote deadline in seconds.                          |
| `--json`                    |         | False   | Return the original structured payload.              |
| `--agent`                   |         | False   | Return escaped agent records.                        |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes.         |

## `markdown-vault-mcp query note`

Query body sections within exactly one note.

| Argument | Description                     |
| -------- | ------------------------------- |
| `PATH`   | Case-sensitive exact note path. |
| `QUERY`  | Body keyword expression.        |

| Option                      | Env var | Default | Description                                          |
| --------------------------- | ------- | ------- | ---------------------------------------------------- |
| `--chunks-per-file`         |         | 2       | Maximum matching sections per note.                  |
| `--snippet-words`           |         | 200     | Excerpt words; zero returns the full section.        |
| `--folder`                  |         |         | Folder subtree; empty selects root notes.            |
| `--pattern`                 |         |         | Case-sensitive path glob.                            |
| `--filter`                  |         |         | Repeat unique KEY=VALUE predicates (AND).            |
| `--modified-after`          |         |         | Inclusive modification bound, RFC3339 with timezone. |
| `--modified-before`         |         |         | Exclusive modification bound, RFC3339 with timezone. |
| `--source-dir`              |         |         | Local vault directory.                               |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.                    |
| `--local`                   |         | False   | Override a configured remote endpoint.               |
| `--timeout`                 |         |         | Remote deadline in seconds.                          |
| `--json`                    |         | False   | Return the original structured payload.              |
| `--agent`                   |         | False   | Return escaped agent records.                        |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes.         |

## `markdown-vault-mcp query count`

Count distinct notes across the complete matching population.

| Argument | Description                                          |
| -------- | ---------------------------------------------------- |
| `QUERY`  | Keyword expression; blank counts all matching notes. |

| Option                      | Env var | Default | Description                                          |
| --------------------------- | ------- | ------- | ---------------------------------------------------- |
| `--scope`                   |         | all     | Lexical population: all, metadata or body.           |
| `--mode`                    |         | keyword | Exact populations support keyword mode only.         |
| `--path`                    |         |         | Case-sensitive exact note path.                      |
| `--folder`                  |         |         | Folder subtree; empty selects root notes.            |
| `--pattern`                 |         |         | Case-sensitive path glob.                            |
| `--filter`                  |         |         | Repeat unique KEY=VALUE predicates (AND).            |
| `--modified-after`          |         |         | Inclusive modification bound, RFC3339 with timezone. |
| `--modified-before`         |         |         | Exclusive modification bound, RFC3339 with timezone. |
| `--source-dir`              |         |         | Local vault directory.                               |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.                    |
| `--local`                   |         | False   | Override a configured remote endpoint.               |
| `--timeout`                 |         |         | Remote deadline in seconds.                          |
| `--json`                    |         | False   | Return the original structured payload.              |
| `--agent`                   |         | False   | Return escaped agent records.                        |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes.         |

## `markdown-vault-mcp query aggregate`

Group the complete matching note population into bounded buckets.

| Argument | Description                                            |
| -------- | ------------------------------------------------------ |
| `QUERY`  | Keyword expression; blank includes all matching notes. |

| Option                      | Env var | Default | Description                                          |
| --------------------------- | ------- | ------- | ---------------------------------------------------- |
| `--by`                      |         |         | Group by folder, tag or month.                       |
| `--field`                   |         | tags    | Indexed field for tag grouping.                      |
| `--limit`                   |         | 50      | Maximum output buckets; never caps matching notes.   |
| `--scope`                   |         | all     | Lexical population: all, metadata or body.           |
| `--mode`                    |         | keyword | Exact populations support keyword mode only.         |
| `--path`                    |         |         | Case-sensitive exact note path.                      |
| `--folder`                  |         |         | Folder subtree; empty selects root notes.            |
| `--pattern`                 |         |         | Case-sensitive path glob.                            |
| `--filter`                  |         |         | Repeat unique KEY=VALUE predicates (AND).            |
| `--modified-after`          |         |         | Inclusive modification bound, RFC3339 with timezone. |
| `--modified-before`         |         |         | Exclusive modification bound, RFC3339 with timezone. |
| `--source-dir`              |         |         | Local vault directory.                               |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.                    |
| `--local`                   |         | False   | Override a configured remote endpoint.               |
| `--timeout`                 |         |         | Remote deadline in seconds.                          |
| `--json`                    |         | False   | Return the original structured payload.              |
| `--agent`                   |         | False   | Return escaped agent records.                        |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes.         |

## `markdown-vault-mcp query path`

Discover exact paths before optional bounded typo matches.

| Argument | Description                           |
| -------- | ------------------------------------- |
| `QUERY`  | Literal path text, 1-256 code points. |

| Option                      | Env var | Default | Description                                    |
| --------------------------- | ------- | ------- | ---------------------------------------------- |
| `--fuzzy`                   |         | False   | Try bounded ASCII typo matching.               |
| `--folder`                  |         |         | Folder subtree; empty selects root notes.      |
| `--filter`                  |         |         | Indexed frontmatter KEY=VALUE; repeat for AND. |
| `--limit`                   |         | 100     | Maximum returned notes, 1-1000 (default 100).  |
| `--source-dir`              |         |         | Local vault directory.                         |
| `--server`                  |         |         | Complete hosted MCP endpoint URL.              |
| `--local`                   |         | False   | Override a configured remote endpoint.         |
| `--timeout`                 |         |         | Remote deadline in seconds.                    |
| `--json`                    |         | False   | Return the full native object.                 |
| `--agent`                   |         | False   | Return escaped agent records.                  |
| `--wait-for-pending-writes` |         | False   | Wait for the remote server's pending writes.   |

## `markdown-vault-mcp admin`

Commands that write the index, the stored vectors or the vault.

## `markdown-vault-mcp admin index`

Build the full-text search index.

| Option         | Env var | Default | Description                                                             |
| -------------- | ------- | ------- | ----------------------------------------------------------------------- |
| `--source-dir` |         |         | Path to markdown vault (overrides $`MARKDOWN_VAULT_MCP_SOURCE_DIR`).    |
| `--index-path` |         |         | Path to SQLite index file (overrides $`MARKDOWN_VAULT_MCP_INDEX_PATH`). |
| `--force`      |         | False   | Drop and rebuild the index from scratch.                                |

## `markdown-vault-mcp admin reindex`

Incrementally reindex the vault.

| Option         | Env var | Default | Description                                                                                                                                                                                       |
| -------------- | ------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--source-dir` |         |         | Path to markdown vault (overrides $`MARKDOWN_VAULT_MCP_SOURCE_DIR`).                                                                                                                              |
| `--index-path` |         |         | Path to SQLite index file (overrides $`MARKDOWN_VAULT_MCP_INDEX_PATH`).                                                                                                                           |
| `--force`      |         | False   | Drop the index and re-parse every file, ignoring change detection. An upgrade that changes extraction rebuilds by itself on the next run; use this only for an index you have reason to distrust. |

## `markdown-vault-mcp admin repair-log`

Preview, then remove, frontmatter blocks stacked at the start of a log.md.

Versions 4.1.0 and 4.2.0-rc.0 could repeat a log's frontmatter block. By default the command prints the exact repeats it would remove. Review them, since identical blocks can be written on purpose. Applying keeps the complete original as log.md.frontmatter-repair.bak beside the log.

| Argument | Description                                                        |
| -------- | ------------------------------------------------------------------ |
| `PATH`   | Vault-relative path of the affected log.md, such as guides/log.md. |

| Option         | Env var | Default | Description                                                                                        |
| -------------- | ------- | ------- | -------------------------------------------------------------------------------------------------- |
| `--source-dir` |         |         | Path to markdown vault (overrides $`MARKDOWN_VAULT_MCP_SOURCE_DIR`).                               |
| `--apply`      |         |         | Remove the blocks the preview showed, for the etag it printed; refused when the log changed since. |

## `markdown-vault-mcp admin embeddings`

Move embeddings between vector stores.

## `markdown-vault-mcp admin embeddings import`

Copy vectors from another store into the configured one, embedding only what it lacks.

| Option           | Env var | Default | Description                                                                                                                 |
| ---------------- | ------- | ------- | --------------------------------------------------------------------------------------------------------------------------- |
| `--from`         |         |         | The store to copy vectors from: numpy, sqlite or postgres.                                                                  |
| `--from-path`    |         |         | Base path of a numpy or sqlite source (default: the configured embeddings base).                                            |
| `--from-schema`  |         |         | Schema of a postgres source (default: the configured schema).                                                               |
| `--from-dsn-env` |         |         | Environment variable holding a postgres source's connection string (default: $`MARKDOWN_VAULT_MCP_EMBEDDING_POSTGRES_DSN`). |
| `--dry-run`      |         | False   | Count what would be copied and embedded; write nothing.                                                                     |
