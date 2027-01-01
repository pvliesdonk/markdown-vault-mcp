---
last_edited: 2026-11-14
---

# markdown-vault-mcp: Design Specification v2

> Generic markdown vault MCP with hybrid search.

## OKF direction and implementation status

The adopted [OKF north star](okf-north-star.md) governs the intended OKF end
state. Its [roadmap](okf-roadmap.md) records the sequence from the current
implementation. Descriptions of current OKF behavior below remain the
implementation baseline; conflicting earlier policy decisions, including decision 25's exact
three-switch design, are superseded as targets. Each implementation change
updates the affected behavior sections; this adoption does not change runtime
behavior.

## Terminology

This spec uses the following terms consistently:

- **Document**: a single `.md` file in the vault. The primary term used
  throughout this spec.
- **Folder**: a subdirectory within `source_dir`, represented as a
  `/`-separated relative path (such as `Journal/2024`). The root of `source_dir`
  is represented as an empty string `""`.
- **Chunk**: a portion of a document, typically a section under a heading.
  Stored in the `sections` database table.
- **Tag**: a key-value pair from document frontmatter, stored in the
  `document_tags` table for indexed filtering.

In code: `ParsedNote` (scanner output), `Chunk` (section of a document),
`sections` (database table name).

## Problem

`pvliesdonk/if-craft-corpus` has a well-tested search stack (FTS5 + vector
embeddings + FastMCP server) that is coupled to the IF corpus domain. The same
infrastructure is needed for serving an Obsidian vault (or any directory of
markdown files) over MCP. Rather than duplicating code, extract the generic
layer into a reusable package. The corpus becomes just one instance; a personal
vault becomes another.

## Use Cases

1. **Obsidian vault** (`pvliesdonk/obsidian.md`, private): personal knowledge
   base served over MCP with read/write support and optional git-backed sync.
2. **IF Craft Corpus** (`pvliesdonk/if-craft-corpus`): read-only curated
   vault with domain-specific tools, strict frontmatter requirements.
3. **Python library**: direct use as a search API (such as wrapping as a LangChain
   tool by downstream projects like QuestFoundry). The `Vault` class is
   the primary interface; MCP is one consumer, not the only one. Other
   libraries (LangChain, LlamaIndex, and so on) may wrap `Vault` directly.

The installed library advertises its inline annotations with
`markdown_vault_core/py.typed` (#1911). The wheel must let a type checker accept
a correctly typed `EmbeddingProvider` subclass and reject an incorrect return
annotation in a consumer outside the source tree. The external packaging rule
is recorded in [Python packaging boundaries](reference/python-packaging-boundaries.md).

## Shared Infrastructure

Generic FastMCP infrastructure (auth providers, the request-logging
middleware, the logging bootstrap, jobs, transfer links, health routes, server
info, the instructions builder, `ServerConfig`) came from the
`fastmcp-pvl-core` PyPI package and was folded into this package in the 015
pvl-core-fold (#2241); `docs/design/module-map.md` lists the modules. The
domain config composes `ServerConfig` (never inheritance). See `make_server()` in `src/markdown_vault_mcp/server.py` for the
assembled call graph.

Design spec: `docs/superpowers/specs/2026-04-20-fastmcp-core-and-copier-template-design.md`.
Adoption plan: `docs/superpowers/plans/2026-04-20-fastmcp-pvl-core-extraction.md`.

## Architecture

Two packages, one dependency edge (eventual):

```
markdown-vault-mcp (new package)
+-- scanner.py        -- file discovery, frontmatter parsing, chunking
+-- fts_index.py      -- SQLite FTS5 schema, BM25 search
+-- stores/           -- store backends: the numpy embedding store, the SQLite keyword backend
+-- providers.py      -- Ollama / OpenAI / Voyage / SentenceTransformers
+-- tracker.py        -- hash-based change detection
+-- vault.py          -- thin composition root: settings-only construction (#1225), lifecycle, wiring, facet accessors (index-write → indexing/coordinator.py)
+-- write_callback.py -- WriteCallbackDispatcher: deferred git-commit callback worker (#599)
+-- config.py         -- template-owned skeleton: flat metadata-carrying ProjectConfig fields + section-view properties + from_env, in CONFIG-* sentinels (#900, #952)
+-- config_sections/  -- domain-grouped sub-config VIEWS (git/indexing/embeddings/search/sync/content), assembled by ProjectConfig properties; no from_env of their own (#952)
|   +-- _assembly.py   -- domain config-assembly kept out of template-owned config.py: to_vault_settings/to_vault_instances (#1225), derive_max_chunk_chars, git-strategy builder, from_env value resolvers (#900, #952)
+-- server.py         -- template-owned skeleton; DOMAIN-WIRING calls _server_wiring.wire_domain (#901)
+-- _instructions.py  -- contribute_instructions: domain snippets for the instructions builder (#901)
+-- domain.py         -- Service: owns Vault lifecycle + get_vault/set_pending_config singleton (#902)
+-- _server_apps.py   -- template-owned MCP Apps scaffold; domain apps in DOMAIN-APP-* sentinels (#905)
+-- _vault_apps.py    -- domain helpers behind _server_apps sentinels: sandbox-domain + CSP + GraphView serializer (#905)
+-- cli.py            -- CLI entry point
+-- utils/
|   +-- text.py       -- text normalization and fuzzy matching
|   +-- links.py      -- link target computation and replacement
+-- managers/
|   +-- link.py       -- LinkManager: backlinks, outlinks, broken, orphans, hubs, paths
|   +-- search.py     -- SearchManager: keyword/semantic/hybrid search, list, context, stats
|   +-- index.py      -- IndexManager: build_index, reindex, dirty-path FTS refresh
|   +-- embeddings.py -- EmbeddingsManager: vector lifecycle (composed into IndexManager, #1157)
|   +-- document.py   -- DocumentManager: CRUD, attachments, path validation
|   +-- git_query.py  -- GitQueryManager: git history/diff/revision reads (#610, #1137)
+-- indexing/
|   +-- index_writer.py -- IndexWriter: single-owner FIFO writer thread + jobs/runners
|   +-- readiness.py  -- ReadinessState: query-readiness projection (#576, #1483)
|   +-- build_lifecycle.py -- BuildLifecycle: complete per-attempt outcomes (#1483)
|   +-- coordinator.py -- IndexWriteCoordinator: writer + build/async orchestration (#576)
+-- facets/
|   +-- reader.py     -- ReaderFacet: search/read/list/toc/similar/context/stats/history (#604)
|   +-- writer.py     -- WriterFacet: write/edit/delete/rename/attachments (#604)
|   +-- graph.py      -- GraphFacet: backlinks/outlinks/broken/orphans/most-linked/paths (#604); neighborhood/hub graph views (#880)
|   +-- index.py      -- IndexFacet: thin wrapper over the coordinator (#604)

ifcraftcorpus (existing, refactored later)
+-- depends on markdown-vault-mcp
+-- ships corpus/ content
+-- adds domain-specific tools (search_exemplars, list_exemplar_tags)
+-- adds subagent prompts
+-- thin wrapper: configures Vault with required_frontmatter
```

**ifcraftcorpus stays as-is** during markdown-vault-mcp development. No changes to
the existing package until a complete refactor after markdown-vault-mcp is stable.

## Reference Code

All code below lives in `pvliesdonk/if-craft-corpus`. Read these files for
patterns to follow:

| File | Reuse Strategy | Notes |
|-|-|-|
| `providers.py` | **Copy + adapt** | Rename env var prefix `IFCRAFTCORPUS_` to `MARKDOWN_VAULT_MCP_`. Fix hardcoded imports. |
| `embeddings.py` | **Copy + adapt** | Rename to `vector_index.py`. The `load()` classmethod contains a hardcoded `from ifcraftcorpus.providers import get_embedding_provider`; change it to `from markdown_vault_core.providers import get_embedding_provider` or it will raise `ImportError` at runtime. |
| `search.py` | **Adapt** | Pattern for `Vault` façade. Replace domain methods with generic API. |
| `index.py` | **Adapt** | Pattern for `fts_index.py`. Replace corpus-specific schema. Fix hybrid score bug (see RRF section). |
| `parser.py` | **Replace** | Replace with generic frontmatter + heading-based chunking using `python-frontmatter`. |
| `server.py` | **Adapt** | Replace domain tools with generic tools. Use lifespan hooks instead of lazy global singleton. |
| `cli.py` | **Adapt** | Simplify for markdown-vault-mcp. |

**Reuse strategy definitions**:
- **Copy + adapt**: copy the file as a starting point, then modify for the new
  package. Temporary code duplication accepted until ifcraftcorpus refactor.
- **Adapt**: use as a design reference; rewrite for the new package.
- **Replace**: discard and write from scratch.

## Core Design Decisions

### Document Identity

Documents are identified by their **relative path from the vault root**,
including the `.md` extension. Example: `Journal/2024-01-15.md`.

This avoids collisions between files with the same stem in different
directories (such as `Journal/2024-01-15.md` vs `Archive/2024-01-15.md`).

### Folder Derivation

The `folder` field is derived as the parent directory of the document's
relative path:

- `README.md` -> folder `""`  (root)
- `Journal/2024-01-15.md` -> folder `"Journal"`
- `Journal/2024/January/note.md` -> folder `"Journal/2024/January"`

`list_folders()` returns all distinct folder values across the vault.

### Frontmatter Handling

Frontmatter is **optional by default**. Documents without frontmatter are
indexed normally with an empty metadata dict. Title defaults to the first H1
heading, then the filename (without extension).

A YAML block is read by the YAML 1.2.2 core schema (#2415): PyYAML's C
loader with the §10.3.2 resolvers swapped in (`_yaml12.py`), chosen in
`scanner.parse_frontmatter`, the one read entry point. Only null, bool, int
and float are resolved, so `yes`, `1:30` and every untagged date or
timestamp arrive as the strings written. Every frontmatter dump passes the
same handler, whose dumper quotes a string if a YAML 1.1 or a YAML 1.2
reader would read its plain form as anything else. TOML and JSON blocks
keep their own handlers. The external rules are in
[YAML 1.2 core schema](reference/yaml-1-2-core-schema.md).

A block opens only on the first line of the file and, for YAML, only on a
line that is exactly `---`; it closes on the next line that is exactly
`---`, a CRLF ending included (OKF 0.3 §4, in every vault, #2452).
`scanner.leading_block` decides this for `parse_frontmatter`,
`strip_frontmatter_block` and the OKF audit's mapping check. A program that
uses the library calls `split_note`, which puts these together and returns the
reason instead of raising when a block does not parse. The server reads its
prompt files and the note preview's text with it. The SPA note
preview has no rule of its own: it draws the `body` that `vault_read` sends
(#3223). A block after a blank line or a leading space, or fenced by `----` or
`--- `, is body text.
python-frontmatter itself stripped the text before detecting and accepted
any run of three or more dashes with trailing whitespace. One leading
U+FEFF is an encoding signature and is skipped first, as OKF's own parser,
validator and scanner do; the spec is silent on it
([BOM before frontmatter](reference/bom-before-frontmatter.md)).

A closed block is frontmatter unless it parses to something other than
properties. A list or a plain sentence between two `---` lines is the note's
text, in every vault: it is indexed, and a tool that writes the note back
keeps it (account holder, 30 December 2026, #3071). An empty or comment-only
block stays frontmatter without keys. A block that does not parse is
unreadable frontmatter, because nothing tells a typing error in properties
from prose that is not valid YAML. The note is therefore both flagged and
taken as text (account holder, 31 December 2026, #3225): `read()` returns it
whole, block included, with no properties and the parser's reason in
`frontmatter_error`, so that an agent can see what to repair (#3253), and the
index holds the same text, with its headings, links and embeddings, and the
same reason. Repairing the block clears the flag at the next index update.
The note preview shows the reason and the block as typed, above the rest of the
text (account holder, 31 December 2026, #3223): drawn as Markdown, the block
would be one large heading.
`scanner._parse_as_indexed` is the one place that takes the block as text;
section reads and the link report reach it through `unread_as_text`. A section
read at a revision still refuses such a note. A caller that rewrites a file
from what it read, or judges it by its properties, passes the note through
`managers.document.require_frontmatter`, which refuses it: the OKF index and
log tools, and `okf_navigation`. `okf_convert_links` leaves such a note as it
is and goes on with the rest, because a wikilink in the block may be the value
of a property; its links count in `links_skipped`. Its title is the first
heading in the file, one inside the block included: a heading in prose and a YAML comment look the same there, and
the server does not guess which it was. `summarize` works from the text, so it
includes the note. The `okf` annotation is left out, because it would report
every record as missing. A parser can also fail with an error that is not its
own: PyYAML raises an `AttributeError` for a `!!timestamp` that is no timestamp
and an `IndexError` for an empty `!!float`, and a parser can raise a
`RecursionError` for a block nested too deeply (#3284). `parse_frontmatter`
turns any of them into the same error as any other bad block, without a list
of the errors a parser may raise.

The OKF audit still reports a list or a sentence between two `---` lines as
`unparseable_frontmatter`: OKF 0.3 §4 asks the block to be a mapping, and
another consumer of the bundle reads it as frontmatter. For the same reason
a folder `index.md` that opens so still counts as frontmatter there
(`index_frontmatter`) and as a nested bundle root.

Content writes serialize supplied frontmatter in caller insertion order,
including nested mappings and mappings inside lists. Edit, append, OKF
verification and git conflict marking retain surviving fields in their
existing order when they serialize a header. This preserves mapping order and
values, not comments, quoting, whitespace or arbitrary exact formatting. The
OKF stamp and `okf_verify` are the exception: they splice only the keys they
change and keep every other byte (#2419, `okf.md` §6). Every
frontmatter dump (`scanner.dump_note`, which the document writer and the OKF
writes share, and the conflict marking in `git/conflict.py`) passes
`sort_keys=False` and the YAML 1.2 handler; the pinned dependency behavior is
recorded in
[Python frontmatter serialization](reference/python-frontmatter-pyyaml.md).

**The body the index reads (#2036)**: `scanner.note_body` returns
python-frontmatter's body, which is stripped at both ends, with one repair:
the first non-blank line keeps its leading spaces and tabs. Without it, a note
opening with an indented code block (`    # x`, CommonMark §4.4) lost the
indentation, and its `#` line became an H1, the title and a chunk boundary.
Only that indentation is restored, so every other note's body, chunks and
embedding inputs are byte-identical to before. Leading blank lines and
trailing whitespace stay dropped, which CommonMark ignores. `parse_note`,
`list_section_headings`, `extract_section` and the link report all read
through it.

A `required_frontmatter` configuration option enforces specific fields:

```python
Vault(
    source_dir=Path("corpus/"),
    settings=VaultSettings(required_frontmatter=["title", "cluster"]),
)
```

- `None` (default): all `.md` files are indexed regardless of frontmatter.
- `["title", "cluster"]`: documents missing any listed field are excluded from
  the index entirely and will not be searchable. At scan completion, the
  number of skipped documents is logged at `INFO` level.

**Writes report the required fields they leave missing (#1606, #1610).** A
required field is an authoring standard, and the OKF north star settles how
the server treats one: "The server may check a stated standard and report the
findings as advice, kept apart from conformance. It never refuses or rewrites
anything because of it." So a client write that leaves a note without a
required field lands like any other, and its result names the fields as
advice in `missing_required_fields` (`WriteResult` and `EditResult`; the
`write`, `edit`, `append` and `fetch` tools and a note upload carry it). The
key is absent, or `None` in the library, when there is nothing to report. The
account holder withdrew the refusal #2633 had merged before any release:
asked to choose between keeping it, restricting it to vaults without OKF, or
accepting and reporting, they answered "3" (recorded on #1606).

The report is monotone, as the refusal was: a write that creates a note
lacking a required key, or removes a required key from a note that has it,
names those keys. A change to a note that already lacks one reports nothing,
so a note can be repaired in steps without repeating the advice, and the
report is per field: dropping `tags` from a note that has `tags` but lacks
`title` reports `tags`. `append(create_if_missing=True)` reports on the text
it creates. Each report is logged at `INFO` as
`write_missing_required_fields`, with the setting's name for the operator.
The check lives in `_required_fields.py` and runs in
`DocumentManager._finalize_content_write`, the tail `write`, `edit`, `append`
and `replace_text` share (an upload of a `.md` file, `fetch` to a `.md` path
and `okf_verify` go through `write`), on the text that will be stored, after
the OKF stamp. `replace_text` matches note bodies only, so it never removes a
key and its per-note outcome carries no report. The check tests key presence
only, as admission does, so `title: null` counts. `rename` and `move_folder`
move content without changing its keys, so they do not reach the check.
Four cases report nothing:

- A path `MARKDOWN_VAULT_MCP_INDEX_EXCLUDE` matches: the index never admits
  it, whatever it carries.
- In an active OKF bundle (`OkfState.active`, read semantics, not a grant),
  a reserved `index.md` or `log.md` inside the bundle: navigation and history
  are not concepts (OKF north star: "A concept schema applies to concepts.
  Navigation receives navigation validation"). Whether the index admits them
  is #1438.
- Under `OKF_MODE=auto`, a write of the vault-root `index.md` whose written
  frontmatter declares a usable `okf_version` (the detector's own test): that
  write makes the file the bundle root, so it is navigation even before a
  bundle is active. The OKF north star settles this: "The role is read from
  the written content, by the same rule every consumer applies, never from a
  folder or a file name beyond the names OKF reserves." Under `off` a
  declaration turns nothing on, so the file stays a note.
- A frontmatter block that does not parse: a new one is reported as nothing
  and a stored one counts as carrying no fields. The index leaves the note out
  for lacking the fields, but naming one the text holds would hide the real
  fault. The skip in `get_index_status` gives the parser's reason (#3225).

The server's own writes pass the same check and report nothing: the reserved
files it generates or appends to carry the required fields through
`ReservedFrontmatterPolicy`, and `okf_convert_links` rewrites links in notes
the index already admits, leaving their keys in place. Two writes bypass the
tail and change no key: a rename's link rewrites in other notes, and the
`log.md` repair, which keeps the opening block and removes only identical
repeats of it.

### Index exclusion (#2607)

`MARKDOWN_VAULT_MCP_INDEX_EXCLUDE` (library: `VaultSettings.exclude_patterns`)
is retrieval policy. A path one of its glob patterns matches is left out of
what the index admits: search, listings, embeddings and the link graph. It is
not access control: a tool given the exact path still reads and writes the
file. OKF bundle membership never depends on it (OKF north star, "Local
exclusion is not OKF"), and the OKF conformance audit covers matched files
(#2488). `create_from_template` lists the templates folder from disk, so a
matched templates folder still lists its templates (#2608; see
[Template listing](#template-listing-2608)). Keeping dot paths away from
clients by every route is #2602, not this setting.

The account holder chose the name on
[#1610](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1610)
(29 November 2026): "Index". `MARKDOWN_VAULT_MCP_EXCLUDE`, the earlier name,
stays a deprecated alias. Setting it logs `exclude_env_deprecated` once per
process. Setting both names to different non-empty pattern lists fails at
startup with a `ConfigurationError` naming both; the same patterns under both
names are accepted, and a blank value counts as unset. The library names keep
theirs: `IndexingConfig.exclude_patterns`, `VaultSettings.exclude_patterns`,
`Vault.exclude_patterns` and the `config://vault` key `exclude_patterns`.

### Frontmatter Filtering

Hybrid approach:

1. **`document_tags` table** (indexed) for structured filtering. An
   `indexed_frontmatter_fields` config option specifies which frontmatter keys
   get promoted into `(tag_key, tag_value)` rows. Each unique
   `(document_id, tag_key, tag_value)` tuple produces one row (duplicates in
   source lists are deduplicated). Complex types (nested dicts, objects) in
   frontmatter are stored in the JSON blob but are not indexed; only
   scalar and simple list values are indexed. `indexed_frontmatter_fields`
   is recorded in the FTS chunking provenance alongside `title_field` and
   `searchable_fields` (#649, #927), so changing it rejects the
   warm-restart short-circuit and cold-rebuilds `document_tags` for the
   whole vault once on next startup — a config-only change never alters any
   file's content hash, so the hash-based incremental `reindex()` cannot
   detect it on its own. The attachment allowlist is recorded on the same
   footing (#1333): link extraction consults it, so it too decides stored
   rows (see Link Extraction).
2. **Raw frontmatter JSON blob** stored in the `documents` table for display
   and retrieval only (not queried via index).

The `filters` parameter on `search()` generates
`document_id IN (SELECT ... FROM document_tags WHERE ...)` subqueries. This
gives O(1) indexed lookup without `json_extract()` performance problems.

**Filter semantics**: `filters` maps keys to strings. On an active OKF bundle, `type: null` selects the untyped notes `okf_stats` counts as `untyped_count`: indexed bundle members, never reserved files, whose `type` is absent, null, empty or not a non-empty string. It is evaluated after admission and does not change indexed rows. Each key-value pair is
ANDed. Example: `filters={"cluster": "fiction", "genre": "horror"}` returns
documents tagged with both `cluster=fiction` AND `genre=horror`. Multi-valued
OR queries within a single key are not supported in Phase 1; use multiple
searches and merge client-side.

### FTS5 Schema

See the [Database Schema](#database-schema) section for full DDL.

Generic columns replacing the corpus-specific `cluster`/`topics`:
`path`, `title`, `folder`, `heading`, `content`, `summary`. The trailing
`summary` column carries the newline-joined scalar values of the configured
`SEARCHABLE_FIELDS` on each document's chunk-0 row only (empty everywhere
else), making frontmatter text keyword-searchable — including `summary:term`
column filters — without perturbing per-chunk `content`. FTS5 cannot
`ALTER TABLE ADD COLUMN`, so a legacy five-column table is migrated in place
at open: dropped, recreated with six columns, and repopulated in pure SQL
from `sections`/`documents` (no filesystem rescan; the `meta` table — and
with it the warm-restart sentinel — survives).

A second table, `notes_fts_rowid_map`, bridges each `notes_fts` chunk row's
`rowid` back to its owning `document_id` so deletes can go through an
indexed rowid lookup instead of an ordinary-column scan of the
content-carrying FTS5 table (see the [Database Schema](#database-schema)
DDL, and decision 26 below for why a bridge table rather than a direct
`sections.fts_rowid` column). After the summary migration, each writable
open compares the FTS5 docsize rowid inventory with the bridge. For ordinary
writer histories, mapped rows and sections correspond in chunk order, so
exact query excerpts pair correctly. Repair bridges unbridged rows of a note
with sections and no existing bridge rows. It purges other unbridged rows:
orphans, stale rows beside a mapped generation, and rows left by a note
replaced with an empty note or tombstone. It does not validate arbitrary
corruption or detect a stale bridge pointing to a reused rowid. A read-only
open leaves repair to the next writer. The obsolete `fts_rowid_map_backfilled`
meta row remains inert in existing databases.

Domain-specific filtering (by cluster, topic, tag) happens via the
`document_tags` table, not FTS5 columns.

### Hybrid Search: Reciprocal Rank Fusion

BM25 scores (0-20+) and cosine similarity (0-1) are on incompatible scales.
Raw comparison is a latent bug carried from ifcraftcorpus.

**Solution**: Reciprocal Rank Fusion (RRF). Each result set is ranked
independently. Merged score: `1 / (k + rank)` where `k` is a constant
(typically 60). Results are sorted by summed RRF score.

This produces sensible merged rankings regardless of the raw score scales.

**What is summed.** The sum is over one chunk: a keyword row and a vector row
are the same chunk when their note, heading and text are equal. The heading
alone is not enough, because a note can repeat it and every piece of a long
section carries it; summing over those let one long section outrank a focused
note (#3212). `start_line` is not enough either, because the pieces of one long
source line share it. Two sections with the same heading and the same text stay
two hits: the first in one channel pairs with the first in the other. A long
section that matches in several pieces shows each matching piece, up to
`chunks_per_file`. While a note's embeddings lag behind an edit, a changed chunk
can appear twice, once with its old text.

**Which mode an unqualified search gets.** `mode` is optional. When the caller
omits it, `SearchManager._resolve_mode` consults the vault's configured
`default_mode` (`MARKDOWN_VAULT_MCP_DEFAULT_SEARCH_MODE`, shipped as `auto`):

| configured default | vectors available | resolves to |
|---|---|---|
| `auto` | yes / no | `hybrid` / `keyword` |
| `keyword` | either | `keyword` |
| `hybrid` | yes / no | `hybrid` / `keyword` |
| `semantic` | yes / no | `semantic` / `keyword` |

Availability is binary: FTS is always present, so there is no semantic-only
vault to resolve to. A vault that paid to build a vector index searches it
without every call site having to ask, and an operator on a metered embedding
provider pins `keyword` so unqualified searches never embed a query.

Four properties hold the resolution together:

- **A configured default degrades, never fails.** A pinned `semantic` or
  `hybrid` falls back to `keyword` on a vault without embeddings, so no
  setting can make a vault unsearchable.
- **An explicit mode is never degraded.** `semantic` and `hybrid` passed by
  the caller still reach `_require_vectors` and raise
  `EmbeddingsNotConfiguredError`. Handing back keyword results under a
  semantic label would hide the misconfiguration at the wrong layer.
- **One predicate feeds both paths.** `_vectors_available` backs
  `_require_vectors` and `_resolve_mode` alike, so what an unqualified search
  lands on cannot disagree with what an explicit request may ask for.
- **One accepted set feeds both boundaries.** The supported alias
  `DefaultSearchMode` (`types.DEFAULT_SEARCH_MODES` holds its values) is
  validated by `SearchConfig.__post_init__` on the environment route and by
  `SearchManager.__init__` on the library route. They diverged once (#1205):
  the constructor stored an unrecognised value, `_resolve_mode` returned it
  verbatim, and `search`'s dispatch — keyword, then semantic, then hybrid as
  the fallthrough — ran hybrid under a name nobody had asked for.

### Exhaustive keyword queries

`query_types.NoteQuery` describes a distinct live-note population. The concrete
keyword index exposes `query_documents`, `count_documents_matching` and
`aggregate_documents`; SQL remains in `_fts_queries.py`. These library methods
are also available through the reader facet. MCP exposes `query_documents`,
`count_documents` and `aggregate_documents` using the same indexed predicates;
internal order/pattern-mode switches remain library-only. None changes ranked
search or its computed OKF behavior. Exact queries reject
computed `status`, `stale` and `trust_tier` filters and unindexed field names.

Scopes are `metadata` (path/title/heading/configured searchable summary), `body`
(content), and `all`. FTS operators apply within one section row; duplicate
sections never inflate totals. Malformed syntax becomes quoted literal terms
before applying scope; lexical NUL input is rejected. Filters intersect exact
case-sensitive path, normalized folder boundary, path pattern, indexed scalar
or list values, and inclusive-lower/exclusive-upper RFC3339 modification bounds.
Bounds use the index's Unix float timestamp precision.

Pages default to 20 notes (maximum 1000); count and bucket projections ignore
page controls. Each page and total share one nested-safe read view, including
read-only connections. Later offset pages are live views, so indexing between
calls can shift them. Metadata items omit sections; other scopes return at most
2 sections and 200 words per section by default (0 words requests whole sections).
Text ordering is score descending/path ascending; blank ordering is modified
time descending/path ascending. Internal `order=path|folded_path` and literal
casefolded `pattern_mode=prefix|substring` support bounded path discovery without
adding SQL outside the backend. Raw path order serves candidate scans; folded
path/raw path order serves bounded direct-match selection.

All three MCP projections use the shared queryability gate and optional writer
drain. They answer with one freshness observation in payload `index_stale`,
text content and `_meta.index_stale`. Existing read payloads keep their shapes.
Query items retain OKF annotations on active bundles without changing the exact
population. Unindexed or computed fields raise deliberate request outcomes;
malformed stored JSON and unexpected database errors remain server faults.

Aggregates group the full population by folder, UTC modified month or distinct
indexed tag values. Missing tags have a null bucket and exact `missing` count;
bucket limits never narrow input. Values retain their case-sensitive identity,
ordered by count descending, casefolded key then raw key. Multi-value bucket
sums can exceed the note total. No stored derivation or index migration changes.

### Bounded path discovery

`PathQuery` and `ReaderFacet.search_paths` expose indexed metadata discovery;
MCP `search_paths` uses the same implementation and freshness/OKF envelope.
No filesystem walk, body retrieval or index migration is involved. Folder
and indexed equality filters apply to every tier; computed OKF fields remain
unsupported here. Database and stored JSON faults remain server failures.

Queries contain 1-256 Unicode codepoints before trimming surrounding whitespace;
blank and NUL queries are rejected. Exact case-sensitive paths rank first,
then literal casefolded prefixes, substrings and optional approximate matches.
Each tier sorts by `path.casefold()`, then raw path. Wildcards are literal.
Direct lookups cover the whole eligible index before approximate candidate caps.

Approximation is opt-in, with a 200ms monotonic work budget including candidate
retrieval and at most 10,000 candidates in raw path order. It splits query and
path on slash, whitespace, underscore, hyphen and dot; ASCII alphanumeric tokens
of length 3-64 are eligible. Every eligible query token must match some path
token at Levenshtein distance at most one; transposition is two edits. A query
containing non-ASCII text or no eligible token skips approximation. Unicode
still receives literal casefolded direct matching; no transliteration is used.

Results contain metadata `items`, `coverage`, `reasons` and `truncated`. Coverage
is `complete` only when the approximate population finishes, `limited` for
`candidate_limit` or `time_limit`, and `not_run` for `fuzzy_disabled` or
`ineligible_query`. Output defaults to 100 items (maximum 1000); truncation
records known matches omitted by this cap independently of approximate coverage.
A limited empty result cannot prove absence. Reads across tiers/pages are live;
concurrent writes can shift candidates, with MCP freshness indicating that race.

### Search Ranking and Snippet Truncation

Four complementary mechanisms improve result diversity and bound LLM context cost:

1. **Cap document concentration.** No single document occupies more than `chunks_per_file`
   slots in the result list, regardless of search mode. Default cap: 2.
2. **Length downweight.** Within each search channel (keyword or semantic), each chunk's
   raw score is adjusted by `score / (1 + alpha · log(chunk_count_in_doc))` before ranking
   or fusion. Long documents with many chunks slide down; short focused notes rise.
3. **Snippet truncation.** `SectionHit.content` (per section of a `GroupedResult`) is truncated to approximately
   `snippet_words` words (default 200). For keyword and hybrid results, FTS5's built-in
   `snippet()` function selects a tokenizer-aware window centered on query terms. For
   semantic-only results, a Python word-window scan picks the densest-matching window.
   A keyword snippet is matched to its section by section id, because a note can hold
   several sections of one heading (#2909).
   Full-section recovery is available via `read(path, section=heading)`, which
   reconstructs the whole section (body plus any sub-sections) from the document
   on disk regardless of how the chunker fragmented it, so a section longer than
   the chunk budget is returned intact rather than truncated to its first chunk.
4. **Adaptive heading-level chunking.** The `HeadingChunker` recursively re-splits
   oversize chunks at deeper heading levels (H1 → H6) until each fits `max_chunk_words`
   words. When heading-based refinement cannot make further progress (a leaf section
   with no deeper sub-headings, a preamble before the first heading, or a
   no-headings document), the chunker falls back to a paragraph- and word-boundary
   split so the budget is a **hard** invariant for every emitted chunk, subject to
   the `chunk_overlap_words` exception described under Chunking Strategy. Default
   threshold: 400 words. This matters for embedding providers with context limits
   (the default FastEmbed model `BAAI/bge-small-en-v1.5` exposes a 512-token
   context; `nomic-embed-text-v1.5` has 8192 tokens natively but Ollama serves it
   with `n_ctx_train=2048` by default, and both silently truncate beyond their cap).

**Config knobs:**

| Env var | Default | Description |
|-|-|-|
| `MARKDOWN_VAULT_MCP_CHUNKS_PER_FILE` | `2` | Per-document cap on result slots. |
| `MARKDOWN_VAULT_MCP_SNIPPET_WORDS` | `200` | Approximate word budget for `SectionHit.content`. `0` = no truncation. |
| `MARKDOWN_VAULT_MCP_LENGTH_DOWNWEIGHT_ALPHA` | `0.25` | Strength of length downweight. `0` disables. |
| `MARKDOWN_VAULT_MCP_MAX_CHUNK_WORDS` | `400` | Adaptive chunker threshold. Set to a large value to disable. |

**Pipeline order:** Per-channel length downweight → fuse (RRF for hybrid) → folder boost → cap per path → snippet projection → return `limit` results. In keyword/semantic modes there is no fuse step, so the folder boost applies directly to the per-channel scores; in hybrid it applies to the fused scores, immediately before per-file grouping. See **Field collapsing** below for the post-433 grouping step.

### Curated Ranking

Five opt-in knobs let an operator tune retrieval for curated vaults. With
no knob set, every default is an exact behavioural no-op; the one coupling
is knob 2, which inherits `INDEXED_FIELDS` when unset (#927), so
configuring structured filters activates it too:

1. **Title field** (`MARKDOWN_VAULT_MCP_TITLE_FIELD`). Title resolution
   consults the configured frontmatter field first, then falls back to
   `title` (when a custom field is set), the first H1 heading, and the
   filename stem. Threaded to every `parse_note` call site — including
   `DocumentManager` — so `read()` titles never diverge from search titles.
2. **Searchable frontmatter** (`MARKDOWN_VAULT_MCP_SEARCHABLE_FIELDS`).
   Scalar values of the listed fields populate the FTS `summary` column
   (chunk-0 row only), making summaries/descriptions keyword-searchable.
   When unset, defaults to `MARKDOWN_VAULT_MCP_INDEXED_FIELDS` (#927): a
   field configured for structured filtering (knob-1's `document_tags`
   sibling above) is also full-text/semantically searchable out of the box,
   with no separate config required. Set `SEARCHABLE_FIELDS` explicitly to
   diverge from that default (a narrower, wider, or disjoint field list),
   or to the sentinel `none` for no searchable fields at all — "filterable
   but not searchable" (the `CONVENTIONS_FILE=none` idiom).
   Date/time-typed values are ISO-coerced (matching `_json_default`) so they
   stay searchable and identical across the build and convergence paths.
   With `EMBED_INPUT` unset, configuring this field **also** activates
   context-enriched embeddings (`context+fields`, knob 5), so it triggers a
   one-time full re-embed on the next startup; under an explicit
   `EMBED_INPUT=body` or `context` the values stay keyword-only (#2311).
3. **Weighted BM25** (`MARKDOWN_VAULT_MCP_FTS_WEIGHTS`). Per-column weights
   are persisted into the FTS5 rank configuration
   (`INSERT INTO notes_fts(notes_fts, rank) VALUES('rank', 'bm25(...)')`)
   at init, so every `f.rank` read — including the snippet re-query — ranks
   consistently. All-`1.0`/unset writes the default `bm25()` back
   (idempotent reset). SearchConfig rejects a map in which all six effective column weights
   are 0. Omitted columns keep a weight of 1. Repeated weight keys that normalise to the same key
   must have equal weights. The weights live in the index, not the process: a
   connection already open ranks with a new value as soon as it is
   committed, so only the index's owner writes them, and a read-only open
   ranks with the stored ones (#1758; see
   `reference/sqlite-read-only-connections.md`).
4. **Folder ranking boost** (`MARKDOWN_VAULT_MCP_FOLDER_WEIGHTS`). Positive
   scores are scaled by the deepest matching folder-prefix weight in all
   three search modes, immediately before per-file grouping (post-RRF and
   multiplicative in hybrid). Query-time only; `get_similar`/`get_context`
   are deliberately unaffected.
5. **Embedding input** (`MARKDOWN_VAULT_MCP_EMBED_INPUT`, #2311). One
   value decides what reaches the embedding provider: `body` (format v1,
   the chunk content unchanged), `context` (format v2: the resolved note
   title and the chunk heading prefix every chunk) or `context+fields`
   (`context` plus, on the first chunk only, the searchable-field
   preamble). Unset, `resolve_embed_input` derives it by the rule that
   preceded the setting, so an upgrade re-embeds nothing: `context+fields`
   when the deprecated `EMBED_CONTEXT` is true or any effective
   `SEARCHABLE_FIELDS` is configured (including the set inherited from
   `INDEXED_FIELDS`, #927), else `body`. `EMBED_CONTEXT` still parses,
   logs `embed_context_env_deprecated` once per process, and
   conflicts only as `EMBED_CONTEXT=true` with `EMBED_INPUT=body` (it
   asserts the title and heading reach the embedder; `false` asserts
   nothing, because searchable fields enriched the input regardless), which
   fails at startup with a `ConfigurationError` naming both. A
   single shared `EmbedTextBuilder` (constructed once in `Vault.__init__`)
   resolves the mode at construction. Every embedding site (hot
   reindex, cold build, boot convergence, deferred flush) uses the builder,
   so convergence cannot "heal" enriched vectors back to plain; the chunk's
   preamble participates in the convergence signature so offline
   summary-only edits re-embed under `context+fields`, while under `body`
   and `context` a frontmatter-only edit that leaves the resolved title
   alone republishes the stored vectors without a provider call. The
   active format token (`v1` / `v2;fields=...`, the fields being those that
   reach the embedder, so `context` and `context+fields` over no fields
   share `v2;fields=`) is part of the embedding store's identity;
   a mismatch at open raises `StoreIncompatibleError`, which on a store the
   vault owns routes to the existing `build_embeddings(force=True)`
   self-heal. The builder keeps the whole searchable list for the keyword
   index's chunking provenance, so `EMBED_INPUT` changes no stored FTS row
   and needs no `INDEX_SEMANTICS_VERSION` bump.

`TITLE_FIELD`, `SEARCHABLE_FIELDS`, and `INDEXED_FIELDS` are recorded in
the FTS chunking provenance (alongside the embedding model and char-cap
override, #649/#927), so flipping any of them rejects the warm-restart
short-circuit and cold-rebuilds once. Absent keys read back as the
defaults, keeping pre-upgrade indexes warm under default configuration; a
deployment with `INDEXED_FIELDS` configured cold-rebuilds once on its
first post-upgrade start (the key was not tracked before #927) — which
doubles as the self-heal for any vault whose `document_tags` went stale
from an earlier untracked `INDEXED_FIELDS` change.

### Field collapsing

Adaptive chunking can produce multiple high-scoring rows from the same
document, which would otherwise dominate top-K results. The final
shaping stage of every search mode (keyword, semantic, hybrid) collapses
chunks under their parent document via `group_by_path` (in
`managers/_ranking.py`, the pure ranking-pipeline module shared by all
channels):

1. Rows arrive sorted by descending score (already length-downweighted;
   for hybrid, RRF-fused).
2. The helper walks rows, opening a new group per unseen path until
   `file_limit` groups exist; subsequent rows from a seen path append
   to the existing group up to `chunks_per_file` rows.
3. Sections within a group are sorted `(score DESC, start_line ASC,
   section_id ASC)` so ties surface in document order. The `section_id`
   key (the `sections` rowid) makes the order fully deterministic even
   when chunks share a `start_line`, such as word-split fragments of one
   oversize source line, which the adaptive chunker emits with identical
   `start_line` values.

The returned shape is `list[GroupedResult]` where each result wraps one
file with a `sections: list[SectionHit]` sub-list (length 1..N). File
score = `max(section.score)`, the MaxP aggregation established by
[PARADE](https://ar5iv.labs.arxiv.org/html/2008.09093) and used by
Elasticsearch's `collapse`, Vespa grouping, and Qdrant's
`query_points_groups` primitive.

`get_similar` and `get_context.similar` share the same collapsing core
so dossiers never re-apply the cap on top of the cap.  `get_context`
defaults to `chunks_per_file=1` for compact dossiers; `search` and
`get_similar` default to `chunks_per_file=2`.

**Length-downweight is skipped in `get_similar` / `get_context.similar`** (issue
#472). Grouping already collapses multi-chunk dominators to one entry per file;
compounding the downweight on top buries legitimately long authoritative
documents, such as a reference book scored highest by raw cosine for a similarity
query whose reference doc is a summary of that book. The three `search` modes
(keyword/semantic/hybrid) keep the downweight because their use case (query →
focused result) still benefits from biasing toward short focused docs.

Replaces the per-path cap from PR #433 (`_apply_chunks_per_doc_cap`),
which thinned duplicates but did not group them.

`get_similar` accepts the same `folder` / `filters` scoping as semantic
`search`. The frontmatter and OKF dimensions are applied post-hoc via the
shared `_post_filter_semantic_rows` helper (the vector store carries no
structured metadata, and each dimension needs a per-path lookup); the
folder scope is not, and lives solely in the store's `folder` argument
below. The
post-filter matches against full frontmatter, so — unlike keyword-mode
`search` filters — it is not limited to `indexed_frontmatter_fields`; the
candidate pool is widened (×4, floor 200) when either is active so narrow
scopes do not starve the result list.

**The folder scope is applied inside the similarity scan, not after it**
(issue #1108). Widening is a mitigation and not a guarantee: the vector
pool is capped at `max(limit × (chunks_per_file + 4), 1000)`, so on a
large vault a folder whose chunks all score below that cap was discarded
wholesale and the call returned `[]` — indistinguishable from a folder
with no related content, and surfacing its notes needed a `limit` in the
thousands. The store's `search` / `similar_to_document` therefore take the
folder scope (`folder`), applied before the cap, so the cap selects the
top-k *within* the scope; a backend may push it into its query. Both also
take an optional `predicate` over each candidate's metadata, likewise
applied before the cap. On a resident store this costs nothing: the
similarity pass is a full dot product over every stored chunk regardless
of `limit`; a streamed store filters the scope in SQL, and a predicate
costs it decoding each batch's metadata (Search memory, below). Folder is the
dimension that rides along, because every backend holds it beside the
vector; frontmatter and OKF
dimensions stay post-hoc (per-path lookups are too expensive to run over
every chunk — see #875) and keep the widening.

`get_similar` still widens ×4 when a folder is given, for a different
reason than the post-filter one: grouping keeps only `chunks_per_file`
chunks per path, so a pool filled by one long in-scope document collapses
the grouped result to a single file however exact the scope is. The
scope answers "are these rows in scope"; the widening answers "are
there enough distinct paths among them".

**The `folder` argument has three states, not two** (issue #1106). `None`
means no folder restriction; `""` means root-level documents only (the
root folder is stored as `""` in the `folder` column and reported as `""`
by `list_folders`); any other value selects that folder and its
sub-folders, after backslashes are folded to forward slashes and
surrounding slashes are stripped, so `"X"`, `"X/"` and `"/X/"` are one
scope. `utils.normalize_folder` is the single helper every folder-scoped
surface folds its input through — applied once at the manager entry
points (`SearchManager.search` / `.list` / `.get_recent` / `.get_similar`,
`LinkManager.get_broken_links`, and `OkfMigrationManager.convert_links` /
`.generate_index` / `.seed_log`) rather than per channel, so the SQL and
vector halves cannot drift apart again (issue #1103). The OKF write tools
are in that set because they do path *arithmetic* on the value rather
than comparison: `generate_index` slices note paths by `len(folder) + 1`
and derives its heading with `rsplit("/", 1)[-1]`, so an unnormalized
`"guides/"` built the prefix `"guides//"`, truncated every listed entry
by a character, and produced an empty heading. It deliberately
never collapses `""` to `None` — an explicit empty folder is a
restriction, not its absence. Before the fix the vector post-filter normalized with
`... .strip("/") or None`, whose falsy-empty collapse silently lifted the
restriction on `mode="semantic"`, `mode="hybrid"` and `get_similar` while
the SQL-backed surfaces honoured it, so the two halves of the tool surface
disagreed on the same documented contract.

**Non-goal:** No frontmatter-based ranking. The MCP must not require, recommend, or
special-case any frontmatter convention on vault content (no `kind`, no `noindex`, no
`boost`). Vault organisation is the user's choice; the server treats all `.md` files
structurally identically.

**Carve-out — folder conventions:** the server may *transport* user-authored,
free-form convention text stored in well-known in-vault files (default
`.conventions.md`) to clients — see the "Folder Conventions" section. It never
parses, ranks by, or special-cases the *content* of that text and imposes no
taxonomy (PARA, `kind`, or otherwise); the non-goal above — no server-side
interpretation of vault organisation — is unchanged.

**Migration note:** A reindex is required for the adaptive chunker change to take effect
(the new chunk boundaries and `documents.chunk_count` column differ from older indexes).
The existing `reindex` MCP tool and startup reindex path handle this automatically.

### Chunking Strategy

What CommonMark says a line, a blank line and a paragraph are, and where the
chunker's `splitlines()`-based notion is wider, is recorded in
[`reference/commonmark-gfm.md`](reference/commonmark-gfm.md) (§ "Where this
project departs", `HeadingChunker._budget_split`).

A `ChunkStrategy` protocol enables extensible chunking:

```python
@runtime_checkable
class ChunkStrategy(Protocol):
    def chunk(self, content: str, metadata: dict[str, Any]) -> list[Chunk]:
        """Chunk the markdown body into sections.

        Args:
            content: Markdown body after frontmatter has been stripped.
            metadata: Parsed frontmatter dict (for context, not modification).

        Returns:
            List of Chunk objects.
        """
        ...
```

**Headings and fenced code (#2034)**: a line inside fenced code (CommonMark
§4.5: 3+ backticks or tildes indented at most 3 spaces, closed by the same
character at least as long, unclosed running to the end of the note) is never
a heading. One scan, `_unfenced_lines`, enforces this for the chunker's split
points, `_scan_headings` (`read(path, section=...)`, its suggestions and the
outline) and the first-H1 title, so all three agree on which lines are
headings. Before it, `# install deps` in a shell block ended the section
above it and could become the note's title.

**Phase 1 implementations**:
- `HeadingChunker`: split on H1/H2 boundaries. Short documents stay as single
  chunk. Each chunk inherits the document's frontmatter. Default.
- `WholeDocumentChunker`: one chunk per document. Good for short documents.

**Adaptive heading-level chunking**: When `max_chunk_words` is set, oversize
chunks are recursively re-split at deeper heading levels (H1 → H6). Any chunk
that still exceeds the budget after the H6 pass, or that never had a deeper
heading to split on (such as a preamble, a no-headings document, or a long flat H6
section), is then fragmented on paragraph and word boundaries by an internal
`_budget_split` helper. The result is a **hard cap**: every emitted chunk
satisfies `words(chunk) <= max_chunk_words` regardless of source structure,
so embedding providers with context-window limits don't silently truncate.
This cap has an overlap exception described below. `max_chunk_words=None`
preserves the legacy H1/H2-only behaviour with no word-budget enforcement.
A configurable word-overlap (`chunk_overlap_words`, default `40`) is copied
from the previous fragment onto each budget-split fragment produced by
`_budget_split` within a leaf section, never across a heading boundary; it
is deliberately excluded from the chunking-provenance key, so it applies
going forward (new builds and re-indexed notes) without forcing a rebuild.
The hard cap holds for `_budget_split`'s bin-packing phase, before overlap
words are added to the front of the fragment. When `chunk_overlap_words` is
greater than zero, those added words can push a fragment past
`max_chunk_words` or `max_chunk_chars` by up to `chunk_overlap_words` words.

**Future** (deferred):
- `SlidingWindowChunker`: fixed-size overlapping windows with configurable
  tokenizer.

The `Vault` config accepts `chunk_strategy: str | ChunkStrategy`: string
for built-in names, or pass a custom instance.

### Change Tracking

**Hash-based**, not git-based. Works with any directory, no git dependency.

- **State file** (the JSON persistence layer for hash-based change detection):
  versioned format `{"version": 2, "indexed": {relative_path: sha256_hash},
  "skipped": {relative_path: sha256_hash}, "skip_reasons": {relative_path:
  {"category": ..., "detail": ...}}}` as JSON (#665, #775). `skip_reasons`
  is a strict subset of `skipped` covering the surfaced deterministic skips
  (parse / encoding / missing-frontmatter / internal-error); a version-2 file
  without it loads it as `{}`. The legacy flat `{relative_path: sha256_hash}`
  format still loads (every entry is treated as indexed), so upgrades need no
  migration.
- **Default path** (when `state_path=None`): `{index file name}.state.json`
  beside `index_path` (`index.db.state.json`; the whole name, so two indexes
  in one directory never share it). With no on-disk index (`index_path`
  unset or `:memory:`) the state is held in memory, since an in-memory index
  starts empty and a persisted state would describe nothing (#1693). The
  state never defaults into the vault: a read-only or synced vault is left as
  the owner keeps it. Before #1693 it defaulted to
  `{source_dir}/.markdown_vault_mcp/state.json`, a choice that dates from #7
  with no recorded reason. Whenever the new file does not exist and that old
  one does, `Vault` copies it into place (temp file, then rename), so the
  first reindex after the upgrade does not treat every note as added and
  re-embed it; it logs `legacy_state_file_unused` (INFO) while the old file is
  present and never deletes it. Keeping the tracker state in the index
  database itself would retire the sidecar and this copy altogether; that is
  a larger change than #1693 and is not made here.
- On `reindex()`: scan all files, compare hashes to stored state, re-parse and
  re-embed only changed/added files, remove deleted entries. Files matching
  `exclude_patterns` are skipped during re-parsing (mirroring `scan_directory`
  behaviour). Any previously indexed documents that now match `exclude_patterns`
  are purged from the FTS and vector indexes.
- **Skipped-file memory (#665)**: deterministic skips (missing required
  frontmatter, exclude-pattern matches, decode errors) are recorded in
  the `skipped` map with the file's content hash, during both full builds and
  incremental reindexes. An unchanged skipped file is neither re-parsed nor
  re-logged on later scans and is reported in the `skipped` count of
  `ReindexResult` instead of `added`; it is re-evaluated (and indexed, if it
  gained valid frontmatter) only when its content hash changes. Transient
  `OSError` skips are deliberately not recorded, so those files retry on
  every scan. Descriptor-exhaustion errors (`EMFILE`/`ENFILE`) additionally
  get up to three in-scan retries with a short backoff (0.05 s, 0.1 s,
  0.2 s) before the file is dropped for that scan, and exhausted retries
  log at `ERROR` (`hash_read_failed_after_retry`); every other `OSError`
  keeps the single-attempt `WARNING` path. A file that is already indexed and
  fails to hash is not dropped: its previous hash is carried forward so it
  counts as unchanged for that scan and is re-hashed on the next one, so a
  read error that leaves the file in place never purges a live document. Only
  a newly discovered file that fails to hash is dropped for the scan. A
  skipped file deleted from disk is dropped silently; it was never indexed, so
  it is not counted as `deleted`.
  The surfaced deterministic skips (encoding / missing-frontmatter /
  internal-error, but not exclude-pattern or transient `OSError`) are also
  recorded with a `{category, detail}` reason in the state file's
  `skip_reasons` map and exposed through `get_index_status`'s `skipped_files`
  field, so a dropped note is discoverable via the MCP API rather than only
  the container logs (#775).
  Dirty-path refreshes also record their successful skip outcome (missing
  frontmatter), and clear the path's skip
  after repair, deletion, rename/move or exclusion (#1606). Each update
  preserves unrelated tracker entries and scan carries; ordinary live
  refreshes leave indexed hashes unchanged. Decode, validation, I/O and
  unexpected failures keep their existing dirty-job retry behavior.

**Trigger model**: boot reconciliation reindex (submitted by the server
lifespan behind the initial build job, #665) + explicit `reindex` tool call
+ file watcher / git pull / webhook events. No background polling in Phase 1.
Architecture supports adding `watch_interval` or watchdog integration later
without refactoring.

### Skip Tombstones (#1129)

**Absence semantics.** Absence of a `documents` row means exactly one thing:
the path is *not an index candidate* — deleted, non-markdown, or excluded by
pattern. Every surfaced deterministic skip (the four `SKIP_CATEGORIES`:
`parse_error`, `encoding_error`, `missing_frontmatter`, `internal_error`)
instead stays PRESENT as a *tombstone* row: `skip_category` non-NULL,
`chunk_count = 0`, no child rows. Excluded-by-pattern files stay absent —
exclusion is config-static, so their absence is already unambiguous — and so
do transient `OSError` skips (nothing is recorded; the file retries next
scan). Walk incompleteness is not representable as tombstones; the keyword
build records it instead (#1785, below), and an empty cold embedding build
asks that record rather than walking the source.

**Invariant.** A tombstone row exists iff the path is currently in the
tracker's `skip_reasons` registry, which stays authoritative for
`get_index_status.skipped_files`; the two are kept in lockstep by the three
skip-recording pipelines (`build_index`, `reindex`/`_parse_changed_notes`,
`process_dirty_paths`). Dirty refreshes persist their per-path registry
update after the FTS mutation succeeds, before reporting that path refreshed;
when the state file cannot be read or saved, the registry lags the tombstones
until the next full scan, as described below.
Dirty-refresh skip-status entries use the same path as the FTS row: the
scanner's relative POSIX spelling. Client paths reach the writer already
canonical (`./` and empty segments collapsed, `..` refused; #2605), so the
exclude patterns match the canonical path whatever spelling the caller used.
Missing-frontmatter skips retain the parsed bytes' hash. Partial registry
writes refuse unreadable, malformed or unsupported-version state rather than
replace it; status reads remain best effort. One strict membership snapshot
per dirty batch avoids reading the full state for each ordinary successful
path. When that snapshot cannot be read, the batch logs
`skip_status_read_failed` at WARNING, still refreshes FTS, and leaves the
registry untouched: skip status then lags the tombstones until the next full
scan rewrites the state file.
A per-path registry update that cannot read or save the state file (disk
full, permissions, a read-only filesystem) is handled the same way (#2616):
it logs `skip_status_update_failed` at WARNING, the path still counts as
refreshed, so its refreshed notification and embedding update go ahead, and
the job does not fail. The next full scan repairs the entry, because the dirty
refresh never advances the path's tracker hash and the scan therefore
re-parses it. Status bookkeeping never stops or delays indexing.
Either failure sets `get_index_status.skipped_files_stale_since` to the UTC
ISO 8601 time it first happened; later failures keep that time, and a build
or reindex whose own `update_state` succeeds resets it to `null`, provided
its walk read every folder: an incomplete walk keeps the old entries of the
folders it could not read, so the marker stays. The marker
is held in memory: a restart starts it at `null`. In that case the stale
entries are covered by `offline_changes`, which does not read `"reconciled"`
until a build or reindex in the new process has compared the index with every
file.
A build or reindex whose own `update_state` cannot save the state file
(#2617) keeps everything it did: it logs `tracker_state_save_failed` at
WARNING, sets the marker (or keeps an earlier time), and returns its
result, so the build is marked complete and the reindex future resolves.
Any exception other than `OSError` still fails the scan. The registry and
the change baseline stay at the last saved state, so the next scan
compares the vault with that older baseline (for a reindex, its last mid-pass
checkpoint, if one was saved) and repeats what that baseline does not
record: after a cold build with no state file it re-parses every note,
otherwise it reports and re-parses the same added and modified notes
again. The repeat is idempotent and makes no embedding provider call for
unchanged chunks. Two `build_index` markers ride only on the state it
saves: the empty hash that makes the next reindex retry a note that failed
to index (#1982), and the one on rows kept under a folder the walk could
not read (#1929). A failed save drops them. A note that failed to index
in a forced build then stays out of the index for one more reindex: the
first trusts the old baseline's hash and saves state from the index,
without the note, and the second finds the note added. A row kept under
an unread folder is re-parsed only once its file changes or a later full
build runs. Both need a second fault on top of the failed save, and are
accepted.
`IndexManager._sync_tombstones` garbage-collects
tombstones whose path left the registry (a skipped file deleted from disk
leaves the registry silently — it was never indexed — so its tombstone is
dropped after each `update_state`). It runs only after a successful save:
against the unsaved registry it would drop the tombstones the scan had
just written, so a tombstone for a deleted skipped file then waits for the
next scan that saves.

**Readers.** All direct-`documents` readers query the `documents_live` view,
so tombstones are invisible to every existing consumer — non-breaking by
construction. Queries that reach `documents` through child tables (the FTS5
MATCH join, `list_chunks`, `get_toc`, `get_backlinks`, `list_field_values`)
are naturally safe because tombstones have no child rows.

`parse_error` has had no producer since #3225, which indexes a note whose
frontmatter does not parse as text. The category stays legal because a state
file or index an older release wrote can hold it; the first start after the
upgrade rebuilds the index and re-reads those notes.

**Stale-row fix.** Before #1129, a file that *became* unreadable kept its
last-good FTS row on `reindex` (and on `process_dirty_paths`), serving stale
content from search/read indefinitely. Tombstoning replaces that row, so the
stale content stops being served while the path remains distinguishable from
a deletion.

**Links to tombstones stay broken — by decision.** `get_broken_links` /
`count_broken_links` / `get_outlinks.exists` check `documents_live`, and
vault-wide wikilink resolution never resolves to a tombstone. A skipped file
contributes no readable content, so pretending its link targets exist would
hide exactly the problem the tombstone records.

**Warm restart.** The coordinator's warm-restart gate keys on
`FTSIndex.has_documents()` (ANY row, tombstones included), so an
all-tombstone vault short-circuits like any completed build; reported stats
stay on the live `count_documents()`.

**Embeddings.** Tombstones give the vector convergence a direct answer to
"is this FTS absence deliberate?" (#1130): a stale sidecar path is
reclaimable iff it is excluded or its source is gone from disk, while a
tombstoned path (any category) keeps its rows, out of search, until it is
fixed or its tombstone drops with the note (#1505, § Embedding
transitions and recovery); a missing source is checked (one `stat`, transient-`OSError`-aware, with an
unavailable source *root* confirming nothing); and an empty embedding build
is authoritative iff every candidate absent from FTS has a tombstone. The
former per-candidate re-parse loops are gone.

**Migration.** The columns are additive (`ALTER TABLE` on open, following
the `chunk_count` precedent) and `INDEX_SEMANTICS_VERSION` was bumped to 3:
a pre-tombstone index has ambiguous absences, so the first start after the
upgrade cold-rebuilds once and materialises tombstones for existing skips.
Non-breaking and minor-releasable — no operator action, and tombstones are
invisible to every reader.

### Incremental Reindex

Each changed document's rows are replaced in one `replace_document` call
(the numpy store rebuilds its matrix per call); only changed files are
re-embedded (the expensive API call part). This is correct and simple at
vault scale (even 10k chunks at 768 dimensions is ~60 MB); how often the full
matrix is rewritten is #1497's.

The store keeps each row's metadata, including its document path, so a
document's rows are replaced or removed as a unit.

### Index Lifecycle

Two methods manage the index:

- **`build_index(force=False)`**: initial population. Scans `source_dir` and
  builds the FTS index. Short-circuits as a no-op when the persisted FTS
  database contains documents and carries the completeness sentinel
  written by a prior clean build (warm restart on the same `index_path`).
  A database with rows but no sentinel (residue of a process that
  crashed mid-build, since `IndexManager.build_index` commits per-document
  in its own transaction) is treated as cold and triggers a full
  rebuild. The sentinel is the `build_completed_at` row in the FTS
  `meta` table, cleared by `IndexFacet.build_index` before any
  destructive rebuild and written only after `_index_mgr.build_index`
  returns cleanly. A build whose walk met an unreadable directory still
  writes the sentinel (warm restarts stay warm: the tracker keeps what it
  could not walk), and records the incomplete walk beside it
  (`build_walk_incomplete` in `meta`, `KeywordIndex.is_build_walk_complete()`,
  #1785); `scan_directory` reports walk errors instead of swallowing them,
  and the build logs each (`build_index_walk_incomplete`) and returns
  `IndexStats(walk_complete=False)`. `force=True` drops and rebuilds from
  scratch, except under a directory its walk could not read: those notes and
  tombstones keep their rows, and so their vectors, since the absence is not
  authoritative (#1929). Each parsed note is indexed as the scan yields it,
  then only its path, title, modification time and tracker hash are retained
  (#1938). A note whose upsert fails keeps its prior row in a non-forced
  build and loses it in a forced one. Once the
  scan finishes, a final sweep removes obsolete rows, sparing parsed paths
  and every path under a reported unreadable directory (an unreadable root
  spares all). The
  kept notes enter the tracker state with an empty hash, so the first scan
  that reads them re-parses them under the current pipeline and a note
  deleted meanwhile is deleted. The tracker writes a recorded hash back for
  every note it keeps under an unreadable directory, so the empty hash
  survives the reindexes that still cannot read the note, and it keeps the
  skipped entries there too, so their tombstones and the vectors they hold
  survive as well. A build without `force` that runs over existing rows
  (a cold restart: provenance changed, or the sentinel is missing) deletes
  the same rows, but spares the notes its walk found, which it rewrites
  in place, so a note deleted while no server ran leaves the index and
  the tracker state (#1965). A tombstone whose file the build could not
  hash is not written back, as in a forced build; the next reindex records
  it again. A note whose upsert fails with a per-note error enters the
  tracker with an empty hash too, so the next reindex retries its unchanged
  bytes (#1982). Successful notes keep their hashes; database-level errors
  still fail the build. Cleanup reads path, title, hash and modification time through the
  optional `ListsNoteStates` protocol, which `FTSIndex` implements, so the
  final sweep and exclusion purge do not reload corpus frontmatter.
  `list_notes()` and the required keyword protocol retain their existing
  shapes; a keyword index without the protocol is read through `list_notes()`.
  Scan bookkeeping still grows with note paths, titles, hashes and skip
  records, alongside the largest parsed note and SQLite's caches. This is
  not a constant whole-process memory bound, and embedding preparation and
  publication have separate payload costs. When a
  persistent `index_path` contains documents that now match
  `exclude_patterns`, they are purged from the FTS and vector indexes
  after the scan (a non-forced build's wipe leaves them to that purge), but
  only when a scan actually runs (that is, on a cold index or with
  `force=True`); a warm-restart short-circuit does not apply config
  changes.

  **Chunking-provenance invalidation (issue #649)**: the chunker is shared
  by FTS and embeddings, and its per-chunk character cap is derived from the
  embedding model as `min(1500, round(context_length × 2.8))` (issue #790;
  `max_chunk_chars_override = -1` selects unbounded scaling,
  `round(context_length × 2.8)` with no ceiling, or `1500` when the model
  context is unknown), so a change to the
  embedding model (or to an explicit `max_chunk_chars` override) changes FTS
  chunk boundaries, not just embeddings. Each clean build records the two
  **stable inputs** to the derived cap (the embedding `model_name` and the
  explicit operator `max_chunk_chars` override, `None` when the cap was
  derived from the model context) in the FTS `meta` table (`embed_model_name` /
  `max_chunk_chars_override` rows). The runtime-derived cap itself is
  deliberately not recorded. On restart the warm-restart short-circuit
  also requires these stored values to match the current config
  (`IndexWriteCoordinator._chunking_meta_matches`); a model or override
  change rejects the short-circuit, so the existing #513 cold-start path
  runs a full background FTS rebuild followed by embeddings and no manual
  `reindex` is needed. Because only the stable inputs are compared, a
  *transient* model-context read (such as the Ollama instance being briefly
  unreachable at startup, so its context length reads as `None` and the cap
  falls back to a conservative default) changes neither key and so does
  not force a rebuild, avoiding flap.

  `IndexManager.chunking_meta` owns the canonical rendering of the stable
  build inputs as a `ChunkingMeta` record. Both the build writer and Vault's
  coordinator wiring consume it, rather than rendering field lists and
  attachment settings independently. The keyword-index methods and stored
  metadata format remain unchanged (#1361).

  **Derived-content invalidation (issue #1124)**: the same `meta` row set
  carries one key that records no operator input —
  `index_semantics_version`, written from the source constant
  `INDEX_SEMANTICS_VERSION` in `fts_index.py`. Change detection is
  hash-based, so an unchanged file is never re-parsed; the rows derived
  from its bytes (links, chunks, tags, aliases, headings) therefore survive
  every upgrade that fixes how those rows are derived. That is what #1124
  observed after the link-extraction fixes in #1104 / #1107: new notes got
  the corrected extraction, every pre-existing note kept its wrong link
  rows, and no tool exposed a way to force the re-parse. Any change that
  makes unchanged bytes yield different stored rows is covered by a bump of
  the constant, landed in the same commit — but **one bump per release**
  (#1365): a deployment can only hold a value a stable or rc release
  shipped, so when no such tag contains the commit that set the current
  value, that value already covers the next release and the new change
  joins its history note instead of bumping again (the v4.2 cycle went
  3 → 9 before this rule; 4 through 8 never shipped and are kept as history).
  The edge channel is not a release for this purpose, and a redundant bump
  is harmless. `_chunking_meta_matches` compares the value like every
  other key, so the first start after such an upgrade rejects the
  short-circuit and cold-rebuilds once. An index written before the key
  existed reads back as `0` and rebuilds on the same rule; a corrupted or
  unparseable row also reads as `0`, because serving stale derived rows is
  the worse failure. Changes that only affect how stored rows are queried
  or rendered (ranking, snippets, response shaping) need no bump.
  `reindex(force=True)` is the manual counterpart, surfacing the
  already-existing `build_index(force=True)` for an index an operator has
  reason to distrust.
- **`reindex()`**: incremental update. Uses `ChangeTracker` to detect
  adds/modifies/deletes since the last scan and applies only the delta.
  Applies `exclude_patterns` filtering and purges stale excluded documents.

**FTS5 segment hygiene after bulk purges**: deleting rows from an FTS5 table
only marks their tokens as deleted; the dead entries remain in the on-disk
inverted-index segments until FTS5's lazy merge gets around to them, which it
may never do. A bulk purge (newly configured `exclude_patterns` expelling
previously indexed documents, issue #255) can leave large dead
segments that bloat the index file and slow keyword queries. When a single
purge pass removes ≥ 25 documents or ≥ 10% of the pre-purge corpus
(`should_optimize()` in `fts_index.py`), the purge call sites in
`IndexManager.build_index()` and `IndexManager.reindex()` run
`FTSIndex.optimize()` (`INSERT INTO notes_fts(notes_fts)
VALUES('optimize')`), which merges all segments and drops the dead entries.
The merge frees pages inside the file; the file itself only shrinks after a
`VACUUM`, which is never run automatically because it takes an exclusive lock
and multiple server processes may share one index file. `optimize()` logs
the reclaimable size (freelist × page size) at INFO so operators can decide
whether a manual `VACUUM` is worthwhile. Both call sites run on the
single-owner IndexWriter thread, like all other index mutations; lock
contention beyond the retry budget is tolerated (skip with a warning; the
next bulk purge retries).

**Readiness contract (issue #525)**: `Vault.__init__` does not
populate the index. Callers must invoke `build_index()` explicitly
before bucket-3 relational/FTS-backed queries (`get_backlinks`,
`get_outlinks`, `get_similar`, `get_context`, `get_connection_path`,
`get_toc`) or the bucket-4 coordinators (`reindex`,
`build_embeddings`); otherwise `IndexUnavailableError(reason="never_built")`
is raised.
`start()` is called after `build_index()` has been submitted; its git
pull loop reconciles the index with HEAD on every tick (#1532), and a
reconcile that finds the index unbuilt defers to a later tick rather
than failing. Bucket-1 file
operations (`read`, `write`, `edit`, `delete`, `rename`,
`write_attachment`) and bucket-2 aggregate queries (`search`, `list`,
`stats`, `list_folders`, `list_tags`, `get_recent`,
`get_orphan_notes`, `get_most_linked`, `get_broken_links`) work on an
unbuilt index: bucket-1 hits disk directly; bucket-2 queries
whatever is currently in the index (empty on cold start), except `list`,
which lists the content store and marks each note `not_indexed` until the
index holds it (#1442). Local CLI read
dispatch suppresses logs through INFO for the duration of the local adapter,
preserving any stricter existing global disable threshold. Effective root DEBUG
keeps diagnostics enabled. The exact previous threshold is restored after success,
failure or interruption. This policy leaves root handlers, server/admin logging
and remote credential-log suppression unchanged (#1999). It does not change local
search construction or managed Git ownership validation. So the CLI
`search` command calls `build_index()` before it queries when its index is
in memory (`INDEX_PATH` unset or `:memory:`), since that index starts empty,
and keeps the build's change tracking in memory even when `STATE_PATH` is
set, since that file may be a running server's (#1691). The CLI builds
its `Vault` with `owns_index_files=False`, so the index files on disk are
only read. An on-disk index opens on a SQLite `mode=ro` connection with no
schema setup, so the search commits nothing, not even the rank weights,
and a missing index file is reported rather than created (#1758). Vectors
on disk (at `EMBEDDINGS_PATH`, or beside an on-disk index) are loaded, not
embedded for the query: a sidecar that does not fit its provider, or is
corrupt, ends the search with an error instead of being rebuilt under a
server that may share it (#1734). The CLI reads the index at the schema
its owner wrote; an index older than this version's migrations is not
migrated from the CLI. With no
`EMBEDDINGS_PATH` and a provider configured, a semantic or hybrid query on
such an index embeds the vault first, in memory (#1708). `index` and
`reindex` skip embedding when no file would keep the vectors. An on-disk index is
only read: it may belong to a running server, and `build_index()`
rebuilds an index whose recorded provenance differs from the caller's
settings, so a shell with other settings would rebuild it under the server.
`wait_until_queryable(timeout=None)` is the readiness primitive: it
blocks on the background-build completion event with a bounded
timeout and raises `IndexUnavailableError(reason="timeout")` on
timeout, `IndexUnavailableError(reason="build_failed")` when a build
ran and failed (the captured error is read via `get_index_status`),
or `IndexUnavailableError(reason="never_built")` when no build was
ever scheduled. The worker resets `_index_built=False` before the
destructive rebuild, so a failed build leaves `_index_built=False`
with a captured error; `wait_until_queryable` reports that as
`build_failed`, distinct from a never-scheduled `never_built` (#586).

**Cold-start background FTS (issue #513 PR1, tool-layer wait
boundary)**: when the persisted FTS DB is cold (sentinel absent),
the MCP server lifespan calls
`IndexFacet.build_index_async()` to schedule the build on the single writer.
The legacy `start_background_build_index()` method uses the same lifecycle once
per coordinator lifetime (#1483). Bucket-3/4 calls
arriving at the MCP layer go through the
`needs_queryable` decorator (in
`src/markdown_vault_mcp/_server_queryable.py`), which blocks via
`IndexFacet.wait_until_queryable(timeout)` with a configurable
default (env `MARKDOWN_VAULT_MCP_BUILD_TIMEOUT_S`, default 60 s).
A failed background build surfaces to operators as
`get_index_status` reporting
`{"status": "failed", "error": "..."}`. MCP clients see
`IndexUnavailableError` with `reason="build_failed"` (or
`reason="timeout"` if the decorator's bounded wait elapsed first)
from the decorator's `wait_until_queryable` call. The `build_failed`
branch fires because the worker resets `_index_built=False` and
records the captured error; the error message itself is read via
`get_index_status` (#586).

**Runtime corruption check (issue #541, MCP-layer):** the
`needs_queryable` decorator also wraps the handler call in a narrow
`try/except sqlite3.OperationalError`. When a bucket-3/4 handler's
SQLite operation raises, the decorator classifies by errorname:
`SQLITE_BUSY` and `SQLITE_LOCKED` (lock contention) remap to
`IndexUnavailableError(reason="busy")`; anything else (corruption,
malformed schema, I/O failure, disk full, unknown codes) remaps to
`reason="broken"`. The original exception is preserved as
`__cause__`. Library callers (direct Vault method use) see
the raw `sqlite3.OperationalError`; the catch is MCP-layer only,
to keep the library boundary thin and let internal callers
classify on their own. Sibling SQLite exceptions
(`ProgrammingError`, `IntegrityError`, etc.) bubble unwrapped from
the decorator; they signify caller bugs or constraint violations,
not index unavailability. Embeddings stay on the
synchronous lifespan path in PR1: on cold start
`build_embeddings()` is skipped with a log entry and semantic
search returns empty until PR2 backgrounds embeddings or the
operator runs CLI `index`. Warm starts continue to use PR #526's
O(1) sentinel short-circuit and never spawn the background thread.
The library's `_require_built()` is unchanged from PR #525:
it raises immediately on not-ready, which is what lets the git
pull loop and lifespan's embeddings path handle "not ready"
without deadlocking on internal blocking.

The `MARKDOWN_VAULT_MCP_BUILD_TIMEOUT_S` env var bounds the
`@needs_queryable` decorator's wait, which calls
`IndexFacet.wait_until_queryable`. The env var and the method name
describe the same wait from different angles: operators tune the
timeout in seconds; the method describes what predicate the wait
resolves to.

To apply a configuration change (such as new `exclude_patterns` or
`required_frontmatter`) to a pre-existing index, call
`build_index(force=True)`: the short-circuit is keyed on FTS contents
alone and does not detect config drift. When embeddings are configured, a
follow-up plain `build_embeddings()` converges the vector index to the
rebuilt chunk set (see Embedding Convergence below); `force=True` remains
necessary only when the embedding model itself changed, because identical
chunks embedded by a different model are invisible to the chunk-set diff
(the persisted provider/model fingerprint check normally catches this case
at load time and forces the rebuild automatically).

### Embedding Convergence (#665)

Since #1157 the whole embedding lifecycle — the cold build, this
convergence pass, inline reindex embedding, the deferred flush, and
`embeddings_status` — is orchestrated by `managers/embeddings.py`'s
`EmbeddingsManager`, a collaborator composed into `IndexManager`; since
#1768 every write those four sites make goes through one
`EmbeddingReconciler` (`indexing/embedding_reconciler.py`, below).
`IndexManager` keeps thin delegations (`build_embeddings`,
`embeddings_status`, `flush_dirty_embeddings`, plus the internal
`_open_store` / `_embed_note_inline` its FTS pipeline uses), so
everything below still holds when read against the `IndexManager`
surface; the shared `_is_path_excluded` / `_discover_indexable_candidates`
helpers stay on `IndexManager` and are injected into the collaborator as
callables (#736).

`build_embeddings(force=False)` over a **non-empty** vector index does not
skip and does not rebuild: it diffs the FTS `sections` table (the
canonical chunk set, via `FTSIndex.list_chunks()`, which carries each
document's `content_hash` as its token) against the stored rows and
tokens (the store's `tokens()` and `rows_for()`) and reconciles:

- Documents missing from the vector index are embedded and added.
- Documents whose per-path `(title, heading, content, start_line,
  preamble)` chunk multiset differs in any way (modified content, changed
  title, re-chunked boundaries) have their rows replaced. The multiset is
  the chunk identity (the store has no per-chunk keys, only rows replaced
  per document). Only the chunks whose embedding input (the text
  `EmbedTextBuilder` builds) differs from every stored row's are sent to
  the provider; a chunk whose input a stored row was embedded from keeps
  that row's vector, so a one-line edit to a long note embeds the chunks
  around the edit and a line-shift-only edit embeds nothing. The store's
  identity fixes provider, model and text format, so equal input means an
  equal vector.
- Documents whose multiset is equal but whose token moved (a
  frontmatter-only edit outside the embedding input), or whose stored rows
  carry no token (written before #1768), are **re-tokened**: the stored
  vectors are republished under the new token with no provider call. The
  spec (#1503 §2 step 3) re-embeds on any token change; equal input gives
  equal vectors, so re-embedding would charge a provider call for every
  frontmatter-only edit (#1768).
- Vectors for documents no longer in the FTS index are removed — but only
  when the absence is **authoritative** (#1130, #1785). An exclusion
  removes them; a tombstone (a deliberate skip, #1129) keeps them, out of
  search, until the note is fixed or its tombstone drops (#1505);
  otherwise the
  `SourceProbe` decides (the file-backed `FileSourceProbe`: a `stat`
  classified by errno, with every path component confirmed under its exact
  name in its directory listing, so a case-only rename of a note or a
  folder on a case-insensitive file system reads as absent). *Absent*
  removes; *unavailable* — a refused stat or read, or a source root that is
  not a statable, listable directory holding at least one entry, so an
  unmounted volume's empty mount point removes nothing (#1791; the root
  check lives in the probe, not the embedding path) — keeps them, logged
  once per pass
  (`embedding_reconcile_source_unavailable`); *present* is a keyword-index
  gap and keeps them, logged per path (`embedding_reconcile_kept`). A
  body-less note that still has FTS chunk rows reclaims without asking.
- Unchanged documents are untouched; the store is checkpointed only when
  something actually changed, and the run is summarised in a single
  `build_embeddings_converged added=N removed=M retokened=R up_to_date=K`
  log line.

This closes the FTS-vs-vector gap that the boot reconciliation reindex
would otherwise widen: the boot `ReindexAll` job runs before the vector
index is loaded, so offline document changes reach the FTS index but not
the vectors; the boot `BuildEmbeddings` job that follows it (writer FIFO
order) now converges the difference instead of skipping because vectors
exist. Embedding work scales with the size of the drift, not the size of
the vault, so a steady-state boot does zero embedding work.

The comparison needs only each document's stored metadata; vectors matter
only for an embed, which reuses them. A store whose every read is a round
trip (PostgreSQL) implements the optional `ReadsMetadataInBatches`
protocol: the pass reads the metadata of 500 documents per read, without
vectors, and calls `rows_for` only for a document it re-embeds, or
re-tokens below the bulk threshold, whose stored vectors it reuses (#1937).
Reading each document's rows in its own transaction had made a PostgreSQL
restart several times slower than a local store's. The local stores read
each document's rows locally and keep the per-document read. The two
passes that need every document's vectors, the bulk re-token and a rebuild
reusing its own rows, read them through the optional `ReadsRowsInBatches`
protocol from such a store: 256 documents per read, the vectors sent in
binary as float32 rather than as text (#1970).

A full embedding rebuild classifies whole-document windows and stages their
text, metadata and reused vectors beside the configured state file before any
provider call, or under the temporary directory when there is no state file. It then embeds the ordered misses across windows and replays
the staged generation to the publisher. The optional `IteratesChunks`
reader pages whole documents in path order, with each page read atomically. Changes between pages can be observed or missed and convergence reconciles later edits. Read locks are held only during page fetches, not donor or provider work. A keyword index without the iterator retains the eager
`list_chunks` grouping. Scratch stores embedding text and metadata content as well as base64-encoded
vectors. Operating-system temporary files are removed when handles close, including at process termination; a create-then-unlink fallback has a brief interval in which termination can leave a name. An unavailable or full scratch directory fails preparation before
publication. Compatible and owned stores retain previous vectors; an incompatible injected store is emptied before this preparation. Cleanup failures are logged without changing the build outcome.
Custom non-scalar metadata remains resident to preserve its original objects.
A streamed SQLite store writes the replayed generation one document at a
time inside its write transaction and holds no copy of it (#1938). The
numpy and resident SQLite publishers read the replayed generation twice, as
the publish contract allows: once to check its paths and count its rows,
then again to fill one preallocated float32 matrix a document at a time,
each block normalised as a single document's is (#1938). So they hold the
generation's vectors once, the matrix a resident store then serves; a
generation that can be iterated only once, or whose second pass yields
other documents or row counts, is refused before anything is written. The
largest document and path bookkeeping also grow independently of the window.

Convergence packs missing inputs across documents in bounded requests (#1496).
If a shared request fails, it retries each affected document separately; a
provider failure on one document's chunks (token-context
rejection, transient outage) skips exactly that document (its existing
vectors stay intact) and the rest still converge. The store write is
guarded the same way (#935): `replace_document` refuses a vector of another
dimension, or one that is not finite, before it changes anything, so that
too skips only the offending document, keeps its old vectors (#1778; until
then its rows were deleted before the add and logged as *dropped*), and is
re-tried on the next run. This is also the
self-healing property: a boot `BuildEmbeddings` job that failed outright
(recorded in `last_build_embeddings_error`, never retried in-process)
merely leaves a larger diff for the next successful run to converge. A
cold build (empty vector index) and `force=True` behave exactly as
before.

The **incremental reindex** honours the same contract when the vector
sidecar is already loaded (#930). `reindex()` upserts every changed note
into the FTS index and then inline-embeds it, in the same bounded batches
as the cold and convergence paths — never a note's whole chunk list in one
oversized request. A provider failure (a request timeout being the
motivating case, but also token-context rejection or a transient outage)
is logged and skipped for that one note, leaving its existing vectors
intact, rather than aborting the whole reindex. The vector mutation that
follows is guarded identically to the convergence path (#935): a vector
the store refuses skips just that note instead of aborting the loop. This keeps the FTS
refresh — including the `document_tags` structured-filter set — committed
for **all** changed notes even while the embedding backend is timing out,
so filters on freshly-edited frontmatter work immediately; the skipped
notes converge on the next `build_embeddings` pass (their FTS rows differ
from the stale vectors, so the signature diff re-embeds them). Before this
fix a single inline-embed timeout raised out of `reindex()`, stranding the
FTS/`document_tags` refresh half-applied while the tracker never advanced,
so every retry re-detected the same diff and failed identically until a
cold-boot rebuild ran the resilient batch path instead.

### Blank Embedding Inputs (#1087)

A note with no body — zero-byte, frontmatter-only, or whitespace-only —
chunks to a single chunk whose `content` is `""`. Under the default (v1)
embedding format `EmbedTextBuilder.build()` returns that content verbatim,
so the empty string would be submitted to the provider. Every
OpenAI-compatible endpoint rejects an empty input string with HTTP 400
(Voyage: `Input cannot contain empty strings or empty lists`), **and the
rejection fails the whole request batch, not just the offending element** —
so on the cold build, which batches across documents, one body-less note
takes up to `_EMBEDDING_BATCH_SIZE` unrelated chunks down with it.

`embed_text.is_embeddable()` is the single predicate for "may be sent to a
provider" (non-whitespace text), and every embedding site filters through
it:

- `EmbeddingReconciler.documents()` — the shared builder for every
  embedding site since #1768 — drops blank entries from a document's
  inputs; a wholly body-less note is a document with no inputs, whose
  stored rows are removed.
- The convergence pass filters the FTS rows **at the source**, before the
  signature diff, rather than at its embed call. This is load-bearing: the
  diff compares the FTS row multiset against the sidecar's, so a blank
  chunk excluded only at embed time would leave the two permanently
  unequal and re-embed that document on *every* pass.

A body-less note stays fully keyword-searchable through FTS; only its
vector is skipped, which costs nothing — there is no content to match
semantically. Under the v2 format the same note builds a non-empty text
(title, heading, first-chunk preamble) and is embedded as before, so
enrichment behaviour is unchanged. A sidecar written by a provider that
did accept empty inputs converges after one re-embed of the affected
documents.

The read side has the same hazard (#1111): `search(query, mode="semantic")`
embeds the query verbatim, so a blank or whitespace-only query would reach
the provider as `[""]` and return a vendor-shaped HTTP 400 rather than a
statement about the caller's own input. `SearchManager.search()` applies
`is_embeddable()` to the query on both the semantic and the hybrid channel
— at the manager boundary, because hybrid reaches the provider through its
own vector-channel call site, and because the store takes query vectors,
not text (#1777) — and returns `[]`, matching the posture of the adjacent
`limit <= 0` guard. The guard runs *after* `_require_vectors()`,
so a server with no embedding provider still raises
`EmbeddingsNotConfiguredError` instead of silently answering `[]`.

### Error Handling

Two-layer model:

- **Library layer** (`Vault`, `FTSIndex`, the embedding store, etc.): raises
  specific exceptions. Callers catch and handle.
- **MCP tool layer**: every tool call ends in one of the four outcomes
  defined by the template's `designing-tool-outcomes` skill
  (fastmcp-server-template#676), and the skill's rules apply unchanged.
  The skill's evidence is in the `mcp-tool-outcomes-and-errors` and
  `negative-outcomes-and-faults` references. The table below is the one
  MVM-specific part: which library signal is which outcome. A signal in it
  means that one outcome at every site that raises it. Any other exception,
  apart from a `ToolError` a tool raises itself, is a server fault by
  definition. A refusal the caller caused therefore needs a signal of its
  own before a tool can report it as one (#1608). "Refresh, then retry" is
  for a caller whose view of the vault is stale and must be read again. A
  request that can simply be repeated unchanged later, such as one that met
  a busy or still-building index, is the server failing and healing itself.

| Library signal | Outcome |
|-|-|
| `InvalidRequestError`, and its subclasses `DocumentNotFoundError`, `EmbeddingsNotConfiguredError`, `NoteTooLargeError`, `SubmodulePathError` and `SummarizeTimeoutError` | Change the request |
| `EditConflictError` | Change the request |
| `DocumentExistsError` | Change the request |
| `ReadOnlyError` | Change the request |
| `read()` returns `None` | Change the request |
| `ConcurrentModificationError` | Refresh, then retry |
| `DocumentUnreadableError` | The server failed |
| `IndexUnavailableError` | The server failed |
| `VaultUnavailableError` | The server failed |
| `StoreCorruptError`, `StoreIncompatibleError` | The server failed |

For `read_attachment()`, `read_attachment_bytes()` and `attachment_size()`, an attachment whose `stat` or
read the file system refuses is a plain `ValueError`, never "not found": absence is judged from `stat()`, not
`Path.is_file()`, which reports a refused stat as absence (#1625). `summarize()`
skips missing, oversized and unreadable notes one by one; when none is left, the
error is a fault if any note exists but cannot be read, and a change of request
otherwise (#1608).

Configuration an operator is required to supply and did not is broken, so a
fault. A feature that is opt-in and left off is not: the model works within
the deployment it has, as with `ReadOnlyError`. Hence `EmbeddingsNotConfiguredError`
is a change of request.

The table is applied in one place. Every tool is `@mcp.tool` over
`@tool_boundary` (`_tool_boundary.py`) over `@library_outcomes`
(`_tools/_outcomes.py`); a long-running tool's coroutine takes
`@library_outcomes` under `register_long_running_tool`, which carries the
boundary itself. `library_outcomes` raises each "change the request" and
"refresh, then retry" signal as a `ToolError` at INFO, and an
`IndexUnavailableError` whose reason heals itself (`busy`, `timeout`) as a
"retry shortly" `ToolError` at WARNING, as it does a `VaultUnavailableError`
(an empty vault folder while the index holds notes, #1791, or a folder the
store could not read in full under a generated listing, #1442), whose
message tells the model to retry later or tell the user. A
`DocumentUnreadableError` caused by the note's content, frontmatter that does
not parse where the caller needs it, bytes that are not UTF-8 or a Git LFS pointer at a revision, becomes a `ToolError` at ERROR that
names the problem and says that calling again will not help, and is logged as
`document_unreadable` with the traceback (#3224). It is still the server
failing: only the advice differs, because the content stays as it is until
someone repairs it, and a revision never changes. As for every fault,
FastMCP and the request-logging middleware (`tool_call_failed`) each add an
ERROR line without a traceback. Everything else, a read the file system refused included,
reaches the boundary,
which logs it once as `tool_failed` at ERROR with the traceback and tells the
model the request was fine. A tool that refuses on its own raises a library
signal (`read`'s missing note is `DocumentNotFoundError`) or an INFO
`ToolError`, never a bare `ValueError`, which the boundary would report as a
fault (#1608).

A refusal's message reaches the model word for word, so it is written to the
model: what was wrong, then the next step by tool name. A note, attachment
or folder that is simply not there is built by `DocumentNotFoundError.note()`,
`.attachment()` or `.folder()`, which keep the `"<Kind> not found: '<path>'"`
prefix and add the lookup tool; refusals with more to say (a section of a
missing note, an empty folder) write their own text and end with the same
kind of next step. A server setting the model cannot reach
(`MAX_NOTE_READ_BYTES`, `WRITE_PROTECT_EXISTING`, `ATTACHMENT_EXTENSIONS`,
`OKF_MODE`) is never named in the text; the refusing code logs it at INFO
instead, as a `setting=` field on the refusal's own event (#1639). A
summary that skips an oversized note logs that line too, which is how an
operator learns why the note was left out.

**Exception types**:

| Exception | Raised by | When |
|-|-|-|
| `InvalidRequestError` | The path helpers; `read()`, `get_toc()`, `edit()`, `append()`, `write()` and `move_folder()` arguments; search's `chunks_per_file`; the OKF `stale` filter; `get_diff()`'s ref; revision reads; attachment paths (a `.md` path, an extension off the allowlist); `summarize()` arguments, and paths that hold no note that exists within the read limit | The caller's request cannot be served as sent: an argument out of range or missing, a path outside the vault or of the wrong type, a heading that does not exist. A `ValueError` subclass, so `except ValueError` still catches it (#1608) |
| `DocumentNotFoundError` | `edit()`, `append()`, `delete()`, `rename()`, `move_folder()`, attachment `delete()`/`rename()`/`read_attachment()`/`read_attachment_bytes()`/`attachment_size()`, section `read()`, `get_toc()`, the graph and context lookups | The document or folder is not on disk or, for lookups that read the index, not in the index. A subclass of `InvalidRequestError` |
| `SubmodulePathError` | `write()`, `append()`, `edit()`, `delete()`, `rename()`, `move_folder()`, `write_attachment()`, `okf_convert_links()`, `okf_generate_index()`, `okf_seed_log()` | The path lies in a git submodule or plain nested repository, or the folder holds one, so git would never commit the change (#1564, #1949). A subclass of `InvalidRequestError` |
| `ReadOnlyError` | `write()`, `edit()`, `delete()`, `rename()`; `build_embeddings(force=True)` | `read_only=True`; for a forced rebuild, a vault built with `owns_index_files=False`, which never creates or replaces the embedding store's files (#1778) |
| `EditConflictError` | `edit()` | `old_text` not found or appears more than once. Includes optional diagnostic fields: `closest_match_line`, `first_diff_char`, `expected_snippet`, `found_snippet` |
| `DocumentExistsError` | `rename()` | Something is already at `new_path`: a file, or a folder (#3098) |
| `ConcurrentModificationError` | `write()`, `edit()`, `delete()`, `rename()`, `write_attachment()` | `if_match` provided and current file hash does not match (for a tolerant `rename()`, nor do recorded link rewrites lead from it; #1492) |
| `EmbeddingsNotConfiguredError` | `build_embeddings()`, `search()` (semantic/hybrid mode) | No `embedding_provider` configured. A subclass of `InvalidRequestError`, so still a `ValueError` |
| `EmbeddingsRebuildFailedError` | `search()` (semantic/hybrid mode), `build_embeddings()` | A changed model or dimension needed a rebuild and it published nothing, so the old vectors cannot answer; the next call retries (#1946). A subclass of `RuntimeError` |
| `SummarizeTimeoutError` | `summarize()` | The summarization backend outran its per-request budget; the caller can ask for less. A subclass of `InvalidRequestError` and of `RuntimeError`, the type a timeout had before (#1608) |
| `NoteTooLargeError` | `read()` | A whole-note read is over `max_note_read_bytes`; the caller can read by section. A subclass of `InvalidRequestError`, with its own type so `summarize()` can report the skip's reason (#1637) |
| `None` return | `read()` | No file at the path: it escapes `source_dir`, does not exist, or is not a regular file |
| `DocumentUnreadableError` | `read()`, revision reads | The file exists but cannot be read: a failed stat or read, or invalid UTF-8. A note whose frontmatter does not parse is read as text, with `frontmatter_error` (#3253, #3225). At a revision: invalid UTF-8, a Git LFS pointer in place of the note, marked `lfs_pointer`, or, for a section read, frontmatter that does not parse. Any other cause is chained (#1608) |
| `IndexUnavailableError` | Queries and mutations that need the FTS index | The index was never built or its build failed (`reason` `never_built`, `build_failed`), or waiting for a build timed out (`timeout`). The tool layer adds `busy` and `broken` for SQLite errors |
| `StoreIncompatibleError`, `StoreCorruptError` | `search()` (semantic/hybrid mode), `get_similar()` | The stored vectors were embedded with another provider, model, variant, text format or dimension, or are corrupt, and the vault was built with `owns_index_files=False` or handed the store (`vector_store=`), so they are left as they are instead of rebuilt; only the CLI `search` builds one so. The store's own open outcome, raised as it is (#1734, #1778). Not a `ValueError`: `get_context()` and the graph view catch `StoreOpenError` explicitly to leave their similar notes and semantic edges out instead of failing |

`build_embeddings()` processes chunks in bounded batches (configurable via
`MARKDOWN_VAULT_MCP_EMBEDDING_BATCH_SIZE`, default 4) to avoid pathological
memory allocation from embedding providers (see issue #159). FastEmbed's ONNX
inference uses a further inner batch size of 32 to keep per-call memory bounded;
without this, the ONNX attention matrix for a large batch (e.g. 64 long
chunks) can require >192 GB of allocation. The save happens once at the end so a
mid-run crash does not leave a partial index on disk; if one exists anyway,
the next startup's convergence pass (see Embedding Convergence, #665) embeds
exactly the missing chunks rather than treating the index as complete.

### Thread Safety

**Single-writer architecture (issue #559).** `Vault` owns exactly one
worker thread, an :class:`~markdown_vault_core.indexing.IndexWriter`, that
serves every FTS and vector-index mutation through a FIFO job queue. The
writer is constructed and `start()`ed in `Vault.__init__` and closed
first inside `Vault.close()`, before any downstream resource teardown.
No other thread mutates the FTS or vector index directly; submission is the
only entry point. This replaces the legacy `_write_lock` + `threading.Timer`
embedding flush from issue #175, which interleaved fine-grained locking and
periodic timer callbacks in a way that proved hard to reason about under
the concurrent constraints exposed by #513 background-build and #519 per-thread SQLite.

The writer accepts five job kinds, each a frozen dataclass:

| Job | Purpose |
|-|-|
| `BuildIndex(force)` | Full FTS index build (sync or background-spawned). |
| `ReindexAll` | Incremental FTS reindex via the change tracker. |
| `BuildEmbeddings(force)` | Full vector index build. |
| `ProcessDirtyPaths` | Drain the FTS-dirty set, upsert FTS rows, then queue a `FlushDirtyEmbeddings` follow-up for the same paths. |
| `FlushDirtyEmbeddings` | Drain the vector-dirty set, re-embed, and save. |

Submission returns a `concurrent.futures.Future`; callers wait via
`.result()` for synchronous semantics (library-level `build_index()`,
`reindex()`, `build_embeddings()`) or take the `*_async` counterparts'
Future. The MCP-tool-level `reindex` and `build_embeddings` are dual-mode
long-running tools (#1033): they await their submission's Future, so a
fast run returns its real result inline, and a run outliving the jobs
soft deadline is promoted to a background job polled via
``get_job_result`` while the writer thread keeps working.

**Boot reconciliation (#665).** The server lifespan conditionally submits
`reindex_async()` immediately after `build_index_async()` (gated by
`MARKDOWN_VAULT_MCP_BOOT_REINDEX`, default `true`; see #1535). On a warm
restart the build short-circuits in O(1) via the FTS sentinel and scans
nothing, so the queued `ReindexAll` job is what picks up files added,
modified, or deleted while no server was running (the file watcher only
sees future events). FIFO ordering guarantees build-before-reindex; on a
cold boot the full build has just recorded tracker state (including
skipped files), so the reindex degenerates to a hash scan with zero
re-parses and zero re-upserts. When enabled, the boot reindex keeps the
writer non-drained, so the `_meta.index_stale` signal (#646) reports
`true` to early readers until offline changes are reconciled; no extra
staleness bookkeeping is needed. Follow-up submissions issued from inside the writer thread
itself succeed even during shutdown drain, so `ProcessDirtyPaths` can
chain into `FlushDirtyEmbeddings` and both flush before the sentinel
ends the worker loop.

When it is off, only the reconciliation reindex is skipped; the initial
build and the embeddings submission run as before (decision 28). The trade
is explicit — an operator of a large vault stops paying a filesystem scan
per server start, and in exchange changes made while no server was running
stay invisible until a reindex runs out of band (the `reindex` tool, or
`markdown-vault-mcp reindex`). Two consequences are worth
stating plainly. First, `index_stale` (#646) is a writer-idle signal —
`write_generation` unchanged and the writer drained — not a claim that the index
agrees with the filesystem; with the boot reindex off the writer drains sooner, so
`index_stale` reads false while the index may still differ from disk. That is not a
change to what `index_stale` means, but the removal of the work that used to make
the two coincide at boot. Second, the combination to worry about is not "both
disabled by the operator" — the file watcher is auto-disabled by
`should_start_file_watcher` (`_file_watcher.py`) whenever git pull or a
deliverable webhook is active, so an operator running git sync never gets a
choice about the watcher. On such a deployment, `BOOT_REINDEX=false` leaves
only pull-triggered reindexes in place, and the startup pull is not one of
them: `sync_from_remote_before_index()` deliberately runs no reindex of its
own (see above), so content it just fetched stays unindexed until a later
pull moves HEAD. Bounded and self-healing, and no longer silent (below).
Submitting the boot reindex whenever the startup pull moved HEAD, whatever the
switch says, was considered in #1542 and not taken: it would change what the
switch means. The picture is more forgiving on
a watcher-active deployment (stdio, no git — the regime #1535 was reported
against): `_on_file_change` (`domain.py`) calls the full incremental
`reindex()`, not a targeted single-path update, so the first in-session
filesystem event reconciles every change accumulated while offline, not just
the one file that triggered it.

**Offline changes in the index status (#1542).** `get_index_status` carries
`offline_changes`, so the gap above can be seen without the boot log, which
a stdio host usually swallows. `OfflineChanges` (`indexing/offline_changes.py`)
counts every scan that compares the index with the files: a build that is
not a warm short-circuit (`BuildLifecycle` reports each one it queues) and
every reindex this process runs, sync or async (the tool, the watcher, a
pull). A `markdown-vault-mcp reindex` from the command line runs in another
process: it updates the shared index but not this status. A scan counts as
soon as its future is done, which is before a waiter on it wakes, so a caller
reads the outcome of the reindex it just waited on. It reads `"reconciled"` once one
of them has succeeded in this process, `"reconciling"` while one is queued or
running, and `"not_reconciled"` otherwise. A scan that did not see the whole
vault folder does not count: a build or reindex whose walk was incomplete
keeps the notes of folders it could not read (#1785, #1625; both results
carry `walk_complete`), and an empty vault folder leaves the index untouched
(#1791). Until #1965, a non-forced build triggered by a provenance change
keeps the rows of notes deleted while no server ran, and counts as
reconciled. The value comes from what ran, not from the
switch, so a library caller that opens a warm index without reindexing sees
`"not_reconciled"` too. Once reconciled it stays so: a later failed reindex is
reported by `last_reindex_error`, and changes made while the server runs
reach the index through writes, the watcher or pulls, not through this
reconciliation. `index_stale` keeps its meaning (writes pending).

**File watcher scoping (#823/#828/#830).** When the file watcher is
active (neither git pull nor a webhook that can deliver on this
transport), it does not place a single recursive watch on `source_dir`,
which on a home-directory vault
would register an OS-level recursive stream over every unrelated subtree
(and, on macOS, trigger repeated TCC consent prompts). Instead it derives
its watch roots: each immediate child directory of `source_dir` is watched
recursively, unless the index leaves out everything below it. The index itself
answers that, through the public `vault.index.leaves_out_folder()` (#2020): yes
for a folder excluded as a whole, for one the server does not serve (by
default every dot folder) and for a plain-named link into one (#2602). A dot
folder the operator serves through `MARKDOWN_VAULT_MCP_NO_ACCESS`, such as
`.claude/`, is watched as #828 intended. `source_dir` itself is watched
non-recursively as a floor for root-level files. The floor is gated by
`MARKDOWN_VAULT_MCP_FILE_WATCHER_ROOT_FLOOR` (default on); setting it false
removes every `source_dir`-rooted registration, at the cost of root-level files
being picked up only by scans. The vault's own state / index / embeddings
directories and `.git` are never watched (#830): `reindex()` rewrites the state
file on every run, so a watch on its directory would re-trigger the watcher
into a self-feedback loop.
Consequences: a top-level directory created after startup needs a restart
to be watched, and a state/index/embeddings path configured beneath a
content directory un-watches that whole top-level directory (keep those
paths at the vault root or outside the vault). Every derived watch root
(`source_dir`, its floor, and each kept child) is resolved to its realpath
at derive time (#849), because watchdog's macOS FSEvents emitter resolves
the scheduled path with `os.path.realpath` and delivers events whose
`src_path` carries that realpath, so scheduling and the root-relative
filter must agree on the resolved form or `relative_to` raises and every
event is silently dropped; this keeps a `source_dir` reached through a
symlinked ancestor (`/var` resolving to `/private/var`) and symlink-farm
vaults whose top-level children are symlinks to real directories from being
watched but blind (edits seen only by scans). The index is still asked about
the child's vault-visible name inside `source_dir`, not the resolved target's
basename, so exclude patterns keep working across the link. `Path.resolve`
(`strict=False`) resolves best-effort and does not raise on a broken symlink or
a missing component, so this is not about missing targets; when it does fail on
a genuinely unresolvable path — a symlink loop raises `RuntimeError` on Python <
3.13, and a pathological path raises `OSError` — the root is kept unresolved
with a WARNING rather than dropped, degrading to the pre-resolution behavior
(correct on inotify / ReadDirectoryChangesW) instead of crashing `start()`.

Every watch, including the non-recursive floor, passes the eight concrete
file/directory create, modify, move and delete classes to watchdog's event
filter (#2045). On Linux this suppresses OPEN and CLOSE_NOWRITE native
subscriptions before queueing, so read-only indexing does not generate that
traffic; `DirModifiedEvent` retains CLOSE_WRITE and its parent notification.
The existing handler mutation guard, hidden-path checks and debounce remain
in place. Watchdog >=4.0.2 is required because earlier FSEvents overrides lack
the filter keyword. The [watchdog reference](reference/watchdog-event-filtering.md)
records the versioned evidence and backend limits. Filtering does not prevent
overflow from genuine mutation bursts or prune excluded descendants inside
a recursive watch.

Delivered moves trigger reindexing when either endpoint is a nonempty,
non-hidden descendant of the delivering watch root, using watchdog's
[source and destination event paths](https://github.com/gorakhargosh/watchdog/blob/v4.0.0/src/watchdog/events.py#L114-L151).
Each qualifying event schedules once, including moves from a hidden temporary
file onto a visible note and moves of visible content into hidden or outside
storage. Hidden-only and root-self noise stays ignored, including below
intentionally watched dot-roots; other mutations consider only their source.

**Per-document write semantics.** `write()`, `edit()`, `delete()`,
`rename()`, and `write_attachment()` perform the file mutation under a
narrow `_file_write_lock` (a `threading.RLock` that serialises only the
read-modify-write of disk content), then call
`writer.mark_dirty([path])` and submit a `ProcessDirtyPaths` job before
returning. The user-visible call returns as soon as the file is on disk;
the FTS upsert and any vector re-embedding run asynchronously on the
writer. The `on_write` callback (git commit) is submitted to a separate
background worker queue as before; that queue is unrelated to the
IndexWriter and is drained in `close()` step 2.

### Build lifecycle ownership (#1483)

`BuildLifecycle` owns build scheduling, execution, persistent markers and readiness
publication. `IndexWriteCoordinator` remains the facade for build APIs, writer
observation and dirty-path routing. `ReadinessState` is the latest-attempt
projection consumed by existing query APIs; it does not decide mutation safety.

Each request has a `BuildAttempt` with a stable outcome and public Future. The
writer runs the scan and both marker writes in one command. The lifecycle records
its outcome and updates readiness before completing that Future. Synchronous
builds wait on the same Future returned by asynchronous builds. The legacy
one-shot method schedules that same command without spawning another thread.
Async marker failures therefore propagate through the Future instead of reporting
success while readiness reports failure. Existing cancellation and process-signal
classification remain intact.

| Captured build state | Index-dependent mutation policy |
| --- | --- |
| No build requested | Refresh known dirty paths; retain disk-only rename/move support. OKF generators still require a built index. |
| Pending or running | Wait within the shared build/refresh deadline. |
| Succeeded, including marker publication | Wait for the queued refresh, then proceed. |
| Failed during submission, scan, or marker I/O | Raise `IndexUnavailableError(reason="build_failed")` before mutation. |
| Cancelled before execution or interrupted during finalization | Reject mutation with `reason="never_built"`; do not classify cancellation as a failed scan. |
| Caller deadline expired | Raise `TimeoutError`; leave the build running, cancel the dependent refresh if still pending. |

The scheduling lock orders build submission and mutation-barrier capture; it is
never held during waits. Only the latest scheduled attempt updates global
readiness. Earlier attempts still publish their own outcomes, so an old completion
cannot make a newer rebuild appear ready and a later recovery cannot erase an
older waiter's failure. Warm reuse requires no unfinished build attempt, a valid
completion marker, matching provenance, and stored documents (including tombstones).
Checking those conditions does not clear an existing queryable verdict. The
lifecycle clears readiness only after it determines that a cold build is needed.
Concurrent file edits or builds started after the barrier are not isolated from
the subsequent file mutation; this remains a prior-work boundary, not a snapshot.

The public build Future is distinct from the writer's dispatch Future: dispatch
cancellation must settle the public attempt even when its command never runs.
The writer closes and drains its pending queue atomically but delivers cancellation
callbacks after releasing its submission lock. Once crashed it rejects even
worker-originated submissions; normal shutdown still permits internal follow-ups.
`close()` joins an already-closing or crashed writer before downstream teardown.
[Python Future completion and cancellation](reference/python-futures.md) records
the external ordering this design depends on.

**Index-dependent mutations (#1464).** Link conversion, reserved-index
generation, note rename with `update_links=True`, and folder move refresh
prior queued writes before reading index data. `DocumentManager` receives
`IndexWriteCoordinator.prepare_index_read` as an optional callback; the OKF
migration manager uses the same hook, covering both library and MCP calls.
The build lifecycle captures the preceding attempt and submits `ProcessDirtyPaths`
to the FIFO under one scheduling lock. The coordinator requires that attempt's
successful outcome, then waits for the refresh within one 60-second deadline.
No scheduled attempt is permitted for disk-only compatibility; failed, cancelled
and interrupted attempts reject every dependent mutation before file changes.
This retries retained dirty
paths and propagates job errors, including a `TimeoutError` raised by refresh
work. Only expiration of the shared wait budget is reported as a refresh timeout;
either case refuses the dependent mutation before it changes files. Merely observing an empty queue would not prove
a successful refresh. Link-resolution failures now fail the dirty-path job
and retain its paths, while a primary parse error survives a second failure
during graph recovery. Follow-up embeddings need not finish, but earlier
queued jobs can delay the refresh. The wait happens outside the file-write
lock. It waits behind an already queued initial build without adding a build
prerequisite to disk-only rename/move calls. OKF generators check readiness
after the refresh, so convention maintenance also waits behind a queued build;
a never-built index still fails their existing readiness check. Per-path read/validation failures
refresh the other notes, then fail the job and retain the snapshot; tombstone
read and stale-row deletion failures also remain retryable. A per-row success
callback lets the writer enqueue embeddings for completed rows even if a sibling
or final graph resolution fails. Failed snapshots remain retryable without
starving healthy notes of vector updates. The deferred flush reads the refreshed
keyword rows (#1768; it reads no file) and compares their token and chunk
signature with the store's before calling the provider, so repeated FTS/graph
retries reuse completed embeddings. Changed content, chunk boundaries/positions,
titles, headings, or configured frontmatter preambles replace the note's rows,
embedding only the chunks whose input changed (the others keep their stored
vectors); an unchanged input under a new token is re-tokened without a provider call.
Flush and convergence passes pack inputs across notes up to the configured batch size (#1496).
A failed shared request retries only each affected note's remaining inputs; a
provider exception or wrong vector count on a partial request containing one
note is not repeated. A note held for retry is embedded in requests of its own
on the next flush, never packed with other notes, so a note the provider keeps
rejecting cannot fail a shared request on every flush. A provider
failure keeps the note's rows and holds its path for the next flush, without
queueing one and without counting as pending work, so a note the provider keeps
rejecting never leaves the writer undrained; a conflicting write is re-queued
with a flush of its own. The store is checkpointed
on every flush, so a failed checkpoint retries without paying the provider again.
Store open and rebuild failures propagate, so the writer retains the snapshot.
A note the refresh tombstoned (such as a missing required field, #1129) keeps
its vectors on the flush, out of search, though its keyword row is replaced by
the tombstone (#1505; § Embedding transitions and recovery).
The boundary
guarantees visibility of prior writes, not isolation from concurrent
edits. Graph read tools keep their existing optional wait and stale metadata.
No link-extraction or stored-row semantics changed, so no index semantics
version bump is needed.

**Embedding flush.** The legacy 30-second `threading.Timer` is gone.
The writer's `FlushDirtyEmbeddings` job is the sole flush mechanism; it
fires either as a `ProcessDirtyPaths` follow-up (covering all path-level
write tools) or on direct submission. `IndexManager.flush_dirty_embeddings`
takes a snapshot set as an argument (no lock contention with the writer's
dirty-set ownership) and performs the slow embed step outside any
file-mutation lock.

**Status surface.** `IndexFacet.get_index_status()` merges the writer's
non-blocking snapshot (`queue_depth`, `in_flight`, `dirty_paths`,
`dirty_embeddings`) into its response shape, so operators can observe
exactly what the writer is doing without taking any lock. The document
count is read from `FTSIndex.list_notes()`; a `sqlite3.Error` there
(locked / corrupt / closed DB) is not an empty index, so `get_index_status`
keeps `documents_indexed` at `0` and surfaces the reason in a separate
`documents_indexed_error` field (logged at `WARNING`) rather than masking
the failure as a clean zero (#583).

The contract is:

- Concurrent reads are safe without locking.
- Concurrent file-write tools on the same path are serialised by
  `_file_write_lock`; the IndexWriter's FIFO queue serialises everything
  else.
- Before a git pull (periodic `sync_once` or interactive `force_pull`), the
  strategy **pauses new writes and drains the deferred-commit queue** so the
  merge runs on a clean working tree (#571). A write that landed on disk just
  before the pull is committed first, rather than aborting the merge on a dirty
  tree (which previously caused a non-fast-forward push rejection and a spurious
  `.conflict-mcp-*` sibling on the eventual reconcile). The write callback now
  fires *inside* `_file_write_lock`, so once the puller holds that lock no
  landed write can still be unqueued; `WriteCallbackDispatcher.drain()` then
  blocks until the queue is empty before the merge takes the git lock. The
  drain is **best-effort and bounded**: if it does not finish within the
  timeout (or the dispatcher worker has died), the pull logs a WARNING and
  proceeds anyway, accepting the pre-fix dirty-tree behavior for the
  still-pending commit rather than blocking the pull indefinitely.
- A history read (`get_history`, `get_diff`, and `read` at a revision, in the
  library and through the tools) **drains the deferred-commit queue first**,
  so it sees the revisions of writes that already returned, including the
  caller's own (#2824). The drain is the same bounded one: on a timeout it
  logs a WARNING and the read answers from the history recorded so far.
- The `on_write` callback fires in a **background thread**; it must not
  itself call write methods on the same Vault instance (deadlock).
- Callbacks must not raise; exceptions are logged and swallowed.
- `close()` shuts the writer down first (with a 30 s drain timeout), then
  drains the index writer (including builds), drains the write-callback queue,
  closes the git strategy, and closes SQLite.

See `docs/superpowers/specs/2026-05-31-issue-559-single-writer-for-indexes-design.md`
for the full design rationale, including the cascade of #513 / #519
prerequisites that motivated centralising mutations on a single writer.

#### Drift signals on index-querying read tools (#534, #641, #645)

Every MCP read tool that queries the index (`search`, the B2 listing /
aggregate tools (`list_documents`, `list_folders`, `list_tags`, `stats`,
`get_recent`, `get_broken_links`, `get_orphan_notes`, `get_most_linked`),
and the B3 graph tools (`get_backlinks`, `get_outlinks`, `get_similar`,
`get_context`, `get_connection_path`)) returns its **bare** payload (a
list or dict) and reports index freshness **out-of-band in the MCP
response's `_meta.index_stale` field** via FastMCP `ToolResult(meta=...)`.
The data payload is identical whether the index is fresh or stale, so
clients that do not care about drift read it exactly as before; the ~1%
that need a fresh-read guarantee inspect `result._meta.index_stale`. This
replaces the earlier `{"stale": bool, "data": ...}` envelope (#534): the
envelope conflated response metadata with domain data, could not extend to
resources without breaking their bare-JSON contract, and added wrapper
noise on every fresh read. `_meta` is MCP's dedicated out-of-band channel
for exactly this kind of response metadata.

`index_stale` is the OR of three signals: the optional `wait_for_pending_writes`
timed out (writer never went idle within the budget), the writer's
monotonic `write_generation` counter advanced during the read (a write
cycle completed inside the read window), or `is_drained()` reports a
non-idle writer at response-construction time (a write is in flight). The
`write_generation` counter (incremented under `_in_flight_lock` once per
completed job) closes the case the pre/post `is_drained()` pair could not
detect: a write that started and finished entirely between two snapshots.

Each such tool accepts an optional `wait_for_pending_writes: bool = false`
parameter (client-facing name; the internal primitive is still "drain").
Its wire-schema description is owned once by the shared
`_WaitForPendingWrites` `Annotated` alias in `_tools/_common.py`;
the longer per-tool `Args:` entries remain developer documentation. This
prevents the same schema prose from being copied into every read tool while
keeping the runtime signatures and Google-style docstrings explicit (#1010).
When `true`, the tool layer polls `IndexFacet.is_drained()`
with `asyncio.sleep` until the writer drains or
`MARKDOWN_VAULT_MCP_DRAIN_TIMEOUT_S` (default 60 s) elapses, then
runs the query. On timeout the tool answers from the current index
rather than raising; best-effort fresh-read semantics with
`index_stale=true` in `_meta`. (`IndexFacet.wait_for_drain()` is the
synchronous counterpart for in-process callers.)

The index-querying **resources** (`config://vault`, `stats://vault`,
`tags://vault`, `tags://vault/{field}`, `folders://vault`,
`toc://vault/{path}`, `similar://vault/{path}`, `recent://vault`) carry
the same `_meta.index_stale` signal via FastMCP `ResourceResult(meta=...)`,
readable through the resource read's `_meta`. Resources take no
`wait_for_pending_writes` parameter (a resource URI template binds only address
path segments, not ad-hoc control parameters), so they signal staleness
only. Each body is wrapped in an explicit `application/json`
`ResourceContent` so the declared MIME type survives; a bare `str` in a
`ResourceResult` would default to `text/plain`.

Implementation: the shared `_staleness_result()` helper (in
`_tools/_common.py`) wraps a tool's data in a `ToolResult` whose
`structured_content` mirrors FastMCP's wrap-result convention (a
list/primitive payload is nested under `{"result": ...}`) so the client
still deserializes `result.data` to the bare shape advertised by the
tool's data-typed return annotation. The annotation drives the output
schema; the `ToolResult` is the runtime payload. The resource counterpart
is `_stale_resource()` in `resources.py`.

The drift signal reflects writer-internal state only: paths in
`dirty_paths`, paths in `dirty_embeddings`, the in-flight job
kind, and the queue depth. **External file changes on disk**
(files modified outside the MCP server with no `write` tool call
and no git pull) are not covered by this signal; that drift mode
is tracked separately in #558.

#### Vault thread-safety contract (issue #519)

Every public method on `Vault`, `FTSIndex`, and the managers is safe
to call from any thread, concurrently with calls on any other thread.
This is the contract that issue #513 (non-blocking MCP initialize via
background indexing) depends on; PRs #510, #515, #516, #518 all failed
because the single-connection model violated it on Python 3.12+.

The mechanism is **per-thread `sqlite3.Connection` instances** owned by
`SqliteConnectionRegistry` (`_fts_connection.py`, extracted from
`FTSIndex` in #760); `FTSIndex` composes the registry and delegates
`_conn()`/`close()` to it:

- Each thread that touches the index opens its own connection on first
  call, via `_conn()` (which routes through `threading.local`).
- A side registry (`all_conns: list[sqlite3.Connection]`, guarded by
  `reg_lock`) holds strong references to every opened connection so
  `close()` can close all of them, including those opened by threads
  that have since exited. `check_same_thread=False` is set on every
  connection so `close()` can iterate cross-thread.
- The constructing thread is special only in that it runs schema/migrations
  exactly once and applies WAL (a DB-header pragma) for file-backed DBs.
  Per-thread opens apply only per-connection pragmas (`foreign_keys=ON`,
  `busy_timeout=5000`, `synchronous=NORMAL`); **pragmas apply BEFORE
  schema/migrations** so `busy_timeout` is active during `ALTER TABLE`.
- `closed: bool` uses double-checked locking: the fast path is lock-free;
  the slow path re-checks under `reg_lock` so a concurrent `close()`
  cannot race with a new-thread connection open.
- Slow-path open + pragma + register is wrapped in `except BaseException`
  so `KeyboardInterrupt` / `SystemExit` / `asyncio.CancelledError` during
  interpreter teardown cannot leak the half-initialized connection.
- `primary_conn` is a strong instance attribute (alongside
  `self.local.conn`) so the primary connection survives the constructing
  thread's exit; the registry-based `close()` then still closes it.
- `:memory:` databases are translated to a unique-per-instance shared-cache
  URI (`file:fts_<uuid4hex>?mode=memory&cache=shared`) so every per-thread
  open joins the same in-memory DB. A startup probe opens a second
  connection to the URI and raises `RuntimeError` with a clear error
  message if `SQLITE_ENABLE_SHARED_CACHE` is unavailable.

Dead-thread connections accumulate in `all_conns` until `close()`. This
is bounded for the MCP server's threading model (long-lived lifespan
thread + bounded `asyncio.to_thread` pool of ~30 recycled workers) and
is preferred over the `weakref` approach that introduced a 3-finding
cascade in PR #520 (see project-memory file
`feedback_519_weakref_whackamole.md`).

Cursors never escape the method that created them, verified by audit
during the #519 design. Each `with self._conn():` block emits one
BEGIN/COMMIT pair; no nested `with conn:` exists in the current code, so
Python 3.12's implicit-transaction wrapper is never re-entered.

Acceptance evidence: `tests/test_thread_safety.py` exercises per-thread
identity, pragma application, single schema run, closing the connection of
a thread that has ended, post-close rejection, shared-cache `:memory:`,
concurrent file writers via `_file_write_lock` (#559) routed through the
single-owner IndexWriter, and the PR #518 failure pattern (background
`build_index(force=True)` interleaved with main-thread
`read/search/write/edit`). `tests/test_sqlite_connection_registry.py`
exercises pragmas-before-schema ordering, idempotent close, a close that
overtakes an open, and the cleanup after an interrupted or failed open.

#### Optimistic Concurrency (`if_match`)

All five write methods (`write()`, `edit()`, `delete()`, `rename()`,
`write_attachment()`) accept an optional `if_match: str | None = None`
parameter. When provided, the method computes the SHA-256 hex digest of the
current file **inside `_file_write_lock`** and compares it to `if_match`. If
the digests differ, `ConcurrentModificationError` is raised and no mutation
occurs. The one exception is a `rename()` with `tolerate_link_rewrites`,
which may accept a stale etag across the server's own link rewrites (#1492,
below). Passing `if_match=None` (the default) skips the check and preserves
pre-existing unconditional-write behavior.

The etag used for comparison is the same value returned in the `etag` field of
`read()` and `read_attachment()` responses, so the round-trip pattern is:

```python
note = vault.reader.read("doc.md")
vault.writer.write("doc.md", new_content, if_match=note.etag)
```

Model-facing guidance (#1493): every successful mutation changes the etag,
so calls dispatched together with one etag fail after the first. The `edit`
`if_match` description therefore tells the model when to omit it rather than
always recommending it: `old_text`-only edits are guarded by their anchor.
The `rename` description gave the same advice, since a rename moves the whole
file, until #1492 made the etag survive the server's own link rewrites. Only edits that carry line numbers stay one call per read,
because a sibling edit shifts the range silently. The longer-term fixes are
#1492 (accept conditional renames after provable server rewrites, below) and
the surface audit #1571.

**Renames across the server's own link rewrites (#1492).** Two renames sent
together, where B links to A: renaming A rewrites the link in B, so B's etag
no longer matches, though only the server changed B. A rename can still
accept that etag. The rule is "that version became this version solely
through recorded link rewrites":

- **What is recorded.** `DocumentManager` keeps a `LinkRewriteLedger`
  (`managers/_rewrite_ledger.py`). Every link rewrite, from `rename` or
  `move_folder`, records the note's path with the hash of its bytes before
  and after the rewrite.
- **When an etag is accepted.** On a mismatch, `rename` walks back from the
  note's current hash through the entries for that path. It accepts only if
  the walk reaches `if_match`. Any step the ledger cannot explain refuses the
  rename as before: an external edit, a `write`/`edit`/`append`, a delete
  and recreate with different bytes, or an expired entry. Link rewrites made
  by `okf_convert_links` go through `write()` and are not recorded, so they
  refuse too.
- **What moves.** The note's current bytes move, so the rewrites survive.
  The usual `update_links` pass follows, and an existing destination is
  still an error.
- **Bounds.** The ledger holds at most 256 entries for 300 seconds each, in
  memory, per vault. Losing an entry to a restart, expiry or eviction can
  only make a rename strict again, never accept one.
- **Locking and external edits.** Recording and checking both run under
  `_file_write_lock`, so no server write lands between the check and the
  move. External writers do not take that lock, so a rewrite reads the
  source once and records the hashes of the bytes it read and the bytes it
  wrote. A second read could see an external edit, and the ledger would
  then vouch for it.
- **Content, not provenance.** The check compares content hashes. A later
  write that leaves bytes identical to a recorded rewrite's result passes,
  because the file then really is the old version plus the server's
  rewrite.
- **Who gets it.** The library keeps the strict check by default:
  `rename(..., tolerate_link_rewrites=False)`. The MCP `rename` tool turns
  tolerance on, because the parallel calls that trigger the conflict are a
  model's. Acceptance is visible as `link_rewrites_since_etag` in the
  result: the number of rewrites crossed, absent from the tool response when
  none were. Operators get no setting to make the tool strict again. The
  owner chose tolerance by default with no new tool parameter, because the
  rule never accepts a change the server did not make itself, and the
  result reports when it applied. The `rename` `if_match` description now says the etag survives
  such rewrites, in place of #1493's advice to omit it.

### Folder Conventions

Not every folder in a vault should be treated the same by an LLM client: a
reference/resources folder typically wants self-contained notes, while a
projects folder may link out freely. The server itself stays
convention-agnostic (see the field-collapsing non-goal and its carve-out):
it *transports* user-authored convention text without interpreting it.

**Storage.** Conventions live in-vault as per-folder files with a well-known
name (`ContentConfig.conventions_file`, env
`MARKDOWN_VAULT_MCP_CONVENTIONS_FILE`, default `.conventions.md`; the sentinel
`none` disables the feature). The leading dot keeps the file out of an OKF
bundle (OKF 0.3 §3.2 rule 4), which is how the OKF north star asks a file
that is not bundle content to be kept out, rather than by an exclude
setting (#1605).

**Legacy fallback (deprecated).** With the default name, a folder without
`.conventions.md` falls back to `_conventions.md`, the default before #1605.
The fallback is decided per folder: a present `.conventions.md` wins even when
empty, and a present but unreadable one does not fall back. A configured
custom name, `_conventions.md` included, has no fallback. Reading a legacy
file logs `conventions_legacy_filename_deprecated` at WARNING, once per folder
for the life of the resolver, naming the file and the replacement. The
fallback is removed in a later major release.

Semantics are CLAUDE.md-style accumulation: a
root-level file applies vault-wide and nested files *add to* (never replace)
their ancestors. Content is free-form markdown; a YAML frontmatter block, if
present, is stripped before transport (fallback to raw text on parse errors).
Each entry is truncated to a fixed cap (32,768 chars) so a pathological file
cannot flood tool results. A conventions file is an agent-instruction file, so
the cap is the largest such file an agent host loads whole (Codex truncates its
`AGENTS.md` chain at 32 KiB); the original 4,000 chars, about 60 lines, cut
ordinary files mid-rule (#1722). A truncated entry ends with a marker naming the
convention file to `read` for the rest, and the first truncation of each file
logs `conventions_truncated` at WARNING.

**Resolution.** `conventions.py::ConventionsResolver` is pure disk I/O with
zero index coupling: `for_path(path)` walks the ancestor chain root-first
(a read of the configured name per level, then of the legacy fallback when
that is absent; no caching), and `list_folders()` walks the tree skipping
dot-directories. A note path resolves to its parent folder; the
same `is_relative_to` traversal guard as `validate_path` applies. Disk-read
resolution means conventions work before the index is built (relevant in
managed-git mode, where the clone happens inside the server lifespan).
A caller asks the vault itself, through `Vault.get_conventions(path)` and
`Vault.list_convention_folders()`, and never holds the resolver (#2020).
They are not on `ReaderFacet`, because conventions are metadata with a
channel of their own ([storage north star](storage-north-star.md)) and every
path argument of that facet is admitted through the `PathPolicy`, which this
lookup is not ("Client path admission", below).

**Index exclusion.** Convention files are excluded from the index but stay
readable via `read` (which reads from disk). `Vault.__init__` itself derives
both fnmatch forms of each name it reads (`.conventions.md` and
`**/.conventions.md`, and the same pair for the legacy `_conventions.md` —
the `**/` form alone does not match a root-level file) and merges them into its
effective `exclude_patterns`, so direct library construction behaves
identically to the served path; the filename is validated against fnmatch
metacharacters (which would invert the exclusion). Excluded paths are
enforced at the index choke points every dirty path flows through —
`IndexManager.process_dirty_paths` (FTS) and `flush_dirty_embeddings`
(vectors) treat an excluded path as a purge — so any producer (write tools,
future watchers) is covered, and an MCP `write` to a convention file takes
effect on disk immediately without ever entering the index. The reconcile
purge migrates vaults that already had such files indexed: a
`.conventions.md` indexed as a note before #1605 leaves the index at the next
reindex, which by default is the boot reindex. With
`MARKDOWN_VAULT_MCP_BOOT_REINDEX=false` it stays searchable until a reindex
runs, as any offline change does. That needs no `INDEX_SEMANTICS_VERSION`
bump, because it changes which files are admitted, not the rows a note's
bytes produce. `config://vault`
reports the vault's *effective* exclude patterns (including the derived
ones).

**Delivery channels** (write-time first):

1. `write` / `edit` / `fetch` (markdown branch) results carry a
   `conventions` key — the applicable chain, root-first — omitted when empty.
   The docstrings instruct the client to verify compliance post-write and
   issue a corrective `edit`.
2. The `get_conventions(path)` tool (read-only, no `@needs_queryable`) returns
   the chain for a path; `path=""` is discovery mode and additionally returns
   `convention_folders` (targeted lookups skip the vault-wide folder walk).
3. `get_context` results carry the same `conventions` key (MCP layer only;
   `NoteContext` is unchanged).
4. When the feature is enabled, the default server instructions gain one
   sentence pointing at `get_conventions` and the write-result key. The
   sentence is emitted unconditionally-when-configured (not gated on files
   existing) because instructions are composed before the managed-git clone
   runs; the legacy `MARKDOWN_VAULT_MCP_INSTRUCTIONS` replaces the generated
   text entirely, including this sentence, while
   `MARKDOWN_VAULT_MCP_INSTRUCTIONS_EXTRA` appends and keeps it.
5. `config://vault` reports `conventions_file` and `convention_folders`.
6. Every shipped prompt (the built-ins in `static/prompts/`, the
   `create_from_template` prompt built in `prompts.py`, and the example
   packs) calls `get_conventions` and treats the conventions as overriding
   its own defaults (#1709). A prompt that writes calls it before writing and
   takes the folders it needs from it; where the conventions name none, it
   asks the user rather than assuming a folder name. A read-only prompt uses
   the conventions to interpret the notes it reports on. The example PARA
   root `.conventions.md` names the layout so the pack has something to read.
   `tests/test_prompts.py` fails a prompt file without `get_conventions`
   (`tests/test_template_prompt.py` pins `create_from_template`), and
   one that calls a write tool without the `write` tag that read-only mode
   hides (#1717).

### Reverse citation lookup (#1446)

`find_citing_notes(resource)` reads persisted citation edges derived from one
normalized note snapshot. Since #1442 it covers every served note, not what
search admits (OKF north star: "Citation lookup runs over the bundle's
inventory, not over what search admits"): `CitationManager` answers indexed
notes from the stored rows, and a served note the index holds no live row for
(`SearchManager.list_unindexed_notes`: index-excluded, not indexed yet) is read
whole from the content store when its bounded read declares the resource, its
rows derived by `citation_edges`, the index's own rule, so it reports what it
will once indexed. No row is stored for it, so no `INDEX_SEMANTICS_VERSION`
bump. The store bounds both: an index row for a path the store does not serve
(the templates folder) is dropped, and under OKF a reserved file or a dot path
is no bundle member. A note missing a `REQUIRED_FIELDS` key is found like any
other: the setting decides index admission only (#1610). `complete` is false when the walk could not
read every folder (an empty vault with an empty index is complete), or a note
outside the index whose bounded read declares the resource could not be read
whole; the indexed answer is still returned. A note whose bounded read fails
is not known to declare anything, so it does not clear `complete`: the index
cannot read it either. Exact resource matches return notes and label
counts; unmatched, ambiguous and invalid-resource labels are diagnostics under
each distinct resource declared by that note. The result is unbounded. Reserved
files are excluded only while OKF is active. Navigation links do not create edges.
On the first writer startup after an upgrade that changes
`INDEX_SEMANTICS_VERSION`, the index rebuilds. A lookup reports `unconverted_notes` for retained indexed
notes not yet re-read with compatible citation rules; they are omitted until
re-read. Change detection is hash-based, so an ordinary reindex re-reads only
changed or previously unreadable notes. If the count stays above zero, call the MCP tool
`reindex(force=True)` or the library method `build_index(force=True)` for a full
rebuild. Incompatible or missing schema is unavailable rather than empty. No resource is fetched and attribution
does not establish support.

### Exact-note citation inspection (#1446, bounded slice)

`ReaderFacet.inspect_citations(path)` and the additive `inspect_citations` MCP
tool inspect one explicitly selected `.md` note through the existing whole-note
reader. There is no index-readiness requirement, bundle declaration gate or
change to OKF annotations. `okf.py`, link scanning and graph navigation are
unchanged. This is not a vault-wide evidence audit.

`citations.inspect_citation_text` takes only the returned content string. It
parses its metadata and body together, never using `NoteContent.frontmatter` or
`etag`: `DocumentManager.read` currently obtains those from a separate disk read.
The SHA-256 covers LF-normalized returned text encoded as UTF-8, explicitly not
raw file identity or an optimistic-concurrency token. A newer malformed
frontmatter snapshot raises `DocumentUnreadableError`, not an empty report.

A direct `markdown-it-py` dependency supplies CommonMark block/inline contexts.
Its floor is 4.4.0: before that, a line under 200 bytes could take the parser
exponential time, on a read and while indexing (#3206).
The narrow extension recognizes literal non-whitespace footnote labels, excludes
navigation links/images/wikilinks, and omits definition blocks rather than
interpreting their prose as provenance. Exact IDs join to source-list positions;
duplicate IDs stay ambiguous even when records are identical. Source metadata
and extension keys remain literal parsed values; optional absent IDs are listed
as unkeyed, while malformed shapes are separate observations. Citation IDs remain
stable under source reordering; response-local list indices do not.

Scope and syntax limits accompany every result. Nothing fetches sources,
traverses another note, infers evidentiary support or truth, writes metadata,
or widens access. Source strings are data, not instructions.
The [user guide](../use/okf.md#inspect-citations-in-one-note) states the supported
syntax and the [OKF reference](reference/okf-v0.2.md#citation-joins-checked-2026-11-15)
records the current source/footnote distinction.

### OKF Read Semantics (phase 1, #960)

The vault can declare itself an [OKF (Open Knowledge Format)](https://github.com/GoogleCloudPlatform/knowledge-catalog)
bundle via an `okf_version` field in the root `index.md` frontmatter. The
full design (trust model, later phases) lives in `docs/design/okf.md`; what
the spec itself says, dated and sourced, in
[`reference/okf-v0.2.md`](reference/okf-v0.2.md). What is implemented today:

- **Detection** (`okf.py::OkfDetector`): a pure disk-I/O probe in the
  `ConventionsResolver` mold — no index coupling, works pre-clone, and a
  mid-session declaration takes effect on the next call. Under `auto` the
  declaration latches read semantics on for the life of the process: a
  removed or unparseable declaration leaves them on until restart, and an
  operator grant (`OKF_WRITE`, `OKF_MAINTAIN_INDEX` or `OKF_MAINTAIN_LOG`)
  keeps the server's own actions on whatever the declaration says without
  turning read semantics on (#2487; okf.md Detection). Each action is
  gated on its own grant: `OKF_WRITE` stamps, `OKF_MAINTAIN_INDEX` keeps
  current the folder listings `OKF_GENERATED_INDEXES` designates (none by
  default) and refuses client changes to them (#1419), `OKF_MAINTAIN_LOG` keeps `log.md` in every folder, and none
  implies another (#2380; okf.md §6.0). Unknown declared
  versions log a `WARNING` once and are treated as detected (the spec's
  permissive-consumer rule, applied to the marker itself). Configured via
  `MARKDOWN_VAULT_MCP_OKF_MODE` (`auto` default / `off` / `on`); the
  vault-side declaration only ever enables *read* semantics — write
  behavior is a later, operator-gated phase.
- **Annotations** (`okf.py::okf_annotation` over `derive_annotation`, attached
  in `_tools/_common.py` mirroring `attach_conventions`): `okf_annotation`
  alone decides which notes get none, a path outside the bundle (#2451) and
  frontmatter that could not be read (#3258). It takes plain values and reads
  nothing, so a caller asks `Vault.okf_state()` once for a whole list of hits
  (#2020). When active,
  `search` hits, whole-document `read`s, and `get_context` carry an `okf`
  key — `type` (when declared), `status` (absent ⇒ `stable` per spec),
  `stale` (`now >= stale_after`; a date only is the start of that day in
  UTC, an instant with an offset is that instant, an offset-less datetime
  is not a timestamp — OKF 0.3 §5, #2404), and
  `trust_tier` as a recorded-claim label. Only records with a recognized
  actor shape and an `at` timestamp (offset date-time or date) contribute,
  and only the current ones (OKF 0.3 §5.3: `at` at or after `generated.at`,
  or `generated` absent, #2409); malformed records never
  promote a tier. `freshness` distinguishes missing/malformed/unexpired/expired
  evidence and its basis; `review` counts usable and malformed records with
  `basis: supplied_metadata_only`, and splits the usable ones into
  `current_entries` and `earlier_entries` under a `currency` basis. Neither certifies truth or applicability.
  `review_applicability` (`{state, basis}`) reports applicability apart from
  the recorded claims: `unknown` for a `verified` value with entries or a
  malformed one, `none` when it has no entries (absent, null, empty or an empty list); it never infers snapshot coverage from timestamps.
  Full reads additionally expose supplied expiry/reviews under `recorded`,
  preserving parsed values, while compact results omit that projection.
  The exact contract and supported timestamp subset are in `okf.md` §3.
  Reads carry the full `sources` list; search hits carry
  `sources_count`. Both modes add `attribution` (`sources` in `review`'s
  shape; an entry carrying `resource` is recorded, OKF §5.1) and
  `generation` (`generated` as `{state, basis}` under OKF §5.2: an actor
  `by`, and an optional `at` that, when present, has an offset), replacing
  the unreleased true-only flags (#2386).
  Mixed source lists remain intact and keep their full count; non-list
  sources gain no invented list/count. The audit's `malformed_sources` and
  `malformed_generated` use the same rules and, like the other evidence
  findings, are withheld for `evidence_unavailable` files. These computed
  diagnostics change no stored metadata or index semantics. Section reads omit the key (no frontmatter to derive
  from). When inactive, no note payload changes at all — the non-OKF
  baseline is byte-identical; only `stats` carries its capability report
  (#1432).
- **Review presentation (#1413, partial)**: `trust_tier` and the stats
  `trust` histogram keep their keys and labels and classify the usable
  recorded claims described above (#1444), so an empty or malformed
  `verified` yields `unverified`. They describe recorded claims, not
  authenticated review or applicability to the current content. Human-readable CLI search results
  label that distinction; text reads print the notice to stderr without
  changing content on stdout. The CLI keys the notice on
  `review_applicability`: `none` prints nothing, while `unknown` (recorded
  or malformed) and a payload without the field keep it (#2385). App note
  and context views follow the same rule: their app-only routes
  (`vault_read`, `vault_context`) carry the same `okf` annotation as `read`
  and `get_context`, present only on an active bundle, and the views show a
  visible notice for a supplied `verified` field only when that annotation
  is present and its `review_applicability` is not `none` (#2384). A vault
  without OKF keeps its previous app output, and the raw metadata stays
  visible either way. Applicability
  is explicitly unknown; no timestamp comparison, history inference, byte
  comparison or metadata rewrite is performed. JSON/agent payloads and
  filters are unchanged by the presentation slice; the structured
  `review_applicability` field above carries the same `unknown` to them.
  Assessment after observed changes remains #1413.
- **Stats & config surface**: `stats` gains an `okf` section (mode,
  declared version, `type` histogram + untyped count, status/trust
  breakdowns, stale count — aggregated from the same `documents` rows
  `stats` already reads, minus the reserved files, which are counted
  apart as `reserved_count`; retrieval-excluded files are absent from
  these counts but included in `okf_validate`). The section is always
  present and always carries `capabilities`, the configured-versus-effective
  report of #1432; the counts join it only while read semantics are active,
  read from the same detection probe. The report, built by
  `Vault.okf_capabilities` and completed by the server with `verify` in
  `_okf_report` (#3198), gives `stamp`, `maintain_index` (with its
  `generated_indexes`), `maintain_log` and `verify` each `configured`,
  `effective` and a `reason` (`active`, `okf_mode_off`, `not_granted`,
  `verify_off`, `read_only`, `no_designation`), plus `read_semantics` with
  `okf_mode_on` / `declared` / `not_declared` / `okf_mode_off`; `okf.md` §2
  has the precedence. `config://vault` carries the same report as
  `okf_capabilities` and reports `okf_mode` / `okf_active` /
  `okf_declared_version`. Kept for compatibility, `okf_write_configured` /
  `okf_write_effective` there and `write_configured` / `write_effective` in
  an active section repeat the `stamp` entry. When the vault is read-only and any
  grant is enabled, startup logs INFO `okf_grants_inert` (#1434), and
  `OKF_WRITE` without either upkeep grant logs WARNING
  `okf_write_stamping_only` (#2380). `okf_verify` is listed on a writable
  vault whenever the mode is not `off`, following the general write policy
  rather than a grant (#2380); under mode `off` a non-default
  `OKF_VERIFY` logs INFO `okf_verify_inert`. The default
  server instructions gain an OKF guidance sentence whenever the mode permits
  detection (same pre-clone rationale as the conventions sentence).
- **Indexed-field extension**: when detection is active at `Vault`
  construction, the OKF scalar keys (`type`, `status`, `stale_after`)
  join the effective `indexed_frontmatter_fields` set — feeding
  `document_tags` (so `filters={"type": ...}` works immediately) and the
  chunking provenance string, so the startup where detection first flips
  cold-rebuilds the tag table once (see Frontmatter Filtering, #927).
- **Query dimensions (phase 2, #961)**: on an active bundle, three
  ``filters`` keys carry OKF semantics in ``search``, ``list_documents``,
  and ``get_similar`` — ``status`` (evaluated against the derived
  lifecycle value, so ``stable`` also matches notes with no ``status``
  field), ``stale`` (``true``/``false``), and ``trust_tier``; ``type``
  stays a plain indexed tag lookup. Implementation: the manager splits
  the ``filters`` dict (``SearchManager._split_okf_filters``) and
  evaluates the OKF dimensions as a per-document post-filter over the
  same annotation derivation the read surfaces use — one code path for
  all three search modes (the vector channel must post-filter anyway) —
  with the candidate pool widened (×4, floor 200; the ``get_similar``
  precedent) so post-filtering cannot starve the file limit, and
  verdicts memoized per path so evaluation costs one ``get_note`` per
  distinct document. This deliberately trades the design sketch's SQL
  ``NOT EXISTS`` branch for uniformity; ``document_tags`` still
  accelerates ``type`` (and plain filters) in the FTS channel. With
  detection off, the dimension keys fall back to plain tag semantics
  (no error, no matches unless such tags exist). An invalid ``stale``
  spelling raises ``ValueError`` eagerly. Any filter excludes
  attachments from ``list_documents`` (they carry no frontmatter).
  Graph views (``get_neighborhood`` / ``get_hub_graph`` and the SPA
  wire payload) additively carry ``note_type`` — the OKF ``type`` of
  each node, extracted from metadata already fetched for labels (hub
  nodes stay untyped: their construction deliberately avoids per-node
  metadata reads) — only on an active bundle.
- **Conformance audit (phase 3, #962)**: ``okf_validate`` reports bundle
  conformance as a degree (``conformant_notes`` of ``total_notes``), not
  a verdict — during a migration it is the progress meter. The audit
  (``okf.audit_bundle``) is pure disk I/O on the detection-probe pattern:
  index-independent, existing checks capped at the probe's read limit
  (content beyond the cap goes unexamined),
  usable pre-index and pre-declaration. Retrieval exclusions do not affect
  the audit. Findings carry a count plus up
  to 20 example paths and come in three severities — conformance, by
  OKF 0.3 §11.1 (frontmatter in any ``.md`` file, reserved ones included,
  that does not parse as a mapping; a block on a folder ``index.md`` or on
  any ``log.md``; a ``log.md`` heading that is not ``YYYY-MM-DD`` —
  generated reserved files included, #1396, #2413, #2414; the root
  ``index.md`` may carry any keys, and ``okf_version`` on a concept is an
  extension key, not a finding, #2427),
  advisory (``missing_type``, the §3.2 warning for a file that is not a
  concept, #2406; unknown ``status`` vocabulary, malformed ``sources`` and
  ``generated`` shapes using the annotation predicates, missing root
  ``index.md``), informational (wikilink usage, missing recommended
  fields). The ratio counts concepts only. The tool is registered with an ``okf`` tag and hidden
  via ``mcp.disable(tags={"okf"})`` when ``OKF_MODE=off`` (the
  ``disable_apps_ui`` pattern); it is deliberately *not* gated on live
  detection, because auditing before declaring is the migration
  ratchet's first step. Validation is never wired into the write path.
  Additional evidence findings distinguish missing expiry (informational),
  malformed expiry/reviews (format observations), and evidence unavailable
  due to reading/parsing failures or overflow detected by one-character
  lookahead. These leave `conformant_notes` unchanged and cover only
  discovered concepts regardless of retrieval exclusions, not complete
  traversal or editorial-policy compliance.
  Existing capped conformance checks remain unchanged.
  The provenance findings count parsed non-reserved notes once per field,
  leaving ``conformant_notes`` unchanged. The report's new fields are all
  defaulted and appended after ``index_frontmatter``: the provenance fields
  first, then the evidence fields, preserving existing positional
  construction.
  Neither reading nor auditing repairs the files.
- **Migration transforms (phase 4, #963)**: three one-shot write tools
  move a vault toward the bundle conventions, each built on the existing
  ``DocumentManager.write`` path (atomic write, read-only gate, index
  dirtying, git-commit callback all reused) and orchestrated by
  ``managers/okf_migrate.py::OkfMigrationManager`` behind
  ``WriterFacet.okf_*``. ``okf_convert_links`` rewrites ``[[wikilinks]]``
  as root-absolute markdown links reusing the *already-resolved* outlink
  targets from the link index, so the graph is preserved edge-for-edge
  (unresolvable wikilinks are skipped, not converted); the whole-``[[..]]``
  substitution is a new rewrite the rename/move engine does not provide,
  computed per occurrence so distinct aliases survive.
  ``okf_generate_index`` writes a folder's reserved ``index.md`` listing
  from the note list — one level only (immediate notes plus a pointer
  into each immediate subfolder's own ``index.md``), matching OKF's
  progressive-disclosure intent rather than flattening the subtree — and
  preserves existing frontmatter (the root ``okf_version`` declaration
  survives regeneration). ``okf_seed_log``
  writes a reserved ``log.md`` from git history (newest-first
  ``## YYYY-MM-DD`` sections), refusing to overwrite an existing log. A
  seeded line is the revision's message and nothing else: OKF 0.3 §9 asks a
  log entry for prose under a date heading, so no revision identifier is
  written (#2502); a log seeded earlier keeps the abbreviated ids its lines
  carry, which nothing reads back. The
  ``folder`` argument both places the log and scopes its content: a folder
  seeds only the commits that touched that subtree (via the read-only
  git-history layer's directory support — ``git log -- <dir>``), while the
  bundle root seeds whole-vault history (#974).
  Both link-writing transforms write each destination as an RFC 3986 URI
  reference, which OKF 0.3 §6 requires ("A value that contains a space or
  another reserved character MUST be percent-encoded", #2417): a vault path
  is a *name*, and interpolating one that carries a space into ``[t](…)``
  verbatim produced something that is not a link — accepted by this
  project's deliberately tolerant scanner, rejected by Obsidian and by
  CommonMark §6.3 alike (#1494). The encoder is
  ``utils/links.py::encode_uri_path``, the write-side counterpart to
  ``decode_link_target``: it keeps literal what RFC 3986 §3.3 admits in a
  path segment (unreserved, sub-delims, ``:``, ``@``; ``&`` excepted, which
  a markdown reader would decode as an entity first) and percent-encodes
  everything else, ``%`` as ``%25``, ``#`` as ``%23`` and non-ASCII as UTF-8
  octets; a relative path whose first segment holds a ``:`` gets a ``./``
  dot-segment (§4.2). The tolerant reader is unchanged: what the server
  *accepts* and what it *emits* are separate decisions, and resolution
  through the index never established that emitted output parses. Both
  transforms reach the encoder through ``build_plain_destination``, which
  the rename path shares, then attaches the fragment (encoded as §3.5
  allows) and percent-encodes parentheses only when the assembled
  destination would not parse, so a generated destination cannot disagree
  with a rewritten one (#1513). A generated
  link's *text* — a title or an alias, not markdown anyone wrote — has its
  brackets escaped by ``escape_link_text`` for the same reason; that output
  is valid CommonMark, and since #1517 (inline) and #1519 (reference) the
  scanner reads those escapes too, so such an entry both renders and
  reaches the link graph. The
  tools are tagged ``{"okf", "write"}`` — hidden in read-only mode and
  under ``OKF_MODE=off`` — and gate on read-only only, not a future
  ``OKF_WRITE`` flag (they are migrations, not enforcement). Every write
  a transform issues is entered under ``okf_write_suppressed`` **in the
  manager**, not in the tool handler (#1401): being mechanical is a
  property of the transform, so a library caller of ``vault.writer.okf_*``
  gets the same unstamped rewrite the tool does. Bundle export
  ships as an overloaded download ref rather than a bespoke tool: the domain
  ``VaultTransferSink`` recognises an ``okf-bundle`` / ``okf-bundle:<folder>``
  ref on ``create_download_link`` and generates the archive at
  fetch time via ``okf_bundle.build_okf_bundle`` (members from the content
  store, not the index, #1442; wikilinks rewritten in indexed notes, other
  members byte for byte; dot paths excluded, vault metadata never listed,
  reserved ``index.md`` / ``log.md`` kept,
  non-conformant notes as-is, reproducible bytes, never mutating the vault;
  gated out when ``OKF_MODE=off``). Residual gaps stay with ``okf_validate``.
- **Reserved-file classification**: `okf.is_okf_reserved_file` owns the
  lexical, exact-case basename check for already scoped vault-relative POSIX
  paths. Detection, admission, authorship and maintenance remain separate.
- **Field vocabulary as data**: the OKF key names, known spec versions,
  and tier/lifecycle constants live as module constants in `okf.py`
  because the spec is pre-1.0 with one breaking rename behind it — a
  future revision should be a table edit.

### Client path admission

Every vault path a client supplies is admitted once, at the client boundary,
before any route uses it (#2605). `_path_policy.PathPolicy` is built once by
the `Vault` and handed to the reader, writer, graph and summarize facets,
which call `admit_read(path, missing=..., check=...)` or `admit_write(path)` first on every path
argument: note and attachment paths, both ends of `rename` and `move_folder`,
the `get_toc` and `get_history` folder forms, `replace_text`'s paths and
folders, and the folder of the OKF index, log and link-conversion tools.
`WriterFacet.check_target` admits the same way: it answers whether a note or
attachment could be written at a path, for a caller with work to do first.
The `fetch` tool asks it before downloading and the transfer sink before
issuing an upload link (#3199). `ReaderFacet.check_file` and `check_folder` are
its counterparts for a read: they answer whether a file or folder is there, and
the transfer sink asks them before issuing a download link (#2020). So no route
outside the facets judges a client's path itself. Server upkeep (the
OKF convention maintainer, migrations) calls the managers directly and is not
subject to it.

After admission the writer facet refuses a client change to an `index.md`
the server generates (#1419): one whose resolved folder
`OKF_GENERATED_INDEXES` designates while `OKF_MAINTAIN_INDEX` is on, the
server's own OKF actions are on and the vault is writable
(`ConventionMaintainer.generated_listing_folder`). Every route that changes a
file runs it on every path it changes: `write` (attachments included, and
the `fetch` tool and upload writes that reach it), `edit`, `append`,
`delete`, both ends of `rename`, each note `replace_text` would write
(refused per note), and `check_target`. `move_folder` is refused
only when it would land an `index.md` the server does not generate on a
designated listing. The refusal is an `InvalidRequestError` naming the path
and saying the listing follows the notes. The OKF generators and the upkeep
call the managers directly, so they are admitted as the server's own
generators (okf.md §6.0).

Both methods return the path's canonical spelling, and that spelling is the
path's identity from then on: the write result, the index row, the embeddings
and the change tracker all carry it, so one note never gets a second row
under another spelling. Canonicalisation only rewrites what resolves the same
whatever the segments are: `.` segments, repeated slashes and a leading `./`
are dropped (`./notes//a.md` is `notes/a.md`). A leading `/` and a trailing
`/` are kept for the containment and suffix checks below, and `.` alone
becomes `""`. The rewrite treats a backslash as an ordinary file-name
character.

A `..` segment is refused with `InvalidRequestError`, naming the path and
asking for the plain vault-relative path, even when the path would resolve
inside the vault. Collapsing `..` lexically disagrees with POSIX resolution
when the segment before it is a symbolic link (`link/../z.md` resolves
against the link target's parent), so no rewrite of `..` is safe. The refusal
also splits on backslashes, because the OKF folder tools fold `\` to `/`
after admission (`normalize_folder`) and would otherwise turn `sub\..` back
into `sub/..`. Writing `z.md` as `z.md` is unchanged.

A path the server does not serve is closed to clients (#2602). What exists
is decided once, at the bottom, and every layer above can only narrow it
(account holder, recorded on #2602: "if the (storage) backend decided
something didn't exist. Then it cannot exist for higher layers"): clients,
the index, the watcher, the history views and OKF all work on the served
set. `PathPolicy.closes(path)` is true when the canonical spelling, or the
path's real location relative to the real vault root (`os.path.realpath`),
matches one of `_path_policy.closed_patterns()`: the operator's
`MARKDOWN_VAULT_MCP_NO_ACCESS` (`VaultSettings.no_access_patterns`), which
replaces the default `DEFAULT_NO_ACCESS` (`.*`, `*/.*`, every dot path), and
always `ALWAYS_NO_ACCESS` (`.git` at any depth). The name is a proposal. It
is the one setting for what exists: an operator who sets it replaces the
whole list, so `.obsidian/**,.trash/**` serves `.claude/` again (#828), and
nothing is refused at startup. A folder matches when `<folder>/`
does. Every pattern matches in any letter case (`any_case_glob` rewrites each
letter to `[xX]` and adds the other case of each letter in a bracket set, which
it reads as `fnmatch` does, [reference](reference/python-fnmatch-sets.md)): a
deny list fails closed, and on a case-insensitive file system, the macOS and
Windows default, `.GIT/config` reaches the real `.git` and `Private/x.md` the
real `private/`. On a case-sensitive file system this
over-closes, which is the safe error. The real location catches a
plain-named symbolic link into `.obsidian/`; a path whose real location is
outside the vault is left to the containment guard below, and a vault that
itself lies under a dot folder is judged relative to its own root.
Admission also judges a client path with each `\` read as `/`, because the
OKF folder tools fold it after admission (`\.obsidian` would reach
`.obsidian/`); a stored path is judged as stored, where a backslash is a
file-name character. The default keeps `.obsidian/` closed,
which holds plugin code and settings (a client could otherwise plant and
enable an Obsidian plugin); `.git/`, which holds the repository, is closed
whatever is configured. The conventions files and git history are vault
metadata rather than content (account holder, recorded on #2602): in 027 the
conventions resolver and the git engine keep reading their dot-path files
server-side, and moving them to metadata channels is later north-star
direction.

- **Reads answer as for a missing path.** A closed path takes the branch its
  read route takes for a missing path of the same spelling (#2684), so the
  answer reveals neither that the path is closed nor whether a file is there.
  The policy does not pick the answer: each route hands `admit_read` its own
  not-found answer (`missing`) and, where it refuses a spelling before it
  looks for the file, that refusal (`check`): the attachment allowlist of
  `read`, `read_etag` and the attachment reads, the "must end with '.md'" of
  `get_context`, `get_similar`, `inspect_citations` and the link routes, the
  attachment and revision-spelling refusals of `read_revision`, an empty
  `section`, or a NUL byte. Neither looks at the closed path on disk or asks
  git about it. A route whose contract
  answers a missing path with an empty value gives that value instead:
  `read` (whole note) and `get_metadata` return `None`, and a folder
  `get_toc` returns an empty outline. The history tools answer a closed
  path as one version control never recorded, since the vault version
  control records is the vault the server serves; git is asked about the
  revision the caller passed, never about the path. `get_history` and
  `get_diff` give what they give a path with nothing there
  (`GitQueryManager.history_of_missing`, `diff_of_missing`): the refusals
  they raise before asking git, then, for `get_diff`, git's refusal of a
  `since_revision` that names no commit, else no history or no diff. A revision
  read gets git's refusals of the revision, then "not present at revision",
  naming the path as git names it (`missing_at_revision`); the vault's own
  absolute spelling is named by the part below the root
  (`PathPolicy.vault_spelling`), as the read names a missing note (#2698).
  The store answers
  the revision part through `UnrecordedPathAnswers`, a protocol of its own
  beside `HistorySource` and `RevisionReader` (#2686). A download link is refused with
  the missing-file text, a bundle scope with the missing-folder text (with
  OKF off, the export-disabled refusal comes first, as for a missing scope),
  and a link redeemed after its path became closed is gone (410). Each
  denial logs `client_path_closed path=%s access=%s` at INFO. Where the
  missing answer comes from a traversal or a skip list, the route builds it
  without looking the closed path up (#2686). `get_neighborhood` returns the
  view the traversal gives a path the index does not hold: the centre alone,
  labelled from its file name, an orphan when it is expanded, cut by
  `max_nodes` as the traversal cuts it. `summarize` hands the closed members
  of `paths` to the manager, which skips a closed note as `not_found` (or
  `invalid_path` for a spelling `read` refuses) without reading it, and
  expands a closed folder to no notes without listing it, so the cap, the
  skip list and the "No notes found" refusal fall out as for a missing path.
  `okf_preview_log_repair` passes its spelling refusals (absolute, not a
  note, not `log.md`) as `check`. A read path with a leading `/` is judged
  where its route resolves it (#2696). A route that keeps the slash joins the
  path onto the vault root as an absolute path, so `/.obsidian/w.md` names no
  vault path: when the spelling lies outside the vault, `admit_read` returns
  it and the route's own guard answers it as it answers `/nope/w.md`, with
  the traversal refusal or not-found. When it lies inside the vault (the
  vault's own absolute path), its real location closes it as well as its
  spelling. The routes that strip the slashes after admission (`okf_navigation`
  and `list_served_content`) pass `folded=True`, and their `/.obsidian` is
  judged as `.obsidian`; a download link's bundle scope is stripped before
  admission.
- **History never names a closed path.** `get_history` drops closed paths
  from every entry's `paths_changed`. The commit itself still appears, with
  its message, even when it touched only closed paths: a commit message is
  never rewritten, so a message that names a closed path shows it. That is a
  known limit.
- **Writes are refused** as a request to change: `admit_write` raises
  `InvalidRequestError` naming the argument and the path. `move_folder` goes
  through `admit_folder_move`. A folder moves as a whole: the files in it
  the server does not serve (by default its dot files: `.DS_Store`,
  `.gitkeep`, its own `.conventions.md`, any dot subfolder) travel with it
  unchanged, since the client neither names nor reads them. Before anything
  moves, the move is refused when either end is closed, or when a moved file
  would land in a closed path through a link below `new_dir`; only the part
  of a landing path above the file's first closed segment is judged, since
  that is where such a link could sit. A folder holding a nested git
  repository stays refused by the submodule guard (#1564), which only a
  git-backed writable vault has. The refusal does not name the file. `fetch`
  is a write route here, since it saves into the vault. A write path with a
  leading `/` is judged as sent and where it lands (#2697): the note routes
  join it onto the vault root as an absolute path, so the vault's own
  absolute path, `<root>/secret/y.md`, is refused exactly when
  `secret/y.md` is. `PathPolicy.vault_spelling` strips the vault root, as
  configured or as resolved, without resolving anything below it, and the
  remainder is judged by its spelling and its real location. Every write
  route is judged both ways, also an OKF folder tool that strips the slashes
  after admission, since refusing more is the safe error for a write. A
  folder move walks each end where it lands. The same judgement closes a
  read of the vault's absolute spelling whose remainder is closed by
  spelling, such as a closed name that is a link to an open folder. A route
  that takes a folder (the OKF folder tools, `replace_text` folders,
  `okf_navigation`, `list_served_content`) strips the surrounding slashes,
  so it first folds the vault's absolute path to the folder below the root
  (`PathPolicy.fold_folder`, #2700). `<root>/open` then names `open` and
  never a folder tree spelling the vault's location, and admission judges
  the relative spelling.
- **Server upkeep is not a client route.** The conventions resolver behind
  `get_conventions` and the write results, the OKF detector reading the root
  `index.md`, and the git engine read and write as before; the conventions
  files and git history are vault metadata, read server-side.
- **The index works on what is served.** The vault appends
  `closed_patterns(no_access_patterns)` to the exclusion the index, search
  and document managers enforce, each marked as a `utils.fs.ClosedPattern`
  (a plain `str` subclass). The scanner, change detection, the attachment
  listing and the `replace_text` folder walk therefore leave out what the
  server does not serve, so search, listings, the link graph and embeddings
  never hold it. The configured list stays apart: `Vault.exclude_patterns`
  and the config resource report it without the closed patterns. A row an
  earlier release stored for a closed path matches the exclusion, so the
  stale-exclusion purge (#255) drops it, with its vectors, on the next
  reindex; that purge also reaches a `..` spelling before the non-canonical
  purge above does. `iter_markdown_files` skips a link whose target a
  `ClosedPattern` matches, judged below the deepest folder the target shares
  with the walk's root; plain exclude patterns keep judging a link's own path
  only. So a plain-named link into `.obsidian/`, or into a folder the operator
  listed, is not indexed. A row an earlier release stored under such a link is
  reported deleted by change detection, but its file is still there, so the
  vector reconciler would keep its vectors: `reindex()` purges such a row
  through `_purge_paths`, which opens the store, and the reconciler's
  exclusion check (`_is_vector_excluded`) counts a path whose real location is
  closed as excluded. The attachment listing judges a file's real location the
  same way, and the `replace_text` folder walk judges a note's real location
  against the whole index exclusion. A closed path spelled as one is left to
  the caller's exclude filter, so the conventions resolver, which walks with
  the configured patterns only, still finds `.conventions.md`. The file watcher
  schedules no top-level folder the server does not serve, or link into one, as
  a watch root (`IndexFacet.leaves_out_folder`). No `INDEX_SEMANTICS_VERSION`
  bump: this changes which paths the index admits, not how a row is derived
  from a note's bytes.
- **OKF works on what is served.** `audit_bundle` audits the notes of the
  content store's listing (`content`, #1442); the vault passes its
  `FileContentEnumerator`, built on its `PathPolicy`, so a file the server
  does not serve, a link into a closed folder, a conventions file and the
  templates folder are not audited. The
  generated listings, `list_documents` and the export enumerate the same
  content listing (#1442). A link to such a
  file is a broken link. A dot
  path the operator serves is still no bundle member (OKF 0.3 §3.2 rule 4,
  `okf.is_bundle_member_path`). This applies the OKF north star, as amended
  with the storage north star: "The bundle the server presents is OKF's
  rules applied to what the server sees." Its table puts "Does this file
  exist in the selected scope? | Inventory and access-policy question" below
  OKF, and "Local exclusion is not OKF" keeps `INDEX_EXCLUDE` out of it. This needs no `INDEX_SEMANTICS_VERSION`
  bump either: the audit, `list_documents` and the generated listings walk
  the disk on each call and store no row.

Folder arguments that only filter a listing or search (`list_documents`,
`search`, `get_recent`, `get_similar`, `get_broken_links`) are compared
against the stored folder column, not resolved, and are not admitted. The
conventions resolver (`get_conventions`) resolves its folder with
`Path.resolve()` and creates no identity, so it is not admitted either.
An earlier release indexed a client's write under the spelling it was sent
in, so `sub/../z.md` kept a row beside the scan's `z.md`. Such a row never
enters tracker state, so change detection never reports it deleted.
`reindex()`, and with it the boot reconciliation pass, therefore drops every
row whose path has an empty, `.` or `..` segment
(`_path_policy.is_canonical_vault_path`), with its vectors, and logs
`reindex_purged_non_canonical count=%d`; the canonical row is the one left.
A full `build_index()` already drops every row its scan does not rewrite. No
`INDEX_SEMANTICS_VERSION` bump: the pass removes rows on every reindex rather
than changing how a row is derived from a note's bytes.

### Security: Path Traversal Protection

After admission, all public **write** methods accepting a `path` parameter
validate it before any disk I/O. The validation:

1. Refuses a path holding a NUL byte (`utils.reject_nul`), which
   `Path.resolve()` would otherwise reject with a plain `ValueError` that
   reads as a server fault (#1636).
2. Resolves the path to an absolute path via `Path.resolve()`.
3. Checks the resolved path is within `source_dir` via `is_relative_to()`.
4. Raises `InvalidRequestError("Path traversal detected: ...")` if it escapes.

This applies to `write()`, `edit()`, `delete()`, `rename()`, and all
attachment write operations.

The resolve-then-contain-then-raise sequence itself lives in one shared
helper, `utils.resolve_inside(path, base)` (#876): every raising validator —
`validate_path`, `validate_history_path`, `validate_history_dir`,
`ArtifactStore.validate_path` and `DocumentManager._validate_dir_path`, the
conventions folder normalizer, and the transfer-sink upload/download/bundle
checks — delegates
containment to it. Site-specific policy stays local: extension allowlists,
`_validate_dir_path` additionally rejecting the vault root, and read paths
that return `None` instead of raising.

`read()` validates the path inline rather than via `_validate_path()`: if the
resolved path escapes `source_dir`, it returns `None` instead of raising. A
NUL byte is refused there too, as `InvalidRequestError`, before either mode
touches the index or the disk.

Existence is decided with `stat()`, through `utils.fs` in the library and
`_files` in the server (`is_regular_file`, `is_directory`, `path_exists`),
never with `Path.is_file()`, `is_dir()` or `exists()`: on Python 3.14 those
answer `False` for a path the process cannot stat, so a permission problem would read as "not found" (#1625). What pathlib
counts as absent on every version stays absent (`ENOENT`, `ENOTDIR`, `EBADF`,
a symlink loop's `ELOOP`); any other `OSError`, such as a refused permission,
propagates as a fault. Code that acts on every file below a folder
(`move_folder`) walks with `walk_files_strict`, which refuses an unreadable
subfolder instead of skipping it the way `rglob()` does. The index scans take
the opposite default, because one bad file must not abort a reindex: a path
whose stat is refused is "can't tell" (`could_be_regular_file`), so it goes on
to the read and keeps its indexed row when the read fails (#831), and, for
the default `**/*.md` discovery, a directory the walk cannot enter keeps what
was indexed under it rather than reporting it deleted. A custom glob pattern
still skips such a directory silently, and a forced full rebuild starts from
an empty index by design. The server's own files follow the same rule. An
unstatable vector sidecar raises instead of reading as "no store", since the
cold build that follows would later overwrite the real one (#819);
`embeddings_status`, the OKF audit, `list_folders` for conventions, git's
rebase-in-progress check and managed-git bootstrap raise too. Where a safe
outcome already exists, a refused stat takes it on purpose: tracker state that
cannot be read logs `state_file_read_failed` and re-adds everything, the
embeddings convergence keeps every vector when the vault root cannot be
statted, and an unusable user-prompts folder is logged with
`reason=unreadable`. The configured vault directory reports `missing` and
`unreadable` apart (`source_dir_problem`, logged as `vault_directory_missing`
or `vault_directory_unreadable`). Two best-effort probes keep pathlib's
predicate with the reason at the call (the file watcher's root discovery and
`_find_git_root`), and `tests/test_no_pathlib_existence.py` fails any other
call (#1625).

### Lifecycle: Vault.close()

`Vault.close()` must be called on shutdown to release what the vault opened:

1. Closes the :class:`~markdown_vault_core.indexing.IndexWriter` first (30 s
   drain timeout). The writer drains any pending jobs, including the
   final `ProcessDirtyPaths`/`FlushDirtyEmbeddings` chain, so deferred FTS
   upserts and embedding flushes complete before downstream resources tear
   down (#559). Legacy background builds use this same queue (#1483).
2. Drains the background write-callback queue (waits for pending git commits).
3. Closes the SQLite database connection.

It closes only what it opened (#1765, decision 30). The collaborators passed
to the constructor (`git_strategy`, `on_write`, `embedding_provider`,
`summarizer`) belong to whoever built them, and that owner closes them after
the vault, so a flushed push follows the drained commits. The server and the
CLI do this through `VaultInstances.close()`. The one exception is the store a
vault builds for itself when it is given none (#2504, below): that store is the
vault's, and `close()` closes it after the write-callback drain.

The full lifecycle contract is:

```
Vault(...)
  → sync_from_remote_before_index()   # git fetch + ff-only before first index
  → build_index()                     # build FTS index
  → build_embeddings()                # build vector index (when configured)
  → start()                           # launch background pull loop
  → zero or more read/write operations
  → close()                           # stop pull loop, drain writes, release SQLite
  (owner) → VaultInstances.close()    # flush git: the collaborators are the owner's
```

`stop()` may also be called independently to pause the pull loop without closing
the vault (such as during maintenance or test teardown). It is a no-op if the
loop was never started.

In the MCP server, this lifecycle is orchestrated by the `Service` in
`domain.py` (start/stop/close), which the template-owned `_server_deps.py`
lifespan scaffold constructs and drives; the lifespan's `finally` block calls
`Service.stop()`, which calls `close()` and then `VaultInstances.close()`
(#902/#910, #1765). Callers using `Vault` as a Python library must call
`close()` explicitly, then close the collaborators they passed in.

### One-Time Transfer Links (`register_transfer_routes`)

The transfer subsystem lets vault files move out-of-band (to a browser or
another service) without passing bytes through the LLM context. It is an
HTTP-layer feature: the route and tools are registered only on HTTP/SSE
transports and only when `MARKDOWN_VAULT_MCP_BASE_URL` is set.

The capability-link machinery is the `/transfer/{token}` route, the KV-backed
token store, the generic `create_download_link` / `create_upload_link` tools
(with their titles, hints, icons, and the `write` tag on upload), the TTL
clamp, and the per-upload size cap. It was a hand-rolled in-memory subsystem
in this repo (`transfer/`) until #979 adopted `fastmcp-pvl-core`'s shared
framework, and #2241 folds that back in: the registration and the link tools
are `_transfer_links.py` (#2318), the route handler `_transfer_routes.py` and
the sink contract `_transfer_contract.py` (#2319), the token store
`_transfer_store.py` (#2320) and the settings `config_sections.TransferConfig`
(#2321). The domain part
is a `VaultTransferSink` (`_transfer_sink.py`) implementing the `TransferSink`
protocol (`read` / `write`) plus a validator that maps a caller `ref` to a
vault-relative path. Wiring lives in `_server_wiring.py`, which `server.py`'s
DOMAIN-WIRING block calls; it calls `register_transfer_routes(mcp, config.server, config.transfer, sink=…,
validate=…)` and passes the two optional `download_note` / `upload_note`
strings that add vault-specific context to the generic tool descriptions.
The download note names the `okf-bundle` and `okf-bundle:<folder>` refs only
when `OKF_MODE` is not `off`, the same condition under which the sink accepts
them, so the model learns the bundle export where it works and nowhere else
(#1695).

#### Trust model

The `/transfer/{token}` route is mounted outside the auth middleware. The
unguessable token (32 random bytes, URL-safe) is the authorization; no
`Authorization` header is checked on the route. The properties that follow:

- A valid token grants exactly one operation (download or upload) on one opaque
  sink handle (here, a fixed vault path).
- Tokens expire after a configurable TTL (default 3600 s, ceiling 86400 s),
  which is the security-relevant bound.
- Upload size is capped per-upload (`MARKDOWN_VAULT_MCP_TRANSFER_MAX_UPLOAD_BYTES`,
  default 100 MiB); an oversize body is rejected with HTTP 413.
- On success the link is grace-settled rather than hard-burned: its TTL shrinks
  to `MARKDOWN_VAULT_MCP_TRANSFER_GRACE_TTL_S`, so a served-but-stalled transfer
  can reclaim it instead of being stranded by a spent link.
- A transient failure releases the reservation with the full remaining TTL, so
  the transfer can be retried until expiry. A crashed handler's in-flight
  reservation auto-frees after `MARKDOWN_VAULT_MCP_TRANSFER_LEASE_S`.

The token store is KV-backed (`MARKDOWN_VAULT_MCP_KV_STORE_URL`, on-disk state
by default), so live links survive a server restart. The full state-machine and
route mechanics are `_transfer_store.py` and `_transfer_routes.py`, ported from
pvl-core, whose ADR 0001 records the contract.

#### Domain seam (`VaultTransferSink`)

The sink is byte-oriented: the route hands it the opaque sink handle and, for an
upload, the fully-read (size-capped) body.

- **Download** (`read(handle)`): the handle is a vault path. A `.md` note is
  read via `vault.reader.read()` and served as `text/markdown`; any other path
  is read via `vault.reader.read_attachment_bytes()` and served with its MIME type.
  The whole file is materialised in memory (no HTTP range support).
- **Upload** (`write(handle, body)`): a `.md` body is decoded as UTF-8 (BOM
  stripped; a body that does not decode answers 415) and written via `vault.writer.write()`; other extensions are
  written via `vault.writer.write_attachment()`. The write updates the FTS
  index and fires the git-commit callback. Upload handles carry no `if_match`;
  with overwrite protection enabled, uploads require a new file. The normal
  write guard remains authoritative under the write lock, so a file created
  after validation is preserved and the upload returns **409 Conflict**. A
  successful upload creates an existing destination, so a grace-window retry
  also returns 409 while protection is enabled.
- **Validation** (`validate(ref, kind)`): runs at link creation, and the vault
  decides. A download asks `ReaderFacet.check_file`, which looks at the file
  without reading it, so a link for a large attachment costs nothing; a bundle
  ref asks `check_folder`. An upload asks `WriterFacet.check_target`, which
  also refuses a destination inside a git submodule, and is rejected when the
  file exists and `ProjectConfig.write_protect_existing` is true. The sink
  passes the vault's own refusal text on, the same the `read` and `write`
  tools give. An extension is judged before the file is looked for, and a
  symbolic link by its own name and by its target's, where `read` and `write`
  judge the name alone (#1240).
  Downloads remain available inside submodules. The locked upload write still
  performs its own guard check in case the submodule boundary changes later.
  Setting `MARKDOWN_VAULT_MCP_WRITE_PROTECT_EXISTING=false` explicitly allows
  existing destinations at link creation and blind replacement during upload.
  A rejection is a `ToolError` at INFO that tells the model what to pass
  instead. Failing to check a ref (a failed `stat`, no vault) is a server
  fault, not a rejection (#1623).

The sink maps expected error states to pvl-core's `TransferSinkError` contract so
the route returns a semantically correct status instead of a generic 500
(fastmcp-pvl-core#233): a vault that is torn down while the route is still
mounted (the ref-counted session lifespan cleared the singleton) raises
`TransferUnavailableError` (retryable **503**), and a note or attachment that was
validated at mint time but has since been removed raises
`TransferResourceGoneError` (**410 Gone**). On upload, `DocumentExistsError` is
translated to `TransferSinkError(409)` (**409 Conflict**), preserving the file.
The rest of an upload the uploader must change answers 4xx too (#1696), so a
client's mistake never reads as a server fault: a note body that is not UTF-8
is **415 Unsupported Media Type** (RFC 9110 §15.5.16 covers a format problem
found "as a result of inspecting the data directly"), and an
`InvalidRequestError` from the write path is **422 Unprocessable Content**. pvl-core's
route logs only the status and class, so the sink logs the reason itself
(`transfer_upload_refused`, INFO).
The route releases the token reservation on these errors without extending its
expiry; another upload will still conflict while the destination exists. Any
other failure still maps to 500. See the versioned
[transfer reference](reference/fastmcp-transfer.md) for the error and retry
contract, recorded against pvl-core before the fold and ported unchanged.

The upload body is raw bytes (not `multipart/form-data`). The destination
path is decided at link-creation time and cannot be overridden by the uploader.

#### MCP tools

Two MCP tools create tokens and return the capability URL:

- **`create_download_link(path, ttl_seconds=None)`**: read tool (available in
  read-only mode). Validates that `path` exists before minting the token (fail-fast).
  Returns `{url, path, expires_at, expires_in_seconds}`.
- **`create_upload_link(path, ttl_seconds=None)`**: write tool (hidden in
  read-only mode). Validates the destination path (traversal, extension and
  submodule boundary checks) at link-creation time, rejecting existing files
  under the default overwrite protection before minting a capability. Returns
  the same shape.

Both tools require `MARKDOWN_VAULT_MCP_BASE_URL` and raise `ValueError` when it
is unset. Both tools are hidden when the transport is stdio (no HTTP server to
receive the transfer request).

### HTTP Session Persistence

For HTTP/streamable-HTTP transport, the server uses an `EventStore` so MCP
sessions survive container restarts. The backend is configured via the unified
key-value store URL `MARKDOWN_VAULT_MCP_KV_STORE_URL` (the legacy
`MARKDOWN_VAULT_MCP_EVENT_STORE_URL` is still honoured when `KV_STORE_URL` is
unset, with a one-shot deprecation warning):

- **Default** (unset): a file-backed store at `/data/state` (the `events`
  keyspace is namespaced inside the directory). Sessions persist on disk inside
  the Docker state volume.
- **`memory://`**: In-memory store; sessions are lost on restart. Suitable for
  development or single-shot CI environments.

The event store is only constructed for HTTP transport (`serve --transport http`).
stdio transport does not use it.

### Concurrency

The library is **synchronous** internally. This is appropriate for the
single-user vault use case and for Python library consumers (LangChain tools
are typically sync).

In the MCP server layer, use `asyncio.to_thread(vault.reader.search, ...)`
for tool handlers to avoid blocking the FastMCP event loop.

**Future work**: async embedding provider path for non-blocking batch
operations.

### Logging

Follow FastMCP conventions and standard Python logging:
`logging.getLogger(__name__)` throughout. No `print()` for operational output.

**Log level control:** `FASTMCP_LOG_LEVEL` env var controls FastMCP internals
(`DEBUG`, `INFO`, `WARNING`, `ERROR`). Default `INFO`. App loggers use `INFO`
unless overridden by `-v` (sets both app and FastMCP to `DEBUG`). The `httpx`
and `httpcore` loggers are pinned to `WARNING` at the default level so their
per-request `INFO` line does not flood embedding builds; at `-v` they are reset
to `NOTSET` so the root `DEBUG` level governs and they become visible. This
mirrors the logging setup's `uvicorn.access` / `mcp.server.lowlevel.server`
handling, but stays in its own module because these are the vault's HTTP-client
dependencies.

**Request logging:** `make_server()` wires the single
`RequestLoggingMiddleware` (via `wire_middleware_stack`), which emits
family conforming, tool-aware lines: a bare event name first, then
`key=value` pairs, with request timing carried inline on the terminal line.
Tool calls (`tools/call`) use the `tool_call_started` / `tool_call_completed`
/ `tool_call_failed` vocabulary and carry `tool=<name>`; other messages use
`<type>_started` / `<type>_completed` / `<type>_failed`. Output is `key=value`
text by default, or one JSON object per record when
`FASTMCP_ENABLE_RICH_LOGGING=false`. Tracebacks attach to `*_failed` records
when the root logger is at `DEBUG`.

**Auth logging:** At `DEBUG`, the OIDC and bearer auth builders log full
configuration details (secrets redacted). At `INFO`, only the auth mode
decision and a startup summary line are emitted.

## Data Types

All public return types and major internal structures:

```python
from dataclasses import dataclass, field
from typing import Any, Literal

# --- Scanner types ---

@dataclass
class ParsedNote:
    """A parsed markdown document."""
    path: str                         # relative to source_dir, includes .md
    frontmatter: dict[str, Any]       # parsed YAML frontmatter (empty dict if none)
    title: str                        # from frontmatter, first H1, or filename
    chunks: list[Chunk]               # content chunks
    content_hash: str                 # SHA256 of raw file content
    modified_at: float                # file mtime

@dataclass
class Chunk:
    """A chunk of a document, typically a section under a heading."""
    heading: str | None               # heading text, None for preamble
    heading_level: int                # 0 for preamble, 1-6 for headings
    content: str                      # markdown body (frontmatter stripped)
    start_line: int                   # line number in source file

# --- Search types ---

@dataclass
class SectionHit:
    """One section's contribution to a GroupedResult."""
    heading: str | None               # section heading (None for the intro)
    content: str                      # matched snippet (query-relevant window
                                      # by default, full chunk if snippet_words=0)
    score: float                      # chunk-level score after length-downweight

@dataclass
class GroupedResult:
    """A file-grouped search result returned by search(), get_similar(),
    and get_context.similar (since v2.0.0 / issue #469).

    One entry per file with up to chunks_per_file best-matching sections."""
    path: str                         # document relative path
    title: str                        # document title
    folder: str                       # derived folder
    score: float                      # file-level score = max(section.score)
    search_type: Literal["keyword", "semantic", "hybrid"]
    frontmatter: dict[str, Any]       # document frontmatter
    sections: list[SectionHit]        # up to chunks_per_file sections, sorted
                                      # by (score DESC, start_line ASC,
                                      # section_id ASC)
    frontmatter_error: str | None = None  # why the block did not parse (#3258)

@dataclass
class SearchResult:
    """Legacy single-chunk shape.  Retained for backward API compatibility
    (importable from ``markdown_vault_core.types``); new code returns GroupedResult.  Not
    directly returned by search()/get_similar()/get_context after v2.0.0.
    See GroupedResult."""
    path: str                         # document relative path
    title: str                        # document title
    folder: str                       # derived folder
    heading: str | None               # matched section heading (None for summary)
    content: str                      # matched text content
    score: float                      # relevance score (RRF in hybrid mode)
    search_type: Literal["keyword", "semantic"]
    frontmatter: dict[str, Any]       # document frontmatter

@dataclass
class FTSResult:
    """A raw search result from the FTS5 index layer."""
    path: str
    title: str
    folder: str
    heading: str | None
    content: str
    score: float                      # BM25 score (abs value)

# --- CRUD types ---

@dataclass
class NoteContent:
    """Full content of a document, returned by read()."""
    path: str
    title: str
    folder: str
    content: str                      # raw markdown (including frontmatter)
    frontmatter: dict[str, Any]
    modified_at: float
    etag: str                         # SHA256 hex of raw file bytes; use as if_match
    frontmatter_error: str | None = None  # why the block did not parse (#3253)

@dataclass
class NoteInfo:
    """Summary info for a document, returned by list_documents()."""
    path: str
    title: str
    folder: str
    frontmatter: dict[str, Any]
    modified_at: float
    kind: str = "note"                # always "note" for markdown documents
    content_chars: int = 0            # body length; 0 without an index row (#1039)

@dataclass
class ListedNote(NoteInfo):
    """A note as list_documents() lists it, from the content store (#1442)."""
    state: NoteState = "searchable"   # or malformed / unreadable / not_indexed / not_admitted / unavailable

@dataclass
class WriteResult:
    """Result of a write operation."""
    path: str
    created: bool                     # True if new file, False if overwrite
    previous_revision: str | None = None  # commit holding the replaced content (#1137)
    unresolved_links: list[str] | None = None  # set only on request (#1725)
    missing_required_fields: list[str] | None = None  # advice (#1606)

@dataclass
class RevisionContent:
    """A note's content at a git revision (#1137)."""
    path: str                         # the note's path today
    historical_path: str              # the path it carried at that revision
    revision: str
    content: str                      # raw file incl. frontmatter, or one section's body

@dataclass
class EditResult:
    """Result of an edit operation."""
    path: str
    replacements: int                 # always 1 (enforced by edit semantics)
    match_type: str = "exact"         # "exact" or "normalized"
    unresolved_links: list[str] | None = None  # set only on request (#1725)
    missing_required_fields: list[str] | None = None  # advice (#1606)

@dataclass
class DeleteResult:
    """Result of a delete operation."""
    path: str

@dataclass
class RenameResult:
    """Result of a rename operation."""
    old_path: str
    new_path: str
    updated_links: int = 0  # number of source docs updated (update_links=True)
    hint: str | None = None  # why nothing was rewritten (attachment, #1338)

# --- Index types ---

@dataclass
class IndexStats:
    """Statistics from build_index()."""
    documents_indexed: int
    chunks_indexed: int
    skipped: int                      # documents skipped (required_frontmatter)

@dataclass
class ReindexResult:
    """Result of an incremental reindex."""
    added: int
    modified: int
    deleted: int
    unchanged: int
    skipped: int = 0                  # deliberately not indexed (#665)

@dataclass
class VaultStats:
    """Vault-wide statistics."""
    document_count: int
    chunk_count: int
    folder_count: int
    semantic_search_available: bool
    indexed_frontmatter_fields: list[str]
    attachment_extensions: list[str]
    link_count: int = 0               # total rows in the links table
    broken_link_count: int = 0        # links where target_path not in documents
    orphan_count: int = 0             # documents with no inbound or outbound links

# --- Change tracking ---

@dataclass
class ChangeSet:
    """Documents that changed since last index."""
    added: list[str]
    modified: list[str]
    deleted: list[str]
    unchanged: int
    skipped_unchanged: int = 0        # recorded skips, content unchanged (#665)

# --- Graph types ---

@dataclass
class BacklinkInfo:
    """A document that links to a given path."""
    source_path: str
    source_title: str
    link_text: str
    link_type: Literal["markdown", "wikilink", "reference"]
    fragment: str | None = None
    raw_target: str = ""              # literal link string as written in the source file

@dataclass
class OutlinkInfo:
    """A link from a document to another path."""
    target_path: str
    link_text: str
    link_type: Literal["markdown", "wikilink", "reference"]
    fragment: str | None = None
    raw_target: str = ""              # literal link string as written in the source file
    exists: bool = False              # True if target_path is indexed in the vault

@dataclass
class BrokenLinkInfo:
    """A link whose target does not exist in the vault."""
    source_path: str
    source_title: str
    target_path: str
    link_text: str
    link_type: Literal["markdown", "wikilink", "reference"]
    fragment: str | None = None
    raw_target: str = ""              # literal link string as written in the source file

@dataclass
class MostLinkedNote:
    """A document with its inbound backlink count, returned by get_most_linked()."""
    path: str
    title: str
    backlink_count: int               # number of distinct source documents linking here
```

## Database Schema

Full DDL for the SQLite database used by `FTSIndex`:

```sql
-- Documents table: one row per .md file — live documents AND skip
-- tombstones (#1129). skip_category IS NULL marks a live row; a tombstone
-- carries the surfaced skip category/detail, chunk_count = 0, and no child
-- rows at all (no sections/notes_fts/links/document_tags/document_aliases).
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    path TEXT UNIQUE NOT NULL,        -- relative path (document identity)
    title TEXT NOT NULL,
    folder TEXT NOT NULL DEFAULT '',  -- derived from path parent
    frontmatter_json TEXT,            -- raw YAML frontmatter as JSON (for display)
    content_hash TEXT NOT NULL,       -- SHA256 of raw file content
    modified_at REAL NOT NULL,        -- file mtime
    citations_derived INTEGER NOT NULL DEFAULT 0, -- producer semantics for citation rows
    skip_category TEXT,               -- NULL = live; else a SKIP_CATEGORIES value
    skip_detail TEXT NOT NULL DEFAULT '',
    frontmatter_error TEXT            -- why the block could not be read (#3257)
);

-- Reader view: every direct-documents reader goes through this, so
-- tombstones are invisible to all existing consumers. Dropped and
-- recreated on every open so future column additions refresh the
-- SELECT * expansion.
CREATE VIEW documents_live AS
    SELECT * FROM documents WHERE skip_category IS NULL;

-- Sections table: one row per chunk within a document
CREATE TABLE IF NOT EXISTS sections (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL,
    heading TEXT,                     -- heading text, NULL for preamble
    heading_level INTEGER NOT NULL,   -- 0 for preamble, 1-6 for headings
    content TEXT NOT NULL,            -- chunk content (frontmatter stripped)
    start_line INTEGER NOT NULL,      -- line number in source file
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
);

-- Note headings: every ATX heading of a note, in order; the outline's source
-- (#2033). Separate from sections, which keep at most one heading per chunk.
CREATE TABLE IF NOT EXISTS note_headings (
    document_id INTEGER NOT NULL,
    position INTEGER NOT NULL,        -- 0-based order within the note
    heading TEXT NOT NULL,
    heading_level INTEGER NOT NULL,   -- 1-6
    PRIMARY KEY (document_id, position),
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
) WITHOUT ROWID;

-- Document tags: indexed frontmatter key-value pairs
CREATE TABLE IF NOT EXISTS document_tags (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL,
    tag_key TEXT NOT NULL,
    tag_value TEXT NOT NULL,
    UNIQUE(document_id, tag_key, tag_value),
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_tags_kv
    ON document_tags(tag_key, tag_value);

CREATE INDEX IF NOT EXISTS idx_tags_docid
    ON document_tags(document_id);

-- Citation attribution rows are separate from navigation links (#1446).
-- This additive table keeps schema_version at 1. Per note: one status
-- 'declared' row per valid source resource, one row per matched label under
-- its resource, and one row per other label under resource '' (diagnostic for
-- each declared resource of that note), so rows grow linearly with the note.
CREATE TABLE IF NOT EXISTS citations (
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    status TEXT NOT NULL,
    occurrences INTEGER NOT NULL,
    resource TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_citations_resource ON citations(resource);
CREATE INDEX IF NOT EXISTS idx_citations_docid ON citations(document_id);

-- Links: inter-document references extracted from markdown content
CREATE TABLE IF NOT EXISTS links (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL,
    target_path TEXT NOT NULL,        -- resolved relative path (may not exist)
    link_text TEXT NOT NULL DEFAULT '',
    link_type TEXT NOT NULL,          -- 'markdown', 'wikilink', 'reference'
    fragment TEXT,                    -- heading anchor, NULL if none
    raw_target TEXT NOT NULL DEFAULT '',  -- literal link string as written in file
    FOREIGN KEY (source_id) REFERENCES documents(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_links_target ON links(target_path);
CREATE INDEX IF NOT EXISTS idx_links_source ON links(source_id);

-- FTS5 virtual table for full-text search
CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
    path,
    title,
    folder,
    heading,
    content,
    summary,
    tokenize='porter unicode61'
);

-- Bridge table: maps each notes_fts row (one per chunk) back to its
-- document, so deletes go through an indexed rowid lookup instead of a
-- full scan of the content-carrying notes_fts shadow table (#1535).
CREATE TABLE IF NOT EXISTS notes_fts_rowid_map (
    document_id INTEGER NOT NULL,
    fts_rowid INTEGER NOT NULL,
    PRIMARY KEY (document_id, fts_rowid),
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
) WITHOUT ROWID;
```

### Link Extraction

What the outside world does here (CommonMark's link and paragraph rules,
Obsidian's wikilink resolution) is recorded with sources and dates in
[`reference/commonmark-gfm.md`](reference/commonmark-gfm.md) and
[`reference/obsidian-markdown.md`](reference/obsidian-markdown.md); this
section records what this project does with those rules and why.

Links are extracted from markdown content during `parse_note()` and stored in the
`links` table. Three formats are supported:

- **Inline markdown**: `[text](path.md)`, `[text](path.md#heading)`
- **Reference-style**: `[text][ref]` with `[ref]: path.md` definitions
- **Wikilinks**: `[[path]]`, `[[path|alias]]`, `[[path#heading]]`

**A markdown destination is a URL, so its percent-escapes are decoded (#1332).**
`[x](/probe/b%5B1%5D.md)` names `probe/b[1].md`. Obsidian itself writes
markdown links this way (`[Three laws of motion](Three%20laws%20of%20motion.md)`,
with "Use Wikilinks" off; see `reference/obsidian-markdown.md`, "Markdown links
Obsidian writes"), so an Obsidian-authored vault contains exactly this
spelling for every note whose name carries a space, `[`, `]` or parentheses —
the names #1303 / #1305 taught the git layer to handle. Nothing decoded them,
so the encoded spelling resolved to nothing, produced no backlink, and was
skipped by a link-updating rename. Two things the reference leaves
`[unverified]`, each with a fixture named there: whether Obsidian decodes on
lookup (the writer side implies it, but it is not documented), and which
characters beyond spaces Obsidian encodes when it writes a link — which is
what decides whether a rewrite's `quote()` spelling matches what Obsidian
would have written. The rules, enumerated on the issue before the change was
made:

- **The fragment splits before the decode.** An encoded `%23` is a literal
  `#` in the file name; decoding first would read it as the fragment marker
  and truncate the target.
- **Three escapes are refused, and a refusal leaves the whole destination
  exactly as written** — today's behaviour for every encoded link, so it stays
  visible to `get_broken_links` and never resolves onto an unrelated note. An
  encoded separator (`%2F`) is path *data*: `dir%2Fnote.md` names one file
  that cannot exist, and decoding it would point the link at the unrelated
  note actually at `dir/note.md`, complete with a false backlink and a rename
  that rewrites it. An encoded NUL (`%00`) names nothing any file system
  allows. An escape that is not valid UTF-8 (`bad%FF.md`) would have `unquote`
  substitute U+FFFD, inventing a name and collapsing distinct malformed
  spellings onto one target. There is no partial decode: `dir%2Fno%20te.md`
  stays `dir%2Fno%20te.md`. `decode_link_target` in `utils/links.py` is the
  single decoder, shared by extraction and by the rename-shape comparison.
- **What is not an escape passes through**: a `%` not followed by two hex
  digits, and `+`, which is a space only in form encoding. A decoded `%2E%2E`
  meets the same root check as a literal `..`, since the decode runs first:
  one that climbs above the root is external and broken (#2416).
- **`raw_target` keeps the spelling as written**, because it is what
  `apply_link_replacement` searches for in the file. Only `target_path` is
  decoded.
- **Order against the other decodings.** CommonMark decodes backslash escapes
  and entity references in a destination (`reference/commonmark-gfm.md`,
  "Inline links": `[a](x\*.md)` names `x*.md`, `[a](x&#46;md)` names `x.md`)
  *before* the destination is a URL; percent-decoding is the URL layer after
  that. The scanner decodes them in that order (#1353): backslash escapes
  and entity references first, `decode_link_target` after, never before —
  and so before the attachment classification below, which is asked of the
  decoded destination; `[paper](<my report.pdf>)` and
  `[paper](report.pdf "PDF")` therefore name an attachment and are not
  links, like every other spelling of the same reference.

**Wikilinks are not decoded.** Obsidian writes wikilink targets literally, so
`%20` in one is part of the name; decoding would break a note genuinely
carrying a `%`. This is the one place the two link families deliberately
disagree, and `_resolve_link_path` takes a `decode_markdown` flag rather than
guessing.

**A rewrite keeps the spelling, not just the shape.** `compute_new_raw_target`
detects a link's shape by comparing its destination to `old_path`, which is
never encoded, so an encoded root-relative link never compared equal and fell
into the relative-to-source branch, coming back rewritten as a relative link:
the #1105 fidelity defect reached by a second route. The comparison is now
made against the decoded destination, and the replacement is re-encoded
(`quote`, `safe="/"`) only when the original was encoded; a refused
destination never decoded, so it is not re-encoded either. An original
written literally gets the new name through `encode_uri_path`, which keeps
literal everything RFC 3986 admits in a path and encodes only the rest
(below; #2417).

**A destination is read by CommonMark's grammar, in any of its spellings
(#1353).** It used to be everything up to the first `)`, so the five spellings
§6.3 defines beyond the literal one stored targets no file can have:
`[x](<my note.md>)` stored `sub/<my note.md>`, `[x](note.md "title")` stored
`note.md "title"`, `[x](a(b).md)` stored `a(b`, and `\(` or `&amp;` stayed
raw. `_parse_destination` now reads what follows `](` the way
[`reference/commonmark-gfm.md`](reference/commonmark-gfm.md) ("Inline links")
records the spec: optional spaces or tabs; either the `<…>` form (no line
ending, no unescaped `<` or `>`; spaces and `)` allowed inside) or the plain
form (parentheses escaped or balanced); then an optional title in `"…"`,
`'…'` or `(…)`, escapes honoured; then `)`. Reference definitions get the same
title stripping, escape-aware. The destination is then decoded by one
function, `decode_markdown_destination` in `utils/links.py`: the `<…>`
brackets come off, backslash escapes before ASCII punctuation and entity
references are decoded — only a valid HTML5 entity name with its `;`, or a
numeric reference, as §2.5 has it; `&notes` stays literal where
`html.unescape` would read HTML5's legacy `&not` — and then
`decode_link_target` runs the URL layer with its refusals. The fragment
splits after the brackets come off and at the first `#` that is neither
escaped (`\#`; an escaped backslash before it, `\\#`, does not count) nor
the `#` of a well-formed numeric reference (`&#46;`), for the same reason
`%23` splits after the percent-decode; `split_markdown_fragment` is shared
with the rename path.

**The rewrite finds a link the same way the index does (#1521).** Those two
had drifted apart. #1517 taught the read side that a `\]` does not close a
link's text; `apply_link_replacement` kept the negated class
(`(?<!!)(\[[^\]]*?\])\(`), so `[Bra\]cket](old.md)` became a link the index
held and the rewrite could not see. A rename found the backlink row, computed
a replacement, matched nothing, wrote the file back byte-identical — and
reported it as updated. The link went on naming a file that no longer
existed, and the operation said it had handled it.

So `find_bracket_span` and `find_inline_link_open` moved out of `scanner.py`
into `utils/links.py`, where both sides reach them, and the rewrite scans with
the opener the index is built with. **One primitive, not two** is the whole
point: any future change to where a link's text ends now moves both sides at
once, which is the property whose absence produced the defect. Only the
destination stays a literal comparison, and that is correct — `raw_target` is
the destination as the file spells it, so equality is the right test and the
pointy, encoded and escaped spellings need no case of their own.

An escape-aware class was measured rather than assumed, as #1517 and #1519
measured theirs: it is not affordable here either, and the literal
destination that follows it does not bound the retry (39 KB of `[a\]b` costs
about 5 s, quadrupling per doubling). The scan also removes an instance of
#1343 nobody had noticed on this side — the superseded pattern was already
quadratic on a run of bare `[`, 291 ms at 8000, paid once per source file on
every rename. The honest cost is the ordinary case: about 2x on a file of
20000 real links (12.3 ms to 25.7 ms), both linear.

The claim is pinned as **agreement with the index** rather than as agreement
with the pattern it replaced, because the latter is what was wrong: for any
content, the rewrite replaces exactly the destinations the index stored
(`tests/test_links_rewrite_agrees_with_index.py`, exhaustive over the
characters that decide it).

One backslash-free input changes, deliberately. `![[](old.md)` is a link for
CommonMark — `![` is literal text and `[](old.md)` an empty link — which the
scanner's `!` lookbehind reads as an image and does not index, a departure
that predates this. The old pattern rewrote it anyway, because a failed
`(?<!!)` made the engine retry from the inner `[`. Keeping that retry costs
26 s on 16000 `![`, so the rewrite now agrees with the index and the
misreading stays **one** question about the read side rather than two
answers; it is filed as #1526.

A source the rewrite cannot change is no longer counted as updated, written
back, or announced to the write callbacks — and the mismatch is logged
(`link_rewrite_matched_nothing`). A row the rewrite cannot find means the
index and the file disagree, which is a defect to see rather than a no-op to
absorb; #1521 was invisible precisely because that case was counted as a
success.

`raw_target` keeps the destination **as written, title excluded** —
`<my note.md>`, `a\(b\).md` — because `apply_link_replacement` searches the
file for it; `target_path` comes from the decoded form. That is also why the
rename path had to move with this: a `<…>` link that now resolves is a backlink
a rename rewrites, and `compute_new_raw_target` compared the destination with
its brackets on, fell into the relative branch and would have written
`[x](new.md#frag>)`. It now takes the brackets off for the comparison, decodes
escapes and entities as well as percent-escapes, and puts the brackets back
on the answer: pointy stays pointy, plain stays plain. The new name itself
is written as an RFC 3986 URI reference through `encode_uri_path` (OKF 0.3
§6, #2417), inside the brackets too, so it carries no backslash escape; what
RFC 3986 admits in a path stays literal, so an author who wrote literally
still sees a literal name wherever the URI grammar allows one. Two classes
of name motivated the repairs, drawn on what the new name would be *read
as* rather than on which character it is.

The first is the **re-pointing** class: the link still parses, so nothing
looks wrong, and it names something else. `#` (and `<`/`>` inside the pointy
form) is read as a fragment, or as an anchor when the name begins with one,
and a parenthesis that will not parse in the plain form ends the destination
early, so `/notes/a)b.md` becomes a link to `notes/a`. Those are
percent-encoded on rewrite (`%23y.md`, `<new%3Ex.md>`, `/notes/a%29b.md`);
they were backslash-escaped until #2417, but a backslash is not a URI
character. A literal `%` is always written `%25` and a `&` `%26`, so
decoding preserves those characters in the path. The paren half was first
assigned to the *other* class and left unrepaired; #1516 showed that only an
unbalanced `(` breaks visibly, while a `)` re-points silently, so both are
now encoded.

The second is the **invalidity** class: a space (or an ASCII control
character) ends a plain destination and the rest is read as a title, so the
line is not a link at all. Those are percent-encoded,
matching what Obsidian's own writer emits (`/Project%20Notes/target.md`,
#1494).

The parenthesis repair does not reach the other spellings: `<…>` holds a
parenthesis already, and a percent-encoded original is re-encoded by
`quote`. An author's fragment is re-attached as found, with only the two
plain-form repairs (space, unbalanced parenthesis). Encoding stays minimal — a **balanced** `a(b).md`
parses in the plain form, so it is left literal, and the write-side depth
limit mirrors the parser's three levels rather than guessing
(`_MAX_PLAIN_PAREN_DEPTH`; the agreement is pinned by a test, so a change to
either side fails loudly rather than silently emitting a link that no longer
resolves).

Departures, pinned: parentheses balance to three levels, the depth §6.3's own
examples reach, so a pathological line stays one linear regex pass (deeper
nesting is no link); spaces and tabs stay accepted in a plain destination
(only spaces and tabs are trimmed at its edges; a NBSP is a character of it); no line
ending inside the parentheses (#1334); link text is still not
bracket-balanced (`[a [b] c](x)`); wikilinks are untouched.
`INDEX_SEMANTICS_VERSION` 7 → 8 gives those links their targets on upgrade.

**An inline link's text is read with escapes honoured (#1517).** The
destination learned CommonMark's grammar in #1353; the text did not, and
stayed a negated class (`\[([^\]]*)\]\(`) that cannot see a backslash. So a
`\]` closed the text and `[a\]b](x.md)` — a valid link — produced no row at
all: no outlink, no backlink. #1513's escaped titles landed in exactly that
hole, rendering in Obsidian and on the docs site while reaching the graph
nowhere. `_find_inline_link_open` replaces the class with a scan that skips
an escaped bracket, and the opposite spelling goes the other way:
`[a\](x.md)`, whose `]` is escaped, closes no link for CommonMark either and
no longer stores one.

The opener is a **scan rather than a wider class** for a measured reason. An
escape-aware class has to read past every escaped `]`, so the engine's retry
from each `[` turns quadratic: on one 40 KB paragraph of `[a\]b` the class
costs about 6 s where the scan costs about 7 ms, and the scan is also faster
than the class it replaced on the *existing* pathological case, a long run of
`[`. It steps between `[`, `]` and `\` with one regex search rather than over
every character, so a note with no brackets costs a failed search rather than
a Python loop its whole length — about 10% over the old class across this
repository's own 2.7 MiB of markdown.

Matching otherwise follows the class it replaces exactly: the first `[` since
the last unescaped `]` opens the text, which ends at the first unescaped `]`,
and that `]` must be followed by `(`. The equivalence is the claim the bump
rests on, so it is pinned as a differential property over generated bracket
soup (`tests/test_links_escaped_text.py`) rather than by example: a note
carrying no backslash indexes exactly as it did. `INDEX_SEMANTICS_VERSION`
9 → 10 records the links that were missing and drops the ones that were never
links.

One thing this deliberately left: link text is still not bracket-balanced
(`[a [b] c](x)`), which needs counting rather than escape-awareness. #1526
did the counting; see below.

**The reference family reads its labels the same way (#1519).** The change
above left `_RE_REF_USAGE` and `_RE_REF_DEF` on the plain class, so
`[Bra\]cket][ref]` and `[r\]ef]: x.md` kept losing their rows while the
inline spelling beside them gained its own — the same defect, one PR apart
and inside the same unreleased range, which is why one semantics note
covers both. Both now read a label through `_find_bracket_span`, the
primitive the inline opener was refactored onto: it returns the next `[…]`
with escapes honoured, and each caller adds its own shape test.
`_find_inline_link_open`
requires a `(` after the span; `_find_reference_usage` requires a second span
immediately adjacent, which is why the inline scan did not simply drop in;
`_iter_reference_definitions` requires a `:` and reads the target with the
same multi-line tail the pattern it replaced used.

A label spelled with an escape has to survive on **both** sides to link,
because CommonMark normalises a label by case-folding and collapsing
whitespace, not by resolving escapes. That is also why the definition side is
not separable: `[a\]b]` can only ever be written with the backslash, so a
usage that reads it and a definition that does not can never meet.

The escape-aware class stays unaffordable here, now measured for this family
too: on one 19 KB run of `[a\]b` the class costs 1.9 s against the scan's
2.4 ms, and 23 KB of the definition shape costs 2.5 s against 2.4 ms, both
quadrupling per doubling where the scan doubles. The definition scan also
removes an existing quadratic that had nothing to do with escapes: 4000
line-opening `[` that never close cost 395 ms before and 9 ms now. The price
is about 6% across this repository's own 2.8 MiB of markdown (247 ms → 262 ms,
the same 381 links), and roughly twice the old class on a bracket-dense body
that yields no links at all.

The equivalence is again the claim the semantics note rests on, and again
pinned as a differential property rather than by example
(`tests/test_links_escaped_reference_labels.py`): both scans agree with the
patterns they replaced on *every* short backslash-free string, sequence and
resume points included. `INDEX_SEMANTICS_VERSION` stays 10 rather than
becoming 11 — no tag contains the commit that set it, so the value already
covers the next release and its note is extended instead (`AGENTS.md`, once
per release).

What this left: the **shortcut** form `[ref]` was still not extracted, a
standing gap rather than anything new. It is why `[a\][ref]` — whose label
runs past the escaped `]` and so is not a full reference link — lost a row
that a CommonMark reader still found, by reading the leftover `[ref]` as a
shortcut. #1531 supplied the form and that input now links; bracket
balancing was likewise untouched until then.

**A `]` closes the nearest unmatched `[` (#1526).** The opener was the
*first* `[` since the last unescaped `]`. CommonMark's is the **nearest
unmatched** one (§6.3): a `]` matches the innermost `[` still open, and an
opener that closes nothing is discarded rather than swallowing what follows.

That single difference was three separately recorded departures, which is
why they are fixed together rather than one at a time — they were never
three defects:

| Input | stored before | stored now | a CommonMark reader |
| --- | --- | --- | --- |
| `[a[b](x.md)` | text `a[b` | text `b` | text `b` |
| `[a [b] c](x.md)` | **no row** | text `a [b] c` | text `a [b] c` |
| `![a[b](x.md)` | **no row** | text `b` | text `b` |

The third is #1526 as filed: the `!` sits before the *outer* `[`, so the
image test fired on a construct whose link opens at the inner one. The
second is the bracket-balancing departure this document had recorded since
#1334 on the ground that it "needs counting rather than escape-awareness" —
true, and the counting is a stack, not a second pass. The first was never
filed at all; it was visible only in a stored `link_text`.

Two rules travel with the opener. An opener preceded by an unescaped `!` is
an image, so its own span yields no row — but a link *inside* an image's
description still does, because it closes first (§6.4, Ex. 575). And once a
link is found, every *link* opener still on the stack is deactivated while
an image opener stays live (Ex. 575), because links
may not contain links (Ex. 518): in `[a [b](y) c](x)` only `b` links.

`iter_inline_links` in `utils/links.py` is where this lives, and the
destination grammar moved there with it. **One grammar, read and written**:
`_extract_inline_links` and `apply_link_replacement` both consume the
iterator, so the two cannot disagree about which links exist — the property
whose absence was #1521, now covering the opener as well as the escape.
The walk pushes and pops each opener at most once and steps between `[`,
`]` and `\` rather than over every character, so it stays linear: 200000
unmatched `[` cost one push apiece and no rescan, and the whole walk runs
about 2x the opener scan it replaces while also parsing destinations.

The claim is **agreement with a CommonMark reader**, not with the matcher
this replaced — that matcher is what was wrong. Across 194801 generated
bracket arrangements the scanner now disagrees with `markdown-it-py` in 0
cases, where it disagreed in 200 before
(`tests/test_links_commonmark_openers.py`). `INDEX_SEMANTICS_VERSION` stays
10: no tag contains the commit that set it, so this reaches a deployed vault
in the same rebuild as #1517 and #1519.

What this leaves: an empty destination (`[a]()`) still stores no row, and
reference links still take the first opener rather than the nearest — the
reference family's shape is two adjacent bracket spans rather than one
followed by `(`, so the inline iterator did not drop in, and its before and
after wanted measuring on their own. Carried across in #1528, below. (An
earlier draft of this paragraph gave the reason as keeping a second
semantic delta out of one `INDEX_SEMANTICS_VERSION` bump. That was wrong:
the bump is once per *release*, so a second delta in the same unreleased
range rides the same version and costs nothing — which is exactly what
#1528 then did.)

**The reference family opens at the nearest unmatched `[` too (#1528).**
Carrying the rule across, one family to the right, with the same three
shapes falling out of it:

| Input | stored before | stored now | a CommonMark reader |
| --- | --- | --- | --- |
| `[a[b][r]` | text `a[b` | text `b` | text `b` |
| `[a [b] c][r]` | **no row** | text `a [b] c` | text `a [b] c` |
| `![alt][r]` | text `alt` | **no row** | an image, no link |

The third is the one that *removes* rows, and it removes only an image
reference naming a **note**: one naming an actual image already stored
nothing, dropped by the attachment filter, which is why a reference scan
with no image test at all went unnoticed for so long.

What made the carry-across cheap is that the shared piece is the **walk**,
not the scan. `iter_bracket_links` in `utils/links.py` holds the delimiter
stack, the image rule and the deactivation rule; each family passes only a
test for what must *follow* a closed span — a destination in `(…)` for the
inline form, a second adjacent span for the reference form. So the rule
lives in one function and cannot drift between the families, which is
#1521's lesson applied one abstraction lower.

The claim is again agreement with a CommonMark reader, and this time it is
stated as **containment**: every row the scanner stores is a row the reader
stores, with the same text, target and order. That is asserted over the
whole generated corpus with no exclusions, and it is the exact shape of
what #1528 was — inventing a row, mistexting one, or reordering them all
break it.

The counts want their corpus named, because two are in play and they differ
by an order of magnitude. Both run the same 97655 bracket arrangements
(97131 once those reaching a wikilink are excluded) and differ only in
which labels are defined:

| defined labels | disagreed before | after | fixed | newly broken |
| --- | --- | --- | --- | --- |
| one, `[ar]` | 466 | 462 | 4 | 0 |
| two, `[a]` and `[r]` | 5682 | 5574 | 108 | 0 |

The narrow set is what the containment property runs on, and it is nearly
blind to this change: with a two-character label, `[a[b][ar]` needs nine
characters and the generator stops at seven, so only four of its inputs
exercise the fix at all. Single-letter labels make those shapes fit, which
is where the 108 comes from — at the cost of firing the shortcut form
constantly, so containment does not hold there and that corpus is pinned by
count instead. Both are in `tests/test_links_reference_openers.py`; the
*before* column needs the pre-change code, so it is a recorded measurement
rather than one CI repeats.

What this left was the **shortcut form** (`[label]` with no second span),
which no version had ever stored and which was then the whole of the
remaining disagreement. #1531 supplied it; the paragraph below records
what that took.

**`[label]` alone is a link (#1531).** The last of the four reference
forms, and the one that turned the family's agreement with a CommonMark
reader from "contained" into "exact": 462 disagreements to 0 on the narrow
corpus, 5574 to 0 on the wide one.

It is a **ladder**, not another shape, and the rungs are not independent:
full (`[text][label]`, only when *label* is defined), then collapsed
(`[text][]`), then shortcut (`[text]`). Two things follow that a shape test
cannot express, and both were found by measuring rather than by reading the
spec:

- **The test consults the definition table.** Whether `[a][b]` is a link
  depends on what is defined, so the reference family's `follow` is a
  closure over `ref_defs` where the inline family's is a plain function.
  That is the layering change #1531 was filed to warn about, and it is the
  reason this could not ride along with #1528.
- **Failing to *resolve* differs from failing to *parse*.** A label that
  parses but is undefined ends the ladder — the reader spent the second
  span on it. A second span that is not a valid label at all (`[[]`, whose
  brackets do not balance) was never a candidate, so the ladder falls
  through to the shortcut. That is the whole difference between `[ar][a]`
  (no link) and `[a][[]` (a link on `a`), and it needs `_parse_link_label`,
  which requires balance, rather than `find_bracket_span`, which does not.

The form also breaks something nothing else did: **a definition line is
itself a label standing alone**. `[r]: x.md` matched no previous usage
shape, so nothing had to exclude it; under the shortcut rung it matches at
once. Definitions are therefore blanked out of a region before the usage
scan, which is what a reader does. Three successive attempts to test for
one *in place* were each wrong on some generated input — a bare `:` is not
enough (`See [ar]: here` is a link), a line-initial `:` is not either
(`[ar]:` with no destination defines nothing), and the destination may sit
on the next line — which is the argument for reusing the definition scan's
own answer instead of approximating it.

Two **pre-existing** defects in that definition scan surfaced here, and
both change rows for every form, not just the new one. A destination could
be taken from beyond a blank line, and a label could contain one; §4.7 and
§6.3 allow neither. Each produced a wrong entry in the definition table
that nothing ever resolved against, because the two-span usage shape could
not reference it — so the table was wrong for as long as it has existed and
no row showed it. The shortcut form is the first thing to read that table
for a label the author wrote bare, which is why these appear in this
change and not an earlier one.

**What self-review then caught, and the one lesson worth keeping.** A
review pass over #1531's cumulative diff found six further defects, all
fixed here, and the pattern joining them is sharper than any of them:
*every earlier reference form needed a second bracket span, and the
shortcut rung does not*. Rather than a fourth rung, it is the first form whose match is
decided by a span's text alone — so every guarantee that rested on "some
other construct already owns this span, and a `(` or a `[[` is not a
bracket span" stopped holding at once.

| what broke | before | after the rung | a reader |
| --- | --- | --- | --- |
| `[a](x.md)` with `[a]` defined | `a → x.md` | **plus** `a → y.md` | `a → x.md` |
| `[TODO]: revisit [a][r] later` | `a → x.md` | **no row** | `a → x.md` |
| `[ ]: x.md`, then `[]` or `[ ]` | no row | **two rows** | no row |
| `[^a][r]` | no row | `^a → x.md` | CommonMark yes, GFM no |
| `[[a]]` with `[a]` defined | wikilink only | **plus** `a → y.md` | n/a (Obsidian) |

The first is precedence: §6.3 tries the inline destination before any
reference rung, so `inline_link_follows` is now rung zero. It asks whether
the inline form *closed*, not whether it yielded a target, because `[a]()`
is a link to the empty string for a reader — a span spoken for with
nothing to index — while `[a](unclosed` never closed and is a genuine
shortcut. Those two cases pull in opposite directions and are why a test
for a literal `(` is wrong both ways.

The second is the greedy definition tail meeting a consumer for the first
time. The tail has always run to the end of the line, which over-matches;
that was free while nothing used the span bounds, and blanking uses them.
`_blank_end` cuts to the destination and its title instead, so prose on a
line the scan merely *thought* was a definition keeps its links.

The third is a third latent table entry of exactly the kind described
above — `[^\]]+` admitted `[ ]` and keyed it `""` — and the one that would
have made every unchecked task box in the vault a link. The fourth is half
of #1104's footnote guard: the ladder subsumes a footnote in the *second*
span, never in the text, and treating footnotes as prose is a deliberate
GFM departure that outlives the rewrite.

The fifth is the same collision one family over: `[[a]]` is a wikilink
here, and its inner `[a]` is a bracket span like any other. Wikilink spans
are now blanked out of the reference scan exactly as definitions are, from
`_find_wikilink`'s **own answer** rather than by testing for the `[[…]]`
shape — `_find_wikilink` grew a start offset for it. The shape test is
what `[[a]b][ar]` defeats: it opens with `[[` and never closes `]]`, so no
wikilink is there and the full reference stands, which is what a reader
reads too.

That one also shows why the corpora had to change and not merely grow.
Before the blanking, `[[a]]` produced a wikilink row *and* a spurious
reference row — and the spurious row matched markdown-it, because a reader
really does read `[[a]]` as a bracket around a shortcut. The corpus passed
on two errors cancelling. Removing the row exposed the divergence, which
is the older, deliberate Obsidian departure, so all three corpora now skip
inputs the wikilink family claims, and say why.

A **sixth** came out of the fix for the second, and is the same lesson
one level down. `_blank_end` cutting to the destination left open what to
do when there is no destination: `[r]:` followed by nothing, or
`[r]: <unclosed`. Cutting the line lost a row (a reader parses it as
prose, so a `[r]` in it is a shortcut); cutting nothing kept the row but
left the *table* holding `r → <unclosed`, which the shortcut rung then
resolved. Neither half works alone, because the defect is that the scan
yields a "definition" that `_collect_reference_definitions` and the cut
then disagree about. §4.7 settles it: no destination, no definition, so
`_iter_definition_matches` rejects it outright and the table and the cut
stay in lockstep by construction.

**The lesson is about the corpora, not the code.** Each was built from the
characters its own form needs: `[]!ar` for the opener rule, `[]:\nar` for
the ladder. None contained a `(`, a space, a `^` or a `[[`, and every
defect above lives in one of those characters. "0 disagreements over
97,655 arrangements" was true and still missed all five, because an
exhaustive sweep of the wrong alphabet is exhaustive about nothing else.
`TestAgreementWhereTheOtherFormsMeet` adds `()` and a space and compares
*both* families' rows at once; it fails at length five without the
precedence fix.

Widening the alphabet also turned up three places **markdown-it departs
from the spec**, which matter because the corpora use it as their oracle
and a deviation there reads as a defect here. They are recorded with
their evidence in
[`reference/commonmark-gfm.md`](reference/commonmark-gfm.md) and excluded
from the sweep by name rather than silently.

**A link is matched inside one paragraph, never across a boundary (#1334).**
The three patterns used to run over the whole code-stripped body, and their
negated character classes admit line endings, so a stray unmatched `[` paired
with a `](` paragraphs later and stored pages of prose as `link_text` — several
multi-kilobyte blobs per `get_broken_links` call on a vault of converted PDFs.
The body is now walked line by line into *regions* and each of inline links,
reference usages and wikilinks is matched one region at a time; reference
*definitions* stay document-wide, since they live wherever the author put
them. The returned list keeps its grouped order (inline, reference, wikilink).
Which lines end a paragraph is taken row by row from
[`reference/commonmark-gfm.md`](reference/commonmark-gfm.md) ("Paragraph
boundaries the scanner should honour"), and the walk is *line shape only* — no
open-item or open-fence state, and no quote state beyond what the line itself
carries. The block-quote prefix (`>`, `> >`, up to three leading spaces each)
is stripped and its depth counted *before* the shape is read, so a blank line
inside a quote — which is spelled `>` or `>>`, not as whitespace — and a
break, heading or item inside a quote are what they are (the review finding
that closed the second attempt's round on Codex's `>` case, generalised):

- **Separators** (end the region, carry nothing): a blank or whitespace-only
  line, a bare quote marker at any depth, a thematic break, a setext
  underline.
- **A heading** (`#`–`######` plus space, up to three leading spaces) is a
  region by itself, so a link written on the heading line survives — the
  second attempt (#1348) split on the heading and silently dropped
  `## See also: [[Related]]` edges.
- **Openers** (start a region that includes the line): a bullet item; an
  ordered item; a line whose quote depth is greater than the line before
  (a block quote interrupts a paragraph, §5.1), while a line at the same or a
  shallower depth continues it (consecutive `> ` lines are one paragraph;
  `> > a` then `> b` is Ex. 233's lazy continuation). Known cost, pinned: a
  line whose depth grows again after such a lazy line (`> a`, `b`, `> c`; or
  `> > a`, `> b`, `> > c`) opens a new region, which the spec would not.
- Everything else is continuation text, as the spec has it for indented code,
  `[r]: x.md` lines, HTML type-7 tags, table rows and lazy continuations.

The patterns themselves keep their plain negated classes — the region bounds
them — because a bounded alternation measured 7–8x slower on adversarial
input (#1339); the inline destination class and the wikilink target class
additionally exclude a line ending, since a destination never contains one
(a name with one names no file). Code is stripped in two steps around the
split: fenced blocks before it, both fences anchored to a line start so three
backticks in prose cannot swallow the blank line after them; inline spans per
region after it, so a span filling a whole line does not leave a blank line
for the walker to split on. Line endings are normalised
(`\r\n` and lone `\r` → `\n`) once before anything is matched, the way
python-frontmatter already normalises CRLF on ingestion, so a CR-only note's
reference definitions are found too. Two deliberate departures from the spec
table: *every* ordered marker opens a region, not only `1.` (§5.2 Ex. 304 makes
`2. text` after prose continuation text, but converted PDFs are numbered lists
and a stray `[` in one item must not pair into the next — a link whose text
soft-breaks onto a `2. ` line is the pinned cost); and a destination wrapped
onto its own line inside the parentheses (`[a](\nx.md\n)`, legal in §6.3) is
not recognised, since that shape is exactly what the defect produced. Not
honoured, by choice: HTML block openers, GFM table delimiter rows, unclosed
fences (a `_strip_fenced_code` matter), and a nested item indented four or more
spaces (continuation by the shape rule; the under-split is bounded by the next
honoured boundary). The quadratic cost of the wikilink pattern *inside* one
region with no boundaries was left open here and is closed below (#1343).
`INDEX_SEMANTICS_VERSION` 6 → 7 drops the stray-bracket rows on upgrade.

**The wikilink matcher is linear on a bracket run (#1343).** A region walk
(#1334) bounds what the patterns see to one paragraph, which is why the two
bracket scans above are the fast path on ordinary notes. It does nothing for
a document with no blank lines in it, and that is the shape the defect takes:
a bracketed-citation export gone wrong, or pasted log or JSON that was never
fenced. `\[\[([^\]|\n]+)(?:\|([^\]]+))?\]\]` rescans forward from every
`[[` in such a run, so the cost is quadratic — `extract_links` on 40000 `[`
measured about 29 s when the issue was filed, and one file like that stalls
the *whole vault*, because indexing runs single-threaded over one write queue
and nothing surfaces which file is responsible.

`_find_wikilink` replaces the pattern with a scan, and the reason it is
linear rather than merely faster is worth stating: those retries all ask the
same question. A target ends at the first `]]`, `|` or line ending after the
`[[`, and that stop is the same character whichever `[[` of a run opened it;
everything the match then needs is read from the stop onwards. So a failure
at the stop is a failure for every opener before it, and the search resumes
past the stop rather than at the next `[`. The stop is never itself a `[`, so
resuming there skips no opener that could have matched.

**The argument binds every forward search, not just the first.** The scan's
first version applied it only to the target and was therefore still
quadratic on a shape one character to the right: a pipe ends a target too,
and the alias search that follows it resumed at the pipe rather than past
its own reading, so every opener re-ran it. `[[a|` × 32000 cost 515 ms and
quadrupled per doubling; `[[a|b` × n closed by a single `]` did the same by
a second route, where the alias search *succeeded* and the `]]` test failed.
Caught in review on #1524 by reading the argument rather than by the tests,
which measured only bare `[` — all three shapes are pinned now, by a growth
ratio and by a wall clock chosen to be one the defect actually crosses. The
single-bracket target correction (#1384) changes that recovery: after an
alias fails, retry openers following its pipe, since `[[a|text [[Sq]uare]]`
contains a valid inner target. Cache the next alias-closing bracket across
those retries instead of searching for it again. Both target scans and
uncached alias searches advance monotonically, preserving linear work.

| Input | before | after |
| --- | --- | --- |
| `extract_links` on `[` × 16000 | 6026 ms | 16 ms |
| `extract_links` on `[` × 40000 | ~29 s (issue), 36 s measured for the pattern alone | 40 ms |

Two alternatives were measured and rejected. **Possessive quantifiers**
(`[^\]|\n]++`, Python 3.11+) are provably equivalent here — giving a
character back can never help, because the given-back character is by
construction not the `|` or `]` the pattern needs next — and they do remove
the inner backtracking, 9x on this input. They leave the shape quadratic,
because the retry from every `[[` is the real cost: 40 ms → 165 ms → 642 ms
for 4000 → 8000 → 16000. **A guard on the scanned unit**, the issue's own
suggested direction, was not pursued: refusing to link-scan a bracket-dense
body drops real rows to bound a cost the scan simply removes.

The original scan preserved the replaced pattern's rows (#1343). Since
#1384, a single `]` is allowed in the target: `[[Sq]uare]]` now links to
`Sq]uare.md`, matching the observed Obsidian behavior. A closing pair ends
the target, so the shared-stop argument still holds. Pipes and line endings
remain target boundaries; the alias grammar is unchanged. The exhaustive
short-input property in `tests/test_links_wikilink_scan.py` compares the
scan to this updated grammar. `INDEX_SEMANTICS_VERSION` 12 rebuilds stored
link rows, since version 11 shipped in v6.1.1. Embeds are still indexed as
links and the leftmost `[[` still wins, so `[[[a]]` links `[a`.

**Backtick and title-separator runs (#1749).** Inline-code matching and
trailing link-title matching start only at the beginning of a backtick or
space/tab run, respectively. Retrying at each interior character reached the
same following text after scanning the rest of the run, making an unmatched
run quadratic. A negative lookbehind after the first character prevents those
redundant retries while retaining the engine's fast search for that first
character, without changing the matched spans. The title pattern remains shared
by extraction and rewriting. Differential tests against the old patterns and
owner-level time bounds are in `tests/test_links_regex_runs.py`; no stored-row
semantics change or `INDEX_SEMANTICS_VERSION` bump is needed.

**Exclusions**: links inside fenced code blocks (`` ``` ``) and inline code (`` ` ``)
are not extracted. External destinations and pure anchors are skipped. "External"
is decided by shape, not by allowlist (#1335): a destination carrying any URI
scheme (`[A-Za-z][A-Za-z0-9+.-]+:`, so `https:`, `mailto:`, `file:`,
`obsidian:`, `zotero:` alike) or the protocol-relative `//host` prefix, which has
no scheme to detect. Two or more characters are required before the colon so a
Windows drive (`C:/notes/x.md`) stays a path; the known cost is that a file
name shaped like `draft:v2.md` reads as a scheme. The test applies at all three
extraction sites, wikilinks included. A relative or root-relative target whose
`..` climbs above the vault root is external too, but it is reported broken
rather than skipped (#2416; Path resolution, below). "Pure anchor" covers every spelling of a same-document reference:
a markdown destination whose *written* path part — brackets off, fragment
split before any decoding — is empty (`#heading`, `<#heading>`, in an inline
link or a reference definition), and the wikilink form `[[#heading]]` (issue
#1107). Judged as written, not decoded: `%23x.md`, `\#x.md` and `&#35;x.md`
are files whose name begins with a literal `#`, not anchors (#1353). The wikilink form was the exception
until #1107: its fragment is split off before `.md` is appended, so the empty path
portion became the literal target `".md"`, which no document can match, and every
note using Obsidian's same-note heading reference contributed to
`broken_link_count`. Recording it as a link to the source note itself would have
avoided the false positive too, but at the cost of a self-edge that suppresses
orphan detection and inflates backlink counts, so skipping is what keeps all three
spellings consistent.

**The link graph is notes-only: an attachment reference is not a link (#1333).**
A target whose extension is on the attachment allowlist
(`MARKDOWN_VAULT_MCP_ATTACHMENT_EXTENSIONS`) names a file the index never
holds — attachments are served from disk, never indexed — so recording the
reference produced a link that was broken by construction. The wikilink site
was the visible case: `![[diagram.png]]` gained the unconditional `.md` append
and stored `diagram.png.md`, a target that cannot exist, so every image and
PDF embed sat permanently in `get_broken_links` and inflated
`broken_link_count` (about 12 of one vault's 90 reported broken links). The
markdown and reference sites stored `[img](diagram.png)` as a link to
`diagram.png`, which no `documents` row could match either. All three sites
now skip such a reference, embed or not, the way `![alt](src)` was always
skipped — so a note whose only references are attachments has no link rows
and is an orphan to `get_orphan_notes` / `orphan_count`; `utils.names_attachment()` is the one classification they share,
asked of the target after the fragment is split off (`![[Doc.pdf#page=3]]`)
and, for markdown destinations, after percent-decoding. It decides a *name's*
kind, not a path's routing: a `.md` target is a note in every configuration,
a target without a suffix is a note, and under the `*` wildcard the suffix
must additionally look like an extension (one to eight alphanumerics with
at least one letter), or the note titles `Version 2.0 plan` and
`Python 3.12` would read as `0 plan` and `12` attachments. The known cost
is a title such as `Release 2.0a`, whose `0a` does look like one. Obsidian
itself resolves `[[Figure 1.png]]` to the file and shows it in its graph
([`reference/obsidian-markdown.md`](reference/obsidian-markdown.md),
"Extension, non-markdown targets, embeds"); making attachments graph nodes
here — resolution, `exists`, backlinks, rename-rewrite — is the v5 feature
#1359. Until then `rename` of an attachment with `update_links=True`
reports `updated_links: 0` with a `hint` saying the flag does not apply
(#1338).

Two consequences follow. The allowlist is now an input to what a note's
stored rows are, so it is recorded as build provenance alongside
`title_field` and the curated field lists and a change to it rejects the
warm-restart short-circuit (the default set and an explicitly empty list are
different configurations — with nothing allowlisted, `[[pic.png]]` is a note
reference storing `pic.png.md` — so every non-default allowlist renders as a
sorted JSON list, `[]` included; a delimiter-joined form with a bare sentinel
for the empty list would have let `["a,b"]` collide with `["a", "b"]` and the
sentinel itself be configured). And
`INDEX_SEMANTICS_VERSION` was bumped (5 → 6) so a deployed vault drops its
`pic.png.md` rows once on upgrade.

**Markdown footnotes are not links.** `[^label]` and `[^label]: body` differ
from reference-style link syntax by one character, and both reference regexes
matched them (issue #1104): a footnote definition was collected as a link
reference definition with its prose body as the target, and two adjacent
footnote references (`[^a][^b]`) read as one `[text][ref]` pair, taking the
label of one footnote as link text and the target of another as its target.
Because the resulting target was a whole markdown link rather than a URL, the
external-URL skip did not recognise it and the path resolver joined it against
the source note's directory, collapsing `https://` to `https:/` in the stored
`target_path`. Both halves of reference extraction now skip labels beginning
with `^`.

**Path resolution for markdown links**: relative paths are resolved against the
source document's directory. `../sibling.md` from `Journal/2024/today.md` resolves
to `Journal/sibling.md`. A leading slash makes the target vault-root-relative
(#969): `/guides/note.md` resolves to `guides/note.md` regardless of the source
document's location — this is OKF's recommended link style. A target whose
`..` segments climb above the vault root is external and broken (#2416; the
account holder's ruling, 2026-11-21). External is OKF 0.3 §6's word: "A value
that resolves to a location outside the bundle root is external. Consumers MUST
NOT read it from the local file system." Its link row keeps the surplus `..`
in front of what remains, so `../../x.md` from `a/n.md` is stored as
`target_path` `../x.md`, with `raw_target` as written. No note can have that
path, so the row never resolves, is never read from disk, and is no backlink,
graph edge or rename candidate; the vault-wide fallback never re-points it.
`get_outlinks` and the orphan queries leave such rows out
(`_ABOVE_ROOT_SQL` in `fts_index.py`, mirrored by
`scanner.is_out_of_root_target`), so a note whose only link climbs out is an
orphan. The broken-link queries keep them: `get_broken_links`,
`broken_link_count` in `stats`, and the write-time unresolved-link report all
list the link, so a mistyped destination stays visible. `../x.md` from
`a/n.md`, which reaches the root without passing it, resolves to `x.md`. The
rule covers markdown, reference and `./`/`../` wikilink targets alike. Before
#2416 the
surplus `..` was dropped, which landed the link on an unrelated note at the
root; no recorded reason backed that clamp (it arrived with link extraction
in #185).

**Fragment handling**: `path.md#heading` splits into `target_path=path.md` and
`fragment=heading`. The fragment is preserved on `LinkInfo` but the target path
is stored without it.

**Link rewrites preserve the spelling they found where safe.** `rename` and `move_folder`
repoint links through `compute_new_raw_target`, which recognises three shapes
for markdown and reference links: leading-slash root-relative (`/folder/x.md`),
root-relative matching `old_path` (`folder/x.md`), and relative to the source
file's directory (`../x.md`). A bare vault path in a nested source is always
rewritten source-relative, so a later local file cannot shadow it. A
leading-slash link stays rooted. The first shape was
missing until issue #1105: `old_path` carries no leading slash, so a
leading-slash link never compared equal to it and fell into the
relative-to-source branch, silently converting OKF's recommended spelling (and
what `okf_convert_links` / `okf_generate_index` emit) into a bare relative
filename on any rename or folder move. Nothing broke — the output was a correct
relative path — which is what made it a fidelity defect rather than a
correctness one, and what let it go unnoticed.

**Markdown and reference resolution**: The decoded destination first resolves
relative to the source. If that indexed path is absent, the resolver searches
for an exact vault path and then suffix matches, using the wikilink tie-break
below. Explicit decoded `/`, `./`, and `../` prefixes keep their stated
location. A destination whose percent decoding is refused does not use the
vault search; its source-relative literal path remains available. Obsidian's
precedence when both paths exist is [unverified]; local-first is proposed
for generic Markdown compatibility. Unlike
wikilinks, these links do not infer `.md` or match aliases.
Every pass recomputes the source-relative path from the original destination,
so adding or removing a target updates the graph consistently.
On rename with link updates or folder move, fallback links in moved sources and
vault-path links to moved targets become source-relative so a source-local
note cannot shadow the intended target. The rewrite does not promise the
shortest spelling. A rename without link updates leaves bytes as written.
After a rename with link updates, read the moved note before a guarded write:
its own rewritten links may have changed its etag.

**Wikilink resolution (Obsidian semantics)**: Wikilinks follow Obsidian's
vault-wide resolution rules rather than relative path resolution:

- **Bare wikilinks** (`[[Note]]`, `[[folder/Note]]`): the scanner stores the
  path as-is after appending `.md` (such as `Note.md`, `folder/Note.md`) —
  for a note target; a target naming an attachment stores no row at all
  (see "The link graph is notes-only" above). After
  all documents are indexed, `FTSIndex.resolve_vault_wikilinks()` performs a
  bulk SQL UPDATE that resolves each unmatched wikilink target vault-wide:
  it searches for any document whose path equals the target or ends with
  `/target`. When several match, the tie-break is the one observed on
  Obsidian 1.13.7 (#1350; the fixtures are on
  [`reference/obsidian-markdown.md`](reference/obsidian-markdown.md), "The
  tie-break"): **an exact vault path wins** (`[[Note]]` is `Note.md` at the
  root, `[[b/Note]]` is `b/Note.md`, even over a match beside the source);
  otherwise **a match in the source note's own folder** (an ancestor folder
  counts for nothing); otherwise **the shortest path string** — not fewest
  components, which the earlier text of this section claimed, and not
  file-tree order. What Obsidian does when two candidates tie on length is
  not observed; the resolver takes the lexicographically first of the
  shortest, so the answer does not depend on index history.

- **Explicit relative wikilinks** (`[[./note]]`, `[[../note]]`): the `./` or
  `../` prefix opts out of vault-wide resolution. These are resolved against
  the source document's directory at scan time, identical to markdown links.

- `[[Note Title]]` appends `.md` → `Note Title.md` before resolution.

- **Alias resolution**: When no path match is found,
  `resolve_vault_wikilinks()` also checks the `document_aliases` table.
  Documents can declare alternative names via a YAML `aliases` (list) or
  `alias` (string) frontmatter field. `[[AI]]` resolves to a
  document with `aliases: [AI, A.I.]` in its frontmatter. Alias matching
  is case-insensitive. When multiple documents share the same alias, the
  path rule's tie-break applies by analogy (own folder, then shortest
  path); Obsidian's own alias tie-break was not observed. Path matches
  always take priority over alias matches.

`resolve_vault_wikilinks()` is called automatically at the end of
`IndexFacet.build_index()`, `IndexFacet.reindex()`, and every
`DocumentManager` write that mutates the `links` table: `write()` and
`edit()` of a `.md` document, `delete()` of a `.md` document, and
`rename()` of a `.md` document. Attachment writes do not invoke the
resolver because attachments do not produce `links` rows. Without the
per-write call, wikilinks introduced or invalidated by a tool-driven edit
would persist as bare basenames (such as `Target.md`), leaving them as
false-positive broken outlinks and invisible to backlink queries against
the full document path (such as `notes/Target.md`).

### Write-Time Unresolved-Link Report (#1725)

A writer that guesses a link target wrongly finds out only when someone runs
`get_broken_links`. By then it no longer has the context to fix the link. With
`MARKDOWN_VAULT_MCP_REPORT_UNRESOLVED_LINKS=true`, the `write`, `edit` and
`append` tools add `unresolved_links` to their response. It lists the target,
as written, of each link the call added that does not resolve. The setting is
off by default, and then no response changes.

**One definition of "unresolved".** The report does not resolve links itself.
`UnresolvedLinkReporter` (`managers/link_report.py`) waits for the index to
take in the write (`IndexWriteCoordinator.prepare_index_read`). It then reads
the note's rows back with `get_outlinks` and keeps the rows whose target is
not in `documents_live`. That is the predicate `get_broken_links` uses, on the
same rows, after the same resolution: path stem, then `aliases`. The warning
and the lint therefore cannot disagree. Resolution is unchanged: a frontmatter
`name` field resolves nothing, as in Obsidian.

**Only links the call added.** The note's links are parsed with
`extract_links` before and after the mutation, under one hold of the write
lock. A link counts as new when its `(link_type, raw_target)` was not in the
note before the call. A link the note already held is never reported again,
so an edit to an old note does not repeat its old broken links. The "after"
set also limits the report to this call's text, so a later writer's link is
never reported as this call's. A note that could not be read before the call
counts as holding no links, so its unresolved links are reported, not hidden.

**When the check cannot run.** The write has already landed when the report
runs, so a failed check never fails the call: a retry would repeat a write
that succeeded. If the index has not finished its first build, or the refresh
fails or times out, `unresolved_links` is `null` and a WARNING records the
reason. The tools keep the null key, because there it means "not checked",
which an absent key would hide.

**Scope.** The report is a per-call keyword on `WriterFacet.write`, `edit`
and `append` (`report_unresolved_links`). Only the three tools pass the
setting through. `fetch` and the upload route write through the same facet
and never wait on the refresh for a report nobody reads. An attachment write
carries no report, because attachments have no `links` rows. A note the
index does not hold (excluded, or skipped for its frontmatter) has no rows,
so it reports `[]`, as `get_broken_links` reports nothing for it.

### Text Replacement Across Notes (#2031)

`TextReplacer` (`managers/text_replace.py`) computes one literal or regular
expression replacement across the notes a request covers: the notes named in
`paths` and every note under each folder in `folders`. It is reached through
`WriterFacet.preview_replace`, which writes nothing, and
`WriterFacet.apply_replace`, which writes the previewed plan.

**Body only.** A match never covers a note's frontmatter block (the account
holder's choice, [#2031](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2031#issuecomment-7239788112)).
The block ends where `strip_frontmatter_block` says it does, which is also
where the indexer and every read-modify-write in the package say it does. An
unterminated block is body text, as everywhere else. A note is read as `edit`
reads it: UTF-8, a leading BOM dropped, line endings read as `\n`.

**Selection.** A note named in `paths` is validated as `edit` validates its
`path`, so an excluded path is reachable by name and a dot path is refused,
as no client reaches one (#2602). A folder walk uses the indexer's walk
(`iter_markdown_files`) and leaves out every path the index's exclusion
matches, as search leaves them out: the exclude patterns and what the server
does not serve (#2602). A note reached through a link is also judged at its
real location. The walk is a selection, not an OKF enumeration:
bundle membership never rests on the exclude settings (OKF north star, "Local
exclusion is not OKF"). A note reached twice, through a symlink or through
both a folder and a path, is covered once; a symlink out of the vault is not
covered. A covered note is listed as refused, with its reason, when it
matches but lies inside a nested repository (version-control north star: "a
write into a nested history is refused rather than lost"), or when it is not
UTF-8 text.

**Plan token.** A preview reads each covered note once and takes, from that
one read, the etag of the raw bytes and the text to match. It returns the
plan as an opaque token: `rp2_` and the unpadded URL-safe base64 of a
16-byte seal followed by one 16-byte entry per changed note, in path order.
An entry is an 8-byte SHA-256 tag of the note's path, then an 8-byte tag of
its path and etag. The seal is the first 16 bytes of the SHA-256 of the
pattern, the replacement, the mode, the sorted `paths`, the sorted `folders`
and the entries, so it binds the arguments and catches a token cut or
altered in transit. Two previews return the same token exactly when the same
arguments would change the same notes from the same versions. At the
200-note bound the token is 4,292 characters; ten notes take 239. Nothing
is cached: the token carries what the apply checks, and everything else is
recomputed from the vault. The design is #2187's digest, given per-note
entries by #2592.

**Apply.** An apply first checks the token's seal against the arguments it
is given. A token that is malformed, from another format, altered, or
previewed with another pattern, replacement, mode or selection raises
`StalePlanError` and writes nothing; the caller previews again. Otherwise it
recomputes the plan from the notes as they are, with the write lock not
held, and writes each planned note whose path-and-etag tag is in the token,
conditional on the etag it was just read at. That is the account holder's
"Per-note skip, follow-up PR" ([#2031](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2031#issuecomment-7243916494)),
which keeps the stateless plan of the re-plan ([#2031](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2031#issuecomment-7241060214))
and makes good the "Per-note outcomes" choice
([#2031](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2031#issuecomment-7239788112)).
Each write goes through `DocumentManager.rewrite`, `edit`'s write path: the
submodule refusal, the `if_match` check, OKF enrichment with the stored
text, the index update and the `edit` write callback, so stamping and the
trivial-edit rule behave as they do for `edit`. Each covered note is
reported:

- `applied` when written;
- `skipped`, "changed since the preview; preview again to include it", for a previewed note whose etag
  changed, whether it still matches or not, a named note deleted since, or
  a note whose write meets an etag conflict or a vanished file after the
  recompute;
- `skipped`, "not in the preview; preview again to include it", for a note that matches now but the
  token does not hold: a new note, one edited into matching, or one the
  preview refused. It is never written, because nobody saw its diff;
- `refused`, for a note matching now inside a nested repository, not
  UTF-8 text, or an `index.md` listing the server generates (#1419). A
  refused note is never written.

A previewed note the selection no longer reaches (deleted from, or moved
out of, a walked folder) cannot be named from its path tag, so the result
counts it in `missing` instead. Any other failure stops the apply as a
fault, after the notes already written, and a preview then shows what
remains.

**Upkeep.** After each write, outside the write lock, the facet runs the
upkeep `edit` runs after its write: `ConventionMaintainer.maintain(path,
"edit")`, so each written note gets its own `log.md` bullet and listing
refresh. One editorial event spanning the notes is #2381's, not this
feature's. A reserved file is an ordinary note here, as it is for `edit`,
except a listing the server generates, which is refused as every client
write to it is (#1419).

**Commits.** The library adds no commit boundary of its own: under the MCP
server the tool call is the boundary (#1264), and a direct library caller
commits per write, as it does for `edit`.

**Regular expressions.** `re` has no timeout and can backtrack
catastrophically, so a regex runs in `managers/_replace_worker.py` as a
`python -I` child process, killed after 3 seconds for the whole selection
(#2187's design; the standard-library behaviour it rests on is in
[reference/regex-replacement-worker.md](reference/regex-replacement-worker.md)).
The child returns match spans; the parent assembles the new text. Literal
mode matches in-process with `str.find`, with no normalised fallback.

**Bounds.** Fixed, and refused rather than truncated: 1,000 covered notes,
256 KiB per note, 8 MiB read in total, 200 changed notes, 10,000
replacements, 4 MiB of replacement text, a 4,096-character pattern and a
16,384-character replacement. A preview gives every changed note its count.
The first 10 changed notes in path order also get a context-free unified
diff. It is built from the match spans, so its cost is linear in the note,
and it is cut at a whole line within 3,000 characters with `diff_truncated`
set.

**Tool.** `replace_text` (`_tools/writer.py`) is the MCP surface. `dry_run`
defaults to true, as in #2187, so a call that names no mode only previews.
A call with `dry_run` false needs the `plan` a dry run returned; without one
it is refused, and nothing on the server remembers a plan for it. The write
result does not echo the token back, since the model has no further use for
it. Every refusal names the next call: `StalePlanError` asks for a new dry
run with the same arguments, and the library's other request refusals gain
"Then call replace_text again with dry_run=true." A missing note or folder keeps the
library's message, which already names the tool that finds the path. The
tool is tagged `write`, so a read-only server hides it, dry run included.

### Graph Traversal

The `links` table is a directed graph where notes are nodes and links are edges.
`FTSIndex` provides a BFS-based traversal treating the graph as **undirected**;
a link from A→B or B→A both count as a connection.

**`get_connection_path(source_path, target_path, max_depth=10)`**

Returns the shortest path between two notes as an ordered `list[str]`, or
`None` if unreachable within `max_depth` hops. `max_depth` is clamped to
`[1, 10]`.

Algorithm:
1. Validate both endpoints exist in the `documents` table (raises `ValueError`
   if missing).
2. Trivial case: `source == target` → returns `[source]`.
3. Load all edges into an undirected adjacency dict:
   `{path: set(neighbours)}` (both forward and reverse directions).
4. BFS from `source`, tracking the full path at each node. Early exit when
   `target` is found. Nodes beyond `max_depth` edges are not expanded.

The adjacency dict is built per-query from the `links` table; it is not cached
between calls. For typical vault sizes (hundreds to low thousands of notes),
this is fast enough that caching adds complexity without measurable benefit.

`GraphFacet.get_connection_path()` wraps the FTS call and applies path
traversal protection via `_validate_path()` before delegating.

The MCP tool `get_connection_path` returns
`{"found": bool, "path": list[str], "hops": int}`.

## Module Design

The sections below specify a handful of modules in depth. For the complete
index — every file of both packages with a one-line
responsibility — see [`module-map.md`](module-map.md).

### Two packages (#2019)

| Distribution | Import package | Holds |
|---|---|---|
| `markdown-vault-core` | `markdown_vault_core`, in `packages/markdown-vault-core/` | The vault: storage, index, search, links, git, OKF, summaries |
| `markdown-vault-mcp` | `markdown_vault_mcp`, in `src/` | The MCP server, the command line, and configuration from the environment |

The server requires the library at exactly its own version, and the library
never imports the server or its framework, not even inside a function
(`tests/test_library_imports.py`). Each of the server's extras `embeddings-api`,
`embeddings`, `summarize`, `postgres` and `all` passes on to the library's
extra of the same name.

A name that ends up in a user's files, database or logs did not follow the
move, because stored data would stop matching it: the state folder
`.markdown_vault_mcp`, the OKF actor and the default commit identity
`markdown-vault-mcp`, the conflict headers `x-markdown-vault-mcp-conflict-*`,
and PostgreSQL's `application_name`.

### The library's supported names (#1436)

`markdown_vault_core.__all__` is the supported surface the
[library north star](library-north-star.md) asks for. It started from the names
the API reference documented (account holder, 30 December 2026), and holds
every type and exception a supported operation takes, returns or raises. The
root imports a name's module when the name is first used (PEP 562), because
importing the package has to stay light (next section). For type checkers it
has the same imports under `TYPE_CHECKING`.

What stays off the list:

- the backend protocols, and types that only those protocols exchange, such as
  `ParsedNote` (#2011). `EmbeddingProvider` and `Summarizer` are on the list as
  names only: that each is a class is recorded, and no member is promised. They
  are there because `get_embedding_provider` and `get_summarizer` return them
  and a typed caller has to name what it holds
  (the account holder, 1 January 2027, on #2020). `ONLY_MEMBERS` in
  `tests/fixtures/library_surface.py` records it;
- the members that hand out or take an internal object, such as
  `GitWriteSettings.engines`.
  `UNSUPPORTED_MEMBERS` in `tests/fixtures/library_surface.py` names each with
  the issue that decides on it.

`tests/test_import_surface.py` compares the surface, down to parameters,
fields, defaults and allowed values, with `tests/public_import_surface.txt`. It
also checks that a supported signature names no unsupported type without a
recorded reason, and that every name is documented. The server's package has no
such list: it is an application, not a library.

### `__init__.py`: Minimal Package Root (#665, #903)

The server's package root holds a module docstring and ``__version__``, with
no imports and no re-exports. The library's root re-exports the supported
names, and importing it loads none of them until one is used. (#903 had removed
such a map, when no name at the root was supported; #1436 brought it back for
the library.)

Rationale: an eager root pulled the full dependency tree (``config`` ->
``fastmcp_pvl_core`` -> ``beartype``; ``frontmatter`` -> PyYAML) into *any*
import of the package. coverage.py resolves dotted ``--cov=`` source packages
with ``importlib.util.find_spec`` inside a sys.modules-restoring context, so
those dependencies were imported and then purged while their process-global
side effects (beartype's claw entry in ``sys.path_hooks``, PyYAML's cached
single-phase-init C extension) survived, breaking every subsequent import in
the process. So neither root may
import (directly or transitively) ``fastmcp_pvl_core``, ``beartype``,
``frontmatter``, or ``yaml``. Regression tests live in
``tests/test_package_imports.py``.

### `vault.py`: Thin Façade

The main interface. Orchestrates specialized manager modules via dependency
injection. Vault creates managers in ``__init__`` and delegates all
operations to them. No manager holds a back-reference to Vault.

#### Internal Manager Architecture

| Manager | Responsibility | Dependencies |
|-|-|-|
| ``LinkManager`` | Backlinks, outlinks, broken links, orphans, hubs, connection paths | ``FTSIndex``, ``source_dir`` |
| ``SearchManager`` | Keyword/semantic/hybrid search, list, folders, tags, recent, similar, context, stats, get_metadata | ``FTSIndex``, ``source_dir``, embedding config, ``LinkManager`` |
| ``IndexManager`` | build_index, reindex, process_dirty_paths; thin delegations for build_embeddings, embeddings_status, flush_dirty_embeddings | ``FTSIndex``, ``ChangeTracker``, ``source_dir``, chunk strategy, composed ``EmbeddingsManager`` (no lock; driven by the single-owner :class:`~markdown_vault_core.indexing.IndexWriter`, #559) |
| ``EmbeddingsManager`` | Vector lifecycle: cold build, boot convergence, inline reindex embedding, deferred flush, embeddings_status (#1157) | ``FTSIndex``, ``source_dir``, embedding config, the vault's vector slot and an `EmbeddingReconciler`, injected ``_is_path_excluded`` / ``_discover_indexable_candidates`` callables (#736 precedent); constructed by ``IndexManager``, not wired from ``Vault`` |
| ``DocumentManager`` | read, write, edit, append, delete, rename, attachments, TOC | ``FTSIndex``, ``source_dir``, ``_file_write_lock`` (file-mutation atomicity only; see #559), ``mark_paths_dirty`` hook, callbacks |
| ``GitQueryManager`` | Git history / diff / revision reads (read-only, #610, #1137) | ``GitWriteStrategy`` (or ``None`` when not a git repo), ``source_dir``, ``max_note_read_bytes`` |

Each manager receives its dependencies as constructor arguments. This enables
isolated unit testing and clear dependency boundaries. Pure utility functions
live in ``utils/text.py`` (normalization, position mapping, fuzzy matching),
``utils/text_edit.py`` (what an edit replaces and when it is refused) and
``utils/links.py`` (link target computation and replacement).

#### The file layer

`_vault_files.py` names the file operations the vault's units make: read,
content hash, stat, atomic write, make folders, remove, move and list
(#2859). `DiskFiles` implements them on the real filesystem, delegating the
atomic write to the write kernel below. It hashes in chunks, so checking an
etag never loads a large attachment, and it copies a file whose move crosses
into another filesystem, such as a folder mounted into the vault.

A unit takes a `VaultFiles` through a seam that defaults to `DISK_FILES`, so a
small test hands it the in-memory double in `tests/fixtures/vault_files.py`
instead; both pass one contract suite. The scanner's note read (`parse_note`,
and `parse_note_categorized` through it) is the first such seam; the
attachment store (`ArtifactStore`) makes every read and write through the
layer (#2865). A refused check is an error and never "absent" (#1625), which
keeps the storage north star's rule that an unreadable store is unavailable,
never empty. The layer is the file store's own encoding, below
the store model: a database store would not implement it (storage north star,
"Content stores"). The directory walk and path admission stay on `pathlib`,
because their symlink and real-location rules are filesystem behaviour.

#### Atomic file permissions

`managers/_write_kernel.py` owns atomic note and attachment writes (#2054).
A new file gets the mode a plain create receives in its directory: with a
POSIX default ACL, the ACL's owner, group-class and other entries restricted
to `0666`; otherwise `0666` less the process umask. The mode is derived from
the directory's `system.posix_acl_default` xattr rather than learned by
creating a file, so the vault never sees a probe. Content is staged in an
owner-only temp file, which inherits the ACL's entries, and is chmod'd to
that mode before `Path.replace` publishes it. Existing files keep the
`copymode` policy. ACL read errors propagate before publication and staging
is cleaned. Other ACL models (NFSv4, SMB) are not derived and fall back to
the umask. See [file creation permissions](reference/file-creation-permissions.md)
for the external rules and focused regressions.

#### Facets (`facets/`, #604)

The ``facets/`` package groups the formerly flat ``Vault`` surface into
four cohesive views, each a thin delegator over the managers/coordinator the
root already owns:

| Facet | Surface | Collaborators |
|-|-|-|
| ``ReaderFacet`` | search, read, read_revision, get_metadata, list, folders, tags, toc, recent, similar, context, stats, history, diff, read_attachment, read_attachment_bytes | ``SearchManager``, ``DocumentManager``, ``GitQueryManager``, ``require_built`` |
| ``WriterFacet`` | write, edit, append, delete, rename, write_attachment | ``DocumentManager``, ``previous_revision`` resolver (#1137), ``UnresolvedLinkReporter`` (#1725) |
| ``GraphFacet`` | backlinks, outlinks, broken_links, orphans, most_linked, connection_path, neighborhood/hub graph views (#880) | ``LinkManager``, ``SearchManager``, ``require_built`` |
| ``IndexFacet`` | build/reindex/embeddings (sync + async), readiness, writer status, embeddings_status | ``IndexWriteCoordinator`` (public subset only), ``IndexManager`` (embeddings_status) |

``Vault`` constructs the facets once in ``__init__`` and exposes them via
the ``reader`` / ``writer`` / ``graph`` / ``index`` properties. The bucket-3
readiness gate (``require_built``) lives inside the facets: ``ReaderFacet``
(``get_toc`` / ``get_similar`` / ``get_context``) and ``GraphFacet``
(``get_backlinks`` / ``get_outlinks`` / ``get_connection_path``) call it before
delegating, so the gate is expressed in exactly one place. ``IndexFacet`` is a
deliberate wrapper: it surfaces the coordinator's public operations (plus
``IndexManager.embeddings_status``) and hides the root-owned coordinator
internals (``close``, ``writer``, ``require_built``, ``mark_paths_dirty``,
``rebuild_embeddings``).

The migration followed **addition before removal**: the flat ``Vault``
methods first delegated to the facets (PR3a, #604); production callers (PR3b,
#605) and the test suite (PR3c, #606) then migrated to the facet accessors; the
flat delegators were removed (PR4a, #627), leaving the composition root thin;
it was then renamed ``Collection`` → ``Vault`` (PR4b, #629), completing the epic.

Clients reach the read / write / graph / index operations through the facet
accessors (such as ``vault.reader.search(...)``), never through managers
directly. ``Vault`` itself now exposes only construction, the four facet
accessors, and lifecycle; the per-facet method surface is the Facets table
above.

#### Settings-only construction (#1225)

Construction passes keyword-only ``source_dir`` plus an optional frozen
``VaultSettings`` (``vault_settings.py``), carrying all 32
configuration knobs and one switch only a library caller sets,
``owns_index_files`` (the CLI ``search`` turns it off, #1734, #1758). The five collaborators — ``embedding_provider``,
``summarizer``, ``git_strategy``, ``on_write``, and ``chunk_strategy`` — remain
explicit keywords. Omitting ``settings`` or passing ``None`` constructs
``VaultSettings()``. The library defaults remain read-only with no chunk
overlap, independently of the server defaults.

The per-knob keywords deprecated in #1158 are removed, together with
``_settings_from_legacy`` and ``_reject_legacy_conflicts``. Passing any removed
keyword raises ``TypeError``, even with a default value or alongside settings.
``tests/test_vault_settings.py`` pins the exact keyword-only constructor and
rejects every removed keyword. Existing behavior tests use settings directly.

``VaultSettings`` also owns the construction-time pure derivations that the
constructor used to inline: ``effective_indexed_fields(okf_active=...)`` (OKF
scalar-key extension), ``effective_exclude_patterns()`` (conventions-file
fnmatch forms + metacharacter validation), and
``effective_state_path(source_dir)``.

On the served path, ``config_sections/_assembly.py`` resolves the two halves:
``to_vault_instances(config)`` builds the collaborators (embedding-provider /
summarizer resolution with the explicit-vs-auto error posture, the three-mode
git-strategy construction, and the *resolved* pull interval), and
``to_vault_settings(config, instances=...)``, through
``settings_from_config``, maps the config onto ``VaultSettings`` (threading
the provider's token context into the ``max_chunk_chars`` derivation). ``domain.Service.start`` and the CLI's
``_build_vault`` construct from those two. The historical
``to_vault_kwargs(config)`` bridge and its ``config.py`` re-export are removed.
Library consumers use the same two functions, passing the resolved instances
to ``to_vault_settings`` to avoid repeating provider initialization. Settings
overrides use ``dataclasses.replace``; collaborators stay explicit.

The dependency points one way (#3198): the server's configuration imports
``vault_settings.py``, and no field, method or annotation there names
``ProjectConfig``. The mapping between the two is the server's, in
``_assembly.py``. The backend factories follow the same rule:
``get_embedding_provider`` takes ``EmbeddingProviderSettings`` and
``get_summarizer`` takes ``SummarizerSettings``, each with every provider's
settings and the server's defaults, so a caller names only what differs.
``tests/test_library_imports.py`` follows the imports of the library's modules
and fails when one of them names the server's configuration, in an annotation
too.

``VaultSettings`` holds only what the library acts on (#3198). A setting that
only a tool or a command reads stays in the server's configuration, and the
tool reads it there: the attachment size limit of ``read``, ``write`` and
``fetch``, whether the write tools report unresolved links, and how
``okf_verify`` attests a review.

```python
class Vault:
    def __init__(
        self,
        *,
        source_dir: Path,
        settings: VaultSettings | None = None,  # None = VaultSettings()
        # Collaborator instances:
        embedding_provider: EmbeddingProvider | None = None,
        summarizer: Summarizer | None = None,
        git_strategy: VersionedStore | None = None,  # None = keeps no history
        on_write: WriteCallback | None = None,
        chunk_strategy: str | ChunkStrategy = "heading",
    ): ...

    # --- Facet accessors (the public operation surface) ---
    # search / read / write / edit / delete / rename / list / graph / index /
    # stats operations live on these facets; see the Facets table above for the
    # per-facet method surface (e.g. vault.reader.search(...),
    # vault.writer.write(...), vault.index.build_index(...)).
    @property
    def reader(self) -> ReaderFacet: ...
    @property
    def writer(self) -> WriterFacet: ...
    @property
    def graph(self) -> GraphFacet: ...
    @property
    def index(self) -> IndexFacet: ...

    # --- Lifecycle ---
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def close(self) -> None: ...
    def pause_writes(self) -> Iterator[None]: ...        # context manager
    def force_pull(self) -> PullResult | None: ...
    def sync_from_remote_before_index(self) -> None: ...
```

**Constructor defaults** (identical on `VaultSettings` and the legacy
kwargs):
- `index_path=None`: index is created in-memory (`:memory:` SQLite). If
  provided, persisted to disk; the keyword store creates a missing folder at
  its owning open rather than relying on the writer lock's file, which is
  skipped when no supported lock can be taken (#1730).
- `embeddings_path=None`: the store's files default to `{index name}-embeddings`,
  the name's dots made dashes (`index-db-embeddings.sqlite3` beside `index.db`,
  or `index-db-embeddings.v2.json` with `embedding_store="numpy"`)
  so `Path.with_suffix` cannot cut it at a dot (#819),
  or the vectors are held in memory without one. Semantic search follows the
  embedding provider alone (#1708). On the server, an explicit
  `EMBEDDING_PROVIDER` is resolved without a path, while auto-detection
  still waits for configured storage (`EMBEDDINGS_PATH`, or
  `EMBEDDING_STORE=postgres`, #1504), so an install that merely has a backend
  importable or an API key set never starts embedding, and paying, at every
  start. Such a provider was never loaded before #1708, so if it fails to
  load the server logs `embedding_provider_load_failed` at WARNING and runs
  keyword-only rather than stop a deployment that started before; with
  storage configured (`EMBEDDINGS_PATH`, or a PostgreSQL store), a failed
  explicit provider still raises `ConfigurationError`.
- `state_path=None`: defaults to `{index file name}.state.json` beside `index_path`,
  or to memory without one (#1693).

**Index build**: callers build the FTS index explicitly via
`IndexFacet.build_index`; the server builds at startup, and a cold on-disk
start builds in the background (#513). No lazy build on first query.

**Write operations** raise
`ReadOnlyError` when `read_only=True`.

**`write()` behavior**: creates or overwrites the document at `path`. Creates
intermediate directories as needed (`mkdir -p` semantics). If `frontmatter` is
provided, it is serialized as YAML front matter at the top of the file. Updates
the FTS index and triggers `on_write`.

**`write_protect_existing=True`**: `write()` and `write_attachment()` raise
`DocumentExistsError` when the target file exists and no `if_match` etag was
supplied. An `if_match` write proves the caller read the file first, so it
stays allowed and keeps its regular concurrency semantics; `edit()`,
`append()`, `delete()`, and `rename()` are untouched. The guard runs before the
`if_match` check, so a stale etag on an existing file still reports
`ConcurrentModificationError` rather than the protection error. The server
default is `True` (#1136); an operator must explicitly set
`MARKDOWN_VAULT_MCP_WRITE_PROTECT_EXISTING=false` to retain blind overwrites
when upgrading from 4.x. Both direct `ProjectConfig` construction and
`ProjectConfig.from_env()` use this default, including when the environment
variable is empty. Direct `Vault` / `VaultSettings` construction retains its
library default of `False`; assembly from `ProjectConfig` supplies the
operator setting explicitly.

The server's own read-modify-write maintenance of generated OKF files
(`_okf_convention`'s `log.md` bullet, `OkfMigrationManager`'s `index.md`
regeneration and link conversion) passes `write(..., allow_overwrite=True)`.
The flag governs what a client can do to content it has not read; it is not a
lock on the files themselves, and `allow_overwrite` is not reachable from the
`write` tool.

**`edit()` behavior**: supports three modes: (1) exact match: reads file,
verifies `old_text` exists exactly once, replaces with `new_text`; (2) line-range:
replaces lines `line_start..line_end` (1-based, inclusive) with `new_text`,
and an empty `new_text` removes the lines rather than leaving a blank one (#1607);
(3) scoped match: searches for `old_text` within the specified line range only.

When exact match fails (count == 0), a normalized comparison is attempted:
Unicode NFC, en-dash/em-dash → hyphen, smart quotes → straight quotes,
whitespace collapse within lines, trailing whitespace stripping. If exactly
one normalized match is found, the original byte range is replaced and
`match_type="normalized"` is returned. Raises `DocumentNotFoundError`
if the file does not exist. Raises `EditConflictError` if `old_text` is
not found (after both exact and normalized matching) or appears more than
once. When both exact and normalized match fail, `EditConflictError`
carries optional diagnostic fields: `closest_match_line`, `first_diff_char`,
`expected_snippet`, `found_snippet`. For a multi-line `old_text` these
locate the *first line that genuinely diverges* from the file: the
diagnostic anchors on the first line, then walks subsequent lines so a
later-line mismatch is reported rather than a perfectly matching first line.
The fields are omitted (left `None`) when no divergence can be localized:
no file line is similar enough to anchor on, or every line of `old_text`
matches the file region.

**`delete()` behavior**: removes the file from disk, deletes FTS and embedding
entries, triggers `on_write`. Raises `DocumentNotFoundError` if not found.

**`rename()` behavior** (Phase 2-3): moves the file on disk; replaces old
FTS/embedding entries with new ones under the new path; updates
embedding metadata in-place. Triggers `on_write` with the new path. Raises
`DocumentNotFoundError` if `old_path` does not exist. Raises
`DocumentExistsError` if anything is at `new_path`, a folder included (#3098);
nothing moves then.

When `update_links=True` and `old_path` is a `.md` document, every document
that links to `old_path` is also updated so its links point to `new_path`.
The replacement is **best-effort**: per-file failures are logged at `WARNING`
but do not prevent the rename from succeeding. The `RenameResult.updated_links`
count reflects source documents successfully rewritten. Link style is
preserved: vault-root-relative links are rewritten as vault-root-relative;
source-directory-relative links (such as `../notes/target.md`) are rewritten
with the correct new relative path from the source file's directory.
`update_links` does not apply to attachments (non-`.md` files): the link
graph is notes-only, so no reference to an attachment is tracked and there
is nothing to rewrite. Passing the flag for an attachment sets
`RenameResult.hint` saying so; `updated_links` stays `0`, and the MCP tool
carries the `hint` key only when it is set (#1338). `move_folder` has no
such flag and rewrites through its `.md`-only path map, so it needs no
equivalent. Rewriting embeds on attachment rename is the v5 feature #1359.

**`move_folder()` behavior**: a dedicated tool (not an overload of `rename`)
that moves an entire folder subtree to a new prefix in one call. It is the
folder-level analogue of `rename`.

*Collision gate (atomic pre-check)*: before any file is moved, the full
destination file list is computed. If ANY destination path already exists the
call raises immediately and nothing is moved. Merging into a pre-existing
target directory is allowed as long as no individual file would collide. The
gate is atomic (all-or-nothing) but there is **no rollback of link rewrites**
once the move phase begins. The move phase itself is not OS-failure-atomic: an
OS error during file moves (permission error, full disk, concurrent removal)
can leave the subtree partially moved with the index unchanged; a subsequent
`reindex` reconciles the index with the on-disk state.

*File move policy*: all files in the subtree are moved (`.md` notes,
allowlisted attachments, and any other files). Only `.md` files are
re-indexed; non-markdown files are moved on disk without index updates.

Every moved file also gets a `rename` write callback, whether or not its
extension is allowlisted (#1238). Those two rules are independent, and
conflating them was a bug: the allowlist governs which files the *tools*
expose, not what the repository tracks. Git staging is scoped to the paths a
callback names, so a file moved without one leaves an unstaged delete at the
old path and an untracked add at the new one, and is never committed —
silently, since the file does arrive where the caller asked. Skipping the
move instead is not an option: the source tree is removed afterwards, so an
unmoved file would be destroyed.

*Link rewrite*: after all files are moved, a single pass over the vault
rewrites every outbound link (markdown links and wikilinks) whose target falls
under the old prefix. This covers links between documents inside the moved
subtree (intra-subtree) and backlinks from outside documents that pointed into
the subtree. The rewrite applies a prefix-shift: `old_dir/…` to `new_dir/…`.
Rewriting is **best-effort**: a source document that cannot be rewritten is
logged at `WARNING` and its path is appended to `failed_links` in the result;
this does not abort the move. A single `mark_paths_dirty` batch
drives one `resolve_vault_wikilinks()` pass so the index is consistent after
the call.

*Empty-source-dir cleanup*: after the move the (now-empty) source directory is
removed from disk.

*Read-only vaults*: the call raises `ReadOnlyError` immediately.

*Result fields*: `old_dir` (str), `new_dir` (str), `files_moved` (int),
`updated_links` (int), `failed_links` (list[str]).

*Out of scope*: transactional rollback of link rewrites, dry-run/preview, and
cross-vault moves.

**`list_documents()` pattern parameter**: if provided, `pattern` is a Unix glob
matched against the relative path using `fnmatch.fnmatch()`. Example:
`pattern="Journal/*.md"` returns only documents in the Journal folder.

**`list_tags(field)` behavior**: queries only the `document_tags` table. A
`field` outside `indexed_frontmatter_fields` raises `InvalidRequestError`
naming the indexed fields (#1599): the index holds no values for it, so an
empty list would claim the vault has none.

**`on_write` callback**:

```python
WriteOperation = Literal["write", "edit", "delete", "rename"]
WriteCallback = Callable[[Path, str, WriteOperation], None]
```

- `path`: absolute path on disk.
  - For `write`, `edit`: the file's final path after the operation.
  - For `rename`: the **new** path (old path is gone).
  - For `delete`: the path before deletion (file no longer exists on disk).
- `content`: updated file content as a string.
  - For `delete`: empty string `""` (file no longer exists).
  - For `rename` of a note (`.md`): the full file content at the new path.
  - For `rename` of an attachment: empty string `""` (binary content).
  - For `write` and `edit` of a note (`.md`): the new file content.
  - For `write` of an attachment: empty string `""` (binary content cannot be passed as a string).
- `operation`: the operation that triggered the callback.

**Contract**: the callback fires **outside** the write lock. It must not raise;
unhandled exceptions are logged at `ERROR` but not propagated to the caller.

Default: `None` (no callback). Built-in option: `GitWriteStrategy`, which
auto-commits and pushes.

**Every pathspec the git layer passes is literal (#1303, #1304).** (Git's
pathspec rules: [`reference/git-staging-and-commits.md`](reference/git-staging-and-commits.md) § Pathspecs.) A note may
legitimately be named `star*note.md` or `b[1].md`, and git reads a pathspec as
a wildmatch pattern, so such a name selected whichever sibling it matched: the
note's history reported that sibling's commits, and its write swept that
sibling's uncommitted edit into the note's own commit, which is the
per-operation staging guarantee below failing through the note's name rather
than through a missing pathspec. Every command in `git/` that takes a pathspec
therefore builds it with `literal_pathspec` (`git/_run.py`), which prefixes
git's `:(literal)` magic. `check-ignore` is the one exception and not an
oversight: it takes pathnames, matches them literally already, and rejects
pathspec magic outright.

**Per-operation staging guarantee (#894).** (What `add` and `check-ignore`
accept: [`reference/git-staging-and-commits.md`](reference/git-staging-and-commits.md) § Staging.) One MCP write operation produces
one auto-commit containing *only* the paths that operation touched. A rename
is the case where this is not free: it has two sides — the vanished old path
and the new one — while the callback signature carries a single path, so the
git strategy used to stage the old side with a pathspec-less `git add -u`.
That stages every tracked modification in the repository, so a concurrent
edit the server never saw (Obsidian writing straight into the vault) was
swept into the rename's commit and pushed, and an old path git had never
tracked had its deletion recorded not at all.

The rename dispatch therefore carries the old path as well. Because
`WriteCallback` is a public type a downstream consumer implements, the extra
argument is an **opt-in rather than a signature change**: a callback sets the
`accepts_old_path` attribute (`types.ACCEPTS_OLD_PATH_ATTR`) to `True`, and
`WriteCallbackDispatcher` reads it once at construction and passes
`old_path=` only to callbacks that advertise it. A three-argument
third-party callback is unaffected, at type-check time and at run time.
`GitWriteStrategy` opts in, and the engine records exactly the two sides: the
old path's removal and the new path's entry, with nothing else in the
revision.

**Recording what was written, not what is on disk later (#2727, fixes #2128).**
(How the git commands behave:
[`reference/git-recording-plumbing.md`](reference/git-recording-plumbing.md).)
A tool returns before its commit exists, so a commit that reads the working
tree records whatever a later call left there. `git add` and
`git commit --only` both read it, and a `move_folder`, `rename` or `delete`
that followed a write changed what the write's commit held. `GitCliEngine`
therefore records the bytes each change carries (`PendingChange.content`,
#2726) and reads the working tree for none of them:

- `accept` stores the bytes with `git hash-object -w --path=<path> --stdin`,
  so the repository's clean filters for the path apply as `git add` would
  apply them, Git LFS included. Nothing is staged. A file keeps the mode
  `HEAD` records for it; a new one takes the executable bit of the file on
  disk unless `core.fileMode` is false.
- `record` builds the tree in a private index under the git directory, one
  per call and removed afterwards: `HEAD`, with only the revision's own
  entries changed (`update-index --index-info`, the batched form of
  `--cacheinfo` and `--force-remove`). It commits that index with
  `git commit`, not `commit-tree`, so the repository's commit hooks run and
  its signing configuration applies. The private index starts as a copy of
  the live one before `read-tree --reset`, which keeps the file timestamps
  of unchanged entries; without them `git commit` compares every tracked
  file with its blob.
- Afterwards the same entries are set in the live index, for exactly the
  recorded paths, so they read as clean and everything else that is staged
  stays staged. A version of a recorded path that an operator had staged is
  replaced, as `commit --only` replaced it. Entries set this way carry no
  file timestamps, so the live index is refreshed (`update-index --refresh`),
  which stamps them without changing what they name; left unstamped, every
  later revision would compare each file the server ever recorded with its
  blob.

A moved file that carries no bytes keeps the object `HEAD` holds at its
previous path. One read of the working tree remains: a change that needs
bytes and carries none (a write over the dispatcher's memory limit, a
callback that passes none, a moved file `HEAD` never held) is read from disk
when it is recorded. An edit another program makes between a write and its
commit is therefore no longer swept into the server's commit: it stays an
uncommitted change, as any other outside edit is.

**What recording refuses, and what it only detects (#2728).** The server's
guarantees hold where it is the only process using git in its checkout.
`record` refuses, committing nothing and leaving the write on disk, while
another process's operation is unfinished: a rebase in progress, a pending
merge, or a detached `HEAD`. `git commit` on a private index would conclude
a pending merge under the write's message, and a commit made inside a rebase
is lost when the rebase is aborted. The refusal is an `EngineRefusal`, an
`EngineCommandError` with no command, so the handlers that log a failed
commit log it. The server's own pull runs no rebase and no merge in the
checkout, so recording never meets one of its own. A commit by another
process that lands between reading `HEAD` and `git commit` starting becomes
the new commit's parent, under a tree built without it. That is detected
afterwards, by comparing the new commit's first parent with the revision the
index was built from, and logged at ERROR as `git_record_base_moved`; it is
neither prevented nor repaired. When the live index cannot be updated after
the commit, `git_record_index_stale` is logged and the revision stands. When the
new commit's parent cannot be read for that comparison,
`git_record_unverified` is logged and the revision stands.

**Excluded paths (#1238).** Plumbing asks no exclude rule, so the engine
asks. A path an exclude rule covers and git does not track is nothing to
record: recording it would commit a file the operator deliberately excluded,
and the vault's own ignored clutter (`.DS_Store`, `.obsidian/`) arrives here
with every folder move. Such a write used to fail at `git add` and be
logged; it is now skipped at DEBUG. A written file `HEAD` already holds is
recorded whatever rule covers it. For a move, the new side is left out when
`git check-ignore --no-index` matches it, tracked or not, which is what
`git add` did; the old side's removal is recorded whenever `HEAD` holds it,
because the deletion is real and dropping it would leave git serving content
the vault no longer has there. When neither side is left, the engine reports
nothing to record and no commit is made.

Both sides of a move are asked about in **one** call, not one each (#1250).
`move_folder` fires a rename callback per moved file, so the probe count
scales with the size of the moved subtree, and spawning the process costs
more than matching the rules does. The paths go over `--stdin` with `-z`:
`-z` is accepted only with `--stdin`, and the newline-delimited reply it
would otherwise produce is ambiguous for a filename containing a newline. Git
answers with the excluded subset, echoing each path back verbatim. It defines
exactly two exit codes — 0 for "some of them" and 1 for "none" — so 1 is an
ordinary negative reply and not a failure, while every other code is one, the
negative code a signal produces included.

**Scoping the commit decision and the commit (#1249, #1273).** `differs`
compares the revision's own entries with `HEAD`, the last entry where a path
was handed over twice, and never asks whether the index differs anywhere. An
operator's staged work therefore neither triggers a commit nor enters one:
the private index holds none of it. A byte-identical write records nothing.

**The move with no previous path.** A rename from a callback that predates
#894 names no old path, and keeps the earlier mechanism unchanged: `git add
-u` and `git add -- <path>` stage from the working tree, the no-change check
is repository-wide, and the whole live index is committed. It sweeps
unrelated tracked modifications into the commit, applies none of the refusals
above, and is why every caller in this repository names the old path.

**Write identity: the `Principal` value (#1160, fixes #1218).** (How git
reads `--author` and the committer: [`reference/git-staging-and-commits.md`](reference/git-staging-and-commits.md) § Committing and identity.) "Who is
acting" is resolved **once, at the MCP tool edge**, into the server's frozen
`Principal` (`_token_identity.py`: `subject`, `display_name`, `email`,
`kind: human|service|local`) — credentials (`GIT_TOKEN`) and permissions
(`read_only`) deliberately stay off it; they are service configuration, not
properties of the caller. `_subject.resolve_mcp_principal()` performs the single
request-context read (`get_subject()` + `get_claims()`) and hands the result to
`_token_identity.principal_from_claims()`, which classifies the caller and
applies the claim keys registered at startup via `configure_identity_claims()`.
The split follows the [library north star](library-north-star.md):
the library is never given the caller (#2020). It knows only what each of its
operations is told: a name and email to record a change under, which is all its
own `Principal` (`_identity.py`) holds, and the producer of a text. Library code never
imports the server or its framework, not even inside a function;
`tests/test_library_imports.py` checks that for every module the library reaches
(#2018). Tokens, claim keys and service subjects are the server's, so the rules
that read them live in the server (#3200). The write tools name the result's
name and email as the author of the change (`write_identity_scope()` in
`_tools/writer.py`) around their `asyncio.to_thread` call. When the change writes
a note's text and the **same** Principal is a person, they also name
`human:<subject>` as its producer. For any other caller they name none, and the
library's default, the tool actor, stands. The OKF north star rules that
`human:` default out; #1443 changes it here, in the server.

The library's operation for naming an author is `change_author(name=, email=)`
(#3200), and the server uses it like any caller. It is a function and not a
method of `Vault`, because who asks for a change holds for every vault written
in the block. It names only the author of the recorded change: the
[OKF north star](okf-north-star.md) keeps the requester apart from the writer of
the text, so the operation never reaches a `generated` stamp. Blank parts count
as left out, so a blank claim falls back to the configured identity.

The writer of the text is named with `okf_producer(by)` (#2020), a function for
the same reason. It takes an OKF actor as a string, never a caller, and refuses
one in neither of the two forms of OKF 0.3 §7, so the library writes no
`generated.by` that it would itself report as malformed. Whether the named
producer or a `generated.by` in the written text should win is #1443's to
decide, and the docstring tells a caller not to rely on it.

OKF uses the subject classification;
Git independently uses the configured name/email claims or static fallback.

Propagation to the deferred commit is **capture-at-fire**: the historical
design had `GitWriteStrategy` read the OIDC claims itself via FastMCP's
`get_access_token()` per commit, but the strategy runs on
`WriteCallbackDispatcher`'s own daemon thread, where no request context
exists — the read silently returned `None` and the configured
`GIT_COMMIT_NAME_CLAIM`/`EMAIL_CLAIM` never applied on the deployed write
path (#1218; the OKF read worked because `asyncio.to_thread` copies the
context, a fresh `threading.Thread` does not). `WriteCallbackDispatcher.fire`
therefore snapshots `current_principal()` — it runs on the request's
`to_thread` worker, where the contextvar is visible — into the queue item,
and the worker forwards `principal=` only to callbacks that opt in via the
`accepts_principal` attribute (`types.ACCEPTS_PRINCIPAL_ATTR`), mirroring
the `old_path` opt-in above so third-party three-argument callbacks are
untouched. `GitWriteStrategy.__call__` consumes the Principal's
`display_name`/`email` as the commit `--author` (committer stays the static
identity); the `git/` package imports nothing from `fastmcp` (guard-tested),
so a program without MCP names the author instead of faking request context.

A configured claim the token does not carry is reported, not just fallen
back from (#1331). `_resolve_claim()` logs `git_commit_claim_unusable`
once per process per `(field, key)` — naming the field, the key, and whether
the claim was `absent`, `empty`, or `not_a_string` — and only for an
authenticated caller, since with no token there is nothing to be missing.
Per field rather than per key, because both fields may be configured to the
same claim and each deserves its own line; the memory is cleared by
`configure_identity_claims()`, so a reconfiguration gets a fresh answer.
Only the resolution site can distinguish an unusable configured claim from
an intentionally static author identity.

`principal_from_claims()` is the **only** place the subject rules live
(#1231, #1463). A usable token `sub` retains `human:<subject>` attribution
unless the issuer marks the token as an application's (below);
a subject obtained only from the client-ID fallback is a `service` principal
that retains its identifier but stamps the tool actor. This covers single,
custom and mapped bearer credentials, including their use alongside OIDC.
Without an attributable token the principal is `local` with no subject.
A real token `sub` spelled `local` is distinct from the no-auth sentinel.
`Principal.human_subject` checks the kind, so `trust-auth` refuses service
credentials; an affirmative elicitation instead records `human:local`.
The external contract is in [authenticated subjects](reference/authenticated-subjects.md).
OAuth `sub` can also identify a service. A token with a `sub` is a `service`
principal when the issuer marks it as an application's in a way the check
can read without knowing the issuer: `sub` equals the `client_id`, `azp` or `cid` claim, or the
token carries Entra ID's `idtyp: app` or Auth0's `gty: client-credentials`
(#1480). The operator can also list subjects in `SERVICE_SUBJECTS`;
`configure_service_subjects` registers them at assembly, beside the claim
keys, and a listed `sub` is a `service` principal whatever the token says.
Every other `sub` keeps human attribution, an application
assumption, as is the marker check itself where client and user IDs share a
namespace (RFC 9700 §4.15.1 makes avoiding that the issuer's job). Keycloak, authentik and Zitadel issue client-credentials tokens
to a service account with no marker, and those are recorded as human unless
listed. Name/email claim extraction is independent. Registering the claim keys
moved out of the git-strategy builder into `to_vault_instances`, so
configuring identity is not the git builder's job.
Background paths without an acting person — the pull-loop conflict commits,
the webhook, the transfer-route uploads — carry no Principal and use the
static identity / tool actor, as before.

**Claim-key removal (#1236)**: `GitWriteStrategy` no longer accepts
`commit_name_claim` / `commit_email_claim`; author identity arrives in the
resolved per-write `Principal`. Claim registration remains in
`to_vault_instances`, independently of strategy construction. Server config
fields and environment variables retain their meaning. The removed claim
keywords are a `TypeError`, as every keyword but `settings` and `repo_path`
is since #1569.

The strategy's `_check_identity` probe and warning are deliberately removed.
The write path supplies the configured committer (or its static defaults)
with `-c user.name` / `-c user.email`, and the pull's merge revision carries
that identity in its environment. A missing checkout `user.email` is therefore an expected,
supported configuration. The request-side unusable-claim warning remains the
signal for a configured author claim that cannot be used; Git does not need
to depend on identity-layer configuration to suppress a startup message.

### `scanner.py`: File Discovery and Parsing

```python
def scan_directory(
    source_dir: Path,
    *,
    glob_pattern: str = "**/*.md",
    exclude_patterns: list[str] | None = None,
    required_frontmatter: list[str] | None = None,
) -> Iterator[ParsedNote]: ...

def parse_note(path: Path, source_dir: Path) -> ParsedNote: ...

def parse_note_content(
    raw_bytes: bytes, rel_path: str, modified_at: float
) -> ParsedNote: ...
```

`parse_note` reads a file's bytes and modification time and hands them, with
the note's vault-relative path, to `parse_note_content`, which does all the
parsing and reads no store. A store that is not a file tree can hand it a
note's bytes the same way, and the parser's tests are small tests on bytes
(#2861).

**Frontmatter parsing**: use `python-frontmatter` library. Schema-agnostic.
Documents without frontmatter get an empty dict and proceed normally.

**One parse entry point, one parse error (#1408).** Every call into
`frontmatter.parse` in this package goes through `scanner.parse_frontmatter`.
The library picks a handler by the block's opening delimiter and lets that
handler's own error escape — YAML raises `yaml.YAMLError`, the JSON handler
`json.JSONDecodeError`, a TOML handler (registered whenever `toml` is
importable in the consumer's environment) `toml.TomlDecodeError` — and every
guard in the package named only the first, so a `{`-delimited block that was
not valid JSON aborted the whole OKF audit and escaped
`DocumentManager.read`. `parse_frontmatter` re-raises the non-YAML failures
as `MalformedFrontmatterError`, **a subclass of `yaml.YAMLError`**: the
failure is the same one in any dialect, and the nine existing guards (and any
downstream consumer's) keep working without a per-site change. A block that
parses in any supported dialect is unaffected; syntax conformance is not a
rule this package enforces.

**A property may have any name (#2951).** `parse_frontmatter` and `dump_note`
set a post's metadata as a dictionary. python-frontmatter passes the
properties as named arguments instead, so `content`, `handler` or a name that
is not a string (`2025`) made a note unreadable, and `handler` was lost on a
write. Such a name keeps its type in Python and in the file; a client gets it
as a string, the only kind of name JSON has.

**Exclude patterns**: glob patterns (such as `[".obsidian/**", "_templates/**"]`)
matched against relative paths from `source_dir` using `pathlib.Path.match()`.

**Fault tolerance**: documents that cannot be decoded as UTF-8 are skipped with
a `WARNING` log message. `scan_directory()` is fault-tolerant; a single bad
file does not abort the scan.

**UTF-8 BOM normalization (#673).** All vault-markdown reads strip a leading
UTF-8 BOM via `utils.text.read_text_utf8` (path → str) and `decode_utf8`
(bytes → str), both using the `utf-8-sig` codec. A probe that needs only a
file's head passes `read_text_utf8(path, limit=...)` rather than opening its
own handle: the OKF detector, the OKF audit and the conventions resolver each
rolled their own capped `utf-8` read and so sat outside this contract, which
left a BOM-prefixed declaration undetected, a conformant note audited as
`missing_type`, and a convention file's raw YAML delivered as prose (#1407).
The cap counts characters of text, so a stripped BOM does not spend one. The
scanner hashes the raw
on-disk bytes (BOM included) but decodes the text without the BOM, so a
BOM-prefixed file's frontmatter parses and is indexed correctly. Writes are
plain `utf-8` (no BOM), so the vault normalizes to no-BOM: a BOM-prefixed file
loses its BOM the next time it is rewritten. A genuinely non-UTF-8 file still
raises `UnicodeDecodeError`. The same `decode_utf8` is applied on **ingress**
(#681): the `fetch` tool and the transfer-upload route decode externally
supplied markdown bodies through it, so a fetched/uploaded file is written
BOM-free rather than carrying its BOM until the next rewrite.

### `fts_index.py`: SQLite FTS5

```python
class FTSIndex:
    def __init__(self, db_path: Path | str = ":memory:"): ...
    def build_from_notes(self, notes: Iterable[ParsedNote]) -> int: ...
    def upsert_note(self, note: ParsedNote) -> int: ...
    def delete_by_path(self, path: str) -> int: ...
    def search(self, query: str, *, limit: int = 10,
               folder: str | None = None,
               filters: dict[str, str] | None = None) -> list[FTSResult]: ...
    def get_note(self, path: str) -> dict | None: ...
    def list_notes(self, *, folder: str | None = None) -> list[dict]: ...
    def list_folders(self) -> list[str]: ...
    def list_field_values(self, field: str) -> list[str]: ...
    def close(self) -> None: ...
```

Uses the schema defined in [Database Schema](#database-schema). Note that
`FTSIndex.search()` returns `list[FTSResult]` (raw BM25 results), while
`ReaderFacet.search()` returns `list[GroupedResult]` (file-grouped results
with RRF scoring in hybrid mode; each file appears once with up to
`chunks_per_file` matching sections).

`FTSIndex` satisfies the `KeywordIndex` and `GraphStore` protocols
(`interfaces.py`, #1230) structurally — it does not inherit from them. The
managers are typed against those protocols rather than against this class, so
the concrete backend is substitutable; `Vault` constructs the `FTSIndex` and
that construction is where mypy proves the conformance.

### `vector_index.py`: removed (#1778)

The released `VectorIndex`, adapted from ifcraftcorpus `embeddings.py`, held
the vectors as a numpy matrix with a parallel metadata list and persisted
them as a `{base}.npy` + `{base}.json` pair. #1777 moved the vault's reads
and #1778 its writes onto the embedding store contract, served by the numpy
store (`stores/numpy_sidecar.py`, below), which reads that released pair
unchanged; the class, its `VectorStore` protocol, the sidecar loader
(`managers/_vector_loader.py`) and the `VectorIndex*Error` exceptions are
gone.

### `interfaces.py`: Storage Protocols (#1230)

The exact query reader uses `query_documents`, `count_documents_matching` and
`aggregate_documents` through the optional `RunsExactQueries` protocol, not
`KeywordIndex`, so a custom keyword backend written against an earlier release
keeps working. `FTSIndex` implements it. On an index without it the reader
raises `InvalidRequestError`, which the tools report as a request to use
`search` instead. Whether the three methods join `KeywordIndex`'s required
contract is left to the library milestone (020). Query types are imported only
for type checking in `interfaces.py`, keeping its typing-only runtime import
boundary.


Two concepts, three protocols, mirroring the move already
made for `EmbeddingProvider` and applying it to the storage that provider
feeds (the vector store's contract is below, with the storage contract):

- `KeywordIndex` — the relational document store, full-text search,
  enumeration, tombstones, and the build-state bookkeeping.
- `GraphStore` — the link graph. A distinct concept from search: it answers
  *structure* (what links to what), not *relevance* (what matches a query).
- `KeywordGraphIndex` — both, which is what one SQLite database serves today.
  Consumers needing members from both facets are typed against this, so the
  two concepts stay separable without pretending the current backend
  separates them.

Each protocol carries exactly what its consumers call, not everything the
current implementation exposes; grow one when a consumer needs more. A
protocol wider than its consumers is a god interface with extra steps.

This is the seam the standing "if tens of thousands, evaluate Qdrant" risk
note needs: substituting a backend is now a matter of satisfying a protocol
rather than editing six manager constructors.

**When not to add one.** `ArtifactStore` (#1235) deliberately is *not* a
protocol, and the reasoning is the membership rule above read backwards: it has
one implementation, one consumer, and no substitution need, so an interface
would be a one-implementation abstraction — the thing this module warns
against. Check both — several consumers wanting
different subsets, and a real backend-swap need — before adding a protocol
here.

### The storage contract (#1766, #1503)

Decision: every store, whichever family, is opened by a named backend and
owes its owner the same lifecycle. The generic parts live in
`interfaces.py`, `types.py` and `exceptions.py`; backends and their registry
live under `stores/`.

- **`StoreBackend`**: a factory with its own configuration;
  `open(location, identity, *, owns_files)` returns the store. The registry
  (`stores/registry.py`) maps `(family, name)` to a factory, so `sqlite` can
  name a keyword backend now and a vector backend later (#1497).
- **Open outcomes**: `StoreNotConfiguredError`, `StoreUnavailableError`,
  `StoreIncompatibleError`, `StoreUnsupportedSchemaError`,
  `StoreCorruptError`, all `StoreOpenError`. None is read as an empty store;
  only corrupt, or for a vector store another identity, may lead to a
  self-heal, and only when the vault owns the files (decision 31). For the SQLite keyword backend, *not configured* and *incompatible
  identity* are unreachable: no location means in memory, and a keyword
  store has no identity.
- **`StoreLifecycle`**: `close()` (idempotent; use after close raises) and
  `checkpoint()` (a no-op in memory or read-only). Whoever opened a store
  closes it (decision 30).
- **`schema_version`**: a layout marker in the FTS `meta` table, written on
  init and checked before any DDL on writable and read-only opens alike. It
  is not `index_semantics_version`: that one records how rows derive from
  note bytes and bumps once per release; this one changes only with the
  table layout.
- **Revision tokens and `SourceProbe`**: a `RevisionToken` is opaque and
  compared only for equality (the keyword index's `content_hash` is the
  file-backed one); a `PublicationOutcome` is `published` or `conflict`;
  `SourceProbe.probe(path)` answers `SourceState`: present with a token,
  absent, or unavailable. The embedding reconciler (#1768) consumes them;
  #1474 supplies the database-backed probe.
- **Content listing (#1442)**: the store's other answer, which content it
  serves. A `ContentListing` holds every `ContentEntry` (vault-relative
  path, `note` or `attachment`, size, and on request the content version
  `SourceProbe` reports) and says whether the walk was `complete`: an
  unreadable folder, or a root that holds nothing as an unmounted volume
  looks (#1791), makes it incomplete, unavailable in part and never empty.
  `FileContentEnumerator.list_content` is the file store's: it walks the
  served set (`PathPolicy.closes`, by spelling and by where a link leads),
  follows folder links on the Python versions the index's walk does, lists
  a link to a file under its own path, and lists no vault metadata: no file
  named as a conventions file (every name `conventions_filenames` gives,
  `_conventions.md` included) and nothing in `TEMPLATES_FOLDER`, judged by
  spelling and by where a link leads, as the served set is. On the
  file store those are metadata kept in files of reserved names (storage
  north star, "Content and metadata"). The OKF audit is its first consumer
  and `list_documents` the second; generated listings, export and citations
  follow (#1442). `interfaces.ContentEnumerator` is the contract a consumer
  picks a store by: `list_content`, `read_head`, and `serves(path)`, whether
  a path would be listed content, which answers for a path an incomplete
  walk could not reach. Each entry carries the store's `modified_at` beside
  its size, a display fact left out of equality. The walk is one
  `os.scandir` per folder and one stat per file, and it resolves a real
  location only for a link: a name under a folder whose real location is
  known lies there plus its own name, which `PathPolicy.closes_resolved`
  takes instead of resolving again. `list_content(folder=...)` walks only
  that subtree, judging each folder on the way as the whole walk judges it
  on entering (a folder under that exact name, a link only where the walk
  follows links, served, not the templates), so it lists exactly the whole
  walk's entries under the folder. The served-set and exclude patterns are
  matched as one compiled alternation each (`utils.glob_matcher`, the same
  answer as `fnmatch.fnmatch` per pattern).
- **Inventory classification (#1442)**: `inventory.classify_listing`
  classifies the listing, never the index, for what exists. Each entry
  gets a role by OKF's rules alone (attachment; `index.md` navigation and
  `log.md` history; a concept when its frontmatter has a non-empty `type`,
  untyped otherwise, with a null, `""` or `[]` absent per OKF 0.3 §11.2;
  none when the note could not be read), membership of the bundle in scope
  by the dot prefix relative to its root (§3.2 rule 4), a frontmatter state
  (`ok`, `malformed`, `unreadable`) and a retrieval state read from the
  index as a fact (`searchable`; `not_admitted` for a `missing_frontmatter`
  tombstone; `tombstoned` for another skip; `index_excluded`;
  `not_indexed_yet`). The frontmatter comes from the store's bounded read
  (`FileContentEnumerator.read_head`, 64 Ki characters, as the conventions
  resolver reads): a block that closes within it is read whole whatever
  the note's length, and one still open there is `unreadable`.
  `inventory.read_frontmatter` is that read, public so a consumer that
  needs a note's keys or body parses the head once, as the classifier
  does. A folder
  `index.md` carrying frontmatter inside the bundle is reported as
  `nested_bundle_root`, a bundle root inside a bundle (OKF north star:
  "reported as a structural problem and never resolved one way
  silently"). A link is the note it names: it has its own path and no
  separate row. The layer is pure; `list_documents` is its first surface.
- **Listing documents from the inventory (#1442, #1421)**: `SearchManager.list`
  (`ReaderFacet.list_documents`, the `list_documents` tool, the CLI `list`)
  enumerates the content listing, not the keyword index. The account holder
  chose "1a" on #1442 (29 November 2026), the option put as: `list_documents`
  reads from the inventory, then applies `INDEX_EXCLUDE` as retrieval
  policy. Each note is a `ListedNote`, a `NoteInfo` with a `state`, so the
  other surfaces that return `NoteInfo` (`get_recent`, `get_orphan_notes`)
  keep their shape. Existence comes from the store; the index supplies a
  note's title, folder, frontmatter, `modified_at` and `content_chars` where
  it holds a live row. Then:
  - `INDEX_EXCLUDE` (with the conventions-file patterns the vault derives)
    drops every path it matches, as a path predicate: the listing never
    relies on the index having left the path out.
  - A note whose bounded read's frontmatter lacks a `REQUIRED_FIELDS` key
    is listed as `not_admitted`, with that frontmatter, so filters apply to
    it: `REQUIRED_FIELDS` decides index admission only, and such a note is
    an ordinary vault and bundle member. The account holder discarded corpus
    membership as a use of the setting (#1610, 30 November 2026: "Let's
    discard this as a use case"). The state is judged from the note as it
    is now, whether the index tombstoned it as `missing_frontmatter` or has
    not read it yet.
  - Any other note the index holds no live row for is listed, its
    frontmatter read once from the store's bounded read by
    `inventory.read_frontmatter`, the classifier's own reader (no tombstone
    is read: the listing needs no retrieval state). Its
    `state` says why search cannot return it: `unreadable` (the store cannot
    read it as UTF-8 text within the bound), or `not_indexed` (readable, its
    frontmatter parsing or not, #3225, but the index holds no row for it, as
    for a note written since the last scan or one the index skipped for
    another reason). Such a note is titled as the index would title it
    (`TITLE_FIELD`, then `title`, then the first H1 the bounded read holds,
    then the file stem), or by its stem when `unreadable`, carries
    `content_chars` 0, takes `modified_at` from the store and, when
    `not_indexed`, the frontmatter of the bounded read. An indexed note is
    `searchable`, unless its row says
    why its frontmatter could not be read (`documents.frontmatter_error`,
    #3257): then it is `malformed`, with the title and `content_chars` the
    index holds.
  - A walk that was not `complete` leaves the notes the index holds and the
    walk did not reach `unavailable`, listed from their index rows when the
    store `serves` the path, instead of dropping them as absent (storage
    north star: "An unreadable or unmounted store is unavailable, never
    empty"). A complete walk drops an index row whose file is gone.
  - Filters run over the frontmatter each entry carries, the OKF dimensions
    and `{"type": null}` included, so the untyped selector reaches notes
    the index has not admitted yet (#1421). An `unreadable` note, and one
    whose frontmatter does not parse whatever its state, matches no filter, as
    an attachment matches none: its frontmatter is unknown, and empty
    frontmatter would match `{"type": null}`. The same holds for `search` over
    a row with a `frontmatter_error`, for that row listed as `unavailable`,
    and for `okf_stats`, which counts it under no type, status, trust tier or
    staleness. The results of `search`, `get_similar`, `get_context`,
    `query_documents` and `search_paths` carry the reason as
    `frontmatter_error`, and no `okf` annotation with it (#3258).
  - Attachments come from the same listing, so the templates folder's
    attachments are not listed either. Notes come first, then attachments,
    each in path order. The contract has no paging, as before.
  - `okf_convert_links` keeps the index's population
    (`SearchManager.list_indexed`). The generated listings and the export
    read the content listing (next bullets).
  Only notes the index holds no live row for are read (their head); indexed
  notes cost only the walk, and `folder=` walks only that folder (`""`, the
  top level, keeps the whole walk).
- **Generated listings from the inventory (#1442)**: `okf_generate_index`
  and the listing upkeep (`OKF_MAINTAIN_INDEX` with `OKF_GENERATED_INDEXES`)
  build a folder's `index.md` from `SearchManager.list_served_notes`, one
  walk of the folder's subtree through the content store, not from the
  keyword index. The OKF north star: generated listings "follow OKF's own
  rules only: the bundle root, the dot prefix (§3.2 rule 4), and the concept
  rule", and "Local exclusion is not OKF". So:
  - `INDEX_EXCLUDE` narrows nothing: an excluded note is listed, and an
    excluded folder gets a pointer and, where designated or on an explicit
    call, a generated `index.md` of its own.
  - Every served non-reserved note of the folder is listed, concept or
    untyped, and one whose frontmatter does not parse (titled by its first
    heading) or that is `unreadable` (titled by its stem) included, both
    without a description, as the listing always linked every note
    in the folder. Attachments are not listed, as before.
  - A note missing a `REQUIRED_FIELDS` key is listed like any member: the
    setting decides index admission only (account holder, #1610, 30
    November 2026: "Let's discard this as a use case"), and `list_documents`
    lists such a note as `not_admitted`.
  - Metadata (the conventions files, the templates folder) and dot paths are
    never listed or descended into: the store does not list the first, and
    `is_bundle_member_path` drops the second.
  - The index supplies a note's title and description where it holds a live
    row; any other note takes them from the store's bounded read, titled as
    the index would title it, so a listing does not change when a note is
    indexed.
  - A walk that is not `complete` regenerates nothing in that subtree:
    `okf_generate_index` raises `VaultUnavailableError` before its first
    write (a WARNING tool outcome: the request was fine, retry later), and
    the upkeep logs `okf_convention_skipped reason=store_unavailable` at
    WARNING and leaves the listing as it is (storage north star: "An
    unreadable or unmounted store is unavailable, never empty"). Completeness
    is one flag per walk, so an unreadable folder anywhere in a subtree holds
    back every listing above it until it can be read again. An empty vault
    folder reads as an incomplete walk too (#1791); with an empty index as
    well it is a new vault, and gets an empty listing.
  The call still drains queued writes and needs a built index, for the
  metadata. No `INDEX_SEMANTICS_VERSION` bump: no stored row changes.
- **Export from the inventory (#1442)**: `okf_bundle.build_okf_bundle`
  takes its members from `ReaderFacet.list_served_content` (backed by
  `SearchManager.list_served_content`, which `list_served_notes` shares):
  every note and attachment the store lists in scope, before any retrieval
  policy. The OKF north star: "An export is of the presented bundle", and
  export follows "OKF's own rules only". So:
  - `INDEX_EXCLUDE` and `REQUIRED_FIELDS` narrow nothing, and a note that is
    `unreadable` or whose frontmatter does not parse is exported too. The dot
    prefix (`is_bundle_member_path`) is the only filter the export applies,
    and `excluded` counts what it drops; the store does not list vault
    metadata, so no configured name is judged (#2568).
  - A note the index holds a row for has its resolvable wikilinks rewritten
    from the resolved outlink graph (`graph.get_outlinks`); every other
    member is written byte for byte as stored, a byte order mark, line
    endings and non-UTF-8 bytes included. Nothing is fixed or invented to
    make a member conform ("Neither mode should invent types, sources,
    authorship, or verification"); `okf_validate` reports the gaps over the
    same listing.
  - A walk that is not `complete`, or a listed member whose read fails for
    any reason but its absence, raises `VaultUnavailableError`, which the
    download maps to a retryable 503 (`TransferUnavailableError`). The
    archive goes back to no one, so a report of the missing file would be
    lost and leaving it out would be a silent omission. A member deleted
    since the walk is absent and is skipped. An empty vault with an empty
    index exports an empty archive, as `list_served_notes` decides.
- **Folder navigation (#1442)**: the `okf_navigation` tool (tagged `okf`,
  read-only) and `ReaderFacet.okf_navigation(folder)` return a
  `FolderNavigation`. The OKF north star: "For navigation, the default should
  be to serve an existing index as authored, and synthesize useful navigation
  when necessary." So:
  - A folder with an `index.md` gets it as written (`source="authored"`,
    the whole file, frontmatter included, no `entries`), read through
    `ReaderFacet.read`, so `read`'s refusals apply: an `index.md` that
    exists but cannot be read raises `DocumentUnreadableError`. So does one
    whose frontmatter does not parse, which `read` itself returns as text,
    because `FolderNavigation` has no field to say so. One over
    `MAX_NOTE_READ_BYTES` raises `NoteTooLargeError`, whose text points at
    section reads. None of these is ever replaced by a listing.
  - A folder without one gets a listing synthesized from
    `SearchManager.list_served_notes` (`source="synthesized"`), by
    `okf_navigation.synthesize_navigation`. It names what a generated
    listing names, through the one rule both share,
    `okf_navigation.listing_entries` (moved there from
    `OkfMigrationManager`): the folder's non-reserved member notes, then a
    pointer per subfolder holding a member note. A subfolder links to its
    `index.md` where the walk listed one and to the folder otherwise.
    `entries` carries the same items structured (`path`, `kind`, `title`,
    `description`), so a folder entry's `path` is the next call's
    `folder`. Nothing is written, so the writer's refusals (submodules,
    case collisions, designation) play no part. The population is the
    generated listing's, but this read does not drain queued writes as
    `generate_index` does: an indexed note's title and description come
    from its index row, which can trail a write still in the queue.
  - A folder holding no served note and no `index.md`, or closed to
    clients, raises `DocumentNotFoundError.folder` (an INFO tool outcome
    naming `list_folders`); a `..` segment raises `InvalidRequestError`.
    An incomplete walk raises `VaultUnavailableError` (a WARNING tool
    outcome), as the generated listings refuse it. An empty vault's root
    gets an empty synthesized listing.
  - The tool is a new read-only tool rather than an extension of `read`
    (a missing `index.md` stays not found, keeping the read-then-edit
    round trip) or of `get_toc` (a heading outline of a subtree's notes,
    not a folder's navigation). Like the other read-side OKF tools it does
    not depend on detection, only on `OKF_MODE` not being `off`.
- **Audit structure and retrieval policy (#1442)**: `audit_bundle`
  classifies each audited note with `inventory.classify_entry` from the
  read it already makes (no second walk or read) and reports two things the
  inventory computed but no surface showed (account holder, 30 November
  2026: "b"). `OkfAuditReport.nested_bundle_roots` is a structural problem:
  a folder `index.md` carrying frontmatter, a bundle root inside the bundle
  (OKF north star: "reported as a structural problem and never resolved one
  way silently"); those files remain `index_frontmatter` findings.
  `OkfAuditReport.retrieval_policy` (`OkfRetrievalPolicy`) holds
  `index_excluded`, the audited notes the exclude settings keep out of
  search, apart from conformance: no count above it changes with the
  exclude settings. `audit_bundle` takes the predicate as
  `is_index_excluded` (the vault passes its effective exclude patterns) and
  reads the classifier's retrieval state against empty index facts, so the
  audit stays index-independent. `OkfAuditReport.complete` carries the
  walk's completeness (review on #2639): `False` when the store could not
  read every folder, so a partial audit no longer reads as a whole one;
  `Vault._audit_listing` reports a new vault (an empty folder with an empty
  index) complete, the stack's rule for #1791. All three fields are
  appended with defaults, so positional construction keeps working.

Why: #1497, #1504 and #1474 each need the same answers about opening,
failing, owning and identifying a store, and #1508 showed the embedding
side could not tell an unavailable source from a deleted one. One contract,
stated once, is cheaper than three that drift.

**The vector half (#1767).** `EmbeddingIdentity` names an embedding space
(provider, model, variant, text format, dimension) and a store records it
with each generation. `VectorReader` takes query vectors, not text: a
store never holds a provider. `VectorPublisher.replace_document` takes a
`DocumentRows` (path, token, rows) and an `expected_token`; `ANY_TOKEN`
skips the comparison, `None` expects no token. `EmbeddingStore` combines
both with `StoreLifecycle`. The numpy backend (`stores/numpy_sidecar.py`)
holds one immutable snapshot that writers replace in one assignment, so a
reader never sees a matrix and a row list that disagree. On disk
`{base}.v2.json` is the commit point and names a matrix,
`{base}.v2.m<N>.npy`, written under a new name per persist; the sweep
removes only this store's own `.v2.m*.npy` matrices. A corrupt store's
`.v2.json` and every `.v2.m*.npy` are renamed aside by its `quarantine`
before a rebuild (§ Embedding transitions and recovery, below); in this backend `replace_document` publishes in memory and
becomes durable at `checkpoint()`, while `publish_generation` is durable
before it returns.
One process writes a base path at a time: two writers would pick the same
next matrix name. Since #1505 this is enforced, for the numpy and
SQLite stores alike (`stores/_writer_lock.py`): a writer's open (and
`open_fresh`) takes a nonblocking lock on `{base}.lock` (an advisory
`flock` on POSIX, a CRT byte-range lock on Windows, #1923) and its `close()`
releases it, and a writer open in another process is refused with
`StoreBusyError`, a `StoreUnavailableError` (PostgreSQL's writer lease
raises the same class), so it is reported as unavailable and never rebuilds;
an index-writer job that meets an unavailable store (busy, or a PostgreSQL
that is down) logs `writer_job_unavailable kind=%s err=%s` at WARNING without
a traceback, since it heals itself, and the async build's own line drops to
DEBUG, so the failure is logged once. A job the vault refuses as a request
(an `InvalidRequestError`, such as `build_embeddings` on a vault without
embeddings) logs `writer_job_refused kind=%s err=%s` at DEBUG, and the async
`build_embeddings` callback records it for `get_index_status` at DEBUG too:
the caller handles it, the CLI by skipping the step silently and a tool by
reporting it at INFO (#1733). The writer logs a failed job before it resolves
the job's Future, so a caller that captures logs around the call always sees
the record (#2823).
The operating system drops the lock when the holder dies, so a killed server
leaves none (on Windows the release can come late, as the system unlocks a
dead process's range when its resources allow); the file is never deleted,
and the pid it names is cleared on the last release. The store's directory is created at the writer's open, so
the lock covers a store from its first open. Inside one process the writers
on a base share the lock, counted, so two vaults in one test never block
themselves, and `VectorStoreSlot.fresh` holds a share (`hold_writer`) across
closing the old store and opening the fresh one, so no other process can
take the lock in between; a store collected unclosed gives its share back
through a finalizer that never waits for the lock's guard, and a forked
child holds nothing. On Windows the lock is byte 32, past the 32-byte pid
field, because a Windows byte lock also stops other processes reading the
bytes it covers: the pid stays readable for the refusal, is written in
binary mode and is padded with spaces rather than truncated, and contention
(`EACCES`) is the refusal while any other locking error skips the lock; the
held lock lasts the store's lifetime, not the brief hold Microsoft
recommends ([Windows byte-range locks](reference/windows-byte-locking.md)).
Where no lock can be taken (no lock API, or a lock file that cannot be
created or locked) the writer proceeds as before, logged
at DEBUG `writer_lock_skipped`; a lock file this user cannot
write is locked read-only; a lock over a network or VM file share may not
hold. The keyword index takes the same lock for an owning on-disk open,
on `{index}.lock` (its full name plus `.lock`, so `index.db.lock`, never
`index.lock`; named after the index's real path, so a symlink shares it),
with the refusal naming the "Keyword index" (#1890). `Vault.close()` closes
the keyword index and the vector store only once the index writer has stopped:
a job still running after the 30 s drain keeps both, with their connections
and locks, open until the job ends and they are collected or the process
exits, logged at WARNING `index_close_skipped reason=writer_running`; a later
`close()` closes them (#1896). The server logs the SQLite it runs on at startup,
INFO `sqlite_runtime version=`, and checks nothing about it; which SQLite each
installation channel brings, and WAL's same-host requirement, are in
[`reference/sqlite-runtime-by-channel.md`](reference/sqlite-runtime-by-channel.md)
(#1896). Another process opens a
store or the index with `owns_files=False`, read-only, taking no lock. A store's files are
its own: the store reads only `{base}.v2.json`. A sidecar the released
`VectorIndex.save` wrote (`{base}.json` and `{base}.npy`), or an edge
build's format-2 `{base}.json` naming `{base}.m<N>.npy`, is opened only by
`NumpySidecarBackend(legacy_only=True)`, always read-only and with its
released rows carrying no tokens, which is what the upgrade's donor reads;
this store never writes, renames or deletes those files, so a 5.1 binary
still finds them after an upgrade (#1505; § Embedding
transitions and recovery). `embeddings_status` counts an unopened store
through `committed_json(base)`, which names `{base}.v2.json` only.

The SQLite backend (`stores/sqlite_vectors.py`, #1497) keeps its rows in
its own database, `{base}.sqlite3`: `meta` (format version, identity,
generation), `documents` (path, token) and `chunks` (one float32 BLOB per
vector with its metadata as JSON, and a `folder` column for #1377's
filter). In resident mode it serves them from the same resident snapshot
as numpy (`stores/_resident.py`); streamed mode is below. Each
`replace_document` / `remove_document` / `publish_generation` is one
`BEGIN IMMEDIATE` transaction that checks the token the database holds,
writes, and commits with `synchronous=FULL` before a resident snapshot is
swapped, so a published write is durable when it
returns and costs the pages of that document, not the corpus (one update
on a 3,000-document, 14 MB store adds about 29 KB of WAL); a failed one
leaves the database's rows and the reads as they were. `checkpoint()` only
folds the WAL, so one that fails loses nothing and is logged rather than
raised; after a generation publish the WAL is also truncated, so it does
not stay store-sized until close. The truncate never waits for a reader:
while a read transaction is open (a streamed scan, here or in another
process) it is skipped and logged, and the WAL keeps its size until a
later truncate, at the next generation or at close. No file exists before the first
write; a first write that cannot create the database raises *unavailable*,
logged like any failed write. A writable open holds the `{base}.lock`
writer lock above but takes no SQLite write lock on an existing store and changes nothing in a database that is not a vector
store before refusing it. An open or a read classes a SQLite error as
*corrupt* when SQLite does not recognise the file or reports damaged pages
(`SQLITE_NOTADB`, `SQLITE_CORRUPT`). It does the same when a text cell no
longer decodes as UTF-8, which Python reports with no SQLite error name and
which is how a damaged page often shows (#1881). A refused permission or an
I/O error stays *unavailable*. A store that fails its open as corrupt has its
`.sqlite3`, `-wal` and `-shm` renamed aside by its `quarantine` before a
rebuild (§ Embedding transitions and recovery, below). `open_fresh` reads and checks nothing: before its
first write it moves a file that is not a vector store, whose own rows do
not decode, or whose pages `PRAGMA quick_check` finds damaged, aside the same way (`move_aside`, the
`.sqlite3`, `-wal` and `-shm` under one `.corrupt-<time>` suffix, a refused
rename raising *unavailable*). That catches damage the open did not see, such
as a damaged store whose identity still reads, which is refused as another
model and rebuilt through `open_fresh`; it refuses a newer format instead, and
that write empties a usable database inside its own transaction, so a
conflict or an interrupt keeps the old rows. A streamed store's
`publish_generation` checks and writes each document as the generation
arrives, inside that one transaction, keeping only the set of paths seen
(#1938): a path seen twice, a refused row, or an error from the documents
themselves rolls the whole publish back, and the previous generation
stands. The database is created before the documents are read, so a store's
first publish that fails leaves a file holding the schema and no identity;
it opens as an empty store at generation 0, as no file does, which is also
what a first write that conflicts leaves. A resident store checks the
whole generation before it writes. `embeddings_status` counts
the database's rows read-only before the store opens. Vectors keep their
own file so keyword rebuilds never touch them; what WAL with `FULL`
promises, why the WAL-reset bug does not reach this single-writer use, and
how to back up a
live database are in `docs/design/reference/sqlite-wal-durability.md`.

**Search memory (#1377).** The SQLite store serves reads in one of two
modes, fixed when its backend opens it. *Resident* holds every row in the
shared snapshot: a float32 matrix of 4 × chunks × dimension bytes plus each
chunk's metadata, including its text. *Streamed* keeps only the identity
and generation: each read is one SQL read transaction that starts by
reading the identity and generation the database holds, since another
process may have published since open (another identity is refused as
incompatible, never scored); `tokens`, `count`
and `rows_for` are queries, and `search` / `similar_to_document` scan
`(id, vector)` rows a batch at a time (`stores/_streamed.py`; the source
document of `similar_to_document` is averaged a batch at a time too),
keeping the running top *limit*, then read the winners' metadata by id in the same
transaction, so a write committed meanwhile is not mixed in. The folder
scope is a condition on the `folder` column; an arbitrary predicate makes
the scan read and decode each batch's metadata before the batch is cut.
The workspace is one batch, `max(1, workspace_bytes ÷ (4 × dimension))`
rows (1 MiB by default: 256 rows at 1024 dimensions), plus *limit* rows:
a bound on the scan, not on the process. Results are exact; only rows of
equal score may order differently. A store held in memory is always
resident: its rows are in memory anyway, and its shared-cache connections
would let a read transaction block a writer. The numpy store is resident
only. `embeddings_status` reports the mode the store runs in, the
configured workspace and two measured sizes, its files and its resident
matrix, through the optional `ReportsResources` protocol, and, under
`store_details`, where a store lives, through the optional
`DescribesStore` protocol (`null` for a store that does not say). It
estimates nothing, so the text a resident store also holds is not in it; and a
streamed store it cannot read makes the call fail rather than report a
partial status (#1625).

**The PostgreSQL store (#1504).** `stores/postgres_vectors.py` keeps a
vault's rows in a PostgreSQL schema the operator names, through the
optional `postgres` extra (psycopg 3, its pool, and pgvector's adapter).
The backend carries the connection settings; the location is the schema
name, and there is no in-memory form. The DSN is a secret: it is left out
of every `repr` (`ProjectConfig`, `IndexingConfig`, `VaultSettings`), is
marked secret in the generated configuration surfaces, and no message
quotes it. Provider auto-detection, the CLI's batch commands and the startup log
treat a PostgreSQL store as keeping the vectors, as they do
`EMBEDDINGS_PATH` (`IndexingConfig.vector_storage_configured`); it has no
sidecar, so `effective_embeddings_path()` is `None` and `embeddings_status`
reports `path: null`, counting an unopened store by opening it as a search
would: a store that cannot be read fails the status, and one of another
model or damaged counts 0, logged, until a rebuild replaces it, as a numpy
or SQLite store that will not serve. The CLI's `search` only reads a
PostgreSQL store and never embeds into it. The schema is the namespace and the
ownership boundary: one vault per schema, one role per vault owning only
its schema. That does not stop a second vault, pointed at another vault's
schema by a copied configuration while that vault is down, from removing
the first vault's rows; the embedding identity is still checked on every
open and read.
The operator creates the role, the schema (`AUTHORIZATION` the role) and
the `vector` extension, which is not a trusted extension and needs a
superuser; the vault creates and migrates only its own three tables,
`vector_meta` (one row: format version, identity, generation),
`vector_documents` (path, token) and `vector_chunks` (path, ordinal,
folder, a `vector` of any dimension, metadata as `jsonb`), lazily inside
its first write's transaction, so an open changes nothing. The supported
range is PostgreSQL 15 to 18 with pgvector 0.7.0 (`MIN_PGVECTOR`) or later,
17 with 0.7.4 and 18 with 0.8.7, the lowest built for them: `.github/workflows/postgres-range.yml` runs the PostgreSQL
tests on one pinned image per combination, and the minimum is the lowest
pgvector that workflow passes, so the docs state only what it runs. A weekly
image currency job keeps one tracking issue (fixed title, label `ci`) open
naming newer images, refreshes it when the list changes and closes it once the
pins are current; a failed Docker Hub read fails the run and leaves the issue
alone. vchord checks only the pinned deployment major. Bumps and new majors
remain manual support decisions ([Docker Hub reference](reference/docker-hub-range-tags.md)). The same
workflow (#1897) also runs those tests with the `postgres` extra's lowest
declared drivers on the lowest supported Python. That run found psycopg
3.3.0's broken named-cursor iteration, so the floor is 3.3.1; the bug was
latent, because only a search with a `predicate` reads through a named
cursor and the server passes none. A third job checks on a real pgvector
0.6.2 that the store refuses it. The workflow runs on pull requests that
change the store or its tests; a dependency change (`pyproject.toml`,
`uv.lock`) runs it after merging to `main` and weekly, not on its pull
request (#2791). PostgreSQL 14 and older are neither tested
nor refused. It finds the
extension's schema in `pg_extension`, sets `search_path` to the vault
schema and that one itself, and checks the vault schema exists in
`pg_namespace`, because PostgreSQL silently skips a missing schema in the
path. The layout check reads `pg_catalog`, not `information_schema`, so
tables the role may not select still count: none of the three is an empty
store, all three with their exact columns is a store, anything between is
*corrupt*. A read finds its tables through the meta row, and a missing one
reads as empty, since another process may create the tables after open.
The open's own connection carries the pool's statement timeout and a
10-second lock timeout, so a lock held elsewhere is *unavailable*
(`reason=timeout`), never a hang. A writer opening a schema without the
tables needs `CREATE` on it, or is refused (`reason=privilege`); a reader
is not checked. `open_fresh` checks the connection, the extension, the
schema and that right, and reads none of the store's tables; its first
write, of any kind, replaces them in that write's transaction. An intact
store of this format is emptied with `DELETE`, so readers keep its rows
until commit and nothing waits for `ACCESS EXCLUSIVE` behind them; our
tables in any other state are dropped, never with `CASCADE`, and created
again, and an object of ours that cannot be dropped (a view under one of
our names, `42809`; another object depending on our tables, `2BP01`) is
*unavailable* with the old rows kept. A newer format is refused, never
reset: every format keeps `vector_meta.format_version` as an integer
column, and the layout check reads it before judging the columns, so a
newer release's store is *unsupported* rather than *corrupt*, which an
owner would rebuild over. What an operator adds to our tables (an index,
a dimension typmod such as `vector(768)`) is outside the layout check, so
an open never calls a tuned store corrupt; an intact store keeps those
additions through a reset, and a typmod then refuses a rebuild at another
dimension (`22000`, *unavailable*) until the operator removes it. `identity`
is fixed at open and changed only by the store's own publishes, as in the
streamed SQLite store; a read checks the meta row's identity, and takes
the dimension from it. A schema on the path is trusted with every role that may create in
it, so the extension's schema must not be writable by untrusted roles.
PostgreSQL 15 and later create new databases without `CREATE` for
`PUBLIC` on `public`, but an upgraded cluster or a restored dump keeps the
old grant, so an operator checks it rather than assuming it.

Opening sorts every failure of the connection or of PostgreSQL into *not
configured* (no schema, no or too old an extension) or *unavailable*
(connection, authentication, privilege, resources, a held lease), the
latter with a `reason`; *unsupported* (a newer format version), *corrupt*
and *incompatible* come from the store's own checks. After connecting, the
SQLSTATE class decides; a failed connection carries no SQLSTATE in
psycopg, so its reason comes only from psycopg's documented attributes,
tested in this order: `timeout` (`ConnectionTimeout`), `no_password`
(`needs_password`: the authentication method wanted a password and none
was available), `refused` (`used_password`: it used a password and the
session was refused, whether for the password, the role, the database or
its `CONNECT` privilege; `used_password` is true without a password too,
hence the order), else `connect`, which is also every refusal under
`trust` or certificate authentication. A statement or lock timeout
(`57014`, `55P03`) is `timeout`. libpq's own message is in the error and
the log line's `detail` and is the authoritative account, but redacted:
libpq quotes what it fails on, which can be a piece of a mistyped
password, so every quoted token that is not exactly the parsed host,
port, database, user or a connection option name is hidden, a DSN that
does not parse is refused without libpq's text, and a host holding `@`
or whitespace (an unencoded password character) is refused as *not
configured*. The store never parses the message. *Corrupt* and *incompatible*, the only outcomes the
slot rebuilds on, come only from the store's own checks of rows it read.
A writer holds a session advisory lock for its life on a dedicated
connection, keyed by one `bigint` (a project constant and the schema's
OID); a second writer is refused naming the holder's `application_name`
and pid, and a lost lease is re-taken or the write refused, checked in
`pg_locks` before every write. A writer's open takes the lease after the
environment checks and releases it if any later step fails; `close`
releases it; a reader takes none. The lease is per process: the stores
one backend opens on a schema share it (reference-counted), so the vault
slot's opening a fresh store before closing the provisional one never
conflicts with itself, while a second backend, as another process has, is
refused. The lease connection sets `idle_session_timeout` to 0 (it idles
between writes by design) and carries the store's statement and lock
timeouts; a failure on a live lease connection is reported, never taken
for a lost lease, and a dropped schema is *not configured*, never logged
as a lost lease. Concurrent `ensure` calls share one reconnect, so a
writer never refuses itself after a blip, and each schema's acquire and
release hold only that schema's lock. Every write also
locks the `vector_meta` row `FOR UPDATE`, and `replace_document` and
`remove_document` compare the document's stored token, so writers are
serialised by the database and the lease is policy: #1812 holds what more
writers would need. A publish is one transaction that raises
`synchronous_commit` to `on` from any weaker value (`off`, `local`,
`remote_write`) and leaves `on` and `remote_apply` alone, since
`SET LOCAL … = on` would lower `remote_apply`. A writer whose PostgreSQL runs
with `fsync = off` logs `postgres_vector_store_not_durable` at open; the
vault cannot fix that. `publish_generation` is one transaction: lock the
meta row, `DELETE` every document and chunk (not `TRUNCATE`, which would
block readers), binary `COPY` of the new rows, then the new identity and
`generation + 1`, so readers keep the previous generation until it
commits. It and a fresh store's reset run without a statement timeout,
since a cold build's `COPY` or emptying a large store may take minutes;
the lock timeout stays. Rows are checked before any transaction
(`stores/_postgres_rows.py`), as they will actually be sent: an unknown
store dimension, another dimension, a non-finite value, metadata that is
not JSON (`NaN` and infinity included), a `NUL` character or lone
surrogate in any string, or a path or folder too long to index raise
`ValueError` and change nothing, so the reconciler keeps the old rows
(SQLite would store some of these). A one-shot generation is validated before
the write transaction into a private temporary file of normalized rows; all
document keys are copied before those rows are replayed. The application keeps
the largest document and path/token bookkeeping in memory. Scratch uses packed float32 vectors and JSON metadata in the system temporary
directory (which can be controlled by `TMPDIR`); a memory-backed directory also consumes memory.
Scratch, PostgreSQL storage and WAL are separate capacity costs. The temporary
file is closed on success or failure. The store's tables are taken as
existing only after a write publishes, so a conflict that rolled back the
first write's `CREATE` leaves the next write to create them again. A connection lost
during `COMMIT` (no reply, or class `08`) raises *unavailable* with
`reason=commit_unknown`, never a result, and the store then reads the
database as it is: a fresh store's pending reset is dropped, so a first
write that landed is never reset again, and a generation of another
identity is adopted once the meta row shows it landed. An error PostgreSQL reports at
`COMMIT` rolled the write back and is classified as usual; the store retries no write, and the reconciler's next pass reads
the tokens and finds the commit landed or embeds again. `checkpoint()`
does nothing.

Reads are one `REPEATABLE READ`, read-only transaction each, starting from
the meta row, as streamed SQLite reads do; the query's dimension is the
one that meta row records, and a query of another dimension or not finite
is a `ValueError`. PostgreSQL computes `embedding <#> q` once and sorts by
it, then `path`, then `ordinal`; the vault process negates it as the
score, over normalised rows, so a zero vector scores `0.0` (cosine
distance, `<=>`, gives `NaN` there and is not used). A read whose
connection is lost (no SQLSTATE, class `08`, or `57P01` for a terminated
backend) is retried once on a fresh connection, since nothing is returned
until a read completes; writes never are, and neither is a pool with no
free connection (`PoolTimeout` is an `OperationalError` without a SQLSTATE
too). A predicate must not change the metadata it is given or count on
seeing a row once, since a retried read shows it the same rows again. The folder is a
`starts_with` condition; a predicate reads an ordered server-side cursor
in batches until *limit* rows pass, and only metadata reaches the vault
process. `similar_to_document` returns `[]` for a path with no rows;
otherwise it averages the source rows with `avg` in the same transaction
and normalises the mean in the vault process. Search is exact and needs
no index. The store reports `search_mode="streamed"` with no workspace,
its tables' `pg_total_relation_size` (what the schema holds now, a fresh
store's old tables included) and no resident bytes. Its `describe()`
fills `store_details` with host, port, database, schema, the PostgreSQL
and pgvector versions, whether it is a writer and whether it holds the
lease, never credentials: host, port and database are libpq's resolved
values from the open, never the DSN, and the lease is checked live
without being taken back, which only a write does, and outside the
lease's lock, so a status read never holds up a write. A schema dropped
under an open store is *not configured* for its reads and its status
alike: PostgreSQL reports a missing schema and missing tables the same
way, so a read that finds no meta row looks the schema up. What the store
relies on in PostgreSQL, pgvector and psycopg is in four references under
`docs/design/reference/`: `postgresql-connections.md`,
`postgresql-writes.md`, `pgvector-search.md` and
`postgresql-schema-and-operations.md`.

**The vault's slot (#1777).** `Vault` holds its vector store in a
`VectorStoreSlot` that opens it on first use through the backend
`EMBEDDING_STORE` names (or an injected `vector_backend`), or uses an
injected `vector_store`, which stays the caller's. With
`EMBEDDING_SEARCH=streamed` (and `EMBEDDING_SEARCH_WORKSPACE_MB`), the
SQLite store's default since #1900, it constructs the SQLite backend in
streamed mode; the numpy store refuses
`streamed` (Search memory, above). `EMBEDDING_STORE=postgres` builds the
PostgreSQL backend from `EMBEDDING_POSTGRES_DSN`, `_SCHEMA`, `_POOL_SIZE`
and `_STATEMENT_TIMEOUT_S`, and hands the slot the schema as its location;
the module is imported only then, so a missing `postgres` extra is a
`ConfigurationError` at startup, and the store searches only `streamed`
(the default when the store is postgres; an explicit `resident` is
refused, naming `streamed`). It opens with the
provider, model, variant and text format from configuration and takes
the dimension from the stored files, because `provider.dimension` is a
network probe for several providers: stored vectors stay readable with
the provider down. The writer path, which needs the provider anyway,
checks the dimension before writing; a read that finds nothing stored
installs nothing, so the writer always sets the dimension. That read's
store is kept as provisional and reused by later reads, and the slot
closes it when a sized store replaces it or the slot closes; `fresh()`
likewise closes the store it replaces, and does so before opening the
fresh one, so a numpy store's pending rows land before the rebuild's
first persist, never over it; a write through the old store then raises
(#1802). A search learns the provider's dimension
from its own query vector, at no extra call: one of another length than a
populated store's (the model changed its dimension under the same name)
rebuilds an owned store once, as a model change does, and a rebuild that
fails is raised, never retried as a closed store. A store the process
does not own, or one it was handed, is refused with
`StoreIncompatibleError` (#1904). So is a rebuild that keeps the old
dimension, and every later query while that store stays installed, with
no further rebuild: providers cache their dimension from the first call,
so a model that changed it while the process ran is rebuilt only after a
restart. The slot closes every store it opens and stops using, because a
database-backed store holds a pool (#1504), and
its location may be a directory base or a schema name. The swap holds the
slot's lock through the old store's close and the fresh open, so a read
meanwhile waits, and `embeddings_status` may see no store for that moment.
A search that took a store a first build then closes reads the store the
build installed instead of failing (`SearchManager._vector_rows`). A
closed slot opens nothing more. On an owned store, corrupt or
another identity rebuilds through `VectorBackend.open_fresh`, a corrupt
built-in store first moved aside through the backend's `quarantine`; without
ownership the store's `StoreCorruptError` or `StoreIncompatibleError`
propagates, and such a process never creates or replaces the files (a
forced rebuild raises `ReadOnlyError` before embedding); unavailable and
unsupported always propagate. `SearchManager` embeds queries itself.

An automatic or forced model or dimension transition must publish a compatible
generation before its search succeeds (#1946). `rebuild_after_fault` uses
`_full_build`'s `RebuildOutcome.published`: an authoritative empty generation
counts as success, but failed batches or an incomplete empty walk that
publish nothing raise `EmbeddingsRebuildFailedError`, a `RuntimeError`
the tool layer reports at WARNING as retry-later. The slot discards and closes that
exact owned replacement, leaving the previous stored files untouched.
Later reads reopen those files and retry the transition; they fail again
while the provider is down and recover once a compatible generation
publishes. Old incompatible vectors never answer the new provider's queries.
First builds without stored vectors still warn when all batches fail;
low-level slot callbacks may still install an empty fresh store.

**Writes (#1778).** `IndexManager` and `EmbeddingsManager` take the slot
and write the store directly; each site keeps its algorithm (convergence
diff, dirty flush, purge loops) and changes only how it mutates. A
document's rows are replaced in one `replace_document` call, so a vector
the store refuses (another dimension, a NaN) keeps the document's old rows
instead of deleting them first. A removal is `remove_document`; the
points that saved the sidecar call `checkpoint()`. The cold build stages
every row on scratch disk and publishes one generation with
`publish_generation`, which replays the stage; a streamed SQLite store
writes each document as it is replayed, and a resident store builds its
matrix from it in one copy (#1938). A forced rebuild publishes into the open store when
its identity is the provider's, so readers keep its rows meanwhile and a
rebuild that embeds nothing leaves them; a store that will not open or
holds another identity is rebuilt into a fresh one (owned) or emptied in
place first (injected). The writer never writes into a store of another
model: the reindex path writes only into an open store of the provider's
model, and a populated injected store of another identity is refused
outright.

**One reconciler (#1768).** `indexing/embedding_reconciler.py`'s
`EmbeddingReconciler` makes every write of the inline embed, the cold build,
convergence and the dirty flush. Rows come from `KeywordIndex.list_chunks`,
whose `content_hash` is each document's token; no source file is read on
these paths. Per document it does nothing (token and chunk signature equal),
re-tokens (signature equal, token moved or absent: the stored vectors are
republished, no provider call), embeds (signature differs), or removes (a
body-less document, or one the keyword index holds no rows for on a
tombstone, an exclusion or a `SourceProbe` answering *absent*, #1785; from
#1505 a tombstone for a note that is still there keeps its rows). Incremental
reconciliation can pack missing inputs across documents up to the configured batch
size (#1496); after a shared failure it retries only each affected document's
remaining inputs, preserving successful siblings. A provider exception or wrong
vector count on a partial request containing one document is not repeated. The
flush passes the paths held for retry (the writer's retry set and the
manager's retained retries) as `retrying`; each is embedded unpacked. The
inline reindex reconciles one note per pass, and purge passes only remove, so
neither packs.
`IndexManager`'s exclusion purge and reindex deletion loop delete their
keyword rows and hand the paths to the reconciler too, so every vector
write carries the token it observed. An empty cold build is published only
when the keyword index's last build completed and read every directory
(`is_build_walk_complete()`); the source walk and root check are gone
from the embedding path. The reconciler embeds before
touching the store and publishes with `replace_document` /
`remove_document` passing the token it observed, read before the
keyword-index rows (a revision the rows miss was published after that
read), so a write that crosses another writer's returns `"conflict"`; the writer's runners re-queue
conflicts with a flush and hold the paths a provider or a store write
failed for (a full disk, a lock timeout) for the next one,
outside the pending work that drain status counts. At or above `_BULK_RETOKEN` (64) re-tokens in one pass, one
`publish_generation` replaces the per-document replaces (each copies the
whole matrix), holding every row as float32, read 256 documents at a
time from a store that implements `ReadsRowsInBatches` (#1970); that publish has no
per-document token check, which one writer per store makes safe: the numpy
store's one writer per location, the PostgreSQL store's lease and row lock;
#1812 holds what more writers would need. If it fails, every
document in it keeps its rows and joins the retry set, as a failed
per-document write does. The cold build
(`rebuild`) embeds every document in batches across documents and
publishes one generation under each document's token; a failed batch
leaves its documents to the next convergence pass.

Conformance case 6 (`tests/fixtures/source_neutral_contract.py`, run by
every vector backend, #1786) drives the reconciler from a dict source with
no working tree: notes reach an in-memory keyword index as `ParsedNote`s,
and the dict answers the source probe. It pins convergence for free after
a cold build, deleted against unavailable, and #1508's out-of-order
revision replay. A writer that publishes over a newer revision conflicts,
whether that revision landed during its provider call or between its token
and keyword-index reads, and its retry lands nothing; a stale publish carries its own token, so
the next pass replaces it; a removal that races a recreate conflicts
instead of removing the new rows. Both writers read one keyword index, as
two processes over one vault's database do. A writer whose keyword index
lags the store can publish an older revision over a newer one. The
PostgreSQL store admits one writer per schema (#1504), which keeps two
writers from racing but not a writer that takes over the lease while its
keyword index lags what the previous holder published; #1812 holds the
many-writer case.

Bounds: an empty vault folder refuses removals (§ Embedding transitions
and recovery, #1505); `embeddings_status` reports the store's
search mode and measured sizes (Search memory, above); how often the full matrix is
rewritten is #1497's.

The file-backed counterpart of case 6, `tests/fixtures/vault_store_contract.py`
(#1898), runs a real `Vault` over a folder of notes on every store
(numpy, sqlite resident and streamed, PostgreSQL). A deleted note loses
its vectors, as does a newly excluded one on reindex; a forced rebuild
over an unreadable vault root keeps every vector, because the empty build
is not authoritative (#1785); a conflicting write is re-queued and lands;
and the vault closes the store it opened but leaves an injected one open
(decision 30). The dict source shows the contract holds without a working
tree; it is not a supported database-owned vault, which is #1474's.

### Embedding transitions and recovery (#1505)

Decision (decision 35): an operator who upgrades, switches embedding store
or restores from a backup pays the embedding provider only for text that
changed. The server never invents an identity it cannot read, never
destroys state to heal itself, and logs what it reused, refused and why.

**The donor (#1505).** A donor (`indexing/donor.py:Donor`) is an
existing vector store opened read-only (`owns_files=False`); it is never
written, leased, renamed or deleted. `Donor.open` returns the donor or a
`DonorRefused(source, reason, detail)`, `source` being `<backend>:<location>`
(a base path or a schema name, never a DSN) and `detail` one sentence for a
person, such as the recorded and the configured identity. A store holding
no vectors is refused first, as `empty`: a missing location opens as an
empty store under whatever identity it is asked for, which it never
recorded. Otherwise each store reports the identity it recorded
(`NumpySidecarStore.recorded_identity`, reading a released sidecar's
`index_metadata` with `stores/numpy_sidecar.py:_check_identity`'s defaults
for fields releases before them lacked: variant `""`, text format `v1`;
SQLite and PostgreSQL always record one), and the donor is eligible only
when it equals the configured one under `stores/_identity.py:served_identity`.
An identity is *missing*, and never matches, when there is no
`index_metadata` at all (the bare list) or it names no dimension above 0; a
partial v3.x/v4.x `index_metadata` is known. Metadata naming no provider or
model is refused as another identity by the store's own check; no release
wrote it (every one since `index_metadata` appeared names both). Each
refusal is logged once, `embeddings_donor_refused source=%s reason=%s`
(`empty`, `identity_unknown`, `identity_differs`, `corrupt`, `unavailable`,
`unsupported`, `not_configured`), and the build proceeds without it.
Matching is per chunk and by path: the key is the embedding input rebuilt
from the donor row's metadata by
`indexing/embedding_reconciler.py:stored_inputs`, the function a store's
own rows are reused through (#1795), so a donor hit and an own-store hit
are one rule, and a row #1795 would not reuse is not donated. A donor
vector is copied only when its length is the identity's dimension, every
element is finite and its norm is non-zero; otherwise it is a miss,
counted as a refused row. A read that fails once the donor is open
(`StoreUnavailableError` from `vectors_for`) fails the build, which then
publishes nothing, rather than paying to re-embed the rest.

**A full build with a donor (#1505).** Only the path that
publishes a whole generation consults a donor:
`EmbeddingReconciler.rebuild(store, identity, *, donor=None, reuse_own=False)`,
reached through `EmbeddingsManager.build_embeddings` on a cold build or
`force` (a rebuild after a model change, an import). For each chunk it
looks in the destination's own rows when the caller asks (`reuse_own`, as
an import does, so a repeated import embeds nothing), then in the donor;
a found vector of another length than a known dimension is a miss. Hits
are copied, misses go to the provider once per input and document, and
the rows are laid out in chunk order. `force` without `reuse_own` keeps
re-embedding every chunk, so the `build_embeddings` tool's meaning does
not change. The generation is published once, at the end, so a build
that dies before then publishes nothing. A provider batch that fails
keeps today's behaviour (#649: skipped, published without, retried later)
only when the destination holds no rows; a build that would replace a
populated store publishes nothing unless every batch succeeded, logged
`build_embeddings_not_published reason=batch_failed failed_batches=%d`,
so a failed rebuild or import never shrinks a working store;
`build_embeddings` then raises `EmbeddingsNotPublishedError`, which the
`build_embeddings` tool reports as a server-side failure at WARNING ("the
existing embeddings were kept unchanged; retry later") and the `index`
command as an error with exit status 1, instead of a quiet
`chunks_embedded: 0`. The result is
a `RebuildOutcome` (embedded, reused, attempted, published, failed
batches); `build_embeddings_saved chunks=%d reused=%d` reports a published
build, and a donor build also logs
`embeddings_donor_used source=%s reused=%d embedded=%d refused_rows=%d published=%s`,
`reused` counting donor hits.

**The released-sidecar upgrade (#1505).** v5.0.0 and
v5.1.0 write `{base}.json` (`rows` plus `index_metadata`: provider,
model, provider variant, dimension, embed text format; no
`format_version`) and `{base}.npy`; the oldest layout is a bare JSON list
with no identity. v5.1.0 defaults `{base}` to `{index name}-embeddings` beside
`INDEX_PATH` (`index-db-embeddings` for `index.db`; Constructor defaults,
above); v5.0.0 persists only with `EMBEDDINGS_PATH`. The numpy store
writes `{base}.v2.json` and `{base}.v2.m<N>.npy`, and its sweep
(`stores/numpy_sidecar.py:_sweep`) removes only its own `.v2.m*.npy`
matrices; the SQLite store keeps `{base}.sqlite3`. No code writes, renames
or deletes `{base}.json`, `{base}.npy` or an edge build's
`{base}.m<N>.npy`. Either built-in store upgrades the same way
(`EmbeddingsManager._upgrade_donor`): when a full build is not
forced, the configured numpy or SQLite store holds no vectors, the keyword
index holds chunks, and `{base}.json` exists (a released sidecar or an edge
build's `format_version: 2` file), it is opened as a donor through
`NumpySidecarBackend(legacy_only=True)` for that build, logged
`embeddings_upgrade_started donor=%s store=%s`, so unchanged chunks cost no
provider call; a bare list is refused as `identity_unknown` and a sidecar
of another model as `identity_differs`, and the build embeds everything.
The automatic path reads only `{base}.json`, never a `{base}.v2.json` or a
`{base}.sqlite3` (choice C: switching between stores is the explicit
import below), and never under `force`. The boot reindex never writes into
a store that was never built: when it purges newly excluded notes, a store
it opened for that and found empty is not handed to the per-note loop
(`IndexManager._purge_stale_excluded`), so a note edited offline is left
to the build and the build stays a cold, upgrading one. Until that build publishes, the new
store holds nothing, so stopping, crashing or rolling back to 5.1 leaves the
sidecar as 5.1 wrote it, and the next start retries (rollback before
activation). The cost is paid once: the donor and the new store are both
resident during the build, about twice the vectors in memory, and a reader
process that opens before the writer's first start on the new version sees
an empty store until the upgrade publishes (both documented in
`docs/use/embedding-state.md`).
After activation, 5.1 reads its untouched, now stale sidecar and
re-embeds only the notes changed since (downgrade after activation: the
expected outcome, not a guarantee). Each start that finds the configured
store active and `{base}.json` or `{base}.npy` present logs at INFO
`embeddings_legacy_sidecar_unused path=%s bytes=%d`, `bytes` counting
`{base}.json`, `{base}.npy` and any edge-build `{base}.m<N>.npy`, from a
writer's open only, numpy or SQLite (`stores/_legacy.py:report_unused_sidecar`); the user docs say
when deleting them is safe. Until then the vectors exist twice, about
`4 × chunks × dimensions` bytes each.

**The explicit import (#1505).** `markdown-vault-mcp embeddings
import --from numpy|sqlite|postgres [--from-path BASE] [--from-schema
SCHEMA] [--from-dsn-env VAR] [--dry-run]` (`cli.py`, a Typer group;
`managers/embedding_import.py`) imports into the configured store from
another one, and is the explicit switch of choice C. The command calls the
library's public `import_embeddings()` (#3200).

- **Its own vault.** The function builds the vault it imports into and closes
  it; it is not an operation of an open `Vault`. It writes the store on the
  caller's thread, which is safe only while nothing else writes (the storage
  north star's "Writers"), and the writer locks keep out another process, not
  a second vault in this one. It takes what that vault is built from,
  `chunk_strategy` included: the index it brings up to date is the caller's,
  and another strategy would leave it with chunks of two kinds. An index
  another process writes is refused as `busy`, like the store.
- **Source.** A numpy or SQLite source is found at `--from-path`, default
  the configured embeddings base (none with a PostgreSQL store configured,
  so it must be named). At a numpy base the donor is the numpy store when
  `{base}.v2.json` exists, else the released or edge-build `{base}.json`
  through `NumpySidecarBackend(legacy_only=True)`. The command reads a
  PostgreSQL source's DSN from the environment variable `--from-dsn-env`
  names (default: the configured DSN), never from the command line, and
  passes it as `EmbeddingSource.dsn`; the library reads no environment. An unset
  variable is passed as a blank DSN, which is refused rather than taken for
  the configured one. A DSN never reaches output, a `repr` or a log; its backend is built like the configured one
  (`vault._postgres_backend`). A source is named `<backend>:<location>`.
- **Same store.** Source and destination are compared by backend and
  resolved location (a released sidecar is not the numpy store at the same
  base); PostgreSQL by the host, port and database of the DSN, and the
  schema.
- **Order.** Refusals that write nothing come first: no provider, a
  destination kept in memory, the same store (built-in stores compared by
  their writer lock's path, so `emb`, `emb.npy` and `emb.sqlite3` are one
  base, #819). A built-in destination's writer lock (`stores/_writer_lock.py`)
  is then taken for the whole import, so a running server refuses
  it before anything is written (building the vault opens `index.db`), and
  the source is opened as a donor, refusing an unknown or other identity, an
  empty or an unreadable source. The keyword index is brought up to date
  (`build_index`, `reindex`) inside `EmbeddingsManager.vectors_deferred()`, so no vector store is opened,
  embedded into or purged (`store_for_purge` returns `None`); a vault that
  then holds no chunks, or whose folder that update found empty
  (`IndexManager.vault_root_empty`: the index kept its notes), is
  refused (`vault_empty`), so a missing folder never empties a store or
  imports against notes that are not there. Last the destination opens for writing
  (`EmbeddingsManager.import_from` through `rebuild_target`), where a
  PostgreSQL destination's lease refuses. One full build, shared with the
  cold build (`_full_build`), copies each chunk from the destination's own
  rows, then the donor (`reuse_own=True`, so a repeat embeds nothing),
  embeds the rest and publishes one generation, which replaces a populated
  destination atomically under the rule above (a failed batch over a
  populated destination publishes nothing and exits 1; a source read that
  fails mid-build is reported as the source's, `source_unavailable`).
- **Dry run.** `--dry-run` builds a scratch keyword index in memory, opens
  the configured store read-only (its location pinned from the settings)
  and takes no lock, so it runs while a server writes; it counts with
  `EmbeddingReconciler.preview` (the build's own split, no provider call)
  and writes nothing: no store, lock, `index.db` or state file. A SQLite
  source still gets the `-wal`/`-shm` files SQLite gives any reader.
  A destination that will not open or holds another identity counts as
  holding nothing to reuse.
- **Output.** `Imported from S into D: N chunks, R reused, E embedded.` or
  `Would import … R reusable, E to embed. Nothing was written.`, each with
  `, F source rows refused` when the donor skipped broken vectors, and a
  line naming failed provider batches when an empty destination was
  published without them (#649); an import that published nothing (every
  chunk to embed failed) exits 1. Logged `embeddings_import_started`,
  `embeddings_import_previewed` or `embeddings_import_completed` (with
  `refused_rows` and `failed_batches`), beside the build's
  `embeddings_donor_used`.
- **Refusals.** `EmbeddingImportRefused` says what is wrong and carries a
  `reason`; the command adds the option, variable or command that fixes it
  (`cli._IMPORT_REMEDIES`), prints one `ERROR:` line and exits with status 1.
  The library logs each once at WARNING `embeddings_import_refused
  reason=%s`: `no_provider`, `in_memory`, `same_store`, `busy` ("stop the
  server first"), `vault_empty`, `no_source_path`, `no_source_schema`,
  `no_source_dsn` (an unset or blank variable), `source_not_configured` (a missing
  extra, a missing DSN, or a database without the store's prerequisites),
  `source_empty`, `identity_unknown`, `identity_differs`, `source_corrupt`,
  `source_unavailable`, `source_unsupported`. `index` and `reindex` report a
  busy store the same way. Two DSNs are the same server when their host,
  port and database agree as written: `localhost` and `127.0.0.1` are not
  recognised as one, and importing a store into itself only republishes it.
- **Generated reference.** The template's CLI reference generator lists top-level
  commands only, so `docs/use/embeddings.md` documents the options until
  fastmcp-server-template#823.

**Recovery (#1505).**
- A tombstoned note (any skip category: a YAML error, missing required
  frontmatter, invalid UTF-8, a parser fault) keeps its rows:
  `EmbeddingReconciler._remove_unbacked` removes on an exclusion, keeps on a
  tombstone without asking the source (DEBUG `embedding_reconcile_kept
  site=%s path=%s reason=tombstoned`), and otherwise asks the source probe
  as before. Once the note is fixed, convergence re-tokens or partly embeds
  it, so only chunks whose input changed reach the provider (a changed
  title changes every chunk's input). A deleted, renamed or newly excluded
  note leaves the tracker's skip registry without a `deleted` event, so
  `IndexManager._sync_tombstones` returns the tombstones it drops and
  `reindex` reconciles them in the open store at once (no tombstone, so the
  probe answers *absent* or the exclusion removes); a store not yet open
  drops them at the next full converge. A full build (forced, a model change, an import)
  publishes only the notes the keyword index holds, so a note broken then
  drops out and is embedded again once fixed. Kept rows never reach a
  result: search did not filter them before #1505, and
  `SearchManager._adapt_semantic_rows`, which semantic, hybrid and
  `get_similar` share, now drops every vector row whose path is not in
  `documents_live`, after the candidate cap, which is not widened for it.
  The same filter covers a keyword-index gap.
- A vault root that exists but holds no entries at all
  (`source_probe.holds_entries`), while the keyword index holds documents
  (tombstones counted), is *unavailable* for that pass, logged WARNING
  `vault_root_empty_removals_refused indexed=%d`
  (`IndexManager._refuse_empty_root`): an unmounted volume's mount point and
  a bind mount Docker created empty look like that. A `reindex` returns a
  zero result before its deletion loop, tracker update and tombstone sync;
  a non-forced `build_index` (also what a settings change runs) returns zero
  `IndexStats` and leaves the tracker and tombstones alone, so the notes
  read as unchanged when the volume returns. A refusal says so:
  `ReindexResult.vault_root_empty` and `IndexStats.vault_root_empty` are
  set, the `reindex` tool raises a WARNING `ToolError` (the request was
  fine; tell the user), and the `reindex` and `index` commands exit 1 naming
  `index --force` as the deliberate path.
  Writes (`DocumentManager` and `ArtifactStore` `_check_writable`, through
  `source_probe.require_vault_root`) are refused with
  `VaultUnavailableError`, a WARNING `ToolError` telling the model to tell
  the user, while the folder is empty and the index holds notes: one note
  or attachment written there would make the next pass read a vault whose
  notes were all deleted, while a new vault (an empty index) still takes its
  first note. For the vectors, under the same empty root, `FileSourceProbe`
  answers *unavailable*, which covers a lost `index.db` beside
  an empty folder. A folder holding anything (an `.obsidian/`, an excluded
  file) is a vault whose notes are gone, so its removals and an exclusion
  covering every note proceed as before. The deliberate "I emptied it" is
  `index --force`, which wipes the keyword index and rebuilds the
  embeddings with `force`, publishing the authoritative empty generation;
  `reindex --force` empties only the keyword index and leaves the vectors
  to the probe, which keeps them under an empty root. Deleting the last
  notes through the server leaves their vectors stored, never searched,
  until a note is added or `index --force` runs, since an empty root cannot
  tell that deletion from an unmounted volume (#1791).
- An owned corrupt numpy or SQLite store is renamed with the suffix
  `.corrupt-<YYYYMMDDTHHMMSSZ>`, every file including `-wal` and `-shm`,
  logged WARNING `vector_store_moved_aside location=%s reason=%s
  paths=%s` (`reason=corrupt`), before its rebuild. `VectorStoreSlot` does
  it, the one place both rebuild routes meet a store that fails its open as
  corrupt: the automatic rebuild of a store that will not open (`get` with a
  rebuild) and a full build's `rebuild_target` (`build_embeddings(force=True)`,
  an import).
- A store that opened and finds its damage later takes the same route
  (#1881). A SQLite store's open reads every chunk row but not every page,
  and a streamed store keeps no rows resident, so the damage can first show
  at a read, or not until a rebuild writes into the damaged pages.
  `VectorStoreSlot.condemn(store)` handles it, on the writer thread, which
  alone closes an installed store (#559). Only while that store is still
  the installed one, it holds the recovery lock, the slot's lock and a
  writer-lock share from the close through the rename, so no thread reopens
  the damaged files in between and no other process takes them. The rename
  logs WARNING `vector_store_moved_aside` (`reason=corrupt`) as for a failed
  open, and `condemn` adds INFO `vector_store_condemned location=%s
  reason=damaged_after_open`. The store is the evidence here, so it is not
  reopened as `_recover_corrupt` does: a damaged SQLite store still opens.
  One that another thread already replaced is left alone, and a slot that
  cannot rename files (injected, not owned, in memory, or PostgreSQL, which
  has no `quarantine`) condemns nothing. Three paths reach it:
  - A search read (`SearchManager._vector_rows`) that raises
    `StoreCorruptError` sends the store to `rebuilt_after_read`. The search
    thread only marks the store suspect and runs the usual rebuild after a
    fault; on the writer thread, `rebuild_after_fault` first calls
    `condemn_suspect()` and then cold-builds a fresh store. The rebuilt
    store gets one more read. Only a streamed store's search reads the
    database: a resident SQLite store serves searches from memory, so its
    damage after open is found by a full rebuild, an import or a restart.
  - A full build's `rebuild_target` calls the installed store's `verify()`
    before publishing into it. The SQLite store re-reads every chunk and
    document row and runs `PRAGMA quick_check`, through a read-only
    connection of its own, because its own connection may still cache
    clean copies of damaged pages. A damaged store is condemned and the
    rebuild starts from a fresh one. The numpy store has no `verify`,
    because its open reads everything.

  - A writer reconciliation that encounters corruption marks the store suspect
    and rebuilds it in the same job after keyword work finishes. This includes
    the stale or excluded vector purge during `build_index`. SQLite classifies
    corruption in write transactions as well as reads. Recovery runs inline;
    after condemnation a provider batch failure fails the job and directs
    the operator to retry `build_embeddings` or, when a failed full build left
    the tool gated on a queryable index, to restart (#1976). Recovery puts
    every note in the embedding retry set before it starts, so a failure at
    any step keeps them, because the cold build does not say which notes it
    lacks: the next flush reconciles them (a complete note
    costs no provider call) and `build_embeddings` finishes the rest. They
    are not pending work and queue no flush, so no retry loop runs while the
    provider is down. An ordinary cold build retains its existing failure
    behavior.

  A slot that cannot condemn preserves per-document handling of write errors;
  corruption found in a read still raises `StoreCorruptError`. A job that
  cannot recover corruption follows the existing job failure logging.
- As a fallback, the SQLite store's first write after
  `open_fresh` moves aside the same way (`reason=unusable`) a file that is
  not a vector store or whose pages are damaged, damage the open did not
  see: a damaged store whose identity still reads is refused as another
  model and reaches `open_fresh` through `rebuild_target`. Each
  backend's `quarantine` (`stores/_quarantine.py:move_aside`) holds the
  writer lock and lists the files under it; every file of one store takes
  the same suffix, with `-2`, `-3` and so on when any name is taken, so
  two corruptions in one second keep both copies. The released
  `{base}.json`/`.npy` and the `{base}.lock` are never renamed. A refused
  rename undoes the renames already made and raises *unavailable*: a
  corrupt store that cannot be moved is never rebuilt over. A process that
  does not own the files renames nothing and raises `StoreCorruptError`.
  Threads of one process meet the same corrupt store at startup (a search
  and the writer, say), and the writer lock is shared within a process, so
  the slot takes its own recovery lock and opens the store again under it
  before renaming: a failure seen before another thread moved the files
  aside returns the store that thread left, renaming nothing. The lock is
  never held across the rebuild, which may wait on the writer thread. Every
  automatic rebuild, the writer's `_open_store` and a search's recovery job
  (`BuildEmbeddings(after_fault=True)`, on the writer thread), runs
  `EmbeddingsManager.rebuild_after_fault`, which opens the store again to
  tell the faults apart: another identity is rebuilt with `force`, and a
  corrupt store moved aside reopens empty and takes the ordinary cold build,
  where a compatible released sidecar donates, so unchanged notes cost no
  provider call. A user's forced rebuild and a store of another identity
  still re-embed everything, as `force` promises. A store whose damage
  shows only after it opened (a SQLite page a streamed read meets) is not
  moved aside (#1881). The server never deletes
  a `.corrupt-*` file; the operator may. A PostgreSQL store keeps
  dropping and recreating its own damaged tables without `CASCADE`.
- Permission errors, a full disk and an unavailable PostgreSQL stay typed
  *unavailable* outcomes: no rebuild, removal or rename.
- Closing the keyword index (`FTSIndex.close`, which `Vault.close` ends
  with) runs `wal_checkpoint(TRUNCATE)` first, so a stopped server's
  `index.db` is complete by itself. SQLite folds the WAL on the last close
  only, and a reader process still holding the file would otherwise leave
  commits in `index.db-wal` (the backup steps in
  `docs/use/embedding-state.md` rely on it). The checkpoint runs with
  `busy_timeout = 0` and never fails the close: an error logs WARNING
  `fts_index_checkpoint_failed path=%s err=%s`, and frames a reader on an
  older snapshot still needs stay in the WAL, logged WARNING
  `fts_index_checkpoint_incomplete path=%s frames=%d checkpointed=%d`, for
  the next writer to fold in. A read-only or in-memory index skips it.
  `FTSIndex.checkpoint()`, the lifecycle method, still waits and raises.

Out of scope: reusing vectors for a renamed note (matching is by path);
changing the default built-in store (#1900, § The default embedding store); quarantining damaged
PostgreSQL tables; #1476's content-history recovery; a memory bound below
one matrix on a resident store's generation publish, since that matrix is
what the store serves (#1938 measures it; a streamed SQLite or PostgreSQL
publish streams).

### Measuring the operating envelope (#1506)

The numbers proposed on #1506 (the comment on #1506 has the table) are tested
against the assembled server, not a search-only prototype. `scripts/envelope/`
is the maintainer tool that measures it (#1895). It is not a test or a CI job,
and it measures without judging. [operating-envelope.md](operating-envelope.md)
records #1899's runs and sets each proposed number beside the measurements.

Run it from the repository root on Linux:

```bash
uv run --extra postgres python -m scripts.envelope --size deployed \
    --backends numpy,sqlite,postgres --out DIR
```

Without `--backends` it measures `numpy` and `sqlite`; PostgreSQL is
opt-in, since it writes a whole vault into the database it is given.
`--size growth` is ten times the deployed size and needs a few GB in `DIR`;
`--notes N` sets the vault size directly. It writes
`DIR/<git sha>[-dirty]-<size>-<UTC time>.json` and prints the tables.

The harness is strict-typed. Gate 3 (`uv run mypy src/ packages/ tests/`) checks it
through the tests' imports; on its own, check it as a package with
`uv run mypy -p scripts.envelope`. The installed library exposes its
annotations through its `py.typed` marker (#1911).

**Inputs.** A seeded synthetic vault (`synth.generate_vault`): notes of six
H2 sections in a 1,000-word vocabulary, one folder in ten holding the notes
filtered search restricts to. The indexer makes seven chunks of each note
(`synth.CHUNKS_PER_NOTE`, checked by a test), so the deployed size, about
22,764 chunks (#1501), is about 3,252 notes; the report records the chunk
count the indexer actually made. Vectors come from `synth.StandInProvider`:
1,024-wide like the deployed model's, seeded from each text's SHA-256,
normalized float32, with no network calls; it counts the texts it embeds and
the calls, without keeping the texts, so it does not grow the process.
`--batch-size` sets the texts per provider call to keep the build short; it is
not a measured figure.

**Process.** Each backend (`numpy` resident, `sqlite` and `postgres`
streamed) gets its own copy of the vault, and each phase runs in a fresh process
(`scripts/envelope/worker.py`), so a reading never includes a previous
phase's leftovers.

**Metrics.**

- *Memory apart from page cache.* Process memory is `Pss_Anon + Pss_Shmem`
  from `/proc/<pid>/smaps_rollup`. Mapped files (`Pss_File`) are reported
  apart; they are mostly shared libraries, since the index and store are
  read, not mapped. The index's and store's own pages in page cache after
  the warm searches come from `fincore` (absent without it) in a column of
  their own. *What semantic search adds*
  is a peak minus a peak in one process: the vault answers 20 keyword
  searches with the vector store still closed (the table says whether it
  was, and marks the figures invalid when it was not), then warm searches of
  every kind; peaks are sampled every 10 ms from
  `/proc/self/status`. It is reported as anonymous (`RssAnon + RssShmem`) and
  as total resident (`VmRSS`); #1502's figures, the budget's source, were
  sampled process RSS.
- *Build peak.* The build phase samples the same two figures the same way,
  from before the vault opens until it has closed, so reading every note and
  its metadata (`build_index`'s scan) and holding the texts to embed
  (`build_embeddings`) are in it (#1898). It is the whole process's peak,
  interpreter and libraries included, not an "adds" figure, and like every
  sampled peak it can miss a spike shorter than the 10 ms interval. The
  report's Build table gives it beside the build's seconds, which are timed
  with the sampler running, and the texts embedded.
- *Status beside the measurements.* After the warm searches, the memory
  phase records what `embeddings_status` reports (`search_mode`,
  `stored_bytes`, `resident_vector_bytes`, `search_workspace_bytes`) and
  measures the store's size at the same moment. The report sets each figure
  beside the one it should match or bound, so #1899 can check the status
  report against the measurements.
  - A local store is measured by all its files, the writer lock left out.
    SQLite's status counts the database with its `-wal` and `-shm`, and
    numpy's counts the commit file and the current matrix. An unswept older
    numpy matrix or temporary file is in the measurement and not in the
    status by design, so a numpy measurement above the status is leftover
    files, not a miscount.
  - PostgreSQL's store is measured as every relation in its schema, tables,
    indexes and TOAST, by the same `pg_total_relation_size` its status uses.
    A match there shows only that the status counts every relation.
  - The memory semantic search adds bounds the resident vectors for a
    resident store, and the configured search workspace for a streamed one.
    PostgreSQL scores in the server, so the process should add little.
  - A status read that fails is recorded by its exception's type, and the
    phase's other figures are kept.
- *Warm latency.* p50 and p95 per kind after discarded warm-up calls:
  semantic, hybrid, filtered (semantic in the filter folder) and similar
  notes.
- *Cold latency.* A fresh process per kind fsyncs the index and store files,
  drops their clean pages with `posix_fadvise(POSIX_FADV_DONTNEED)` (no
  privileges needed) and times its first search. util-linux `fincore`, when
  installed, confirms the files left page cache, per kind; otherwise the
  report says `unconfirmed`. SQLite's `-shm` file is mapped into the process,
  so it is left out of the check. The cold process builds the index before
  evicting, so SQLite's own in-process cache keeps the few pages that
  warm-start check read. On tmpfs or ramfs the pages cannot leave memory, so the
  harness warns that cold latency is not cold there.
- *Bytes per edit.* Single-note edits through the server's path: the
  writer facet's `write`, then waiting for the index writer to drain, which
  re-indexes and re-embeds the note. Per edit: `wchar` from `/proc/self/io`
  (bytes passed to write calls, including SQLite's WAL; `write_bytes` lags
  without an fsync), the growth of the store's files, the texts embedded,
  and the note's whole vector size beside them.
- *Restart.* A fresh process boots as the server does (`domain.py`):
  `build_index`, the boot `reindex` that picks up changes made while it was
  down, then `build_embeddings`. The figure is the process's age, from
  `/proc/self/stat`, when its first semantic search returns, so teardown is
  left out; the spawn-to-exit wall time is kept beside it. The texts
  embedded besides the query should be none.
- *Recovery.* An edit run records each finished edit and kills itself with
  SIGKILL once the given number have finished and the next note is written,
  while the index writer's work on it is still queued or running. A restart
  follows. The finished edits were embedded before the kill, so a clean
  restart embeds only the edit in progress's rewritten section; the
  allowance is what one edit was measured to embed in the edits phase. The
  report gives the texts embedded, the excess over the allowance, and
  whether a corrupt store was moved aside on either restart. A kill after
  another number of edits than asked, such as by the OOM killer, fails the
  run.
- *Partial results.* Each backend's figures are written to
  `partial.json` in its work folder as each phase finishes, so a late
  failure keeps the earlier hours of work.
- *Bounds.* Each phase has a timeout (`--phase-timeout`) and each edit's
  wait for the index writer another (`--drain-timeout`), so a stuck writer
  fails the run instead of hanging it.
- *PostgreSQL.* The database comes from where the test suite's does
  (`tests/fixtures/postgres.py`): `MVM_TEST_POSTGRES_DSN`, or else a
  throwaway `pgvector/pgvector` container the harness starts and removes
  (`MVM_TEST_POSTGRES_IMAGE` picks the image); nothing else is reached. The
  vectors go in a schema of the harness's own (`mvm_envelope_` and a random
  suffix), dropped at the end, also on SIGTERM; the database opens only when
  the PostgreSQL backend's turn comes. Only PostgreSQL workers get the
  connection string, through a variable of the harness's own in their
  environment (no worker inherits `MVM_TEST_POSTGRES_DSN`), never argv or
  the JSON; error output and results have connection strings replaced, and
  the JSON and tables name the database by its source. Process memory
  excludes the service. Reported apart: the service's memory at rest after
  the warm searches (a throwaway container's, one `docker stats` reading:
  on cgroup v2 that includes shared buffers and active page cache, and
  leaves out inactive page cache only); the database's and schema's sizes
  after the edits; the server and pgvector versions; and the WAL each edit
  wrote, from the difference of two `pg_current_wal_lsn()` positions, which
  is cluster-wide. PostgreSQL writes no local store files, so its store
  growth is left blank, and its `wchar` counts the local index only: libpq
  sends with `send(2)`, which `wchar` leaves out. Before each cold search a
  throwaway container restarts, dropping its buffers but not the host's page
  cache; a given database is not restarted, and the report says so.
- *Environment.* The git commit and whether tracked files differ from it,
  the Python, SQLite, numpy and psycopg versions, the CPU, memory, kernel
  and the work folder's filesystem type. Result files are named by commit,
  size and UTC time, so reruns never overwrite one another.

### The default embedding store (#1900)

Decision (decision 37): with no `EMBEDDING_STORE` set, the vectors live in
the SQLite store, and with no `EMBEDDING_SEARCH` set each store searches in
its own mode: streamed for SQLite and PostgreSQL, resident for numpy
(`VaultSettings.effective_embedding_search`). `ProjectConfig`
resolves an unset mode at construction by asking it; the library resolves an
unset `VaultSettings.embedding_search` (`""`) where it builds the backend, so
`embedding_store="numpy"` alone still works and
`embedding_store="postgres"` no longer needs `streamed` spelled out. A store
held in memory, with no index or embeddings path, is resident whatever the
mode, as before.

The choice follows #1899's measurements
([operating-envelope.md](operating-envelope.md)). Against numpy, the streamed
SQLite store:

- writes about 0.27 MB per one-note edit (the note's pages and the keyword
  index) where numpy rewrites its whole store, 106 MB deployed and 1.06 GB
  at growth;
- adds 20–25 MB to the process for searching, where numpy adds 165–205 MB
  deployed and about 2.1 GB at growth, about twice its vector matrix
  (1.25 GB at growth since #1936 removed a copy of the matrix at open);
- pays in latency: semantic p95 is 140–159 ms deployed against numpy's
  39–45 ms, and 1.0 s at growth against 0.08–0.11 s; similar-note search at
  growth is 1.06 s.

An operator who wants resident speed sets `EMBEDDING_SEARCH=resident`
(SQLite, resident memory, per-note writes) or `EMBEDDING_STORE=numpy`. None
of the numbers proposed on #1506 is adopted as a budget: the measured
envelope is the documented capacity, and #1901 writes it up for operators.

**Upgrading.** A 5.x install that set no store starts with an empty SQLite
store, and the released-sidecar upgrade (§ Embedding transitions and
recovery) copies every vector whose note is unchanged into it, with no
provider call. The 5.x `{base}.json` and `{base}.npy` are left in place, so
they take disk until the operator removes them. A store only an edge build
wrote (`{base}.v2.json` with no released sidecar beside it) is not read
automatically, since moving between stores is the explicit `embeddings
import`; such an install embeds once.
`tests/test_embeddings_upgrade.py::test_a_v5_1_install_upgrades_onto_the_default_store_for_free`
pins the free upgrade through the defaults.

**Compatibility with v5.1.0.** The default change asks nothing of an
operator: the upgrade is automatic, and an explicit `EMBEDDING_STORE=numpy`
keeps the numpy layout. `EMBEDDING_STORE`, `EMBEDDING_SEARCH` and
`VaultSettings.embedding_store` are not in v5.1.0, so changing their
defaults breaks no released surface and carries no `!`. The package's
release kind is not decided here: knope cuts it from the commits, and
library changes already on the trunk since v5.1.0 carry `!`.

### Deferred query-time recomputation (#1368)

[#1368](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1368) records
LEANN as a technique to revisit, not planned implementation. The
[external reference](reference/leann.md) explains how it trades stored
embeddings for graph-guided recomputation. It is not a drop-in replacement
for the exact scans described above.

Revisit only when all three conditions hold:

1. A graph-based approximate-nearest-neighbor (ANN) backend has already been
   adopted behind the embedding-store contract.
2. A single vault's vector storage is roughly 1 GiB or more, evaluated against
   the host's memory budget, or indexing a larger non-vault corpus is proposed.
   For float32 vectors, use `4 × chunks × dimensions` bytes, not a fixed
   chunk count: 1 GiB is about 350k chunks at 768 dimensions or 262k at 1024.
3. Query latency with recomputation has been measured on the actual deployment,
   including its encoder, batching and provider round trips, rather than
   inferred from the paper's hardware.

The historical numpy sidecar threshold does not make stored bytes equivalent
to resident memory: SQLite is now streamed by default, and
`embeddings_status` reports `stored_bytes` and `resident_vector_bytes`
separately. First assess the existing stores against the
[measured operating envelope](operating-envelope.md). The current mitigation
is bounded-memory streaming, not an ANN index; float16/int8 are not implemented
and would require a recall decision (decision 33 below). No new backend,
telemetry or benchmark is implied by recording these criteria.

### `providers.py`: Embedding Providers

Copied from ifcraftcorpus, adapted:
- Rename env var prefix `IFCRAFTCORPUS_` to `MARKDOWN_VAULT_MCP_`
- Fix any hardcoded package imports
- Keep the same provider ABC and implementations (Ollama, OpenAI,
  SentenceTransformers)

**Unified wire protocol (#916)**: all API providers embed through one
shared OpenAI-compatible transport built on the official ``openai`` SDK
(``_OpenAICompatEmbeddings``). ``OpenAIProvider`` passes its configured
base URL and key straight through; ``OllamaProvider`` is a preset over the
same client (``base_url = {OLLAMA_HOST}/v1``, placeholder key). The
user-facing config surface (``EMBEDDING_PROVIDER=ollama``, ``OLLAMA_HOST``,
``OLLAMA_MODEL``, ``OLLAMA_CPU_ONLY``, reachability auto-detect) is
unchanged — provider names are the contract, the wire protocol is an
implementation detail. Three Ollama capabilities have no OpenAI-API
equivalent and stay on the native REST API: CPU-only inference
(``options.num_gpu`` via ``/api/embed``, taken when ``cpu_only`` is set),
the ``/api/show`` context-length probe, and the ``/api/tags`` reachability
probe in ``get_embedding_provider``. ``fastembed`` (in-process, non-API)
is unaffected.

**Response order (#2050)**: the transport returns vectors in input order by
sorting ``response.data`` on each item's ``index``, and reads a missing
``index`` as 0, the meaning proto3 JSON gives an omitted integer. Gemini's
compatibility endpoint leaves ``index`` out of the first item of a batch;
the SDK builds responses without validation and reads it as ``None``, and
comparing ``None`` with the next item's ``1`` failed every batch of two or
more. Two items that resolve to the same index (two without one, or one
without and one with 0) raise ``RuntimeError`` rather than pair a vector with
the wrong input; a response with no ``index`` at all keeps its order. The
evidence is in
[OpenAI-compatible embedding responses](reference/openai-compatible-embeddings.md).

**Voyage preset**: ``VoyageProvider`` is a third preset over the same
transport, with ``base_url`` pinned to ``https://api.voyageai.com/v1`` and
its own ``VOYAGE_API_KEY`` / ``MARKDOWN_VAULT_MCP_VOYAGE_MODEL`` surface
(default ``voyage-4``, the balanced member of the family; the voyage-4 and
voyage-3.5 families accept 32k tokens, ``voyage-law-2`` 16k). Voyage rejects
OpenAI fields it does not implement — ``dimensions`` and ``user`` return HTTP
400 and ``encoding_format="float"`` is refused in favour of ``base64`` — so
the transport's "send only ``model`` and ``input``, let the SDK pick the
encoding" shape is a compatibility requirement, not an accident.
``EMBEDDING_PROVIDER=openai`` with ``OPENAI_BASE_URL`` pointed at Voyage
remains wire-identical and supported; the provider name exists so the
endpoint, key variable and model default are discoverable and so the vector
sidecar records ``voyage`` as its provider identity. Unlike the other three,
``voyage`` is **not** in the auto-detect chain: a ``VOYAGE_API_KEY`` exported
for an unrelated tool must not silently take over an index and force a
re-embed.

**Asymmetric embedding (#1135)**: retrieval-tuned models treat a stored
document and a query against it differently, so the ABC has two embedding
doors — ``embed`` (documents, the indexing side) and ``embed_query`` (the
search side). Only ``embed`` is abstract; ``embed_query`` defaults to it, so a
provider whose model draws no distinction — and any subclass written before
the split — stays symmetric with nothing to implement, which is why this was
an additive ``feat`` rather than an ABC break. ``VoyageProvider`` overrides
both, sending Voyage's ``input_type`` (``"document"`` / ``"query"``) as
``extra_body`` through the shared transport, which omits the field entirely
unless a caller asks for it — OpenAI and Ollama answer unknown request fields
with the same HTTP 400 as the three above. ``SearchManager``'s query embedding
is the only query-side call site; every other embedding call is
document-side.

Typed vectors sit in a different space from the untyped ones a pre-#1135
Voyage vault holds, so the provider also reports a ``provider_variant``
token (``""`` by default, ``"input_type"`` for Voyage) that joins
``provider``/``model`` as a third identity component in the vector sidecar's
``index_metadata``. An absent key reads back as ``""``, so vaults on the other
three providers keep loading warm while an existing Voyage vault fails the
check once and takes the same ``build_embeddings(force=True)`` self-heal a
model change takes. This is the vector sidecar's own identity mechanism, not
the FTS one: ``INDEX_SEMANTICS_VERSION`` governs how a note's stored *rows*
derive from its bytes, and those are untouched here.

**Acceptance bar for named provider presets (#1134)**: a named
``EMBEDDING_PROVIDER`` value is reserved for a vendor whose API has behavior the
generic OpenAI-compatible transport cannot express. Voyage clears it on two
counts — the strict request-shape rejections above, and the query/document
``input_type`` asymmetry now implemented in ``embed``/``embed_query`` (#1135); Ollama
clears it as a local runtime with no API key, a CPU-only mode, and native
context-length and reachability probes. Every other OpenAI-compatible endpoint
(Jina, Mistral, SiliconFlow, LiteLLM, vLLM, Text Embeddings Inference, gateway
proxies) is served by ``EMBEDDING_PROVIDER=openai`` plus ``OPENAI_BASE_URL``,
documented as a recipe in the embeddings guide, and adding a preset for one buys
only discoverability at the cost of another config surface to maintain. The bar
is written down here so each "add provider X" proposal is measured against it
rather than against precedent.

A preset that does clear the bar stays a preset: a thin subclass over
``_OpenAICompatEmbeddings`` with a pinned base URL, its own key and model
variables, and a distinct ``provider_name`` for the sidecar identity — not a new
HTTP client. A new transport needs a vendor whose wire protocol is not
OpenAI-shaped at all.

### `tracker.py`: Change Detection

```python
class ChangeTracker:
    def __init__(self, state_path: Path): ...
    def detect_changes(self, source_dir: Path,
                       glob_pattern: str = "**/*.md") -> ChangeSet: ...
    def update_state(self, notes: list[ParsedNote],
                     skipped: dict[str, str] | None = None,
                     skip_reasons: dict[str, dict[str, str]] | None = None) -> None: ...
    def checkpoint_state(self, notes: list[ParsedNote],
                         skipped: dict[str, str] | None = None,
                         skip_reasons: dict[str, dict[str, str]] | None = None) -> None: ...
    def skip_reasons(self) -> dict[str, dict[str, str]]: ...
    def update_skip(self, path: str, *, content_hash: str | None = None,
                    reason: dict[str, str] | None = None,
                    known_skips: set[str] | None = None) -> None: ...
    def skipped_paths(self) -> set[str]: ...
    def reset(self) -> None: ...
```

`tracker.py` is entirely new code (no ifcraftcorpus equivalent). State file
format (version 2, #665, #775): `{"version": 2, "indexed": {"Journal/note.md":
"sha256hex", ...}, "skipped": {"CLAUDE.md": "sha256hex", ...}, "skip_reasons":
{"CLAUDE.md": {"category": "missing_frontmatter", "detail": "..."}}}` as JSON.
`skip_reasons` is a strict subset of `skipped` covering the surfaced
deterministic skips (parse / encoding / missing-frontmatter / internal-error);
a version-2 file without it loads it as empty. The legacy flat
`{"Journal/note.md": "sha256hex", ...}` format loads with every entry treated
as indexed.

`checkpoint_state` is `update_state` without the carry consumption (#1535).
`reindex` writes a snapshot every `_CHECKPOINT_INTERVAL_S` seconds during its
upsert loop and exactly one closing `update_state`; only that closing call may
consume the skipped entries `detect_changes` carried, so a checkpoint that
used `update_state` would drop every unchanged skipped file from the final
state. Snapshots are taken from the FTS index's current contents rather than
from a running tally: per-document upserts each commit, so a note already
re-indexed this pass carries its new hash and one not yet reached still
carries its old one — the snapshot is accurate by construction, and an
interrupted pass resumes at the right place instead of restarting from the
last completed pass. The scan-and-parse phase that precedes the upsert loop
is not covered; an interruption there is still redone in full.

### `server.py`: Generic MCP Server

Uses **FastMCP 4.0+** with lifespan hooks for Vault init/teardown. The external
behaviour this integration relies on is pinned in
[`reference/fastmcp-4.md`](reference/fastmcp-4.md).

FastMCP 4 clients negotiate the modern MCP 2026-07-28 protocol by default.
For `okf_verify`, the modern path is a stateless guard: the first call returns
an `InputRequiredResult`, and the repeated call validates the keyed boolean
answer before writing. A handshake-era client instead uses
`ctx.elicit(response_type=bool)`. Both paths fail closed on unsupported,
declined, cancelled, or negative input. Templated vault resources keep
FastMCP's default screening for `..` components, absolute paths, and null
bytes; they declare no exemptions because every accepted note or folder path
is vault-relative. The Vault reader remains responsible for root containment.

The task backend is server-owned rather than process-global:
`configure_task_backend(mcp, _ENV_PREFIX, config.server)` registers the tasks
extension on the exact root server before task-enabled tools are registered.
It keeps a task and its result for two hours from creation
(`DEFAULT_TASK_RETENTION`, reported to the client as `ttlMs`) unless
`FASTMCP_DOCKET_EXECUTION_TTL` is set: the upstream 15 minutes is shorter
than a long index build, and Claude asks a task server to keep a finished
result for at least an hour so a resumed session can still collect it
([reference](reference/claude-mcp-client.md)). The `get_job_result` fallback
keeps its own `JOBS_RESULT_TTL_S` (#2529).
Python reads of MCP model fields use SDK v2 snake_case names; camelCase remains
the wire representation only.

**Tool surface** mirrors LLM file tool semantics (Claude Code Read/Write/Edit
pattern). Each tool is annotated with MCP `ToolAnnotations`:

| Tool | Description | `readOnlyHint` | `destructiveHint` | `idempotentHint` |
|-|-|:-:|:-:|:-:|
| `search` | Search the vault by query | `True` | `False` | `True` |
| `read` | Read a document's full content | `True` | `False` | `True` |
| `list_documents` | List documents, optionally filtered | `True` | `False` | `True` |
| `write` | Create or overwrite a document | `False` | `False` | `True` |
| `edit` | Patch a section (read-before-edit) | `False` | `False` | `False` |
| `append` | Append text to the end of a note (no read needed, #980) | `False` | `False` | `False` |
| `rename` | Rename/move a document (Phase 2-3) | `False` | `False` | `False` |
| `delete` | Delete a document | `False` | **`True`** | `True` |
| `list_folders` | List all folders | `True` | `False` | `True` |
| `list_tags` | List tag values for a field | `True` | `False` | `True` |
| `stats` | Vault statistics | `True` | `False` | `True` |
| `reindex` | Incremental reindex | `False` | `False` | `True` |
| `build_embeddings` | Build/rebuild vector embeddings | `False` | `False` | `True` |
| `embeddings_status` | Check embedding provider status | `True` | `False` | `True` |
| `get_backlinks` | Find documents that link to a path | `True` | `False` | `True` |
| `get_outlinks` | Find links from a document (with exists flag) | `True` | `False` | `True` |
| `get_broken_links` | Find links to non-existent documents | `True` | `False` | `True` |
| `get_similar` | Find semantically similar notes by path | `True` | `False` | `True` |
| `get_toc` | Heading outline for a note or folder subtree | `True` | `False` | `True` |
| `get_recent` | Get most recently modified notes | `True` | `False` | `True` |
| `get_context` | Get consolidated context dossier for a note | `True` | `False` | `True` |
| `get_orphan_notes` | Find notes with no inbound or outbound links | `True` | `False` | `True` |
| `get_most_linked` | Find notes ranked by number of inbound links | `True` | `False` | `True` |
| `get_connection_path` | Shortest undirected path between two notes (BFS, max 10 hops) | `True` | `False` | `True` |
| `summarize` | LLM summary of a note/set/subtree (references sources by path); dual-mode: native background task, or promotion to a pollable job (#1033) | `True` | `False` | **`False`** |
| `get_job_result` | Retrieve a background job (a promoted `summarize`, `reindex`, or `build_embeddings`) by `job_id`; the generic poller from `_job_tools.register_job_tools` (#1033, #2281) | `True` | `False` | **`False`** |
| `fetch` | Download from URL and save to vault (MCP-to-MCP transfer) | `False` | `False` | `True` |

**Append semantics (#980)**: `append` adds `content` at the end of an
existing note without requiring a prior `read` — the cheap path for purely
additive changes (log entries, journal additions) that with `edit` would
force the whole note through the model context first. A newline is inserted
between the existing content and the appended text when the file does not
already end with one. `create_if_missing` (default `false`) opts into
creating a missing note instead of raising `DocumentNotFoundError`, so a
mistyped path fails loudly by default. On a vault with required frontmatter
fields, creating a note without them is reported in the result like any other
write (Frontmatter handling, #1606). The operation flows through
`DocumentManager.append` and is treated as an `edit` `WriteOperation` for
the OKF enforced-write enricher, folder-convention maintenance, and the git
commit callback; it returns a `WriteResult` (`created` is `true` only when
`create_if_missing` created the file).

**Tool name note**: the MCP tool is registered as `list_documents` (not `list`)
to avoid shadowing Python's built-in `list`. The underlying
`ReaderFacet.list_documents()` method matches the MCP name; both deliberately
avoid the bare name `list` so type annotations like `list[NoteInfo]` are not
mis-resolved against the method in class scope.

**Tag-based visibility**: the write tools (`write`, `edit`, `append`,
`replace_text`, `delete`, `rename`, `move_folder`, `fetch`, `sync_now`, the `okf_*` tools,
`create_upload_link`) are registered with ``tags={"write"}``. When
``read_only=True``, the server calls ``mcp.disable(tags={"write"})`` to hide
them from clients. This also hides any prompts sharing the ``write`` tag
(such as ``research``, ``discuss``, ``create_from_template``). The ``write``
tag is deliberately a strict subset of ``readOnlyHint=False``: ``reindex``
and ``build_embeddings`` mutate index state, not the vault, and stay
available on a read-only server. The user-facing enumeration of the
write-tagged set is single-sourced from ``_write_tools.WRITE_TOOL_NAMES``
(#1009): the ``read_only`` config help derives its wording from
``write_tools_phrase()`` (propagated into the generated config artifacts by
``scripts/gen_config_surface.py``), and ``tests/test_write_tool_enumeration.py``
pins the hand-written doc sites to the same phrase while asserting the
constant matches the registry's actual write-tagged tools. The Vault still
raises ``ReadOnlyError`` as a defence-in-depth guard if a write method is
somehow called on a read-only instance.

The MCP-Apps UI tools ``browse_vault`` and ``show_context`` are tagged with
``tags={"apps-ui"}``. When ``MARKDOWN_VAULT_MCP_DISABLE_APPS_UI=true``, the
server calls ``mcp.disable(tags={"apps-ui"})`` to hide them from the tool
listing for clients that don't render MCP Apps panels. This composes as a
set-union with the ``write`` disable pass.

**The sync tool is offered only where a caller is how the vault syncs
(#2506).** ``sync_now`` is tagged ``{"write", "git-managed"}``.
``_server_wiring.sync_tool_withheld(config, transport)`` is the one place
that decides, and returns the reason:

| Deployment | Offered | Reason logged |
|---|---|---|
| No managed remote (``GIT_REPO_URL`` unset: no version control, commit-only, or the deprecated token-only mode) | no | ``no_managed_remote`` |
| Managed remote, and a push webhook that can deliver (a credential for either host on an HTTP or SSE transport), with or without the periodic pull | no | ``webhook_delivers`` |
| Managed remote, webhook credential under stdio (no route mounts) | yes | |
| Managed remote, no webhook credential, with or without the periodic pull | yes | |

The webhook half is ``webhook_routes_active``, the predicate the routes mount
on and the file-watcher gate asks (#1263), so "a delivery can arrive" has one
answer. A managed vault always acts on a delivery
(``GitConfig.synchronises``), so no third condition is needed. The account
holder chose hiding over describing (#2506, 9 December 2026: "Option 2"):
a model called the tool from habit on a vault a webhook already kept in sync.

Where the tool is withheld, ``_tool_visibility.withdraw_tools_tagged``
removes the ``git-managed`` tools from the server and the wiring logs
``sync_tool_not_offered tools=sync_now reason=<reason>`` once at INFO. It
removes them, where the other gates disable a tag: a removed tool is
not registered, so ``TOOLS_ALLOW=sync_now`` does not bring it back and a call
ends as a call to any unknown tool does. An allow-list or deny-list naming it
still names a tool of this server, so neither logs it as unmatched (below).
The ``write`` pass still hides the tool on a read-only vault that
would otherwise offer it.

What a caller of a webhook-synchronised vault no longer has is a push on
request. Pushes there are the server's own: the idle timer after a write,
the retry of a push left pending that follows every periodic pull (#957) and
every webhook delivery's pull (#2506), and the flush at a clean shutdown.
The delivery's retry is what keeps a vault with the periodic pull off
(``GIT_PULL_INTERVAL_S=0``) from stranding a push the remote rejected as
behind: the delivery that merges the remote's commits pushes afterwards.
Both paths call one store operation, ``Syncer.retry_pending_push``, which
the handler reaches through ``Vault.retry_pending_push`` after the pull and
the index reconcile. It runs after every pull that ran, whatever its
outcome, as the tick's does, and not after a pull that raised or one that
answered ``pull_disabled`` or ``no_history``. It pushes nothing when no push
is pending, when pushing is off, or when the vault keeps no history. The
retry's outcome goes to the log
(``git_push_succeeded`` at INFO, ``git_push_failed`` at DEBUG as for the
tick) and to sync health; the host has had its answer by then (#3238). The
retry is not part of
``Syncer.force_pull``, so ``sync_now(direction="pull")`` still only pulls.

**The visibility passes run in one order, and the operator's lists run
last (#2801).** ``make_server`` registers the config-free tools, the Apps
tools and ``get_server_info``; ``wire_domain`` then registers the transfer-link
tools (HTTP or SSE with a base URL only), disables ``write`` on a read-only
vault, withdraws ``git-managed`` where the sync tool is not offered, registers
the job tools, and disables ``summarize``, ``apps-ui``, ``okf`` and
``okf-enforce`` by configuration. ``apply_tool_visibility`` runs after all of
them, with two properties:

- *Both lists only hide.* The deny-list is ``mcp.disable(names=...)``. The
  allow-list is one transform, ``_HideUnlisted``, that marks every unlisted
  tool disabled and passes a listed tool through with the mark it already
  carries. It replaced disable-all followed by ``mcp.enable(names=...)``,
  which enabled a listed tool an earlier pass had disabled by tag: with
  ``TOOLS_ALLOW=read,okf_verify`` under ``OKF_VERIFY=off``, ``okf_verify`` was
  listed and a call reached its body. The allow-list narrows what the server offers and
  never widens it.
- *An entry naming no tool is reported, not refused.* Each list logs one
  WARNING, ``tool_denylist_unmatched names=<entries> renamed=<old->new>
  detail=hides_no_tool`` or ``tool_allowlist_unmatched ...
  detail=offers_no_tool``, with the entries sorted. Startup continues: one
  operator configuration has to survive a release that renames or removes a
  tool (the account holder, #2801, 9 December 2026, on a startup warning that
  names the unmatched entries: "2 your suggestion makes sense"). The deny-list
  is the case that matters, because it fails open: a stale entry hides nothing.

An entry is unmatched when it is no tool this server registers in *any*
configuration, so a tool that is only absent here (``sync_now`` without a
managed remote, a link tool under stdio) or hidden here does not warn. That
set is the tools registered when ``apply_tool_visibility`` runs, since a
disabled tool stays registered, plus the names ``wire_domain`` returns: the
tools it withdrew and ``_transfer_links.TRANSFER_TOOL_NAMES`` where it mounted
no transfer route. Those two are the only registrations that depend on
configuration; ``tests/test_tool_visibility.py`` holds the set to the generated
tool reference, built in the narrowest configuration.

``_tool_visibility.RENAMED_TOOLS`` (old name to new name, ``git_sync`` to
``sync_now``) is where a rename is recorded. It only fills ``renamed=`` in the
warning. An entry is never re-mapped: the old name is not an alias (#2502).

The LLM-backed ``summarize`` tool is tagged ``tags={"summarize"}``. When no
summarization backend is configured — ``config.summarize.has_provider()`` is
``False`` (no API key and no explicit base URL) — the server calls
``mcp.disable(tags={"summarize"})`` to hide it, the same key-based gating shape
as ``sync_now`` (which gates on ``GIT_REPO_URL`` first). The check is provider-neutral
(it never names a specific backend) and reads ``config.summarize`` directly, not
``to_vault_instances()`` (which builds an embedding provider and can clone a git
repo as a side effect). The summarization backend sits behind a provider-neutral
``Summarizer`` abstraction (``summarizer.py``): ``OpenAISummarizer`` speaks the
OpenAI-compatible chat-completions API (OpenAI, Ollama, Anthropic's compat
endpoint, vLLM, ...) via a configurable base URL / API key / model, resolved by
``get_summarizer(settings)`` with the same explicit-provider-vs-auto-detect
posture as ``get_embedding_provider``. Enablement is key-or-base-URL: an API
key (prefixed ``SUMMARIZE_OPENAI_API_KEY`` or bare ``OPENAI_API_KEY``) or an
explicit ``SUMMARIZE_OPENAI_BASE_URL`` (keyless local endpoints such as
Ollama); the bare ``OPENAI_BASE_URL`` only routes traffic when a key is
present and never enables the tool by itself. The removed ``anthropic``
backend name (#915) raises a ``ConfigurationError`` with migration
instructions when explicitly selected. The tool
is read-only with respect to the vault but sends note content to the external
model provider, so it stays available in read-only mode (it never mutates the
vault) and its data-egress is documented in the tool docstring and README.

``SummarizeManager`` handles oversize inputs map-reduce style (#922):
``SUMMARIZE_MAX_INPUT_CHARS`` is the character budget of a *single* model
request, not a coverage cap. Notes (each clipped to one budget if necessary)
are greedily packed in order into batches; a single batch takes the direct
one-call path with the standard prompts, while multiple batches are
summarized with a partial-summary map prompt (bounded thread-pool
parallelism, currently 4) and combined by a reduce prompt — recursively
re-packed if the partial summaries themselves exceed one budget, with a
forced pairwise merge as the termination guard. ``per_note`` mode simply
concatenates batch outputs in order (no reduce). Coverage is capped by
``SUMMARIZE_MAX_NOTES`` alone; the result carries ``notes_included`` /
``notes_omitted`` so callers can tell exactly how much of the selection the
summary covers, rather than inferring from a bare ``truncated`` flag.
``notes_omitted`` counts only the note limit: a matched note skipped for
another reason is listed in ``skipped`` with its reason (``not_found``,
``invalid_path``, ``over_read_limit`` from ``NoteTooLargeError``,
``unreadable``), and the ``hint`` gives one step per cause, so a skip is never
blamed on the limit (#1637).
The tool also accepts a per-call ``max_notes`` argument, clamped to the
configured cap so the operator keeps the per-call cost and latency ceiling
(#925). The result reports the effective limit as ``notes_limit`` and, when
notes were omitted, a ``hint`` string instructing the calling model to
summarize subfolders in separate calls — guidance placed in the result is
acted on far more reliably than schema documentation. The live configured
limit is also substituted into the tool description at startup (a
``{max_notes}`` placeholder in the docstring, rewritten by
``apply_summarize_limits`` from ``_server_wiring`` (the DOMAIN-WIRING block), which owns the
loaded config), so a calling model can plan folder splits before its
first call rather than reacting to a truncated result. The tool
description is its only home (#1599); the instructions no longer repeat it.

**Client-side summarization route (#1035).** The server-side tool is one of
two routes. The ``summarize-subtree`` prompt ships the same
partition/map/reduce recipe as prose for MCP clients: plan batches from the
``get_toc`` listing (packing batches against a ``content_chars`` budget,
see the note-size signal below), produce one detailed partial summary per
batch with per-note path attribution, and reduce the partials into one
summary. The recipe is subagent-optional: with parallel subagents the
mappers fan out from the primary conversation (subagents cannot spawn
subagents, so the fan-out happens in the primary), with sequential
subagents they run one at a time, and with none the client processes
batches itself, carrying only partial summaries forward — note bodies never
accumulate in the retained context either way. The mapper/reducer
instructions are derived from ``_SYSTEM_MAP`` / ``_SYSTEM_REDUCE`` in
``managers/summarize.py`` — the two texts must stay editorially in sync.

The prompt adapts to the server's configuration rather than describing both
routes unconditionally. It is registered config-dependently by
``register_domain_prompts`` (the ``create_from_template`` pattern, honoring
user-prompt overrides), which resolves the body's ``${route_note}`` slot at
registration time from ``config.summarize.has_provider()``: with a backend
configured the slot becomes a note preferring the single-call ``summarize``
tool, and without one the slot is removed so the prompt never names a tool
the server does not have. The complementary surfaces are likewise
asymmetric: the domain snippets point at the prompt only in the
no-backend case, and the tool docstring does not mention the prompt at all.
Route choice is an operator decision (configure a backend or not), so
trade-off prose (context overhead, cost accounting, data recipients,
link-following) is operator-facing and lives in `docs/reference/configuration.md` (its `DOMAIN-CONFIG-VARS` block) only, never
on model-facing surfaces. MCP sampling as the "use the client's model"
mechanism was rejected (decision 18). A prompt is the delivery vehicle
(not a plugin skill) because prompts travel with the server over plain
HTTP-hosted MCP; the Claude Code plugin channel additionally ships a
`vault-summarize` skill wrapping the same recipe (#1036) — a thin
host-specific layer that triggers on summarization intent, prefers the
server-side `summarize` tool where configured, and otherwise defers to
this prompt as the single canonical recipe while adding what a generic
prompt cannot express: parallel map-phase fan-out through the plugin's
`vault-mapper` agent (a subagent restricted to the vault read tools),
with the plan and reduce steps kept in the main conversation under the
same retained-context rule (partial summaries survive; note bodies
never do).

**Latency containment (#937).** An LLM summary is a long, unbounded
operation; left unguarded it outruns the MCP client's request timeout and
surfaces as an opaque client-side "timed out" while the backend call keeps
running to the SDK's ~600 s default and the work is discarded. Two bounds
contain this, both operator-tunable:

- **Per-request timeout** — ``OpenAISummarizer`` constructs its client with
  ``timeout=SUMMARIZE_TIMEOUT`` (default 120 s, mirroring the embeddings
  transport's configurable timeout (``MARKDOWN_VAULT_MCP_EMBED_TIMEOUT_S``,
  default 30 s). An ``openai.APITimeoutError`` is mapped to
  ``SummarizeTimeoutError`` — an ``InvalidRequestError`` that is also a
  ``RuntimeError`` — naming the budget and the ways to fit under it (fewer
  paths, a smaller ``max_notes``, a tighter ``focus``, ``per_note`` mode), so
  the model sees guidance to change its request rather than a bare timeout.
  The operator's lever, a higher ``SUMMARIZE_TIMEOUT``, goes in the
  ``summarize_timeout`` WARNING log line, not the model's text (#1608).
- **Dual-mode execution with background promotion (#1033)** — ``summarize``
  is registered through ``register_long_running_tool`` (``_job_tools``)
  rather than a bare ``@mcp.tool``, replacing the earlier hand-rolled
  ``SummaryJobStore`` + ``get_summary`` pair (#937). An MCP client that
  speaks background tasks (SEP-2663) runs the call as a protocol-native
  task; any other client runs it in the foreground up to the jobs
  subsystem's soft deadline (``JOBS_SOFT_DEADLINE_S``, default 25 s). A
  summary that finishes in time returns inline with
  ``"status": "completed"``; a slower one is *promoted* to a background job
  and the caller immediately receives
  ``{"status": "working", "job_id": …, "poll_with": "get_job_result"}``.
  The generic ``get_job_result`` tool (``register_job_tools``, one polling
  contract per server) resolves the job to ``working`` / ``completed``
  (with the full result payload under ``result``) / ``failed``. Job
  records live in the unified KV backend (namespace ``jobs``; with
  ``KV_STORE_URL`` unset, core >=4.11.1 defaults to ``file:///data/state``
  where that directory is usable — the Docker image — and in-process
  memory everywhere else), are scoped to the calling subject, and expire
  ``JOBS_RESULT_TTL_S`` after creation. A subject holds at most
  ``JOBS_MAX_PER_SUBJECT`` of them; a job stops counting once
  ``get_job_result`` has returned its terminal outcome, and that record then
  stays readable for at most five minutes, so a poll repeated after a lost
  response still answers (#2530). Job records share the same non-durable posture as
  index status and transfer tokens (a promoted job dies with the process;
  durable execution is the native task path's job, with a ``redis://``
  tasks backend). Because the ``Jobs`` mechanics are built from the loaded
  config, the summarize group and the index-maintenance jobs
  (``register_index_jobs``) are registered from ``_server_wiring`` (the DOMAIN-WIRING block)
  (the ``register_domain_prompts`` pattern) rather than the config-free
  ``register_tools()`` layer. The backend gate hides only ``summarize``;
  ``get_job_result`` is always registered, because ``reindex`` and
  ``build_embeddings`` produce job handles regardless of the summarize
  backend. Those two tools await their writer-submission Future
  dual-mode: a fast run answers inline with its real result (reindex
  counts / ``chunks_embedded``) and a slow run promotes, while
  ``get_index_status`` / ``embeddings_status`` stay as independent
  observability tools — they also report boot-time builds and
  file-watcher reindexes that no client call initiated.

  Under FastMCP 4, a default modern `Client.call_tool()` negotiates the native
  tasks extension and transparently polls it to its terminal result. The
  foreground soft-deadline/pollable-job path remains the fallback for clients
  that do not negotiate tasks, including a handshake-era client.

**Composed instructions**: since fastmcp-pvl-core 6 the server's MCP
`instructions` string is not a single templated value but a collection of
snippets, each added with a semantic role and the tool names it directs calls
to. The builder and finalizer are `_instructions_builder.py`, folded in from
pvl-core 10.2.0 (#2305). `server.py` contributes a shaped
`<server name>: <product description>` identity and the documentation pointer;
`register_job_tools` contributes the job-polling workflow and
`register_transfer_routes` the transfer workflow;
the domain contributes vault capabilities, workflows, and deployment mode.
All contributors add to one builder obtained via `instructions_for(mcp)`.
`finalize_instructions(mcp, config.server, env_prefix=...)` renders it once,
as the last call in `make_server()`, after `apply_tool_visibility()`. Server
construction and finalization are synchronous and must finish before entering
an event loop; finalization resolves FastMCP's effective tool visibility.

The domain half lives in `_instructions.py` (kept out of the template-owned
`server.py`, #901): `_domain_snippets()` selects the fragments that apply to
a configuration and `contribute_instructions()` hands them to the builder
from `_server_wiring` (the `DOMAIN-WIRING` block). The guidance still varies with `read_only`
mode — when `read_only=True` the text states this is a read-only instance,
otherwise it describes write tool semantics — which signals capability
status to clients and reduces irrelevant prompting.

With `MARKDOWN_VAULT_MCP_BOOT_REINDEX=false` an `INSTANCE` sentence tells the
model that files changed while the server was stopped stay unindexed, so
search, listings and link queries miss them, and to call `reindex` first when
they matter (#1542). The boot log (`boot_reindex_disabled`) reaches operators,
not the model, and the `reindex` tool's own description says it is for files
changed outside the server, which on such a deployment is the normal state,
so nothing else prompts the model to run it. The
sentence declares `reindex` in `requires_tools`, and a deployment that keeps
the default pays nothing for it.

Two mechanisms decide what a client actually sees, and they are not
interchangeable:

- **Python conditionals in `_domain_snippets()`** gate on configuration
  (`read_only`, a configured conventions file, an OKF mode, a summarize
  backend, the boot reindex switch). These are the only gate that works for this server's
  `mcp.disable(tags=...)` calls, which the builder deliberately does not model:
  a disabled-but-registered tool still counts as exposed at finalize.
- **The `requires_tools` declaration on a snippet** gates on the operator's
  `TOOLS_ALLOW` / `TOOLS_DENY` lists. The builder drops a snippet whose declared
  tools are not all exposed, so workflow prose can never point the model at a
  tool an operator removed. A name belongs in that declaration only when its
  absence makes the snippet actively wrong — not when the snippet merely
  mentions it or offers it as an alternative.

Ordering comes from the builder's semantic roles:
`IDENTITY`, `ROUTING`, `INSTANCE`, `POLICY`, `CAPABILITIES`, `WORKFLOWS`, then
`DOCUMENTATION`, with insertion order preserved within a role. The vault
prelude uses `CAPABILITIES`, workflow fragments use `WORKFLOWS`, and the
READ-ONLY/READ-WRITE announcement uses `INSTANCE`. General contributors may
use only `INSTANCE`, `CAPABILITIES`, and `WORKFLOWS`; the builder reserves shaped
identity, operator routing and policy, and the documentation role.

Operators shape the result with three env vars read inside
`finalize_instructions`: `MARKDOWN_VAULT_MCP_INSTANCE_DESCRIPTION` supplies
concise routing context at `ROUTING`, and
`MARKDOWN_VAULT_MCP_INSTRUCTIONS_EXTRA` supplies behavioral policy at
`POLICY`. The legacy `MARKDOWN_VAULT_MCP_INSTRUCTIONS` replaces the whole text
and logs a deprecation warning; when it is set, both additive variables are
ignored. None reaches `ProjectConfig`: a domain field mirroring them would be
a second, silently-diverging reader of the same variables.

For cross-instance note links (#1131), an operator can include the GitHub file
URL prefix for this vault root in its instance description. A model receiving
the instructions can infer the serving instance and the path relative to that
prefix. This is self-advertisement, with no sibling list. The server neither
fetches nor verifies the URL, and does not derive it from `GIT_REPO_URL`: that
is a clone URL, its branch is unknown, and it can sit beside credentials.
Whether instructions reach the model depends on the client; see the
[model-facing text reference](reference/mcp-model-facing-text.md).

The generated-text compatibility target is a tested configuration matrix,
not an estimate from the default stdio server. The maximal case enables
read-write mode, summarization, conventions, OKF, jobs, and HTTP transfer and
must remain at or below the builder's 1,536 UTF-16-unit generated target. It is
1,229 units as of #1599, down from 1,507 at #1252's acceptance fix. A second
case adds representative routing and policy and must remain within Claude Code's 2,048-unit limit.
The mode, the missing-summarize pointer, conventions, and OKF guidance are
`INSTANCE` facts (the summarize note limit is in the `summarize` tool's own
description, #1599);
the vault/search seed is `CAPABILITIES`; write, transfer, and job sequences are
`WORKFLOWS`.

Instructions deliberately carry only concise discovery seeds, enforced facts,
and the vault-wide OKF interpretation/editing rule. Tool descriptions own the
detailed call contract. This reduces the overlap identified by #1257 without
claiming that every repeated workflow sentence is safely removable: whether a
tool-searching client needs a larger discovery seed remains unverified, and no
evidence establishes where the floor is.

**No aggregate client-surface budget** (#1600, superseding the reviewed
category and total ceilings #1253 and #1258 introduced). The only client
limits with a documented source are per item: Claude Code's 2,048-unit cut on
each tool description and on the instructions, pinned by the template-owned
`tests/test_model_facing_text.py`, and the builder's 1,536-unit target for the
generated instructions above. No source derives an aggregate ceiling; the
category caps were measurements of the day plus one percent, and they
penalised the move the `writing-model-facing-text` skill prescribes (a fact
leaving a tool description for the parameter that needs it), which is how a
pvl-core release that only filled empty parameter descriptions tripped one.
The size of the surface is bounded by writing every description against that
skill, not by a number. The aggregate cost of an eager client receiving every
description and schema would be addressed by a catalog mode (studied in
pvliesdonk/fastmcp-pvl-core#300, before the fold); if that study yields a measured threshold,
a budget derived from it is stated in tokens, per client class, with its
derivation beside the number.

**Every model-facing text passes the skill's two gates** (#1599). A tool
description states the contract; how a call fails and what to do then lives
in that call's error text, and operator facts (environment variables, limits,
the `okf_verify` confirmation modes, the fetch SSRF rules) live in the
operator docs. A fact is stated once, in the surface read when it is needed:
"no reindex after a write" is in `reindex`'s description only, the summarize
note limit only in `summarize`'s, and a sequence spanning tools only in
instructions. The pattern-findable half of gate 1 is pinned by
`tests/test_model_facing_lexicon.py`, which lists the largest surface (git,
OKF writes and summarize configured) and fails on an environment variable or
setting name, a Sphinx role, a reST literal, an issue reference, a
command-line flag or an exception class anywhere in instructions, tool and
input-schema descriptions, resources and prompts. Resource descriptions are
one line for a human; prompt arguments carry their descriptions from the
prompt file, and the prompts module does without postponed annotations so no
`str` argument gains FastMCP's schema sentence.

Parameterless tools always pass an explicit concise `description=` at
registration. Otherwise FastMCP falls back to the complete raw docstring when
it extracts no parameters, exposing developer-only `Returns:` detail and making
the wire cost depend on whether the tool happens to accept an argument (#1253;
upstream FastMCP #4952).

**Tool semantics**:
- `read(path)` returns full file content + frontmatter metadata
- `write(path, content, frontmatter?)` creates or overwrites entire file
- `edit(path, old_text, new_text)` reads file, verifies `old_text` exists
  exactly once, replaces, writes back. Fails on not-found or ambiguous match.
- `delete(path)` removes file from disk and index, then fires `on_write`
- `fetch(url, path, frontmatter?, if_match?, timeout_s?)` downloads content
  from an HTTP/HTTPS URL and dispatches to `write()` (for `.md` paths) or
  `write_attachment()` (for other extensions). The download delegates to
  `_fetch.fetch_url`, the hardened fetch the tool's original SSRF guard was
  lifted into in pvl-core (#862; pvl-core #219) and ported back from (#2282): scheme
  allowlist (`http`/`https` only), rejection of any host resolving to a
  non-public address (permit-list model — private, loopback, link-local,
  CGNAT/shared 100.64/10, and reserved ranges are all blocked, with NAT64
  embedded-IPv4 validation), DNS-rebind pinning of the validated IP,
  `trust_env=False` (ambient `HTTP(S)_PROXY`/`.netrc` cannot divert the
  pinned connection), a streaming size cap, and userinfo/query redaction in
  logs and errors. The tool keeps only the vault-side policy: which cap
  applies (attachment limit vs. uncapped markdown) and the operator-facing
  size-limit message naming `MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB`.

  Before calling `fetch_url`, the tool validates the destination through the
  existing note or attachment path validator and asks the live document
  manager's submodule guard about `path`. A destination in a submodule or
  nested repository is refused at INFO before a download starts. The final guarded write still checks
  ownership, overwrite protection and `if_match` when saving the bytes.

  **Redirects are followed, and every hop re-runs that chain** (#1116).
  Through 3.1 the primitive refused every 3xx outright; from the 4.11.2
  floor the guard lives in the transport httpx sends each hop through, so a
  `Location` pointing at an internal target is refused exactly as a directly
  supplied one is. The posture is not configurable — `_fetch.py` fixes it —
  and it was adopted deliberately rather than inherited silently: per-hop
  revalidation is a stronger guarantee than a blanket refusal, and ordinary
  indirection (`http`→`https`, shortened links, CDN hand-offs) now resolves
  instead of erroring. The cost is that the bytes need not come from the host
  in `url`, so the tool returns `final_url` — the URL the bytes actually came
  from — and a caller enforcing a host policy must check it rather than
  trusting the URL it supplied. A chain longer than httpx's `max_redirects`
  raises `httpx.TooManyRedirects`, which propagates uncaught like the other
  transport-tier failures.

These semantics are intentionally close to Claude Code's file tools for
familiarity. LLMs that know how to read/write/edit files can use these tools
without special prompting.

**Dependency injection**: tools and resources use FastMCP's
``Depends(get_vault)`` to access the Vault instance from
lifespan context, eliminating module-level globals. `get_vault` and the vault
singleton (with `set_pending_config`) are module-level functions in `domain.py`,
alongside the `Service` that owns the Vault lifecycle — start/stop orchestration
was moved there out of the template-owned `_server_deps.py` scaffold (#902/#910).
Prompts are pure template functions with no vault dependency.

**Resources**: the server exposes 6 read-only MCP resources:

| URI | Source | Description |
|-|-|-|
| ``config://vault`` | ``ProjectConfig`` | Source dir, read-only flag, indexed fields, extensions |
| ``stats://vault`` | ``ReaderFacet.stats()`` | Document/chunk/folder counts, capabilities |
| ``tags://vault`` | ``ReaderFacet.list_tags()`` | All tags grouped by indexed field |
| ``tags://vault/{field}`` | ``ReaderFacet.list_tags(field)`` | Flat list for one field (template) |
| ``folders://vault`` | ``ReaderFacet.list_folders()`` | Sorted folder path list |
| ``toc://vault/{path}`` | ``ReaderFacet.get_toc(path)`` | Document headings (note) or per-note heading outline (folder subtree) |

Resources return JSON (``mime_type="application/json"``). The ToC resource
queries the ``note_headings`` table (no file I/O; decision 38).

**Skills served over MCP** (SEP-2640, #1552): `_skills.register_skills`
serves every skill folder under the package's `skills/` directory through
FastMCP's `SkillsDirectoryProvider`, which also registers the skills
extension (`skills/list`, `skills/get`) and serves each file as a `skill://`
resource. A host that implements the extension shows the model the skill's
name and description and loads the body on demand
([reference](reference/claude-mcp-client.md)). The folder holds
`vault-workflow` and `okf-spec`. `vault-setup` repairs a server that is
down, so that server cannot serve it, and `vault-summarize` relies on the
plugin's `vault-mapper` agent. Both stay in the Claude Code plugin, which
drops its copy of `vault-workflow`: the plugin's own server now serves it. A
skill carries long-form guidance only; a fact a single call depends on stays
in that tool's description or result. The server instructions name
neither skill: a host that implements the extension lists both by name and
description.

`okf-spec` (#2090) gives an agent that reaches the vault only over MCP the
text of the one OKF version the server reads and writes. It vendors `SPEC.md`
of OKF 0.3 byte for byte from `open-knowledge-format/open-knowledge-format`
at commit `527e81aff5`, the commit [reference/okf-v0.3.md](reference/okf-v0.3.md)
reads, with the upstream Apache-2.0 `LICENSE.md` and a `PROVENANCE.md` beside
it; the package metadata stays MIT. `tests/test_served_skills.py` pins the
file's git blob id, so a new OKF version replaces the file, the provenance
note, the pin and the reference page together, as the server upgrade the
OKF north star calls a version move. A skill belonging to a feature is
listed in `_skills.SKILL_TAGS` under the feature's tag, and
`_skills.disable_skills` hides its `skill://` URIs by name wherever the
feature's tools are hidden: `okf-spec` goes when `okf_mode` is `off`, in the
same pass as the `okf` tools. Tagging the files themselves is not open,
because `SkillsDirectoryProvider` serves them untagged and the skills
extension refuses a provider that carries a transform. `skills/list` drops a
skill once any of its files is unreadable.

**TOC surface** (``get_toc`` tool and ``toc://vault/{path}`` resource): dispatch is by suffix. Paths ending in ``.md`` are note mode; all other paths are folder-prefix mode.

- **Note mode** returns a flat ordered ``list[{heading, level}]``: every ATX heading of the note, in document order, a repeated heading once per occurrence, each one a heading ``read(path, section=...)`` accepts. The document title is included as a synthetic H1 entry.
- **Folder mode** returns ``{path, notes, truncated}`` where ``notes`` is an ordered ``list[{path, title, headings, content_chars}]`` aggregating every note under the subtree (sorted by path). ``max_notes`` (default 200) caps the note count; when more notes match, the first ``max_notes`` by path are returned and ``truncated`` is ``True``.
- **``max_level``** (tool only, default ``None``) filters out headings deeper than the given level. The synthetic H1 title always survives regardless of ``max_level``.
- The resource (``toc://vault/{path}``) exposes no ``max_level`` or ``max_notes`` controls; use the ``get_toc`` tool when those controls are needed.

The library layer returns typed structs (``TocEntry``, ``SubtreeNote``, ``SubtreeToc``, defined in ``types.py``); the MCP boundary serializes them to the JSON shapes above via ``utils/serialization.toc_payload``, keeping the wire format unchanged.

**Note-size signal (#1039)**: ``SubtreeNote`` and ``NoteInfo`` both carry
``content_chars``, so a client that only enumerates can pack batches against a
size budget the way ``SummarizeManager._pack_batches`` does server-side,
instead of batching by note count. It is stored on ``documents`` and measured
in ``parse_note`` as the length of the parsed body (frontmatter removed),
deliberately **not** summed from the stored chunks: ``chunk_overlap_words``
duplicates text across chunk boundaries, so a sum over ``sections.content``
over-counts every multi-chunk note. ``chunk_count``, already on the row, is
not a substitute — every note below the chunk cap is one chunk whether it
holds 50 characters or 1400, which is precisely the under-fill / overflow case
the signal exists to fix.

The column is added to an existing database in place (``ALTER TABLE`` with the
same concurrent-process handling as ``chunk_count``), but because indexing is
hash-based an unchanged note is never re-parsed, so a migrated row would keep
reporting the ``0`` default forever. ``INDEX_SEMANTICS_VERSION`` is therefore
bumped to 2, which cold-rebuilds the FTS index once on the next startup. That
rebuild does not re-embed: the vector sidecar's identity check keys on
provider, model and embed-text format, none of which change here, and the
chunking itself is untouched, so existing vectors stay valid and no embedding
API is called.

**Prompts**: 8 built-in prompt templates, plus optional user-defined prompts:

| Prompt | Parameters | Tags | Description |
|-|-|-|-|
| ``summarize`` | ``path`` | | Summarize a document |
| ``summarize-subtree`` | ``paths``, ``focus`` (optional) | | Client-side multi-note/folder summary in batches; body adapts to the summarize backend at registration (#1035) |
| ``research`` | ``topic`` | ``write`` | Search and consolidate as new note |
| ``discuss`` | ``path`` | ``write`` | Analyze and suggest improvements |
| ``related`` | ``path`` | | Find related notes, suggest cross-references |
| ``compare`` | ``path1, path2`` | | Compare two documents |
| ``propose-links`` | ``scope`` (optional), ``per_note_limit`` (optional) | ``write`` | Propose new links between semantically-close notes |
| ``create_from_template`` | ``template_name`` (optional) | ``write`` | Discover/read/fill/write from a template |

Write-tagged prompts are hidden in read-only mode by the same
``mcp.disable(tags={"write"})`` call that hides write tools.

Built-in and bundled example prompts follow the same overwrite contract as
direct tool calls: an existing destination is read in its current state and
its etag is passed as `write(if_match=...)`. This covers `propose-links`,
template replacements, research-note reruns, PARA classification/merge/kickoff/
archive/review/capture workflows, and OKF migration of existing notes. A
template or merge source's etag cannot substitute for the destination's etag.
New-file writes omit `if_match`. The prompt's existing confirmation rules
still apply; confirmation does not bypass the etag check. A failed replacement
is reported without a blind retry or a dependent delete/rename.

Prompt registration is split by config-dependency (#901), both entry points
living in ``prompts.py``. The template-owned ``make_server`` body calls
``register_prompts(mcp)``, which registers the six config-independent built-ins
above (every one except ``create_from_template`` and ``summarize-subtree``).
The config-dependent prompts — ``create_from_template`` (needs the templates
folder), ``summarize-subtree`` (adapts to the summarize backend, #1035), and
user-defined prompts (need the prompts folder) — are registered by
``register_domain_prompts(mcp, templates_folder, prompts_folder,
summarize_tool_available=..., source_dir=...)``, called from ``_server_wiring``
(``make_server``'s ``DOMAIN-WIRING`` block) with the already-resolved config values (no
second environment read; a caller-supplied config is honored — #609).

#### Template listing (#2608)

Rendered without a ``template_name``, ``create_from_template`` puts the
vault's templates in the prompt text, so the model picks a path and opens it
with ``read``. It gets them from ``Vault.list_templates()``, the channel
templates have of their own, as conventions have ``get_conventions()``. That
reads the folder from disk, the way the conventions resolver reads conventions
files, so ``INDEX_EXCLUDE`` patterns that match the folder do not hide its
templates. ``list_documents`` lists none: templates are vault metadata
(#1442).

- **What the vault lists.** Vault-relative paths of all ``.md`` files under
  the folder, in walk order, each folder's files by name. It reads directory
  entries only, never file contents. Dot files and dot directories (relative
  to the templates folder) are skipped, symlinked directories are not
  followed, and a broken or looping symlink and a symlinked file whose target
  lies outside the folder are skipped. The list is complete: the vault walks
  the whole folder and has no limit, because the prompt leaves names out after
  the vault has listed them. A folder of 10,000 templates takes about a third
  of a second, in a worker thread.
- **What it says when there is nothing.** ``None`` when no folder is
  configured or the folder is missing, an empty list for a folder without
  templates. It raises ``InvalidRequestError`` for a folder that resolves
  outside the vault, and ``OSError`` for a directory that cannot be listed: an
  unreadable folder is never reported as empty.
- **What the prompt makes of it.** It shows at most 50 paths; when there are
  more, it says the list is cut and tells the model to ask for the name. It
  leaves out a name with a backtick or a control character, which could break
  out of the prompt's code span. For ``None`` and for both errors it has the
  model ask the user for the template's name. The errors are the operator's to
  fix and recur on every render, so each logs ``template_listing_failed`` at
  WARNING once per process per folder and reason (``reason=outside_vault`` or
  ``reason=unreadable``), with no traceback. A folder that holds no templates
  is reported as empty.
- **With a ``template_name``.** The prompt keeps its ``read`` instruction and
  embeds no template content: ``read`` already serves an excluded path, caps
  the bytes a full-document read returns (``max_note_read_bytes``) and
  supplies the etag, so embedding would duplicate those bounds in the prompt.

The account holder ruled templates vault metadata ("Yes, they are metadata
too", on #1610). The storage north star has each kind of metadata reached
through its own channel; ``list_templates()`` is that channel for the listing.
The text of a template is still read with ``read``.

**User-defined prompts**: when ``MARKDOWN_VAULT_MCP_PROMPTS_FOLDER`` is set,
``register_domain_prompts()`` scans the directory for ``.md`` files at startup
and registers each as an MCP prompt. The file stem becomes the prompt name.
Frontmatter defines metadata:

```yaml
---
description: "One-line description shown to clients"
arguments:
  - name: path
    description: "Path to the note"
    required: true
  - name: topic
    description: "Optional topic focus"
    required: false
tags:
  - write   # optional: hidden in read-only mode
---

Prompt content here. Use $path and $topic as placeholders (string.Template syntax).
```

**Override semantics**: a user-defined prompt with the same name as a built-in
takes priority. Because ``register_prompts()`` registers all built-ins up front
(before user names are known), ``register_domain_prompts()`` removes the shadowed
built-in — via ``mcp.local_provider.remove_prompt(name)``, tolerating a
``KeyError`` when the built-in never registered — before registering the user
version, so the override replaces cleanly with no "component already exists"
warning and the built-in text never appears. Domain-specific prompts (such as
``zettelkasten`` or ``para-triage``) can live outside the core server and be
mounted at deployment time.

**Registration robustness**: both ``register_prompts()`` (built-ins) and
``register_domain_prompts()`` (user prompts) guard each prompt registration
independently, so one malformed prompt is logged and skipped rather than aborting
registration of the remaining prompts. Invalid argument names or a signature that
cannot be built are caught inside the per-prompt helper and logged at ``WARNING``
for both built-in and user prompts. A failure that propagates out of the helper,
such as a missing definition key or a ``mcp.prompt`` rejection, is caught by the
loop backstop: at ``WARNING`` for a user prompt (in ``register_domain_prompts``),
and at ``ERROR`` for a built-in (in ``register_prompts``), since a broken
first-party prompt is a packaging defect.

### Hosted CLI reads (#1831)

The CLI selects its backend before evaluating server configuration. A nonsecret TOML profile, client environment and explicit command options select the complete MCP HTTP endpoint; `--local` chooses the existing local index behavior. `serve`, `index` and `reindex` remain local. Credentials resolve only after remote selection. A nonempty client-token variable takes precedence; an empty value leaves the profile's named token source in effect, and that selected source must be nonempty. The client never borrows inbound-server or provider credentials.

Remote search uses the installed native MCP client with function-local imports, tool/schema discovery once per invocation, the original search array and out-of-band freshness metadata. One deadline bounds initialization and the read. Errors never trigger local execution or disclose transport exception text. `_cli_read` is the stable import seam for lazy read dispatch, currently implemented beside the transport. Local search ignores managed Git URL and token settings before collaborator construction, just as the other local readers do (#1999). It reads the existing checkout without cloning or synchronizing it, including when Git refuses repository discovery because the shell user differs from the checkout owner. Admin and server construction retain their managed-mode checks; Git trust configuration is unchanged. Local disk-index freshness is unknown. The [SDK reference](reference/fastmcp-4.md#http-read-client) records the external APIs this depends on. Client environment fields are declared in the presentation contract because they are independent of ProjectConfig.

Search retains its keyword default. Explicit `auto` omits mode at either boundary; selected filters, section caps, snippet widths and remote drain requests retain native semantics. Optional controls are omitted when unset, so an older server need not advertise them for an ordinary search. Connection selection is resolved once before local-only option checks and dispatch. The shared runner also accepts that resolved snapshot without rereading the profile or credentials.

`_read_payloads` contains SDK-independent controls and shape validation. Local and MCP search adapters inject the native OKF annotation function after one bundle observation; the helper does no I/O and preserves result order, sections, frontmatter and scores. Existing computed OKF filter/ranking semantics remain unchanged. Note and attachment reads retain their existing boundary policies.

`_cli_output.render_reply` preserves bare-array search JSON and emits stale warnings only on stderr. Agent output uses one fixed header and JSON records, with JSON-compatible escapes for all control code points, including supplementary Unicode. Freshness accepts only observed Boolean values; absent or malformed observations remain unknown. Requested mode comes from validated options; actual mode comes from hits and is unknown for an empty result. Broken output pipes close cleanly, including the final interpreter flush. Invalid CLI controls fail before backend construction, and malformed remote payloads fail before output.

Agent record and path-receipt properties compare decoded JSON values: [RFC 8259 §7](https://www.rfc-editor.org/rfc/rfc8259#section-7) represents supplementary characters with escaped UTF-16 surrogate pairs, so a JSON round trip need not preserve a Python string's separate surrogate code points. Their generators still include all code points to check terminal escaping and record framing.

The reader CLI exposes `read`, `list`, `folders`, `tags`, `stats`, `recent`, `toc`, `similar` and `context` through the same lazy runner. Remote reads send native tool arguments without loading local configuration. Local readers canonicalize the selected source root before constructing native facets, so relative paths and directory aliases retain the same note identities. A configured disk index opens read-only and `IndexFacet.use_existing_index` adopts its completed-build marker without scanning or submitting a build, including for empty indexes. Incomplete builds refuse. Stored provenance remains authoritative even when the shell uses different build settings. An unconfigured index is built in memory only for indexed reads. They read an existing checkout without cloning or synchronizing a managed Git source and never build embeddings. Similarity requires existing stored vectors and retains the native unavailable outcome. Context retains conventions and OKF enrichment; statistics retain the OKF summary.

`_cli_read.read_payload` is shared by the MCP and local read boundaries. DocumentManager enforces the whole-note cap and section escape hatch. Attachments pass the native type check and configured byte cap before bytes are read; zero disables the attachment cap. Missing notes fail explicitly. Live whole-note reads include native OKF sources; section and revision payloads retain their native shapes. Local values pass through the same Pydantic JSON conversion as MCP, including nested YAML dates and timestamps. JSON preserves the complete payload, including attachment base64. Human note output preserves lines while escaping terminal controls. Invalid read shapes fail before output, and diagnostics escape untrusted paths and headings. Human and agent attachment output contains metadata only; agent records mark omitted content explicitly.

The graph CLI exposes `links to`, `links from`, `links broken`, `links orphans`, `links hubs` and `links path` through the same runner and local vault lifecycle. `_cli_graph` reuses the reader command dispatcher for connection selection, narrow errors and output; `_cli_read` explicitly selects `vault.graph` for the six native methods. Graph lists retain native dataclass fields. Connection paths retain the MCP envelope: `found`, ordered `path` and `hops`; disconnected valid endpoints return `false`, `[]` and `-1`, while absent endpoints remain errors. Source and target are exact case-sensitive note identities. The native graph owns undirected shortest-path traversal and its depth clamp from 1 through 10. Link limits keep their native defaults, and broken-link folders retain root-only and subtree semantics. Graph reads disable embedding-provider resolution and vector sidecar loading in their local settings snapshot, so they never initialize an embedding model, build embeddings or modify a configured shared index. Reader similarity and context retain their stored-vector setup. Remote freshness remains the server observation; local freshness remains unknown.

The exact-query CLI registers `query metadata`, `query body`, `query note`, `query count` and `query aggregate` in `_cli_query`. Its shared boundary validates pure `NoteQuery`/`NoteGrouping` inputs before backend selection, preserving all simultaneous predicates. The exact-query snapshot clears embedding selection/path and summarization selection/key/endpoint before collaborator construction. Local dispatch extends the existing reader lifecycle rather than constructing another vault adapter: query pages receive native optional OKF annotations, while counts and aggregates remain exhaustive backend projections. Aggregate limits bound buckets only. `query note` fixes body scope, exact path, offset zero and limit one; no document pagination is exposed.

Query envelopes are validated before output, including native item/section shapes, coherent page counts, bucket counts and remote payload/metadata freshness agreement. Extra native fields remain intact. The generic renderer emits one object record with header count one, retaining native population and pagination receipts inside that object. Local adapters omit unknown freshness. Pure constructor errors exit two; library, transport and unexpected backend faults exit one, with unexpected faults receiving a safe diagnostic; interrupts exit130. No error falls back to another backend. Internal path ordering and literal pattern modes remain library-only.

The `query path` CLI maps a validated literal query, optional fuzzy flag, folder, indexed frontmatter predicates and limit to native `search_paths`. The CLI contains no matching algorithm or SQL. Local path reads disable embedding and summarization setup and ignore vector sidecars; configured indexes retain completed-build adoption and read-only ownership. Local items retain frontmatter and native optional OKF annotations, with unknown freshness. Remote calls retain the complete native envelope and observed freshness without opening a local vault.

Path JSON and human output retain the native object. Agent output emits one object record with `count=1`, independent of the item population. Only string `coverage` and Boolean `truncated` are also projected into the header using escaped JSON values; absent or malformed receipts are not projected. The object retains all fields, including coverage reasons. Approximate coverage and known-match output truncation remain separate native observations.

The CLI separates reading from writing (#2005). `register_read_commands` in `_cli_reader` registers `search` and every read-only command, and nothing it reaches writes the index, the stored vectors or the vault. The `admin` group in `_cli_admin` holds `index`, `reindex` and `embeddings import`; their former top-level names stay as hidden aliases that run the same command and name the new form on stderr. `serve` stays top-level because the template owns it and the image, compose file and unit call it. A client-only script (#2000) can mount the read registration alone; `tests/test_cli_structure.py` checks that it reaches no write command and that `_cli_reader` imports neither `_cli_admin` nor `cli` at load time. The local-vault helpers the read commands share are still imported lazily from `cli`.

Owned-store CLI commands report typed store-open failures on stderr and exit with code 1, both during construction and subsequent index work. A busy store keeps the command-specific stop-server and retry guidance. Unexpected exceptions remain visible.

## Configuration

### The config import floor (retired, #2355)

From #1259 to #2355, importing `markdown_vault_mcp.config` had to succeed with
only `fastmcp-pvl-core` and PyYAML installed, because the config-surface
generator re-executed itself under `uv run --no-project` with just those two,
for copier's `_tasks`, before any project virtualenv existed. With the template
detached (#2240) and the generator's introspection moving into this project
(#2289), the generator runs in the project's own environment instead, and the
floor and `tests/test_config_import_floor.py` are gone (owner's choice, recorded
on #2273). Function-local imports that kept `config_sections/` inside the floor
(the `markdown_vault_core.git` edge in `_assembly.py`, the OKF edge in
`vault_settings.py`) stay: they also keep `import markdown_vault_mcp.config`
cheap.

### Phase 1: Python API Only

Configuration is the `Vault` constructor. No config files.

### Phase 2: Environment Variables

For MCP server deployment:

| Variable | Description | Default |
|-|-|-|
| `MARKDOWN_VAULT_MCP_SERVER_NAME` | MCP server name shown to clients | `markdown-vault-mcp` |
| `MARKDOWN_VAULT_MCP_INSTANCE_DESCRIPTION` | Concise routing context that distinguishes this deployment | (none) |
| `MARKDOWN_VAULT_MCP_INSTRUCTIONS_EXTRA` | Deployment-specific behavioral policy added to the composed instructions | (none) |
| `MARKDOWN_VAULT_MCP_INSTRUCTIONS` | Deprecated: replaces the composed instructions entirely | composed text |
| `MARKDOWN_VAULT_MCP_DISABLE_APPS_UI` | Hide MCP-Apps UI tools (`browse_vault`, `show_context`) from the listing | `false` |
| `MARKDOWN_VAULT_MCP_SOURCE_DIR` | Path to markdown files; when absent the server starts but every tool fails naming this variable (managed git clones into it) | `/data/vault` |
| `MARKDOWN_VAULT_MCP_READ_ONLY` | Hide the write tools | `false` |
| `MARKDOWN_VAULT_MCP_WRITE_PROTECT_EXISTING` | Refuse a `write` over an existing file when no `if_match` is supplied; set `false` to allow blind overwrites | `true` |
| `MARKDOWN_VAULT_MCP_REPORT_UNRESOLVED_LINKS` | Add `unresolved_links` to `write` / `edit` / `append` responses: the links the call added that `get_broken_links` reports | `false` |
| `MARKDOWN_VAULT_MCP_INDEX_PATH` | SQLite index path | in-memory |
| `MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH` | Embeddings sidecar base path | beside `INDEX_PATH`, else in memory |
| `MARKDOWN_VAULT_MCP_INDEXED_FIELDS` | Comma-separated frontmatter fields to index into `document_tags` | none |
| `MARKDOWN_VAULT_MCP_TITLE_FIELD` | Frontmatter field used as the document title | `title` |
| `MARKDOWN_VAULT_MCP_SEARCHABLE_FIELDS` | Comma-separated frontmatter fields indexed into the FTS `summary` column | defaults to `INDEXED_FIELDS` |
| `MARKDOWN_VAULT_MCP_FOLDER_WEIGHTS` | Folder-prefix score multipliers (`prefix:weight,...`) | none |
| `MARKDOWN_VAULT_MCP_FTS_WEIGHTS` | Per-column BM25 weights (`column:weight,...`) | all `1.0` |
| `MARKDOWN_VAULT_MCP_EMBED_INPUT` | What reaches the embedding provider: `body`, `context` (title and heading) or `context+fields` (also the searchable-field values) | derived from `EMBED_CONTEXT` and `SEARCHABLE_FIELDS` |
| `MARKDOWN_VAULT_MCP_EMBED_CONTEXT` | Deprecated alias: with `EMBED_INPUT` unset, `true` means `context+fields`; beside `EMBED_INPUT`, `true` only refuses `body` | unset |
| `MARKDOWN_VAULT_MCP_REQUIRED_FIELDS` | Comma-separated required frontmatter fields | none |
| `MARKDOWN_VAULT_MCP_INDEX_EXCLUDE` | Comma-separated glob patterns for files the index leaves out (search, listings, embeddings, link graph); exact-path tools still reach them | none |
| `MARKDOWN_VAULT_MCP_EXCLUDE` | Deprecated alias of `INDEX_EXCLUDE`: logs a deprecation once; set to different patterns beside `INDEX_EXCLUDE` it fails at startup | unset |
| `MARKDOWN_VAULT_MCP_TEMPLATES_FOLDER` | Relative folder path for note templates used by `create_from_template` | `_templates` |
| `MARKDOWN_VAULT_MCP_PROMPTS_FOLDER` | Path to a directory of user-defined `.md` prompt files; each file becomes an MCP prompt (user prompts override built-ins by name) | disabled |
| `MARKDOWN_VAULT_MCP_VERSION_CONTROL` | What keeps the vault's history: `git`, or `none` for no history and no git command even inside a repository; `none` is refused with `GIT_REPO_URL` | `git` |
| `MARKDOWN_VAULT_MCP_GIT_REPO_URL` | HTTPS URL for managed git mode (clone + remote validation) | disabled |
| `MARKDOWN_VAULT_MCP_GIT_USERNAME` | Username for HTTPS token auth prompts | `x-access-token` |
| `MARKDOWN_VAULT_MCP_GIT_TOKEN` | Token/password for HTTPS git auth | disabled |
| `MARKDOWN_VAULT_MCP_GIT_PULL_INTERVAL_S` | Seconds between ff-only pull ticks | `600` |
| `MARKDOWN_VAULT_MCP_GIT_PUSH_DELAY_S` | Seconds of idle before git push (0 = push on shutdown only) | `30` |
| `MARKDOWN_VAULT_MCP_GIT_COMMIT_NAME` | Committer name for auto-commits; also the author name when no OIDC claim supplies one | `markdown-vault-mcp` |
| `MARKDOWN_VAULT_MCP_GIT_COMMIT_EMAIL` | Committer email for auto-commits; also the author email when no OIDC claim supplies one | `noreply@markdown-vault-mcp` |
| `MARKDOWN_VAULT_MCP_GIT_LFS` | Run `git lfs pull` on startup to resolve LFS pointer files | `true` |
| `MARKDOWN_VAULT_MCP_BEARER_TOKEN` | Static bearer token for simple auth; clients send `Authorization: Bearer <token>` | none |
| `MARKDOWN_VAULT_MCP_BASE_URL` | Server's public URL, required for OIDC auth and MCP Apps domain computation (such as `https://mcp.example.com`) | none |
| `MARKDOWN_VAULT_MCP_OIDC_CONFIG_URL` | OIDC discovery URL (`/.well-known/openid-configuration`) | none |
| `MARKDOWN_VAULT_MCP_OIDC_CLIENT_ID` | OIDC client ID registered with the provider | none |
| `MARKDOWN_VAULT_MCP_OIDC_CLIENT_SECRET` | OIDC client secret | none |
| `MARKDOWN_VAULT_MCP_OIDC_JWT_SIGNING_KEY` | Persistent JWT signing key (**required for Docker/Linux** to survive restarts) | ephemeral on Linux |
| `MARKDOWN_VAULT_MCP_OIDC_AUDIENCE` | JWT audience claim (required by some providers) | none |
| `MARKDOWN_VAULT_MCP_OIDC_REQUIRED_SCOPES` | Comma-separated OAuth scopes to request | `openid` |
| `MARKDOWN_VAULT_MCP_OIDC_ADVERTISED_SCOPES` | Scopes advertised to MCP clients in protected-resource metadata; required scopes are always added on top (pvl-core 4.11.3) | `openid offline_access` |
| `MARKDOWN_VAULT_MCP_OIDC_VERIFY_ACCESS_TOKEN` | Verify the upstream access token as JWT instead of the id token. Set `true` only when your provider issues JWT access tokens and you need audience-claim validation on that token | `false` (verify id token) |
| `MARKDOWN_VAULT_MCP_ATTACHMENT_EXTENSIONS` | Comma-separated allowlist of non-.md extensions, such as `pdf,png,docx`; case and a leading dot are ignored, so `PDF` and `.pdf` name the same type; use `*` to allow all non-.md files | common list (pdf, png, jpg, docx, …) |
| `MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB` | Maximum attachment size in MB, enforced by the `read` / `write` / `fetch` MCP tools (not the vault library); `0` disables the limit | `1.0` |
| `MARKDOWN_VAULT_MCP_MAX_NOTE_READ_BYTES` | Maximum bytes returned by full-document `read()` for `.md` files; raises `ValueError` if exceeded. `read(path, section=...)` for partial reads bypasses the cap. `0` disables the limit | `262144` (256 KB) |
| `MARKDOWN_VAULT_MCP_APP_DOMAIN` | Claude app domain for MCP Apps iframe sandboxing; auto-computed from `BASE_URL` via `_compute_claude_app_domain()` | derived from `BASE_URL` |
| `MARKDOWN_VAULT_MCP_EMBEDDING_PROVIDER` | `openai`, `voyage`, `ollama`, `fastembed` (only the first, third and fourth are auto-detected) | auto-detect |
| `OLLAMA_HOST` | Ollama server URL | `http://localhost:11434` |
| `MARKDOWN_VAULT_MCP_OLLAMA_MODEL` | Ollama embedding model | `nomic-embed-text` |
| `MARKDOWN_VAULT_MCP_OLLAMA_CPU_ONLY` | Force CPU-only inference | `false` |
| `MARKDOWN_VAULT_MCP_FASTEMBED_MODEL` | FastEmbed model | `BAAI/bge-small-en-v1.5` |
| `MARKDOWN_VAULT_MCP_FASTEMBED_CACHE_DIR` | FastEmbed model cache directory | FastEmbed default |
| `OPENAI_API_KEY` | OpenAI API key | none |
| `OPENAI_BASE_URL` / `MARKDOWN_VAULT_MCP_OPENAI_BASE_URL` | OpenAI-compatible API base URL (SiliconFlow, Together, internal gateways, …) | `https://api.openai.com/v1` |
| `OPENAI_EMBEDDING_MODEL` / `MARKDOWN_VAULT_MCP_OPENAI_EMBEDDING_MODEL` | OpenAI-compatible embedding model name | `text-embedding-3-small` |
| `VOYAGE_API_KEY` | Voyage AI API key | none |
| `MARKDOWN_VAULT_MCP_VOYAGE_MODEL` | Voyage AI embedding model name | `voyage-4` |

#### Example Configurations

**Obsidian vault (read-only)**:
```bash
MARKDOWN_VAULT_MCP_SOURCE_DIR=/home/user/Obsidian
MARKDOWN_VAULT_MCP_READ_ONLY=true
MARKDOWN_VAULT_MCP_INDEX_EXCLUDE=.obsidian/**,.trash/**
MARKDOWN_VAULT_MCP_EMBEDDING_PROVIDER=ollama
```

**IF Craft Corpus (strict frontmatter)**:
```bash
MARKDOWN_VAULT_MCP_SOURCE_DIR=/data/corpus
MARKDOWN_VAULT_MCP_READ_ONLY=true
MARKDOWN_VAULT_MCP_REQUIRED_FIELDS=title,cluster
MARKDOWN_VAULT_MCP_INDEXED_FIELDS=cluster,topics
```

**Obsidian vault (read-write, git-backed)**:
```bash
MARKDOWN_VAULT_MCP_SOURCE_DIR=/data/vault
MARKDOWN_VAULT_MCP_READ_ONLY=false
MARKDOWN_VAULT_MCP_INDEX_EXCLUDE=.obsidian/**,.trash/**,_templates/**
MARKDOWN_VAULT_MCP_GIT_REPO_URL=https://github.com/acme/vault.git
MARKDOWN_VAULT_MCP_GIT_USERNAME=x-access-token
MARKDOWN_VAULT_MCP_GIT_TOKEN=ghp_xxx
```

**Bearer token auth (simple)**:
```bash
MARKDOWN_VAULT_MCP_SOURCE_DIR=/data/vault
MARKDOWN_VAULT_MCP_BEARER_TOKEN=your-secret-token
```

**Obsidian vault with OIDC auth (Authelia)**:
```bash
MARKDOWN_VAULT_MCP_SOURCE_DIR=/data/vault
MARKDOWN_VAULT_MCP_READ_ONLY=true
MARKDOWN_VAULT_MCP_BASE_URL=https://mcp.example.com
MARKDOWN_VAULT_MCP_OIDC_CONFIG_URL=https://auth.example.com/.well-known/openid-configuration
MARKDOWN_VAULT_MCP_OIDC_CLIENT_ID=markdown-vault-mcp
MARKDOWN_VAULT_MCP_OIDC_CLIENT_SECRET=your-client-secret
MARKDOWN_VAULT_MCP_OIDC_JWT_SIGNING_KEY=your-random-secret   # required on Linux/Docker
```

#### Authentication

The server supports four auth modes:

1. **Multi-auth**: both bearer token and OIDC configured simultaneously; either credential is accepted (`FastMCP.MultiAuth`)
2. **Bearer token**: simple static token via `MARKDOWN_VAULT_MCP_BEARER_TOKEN` (only OIDC vars absent)
3. **OIDC**: full OAuth 2.1 flow via `OIDCProxy` (only bearer token absent; requires `BASE_URL`, `OIDC_CONFIG_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`)
4. **No auth**: server accepts all connections (default)

When both `BEARER_TOKEN` and the OIDC variables are set, the server uses `MultiAuth(server=oidc_auth, verifiers=[bearer_auth])` so that bearer-token clients and OIDC clients can connect to the same instance. `OIDCProxy` goes in `server=` so that `MultiAuth.get_routes()` delegates the OAuth authorization, token, and discovery endpoints to it; `StaticTokenVerifier` goes in `verifiers=`.

#### Bearer Token Authentication

Set `MARKDOWN_VAULT_MCP_BEARER_TOKEN` to a secret string. Clients must send an `Authorization: Bearer <token>` header with every request. Uses FastMCP's `StaticTokenVerifier`; no external dependencies or identity providers needed.

Best for deployments behind a VPN, in a Docker compose stack, or on a private network where full OIDC is unnecessary.

#### OIDC Authentication

When all four required vars are set (`BASE_URL`, `OIDC_CONFIG_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`), the server uses FastMCP's `OIDCProxy` to authenticate MCP clients via OAuth 2.1 + PKCE. The server auto-discovers provider endpoints from the OIDC discovery URL so no additional endpoint configuration is needed.

**Token verification:** By default the server verifies the upstream `id_token` (always a standard JWT per OIDC Core) rather than the `access_token`. This works with all providers, including those that issue opaque (non-JWT) access tokens (such as Authelia). Set `MARKDOWN_VAULT_MCP_OIDC_VERIFY_ACCESS_TOKEN=true` to revert to access-token JWT verification when audience-claim validation on that token is required.

**Token lifetime recommendations:** MCP clients do not reliably refresh tokens (see [Known Limitations](../deploy/authentication.md#known-limitations-mcp-oauth-token-refresh)). Configure all token lifetimes on your identity provider: `access_token: '8h'`, `id_token: '8h'`, `refresh_token: '30d'`. The `id_token` lifetime is critical when using `verify_id_token` mode; if shorter than `access_token`, the session dies at the `id_token` expiry regardless of the access token setting. Include `offline_access` in provider-side scopes for when clients support refresh.

**Authelia client registration** (in your Authelia `configuration.yml`):
```yaml
identity_providers:
  oidc:
    lifespans:
      custom:
        mcp_long_lived:
          access_token: '8h'
          id_token: '8h'
          refresh_token: '30d'
    clients:
      - client_id: markdown-vault-mcp
        client_secret: '$pbkdf2-sha512$...'   # hashed secret
        lifespan: 'mcp_long_lived'
        redirect_uris:
          - https://mcp.example.com/auth/callback
        grant_types:
          - authorization_code
          - refresh_token
        response_types:
          - code
        pkce_challenge_method: S256
        scopes:
          - openid
          - profile
          - email
          - offline_access
        token_endpoint_auth_method: client_secret_post
```

**Linux/Docker note:** FastMCP uses an ephemeral JWT signing key on Linux by default; every restart invalidates all client tokens and forces re-authentication. Set `MARKDOWN_VAULT_MCP_OIDC_JWT_SIGNING_KEY` to a stable random secret (such as `openssl rand -hex 32`) to persist tokens across restarts.

#### Attachment Support

The server supports reading and writing non-markdown binary files (PDFs, images, and so on) by overloading the existing MCP tools, with no new tool registrations.

**Extension-based dispatch**: `.md` files always follow the markdown path. All other extensions are treated as attachments if they appear in the configured allowlist.

Both sides of that comparison are normalized identically —
`artifact_suffix()` lower-cases the path's extension and drops the leading
dot, and `effective_attachment_extensions()` does the same to each configured
value — so `pdf`, `PDF` and `.pdf` all name one file type, whichever side they
are written on (#1239). A configured entry that normalizes to nothing (`.`) is
dropped rather than becoming the empty extension, which would otherwise
allowlist every extension-less file. The `*` wildcard is unaffected.

That decision has a single owner, `utils/content_kind.py` (#1235). It was
previously re-derived from the path string at roughly fifteen call sites whose
answers disagreed — some consulted the allowlist, others tested only the
suffix, and three different case policies were in use.

**Three axes** ride on the `.md` extension. All ask the same question and share
`is_note()`; what differs is what a *non-note* means, so they are documented
rather than collapsed into one tri-state:

| Axis | Meaning of non-note | Where |
|---|---|---|
| Artifact | an attachment | `ArtifactStore`, `DocumentManager` delete/rename/move, the transfer sink, the `read`/`write`/`fetch` tools |
| Folder | a directory scope | `DocumentManager.get_toc`, `SummarizeManager._expand_path`, `ConventionsResolver` |
| Indexability | not a candidate for the index | `IndexManager`, `EmbeddingsManager`, `utils.fs.iter_markdown_files` |

Routing the indexability axis through the same predicate narrows a future
non-markdown format to that one predicate plus the two glob defaults that
still spell the rule in another language (`scanner`'s `**/*.md` and
`tracker`'s comparison against it) — rather than a hunt through a dozen
spellings.

**Two divergences are deliberate and preserved** (#1240), recorded in that module:

- *Case.* Routing is case-sensitive. `SearchManager._attachment_info` is
  case-insensitive (`has_md_suffix`). `DocumentManager.read`'s note-size cap
  uses a third spelling and stays inline, because that method validates no
  extension at all — a file named `NOTE.MD` really does reach it.
- *Resolution.* Some callers take the extension from the raw caller string
  (before the traversal guard), others from the resolved path (after), as the
  checks made before a transfer link do. Symlinks make those differ, so nothing
  in `content_kind` resolves; each caller passes the object whose extension it
  means.

`is_attachment()` is **not** the routing test: the tool layer routes on
`not is_note(path)` alone, so a non-allowlisted file still reaches the
attachment branch and is rejected there with the error naming
`MARKDOWN_VAULT_MCP_ATTACHMENT_EXTENSIONS`.

**Storage**: `ArtifactStore` (`managers/artifacts.py`) owns artifact
validate/size/read/write/unlink/move. It is composed into `DocumentManager`
and shares that manager's write lock and `WriteNotifier` — the same objects,
following the #893 collaborator precedent — so artifact writes serialise
against note writes and `Vault.pause_writes` holds both still. `unlink` and
`move` return paths and fire no callback: `delete` and `rename` fire one after
their branch closes, for notes and artifacts alike.

It is a plain class, not a protocol, under the membership rule in
`interfaces.py`: one implementation, one consumer, no substitution need.
Artifacts also get no facet and no `vault.artifacts` accessor:
`read_attachment`/`write_attachment` are already reachable through
`vault.reader`/`vault.writer`, and a second public route would recreate exactly
the duplication this removed.

**Default allowlist**: `pdf png jpg jpeg gif webp svg bmp tiff docx xlsx pptx odt ods odp zip tar gz mp3 mp4 wav ogg txt csv tsv json yaml toml xml html css js ts`. The `.md` extension is always excluded regardless of configuration.

**Tool behaviour changes**:

| Tool | .md path | Attachment path |
|-|-|-|
| `read(path)` | returns `content` (the full raw file including frontmatter) + parsed frontmatter | returns `{path, mime_type, size_bytes, content_base64, modified_at}` |
| `write(path, content, frontmatter, content_base64)` | uses `content` + `frontmatter` | uses `content_base64` (base64-encoded bytes) |
| `list_documents(include_attachments=False)` | notes only (unchanged) | also returns `AttachmentInfo` entries with `kind="attachment"`, `mime_type` |
| `delete(path)` | removes file + index entries | removes file only (no index) |
| `rename(old, new)` | moves file + updates index | moves file only (no index) |
| `stats()` | includes `attachment_extensions` list | (none) |

Attachments are **not indexed or searched**: only direct path-based read/write/delete/rename. MIME type is detected via Python's `mimetypes.guess_type()` (no extra dependencies).

`ArtifactStore.read_bytes()` and `vault.reader.read_attachment_bytes()` return
validated raw bytes for byte-oriented consumers, including transfer downloads
and OKF bundles. The metadata-bearing `read_attachment()` retains its base64
content, stat-derived size and modification time, MIME type, and etag. The
separate stat-only size probe lets MCP reject oversized files before reading.

The cap is enforced by the `read`, `write`, and `fetch` MCP tools, the layer where attachment bytes flow through the LLM context as base64. The vault library's `read_attachment()`, `read_attachment_bytes()`, and `write_attachment()` accept any size, so out-of-band byte movement (such as an HTTP transfer route) is not gated by it. Set `MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB=0` to disable the limit. The default was tightened from 10 MB to 1 MB in #442 to keep LLM context bounded; most contexts can't survive a 10 MB base64-encoded attachment, so the old default was a silent context-blow-up. The error message names `MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB` as the knob to raise if the bytes are needed in context.

A parallel cap on whole-document `read()` for `.md` files (`MARKDOWN_VAULT_MCP_MAX_NOTE_READ_BYTES`, default 256 KB) raises `ValueError` with a message pointing at `read(path, section=heading)` for partial reads. Section reads bypass the cap because they return only the requested section, not the whole document.

**Etag without the body** (#2124). `read(path, include_content=False)`, and `ReaderFacet.read_etag(path)` beneath it, return only `{path, size_bytes, modified_at, etag}` for a note or an allowed attachment, at any size. The etag is the one a whole-file read returns and `if_match` checks: the lowercase hex SHA-256 of the file's raw bytes, frontmatter and any byte-order mark included, and therefore not a hash of `read`'s decoded `content`. This is the documented contract for that value, for notes and attachments alike; no second hash field exists beside it. Neither read cap applies, because no bytes are returned: the file is streamed through `hashlib.file_digest` in fixed-size chunks, so memory stays bounded, but the server reads the whole file on every call, which is the cost an operator pays for a large one. Paths are confined and allowlisted as `read` and `read_attachment` confine them (a note outside the vault or a non-regular file is not found; an attachment extension off the allowlist is refused). Size and mtime come from `fstat` on the file being hashed, so they describe the same bytes when a writer replaces the file meanwhile; an in-place writer can still race the hash, as it can race `read`. The flag combined with `section` or `revision` is refused: a section has no etag of its own, and a read at a revision carries none (see the version-control north star, which keeps a document's content version apart from a revision). The command-line `read` does not expose the flag.

#### MCP Apps

MCP Apps are browser-based views that MCP clients supporting the protocol can render inline (in a sidebar or panel) or fullscreen. They augment tool-based interaction with direct visual exploration.

**Resource URI**: `ui://markdown_vault_mcp/app.html`: the entire application is a single HTML resource registered with `visibility="app"`. This keeps it out of the standard tool list and exposes it only to clients that support the MCP Apps protocol.

**Display modes**:
- **Inline**: rendered in a client sidebar or panel alongside the conversation
- **Fullscreen**: rendered in a dedicated tab or window

**Sizing model** (#859): the app derives a size mode from the host's reported `containerDimensions` (part of the host context) rather than hard-pinning `height: 100vh`. A fixed height axis means the host owns the frame size, so the app fills it and scrolls internally; a flexible (`maxHeight`) or unbounded axis means the app controls its own height — it grows to content and, with the ext-apps SDK's `autoResize` enabled, reports its size via `size-changed` so the host sizes the iframe to it. The size mode is derived from the reported dimensions alone, not from `platform` (which only gates auto-fullscreen). This is what makes the views usable in a flexible or unbounded frame — as used by mobile inline hosts and sidebars — where a hard `100vh` collapsed content to the top of an over-tall iframe. The app also consumes `safeAreaInsets` (padding to clear mobile notches / system UI) and only auto-expands to fullscreen on first load off mobile (`platform !== 'mobile'`), where fullscreen has no reliable inline return path.

**Four views** are bundled in the single resource:

| View | `view` value | Description |
|-|-|-|
| Context Card | `context` | Note dossier: backlinks, outlinks, similar notes, tags, and last-modified time for the note in focus |
| Graph Explorer | `graph` | Interactive force-directed link graph of the entire vault; nodes are notes, edges are links |
| Vault Browser | `browse` | Searchable, filterable file tree for direct vault navigation without issuing tool calls |
| Note Preview | `note` | Full-width rendered markdown preview with a Contents popover, collapsible frontmatter properties and tags, copy-markdown / copy-vault-link controls, and action buttons |

**Primary tools** (visible to LLM, launch apps):

| Tool | Description |
|-|-|
| `browse_vault` | Opens the SPA with optional `path` and `view` (`context`, `graph`, `browse`, `note`); returns text summary for non-Apps clients |
| `show_context` | Opens the Context Card for a path; returns text summary for non-Apps clients |

**App-only tools** (`visibility="app"`): registered but hidden from the standard MCP tool list, serving MCP Apps clients only:

| Tool | Description |
|-|-|
| `_vault_context` | Returns full NoteContext JSON for the Context Card view, plus the `okf` annotation on an active bundle |
| `_vault_graph_neighborhood` | Returns `{nodes, edges}` for a note's link neighborhood |
| `_vault_graph_hubs` | Returns `{nodes, edges}` for the most-linked hub notes |
| `_vault_list` | Returns `{folders, notes}` for a vault directory |
| `_vault_read` | Returns note content, the `body` to draw, frontmatter, and metadata, `unread_frontmatter` (`reason`, `source`) for a block that does not parse, plus the `okf` annotation on an active bundle |
| `_vault_search` | Returns search results with snippets (default mode `hybrid`) |

**View navigation behavior**: backlinks, outlinks, and similar-note items rendered inside the Context Card are clickable, and a click loads that note's context **in the same Context Card view** rather than switching the active view. A dedicated "Open in Browser" button (`ctx-browse-btn`) is the only path that calls `navigateTo('browse', {path})` to switch into the Vault Browser. This supersedes any earlier wording that suggested item clicks themselves perform cross-view navigation; keeping the click in-view preserves an exploration flow without losing scroll position or the surrounding dossier.

**Accessible names** (#1754): the Vault Browser search input has the persistent name `Search vault`, including when populated. The Context Card starts hidden with a `Context` heading; that nonempty heading remains when the first request reveals the card before its response. Success replaces it with the note title or filename, later pending requests retain the previous title, and null results or failures hide the card.

**Host context updates**: the Graph Explorer calls `app.updateContext(...)` whenever the active note or the visible neighborhood changes, supplying the active path, title, visible node count, and visible link count. The exact wording of the string is an internal detail of the SPA; clients should read the structured fields (path/title/counts) rather than parse the string.

**Vendored dependencies** (bundled inline at build time via `scripts/vendor_spa.py`):
- `vis-network`: force-directed graph rendering for Graph Explorer
- `marked.js`: markdown-to-HTML rendering for note previews
- `DOMPurify`: XSS sanitization for all rendered HTML
- `@modelcontextprotocol/ext-apps`: MCP Apps SDK lifecycle and theming

**Web fonts** are the one dependency the app does not bundle inline: the "Paper"
theme's type families (Newsreader, Public Sans, IBM Plex Mono) load at runtime from
Google Fonts via a `<link>` in the shell, so the served `app.html` keeps a
single external network dependency. The font stacks declare system fallbacks, so
a load failure degrades to system fonts with no loss of function.

**Source layout and build**: the SPA is authored as partials under `src/markdown_vault_mcp/static/spa/` (`shell.html`, `styles.css`, `core.js`, and one `views/*.js` per view). `scripts/build_spa.py` assembles them into `static/app.src.html` via recursive `/*@@FILE:path@@*/` include markers, then `scripts/vendor_spa.py` embeds the vendored libraries into the served `static/app.html`. Both `app.src.html` and `app.html` are generated, committed artifacts; edit the partials, not the generated files. Each script has a `--check` mode enforced in pre-commit and gating merges in CI, so a stale artifact fails fast: `vendor_spa.py --check` runs in the template-owned ci.yml `lint` job (part of the required `CI Success` aggregate), while `build_spa.py --check` runs in the domain-owned `spa-source-check.yml` workflow (#942), whose "SPA source up-to-date" check the branch rulesets require via the `extra_required_checks` copier answer (template v5.4.0's domain seam).

**Module layout**: `_server_apps.py` is the template-owned MCP Apps scaffold. Its `DOMAIN-APP-TOOL-NAMES` / `DOMAIN-APP-RESOURCE` / `DOMAIN-APP-TOOLS` sentinel blocks keep the template's own text, list the vault's app-only tool names, and call into the vault's modules, so everything outside them stays byte-identical to the template skeleton. `_vault_apps.py` builds the app-shell `AppConfig` (`vault_app_resource_config`: `_compute_claude_app_domain` and `_CDN_RESOURCE_DOMAINS`) and holds the `GraphView`→SPA `_graph_view_payload` serializer; `_vault_app_tools.py` registers the vault's tools in place of the template's placeholders, with the template's `_app_tool_meta` for the app-only ones (#905).

**Domain configuration**: MCP Apps iframes are sandboxed to a specific Claude app domain. The server computes it from `MARKDOWN_VAULT_MCP_BASE_URL` via `_compute_claude_app_domain()` (in `_vault_apps.py`). Override with `MARKDOWN_VAULT_MCP_APP_DOMAIN` when `BASE_URL` does not reflect the actual hostname visible to the Claude client (such as behind a proxy, or on a custom domain).

| Variable | Default | Description |
|-|-|-|
| `MARKDOWN_VAULT_MCP_APP_DOMAIN` | (derived from `BASE_URL`) | Override Claude app domain for MCP Apps iframe sandboxing |

### Phase 3: Evaluate YAML

If multi-vault or complex per-vault settings are needed, add YAML
config using `pydantic-settings` for type validation and env var overlay.
Evaluate at deploy time, not before.

## Packaging

```toml
[project]
name = "markdown-vault-mcp"
requires-python = ">=3.11"
dependencies = [
    "python-frontmatter>=1.0",
    "pyyaml>=6",
]

[project.optional-dependencies]
mcp = ["fastmcp>=4,<5"]
embeddings-api = ["httpx>=0.25", "numpy"]
embeddings = ["fastembed>=0.3", "numpy"]
all = ["fastmcp>=4,<5", "httpx>=0.25", "fastembed>=0.3", "numpy"]
dev = ["pytest>=7.0", "pytest-cov>=4.0", "ruff>=0.1", "mypy>=1.0"]

[tool.uv]
# The single numpy bound while requires-python floors at 3.11: numpy 2.5.x
# is 3.12-only and its PEP 695 stubs abort mypy at python_version=3.11
# (#727, #1214).  Held here, not in the extras, so Renovate cannot rewrite
# it (#1216); check_pins.py enforces the exit condition.
constraint-dependencies = ["numpy<2.5"]  # until: fastmcp-server-template#547

[project.scripts]
markdown-vault-mcp = "markdown_vault_mcp.cli:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
```

Every third-party package a library module imports is declared here, in the
dependencies or in the extra that needs it, also when another dependency brings
it along. `pyyaml` is an example: `python-frontmatter` depends on it too. The
library needs none of the server's packages (`fastmcp`, `mcp`, `starlette`,
`typer`, `uvicorn`) to index, search, read, write, commit and close.
`tests/test_library_imports.py` checks both (#2018).

## Deployment

### Docker

The template's image: a `debian:trixie-slim` base with a uv-managed CPython 3.14
under `/opt/python`, `uv` for installs. The uv-managed CPython bundles its own
SQLite (3.53.1 at template v11.5.0), so the image no longer runs Debian's
3.46.1, which lacks the WAL-reset fix (template#829).
CI/CD, GitHub Actions, and PyPI publishing adapted from ifcraftcorpus with
minimal changes.

**Default volume layout**: two volumes: `/data/vault` (user content, bind-mount or
named volume) and `/data/state` (all internal state: SQLite index, embeddings,
FastEmbed model cache, OIDC proxy state via `FASTMCP_HOME`). The Dockerfile
sets `FASTMCP_HOME=/data/state/fastmcp` so OIDCProxy persists JTI mappings
and upstream tokens across restarts.

The [opt-in Docker recipe](../deploy/docker.md#separate-search-data-from-persistent-state)
keeps KV and FastMCP state persistent while separating the index, tracker,
local vectors and model cache. Search data can be rebuilt from the vault;
the model cache can be downloaded again.

**Entrypoint + gosu privilege drop**: the container starts as root and runs
`docker-entrypoint.sh`, which chowns `/data/*` to `appuser` (fixing
root-owned named volumes), then drops to non-root via `gosu` before
executing the application. Runtime UID/GID override via `PUID`/`PGID`
env vars (default 1000/1000). This is the same pattern used by official
PostgreSQL, Redis, and MySQL images.

Deployed behind **litellm MCP gateway + mcp-auth-proxy** (same as
ifcraftcorpus).

### Write + Git Integration

Startup validation reports `git --version` once per `RepoBootstrap` when a
Git repository is found, using `git_runtime_version` at INFO (#1312). The
five-second probe is diagnostic only: failure logs at DEBUG without changing
startup behavior. No-git mode skips it. This identifies the actual runtime;
it neither declares a supported minimum nor substitutes for a Git-version
matrix or verification of a published image's contents.

What git itself does at every point this section relies on it (how a push is
refused and in what words, credentials, URL forms, pathspec magic, `log -z`
framing, identity) is recorded with sources and dates in
[`reference/git-push-and-remotes.md`](reference/git-push-and-remotes.md),
[`reference/git-staging-and-commits.md`](reference/git-staging-and-commits.md) and
[`reference/git-history-queries.md`](reference/git-history-queries.md); this section records what the
project does with it and why.

A submodule or real nested repository inside the vault is read-only. The git
root is discovered once from `SOURCE_DIR`, so a submodule's notes are scanned like any folder while
every git command addresses the superproject, which refuses to stage them and
reports no history for them. Plain repositories may silently stage nothing.
A write there would land on disk and never be committed, so the existing
mutation checks refuse it with a `SubmodulePathError` naming the argument and
the repository (#1564, #1949): `write`,
`append`, `edit`, `delete`, `rename` (either path), the attachment writes, and
`move_folder` when `old_dir` lies in or holds a submodule or a moved file would
land inside one (a `new_dir` that merely holds one is fine). The OKF tools
refuse a `folder` inside a submodule and otherwise leave submodules out:
`okf_convert_links` skips their notes (logged
`okf_convert_links_submodule_notes_skipped`), and `okf_generate_index` never
writes their `index.md`, pointing at one only when the submodule ships its
own. These same refusal and skip rules cover plain nested repositories.
The gitlinks in the index (mode `160000`)
identify submodules, so a deinitialised submodule is refused too; `git/submodules.py`'s
`SubmoduleGuard` reads them again only when the index file changes. When git
cannot list them it logs `submodule_list_failed`, keeps the submodules it last
listed and asks again on the next write. The `err=` field of that line and of
`submodule_index_unknown` carries the engine's own account of the failure
(#2748). That fallback concerns gitlinks
only; live marker discovery remains independent of index listing failures.
The guard decides, caches and logs, and runs no git (#2503): it asks the
engine through `NestingPort`, described under "Facet protocols"
below. Plain repository discovery validates `.git` metadata with native
`rev-parse --resolve-git-dir`, consuming status only, strictly below the vault
root. Regular gitfiles up to Git's 1 MiB limit are first read as bytes, with
bounded allocation if they grow; read and Git launch faults propagate. Larger
markers and readable invalid markers remain inert. File and inside-only queries
check ancestors; holding queries walk the target, without
following directory symlinks or entering `.git` metadata, and stop at the
first repository. Inert markers do not hide real descendants. No filesystem
results are cached: marker creation/removal affects the next query even if
the outer index is unchanged. Containing boundaries precede holding-only
matches. Denied stat/walk inspection propagates as an I/O fault.
A vault in no repository (`submodule_guard_inactive`) refuses nothing.
Paths are compared after `resolve()`, so a symlink
into a submodule is refused, but case is not folded: on a case-insensitive
file system a path spelled `SUB/` is not recognised. A rename or folder move
whose backlinks come from a note inside a submodule goes ahead and leaves that
note unrewritten, logged at INFO as `link_rewrite_source_skipped
reason=submodule`; a `rename` names it in a best-effort `hint`, a `move_folder` in
`failed_links`. Hint inspection faults do not interrupt index updates or Git
notifications. A `move_folder` that would land a file inside a submodule is
refused before its collision check, naming that file.
The refusal applies in managed and commit-only mode; a vault outside a
repository, a read-only vault and a library `Vault` built without a store
refuse nothing, since nothing is committed there. `create_upload_link` and
`fetch` refuse a protected destination before minting a link or downloading
(#1950). What git does there is recorded in
[`reference/git-submodules.md`](reference/git-submodules.md); the rest of the
read-only behaviour is epic #1561 and writes are epic #1562.

Three git modes:

1. **Managed mode** (`GIT_REPO_URL` set): server owns git lifecycle.
   Startup clones into `SOURCE_DIR` if empty, or verifies existing `origin`
   matches the configured repo URL. Pull loop + commit + deferred push enabled.
2. **Unmanaged / commit-only mode** (no `GIT_REPO_URL`): server commits local writes if
   `SOURCE_DIR` is already a git repo, but never pulls or pushes.
3. **No-git mode**: when `SOURCE_DIR` is not a git repo, git callbacks no-op.

Backward compatibility: `GIT_TOKEN` without `GIT_REPO_URL` keeps previous
pull+push behavior against the existing checkout but logs a deprecation warning.

In managed/legacy push-enabled modes, `GitWriteStrategy` commits per **tool
call** and defers push to a background timer
(`MARKDOWN_VAULT_MCP_GIT_PUSH_DELAY_S`, default 30 s). After the idle period
elapses with no writes, all accumulated local commits are pushed in a single
`git push`. On shutdown the strategy's owner closes it (`VaultInstances.close()`
in the server and CLI), which flushes any pending push; `Vault.close()` has
drained the commits first (#1765).

**Commit scoping (#1264)**: the commit boundary is the MCP tool call, not the
file. One call that writes 2,595 files produces one commit, where per-file
commits produced 2,595 and serialised every concurrent write behind them.

There is no mode knob. #54 anticipated one, but the two boundaries differ only
where a call touches many files: an ordinary single-file write still commits
under that file's own path (`write: notes/one.md`), so ordinary writes read in
`git log` exactly as they did before. A folder move names its roots even when
it moves one file. What remains is the bulk case, which is
the defect #1264 reports rather than a preference to configure.

The library's operation for this is `Vault.group_writes(label)`, a context
manager that records the writes made inside it as one change (#3200).
`CommitScopeMiddleware` (`_server_commit_scope.py`) runs each `on_call_tool`
inside one, with the tool name as the label; when there is no vault to ask, the
call runs without a group. The operation binds a `CommitScope` — a
process-unique token, the label and the dispatcher that opened it — and
`WriteCallbackDispatcher.fire` snapshots it into the queue item. The worker
buffers writes by token and dispatches each group once, via `on_write_batch`,
for a store that declares `accepts_batch` on the `Versioner` protocol and for a
plain callback that set the attribute (`ACCEPTS_BATCH_ATTR`), producing one
commit subject of the form `<label>: N files` — or the single-file
`<operation>: <path>` subject when the call staged exactly one path. Folder
moves name their source and destination instead.

A recorded change has one author. When a write in a group has another author than
the one before it, the dispatcher first dispatches what the group holds and
starts a new batch with the same label (#3200). Every item of a batch therefore
has the same author, for a store and for a plain callback alike. A group in
which two authors take turns becomes one change per turn: merging per author
instead would reorder writes to the same file. The server never reaches this,
because one tool call has one caller.

The bytes a write stored travel with it through a third opt-in,
`ACCEPTS_WRITTEN_BYTES_ATTR` (`accepts_written_bytes`, #2726), so whatever
records the write need not read the file again. A callback that sets it
receives `written_bytes=` on a per-write call
(`WrittenBytesAwareWriteCallback`) and, on `on_write_batch`, a sequence with
one entry per item in the items' order
(`WrittenBytesAwareBatchWriteCallback`). `WriteBatchItem` stays four fields,
and a callback without the opt-in is called exactly as before.

- **Exact bytes.** The mutator hands over the bytes it wrote, under the vault
  write lock: a content write encodes its text once (`_text_bytes`) and
  writes and reports those bytes; an attachment write and a log repair
  report the bytes they were given; a link rewrite reports the encoding of
  the text it stored. The `content` text is not a substitute: an attachment
  passes `""`, and a moved note passes text read back without its byte-order
  mark and carriage returns.
- **Absence is `None`.** It means "not carried, read the file" and nothing
  more. A delete carries none. A moved file carries bytes only when the move
  also rewrote it (a note's own links). A write past the memory limit below
  carries none either, so `None` on a move is never proof that the file is
  unchanged. An empty `bytes` is an empty file.
- **Memory.** The dispatcher holds the bytes from the write until the
  callback returns, which for a batch is the end of the tool call plus the
  wait for the commit, and holds none for a callback that did not opt in.
  It holds at most 64 MiB at once (`_HELD_BYTES_LIMIT`, counted across
  queued and buffered writes); a write past that travels with `None` and is
  logged at debug (`write_callback_bytes_not_held`). #1265 dropped the
  written text from the batch because nothing read it; the limit keeps a
  call that rewrites a whole vault from holding it now that something does.
- **Subclasses.** `GitWriteStrategy` opts in only while `on_write_batch` and
  `__call__` are its own. A subclass overriding either may predate the
  keyword, so it sets `accepts_written_bytes = True` itself.

OKF content-write maintenance, index-listing refreshes, and single-note
rename backlink notifications mark their secondary writes with
`auxiliary_commit_writes`. The dispatcher snapshots this context beside each
queued write, not on the worker. It sends the primary paths through the
separate `ACCEPTS_PRIMARY_PATHS_ATTR` opt-in: existing batch callbacks still
receive the same two arguments and four-field items. When there is exactly
one primary path and its item stages successfully, Git names that note in the
subject while still committing every staged item. No primary, several primary
paths, or a failed primary stage retains the batch count. A direct batch caller
that supplies no provenance also retains its existing subject. Names and item
order never establish maintenance provenance; a user's own `index.md` write
is primary. This changes only the subject, not write authority or commit scope
(#1675). Rename subjects use the callback's existing `old_path` to name both
source and destination; callbacks without that path retain the destination-only
subject. The primary item carries its old path through subject selection,
without changing the callback tuple. A path fired more than once (a renamed
note whose self-link is rewritten) counts as one primary path, named by its
first item. A folder move binds its validated source and destination around the
writes it fires, and `fire` snapshots them beside each write. When one folder
move made every write of the group outside maintenance, the dispatcher binds
its roots on the worker during the batch callback, including through forwarding
overrides, without assigning callback writes to the finished scope. A group
that also did something else keeps its label and count (#3200).
The Git batch writer renders each root relative to the Git worktree in the
subject, or as an absolute path when it is outside that worktree, while
committing all moved and derived files. Unusual roots are quoted and escaped
on one line. Other batch callbacks keep their existing contract
(#2139).

Four properties this depends on:

- **The scope is captured in `fire`.** `fire` runs on the request's
  `to_thread` worker, whose copied context carries the contextvar. The
  dispatcher thread has no request context; it binds only the captured folder
  roots while invoking the batch callback and resets them afterward (#1218).
- **Grouping is keyed by token, not by queue position.** The queue is FIFO, but
  a shared server interleaves concurrent tool calls, and position-based
  grouping would fold two unrelated calls into one commit.
- **A write joins only an open scope of its own dispatcher.** The contextvar is
  shared by every vault in the process and copied into work that can outlive
  the block. A dispatcher that buffered under another's scope, or under one
  whose end marker it had already passed, would hold the write until the next
  drain. `current_commit_scope(owner)` skips both, and the write commits on its
  own (#3200).
- **A drain flushes open scopes.** `drain` is what the puller waits on before
  merging (#571); returning with a group still buffered would let the merge run
  over writes that are on disk but in no commit.

A write with no owning tool call — a background or startup write — still
commits on its own. A callback that does not set `ACCEPTS_BATCH_ATTR` is never
buffered at all: `fire` attaches the scope only for a callback that can consume
a batch, so a third-party callback keeps both its previous contract and its
previous timing rather than having its writes held back for a grouping it
cannot receive. Staging stays per item and scoped: a batch never widens
what a delete or rename sweeps in; only the commit is shared.

Startup recovery: `GitWriteStrategy` checks for unpushed local commits
(`git log origin/<branch>..HEAD`) on first invocation and pushes them before
accepting new writes. Uncommitted files are not safe to recover automatically:
they may belong to an operator, not the server. The server reports them and
never commits them at startup (owner ruling on #1678, 2026-11-16: report, not
commit). At construction with `repo_path`
or explicit lifecycle startup, the strategy inspects the full repository with
read-only `git status --porcelain=v1 -z`, including untracked but not ignored
files. Submodules (`--ignore-submodules=all`) and untracked plain nested
repositories do not count: the server never writes into either, and a
fast-forward that bumps a gitlink leaves the submodule checkout behind
(` M sub`, `docs/design/reference/git-submodules.md`), so they would hold
the condition open indefinitely. The cost: an operator's staged gitlink bump
is not reported either. Startup dirt opens an independent
`unrecorded_changes` health condition and logs `git_worktree_dirty` at
WARNING, before a startup pull. WARNING, not ERROR: the server keeps working,
and in a vault a person also edits the dirt is often their work in progress.
Commit-only vaults report it too. Successful remote operations cannot clear
it; only a successful clean status after a commit or during sync does so,
logging `git_worktree_clean`. A failed inspection leaves the condition
untouched and logs `git_worktree_check_failed` once per failing run. It is
retried at the first commit or sync after a 60-second back-off, also when
the first startup inspection failed, so a status that always times out
stalls the strategy lock once per back-off rather than once per commit. A
first successful inspection that happens after a commit can count a write
still waiting for its own commit as dirt; the next clean observation clears
it. Once clean, sampling stops to avoid labeling ordinary asynchronous
writes as leftover startup work. Health reads remain lock-free cached
observations; external repair is reflected at the next commit/sync check or
restart. Direct lazy callbacks without `repo_path` or a startup lifecycle
call do not claim to have observed the startup tree.

**Deferred push mechanics**: the timer and pending-flag state live in a
composed `PushScheduler` collaborator (`git/push_scheduler.py`, #893). It
holds an idle timer that resets on each write, run by the `Scheduler` it is
given (`THREAD_SCHEDULER`, a daemon thread, by default); after `push_delay_s`
seconds of idle, all accumulated local commits are pushed in a single
`git push`. The strategy's public `flush()` delegates to
`PushScheduler.flush()` (cancel timer + synchronous push); `close()` marks
the strategy closed (subsequent writes are ignored), stops the pull thread,
then calls `flush()`. The pull loop retries a failed deferred push via
`PushScheduler.do_push_safe()` after each tick (#957), and a webhook
delivery does so after its pull (#2506); both go through
`GitWriteStrategy.retry_pending_push()`. A backend can compose
`PushScheduler` with push and startup probe callables;
the default CLI path is unchanged (#1308).
Injected failures are sanitized before logging and health reporting. Like the
CLI, an injected startup failure permits local versioning without an automatic
startup retry.

**Sync health (`git/health.py`, #1287)**: a clone whose pushes are being
rejected keeps accepting writes — the commit lands, `read` serves it back —
so a client whose only route to the repository is this server believes it
saved work that never left the host. `SyncHealthTracker` is the single place
that remembers whether the clone is reaching its remote, and the MCP write
path reports it. The read-only `stats` tool and `stats://vault` resource
attach the same snapshot (#1293), so a monitor can see it without writing.
They read the published snapshot and run no git. Their own descriptions are
engine-neutral, per the version-control north star's "What callers see"; the
shared `remote` payload (reason codes and `detail` prose) is #2502's scope.
The snapshot is process-local and resets on restart, and absence is not proof
that the copies agree: an untracked outcome such as `remote_unreachable` leaves no
trace in it.

- **Fed from the outcomes, not the call sites.** `_pull_pipeline` and
  `force_push` own the strategy-wide lock and call the implementations under
  it (`_pull_locked`, `_push_locked`), so every pull and push outcome passes
  one place regardless of which entry point produced it; a pull that could
  not reconcile is reported from `_integration_failed`, inside `_pull_locked`
  and so under the same lock, where the engine's words are; the deferred and
  startup pushes report from `PushScheduler`. A dry run records nothing — it
  predicts a pull rather than observing one.
- **Outcomes are recorded before the lock is released.** The lock is what
  orders concurrent pushes (interactive against deferred) and concurrent
  pulls (the loop against `sync_now` or a webhook), so recording after
  releasing it let an earlier operation publish over a later one — an older
  push's success clearing the failure of the push that ran after it, which
  put a caller back to being told nothing while its commits were stranded.
  Reported on PR #1300; `tests/test_git_health.py` asserts the lock is held
  at each recording.
- **Push, pull and startup dirt are independent conditions.** Any one holds the clone
  unsynced, and `since` dates the outage rather than the surviving condition:
  it does not move when the older of two closes while the other still holds
  (also PR #1300). A successful pull does not clear a failed push: reading from the
  remote is no evidence that anything reached it, and that combination is the
  incident shape #1287 reports. Only outcomes that prove the clone cannot
  send (the push outcomes `failed` and `remote_has_newer`) or cannot
  reconcile (the pull
  outcomes `blocked_by_unrecorded_changes`, `not_combined` and
  `unrelated_history`) count;
  `remote_unreachable`, `no_remote`, `no_history` and `not_previewable` are
  not evidence of stranded commits.
  Startup `unrecorded_changes` takes precedence over remote reasons and uses
  distinct diagnostic prose that never claims the files were recorded.
  Clearing it reveals any remote failure still outstanding.
- **A caller and an operator are told in different words (#2502).** The
  `reason` of a snapshot, and so of the `remote` block on a write result and
  in `stats`, is the outcome word itself, or `unrecorded_changes`; the two
  `detail` sentences name no engine (north star, "What callers see"). The
  log lines keep the words an operator searches and alerts on:
  `reason=push_failed`, `reason=non_fast_forward`,
  `reason=conflict_resolution_failed` (for all three stranding pull outcomes) and
  `reason=uncommitted_changes`. `_PUSH_CONDITIONS` and `_PULL_CONDITIONS` in
  `git/health.py` map each stranding outcome to its log word, and
  `_WORKTREE_LOG_REASON` holds the fourth; neither vocabulary is derived
  from the other. An unrelated remote history therefore has a health reason
  of its own, where the log still files it with `not_combined`, and so does
  an advance that a file with unrecorded changes blocked.
- **Reads take no lock.** The snapshot is one immutable object swapped
  atomically. The strategy-wide lock is held across a whole fetch + merge, so
  reading health under it would make every write response block behind a
  pull.
- **The log marks transitions, and the push attempts behind them.** Entering
  the state logs once at ERROR (`git_remote_unsynced`), recovery once at INFO
  (`git_remote_resynced`). The transition carries a `cause=` field (the git
  stderr the outcome came with) because `push_failed` is the bucket every
  unrecognised message lands in and names a state rather than a problem
  (#1330). `SyncHealthTracker.push_failed` takes that detail as a second
  argument, and every call site passes it: the two in `PushScheduler`
  (deferred and startup) and `GitWriteStrategy._push_locked`, which reports
  the failure where it logs it: git's redacted stderr, cut at 200
  characters, for a failed push, and its own recovery sentence for a
  rejected one. Neither text is on the `PushResult`, whose `hint` the server
  writes (#2502). The pull side has the same field for the same reason
  (#1362): `conflict_resolution_failed` names a state, and the integration
  behind it can stop for a missing committer identity, a signing failure or
  a lock as readily as for a conflict the policy does not decide.
  `_integration_failed` hands the redacted stderr, or the policy's account
  of the conflict, straight to `SyncHealthTracker.pull_failed` with the
  outcome. The words go to the log and nowhere else: a `PullResult` carries
  the outcome and none of the engine's text (#2502), so neither the
  `sync_now` response nor a library caller receives it. `_record_pull`
  records a pull that applied.
- **A push attempt logs at the level of what caused it.** #1287 moved the
  per-attempt lines to DEBUG to stop a per-cycle warning from drowning the
  transition, and the rule that decides the level is whether the attempt
  fired on a timer or on a cause. The pull loop runs on a timer: a
  divergence it cannot integrate fails every cycle with no operator or
  caller action, which is how such lines drowned the transition in the
  reported incident, so the line quoting the failure
  (`git_integration_failed`) stays at DEBUG there. So does the pull loop's
  retry of a still-pending push (#957), which `retry_pending_push` marks
  with `do_push_safe(retry=True)`: a push that keeps failing would otherwise
  warn once per tick, indefinitely. A webhook delivery's retry (#2506) is the
  same call at the same level. `_pull_loop` calls
  `sync_once(timer_driven=True)`, which runs the pipeline as the
  `_LOOP_PULL` entry, while a pull that `sync_now(direction="pull")` or
  startup caused is one attempt per cause and logs the same line at WARNING
  with the redacted stderr (#1362).
  An attempt a write (`schedule_push`'s idle timer), a `flush`, or startup
  caused is one attempt per cause, so its rejection repeats once per burst of
  writes, and that line is the evidence retries are still happening (#1330).
  Hiding it at DEBUG left an operator on a deployment running at INFO unable
  to tell a clone still retrying from one that had stopped, or to see what
  git said. Those attempts log at WARNING with redacted stderr on the
  deferred and the startup path; the fetch leg was already there. An
  unexpected exception on either path (a bug, not a cycle) stays loud for
  its own reason. The guidance the incident produced still holds:
  alert on the transitions, not the attempts.

**Last synchronization (#3246)**: the same tracker dates the last exchange that
left this copy holding all the other copies had published, and
`attach_sync_state` adds it to `stats` and `stats://vault` as
`last_synchronized`. It is a date and not a failure report: the account holder
ruled git's terms out of the MCP surface (31 December 2026, #3246), so a
refused token and an unreachable remote both show as a time that stands still,
and the log tells them apart. No threshold decides when a failure counts. A pull that applied
dates it, "up to date" included. So does a push the remote took, because a
remote takes only revisions that build on all it holds. A dry run, a failed
attempt and a push with nothing to publish, which never contacts the remote,
leave it. The clone at startup does not date it; the pull at startup, which
runs when a pull interval is set, does.
The vault's own unpublished revisions stay with `remote`, and write results do
not carry the date. `Vault.synchronizes` tells "not yet" (`null`) from a vault
that never exchanges (no field). Like the snapshot, the date is read without
the strategy-wide lock and resets on restart.

Git CLI stderr in log fields is token-redacted and collapsed to one line so
line-oriented collectors keep each event together (#1349). Result hints and
details retain their existing redacted text and whitespace.

Every vault-mutating write tool passes its result through
`attach_remote_health`, which asks `Vault.sync_health()` and adds a `remote`
object while the clone is unsynced and adds nothing otherwise — the
`previous_revision` idiom, where absence says "nothing to report". It reports
health known at response time, never the fate of that write: the commit runs
on the dispatcher thread and the push is deferred, so no write result can
attest its own replication.
`sync_now` is exempt (it reports sync directly) and so is
`create_upload_link` (it returns a URL; its writes land through the upload
route). `tests/test_write_remote_health.py` partitions
`WRITE_TOOL_NAMES` so a new write tool forces that classification.

Whether a warning should ever escalate to refusing the write is left to
[#1299](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1299).

`GitWriteStrategy` is built from one `GitWriteSettings` object, positional or
`settings=`, and `None` means `GitWriteSettings()` (#1569). The constructor
has no parameter per setting, so a new setting is a new settings field and
never widens the signature; a former flat keyword such as `token=` is an
ordinary `TypeError`. `repo_path` stays a direct keyword. The
`git_write_strategy()` factory is removed. Settings exclude the token from
`repr`.

**Strategy collaborators (#893)**: `GitWriteStrategy` composes the
collaborators extracted from the class, following the Versioner/Syncer
seams of the decoupling-and-layering study (#879), plus the sync-health
tracker described above (which the scheduler also holds):

- `RepoBootstrap` (`git/bootstrap.py`) — managed-repo clone/validation
  (`ensure_managed_repo`), the SSH-vs-HTTPS remote-protocol check for token
  auth (`check_remote_protocol`), startup validation (`validate_startup`),
  and the memoised git-root discovery (`ensure_git_root`). It owns the
  single copy of the discovered `git_root`, which the strategy and the
  scheduler read through it. It decides and runs no git (#1310): the
  clone, the read of the `origin` address and the version probe are asked
  of the vault's engine builder (#2749, below), which it also holds as the
  single copy the strategy and the scheduler read.
- `PushScheduler` (`git/push_scheduler.py`) — see above.
- `SyncHealthTracker` (`git/health.py`, #1287) — see above.

`RepoBootstrap` and `PushScheduler` receive the strategy-wide lock — the SAME
object — so the documented lock-ordering contracts of the pull/write paths
(`_pull_locked` requires the lock held; `_quiesce_writes`
drains before the lock is taken) are unchanged. `SyncHealthTracker` is the
one collaborator that does not take it: it serialises its own writes on a
private lock held only for a dict update and a log call — never across a git
subprocess or another component's lock, so recording an outcome from inside
the strategy lock cannot deadlock — and its reads take no lock at all.

**Facet protocols (`git/interfaces.py`, #1229)**: the concerns are also
expressed as protocols, so each consumer depends on the surface it uses
rather than on the concrete class:

- `HistorySource` — `get_file_history` / `get_file_diff`.
- `RevisionReader` (#1137) — `get_file_at_ref` / `committed_revision`. Kept
  separate from `HistorySource` for the reason that split exists at all: a
  backend that can answer "what changed, and when" need not be able to hand
  back the bytes a note held at a commit, and folding the two together would
  make the narrower capability inexpressible. `GitQueryManager` holds a
  `HistorySource` and gates the revision surface on an `isinstance` check
  against this protocol.
- `UnrecordedPathAnswers` (#2686) — `absent_at_ref` / `require_diff_base`:
  the part of a history tool's answer for a path never recorded that depends
  on the revision alone, so a path the server does not serve is answered
  without the store being asked about it. Kept out of `HistorySource` and
  `RevisionReader`, which are exported and `runtime_checkable`: widening
  them would turn a store that implements them today into one without
  history. A store without it gets `diff_of_missing`'s empty diff and the
  note not-found refusal.
- `Syncer` — pull/push (`force_pull`, `force_push`, `sync_once`,
  `retry_pending_push`), the loop
  lifecycle (`start`/`stop`/`flush`/`close`/`set_write_quiescer`), and the
  repository reads a caller that synchronises needs (`is_managed`,
  `resolve_force_repo`, `current_revision`).
- `SyncTimeReporter` (#3246) — `synchronizes` and `last_synchronized`. Kept out
  of `SyncHealthReporter` because that is exported and `runtime_checkable`:
  widening it would turn a store that implements it today into one that
  reports no health.
- `SyncHealthReporter` (#1287) — `sync_health`, and nothing else. Kept out of
  `Syncer` because the write path needs to *ask* whether replication is
  working without being able to drive it, and a store that replicates by some
  other mechanism can answer this without implementing pull, push, and the
  loop lifecycle.
- `Versioner` — recording a write, and everything the write-callback
  dispatcher asks of a store to do it (#1308): the per-write `__call__`, the
  batch entry point `on_write_batch`, and the five flags `accepts_old_path`,
  `accepts_principal`, `accepts_batch`, `accepts_primary_paths` and
  `accepts_written_bytes` (#2726). All are required members, so a store
  written to the protocol declares whether it batches. The flags are
  declared as read-only properties, which a class attribute and a computed
  property both satisfy; `GitWriteStrategy` uses both. A store with
  `accepts_batch` false still defines `on_write_batch`, which is never
  called; one with it true still gets `__call__` for a write outside a tool
  call. Both methods declare every keyword, and the dispatcher passes a
  keyword only where the matching flag is true. The module still imports
  nothing at runtime beyond `typing`.
- `VersionedStore` — all of them, which is what `Vault` holds.

The dispatcher tells a store from a plain callback with
`isinstance(on_write, Versioner)` and reads a store's flags as declared. For
any other callable the same names stay optional attributes, read with
`getattr` and taken as false when absent, so a three-argument function is
still a valid `on_write`. Grouping one tool call's writes is the dispatcher's
decision for every store, after the version-control north star's "Policy
above the engines, mechanism below", which lists "when the server records on
its own" as policy. The store says what it can take. Adding the members
narrows what `isinstance(..., Versioner)` and `isinstance(...,
VersionedStore)` accept: a store written before them is no longer one until
it declares them.

That closes the three seams #1308 named: the push is an operation of the
engine, the setting below chooses the engine, and batching is on the protocol.

Config assembly returns a `GitWriteStrategy` through `_build_git_strategy`, the
single construction point of the store. The engine inside the store has a
single construction point of its own, the engine builder described below
(#2749). `GitWriteSettings.version_control` names the builder, and the server
fills it from `MARKDOWN_VAULT_MCP_VERSION_CONTROL` (#2516, #2020). What
remains of backend selection is the libgit2 value of that setting (#1309).

Below those caller-facing protocols sits the engine port (#2513), after the
version-control north star's "Policy above the engines, mechanism below".
`git/_engine.py` declares `ReadingPort`: resolving a revision, listing the
changes recorded for a path, listing and describing revisions, returning
what a revision stores, and rendering the difference between two states.
`git/query.py` is the policy above it and runs no git command (#2714); a
test parses the module and fails if it imports `subprocess` or a git runner.
The policy
for reading a note at a revision (`get_file_at_ref`, `absent_at_ref`,
`require_diff_base`, `committed_revision` in `git/query.py`) decides what is
accepted, followed and refused, and calls only the port. So does the policy
that works out a note's names (#2719): `_lineage`, `_name_segments` and
`resolve_path_at_ref` decide which record is the note's creation, which
rename moves the walk, which merged branch is walked and where a name stops
being the note's, from three port operations. `revisions_changing` lists the
revisions that changed a path with the changes each recorded, either along
every line or along first parents only; `parents` names a revision's parents;
`changes_between` compares two revisions. Each policy function keeps its own
answer to a failing engine: an unknown lineage, no names, no parents, no
rename. Listing a document's history is policy over the port as well (#2720):
`get_file_history` decides the date window, the limit, whether a query is a
note or a subtree, which commits are the note's own, which earlier names to
list and within which revisions, the order of the result and the vault prefix
stripped from each path. It lists through `revisions_under` (a subtree, with
the paths each revision changed), `revisions_following` (one note, followed
through its renames), `revisions_touching` (the revisions that changed a path
under one name, from a start revision and leaving out the ancestors of
others) and `describe_revisions` (exactly the revisions named, ordered by the
engine). Each listed revision is a `RevisionInfo`: identifier,
date, author, subject and paths; the cap and the two date bounds
travel together as a `Window`. `revision_before` resolves a
date to the newest revision at or before it, for a `since_timestamp` diff. A
failed supplement (`_segment_shas`, `_history_entries_for`) adds nothing; a
failed main listing is the caller's `ValueError`. Comparing revisions is
policy over the port too (#2714): `get_file_diff` decides the base (the
caller's revision, or the one a timestamp resolves to), what an unborn
history and an unknown revision answer, which names to compare under, the
order and the limit of a per-commit diff, when a binary change is summarized
and where the text is truncated. What is compared travels as a `Comparison`:
a path, an earlier and a later revision (`None` for the later one's first
parent and for the current state), the earlier name where the document had
another, and whether the earlier side is the engine's `empty_state`, which
is what a note created inside the range or by a parentless revision is
compared with. `is_binary` classifies a comparison and `render` returns it
as a patch or a summary; `render_first` returns what a parentless revision
introduced, which the policy asks for when `render` fails and `has_parent`
says there is no parent. `revisions_since` lists the revisions after the
base with the name the note had at each; `outline_revisions` and
`order_revisions` describe and order the revisions the earlier names add,
and a failure of either adds nothing. `GitCliEngine`
(`git/_cli_engine.py`) is the first implementation and owns git's argv and
output framing for those operations, including the spelling of the current
state, a parent and the empty tree. The port speaks in history-relative
paths and opaque revision identifiers, raises `EngineError`, a `ValueError`,
when the engine fails, and never raises a refusal; the policy falls back
only on `EngineError`, so any other exception, undecodable output among
them, propagates. A failed `render` carries only the engine's own account,
and the policy's `ValueError` says what was being compared. Two things
cross the port unread. `_lineage`, the two main listing calls,
`revisions_since` and an aggregate comparison that crosses no rename ask by
absolute path, as they did before the port, so that the lineage walk matches
the listing's own `git log` exactly. A date bound is the caller's own text,
which the engine interprets: git reads any date expression and rejects
none. The rename similarity threshold is product policy and is stated once
on the port, `RENAME_SIMILARITY_PERCENT` (30, #338, #1297); an engine
applies it wherever it detects a rename, and the git engine derives
`--find-renames=30` from it.

Recording has a port of its own, `RecordingPort` (#2725), beside the reading
one. The policy stays in `git/strategy.py`: `_record_write` and
`_record_batch` decide which writes form one revision, that a batch item the
engine fails on is logged (`git_stage_failed`) and left out while the rest
are recorded, that a single write lets its failure out to the caller's
handler, that a write with nothing to record or no change records nothing,
and what the subject says; `_record_accepted` resolves the committer and the
author, sanitises them and decides whether the author is named apart. The
port has three operations. `accept` takes one `PendingChange` (a `put`, a
`remove`, or a `move` with its previous path, and optionally the `content`
the file now holds) and returns a receipt, or
`None` when the engine has nothing to record for it; `differs` says whether
the accepted changes differ from what is already recorded; `record` records
them as one revision with a message, a committer and an optional author. A
receipt (`Accepted`) is the engine's own and the policy hands it back
unread. A `move` whose previous path is unknown, the callback form that
predates #894, is the one change that widens a revision: the engine takes
on every change it can see and the receipt says so. `GitCliEngine`
implements the three with git plumbing (#2727): `accept` stores a change's
bytes as an object, `differs` compares the accepted entries with `HEAD`, and
`record` commits them from a private index and then sets them in the live
one; the recording paragraphs under "`on_write` callback" above describe the
mechanism, the refusals and the one remaining read of the working tree. A
failed command surfaces as `EngineCommandError`, an `EngineError` that
carries the command, its exit status and its stderr for the strategy's log
lines, which are unchanged; a refusal is its subclass `EngineRefusal`.
Recording takes absolute paths, as some reading operations do. The policy
puts the bytes a write stored on `PendingChange.content` (#2726); `None`
means the engine takes the file as it finds it.

Exchange has the third port, `ExchangePort` (#2736), after the north star's
"Exchange history with other copies". The sync policy stays where it was:
`_pull_locked` and `_push_locked` in `git/strategy.py` and `PushScheduler`
in `git/push_scheduler.py` decide when history is exchanged, what the two
copies' states mean (nothing to bring in, only ahead, behind, diverged), what
a dry run predicts, every `PullResult` and `PushResult`, every outcome
and log line, health recording, write quiescing, the lock, when LFS content
is fetched, and the push delay and retry. The port gives them `receive`
(bring in what the other copy recorded), `counterpart` (the engine's name
for the other copy's line of this history, or `None` when there is none)
and `received_revision` (where that line stood when last received),
`current_revision`, the two comparisons the classification is built from,
`descends` and `revisions_beyond`, `advance` (move the vault forward to a
received revision that descends from where it is), `receive_content` (the
content kept apart from the history, which is Git LFS), `has_unpublished`
and `publish`. `GitCliEngine` runs the commands the policy ran before, with
the same arguments: `fetch origin`, the `origin/<branch>` then `origin/HEAD`
resolution of `resolve_tracking_ref`, `rev-parse`, `merge-base
--is-ancestor`, `rev-list --count`, `merge --ff-only`, `lfs pull`, `log
--oneline <ref>..HEAD` and `push origin`. Credentials reach `receive` and
`publish` through the environment the engine is constructed with: the
policy builds and cleans up the `GIT_ASKPASS` environment exactly where it
did, and asks for one engine per environment. A failed command is an
`EngineCommandError` carrying git's stderr, which the policy redacts, logs
and classifies (`push_failure_reason`) as before. `descends` raises when
the engine cannot tell, which the policy logs (`git_merge_base_failed`) and
counts as no fast-forward; `revisions_beyond` raises a plain `EngineError`
whose text is the engine's answer when that answer is no number, which the
policy logs and counts as zero. Two things are deliberately left as they
were. The counterpart is a git ref name that the policy passes on unread.
And `current_revision`, `force_pull` and `force_push` still
let a failed read of the current revision or a failed count out as
`subprocess.CalledProcessError`, converted from the engine's error, because
their callers outside `git/` catch that type.

Integration is on the port as two operations (#2741), after the north
star's "Integrating divergence". `integrate(revision, other)` joins two
revisions away from the served files and returns an `Integration`: an
opaque receipt for the merged state, and a `Conflict` for each path that
could not be joined. A conflict names the path, what each of the common
ancestor, this copy and the other copy holds there (a `Stored` object
identifier and mode, or nothing), and a kind the policy branches on:
`contents`, `removed` (one side removed the file), or `other` with the
engine's description. `record_integration` records the receipt as one
revision whose parents are this copy's revision and the other copy's, in
that order, and returns its identifier without moving the vault; `resolved`
is a list of `Standing` entries, each saying what stands at a path (a stored
object, new bytes, or nothing), and the engine refuses to record while a
conflict has none. `advance` then moves the vault in one step. The engine
stays stateless. `GitCliEngine` runs `git merge-tree --write-tree -z` and
`git commit-tree`; the behaviour both rely on is in
`docs/design/reference/git-merge-plumbing.md`. The kind is derived from
`merge-tree`'s stable conflict-type strings and not from the stage entries,
which are the same for different kinds. `commit-tree` runs no hook, which
the account holder accepted on #2515; the engine passes the identity in the
environment and adds `-S` when `commit.gpgsign` is set, since `commit-tree`
does not read that setting. `merge-tree --write-tree` needs git 2.38: an
older git prints the command's usage and exits 129, which the engine
reports as a refusal naming the version. `integrate` refuses, as recording
does and through the same check, while another process's rebase or merge is
unfinished or `HEAD` is detached. A git directory the check cannot inspect
is a refusal too, from the same check: "cannot tell" is never read as
"nothing unfinished", so a pull reports `not_combined`, logs
the reason and moves nothing. `advance` runs that check as
well (#2744), since it is the step that moves the vault, so a pull that only
fast-forwards is refused in the same states with "not advanced: ..." as the
logged reason. The check runs once more before the advance that follows an
integration, where it finds what `integrate` found. It reads the git
directory in the server's own environment, not the one the engine was
constructed with, as it does for a recording.

Only the engine and its runner run git (#1310, #2503), after the north
star's "no part of the server runs the git command line outside an
engine". `git/_cli_engine.py` holds every git argv; `git/_run.py` is the
runner it is built on, which also finds the repository around a path
(`_find_git_root`) for the git command line's engine builder. No other module in
the package launches a process, except `managers/text_replace.py`, which
runs the regex worker in a Python interpreter;
`tests/test_git_only_in_the_engine.py` scans every module for it. Modules
that still import `subprocess` do so for its exception types alone:
`current_revision`, `force_pull` and `force_push` keep letting a
failure out as `CalledProcessError`, as their callers expect. The calls that
moved last each got an operation named for what the policy asks:

- `RecordingPort.has_unrecorded_changes(timeout)` answers whether the vault
  holds changes that are not recorded, leaving nested histories out.
  `_observe_worktree` keeps the 10-second bound, the back-off and its log
  lines, and reads any failure as "not known"; the engine lets out what its
  mechanism raised, so the logged error type is the one it was.
- `ExchangePort.line_name()` named the line of history the vault is on.
  Nothing above the engine asked for it once `sync_now` stopped returning
  a `branch` (#2502), since a caller is not told what the engine calls the
  line, so the operation was removed.
- `NestingPort` is the fourth port, after the north star's "Each path
  belongs to exactly one history, and the model answers which one".
  `nested_histories()` lists the paths the history records as nested
  histories (git's gitlinks), `nesting_record()` names the file whose change
  means that list may have changed (git's index file), and
  `is_history_root(directory)` says whether a directory is the root of a
  history of its own, which for git includes the strict gitfile read.
  `SubmoduleGuard` takes an optional `history_of` callable that returns the
  engine for the vault directory, or `None` where there is no history; the
  default asks the default builder where the history around it is rooted and
  for the engine of that root, and returns `None` where that engine keeps no
  history (`history_through`).
- Three operations are on `GitCliEngine` and on no port: `clone` and
  `runtime_version`, which need no repository, and `origin_address`. Only
  `RepoBootstrap` asks them, through the engine builder, and what it
  decides with the answers (the
  managed-mode address comparison, the SSH-versus-HTTPS refusal) is about
  git remotes, not about the model.

One place builds the engine for a vault (#2749): `git/_engines.py`. An
`EngineBuilder` returns the engine for a history root and an environment
(`engine(root, env)`, typed as `Engine`, the four ports together and the
question `keeps_history()`), and
answers the four questions asked before a root is known to hold a usable
history: `history_root`, `clone`, `origin_address` and `runtime_version`.
`GIT_COMMAND_LINE` is the default builder, and the only name
outside `git/_cli_engine.py` that reaches `GitCliEngine`; the structural
test fails any other module that imports or names it.

One setting names the builder (#2516), after the north star's "Which engine
records that history is chosen per vault": `GitWriteSettings.version_control`
in the library (#2020), which the server fills from
`MARKDOWN_VAULT_MCP_VERSION_CONTROL`. Its values are `git` (the default,
`GIT_COMMAND_LINE`) and `none` (`NO_VERSION_CONTROL`), the type
`VersionControl`; the settings refuse any other. `engine_builder` maps a value
to its builder from one registry, so a further engine is one entry there and
one value in `VersionControl`. The server repeats the values in
`config_sections.git.VERSION_CONTROL_VALUES`, because its configuration
cannot import the `git` package; a test holds the three lists equal.

The real-repository scenarios hold every engine to the same behaviour
(#2517, after the north star's "A rule written once holds for every
engine"). `tests/test_git_scenarios.py` and
`tests/test_git_scenarios_exchange.py` arrange real repositories and
clones with git, run the store, and inspect the result from outside. They
name no engine:
`tests/fixtures/git_engines.py` builds each store through `engine_builder`,
once for every value in `VERSION_CONTROL_VALUES`. A scenario needs a
history, so the fixture asks the engine built for a repository
`keeps_history()` and skips a value whose engine keeps none, giving that
as the reason; no value is recognised by name. A further engine therefore
joins the suite by being registered: its scenarios are collected and run
with no edit to them. One test states, for each registered value, whether
its engine keeps a history (`git` yes, `none` no), and fails for a value it
does not list, so the answer for a new engine is written down and not
inferred. The scenarios arrange and inspect a git repository, so they hold
an engine whose history is one; an engine that keeps its history elsewhere
needs scenarios arranged for it.

- **`none`.** `NoVersionControl` answers every question without a process:
  no directory is in a history (`history_root` returns `None` without
  looking), every root gets the no-history engine, there is no `origin`
  address, and a clone is declined. A vault with `none` therefore behaves as
  a folder in no repository does, even inside one: nothing is recorded,
  history and diffs are empty, a revision read is refused, there is no pull
  loop, push or startup probe, and the submodule guard refuses nothing.
- **What `none` excludes.** `none` with `GIT_REPO_URL` is a
  `ConfigurationError` at startup (`GitConfig.__post_init__`): managed mode
  clones a repository. `none` with `GIT_TOKEN` or the commit identity
  settings is accepted and those settings are unused, as they are for a
  folder in no repository.
- **One mode rule.** `GitConfig.synchronises` says whether the vault is
  exchanged with another copy (a repository URL or a token, and version
  control not `none`). Config assembly, the vault settings' pull interval
  and the webhook's startup warning read it.
- `RepoBootstrap.engines` holds the vault's builder, one copy beside the
  root it memoises. `GitWriteStrategy._engines` and the push scheduler read
  it there, so replacing it on the strategy replaces it for every
  collaborator. The constructor hands the bootstrap the builder that
  `version_control` names, or the one in `GitWriteSettings.engines` when a
  test passes its own, so it is in place before the strategy's own
  constructor clones, reads `origin`, probes the version or inspects the
  working tree.
- Inside the strategy every engine comes from one of three seams,
  `_recording`, `_exchange` and `_reading`, each of which asks the builder.
  The commit path asks `_recording` too; before #2749 two call sites on it
  constructed the engine themselves and bypassed the seam.
- `git/query.py`'s entry points take the builder as an `engines` keyword
  and ask it where they constructed an engine before, after building the
  `GIT_ASKPASS` environment they still own and clean up. The strategy
  passes its own.
- Module-level helpers that have no strategy to ask default to
  `GIT_COMMAND_LINE`: `_stage_and_commit`, the scheduler's `_push` and
  `_has_unpushed_commits`, `query.resolve_path_at_ref`, and
  `SubmoduleGuard`'s `history_of`. `Vault` asks its store for the guard
  (`GitWriteStrategy.submodule_guard`, which hands the guard the store's
  builder) and builds the default guard for a store without that method;
  `VersionedStore` has no member for it.

A vault whose folder is in no repository has an engine too (#2748), after
the north star's "It is an engine in its own right: it records nothing, has
no history, and says so". `git/_no_history.py` holds it, `NoHistory`, with
one instance, `NO_HISTORY`. It implements the four ports with the answers
that follow from having no history: no name is a revision, nothing is
recorded, there is no line to exchange with, nothing to receive or publish,
and no nested history. Where an operation needs a revision it cannot have
(`current_revision`, `record`, `integrate`, `advance`, reading
stored content, rendering a comparison, its `root`) it declines with an
`EngineRefusal` that says so in the model's terms. It runs no process and
reads no file.

- **The builder decides.** `EngineBuilder.engine(root, env)` takes `None`
  for "the folder was found in no history" and returns the no-history engine
  for it. The memo of the root stays where it was:
  `RepoBootstrap.ensure_git_root` asks the builder once
  (`history_root`), from the first path it is asked about, and never
  retries a "none". `clone`, `origin_address` and
  `runtime_version` are unchanged: managed mode asks them only of a
  repository it requires, and startup validation asks them only after the
  engine has said it keeps a history.
- **The one question.** `Engine.keeps_history()` is how an engine "says so
  when asked". It is not `ReadingPort.has_history()`, which asks an engine
  that keeps a history whether anything is recorded in it yet. The policy
  asks it only where a vault without history has an answer of its own that
  the engine's other answers would not produce:
  - `query.get_file_at_ref` and `absent_at_ref` refuse, before the revision
    is looked at, with the text they always had;
  - `query.get_file_diff` is empty and `require_diff_base` refuses nothing,
    where an engine with a history would refuse a base that names no commit;
  - `query.committed_revision` is `None` before the path is placed in a
    history it is not in;
  - a write logs `git_repo_not_found` at DEBUG and records nothing;
  - `sync_once`, `start` and startup validation do nothing: no working-tree
    inspection, no version probe, no "no remote ref" line, no pull loop.
- **What follows from the ordinary answers.** `query.get_file_history` is
  empty because the engine has no history, the same answer a repository
  with no commit gives.
- **A forced sync and a head read** (#2748; the account holder's answer of
  9 December 2026 on #2516: "Your proposal is fine"). These ran the git
  command line in the vault's folder and let its failure out as
  `CalledProcessError`. A vault that keeps no history now answers, and no
  command runs:
  - `force_pull` returns `applied=False` with empty revisions and the outcome
    `no_history`, and `force_push` returns `applied=False` with the outcome
    `no_history` too (#2502; it was `no_remote`) and a hint that says the
    vault keeps no history. Neither is
    evidence of an outage: the sync-health tracker ignores both, and neither
    entry point records anything there, takes the lock or logs. A disabled
    pull still answers `pull_disabled` first. The webhook logs a
    `no_history` pull as `webhook_no_history` at WARNING, and does nothing
    after it, as for a disabled pull.
  - `current_revision` raises `NoHistoryError`
    (`exceptions.py`): the vault is at no revision. It keeps returning
    `str`, so the `Syncer` protocol is unchanged. `Vault.current_revision` returns `None` for it and logs nothing;
    `git_head_unreadable` stays the line for a history that could not be
    read.
  - A served vault reaches the webhook case with `GIT_TOKEN` set, no
    `GIT_REPO_URL`, and a folder in no repository: config assembly enables
    pulling for a token alone. Such a delivery used to answer
    `503 {"error": "pull failed"}` with a traceback at ERROR.
- **The push scheduler and stored content.** `PushScheduler.do_push` and
  `push_if_unpushed` ask the engine of the root the bootstrap found, and
  `flush` leaves the question to `do_push`; `_lfs_pull` asks the same way.
  A vault without history pushes nothing, fetches nothing and logs nothing,
  as before. An injected push callable is still handed the root as a path.
- **The submodule guard.** `history_through` asks the builder for the engine
  of whatever root it found, and returns `None` where that engine says it
  keeps no history, so the guard logs `submodule_guard_inactive
  reason=no_repository` once and refuses nothing, as before; the reason is
  the builder's `no_history_reason`, which is `version_control_none` for
  `none`. The guard
  itself still takes "no history" as `None` from `history_of`: without one
  it must neither walk the folder nor ask about a directory.
- **What still reads the missing root itself.**
  - `_engines.py`, which turns "no root" into the no-history engine.
  - Root discovery: `RepoBootstrap.ensure_git_root` and `history_through`
    ask the builder (`history_root`) and hand it back what it answered.
  - Managed mode refuses a folder that is neither empty nor a repository,
    because it requires one.
  - `query._credentials` writes no credentials helper for a vault in no
    repository.
- **A vault built without a store** (#2504; item 4 of the design on
  #2516). `Vault(git_strategy=None)`, which only a library caller and tests
  reach, used to be a second "no history" state, decided by `is None`
  checks in `vault.py`, `managers/git_query.py` and the webhook, with
  answers of its own. `Vault.__init__` now builds that vault the store a
  served vault has with `none`: a `GitWriteStrategy` on
  `NO_VERSION_CONTROL` with pulling and pushing off
  (`vault._store_without_history`), so every consumer asks one store and
  the checks are gone.
  - *Why the full strategy and not a smaller store.* A second store class
    would be a second set of "no history" answers. Constructing the
    strategy creates three locks and one event and nothing else: no
    thread, timer or process, at construction or at `close()`.
  - *Ownership.* The vault built it, so `Vault.close()` closes it; an
    injected store stays its owner's (#1765).
  - *What is not wired.* `on_write` stays `None`, so a store-less vault
    starts no write-callback worker and buffers no commit scope, as before.
    It also gets no submodule guard: the guard of a no-history store
    refuses nothing, and its one-time `submodule_guard_inactive` line is a
    statement to the operator of a served vault. A served vault with
    `none` keeps the guard and the line.
  - *What changed for the library caller.* History and diff calls validate
    their arguments before answering empty. A revision read validates its
    arguments before refusing for the missing history, and
    `GitQueryManager.missing_at_revision` raises that refusal where it
    returned the note-not-found one. `Vault.force_pull()` returns a
    `PullResult` with the outcome `pull_disabled` where it returned `None`,
    and logs `git_pull_disabled` at INFO. The head reconciler exists and
    never reindexes: it answers `"current"`, or `"deferred"` while a reindex
    handed to `adopt_boot_reindex` is still running, where that call did
    nothing before.
  - *What still asks what the store can do, outside `git/`.* The
    `isinstance` checks against `RevisionReader` and
    `UnrecordedPathAnswers` in `managers/git_query.py`, for a store of
    another class that leaves those optional protocols out; the
    `submodule_guard` lookup in `vault.py`, optional likewise; and the
    `SyncHealthReporter` check in `Vault.sync_health`, which asks about sync
    health, not about history.

`GitWriteStrategy` remains the single object implementing all of them, and is
still wired as both `git_strategy` and `on_write`; `VaultInstances.close()`
compares the two by identity to avoid closing one object twice (#1765). Splitting into separate
*objects* is deliberately not done — the collaborators share one lock, and
that identity check depends on there being one object.

The server does not hold the store. It synchronises through the vault's own
operations (#3199): `Vault.is_managed`, which `sync_now` gates on,
`Vault.force_pull` and `Vault.force_push`, both with `dry_run`, and
`Vault.sync_health`. `Vault.current_revision()` answers `None` both for a vault
with nothing recorded and for a revision that cannot be read; `sync_now` passes
`strict=True`, which lets a failed read through, so it never reports a broken
repository as an empty one. `tests/test_server_uses_public_vault.py` fails when
server code reads a private attribute of the vault. It knows a vault by the
name of the variable, so one bound to another name escapes it.
The same test fails when the server imports anything from the library but a
supported name, taken from `markdown_vault_core` itself, or uses a member the
library does not support (#2020). It has no list of exceptions.

For private repos, HTTPS token auth uses:

- `MARKDOWN_VAULT_MCP_GIT_USERNAME` (default `x-access-token`)
- `MARKDOWN_VAULT_MCP_GIT_TOKEN`

Provider-specific usernames:

- GitHub: `x-access-token`
- GitLab: `oauth2`
- Bitbucket: account username

**Git credential security**: when a token is supplied, `GitWriteStrategy` uses
a `GIT_ASKPASS` temporary script rather than embedding the token in any
command-line argument, keeping it out of `/proc/<pid>/cmdline` and process listings.
The script is created with `0o700`
permissions (owner-only) and deleted in a `finally` block regardless of push
outcome. Tokens are also **redacted** from all error log messages (replaced
with `***`).

**Git LFS support**: when `MARKDOWN_VAULT_MCP_GIT_LFS=true` (default),
`GitWriteStrategy` calls `_lfs_pull()` once during lazy initialisation, after
startup recovery (`PushScheduler.push_if_unpushed()`) and under the strategy
lock (the one-time write init holds it, so no other git operation overlaps),
to resolve LFS pointer files before the first write is committed.
`_lfs_pull()` runs
`git lfs pull` in the vault root; failures (including `git lfs` not installed
or any non-zero exit) are logged at ERROR and never propagated to the caller.
Set `MARKDOWN_VAULT_MCP_GIT_LFS=false` for repos that do not use LFS, or when
`git-lfs` is not available on PATH.

**Periodic pull (ff-only)**: in push-enabled managed/legacy modes, when
`MARKDOWN_VAULT_MCP_GIT_PULL_INTERVAL_S > 0` (default `600`), the server:

- Runs one `git fetch` + ff-only update **before** the initial `build_index()`
  so the index scans the freshest working tree.
- Starts a daemon thread that repeats `fetch + ff-only update` every interval.
- After every tick, reconciles the index with `HEAD`: an incremental
  `IndexFacet.reindex()` runs whenever `HEAD` differs from the revision the
  index last reflected, so a reindex an earlier tick lost is retried (see
  "The index follows HEAD, not pull events (#1532)").
- Blocks write operations during the **reindex phase** of each pull tick
  (not during fetch/ff-only merge) by acquiring the Vault write lock.
  Read/search operations are not blocked at the Python level (SQLite WAL
  enables concurrent readers during index writes).
- If `MARKDOWN_VAULT_MCP_GIT_LFS=true`, each pull tick that advanced `HEAD`
  ends with `git lfs pull` so LFS pointer files are resolved before reads and
  indexing (a no-op tick with nothing to pull skips it: nothing arrived that
  could carry a pointer).

**Shared pull pipeline (#879)**: the periodic loop (`sync_once`) and the
interactive `sync_now(direction='pull')` tool (`force_pull`) are thin entry
points over one implementation, `GitWriteStrategy._pull_pipeline` (quiesce +
lock → `git fetch origin` → resolve tracking ref → classify divergence →
ff-only merge, or for a divergence: integrate → decide what stands at each
conflicted path → record one merge revision → advance → LFS pull). Every step
from the fetch to the LFS pull runs through the engine's ports (#2736, #2741,
#2742), and so does the working-tree check that follows a pull
(`_observe_worktree`, #1310). `force_pull` returns
the pipeline's structured `PullResult`, with `conflict_files` renamed relative
to the vault; like `sync_once`, it runs the pipeline from the repository root,
so a vault below the root resolves a conflict as a root vault does (#2224);
`sync_once` adapts the result to its
historical bool (`applied and revision_after != revision_before`), pre-checks the tracking ref
so a remoteless checkout skips quietly at INFO level, and maps
`FileNotFoundError` / `CalledProcessError` to the loop's log-and-return-False
contract.

**Divergence is classified before the pull, not after (#1292)**: the pipeline
asks `git merge-base --is-ancestor` before it merges or predicts — the remote
tip reachable from `HEAD` means there is nothing to pull, `HEAD` reachable
from the remote tip means `merge --ff-only` can succeed. A dry run projects
from that classification instead of assuming a fast-forward, so a diverged
clone reports the outcome `would_merge` rather than the clean
fast-forward (`would_advance`) the real pull then refused; the real pull skips the
fast-forward it already knows cannot succeed and integrates the two lines
(below). The same
classification corrected a clone that was only *ahead* — unpushed local
commits, remote unmoved: it reported the remote tip as the revision after a pull that
left `HEAD` where it was, which read as HEAD moving backwards and made
`sync_now` reindex for a pull that moved nothing. A dry run still fetches
without draining deferred writes, so its prediction describes the clone at
fetch time: a pending write the real pull commits first can diverge after the
projection was taken.

**A divergence is merged, away from the served files (#2741, #2742)**:
`_integrate_diverged` asks the engine to integrate the two
revisions. It records one revision with both as parents under the server's
commit identity, advances the vault to it in one step, fetches LFS content,
and returns `applied=True` with
`revisions_received` set to the number of revisions received. With no conflict
the message is `merge: <n> revision(s) from the other copy` and the outcome
`"merged"`. No recorded
revision is rewritten, so a revision a caller holds stays readable.
Nothing reaches the served folder before the advance: no rebase state, no
conflict markers, no replayed commits. The advance itself writes the changed
files one after another, as a fast-forward pull does, and a write that fails
part-way is not undone (`docs/design/reference/git-merge-plumbing.md`).

**Conflicts are resolved by policy, in that same revision (#2742, closes
#2505)**: where the engine reports conflicts, `conflict.resolve_conflicts`
decides what stands and hands it to `record_integration(resolved=...)`. It
is a pure function of the conflicts, a reader of stored objects, a
predicate for names in use and the pull's time; it runs no command and is
the version-control north star's fallback, "keeps both sides as readable
files and loses nothing", for every path (what OKF's reserved files should
do instead is #1395). The rules:

- `contents` (both sides hold a differing file): the other copy's version
  stands at the path, and this copy's is kept as
  `<stem>.conflict-mcp-<UTC %Y%m%d-%H%M%S><suffix>` beside it. A `.md` file
  whose two versions both decode as UTF-8 gets
  `x-markdown-vault-mcp-conflict-with` (the other file of the pair, as a
  repository-relative path) and `x-markdown-vault-mcp-conflict-date` in the
  frontmatter of both, written as the earlier resolver wrote them
  (`tests/fixtures/conflict_frontmatter_expected.json` is its captured
  output); a note whose every line ends in CRLF keeps CRLF. A version whose
  frontmatter cannot be read as keys (YAML that does not parse, a list, a
  comment alone, a block that never closes), or not written back, is its stored object, without
  the two keys (#2553): a new block would push the author's into the body, or
  lose it. That logs `git_conflict_note_left_unmarked` at WARNING. Each version
  is judged by itself, so a readable one still gets the keys. Any other file,
  and a note that is not UTF-8 on either side, is the two stored objects
  unchanged, with no frontmatter and no re-hashing.
- `removed`: the other copy's side stands. Removed there, the path is gone
  and this copy's version is kept as the sibling; removed here, the file
  stands as the other copy has it and nothing is kept.
- Anything else (a rename on both sides, a rename against a removal, a file
  against a directory, distinct types), and a `contents` or `removed`
  conflict whose sides are not as those kinds promise: the policy raises
  `ConflictNotResolved` before deciding anything, and the pull fails.
- A sibling name that either integrated revision already holds, or that an
  earlier conflict of the same pull took, is not reused: `-2`, `-3`, … follow
  the timestamp. The check asks the two revisions, not the merged state, so
  it can skip a name the merge would have freed.
- One timestamp per pull, and one sibling per conflicted path: the merge
  compares the two end states, where the rebase kept the last of several
  replayed versions.

A pull that kept at least one sibling reports
`"conflicts_kept"` with the siblings as `conflict_files`,
records the message
`conflict: saved <n> MCP version(s) for manual reconciliation` with the
sibling list as its body, and logs `git_conflict_resolved` at WARNING per
sibling and `git_pull_conflicts_resolved` at INFO. One whose only conflicts
were files removed here keeps nothing and reports `"merged"`.

Nothing moves,
and the pull reports `not_combined`, with the engine's words,
or the policy's account of the conflict, in
the log, when the engine refuses or fails or the policy does not decide:
another process's unfinished
rebase or merge, a detached `HEAD`, a git older than 2.38, a side of a
conflict that cannot be read, a merge revision that cannot be recorded, or
an advance
that would overwrite a served file with uncommitted changes. A refused
advance leaves the merge revision it had recorded in the object store,
unreferenced. The line quoting a failure is `git_integration_failed`, at
WARNING for a caused pull and DEBUG for a timer tick. A fast-forward on a
detached `HEAD` or inside another process's unfinished rebase or merge
fails the same way (#2744, decided on #2516), and so does a fast-forward the
working tree refuses, under an outcome of its own (below): the
refusal is final for that pull, which does not go on to integrate. A pull with nothing to bring in is classified before
either step and still reports success in those states, and a dry run
predicts from history alone, for a fast-forward as for a divergence. The
refusal opens the sync-health condition a refused divergence opens, so a
deployment on a detached checkout that fast-forwarded on every tick now
reports the health reason `not_combined` from the first tick after the remote
moves, and a webhook delivery's pull is refused, until a branch is checked out.
This change is breaking for an
operator (decided on #2515): history
after such a pull has a merge revision, a remote that requires linear
history rejects the push, and no rebase runs, so `pre-rebase` and the commit
hooks of a rebase no longer run. The two reasons only a rebase produced,
`rebased` and `non_fast_forward_with_conflicts`, went with the reason
constants (#2502). The rebase mechanics that `git/conflict.py` held
were removed with #2743: the module is the conflict policy alone and runs no
git command.

**A fast-forward that a file blocks has its own outcome (#2502)**: a pull
that only had to advance, this copy having no revision of its own, combines
nothing, so `not_combined` misnamed it (account holder, 10 December 2026).
It reports `blocked_by_unrecorded_changes`, the word the health reason
`unrecorded_changes` uses. The policy decides by which step failed and how,
and reads no engine output: `advance` raising an `EngineRefusal` (a detached
`HEAD`, an unfinished rebase or merge, a git directory it cannot inspect) is
`not_combined` as before, and `advance` failing as a command, which on a
history where the fast-forward is available is a tracked file with
unrecorded changes or an untracked file where the new revisions would
write, is the new outcome. A copy with no revision yet reports it too
(#2771). Any other failure of that one command, a locked index for one, gets
the same word: the engine does not tell them apart, and no detection was
added to. The advance that follows an integration is unchanged: a file in
the way of a merge revision is `not_combined`. The log line, the health
condition and its log word (`conflict_resolution_failed`) are what they
were. The health `reason` of that condition is the new outcome, which a
caller reads once the file in the way is dealt with: while it is there it
is an unrecorded change, and `unrecorded_changes` outranks a pull's reason.
A dry run attempts no advance and reports `would_advance`.

**An unrelated remote history is refused, under its own outcome (#1313,
#2502)**: two revisions with no common ancestor are not merged (account
holder, 9 December 2026). The engine tells them apart from any other failed
integration and raises `UnrelatedHistory`, an `EngineRefusal`; the policy
maps it to the outcome `unrelated_history`, and every other refusal or
failure to `not_combined`. The git command-line engine decides by exit
status, never by git's message: `merge-tree` exits 128 with no tree, and
`git merge-base <a> <b>` then exits 1 and prints nothing, where an unknown
revision makes it exit 128. Nothing moves, and the health condition and its
reason are those of `not_combined`. A dry run never integrates, so it
reports `would_merge` for such a remote.

**A copy or a remote that holds no revision yet (#2771)**: a vault cloned
from an empty remote is on a branch with no commit, and exchanges history
like any other. Recording already handles that state (the first revision is
built on no base); the exchange side represents it the same way. On the
port, `current_revision` returns `None` while nothing is recorded, a `base`
of `None` in `revisions_beyond` is no revision, and `received_revision`
returns `None` for a counterpart that holds none. `counterpart` names the
remote's line before it exists, `origin/<current branch>`, only in the state
`git clone` of an empty repository leaves: the branch's upstream is `origin`
and nothing has been received from `origin` under any name. A remote that
holds another branch is still no counterpart, and neither is an `origin`
added by hand to a repository whose branch has no upstream, where
`git push origin` could not create the line either; both answer as before. The policy turns
`None` into the empty string of a result. A pull with nothing on the remote
is `up_to_date`. A pull into a copy with no revision is `advanced` from an
empty `revision_before` (`would_advance` on a dry run), and asks no ancestry
question: every revision descends from none. `advance` runs the same
`merge --ff-only`, which on a branch with no commit checks the revision out
under the protections of any fast-forward, so a file in the way stops it
with nothing moved (`blocked_by_unrecorded_changes`). A first revision recorded here and
another published there share no history and are refused as
`unrelated_history`. A push to a remote with no revision is `published` with
an empty `remote_revision_before`, a copy with nothing recorded has
`nothing_to_publish`, and the startup push counts every revision as
unpublished. `Syncer.current_revision` returns the empty string in that
state, and `Vault.current_revision` returns `None` as before. Finding the
counterpart of an empty remote costs four extra commands, run only where
the two ordinary lookups found none; a repository with no `origin` pays one.
`tests/test_git_scenarios_exchange.py` and `tests/test_git_unborn_head.py`
pin it. Not handled: a remote whose first branch has another name than the
local one, and a repository made with `git init` and `git remote add`; both
stay `no_remote` until a fetch brings a branch of the local name.

**What a pull did is one field (#2502)**: `PullResult.outcome` is always
present and takes one of a closed set, `PullOutcome`: `up_to_date`,
`advanced`, `merged`, `conflicts_kept`, `blocked_by_unrecorded_changes`,
`not_combined`, `unrelated_history`,
`remote_unreachable`, `no_remote`, `no_history`, `pull_disabled`, and for a
dry run `would_advance` and `would_merge`. Construction refuses any other
word. It replaces `fast_forward` and the optional `reason`; `applied` stays
as the yes or no. The fields beside it name revisions, not git's terms:
`revision_before`, `revision_after`, `revisions_received`, and the tool's
dry-run `would_change`. The words are the account holder's choice of a
vocabulary that names no engine (version-control north star, "What callers
see").

**What a push did is one field too, and its hint is the server's (#2502)**:
`PushResult.outcome` is always present and takes one of a closed set,
`PushOutcome`: `published`, `nothing_to_publish`, `remote_has_newer`,
`failed`, `no_remote`, `no_history`, and for a dry run `not_previewable`.
Construction refuses any other word. It replaces the optional `reason`;
`applied` stays as the yes or no, beside `revisions_published`,
`remote_revision_before` and `remote_revision_after`. `hint` is a sentence
the server wrote, in the caller's words, saying what to do next: it names no
branch, no address and no git command. It never carries git's output, which
on a failed push it used to (the first 200 characters of stderr, the remote's
address among them): an engine's output stays inside the server (north star,
"What callers see"). That output goes to the `git_push_failed` line and to
the `cause=` of the sync-health transition, both unchanged. A rejected
push's `cause=` is the operator's text, apart from the caller's hint, and it
is written for someone reading a log (#2502): it says in git's words what is
wrong and which pull brings the remote's commits in (the periodic pull, which
then retries a push that a write left pending, or a webhook delivery, which does
the same (#2506); with neither, a client's `sync_now`; a merge by hand where
pulling is disabled). It names no tool call as the operator's to run, because an
operator cannot call the MCP surface. Sync health reports the two
outcomes that strand a vault under the outcome's own word, and logs them as
`push_failed` and `non_fast_forward`, as it does for a pull.

The refusals of the history and revision reads follow the same rule (#2502):
a note "has no recorded history", a vault "keeps no history", a value "is not
a revision of this vault". None describes a revision's format, because a
revision is opaque to the caller; the format check itself is unchanged.
`tests/test_callers_see_no_engine.py` reads the tool listing, the server
instructions, and the results and refusals of a synchronising vault, and
fails on a word that only means something in git. Its allow-list names each
exception and why it stays.

**`enable_pull` gates every pull, not just the loop (#1128)**: the flag is
`False` in unmanaged / commit-only mode, where the strategy exists only to
auto-commit locally and there is no remote to reach. It gated `sync_once`
alone, so `force_pull` ran the pipeline regardless — `git fetch origin`
against a checkout with no `origin` (reporting a retryable-looking
failed fetch), and `CalledProcessError` out of `current_revision` against a vault
that is not a git repository at all. `force_pull` now returns
`applied=False, outcome="pull_disabled"` before running any git command. The
outcome is terminal by construction: retrying cannot change it without
reconfiguring the deployment.

The webhook handler treats it as such: it does nothing after the pull and logs a
warning naming the misconfiguration; `register_webhook_routes` logs the same
warning once at startup, when any webhook credential is set with neither
`GIT_REPO_URL` nor `GIT_TOKEN` — a route that mounts and answers, with nothing
to pull, which is a different inertness from the transport that mounts no route
at all (#1263, below). The handler also wraps `force_pull`, so an
exception is logged with the delivery's id instead of surfacing as the web
server's own unhandled error. The
`sync_now` tool cannot reach any of this: `_require_managed` refuses
outside managed mode, and managed mode always has `enable_pull=True`. A
library consumer's `Vault(git_strategy=None)` reaches the same branch: its
store has pulling off, so the handler logs
`webhook_pull_disabled` at WARNING. The handler's former `pull_result is None`
branch, its `"no git strategy"` body and its `webhook_no_git_strategy` line
are gone (#2504): `Vault.force_pull` always returns a `PullResult`.

A server that started without a vault (a missing folder, or an index another
process holds) answers a push with `503 {"error": "vault not initialised"}`, as
one still starting does. The reason names a folder, so the answer leaves it
out; the server logs it once, at startup, and not again per delivery (#3076).

**A push is answered before it is acted on (#3238).** A valid push to a server
with a vault gets `202 {"ok": true, "message": "accepted"}`, and the pull, the
index reconcile and the push retry run after that answer is sent, as a Starlette
background task. Both hosts stop waiting after 10 seconds, and a reindex waits
behind whatever holds the index writer, so an answer that waited for the work
came too late on a large vault. GitLab.com also counts failures and switches off
a webhook that keeps failing, which a pull that failed for a lasting reason
brought about ([reference](reference/webhook-delivery-failures.md)).

The cost, accepted by the owner on #3238: the host's list, and a test delivery,
show a success also when the pull then fails. The outcome is in the log
(`webhook_push_processed`, `webhook_force_pull_not_applied`,
`webhook_force_pull_raised`), and in sync health for a pull that could not
integrate. The remaining answers are 401 for a bad credential, 200 for a ping or
an event that is no push, and 503 for a server without a vault.

Neither host sends a failed delivery again on its own (#3209), and neither
learns of a failed pull. The vault catches
up at the next push, or at the next periodic pull or server start unless
`GIT_PULL_INTERVAL_S=0` turns both pulls off. There is no queue: a server that
stops during the work loses it, after the same grace as any request
(`SHUTDOWN_GRACE_S`), and catches up in the same ways.

### The index follows HEAD, not pull events (#1532)

Decision: whether the index needs a reindex after git activity is a
*level* question — does HEAD differ from the revision the index was last
reconciled against — not an *edge* question about whether this particular
pull moved HEAD. `indexing/head_reconciler.py`'s `IndexHeadReconciler`
records that revision and reindexes when HEAD differs. The record advances
only when a reindex completes. Every place that can observe git activity
asks it: the pull loop after every tick (`on_tick`), each webhook delivery
whatever its pull outcome, and the `sync_now` pull leg.

Why: the edge form fired one reindex per HEAD move. When that single
reindex was lost (the index still building, a writer error, a pull reported
as not applied although HEAD had advanced), nothing retried it.
The next pull found HEAD equal to the remote and reported nothing, so the
index served deleted and renamed notes until a manual reindex. That
happened in production after a fast-forward that renamed and deleted
several dozen notes (#1532). The level form also covers a commit that
reaches the clone with no pull at all.

Bounds:

- The server's own write commits move HEAD but describe content the index
  already holds. The strategy reports each one from inside its lock
  (`set_commit_observer`), and the reconciler advances past it only when
  its parent is the recorded revision, so a server commit stacked on an
  unindexed external one never hides it.
- The record is in memory. At startup the boot reindex is adopted as the
  reconcile of the head left by the startup sync: reconciles defer while it
  runs (the pull loop's first tick fires right after submission, and would
  otherwise pause writes behind it and scan a second time), and its success
  records that head. With `BOOT_REINDEX` off the head is recorded at once,
  which keeps that switch's documented trade. A process without a record
  reindexes on its first reconcile.
- A reconcile whose index is unbuilt defers (`IndexUnavailableError`) and
  logs at DEBUG; a failed reindex logs `index_head_reconcile_failed` at
  ERROR. Both leave the record behind for the next caller.

### Push webhooks: one handler, two hosts (#1178)

GitHub and GitLab notify the same fact — the remote moved — and the response
is identical, so `_webhooks.py` holds one handler and a `WebhookProvider`
record carrying what actually differs: how a delivery authenticates, the
header naming the event, the value of that header meaning "push", the
delivery-id header used for log correlation, and whether the host has a
handshake event at all. Each host still gets its own route
(`/github-webhook`, `/gitlab-webhook`), mounted only when that host's
credentials are set; the routes are separate because the credentials are, not
because the logic is. `register_webhook_routes` owns that whole decision — the
gates and every startup warning about a credential that is set but weak or
inert — so `server.py`'s wiring block makes one call
instead of carrying a second host's worth of branching.

The shared body runs three steps in a worker thread, in the order a tick of
the periodic pull runs them: `Vault.force_pull`, the index reconcile (#1532),
then `Vault.retry_pending_push` (#2506), which pushes what a write left
pending. The status and body of the answer come from the pull alone. The
paragraph on where the sync tool is offered, in the tool-visibility section
above, has the rule for the retry.

GitLab needs two credential fields rather than one, because it has two
authentication mechanisms with genuinely different security properties:

- `GITLAB_WEBHOOK_SIGNING_TOKEN` (GitLab 19.0+) follows the Standard Webhooks
  specification. The HMAC-SHA256 covers `{webhook-id}.{webhook-timestamp}.`
  concatenated with the raw body — not the body alone — and the digest is
  base64 behind a `v1,` prefix. The token is *not* the key: GitLab generates
  it as `whsec_` plus the standard-base64 key, and `gitlab_hmac_key` decodes
  it to raw bytes once when the provider is built, matching GitLab's own
  verification example. Signing with the token text instead produces a digest
  that never matches a real delivery while every self-signed test still
  passes, so the tests derive the key from the token the way GitLab does and
  one of them asserts a token-text signature is refused. `whsec_` alone
  decodes cleanly to an empty key that HMAC accepts, which would authenticate
  every forged delivery, so a zero-length key is refused at startup. The
  decode folds `-`/`_` onto `+`/`/` before validating: GitLab's examples use
  the standard alphabet, but the token is a value this server neither
  controls nor can re-issue, and the fold is unambiguous because a token
  valid under both alphabets contains only the characters they share. The
  header is specified as possibly carrying several space-separated
  signatures, so every candidate is compared. Because
  the timestamp is inside the digest, it cannot be re-stamped, and a delivery
  more than `GITLAB_TIMESTAMP_TOLERANCE_S` (300 s) from now is rejected in
  either direction. Without that window a captured delivery would replay
  forever, which is why GitLab's own documentation requires the check.
- `GITLAB_WEBHOOK_SECRET_TOKEN` is the plain-text `X-Gitlab-Token` header:
  the shared secret sent in the clear, with no body integrity and no expiry.

Accepting the weaker form is deliberate. The signing token reached general
availability in GitLab 19.1, so refusing the plain token would leave
push-triggered reindex unreachable on every self-managed install below 19.0 —
the deployment the feature was asked for. Setting both accepts either, which
is what lets a live webhook migrate; `server.py` logs a warning at startup
when the plain token is the only credential, so the weaker choice is visible
rather than silent.

The file-watcher gate asks `webhook_routes_active(config, transport)` rather
than naming a provider. The hazard it guards — a watcher scanning a tree
mid-checkout — does not care which host triggered the pull, and a gate that
named only GitHub would have let the watcher run alongside GitLab-driven
checkouts.

**A credential is not a delivery (#1263).** The gate used to read
`SyncConfig.webhook_configured` directly, which made a *configured* webhook and
a *live* one the same thing. They are not: `register_webhook_routes` mounts
nothing under stdio, because there is no HTTP server to receive a POST. A stdio
deployment with a webhook credential and no `GIT_REPO_URL` therefore had no
external-change detection at all — no route to deliver to, no pull loop, and a
watcher that had stood down for the credential. Both sites now read one
predicate, `webhook_routes_active`, fed the same transport: the mounting
decision and the gate cannot disagree about whether a delivery can arrive,
which is the shape the original bug took. The transport reaches the gate
through `set_pending_transport`, staged by `make_server` alongside the config
(#609) — it is a `make_server` argument rather than a config field, since the
CLI's `--transport` flag shadows any env value, and the no-arg `Service()` the
template's lifespan constructs cannot recover it from `ProjectConfig`. Like the
staged config it is not cleared on read, so a ref-counted lifespan re-entry
rebuilds the same way. The inert credential is still worth saying out loud, so
`register_webhook_routes` logs `webhook_transport_inert` once at startup before
returning. Consequence, and parity rather than a new hazard: a stdio deployment
in managed git mode with `GIT_PULL_INTERVAL_S=0` now runs the watcher while a
`sync_now` call can rewrite the tree — exactly what the same deployment without
a webhook credential already did.

**Tracking-independent remote ref** (`symbolic-ref`, `origin/HEAD` and
`safe.directory` in [`reference/git-push-and-remotes.md`](reference/git-push-and-remotes.md) § Repository discovery and refs): all sync operations (startup unpushed
check, periodic `sync_once` and interactive `force_pull`/`force_push`) target `origin/<current-branch>` rather than the
branch's configured upstream (`@{upstream}`). A managed clone is created and
maintained by the server and may be a `git clone --branch` checkout
with no upstream tracking configured; deriving the ref from the current branch
name (`git symbolic-ref --short HEAD`) keeps sync working regardless. When HEAD
is detached, or the current branch has no counterpart on `origin`, resolution
falls back to `origin/HEAD` (the remote's default branch); when neither
resolves, the operation reports `no_remote` and is skipped. On a detached
`HEAD` the resolved ref only says whether there is anything to bring in: a
pull that would move the vault is refused there (#2744).

Safety branch mode for push failures is tracked separately (see #119).

**Git history queries** (`log -z` framing, `--follow`, rename detection and
date semantics in [`reference/git-history-queries.md`](reference/git-history-queries.md) § History queries): `GitWriteStrategy` exposes read-only methods for querying the git commit log and reading historical content, none of which modify repository state:

- `get_file_history(repo_path, path, since, limit, until=None, *, is_dir=False)`: runs `git log` with a sentinel-delimited format string to enumerate commits touching a note, a folder subtree, or the entire vault. A repository with no commit yet (unborn HEAD, where `git log` exits 128) has an empty history rather than a failure, and a `since_timestamp` diff there is empty too: `rev-parse --verify --quiet HEAD` is checked first, and its exit 1 counts as unborn only while `symbolic-ref -q HEAD` still names a branch, so an unreadable branch ref stays a fault (#1608). Uses ASCII Record Separator (`\x1e`) as a block delimiter so commit records can be parsed reliably regardless of commit message content. A single-file query uses `--follow` (rename-tracking) pinned to `--find-renames=30` with `-c diff.renameLimit`, returns no per-commit paths, is filtered to the note's own lineage (see the lineage boundary below, #1285), and is supplemented with the commits under the names `--follow` could not reach (`_name_segments`, below, #1306); a directory query (`is_dir=True`, dispatched by `GitQueryManager.get_history` when `path` resolves to a real directory) drops `--follow` and scopes to `git log --name-only -- <dir>`, and vault-wide queries append `--name-only` — both populate each commit's changed file paths (git scopes the `--name-only` output to the directory pathspec, so no sibling files leak in). `GitQueryManager` validates `since`, `until` and `since_timestamp` before dispatch: extended ISO calendar dates/times (checked for valid fields and Git's 1970-2099 UTC range), `now`, `today`, `yesterday`, or one or more integer second/minute/hour/day/week/month/year quantities ending in `ago` (at most eight digits each, no leading zeros). Relative quantities conservatively bound months by 31 days and years by 366 days and must fit signed-int seconds and stay a day after the epoch, preventing Git's numeric overflow and absolute-timestamp fallback. Date-only values retain Git's local clock time and require the entire local day to fit its UTC range. Other free-form git dates are refused as `InvalidRequestError` rather than silently guessed (#1631); the no-git empty-result behavior is unchanged. Accepted text is passed through verbatim to git, preserving its timezone and relative-date semantics, except `today`, which is sent as today's local midnight because git before 2.56 ignores the word and reads it as the current time; history bounds remain inclusive. The log runs under `-z` (#1282), which NUL-frames both the header fields and the `--name-only` paths: git's default `core.quotePath` otherwise renders a non-ASCII name octal-escaped inside double quotes, and `paths_changed` would carry paths no other tool accepts. `-z` is preferred over `-c core.quotePath=false` because it also covers the names git quotes unconditionally — a double quote, tab, or newline in the path — and it is what the `get_file_at_ref` walk already uses. Path-bearing NUL streams use `run_git_capturing(preserve_newlines=True)` (#1290): stdout is captured as bytes and strictly decoded with Python's existing default text encoding, preserving lone `\r` and `\r\n` pairs. The same capture mode serves rename/lineage walks, revision tree entries, conflict path discovery and ignored-path echoes; patch bodies and note content keep their separate text decoding. Stderr retains ordinary text newline normalization. This establishes CR/CRLF identity, not support for arbitrary filename encodings; Python's newline behavior is recorded in the linked reference.
- `get_file_diff(repo_path, path, ref, per_revision, since_timestamp=None, limit=None)`: has the engine run `git diff` or `git show` to produce unified diffs. When `since_revision` is provided (validated as `[0-9a-f]{4,64}` — the upper bound admits the 64-hex commit IDs a `--object-format=sha256` repository yields, #1284), it is used directly as the ref. When `since_timestamp` is provided, `git rev-list --before=<ts> -1 HEAD` resolves it to a SHA (boundary **inclusive**: `--before` returns the most recent commit at or before that instant, meaning a commit whose committer date equals the timestamp is the resolved ref). When `per_revision=True` and `limit` is set, the inner `git log` adds `-n{clamped_limit}` (clamped to `[1, 100]`) to cap the number of commits walked, useful for keeping per-commit responses within LLM context budgets. Output exceeding 50 KB is truncated with a `[diff truncated: N bytes omitted]` note. A caller's SHA is checked first with `rev-parse --verify --quiet <sha>^{commit}`, and one that names no commit is an `InvalidRequestError`; the full id it prints replaces the caller's prefix, which a blob may share. A later git failure that stops the diff is then the repository's, raised as a plain `ValueError` carrying git's stderr (#1608; the git facts are in `reference/git-history-queries.md`). Through the tool layer (Error Handling), an `InvalidRequestError` reaches the model at INFO and any other `ValueError` is a fault the boundary logs with its traceback, answering with a fixed message so git's stderr, which can name server paths, never reaches the model. The `per_revision=True` walk (`_per_revision_rows`) enumerates commits with `git log -z --follow --name-only --find-renames=30`, filters them to the note's own lineage (the boundary below, #1285), supplements them with the commits under the names `--follow` could not reach (`_name_segments`, below, #1306), and reuses each block's path as the pathspec for that commit's diff, so the same `-z` framing is what keeps a non-ASCII note's per-commit diff from coming back empty (#1282). The patch and `--stat` payloads are a separate half of that fix: they name files in their own body, nothing parses them, and they are handed to the caller as text — so `_range_diff`, `_root_commit_diff`, and the per-commit `git diff` render them under `-c core.quotePath=false` rather than under `-z`. Rendering and framing are different problems and take different tools: `-z` is not available for a patch body, and the config override cannot be trusted where output is parsed, because it leaves the unconditionally-quoted names quoted.

- `_lineage(engine, path, cur_rel, *, since=None)` (#1285; the walk itself is the engine's `revisions_changing`, #2719): the boundary both single-note readers above are filtered by. `git log --follow` does not stop at the commit that created the file it follows: where a name was freed by a rename or a delete and later reused, it walks past that boundary and reports the *previous* occupant's commits under today's note. So the boundary is established from git's own records — `git -c diff.renameLimit=2000 log -z --topo-order --follow --name-status --find-renames=30 [<range>] -- <path>` walked children-first carrying a tracked path, exactly as the `get_file_at_ref` walk does, stopping at the `A` (or `C`) record that creates the tracked note. It returns the lineage's commit SHAs and whether that creation was reached. Three properties are load-bearing. It is **its own invocation** rather than a reading of the caller's stream, because `--since` / `--until` and the `-n` cap trim what the caller's `git log` returns and a window that excludes the note's creation would leave no birth record to stop at. It pins **`--find-renames=30`** (#338) because at git's 50% default a commit that renames and substantially rewrites a note reports as a plain `A`, indistinguishable from a reuse. Its callers pin the same threshold (#1297): while they left it to git, this walk followed *further* than the stream it was filtering, and the extra commits it knew about were ones the caller had never listed — a revision `read` served but `get_history` did not report. One threshold across every rename-crossing query is what makes the filter a filter. And a failed invocation returns **unknown rather than empty** (`shas=None`), so a caller falls back to its previous behaviour instead of discarding every commit. Records that do not name the tracked path are ignored rather than treated as a break in identity: a range-bounded walk can hide the rename that would have retargeted it, and dropping the note's own commits on that evidence is worse than following a name one commit too far. The exception is a block that names exactly one path and not the tracked one: a single-path `--follow` walk reports only the path it is following, so git has retargeted the walk itself, and that path is adopted (`_followed_name`, #1779). From git 2.56, `--follow` crosses a rename made while resolving a merge this way, with no `R` record for the merge; without adopting the name, the creation record under the earlier name went unrecognised and an earlier owner of that name had its commits reported. The single-range `get_file_diff` uses the same walk over `<ref>..HEAD`: when it reports the note was created inside that range, the diff is taken against the empty tree instead of `<ref>`, so the note reads as the creation it is rather than pairing one note's content against another's. The walk asks for **`--topo-order`** (#2767): it stops at the creation record, and git's default date order prints that record before a commit on a merged line that is not dated later, which the walk then never reached, so `get_history` left the revision out. One shape this cannot see, because git does not record it either: a commit that renames a note away **and** creates a new one under the freed name in the same commit reports as a plain `M` on that path, which is also what defeats `get_file_at_ref`'s walk.

- `_name_segments(engine, cur_rel)` (#1306): the names a note carried, newest first, each paired with the revisions where that name was the note's own — the second half of the boundary above, and the one `--follow` cannot supply. Before git 2.56, `--follow` resolved identity from a single parent's diff, so a rename performed *while resolving a merge* — which belongs to no parent's diff — left the name before it unreachable at any similarity threshold. From 2.56 the walk crosses such a rename but prints no record of it (#1779), so it still cannot say which names the note had. The names are recovered instead from the walk `get_file_at_ref` already trusts (`git log -m --first-parent --follow --name-status`, argv shared through `_first_parent_records_args` in `_cli_engine.py`, reached through the port's `revisions_changing(first_parent=True)`), so the two readers identify a note the same way. Each segment carries `acquired_at` (the commit that gave the note that name — its rename or its creation), `after` (that commit's first parent: excluded, and with it everything older) and `through` (the newest commit at which the name was the note's own). Those bounds are what keep the enumeration honest without a lineage filter: `after` excludes whatever held the name before this note, and a note that reuses a name *after* the rename is not an ancestor of the rename commit. `acquired_at` settles the one commit two segments both contain — the rename touches both names — and it settles it the same way whatever order the names were discovered in.

  A first-parent walk alone is not enough for one shape, which the review of #1314 found: where a merge-resolution rename joined a branch that had *also* renamed the note, the merge records one rename, from the trunk's name straight to the name it settled on, and the name the branch used appears in no first-parent diff at all — so the branch's own commits, made under that name, went unreported and its rename rendered as the trunk's name being deleted. Each other parent of a rename-carrying merge is therefore asked what the note was called at it (`_renamed_from`, the rule behind `resolve_path_at_ref`, against the merge), and a third name opens a walk of its own, bounded to that branch. Discovery is capped at `_MAX_NAME_WALKS` chains: past it the recovery reports fewer of the note's names, never names that are not the note's.

  The walk yields nothing — leaving both readers exactly as they were — for a note that never changed name, whose `--follow` walk already covers it, and for a line of descent that never reached the note's birth, where the oldest name's boundary is unknown.

- The two single-note readers then **supplement** what `--follow` found, rather than replacing it (`_with_earlier_names` for history, `_rows_with_earlier_names` for the per-commit diff). One `git log --format=%H` per segment, bounded to that segment and carrying the caller's own `--since` / `--until` / `-n` (and, for the diff, `--not <ref>`), collects the commits under each earlier name; anything the caller does not already have is added. Deliberately **no `--follow` on these walks**: the names are known already, and leaving rename detection out is what lets git apply its ordinary merge simplification — so a merge is listed only where it changed the note relative to what it merged, and the commits from a merged branch stay individually listed rather than collapsing into the merge. (Passing `-m --first-parent` to the enumeration would have been the small fix and the wrong one: it substitutes the merge for the branch commits that a caller asking who changed a note wants to see.) Where something *is* added, the union is reordered by `git log --no-walk`, which puts commits gathered from several walks into one dated sequence without this module comparing timestamps across time zones; where nothing is, the caller's result is returned untouched. The per-commit walk additionally needs the name the note had at each commit, since `git show <sha> -- <today's name>` returns nothing for a commit that predates the rename — the commit that *performed* a rename is named by what the note became, which is the name `_rename_aware_diff_args` has to target for git to pair the rename rather than report a deletion.

- `get_file_at_ref(query)` (#1137): returns a note's content at a revision, resolved **by note rather than by path**. Git records paths, blobs, and add/rename events and nothing else, so identity is derived only from what it records: `git log -m --first-parent --follow --name-status -z --find-renames=30 <ref>..HEAD -- <path>` is walked newest-first carrying a tracked path. An `R old new` record whose *new* side is tracked moves the tracked path back; an `A` on the tracked path stops the walk and **raises**, because git is saying the file at that path was created within the range; a `C` (copy) raises for the same reason; `D`/`M`/`T` continue; any other record raises, since an unrecognised record is not evidence of continuity. `-m --first-parent` is load-bearing rather than decorative: a rename performed *while resolving a merge* belongs to no parent's diff, so a plain walk returns no records at all and the caller would fall through to trusting today's path at an old revision. `--find-renames=30` matches `resolve_path_at_ref`'s threshold (#338); the rename limit is pinned with `-c diff.renameLimit` so the boundary is a property of this code rather than of the operator's git config. Two checks bracket the walk: `merge-base --is-ancestor` (a revision on rebased-away history cannot anchor the range; the revision is first resolved to a full commit id with `rev-parse --verify --quiet <sha>^{commit}`, so a prefix a blob shares cannot trip the bare `merge-base` or `ls-tree`, and `merge-base`'s exit 1 alone means "not an ancestor") and `ls-files` (a note on disk that git never tracked leaves no creation record to stop the walk, so the walk alone would return the *previous* file's bytes under the new note's name). The content lookup then deliberately avoids `<ref>:<path>`: that is a revision expression rather than a pathspec, and an unmatched one resolves to whatever else git can parse — for a note named `star*note.md` it returns the *commit*, after which `cat-file blob` fails on stderr with exit status **zero**, which reads back as an empty note. Instead `git ls-tree -l -z <ref> -- <pathspec>` yields the entry's mode, object id and size in one call, with the pathspec built literally like every other in this package (above); a symlink (mode `120000`, whose blob holds the link target rather than note content) or a non-blob entry is rejected there, the size is checked against `max_note_read_bytes` — except for a `section=` read, which is exempt exactly as the on-disk path is — and only then is the blob fetched by its own hash and decoded explicitly, so non-UTF-8 content is a `DocumentUnreadableError` rather than a decode error escaping the subprocess layer. A Git LFS pointer is refused rather than returned: the working tree holds real bytes only because the smudge filter ran at checkout, which this path does not go through, so restoring what git has here would write the pointer over the note. Every refusal the caller can act on — no git backing, a bad or unknown revision, a broken lineage, a path outside the vault, a symlink, the read cap, an empty or unknown `section=` — is an `InvalidRequestError`. That includes a `section=` read of a revision whose frontmatter does not parse: unlike on disk, where that is `DocumentUnreadableError`, the whole note at that revision is still readable raw, so the caller has a request to change to; invalid UTF-8 and an LFS pointer are `DocumentUnreadableError`; and a git command that fails (`merge-base`, `ls-files` or `ls-tree` exiting other than as documented, `cat-file`, the walk) stays a plain `ValueError` carrying git's stderr, never folded into a refusal (#1608). The path the walk resolves to must also lie beneath the vault prefix — the caller's path is confined by `validate_history_path`, but a repository can hold far more than the vault, and a note renamed in from outside carries a path from outside. Unlike its siblings this **raises** on a vault without git: an empty string is indistinguishable from "the note was empty at that revision", which a caller about to restore content must not be handed.
- `committed_revision(repo_path, path)` (#1137): the overwrite breadcrumb. Returns the note's newest commit **only when the working copy still matches it** — the note must be tracked (`ls-files`) and `git diff --quiet <that commit> -- <path>` must be clean. The comparison is against the *named commit* rather than `HEAD` deliberately: the commit worker runs on its own thread and does not hold the vault's write lock, so a HEAD-relative check can answer about a commit the first probe never named. Returns `None` for every unanswerable case rather than raising, because a write must never fail over a breadcrumb. The probe and the write are held under the vault's re-entrant write lock by `WriterFacet` (`DocumentManager.write_scope()`), because a decision made from the current state is only true if nothing else writes the note between reading that state and acting on it: without it, a concurrent rename could put a *different* note at the path and the breadcrumb would name a commit belonging to a note this write never replaced. The bulk maintenance path calls `DocumentManager.write` directly and so pays neither the lock hold nor the probe.

Both methods use the existing `_git_env()` / `_cleanup_git_env()` pattern for credential forwarding and cleanup. Path arguments are always admitted by the reader facet and validated before being passed to the git layer. No shell injection is possible because all subprocess calls use list arguments with `shell=False`.

**MCP response envelope**: the MCP wrappers for `get_history` and `get_diff(per_revision=True)` return a `{"revisions": [...], "total": N}` envelope rather than a bare list, so the structured payload is self-describing on the wire. FastMCP otherwise auto-wraps list-typed tool returns under a synthetic `"result"` key (`x-fastmcp-wrap-result: true` in the output schema), which forces clients re-reading persisted MCP content to know FastMCP's wrapping convention to find the data. The Python façade (`ReaderFacet.get_history`, `ReaderFacet.get_diff`) stays list-returning; only the MCP-tool wrapper transforms to the envelope. `get_diff(per_revision=False)` keeps its existing `{"diff": str}` shape since it is already self-describing. Each entry names its revision in a `revision` field, the value `read(revision=...)` and `get_diff(since_revision=...)` take as given; the tools and the library types (`HistoryEntry`, `RevisionDiff`) carry no abbreviated form of it (#2502).

**Attachment history & diff (#342).** `get_history` and `get_diff` accept a
`.md` note OR a configured attachment, validated by `validate_history_path`
(distinct from the strict-`.md` `validate_path` that the write/edit/read paths
use). `get_diff` lets git classify each attachment: a binary file (git
`--numstat` reports `-\t-`) returns a `git diff --stat` size/rename summary,
while a text attachment (`.svg`, `.csv`, …) returns a full unified diff. `.md`
notes are unchanged. The per-revision path (`per_revision=True`) is rename-aware
per commit (#683): for each commit it resolves the path's rename against
that commit's parent (`resolve_path_at_ref(git_root, "{sha}^", commit_path, …,
to_ref=sha)`) and diffs the two blobs (`git diff {sha}^:old {sha}:new`),
classifying binariness per commit, so a renamed binary pairs into
`{old => new} | Bin OLD -> NEW` instead of an add/text stat. A copied file
renders as a plain add (binary classification still correct; copy records are
skipped by `resolve_path_at_ref`). Non-rename commits use
`git diff {sha}^..{sha} -- path` (behaviour-preserving), and a parent-less
(root) commit falls back to the add-form `git show`. A pure rename with
byte-identical content produces an empty two-blob diff; the per-commit path
synthesizes a `{old} => {new} (renamed, no content change)` marker in that case
(#683). Known bounds: per-commit rename pairing relies on git's
`--find-renames=30` similarity threshold (a binary rename with a large edit
may render as separate add/delete rather than a paired `{old => new}` stat), and
a per-commit diff of a merge commit renders the first-parent diff rather than a
combined diff.

### Release channels

The release model is trunk-based: `main` is trunk, every change merges
there, and **merging is not releasing**. A merge rebuilds only the
rolling `edge` channel, once its CI passes; a release is a **reviewed release pull request**
(the knope release-PR flow). The [release north star](release-north-star.md)
says where the system is going; this section describes what is built. Two
workflows implement it: `Release Prepare` (`release-prepare.yml`, `workflow_dispatch` on the
ref to release from — `main` or `release/X.Y`) has knope compute the
version from conventional commits since the last reachable release tag,
write the `CHANGELOG.md` section, stamp the version-coupled files, and
open (or force-refresh) a release PR from the per-base prep branch
`knope/prepare/<base>`; merging that PR is the release decision, and
`release.yml` (`Release`) then builds and checks everything from the merge
commit, tags it via knope's tag-release workflow and runs the publish
fan-out. Prepare refuses a
dispatched commit whose `Property tests` run (Hypothesis with ten times the
examples, on every push to `main` and `release/**`) has not passed, so each
release has had dynamic analysis before it (#2843).
**Prerelease-ness is a property of the reviewed diff, not a dispatch
flag**: the prepare `channel` input (`auto`/`rc`/`stable`, rc being the
`release/*` derivation default) picks the series at prepare time, an
`-rc.` suffix in the merged version marks a pre-release, and every
publish gate derives from that plus tag ordering. An `override_version`
input covers ranges knope counts nothing in (only `feat`, `fix`, and
`!`/`BREAKING CHANGE` drive the computation) and post-collision
recovery. The project marks a breaking change with `!` in the title only:
a squash commit carries the pull-request body as its message, and knope
reads a body line opening with `BREAKING CHANGE:` as a footer, taking it
and every line after it into the changelog. The `PR Title` CI job therefore
also runs `scripts/check_pr_body.py`, which refuses such a line (#2685).

Two kinds of pull request reach `main` as a merge commit, an integration
branch's final one and a release port. Every other pull request is
squashed, so that knope reads one conventional subject for it.
A ruleset names the merge methods a branch allows and cannot tie one to
the head branch, so the rule is checked after the fact: the `Merge method`
CI job runs `scripts/check_merge_method.py` on each push to `main` and
fails when a new merge commit on the first-parent line is the merge of any
other pull request, or of none (#2936). The `main` and `integration/*`
rulesets allow a merge commit and a squash, and no rebase merge.

Every change is to reach `main` through a pull request, the owner's
included. The `main` ruleset grants the repository admin role its bypass
with `bypass_mode: pull_request`, the mode in which an actor bypasses the
rules on a pull request only. A direct push from an admin, from a token of
an admin or from an agent session under the owner's credentials then has no
bypass to use; `docs/design/reference/github-rulesets.md` holds GitHub's
wording and what of it is still unobserved here. One override is left to the
owner: merging a pull request whose required checks have not passed
(#2942). The release-branch and tag rulesets keep `always`, which the
clean-up of spent release branches and pre-release tags relies on
(`docs/contribute/repository-protection.md`, "Who bypasses, and how").

The `integration/*` ruleset names no bypass actor (#2934). An integration
branch serves no release flow, and the one push it took was a merge of
`main`. That merge reaches the branch through a pull request from
`sync/<epic>`, merged with a merge commit so that the branch keeps the
ancestry of `main` (`docs/contribute/integration-branches.md`, step 4). The
owner gives up the override there too: a child pull request whose
`CI Success` has not passed cannot be merged. Creating an integration
branch needs no bypass; `docs/design/reference/github-rulesets.md` records
that as observed, with what is still unobserved until an integration branch
is created under the empty list.

The repository's merge settings are a checked-in file as well,
`.github/repository-settings.json`, which `bootstrap.yml` applies with one
`PATCH` (#2935). It names auto-merge, the three merge methods and the
default title and message of a squash commit and of a merge commit. The
values are the ones the repository had when the file was written, so the
first apply changes none of them. The file exists so that a setting the
changelog and the `Closes` lines rest on is reviewed like a ruleset, and so
that a check can compare the live values with it. Two settings the same
endpoint takes are left out because nothing here depends on their value:
`delete_branch_on_merge` and `allow_update_branch`.

Bootstrap applies the files whenever it runs: on a push to `main` that
touches one of its trigger paths, `pyproject.toml` among them, and on
demand. A ruleset or a setting changed by hand stays changed until that
next run, which resets it without a report, and a ruleset that no file
names is never reset. The `Protection check` workflow reads the live state
every week and `scripts/check_protection.py` compares it with the files
(#2935). The check is a workflow of its own and not a job of
`bootstrap.yml`: it only reads, and it needs a schedule, which bootstrap
must not have, because a weekly apply would reset every change before a
check could report it. A value matches when every key the file sets has
the same value live. GitHub adds keys of its own to what it returns, so a
key the file leaves out is not compared. A live ruleset that no file names
is a difference. A failed scheduled run opens a tracking issue through
`scheduled-failure.yml`; what to do about a difference is left to a person,
so the check repairs nothing.

Each required status check in the rulesets names the GitHub Actions app as
its source (`integration_id` 15368). A status of the same name set by
another app or through a personal access token is then not accepted for the
merge; an entry without the key names no source at all (#2941;
`docs/design/reference/github-rulesets.md`, "Required status checks and the
app that reports them").

Three channels, with distinct identities and promises:

| Channel | Identity | Built from | Promise |
|---|---|---|---|
| **edge** | none — the commit is the identity | each `main` commit whose `CI` push run passed | newest merged code that passed CI, rolling and disposable; no tag, release, version bump, or manifest change |
| **rc** | `vX.Y.Z-rc.N`, target fixed at cut time | a `release/X.Y` branch, or quiescent trunk when the rc continues a reachable series of the target version | a stabilisation step toward exactly that version (a fresh series starts at `X.Y.0-rc.1`) |
| **stable** | `vX.Y.Z` | quiescent `main` (default) or the promotion of an rc series | promotion of a verified build to every distribution surface |

**The default release path is trunk.** Dispatching `Release Prepare` on
`main` at a quiescent commit prepares a stable from HEAD — no branch,
no ceremony. The short-lived `release/X.Y` branch is the exception tool
for exactly two cases: a dirty trunk whose unfinished work must be
excluded (cut the branch from the last quiescent commit behind HEAD,
stabilise with rcs, then promote), or a patch to an already-shipped
release while `main` has moved on (create the branch retroactively from
the tag). Promoting an rc series is not a special mode: it is a plain
`channel: stable` prepare on the same ref, guarded by the
**same-source promotion guard** (`scripts/promotion_guard.sh`, invoked
from `knope.toml` before the Release step): the promotion diff against
the highest reachable rc of the target may contain only release stamps
and `docs/releases/**` — any other commit landing in between forces a
new rc, and a refusal fails before any tag exists. Two operator rules
are load-bearing: never use GitHub's "Update branch" on a release PR
(the only refresh is re-dispatching prepare, which recreates the prep
branch from base), and on `main` the ruleset's strict required checks
hard-block merging a stale release PR (#2790); `release/*` is not strict,
so check the base there before merging.

**The cut criterion — when trunk is safe to release.** An epic that
ships atomically makes trunk unreleasable while it is open: preparing a
release on `main` would ship HEAD mid-story. Whether trunk is
quiescent is judged from a queryable signal recorded on the epic —
preferably the **current package**, the lowest open `NNN content-name`
milestone, with no open issues, and the **`ships-atomically` label** as the
fallback when no package is committed yet. `release-prepare.yml`
carries an **advisory step** on every `main` dispatch that surfaces both
signals — which open packages a stable cut would close and which it leaves
open (it still warns about an older version-named milestone with open
issues), and each open `ships-atomically` epic (with a
count of its still-open native
sub-issues, so a cross-repo epic whose children live elsewhere stays
visible) — and it warns without blocking, since the cut may be
intentional. An open atomic epic with unclosed children means either
releasing from a commit before the epic started (a `release/X.Y` branch
cut from there) or waiting.

**The set is written down once** (#3186): `distributions.toml` lists each
distribution's name, project file, dependencies within the set, stamped
manifests and artifacts, in publish order. `scripts/distributions.py` reads it
for the stamper, the promotion guard, the port script and the build. knope
cannot read it, so `versioned_files` repeats the project files and a test
compares the two. The root `pyproject.toml` is the server's and holds the uv
workspace; every other distribution is a folder under `packages/` with its own
project file, `LICENSE` and `README.md`, so that each builds from its own
folder. One `uv.lock` and one environment serve them all. The stamper refuses
the release when a project's requirements within the set differ from the list,
or when one is not an exact pin. That check is ours, because `uv lock --check`
passes a stale pin between members of a workspace
(`docs/design/reference/python-packaging-boundaries.md`).

**Stable** runs the full pipeline: the merged release PR carries the
version in the `pyproject.toml` of every distribution (knope's only
versioned files), in the pins between the distributions and in `uv.lock`
(both stamped by `scripts/stamp_manifests.py` on every prepare) and in the
committed pins of `server.json` plus the two Claude-plugin manifests
(stamped by the same script on stable prepares only — fail-loud, never
warn-and-continue); on merge, knope cuts the `vX.Y.Z`
tag and GitHub release, PyPI receives the wheels + sdists, the Docker
image publishes `:vX.Y.Z`
plus the rolling `:latest`/`:vX`/`:vX.Y`, `.deb`/`.rpm` packages attach
to the GitHub Release, the Claude Code catalog entry in
`pvliesdonk/claude-plugins` is updated by a direct commit (the job first
verifies `.claude-plugin/plugin` exists at the tag — a `git-subdir`
entry pointing at a missing path is uninstallable — validates the bumped
`marketplace.json`, then pushes with a five-attempt rebase-retry loop
for concurrent sibling releases), and the MCP Registry receives the new
`server.json`. The rolling pointers are **ordering-aware**:
`:latest`/`:vX`/`:vX.Y`, the GitHub latest-release pointer, the docs
`latest` alias, the marketplace entry, and the registry entry only move
for a release that is the newest in its series, so a backport patch cut
from an old `release/X.Y` never repoints them backwards; the immutable
`:vX.Y.Z` always publishes.

A stable cut from `main` also closes every finished package milestone
(`scripts/package_milestones.py close`), at any ordinal: all its members
closed by the tag's commit, with at least one completed or merged. The
title stays and the description records the version. A package with an
open member stays open and keeps it. The step is advisory: a failure
warns, leaves the milestone open and never fails the release.

**rc** exercises the pipeline without touching public catalogs: knope
cuts a `vX.Y.Z-rc.N` tag and marks the GitHub Release as a pre-release,
the Docker image publishes `:vX.Y.Z-rc.N` and moves the rolling `:rc` tag
while the candidate is ahead of the newest stable (no
`:latest`/`:vX.Y`/`:vX` movement), PyPI receives the wheels and sdists
because the rc's mcpb bundle installs from there, and the
mcpb bundle and `.deb`/`.rpm` packages are built from the merge commit
and attached for manual smoke-test (an rc package's postinstall pulls
the wheels from the release itself, so it does not wait for PyPI).
The Claude Code catalog publish and
the MCP Registry publish are skipped; rc prepares leave the
`server.json`/plugin pins untouched at the last published stable, since
the registry and the marketplace serve stable releases only.

**There is no merge-back of features.** A stable released from a
`release/*` branch is followed by an automated **bookkeeping port PR**
to `main` (an ordinary PR, reviewed and merged like any other); rcs port
nothing. knope anchors the next version and the changelog range on the
newest stable tag reachable from the branch it prepares on, so when the
branch release is the repository's newest stable the port PR is a real
merge of the release commit plus its version stamps, and **must be
merged with a merge commit** (#1328); an older backport's port carries
the changelog section and notes page only, because merging its ancestry
would make it knope's anchor and drag `main` backwards. A prepare whose
computed version — or whose rc's stable base — is already tagged
repo-globally refuses with the remedy in its message (#1326), so a port
that has not landed surfaces at prepare time, not at tag time.

The `edge` channel is produced by a separate `Unstable channel`
workflow (`.github/workflows/unstable.yml`), not `release.yml`. It
publishes only a `main` commit whose `CI` push run concluded success
(#2789): it triggers on the completed `CI` run (`workflow_run`), not on
the push, so `edge` lags `main` by one CI run and a red `main` is never
published. Each run rebuilds `ghcr.io/pvliesdonk/markdown-vault-mcp:edge`
and an `mcpb-bundle-edge` artifact at the constant version `0.0.0-dev`
from the newest first-parent `main` commit with a successful `CI` push
run (`scripts/edge_commit.sh`), not from the commit that triggered it.
CI runs on `main` can finish out of order, and a run that starts later
always resolves the same commit or a newer one, so `edge` never moves
backwards. Publishing runs share one concurrency group without
cancellation; a CI run that did not pass joins a group of its own.
Manual dispatch goes through the same resolver. The gate is the whole
run's conclusion, so a failed job outside the `CI Success` check (the
Dependency Audit) also holds `edge` back. The channel leaves no tag or
release behind (the image's `org.opencontainers.image.revision` label,
stamped explicitly from the resolved commit, carries the exact commit).
The docs site's rolling `unstable` version still deploys on every push
to `main` (`docs.yml`), without waiting for CI.

**A release is built before it is tagged** (#3194). `release.yml` runs in
four steps, each waiting for the one before:

1. `check` refuses a merge that is not a release decision, and a version
   whose tag already exists.
2. `build` calls the reusable workflow `build-release.yml`, which builds and
   checks every artifact from the merge commit's SHA. It has no write
   permission and no secret, and it also fetches the one tool a publish job
   needs, `mcp-publisher`. Its files travel to the later jobs as workflow
   artifacts.
3. `release` runs the promotion guard, creates the tag and the GitHub
   release, and computes the channel ordering.
4. The publish jobs upload the files from step 2 and build nothing, except
   `publish-docs` (below).
   Each distribution has a PyPI job of its own, which uploads only its files
   and needs the job of each distribution it depends on. A test compares
   those jobs with `distributions.toml`. One job for all would use the
   publish action twice, which it does not support, and GitHub does not
   guarantee the order of a matrix.
   `publish-pypi-core` uploads the library, and `publish-pypi` then the server,
   which requires the library at exactly its own version. Both
   stay in `release.yml` itself, because PyPI does not accept
   a [reusable workflow](https://docs.pypi.org/trusted-publishers/troubleshooting/)
   as a trusted publisher.

**What points at a release moves last** (#3196). `publish-claude-plugin`
waits for `publish-pypi`, `publish-registry` for PyPI and Docker, and
`publish-docs` for PyPI, Docker and the GitHub release's files, so a failed
publish leaves all three at the previous release. No workflow deploys on the
`release: published` event, which fires in step 3.

`publish-docs` runs `scripts/deploy_docs.sh`, where `mike` builds the site a
second time: `mike` has no command that publishes a site built earlier. The
`docs` job of step 2 has by then built the same commit with `--strict`, so a
broken page is found before the tag. The script moves `latest` unless a newer
series holds it, and leaves a series alone that already shows a newer patch.
It compares with what the site shows, not with the tags, because a tag exists
before its release can be installed. For the same reason
`release-notes-publish.yml`, which refreshes a notes page edited later,
rebuilds the release the site shows for that series.

A release that stops in step 3 or 4 is finished by re-running its failed jobs
(#3195). The publish jobs fetch each file by the artifact ID that its build job
reported, not by name, so a file uploaded later under the same name is
refused; the image and `mcp-publisher` are fetched by name and compared with a
checksum before their first use. `publish-pypi` leaves `skip-existing` unset, because
that option goes by the file name alone, while PyPI accepts an identical file
again and refuses another
([reference](reference/repeated-publishing.md)).

What the build checks:

| Artifact | Check |
| --- | --- |
| Wheel and `sdist` | `twine check` with the version the pinned PyPI publisher bundles (`scripts/check_publishable.sh`, which CI runs too); the wheels are installed with the locked dependencies and the command started, in a job that hands over no files |
| Desktop bundle | The `build-mcpb` composite renders the version into the manifest, validates, packs and inspects the bundle; `packaging/pre-release-checks.sh` asserts the plugin manifests and the vault screen |
| Plugin zip | The `build-plugin-zip` composite vendors the wheel of every distribution and verifies that the packed zip launches from them |
| Linux packages | Name, service unit and the version in the post-install script are read from the package. They are not installed: the script installs a version that is not published yet |
| Docker image | Built for both platforms into one OCI archive, and each platform's image is started |
| Documentation | `mkdocs build --strict`; hands over no files |

`publish-docker` copies that archive to the registry with `skopeo` and
compares the digest of what it pushed with the digest that was built, which
the build has already compared with the archive itself. The
published image is therefore the checked one, not a second build of the same
commit. The manually dispatched `Pre-release check` calls the same
`build-release.yml`, so it rehearses exactly what a release builds.

> The operator-facing companion to this section — when to cut, the cut
> criterion, and the branch-vs-trunk decision — lives under "Release
> model", "Unstable channel", and "Release machinery" in `CLAUDE.md`.

### Future Work

- **FastMCP OAuth**: implemented via `OIDCProxy` (see OIDC Authentication section above).

## Implementation Plan

### Phase 1: Core Library + API Validation

**API surface**: `Vault.__init__`, `search`, `read`, `list`,
`build_index`, `reindex`, `build_embeddings`, `embeddings_status`,
`list_folders`, `list_tags`, `stats`.

1. Create repo structure, packaging, CI/CD (adapted from ifcraftcorpus)
2. Copy + adapt `providers.py` and `embeddings.py` (rename to `vector_index.py`)
3. Implement `scanner.py`: frontmatter parsing, heading-based chunking,
   `ChunkStrategy` protocol
4. Implement `fts_index.py`: generic FTS5 with `document_tags`, RRF hybrid
5. Implement `tracker.py`: hash-based change detection
6. Implement `vault.py`: thin façade tying it all together
7. Tests for all modules (fixtures with sample .md files covering: no
   frontmatter, partial frontmatter, malformed YAML, deep headings, unicode,
   invalid UTF-8)
8. **Validate API**: configure `Vault` with ifcraftcorpus settings
   (`required_frontmatter=["title", "cluster"]`,
   `indexed_frontmatter_fields=["cluster", "topics"]`). Build index, run
   search, verify tag filtering works. If the API doesn't accommodate the
   corpus use case, fix it before Phase 2.

### Phase 2: MCP Server + CI/CD

**API surface adds**: MCP tools, CLI.

9. Implement `server.py` with all read-only tools, `ToolAnnotations`,
   lifespan hooks
10. Implement `cli.py`: `serve`, `index`, `search`, `reindex` commands
11. Configuration loading (env vars)
12. Docker + GitHub Actions + PyPI (adapted from ifcraftcorpus)
13. Validate against Obsidian vault (`pvliesdonk/obsidian.md`) as read-only
    vault
14. MCP tool integration tests using FastMCP test client

### Phase 3: Deploy + Write Support

**API surface adds**: `write`, `edit`, `delete`, `rename`.

15. Deploy to homelab (Traefik + mcp-auth-proxy)
16. Write support: `write`, `edit`, `delete` tools
17. `on_write` callback with git strategy
18. `rename` tool
19. Test with Obsidian vault in read-write mode
20. Evaluate YAML config need

### Phase 4: Publish + ifcraftcorpus Refactor

21. Publish markdown-vault-mcp 1.0 to PyPI
22. Refactor ifcraftcorpus to depend on markdown-vault-mcp
23. ifcraftcorpus becomes thin wrapper + domain tools + subagent prompts

## Testing Strategy

This section records the project's decisions about the shape of its tests. The
practice they rest on, read from primary sources, is in
[test sizes and levels](reference/test-sizes-and-levels.md),
[unit test design and test doubles](reference/unit-test-design-and-doubles.md),
[pytest test design](reference/pytest-test-design.md) and
[property-based testing, coverage and mutation testing](reference/python-property-and-coverage-testing.md).
The policy also follows the test, coverage and warnings criteria of the
OpenSSF Best Practices badge, recorded in
[OpenSSF Best Practices criteria on tests](reference/openssf-best-practices-testing.md).
The account holder's decisions are quoted verbatim on
[#2778](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2778).

Each new or changed test follows the rules below. The existing suite predates
them: in December 2026, 30% of its tests were small by these definitions, and
MCP-client and CLI tests took half the run time while repeating conditions
already checked lower down. It is migrated subsystem by subsystem under
[#2797](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2797).

### Test sizes

A test's size is defined by the resources it uses, as Google defines it, not
by how much code it covers.

- **Small:** one process and one thread. It may not sleep, start a
  subprocess, open a socket, or touch the disk except through a hermetic
  in-memory stand-in. Whatever does I/O is replaced by a test double. It
  also finishes in under 100 ms: size caps time as well as resources, as
  Google's sizes do, so a pure test that runs longer, such as the long
  lengths of an exhaustive sweep, is medium (#2861).
- **Medium:** one machine. It may start subprocesses (git), threads (a
  `Vault` starts its writer thread), localhost servers and real files. A
  test that reads the real clock is medium too: one that bounds a
  computation's elapsed time, because that bound is the only observable of
  the slowdown it guards, says so beside its marker (#2861).
- **Large:** anything else, including the Docker PostgreSQL fixture and a
  browser.

A test declares its size with the pytest marker `small`, `medium` or `large`,
registered in `pyproject.toml` under `--strict-markers`, so `-m small` or
`-m "not large"` selects by size. During the setup and call phases of a test
marked `small`, the plugin `tests/fixtures/size_guard.py` fails the test when
it starts a subprocess, creates or connects an `AF_INET` or `AF_INET6` socket,
starts a `threading.Thread` or calls `time.sleep`. Unix-domain sockets stay
allowed, because asyncio's event loop opens a socket pair. It also fails the
test when it opens a file, lists a folder or changes the tree (#2859). Reading
code, the interpreter's files and installed packages stays allowed, and so
does `importlib.metadata`'s lookup of a package's version (#3032).
Session-scoped fixtures, shared infrastructure built once, set up without
that check. `os.stat` and SQLite's own file access are not guarded. A test without a
size marker is not checked until its subsystem is migrated under
[#2797](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2797).

A test of any size that leaves a `threading.Timer` running gets an error at its
teardown from the plugin `tests/fixtures/timer_guard.py`, which names the
timer's callback and cancels it (#2752). Left alone, the timer fires during a
later test on the same worker and writes into the log that test captures
(#2969). Other threads a test leaves behind are not reported.

`tests/migrated_subsystems.toml` lists the migrated subsystems, each by the
source files it owns and its test files, as path patterns; a source file
belongs to one subsystem (#2858). An entry for tests of the repository itself,
such as its scripts, workflows and test tools, names no source files (#3118).
A migration batch adds its subsystem to the
list in the pull request that migrates its tests. From then on, the plugin
`tests/fixtures/migrated_subsystems.py` fails collection when a test in one of
the subsystem's test files carries no size marker, and the subsystem's source
files have their patch coverage measured from small tests (§ Coverage).
`scripts/migrated_subsystems.py` reads the list, and a test checks that every
pattern in it still matches a file.

The `large` marker is added by `tests/fixtures/large_tests.py` to every test
that requests the `postgres_server` fixture, directly or through
`postgres_schema`, and to every test marked `browser`. A test that reaches
PostgreSQL or Docker any other way (`getfixturevalue`, a direct `docker`
call) marks itself `large`. A test that is large by that rule and also
marked `small` or `medium` fails collection (#2796).

### The level a behaviour is tested at

- Each condition of a behaviour is tested once, at the lowest level that can
  observe it, normally a small test of the unit that owns it.
- A test through the `Vault` facade checks that the units are wired together,
  not the conditions they already check.
- MCP-level and CLI-level tests check only what exists at that layer: that
  the tool or command is registered and reachable, its argument validation,
  the shape of its payload or output, and how outcomes map to results and
  errors.
- When a higher-level test finds a fault that no lower-level test caught, a
  lower-level test is added for it.

### Interfaces

- The library's export surface is strict: it is guarded by
  `tests/public_import_surface.txt`, and the
  [library north star](library-north-star.md) says what belongs in it.
- Internal units are tested too, including modules with a leading
  underscore. Each unit is tested through the interface it offers its
  callers, never through another unit's internals, and never by patching
  the unit's own private helpers.

### Test doubles

- A collaborator that runs in-process without I/O is used as it is. A real
  store opened in memory, such as the SQLite keyword index on `:memory:` or
  the numpy vector store with no file, counts as one: it runs in the test's
  process and thread and touches no disk (account holder, #2783).
- A collaborator that does I/O and has no in-memory form (the filesystem,
  git, the clock, the embedding provider) is replaced by a shared fake in
  `tests/fixtures/`.
- Each shared fake passes the same contract suite as the real
  implementations, so it stays faithful: for example the store and vector
  conformance suites, and the scenarios that run against every registered
  version-control engine.
- The clock is `_clock.py`'s `Clock`: `monotonic()` for deadlines, `now()`
  as an aware UTC datetime for stamps, and `sleep()` (#2860). A unit that
  waits or retries on time takes one through a parameter that defaults to
  `SYSTEM_CLOCK`. In a small test it gets `tests/fixtures/clock.py`'s
  `FakeClock`, whose `sleep` returns at once and records the wait, and the
  test asserts on the waits instead of on elapsed time. These units take one:
  the SQLite lock retry in `_fts_connection.py`; `ChangeTracker`, between two
  reads of a file; `IndexManager`, for the interval between checkpoints;
  `IndexWriteCoordinator`, for the read and drain budgets; and
  `GitWriteStrategy`, as `GitWriteSettings.clock`, before it looks at the
  working tree again. A wait on a future or an event stays a real one. Asyncio
  deadlines are not covered: they run on the real event loop (#2889).
- Work run after a delay goes through `_scheduler.py`'s `Scheduler`, whose
  `call_later` returns a cancellable handle; `THREAD_SCHEDULER` starts a
  daemon `threading.Timer` (#2890); the git `PushScheduler` takes one. The
  server's file watcher waits through its own `_debounce.py`'s `Debouncer`,
  which takes the function that starts the wait, because nothing in the
  library debounces (#2020). In a small test, `tests/fixtures/scheduler.py`'s
  `FakeScheduler` runs the due callbacks on the test's own thread when the test
  advances its `FakeClock`, so a debounce or expiry is tested without a thread
  or a wait.
- A stub or an interaction assertion is used only where no fake fits, or
  where the interaction itself is the behaviour under test.
- An asyncio deadline, timeout or sleep runs on a real event loop, and its
  test is medium: no virtual-loop-time dependency is taken (account holder,
  #2889). Keep such waits short and end them on an `Event` or a future where
  the test can.

### Test policy

- Each new or changed behaviour gets a small test that would fail if the
  behaviour broke.
- Each bug fix adds a regression test that fails without the fix, at the
  lowest level that reproduces the bug.
- This policy is part of the contribution instructions in `CONTRIBUTING.md`.
  The OpenSSF badge's silver level requires a written test policy there
  (`test_policy_mandated`, `tests_documented_added`), and regression tests
  for at least half of recent bug fixes (`regression_tests_added50`).
- A test found flaky is quarantined, not retried: it gets a bug issue and
  the mark `quarantine(issue=<number>)`, which `tests/fixtures/quarantine.py`
  requires. `pyproject.toml` leaves quarantined tests out of every run that
  names no `-m` of its own, and CI runs them only on its weekly schedule, in
  a job outside `CI Success`. Fixing or deleting the test closes its issue
  (#2793).
- Every run is strict (#2794): pytest-randomly shuffles test order, with the
  seed in the run's header; every warning is an error except
  `ResourceWarning`, which is ignored until the suite's unclosed SQLite
  connections and files are fixed (#2839); pytest's `strict` mode is on; and
  pytest-timeout fails a test, fixtures included, after 300 seconds with
  every thread's stack printed.
- A pull request runs small and medium tests; large tests run after merge,
  on the weekly schedule and on manual dispatch (#2796). Three kinds of pull
  request run them as well: a release pull request, because nothing tests
  the tree again before it is tagged; one whose changed files cannot be
  listed; and, on the coverage run only, one that changes a path
  `postgres-range.yml` watches, because only large tests cover the
  PostgreSQL store and the patch-coverage gate would otherwise fail.
  The browser tests run only in the `Browser tests` job, part of
  `CI Success`, which builds the docs site and installs Chromium: on every
  event but a pull request, and on a pull request that is a release, whose
  changed files cannot be listed, or that changes what they cover, the
  configuration generator or the served vault app (#2849).
  `scripts/test_selection.py` makes both choices. A pull request's total
  coverage therefore leaves the large tests out; the whole-suite total is
  the one a push run measures.
- Property tests run deterministically on every change, under Hypothesis's
  built-in `ci` profile, and with ten times the examples and fresh inputs
  under the `nightly` profile in the `Property tests` workflow (#2795): on
  every push to `main` and `release/**`, so each commit a release can be cut
  from has its own run, which Release Prepare requires (#2843), and weekly as
  a backstop (#2842). Work lands in bursts that end in a release, which a
  daily run would miss. A test's own example cap goes through `examples(n)` in
  `tests/fixtures/hypothesis_budget.py`, which scales it by the loaded
  profile, because a test's own settings take precedence over a profile.

### Coverage

- Coverage is a floor, not a target. The total gate (`fail_under = 80`) and
  the 80% patch gate in CI stop coverage from decreasing. The quality aim is
  that each behaviour is checked by a test, not that each line runs.
- The total is measured over the whole suite, because the OpenSSF badge's
  coverage criteria measure the test suites as a whole: 80% statement
  coverage for silver, and 90% statement plus 80% branch coverage for gold.
- Once a subsystem is migrated, its patch coverage is measured from small
  tests only, so that a medium or large test no longer counts towards it.
  When a pull request changes a migrated subsystem's source file, the
  coverage run runs the small tests a second time, with coverage and no total
  floor. The patch gate then checks those files against that run alone, and
  every other changed file against the whole run; the worse of the two
  results is the gate's (#2858).
- Mutation testing, which changes a line and checks whether a test fails, was
  tried on the path policy in December 2026
  ([#2784](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2784)).
  The tests ran every statement of the module, and still 16 of its lines
  could be changed unnoticed where a test was worth having. So it measures
  something coverage does not. It is not a gate, because some of the lines it
  names need no test. Whether pull requests get a report of it is open
  ([#3182](https://github.com/pvliesdonk/markdown-vault-mcp/issues/3182)).

### PostgreSQL test containers

The PostgreSQL fixture normally removes its own disposable container at teardown.
After a killed pytest process (#1952), the next `start_container` also reclaims
version-labeled containers only when native Linux initial PID/user namespaces,
boot, hostname and UID match and signal zero proves the creator PID absent.
Live/reused PIDs, permission failures, foreign or legacy labels and unsupported
platforms/namespaces remain untouched. Recovery uses inspected full container
IDs, has a shared ten-second budget, and never runs on the external-DSN path.
See [container ownership evidence and limits](reference/test-postgres-container-ownership.md).
`tests/test_postgres_cleanup.py` covers the guards and a real SIGKILL regression
in the existing PostgreSQL-range CI; normal startup failure logs remain available.

## Risks and Mitigations

| Risk | Mitigation |
|-|-|
| VRAM contention (Ollama on RTX 4060 8 GB) | `cpu_only` mode, batch embeddings |
| Vault scale (embedding store) | Grows with chunks (12 to 42 per note in the deployed vaults, #1370) and the model's width: 4 × chunks × dimensions bytes of vectors. Memory binds the resident numpy store; search time binds the streamed ones, SQLite (streamed by default since #1900) and PostgreSQL. Figures: [operating-envelope.md](operating-envelope.md); `embeddings_status` reports `stored_bytes` and `resident_vector_bytes`. Mitigations: a streamed store rather than numpy, then PostgreSQL or another backend behind the embedding store contract (`interfaces.py`, #1767); narrower vectors (float16, int8) are not implemented. |
| Concurrent writes (Obsidian + MCP) | Use git as sync layer. MCP server should not write directly to live Obsidian vault without git in between. |
| FastMCP breaking changes | Pin `>=3.0,<4`. Monitor for 4.0 migration. |
| `Vault` API doesn't fit ifcraftcorpus | Validate in Phase 1 before building MCP server. |

## Appendix: Decision Log

Decisions made during design review (2026-03-07):

| # | Topic | Decision | Rationale |
|-|-|-|-|
| 1 | Document identity | Relative path with `.md` extension | Avoids collisions between same-name files in different folders |
| 2 | Frontmatter handling | Optional by default; `required_frontmatter` config | Obsidian vaults rarely have frontmatter; ifcraftcorpus requires it |
| 3 | Hybrid scoring | Reciprocal Rank Fusion (RRF) | Fixes latent bug: raw BM25 vs cosine comparison |
| 4 | Phasing | Validate API against ifcraftcorpus in Phase 1 | Discover API mismatches before shipping |
| 5 | Code reuse | Copy + adapt (not move) | ifcraftcorpus stays as-is; temporary duplication accepted |
| 6 | Module structure | Thin façade + specialized modules | Avoid fat modules; prefer focused abstractions |
| 7 | Frontmatter filtering | `document_tags` table (indexed) + raw JSON blob | Performant multi-value filtering without `json_extract()` |
| 8 | Configuration | Phase 1: API. Phase 2: env vars. Phase 3: evaluate YAML | Avoid premature config complexity |
| 9 | Chunking | `heading` + `whole` with `ChunkStrategy` protocol | Extensible without over-engineering; `sliding` deferred |
| 10 | FastMCP | Pin `>=3.0,<4`; lifespan hooks; follow conventions | Proper init/teardown; forward-compatible |
| 11 | Write support | Separate frontmatter param; generic `on_write` callback | Git strategy as built-in; extensible for future strategies |
| 12 | Docker/CI | Bring early (Phase 2); adapt from ifcraftcorpus | Proven infrastructure, minimal changes needed |
| 13.1 | Error handling | Library raises typed exceptions; each tool maps them to the `designing-tool-outcomes` skill's four outcomes | The model always gets a next step, and only server faults reach ERROR |
| 13.2 | Logging | Follow FastMCP conventions; `logging.getLogger(__name__)` | Standardized, no `print()` |
| 13.3 | Concurrency | Library sync; `asyncio.to_thread()` in MCP layer | Appropriate for single-user; async provider as future work |
| 13.4 | FTS5 schema | `path`, `title`, `folder`, `heading`, `content` | Generic; domain filtering via `document_tags` |
| 13.5 | File extension | Include `.md` in document identifier | Unambiguous, matches filesystem |
| 14 | Python library use | Document as use case; `Vault` is primary API | MCP is one consumer; LangChain wrapper is downstream |
| 15 | Rename | Include in design, defer to Phase 2-3 | Touches every layer; not critical for initial release |
| 16 | Tool semantics | Mirror Claude Code Read/Write/Edit; MCP `ToolAnnotations` | Familiar to LLMs; `delete` marked destructive |

Later decisions (2026-08-13, #1033):

| # | Topic | Decision | Rationale |
|-|-|-|-|
| 17 | Long-running tools | Dual-mode via `fastmcp_pvl_core.jobs` (`register_long_running_tool` + generic `get_job_result`); the hand-rolled `SummaryJobStore` + `get_summary` pair is retired | Framework-owned machinery over per-tool queue-and-poll reimplementations; native MCP-tasks execution for capable clients, uniform polling fallback for the rest (no Anthropic client speaks tasks yet) |
| 18 | Client-model summarization (MCP sampling) | Rejected | Sampling is deprecated by the MCP spec (2026-07-28, SEP-2577) and was never supported by Anthropic clients; client-side fan-out, if ever, arrives via prompts/skills, not sampling |
| 19 | Index-maintenance tools | `reindex` / `build_embeddings` become dual-mode jobs awaiting their writer-submission `Future`; `get_index_status` / `embeddings_status` stay as observability tools | A fast run returns real results inline instead of `{"status": "queued"}`; slow runs promote to `get_job_result`; the status tools also cover boot/watcher work no call initiated, so they are not job pollers |

Later decisions (2026-08-14, #1035):

| # | Topic | Decision | Rationale |
|-|-|-|-|
| 20 | Client-side summarization | `summarize-subtree` MCP prompt carrying the plan → map → reduce recipe, registered config-dependently with a registration-time `${route_note}` slot (prefer-the-tool note when a backend is configured, standalone recipe when not); mapper/reducer prose derived from `_SYSTEM_MAP` / `_SYSTEM_REDUCE` | Prompts are served with the server over plain HTTP-hosted MCP (unlike plugin skills); covers keyless installs after sampling's rejection (decision 18). The recipe runs with or without subagents; trade-off prose is operator-facing and lives in `docs/reference/configuration.md` (its `DOMAIN-CONFIG-VARS` block) only. The plugin channel's `vault-summarize` skill + `vault-mapper` read-only agent wrap this same recipe rather than duplicating it (#1036, resolved) |
| 21 | Plugin bootstrap and repair | A `vault-setup` skill (discover candidates via `.obsidian/` markers → validate → write the plugin's stored options in user-scope `~/.claude/settings.json` (originally the `env` block, moved with decision 22) → instruct restart) plus a SessionStart doctor hook (`scripts/doctor.sh`) that emits guidance only when `MARKDOWN_VAULT_MCP_SOURCE_DIR` is unset or missing, silent when healthy | The plugin container is the natural repair path (#1042): skills and hooks keep working while the MCP server is down, settings-file `env` reaches the server process and beats the shell environment, project-scope settings are wrong for a per-user vault path, and a restart is the floor because servers only start at session start. Replaces the shell-profile-and-README dead end; no server-side "setup mode" needed (epic #1043 non-goal) |
| 22 | Plugin configuration screen | `plugin.json`'s `userConfig` and `.mcp.json`'s env wiring are generated from the config surface as a split-file pair (`claude-plugin-user-config` + `claude-plugin-env` with `fields_from`, template v3.6.0), sharing the mcpb screen's curated field set via a YAML anchor in `config-presentation.domain.yml`; `.mcp.json` env values are `${user_config.<id>}` references (exec-form only), replacing the legacy `${VAR:-default}` shell expansion; the plugin's `source_dir` ships without the mcpb `${DOCUMENTS}/Vault` default (an mcpb-host placeholder Claude Code does not substitute) | One fields map drives both files so the screen and its wiring cannot drift (#1040); values persist across plugin updates in `pluginConfigs`, sensitive fields (API key, git token) go to secure storage; the doctor hook and vault-setup skill resolve/write the plugin options surface accordingly (CLAUDE_PLUGIN_OPTION_*, `pluginConfigs[...].options`), with the env-block and shell environment demoted to legacy fallbacks |

Later decisions (2026-08-16, #1054):

| # | Topic | Decision | Rationale |
|-|-|-|-|
| 23 | Release model — how to cut an RC | Short-lived `release/X.Y` stabilisation branches cut on demand, not a long-lived `unstable` branch; prerelease-ness is a property of the branch (semantic-release branch groups: `main`→stable, `release/.*`→rc), not a dispatch flag; "run the latest code" is served by the versionless rolling `edge` channel; merge-back into `main` after any branch-cut release is mandatory | The disagreement that stalled the 4.0.0 cut. **Rejected:** a permanent `unstable` branch with cherry-picks forward to `main` — forward-porting is the expensive direction (epics are multi-commit and interleaved) and every quality gate is `main`-relative, so an unstable-first PR is measured against an ever-growing diff. **Rejected:** cutting rcs from trunk / a `prerelease` dispatch flag — a pre-release tag then asserts a next-version prediction semantic-release keeps falsifying (the `v3.2.0-rc.*` series that could no longer produce 3.2.0), and the flag can desync from the tag. **Rejected:** per-channel feature-flag defaults (preview-on in rc) — it dogfoods a configuration no user runs, whereas a release branch is bit-for-bit what ships. **Adopted** because a frozen branch's version is a decision made at cut time rather than an extrapolation, which makes the renumbering problem structurally impossible; the merge-back is a correctness requirement, since without the tag reachable from `main`, semantic-release recomputes the same version, finds it taken repo-globally, and reports "already released" forever. The channel identities, branch mechanics, and cut criterion are specified under [Release channels](#release-channels) above |

Later decisions (2026-08-18, #1082/#1086):

| # | Topic | Decision | Rationale |
|-|-|-|-|
| 24 | Release mechanics — how a release is cut | The knope release-PR flow replaces python-semantic-release: `Release Prepare` computes the version into a reviewed release PR, merging the PR tags and publishes, promotion is a plain stable prepare guarded by the same-source promotion guard, and a bookkeeping port PR replaces the mandatory merge-back. Decision 23's channel model (trunk-first, short-lived `release/X.Y`, rolling `edge`) survives intact; superseded within it are the semantic-release branch groups, the `finalize`/`force` inputs, the merge-back, and the rc-only-from-branch rule (an rc may continue a reachable series from quiescent trunk) | The version becomes a reviewed decision instead of a publish-time computation, and the "already released forever" failure class dies with the reachability requirement. The [release north star](release-north-star.md) governs since its adoption; [`release-vision.md`](release-vision.md) (the unadopted target design) and [`release-migration.md`](release-migration.md) (decisions M1–M6 and the migration record) are historical. The implemented behaviour is summarised under [Release channels](#release-channels) above |
| 25 | OKF ownership — how an operator declares what the server may write into a shared bundle | Independent boolean switches, each default off and none implying another (`OKF_WRITE` stamps own writes; `OKF_MAINTAIN_INDEX` keeps `index.md` listings and `OKF_MAINTAIN_LOG` keeps `log.md`, split in #2380; proposed `OKF_RECONCILE` repairs external notes), not a single ladder | The three writes collide with different things and an operator may want any combination (a git-hook-stamped vault still wants the listing maintained); a ladder forbids valid combinations and forces an enum with aliases; a default that follows another switch is the ladder's mistake in a smaller form. How shipped `OKF_WRITE=true` deployments get there is the epic's plan, not the design (`docs/design/okf.md` §6.0, 2026-09-09) |

Later decisions (2026-09-19, #1535):

| # | Topic | Decision | Rationale |
|-|-|-|-|
| 26 | `notes_fts` delete cost | A small ordinary `notes_fts_rowid_map` bridge table (`document_id`, `fts_rowid`, `WITHOUT ROWID`), populated on insert and consulted by `_delete_document` to delete by `rowid` instead of `WHERE path = ?` | `notes_fts` is content-carrying FTS5 (no index on ordinary columns — every non-`MATCH`, non-`rowid` filter forces a full scan of the shadow content table), so every upsert/delete paid one full scan; O(N × table_size) for a batch of N changed notes. **Rejected:** the reporter's `rowid = documents.id` suggestion — `notes_fts` holds one row per chunk, not one per document, so a document's rows cannot share a single rowid. **Rejected:** converting to an external-content table keyed off `sections.id` — the migration would need to recompute the `summary` column in Python per document rather than a pure-SQL join, and `notes_fts`'s column set (`path`/`title`/`folder`/`summary`) doesn't map onto `sections`'s columns without denormalizing further. **Rejected:** a `fts_rowid` column added directly to `sections` (1:1 with `notes_fts` rows — same loop in `_insert_sections`), which would need no new table — backfilling `sections.fts_rowid` would require a positional correspondence not guaranteed by the schema. The bridge records ownership on new writes; repair of legacy rows also relies on the historical writer inserting sections and FTS rows in chunk order. **Rejected:** a once-only sentinel because older writers can create unbridged rows later, and equal total counts because an orphan and a missing mapping can cancel. The healthy check scans only the compact docsize inventory and bridge. See docs/design/reference/sqlite-fts5.md. |
| 27 | Reindex interruption | Snapshot `state.json` on a wall-clock timer during the upsert loop, from the FTS index's current contents, via a `checkpoint_state` that deliberately does not consume the tracker's skipped carries | A pass interrupted by a short-lived MCP client otherwise restarts from the last *completed* pass and redoes every note it had already committed (#1535). The index is already durable per note for process death — the failure #1535 names — though not for a power loss or kernel crash (the FTS connection runs WAL with `PRAGMA synchronous = NORMAL` and `_save_state` does not fsync before its rename, so the two can disagree about what actually reached disk), so its own `content_hash` column is an accurate record of progress in the covered case — no separate delta tracking is needed, and a checkpoint is just the closing write run early. The 30s interval trades measured cost against restart latency: the first snapshot lands one interval after the upsert loop starts (the parse phase precedes it and is not covered), so the interval also bounds how much committed work an interrupted pass redoes; 30s is ~0.4% overhead at the benchmarked 119 ms/checkpoint on 25k notes, and the cost argument alone does not distinguish 60s from 15–30s, so the latency side decides it. **Rejected:** a `final: bool` flag on `update_state` — the carry consumption is a correctness contract ("consumed by exactly one call"), and a flag invites a caller to get it wrong; a separate method makes the two intents distinct. **Rejected:** in-memory delta tracking of applied hashes — `list_notes()` per checkpoint is tens to hundreds of milliseconds at 25k notes, noise at a 30s interval, and correct by construction rather than by bookkeeping. **Not covered:** the parse phase, which runs to completion before the first upsert; and inline-embedded vectors, which stay in memory until pass end and converge via `build_embeddings` (#665) rather than being re-embedded after a checkpointed restart. |
| 28 | Boot-reindex kill switch | `MARKDOWN_VAULT_MCP_BOOT_REINDEX` (default `true`) gates exactly the `reindex_async()` submission in `Service.start()`, leaving `build_index_async()` and `build_embeddings_async()` unconditional | An operator of a large vault should not have to pay a full filesystem reconciliation on every server start, which for a per-session-spawned MCP server is every session (#1535). Gating only the reindex keeps the two invariants either side of it: the initial build is a correctness requirement (a fresh install must still get an index), and the embeddings submission is what lets the inline-embed windows from decision 27 self-heal at boot. **Rejected:** a defer-by-N-seconds knob, which the issue also proposed — it made sense when an interrupted reindex could restart forever, but decisions 26 and 27 bounded that cost and made a pass resumable, so a delay now only relocates bounded work while adding a numeric knob and its validation rule. **Rejected:** threading the flag through `VaultSettings` — the submission is domain-owned and `Service.start()` already holds the config, so settings plumbing nothing reads would be pure indirection. |

Later decision (2026-09-24, #1581):

| # | Topic | Decision | Rationale |
|-|-|-|-|
| 29 | `SOURCE_DIR` unset or absent | `from_env` resolves an unset or blank variable to the documented default `/data/vault`; `Service.start` builds no vault when the directory does not exist (managed git mode excepted, its bootstrap clones into it), logs `vault_directory_missing`, and every accessor fails with a message naming the variable. A directory whose stat is refused is reported apart, as `vault_directory_unreadable` with a "cannot be accessed" message (`source_dir_problem`, #1625). The CLI and the server share the same resolution. | The invariant belongs to the vault, not to configuration: a vault needs its directory to *operate*, and whether the directory's name comes from the environment or from the default (`/data/vault`, the container mount) is immaterial — the value is real either way, so `Required: No` with that default is the truth and `require_source_dir`'s refusal of an unset variable (#34) was a proxy for the wrong condition. Starting and operating are different: constructing the server and running its lifespan must not depend on the filesystem, because a unit test of the tool surface builds and starts a server with no vault at all; operating the vault does, so the check lives where the vault is used and names the variable. A wrong path used to crash the lifespan with a raw `FileNotFoundError` from the file watcher; the named failure at use is stricter, not laxer. Nothing here concerns the template. |

Later decisions (2026-10-08, #1503):

| # | Topic | Decision | Rationale |
|-|-|-|-|
| 30 | Resource ownership | The vault closes what it opens; the caller closes what it injects (#1765). Applies to every store backend. | A store or strategy shared with another consumer must not be closed under it; one rule for every injected collaborator, stated in `docs/decisions/0001`. |
| 31 | Store open outcomes | Five typed outcomes under `StoreOpenError`; none reads as empty. On a store the vault owns, corrupt or another identity rebuilds into a fresh generation (a model change re-embeds, as documented); a process that does not own the files refuses with the store's own outcome and never creates or replaces them (#1766, #1777, #1778). | An unreachable or unknown store rebuilt as empty is how a server overwrites another process's index; the type says what the operator can do about it. |
| 32 | Numpy store persistence | JSON commit point naming a per-persist matrix; in-memory publish with durability at checkpoint; `publish_generation` durable at once (#1767). | Crash-safe two-file commit without rewriting the whole matrix per document; write amplification is #1497's. |
| 33 | Vector search memory | The SQLite store's search is resident or streamed, chosen by the operator; streamed keeps nothing per chunk resident, scans in bounded batches with an exact running top-*limit*, and pushes the folder scope into SQL (#1377). | Every vault keeps the fast path, a growing one gets a bound. Rejected: streamed only (every vault pays the scan's latency); switching by a memory budget (an estimate silently changes behaviour, and reads as a process limit); light metadata resident (grows with chunks, so the batch no longer bounds memory); memory-mapping the `.npy` (a full scan's hot set is still the whole matrix); float16 or int8 (recall loss; 015 has no recall allowance). |
| 34 | PostgreSQL vector store | One schema per vault is the namespace and the ownership boundary; the vault creates and migrates only its own tables, never extensions; one writer per schema by advisory lease, with every write also row-locked and each per-document write token-conditional; `synchronous_commit` raised to `on` from anything weaker; scored and sorted in PostgreSQL with `<#>` over normalised rows, exact, nothing per chunk in the vault process; connect-time failures tagged only from psycopg's documented attributes, libpq's message kept but redacted; sync psycopg 3 (#1504). | The owner chose schema per vault and "schema is ownership" over a claim id; pgvector is not a trusted extension, so a least-privilege role could never create it, while table rights are needed for upgrades anyway; single writer now, "but be prepared" for strict many-writer (#1812), which the row lock makes a policy change rather than a redesign; `<=>` returns `NaN` for a zero vector, `<#>` returns `-0`; pulling vectors into the vault process would cost the corpus per query; psycopg gives no SQLSTATE for a failed connection and libpq's message is localised, so the owner chose coarse reasons over parsing text; `on` is stronger than `remote_write`, so the owner chose to raise from it too; the library is sync today (#1811). **Rejected:** a vault claim id; shared tables with a namespace column; a resident copy in the vault process; `TRUNCATE` for a generation, or dropping an intact store on a fresh store's first write (both block readers); parsing libpq's message for an authentication reason. |

Later decisions (2026-10-22, #1505):

| # | Topic | Decision | Rationale |
|-|-|-|-|
| 35 | Embedding transitions | A full build may consult a read-only donor store and copy a vector whose rebuilt embedding input matches the chunk's, under an equal and known identity, publishing one generation; the released v5.x sidecar upgrades into the configured built-in store automatically, every other switch goes through an explicit `embeddings import`; the released sidecar is never written again and is reported while unused; a missing identity never matches; permission, disk and availability failures never trigger a rebuild, removal or rename; an owned corrupt built-in store is moved aside before its rebuild, refining decision 31 (#1505). | The owner chose automatic only for the built-in upgrade and explicit otherwise (C), keeping the released sidecar (A), and the donor mechanism, on 2026-10-22. Only vectors matching current text are copied, so no stale or deleted note is imported; one mechanism serves the upgrade, a store switch and a restore; #1795's input rebuild is the matching rule already trusted for a store's own rows; the minor release needs the upgrade automatic. **Rejected:** a bulk copy of every row through the contract; converters per pair of stores; an automatic import on every store switch; deleting the released sidecar after the upgrade. |
| 36 | One owner per keyword index | An owning on-disk open of the keyword index takes `{index}.lock` through the vector stores' writer lock, before any DDL, and holds it until the index closes or is collected (#1890). `index`, `reindex` and `embeddings import` refused by it exit 1 with the "Stop the server first" message and change neither store. A server refused by it logs ERROR `vault_unavailable reason=index_busy`, serves with the vault unavailable (every tool names the other process), retries every `_INDEX_BUSY_RETRY_S` (5 s), and opens the vault once the lock is free, logging `vault_available after=index_busy`. Windows uses the same writer exclusion (#1923). | Two processes owning one index each ran a writer and change detection over the same rows, and before this a CLI run beside a server rewrote the keyword index before the vector lock refused it (#1890). Refusing at the open is the only point before anything is written. A server that crashed instead would crash-loop under a restart policy while a second server ran; one that stayed unavailable for good would leave a deployment without a vault after a `reindex` overlapped a restart, so it waits for the lock instead. |
| 37 | Default embedding store | With no store set the vectors live in the SQLite store; an unset search mode is the store's own, streamed for SQLite and PostgreSQL and resident for numpy, resolved by `VaultSettings.effective_embedding_search` for both the server config and the library; a 5.x install upgrades into it through the released-sidecar donor (#1900) | #1899 measured a one-note edit at about 0.27 MB against numpy's whole-store rewrite (106 MB to 1.06 GB) and 20–25 MB of search memory against numpy's 165 MB to 2.1 GB, at the cost of p95 latency (about 150 ms deployed, 1 s at growth); resident speed stays one setting away. Rejected: SQLite resident as the default (it holds every vector in memory, as numpy does, and #1899 did not measure it); PostgreSQL (it needs a service the built-in default must not) |
| 38 | Outline source | The outline (`get_toc`, `toc://vault/{path}`, folder mode included) reads `note_headings`, filled at index time by `parse_note` with the same heading scan `read(path, section=...)` uses, never the chunk table; `INDEX_SEMANTICS_VERSION` 11 fills it on existing vaults. A read-only open of an index without the table (built by an older version) falls back to chunk headings and logs WARNING `toc_heading_table_missing` once. `schema_version` stays 1: the table is additive and an older version reads an index that has it (#2033). | `get_toc` read `sections` from its start (#97), so every heading the chunker gives no chunk was missing: all of a note of 30 lines or fewer, H3+ inside a section within budget, a heading with no body, and a parent re-split at its sub-headings with no text between. Outline and search chunks answer different questions, and tying one to the other let a chunker change silently change the outline. Storing the headings keeps folder mode one query over up to 200 notes. **Rejected:** parsing headings from disk per call, as `read(section=)` does (#741): no schema change, but folder mode would read up to 200 files per call. **Rejected:** making the chunker keep every heading: chunk boundaries serve search, and a row per heading would change ranking and embeddings. **Rejected:** bumping `schema_version`: an older version would then refuse an index it can read. |
| 39 | Text replacement across notes | One literal or regex replacement covers note bodies only; a preview returns a plan token, per-note counts and bounded diffs and writes nothing; the token seals the arguments and holds a path tag and a path-and-etag tag per changed note; an apply refuses the whole call when the seal does not match its arguments, and otherwise writes each planned note still at its previewed etag through `edit`'s write path and upkeep, reporting it applied, skipped (changed since the preview, or not in it) or refused (#2592); fixed bounds refuse rather than truncate; a regex runs in an isolated process with a 3 s deadline; folder walks skip dot and excluded paths, named paths reach what `edit` reaches; the `replace_text` tool defaults to `dry_run=true` and writes only with a dry run's `plan` (#2031). | The account holder chose body-only matching and per-note outcomes on #2031. The plan digest, the isolated regex process and the refusing bounds come from the contributed #2187. The plan is stateless: the account holder selected "Go, lean rebuild (Recommended)" on [#2031](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2031#issuecomment-7241060214), then "Per-note skip, follow-up PR" on [#2031](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2031#issuecomment-7243916494), which needs the per-note entries the token now carries; 16 bytes a note keeps the echo to 4,292 characters at the 200-note bound. **Rejected:** a cache of previewed plans, which makes an apply depend on server state; an all-or-nothing apply, which #2582 built and #2592 replaced; one `log.md` entry per apply (#2381's editorial event); a token carrying each note's path, which names a deleted note but more than doubles the echo; writing a note that newly matches, whose diff nobody saw; diffing with `difflib`, whose cost grows with how far apart the matches are. |
| 40 | Test shape | Tests are sized by the resources they use, using Google's definitions strictly; each condition is tested once at the lowest level that can observe it; MCP- and CLI-level tests check only that layer; units are tested through their own interface, with the export surface kept strict; I/O is replaced by shared fakes that pass the real implementations' contract suites; each bug fix adds a regression test; coverage is a floor, with the total measured over the whole suite and patch coverage measured from small tests once a subsystem is migrated; the policy follows the OpenSSF Best Practices test criteria (#2778) | Agents turned small tests into integration-scale tests against live data: MCP-client and CLI tests were 9% of tests and half the run time, and repeated conditions already checked lower down |
