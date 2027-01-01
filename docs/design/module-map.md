# Module map

Every Python file of each package this repository publishes, one line each, with
what it owns.
This is the "where does X live" lookup: read it before adding a module, and
before assuming a responsibility has no home yet.

Two neighbours cover different ground. [`design.md`](design.md)'s **Module
Design** section explains a handful of modules in depth — why a package root
loads nothing, why `vault.py` is a thin composition root — and is the authoritative
specification. This file is the complete index, at one line of detail.

`tests/test_module_map.py` asserts the paths below match the source exactly, in
both directions, so a new module cannot land unlisted and a deleted one cannot
linger. The annotations are not machine-checked; they are the point of the
file, and keeping them true is part of the change that moves the code.

```
packages/markdown-vault-core/src/markdown_vault_core/
  __init__.py        -- the library's supported names (`__all__`), each imported from its module on first use (#1436)
  utils/
    __init__.py        -- shared path-traversal guard (resolve_inside + validate_path variants) + attachment/exclusion helpers re-exported for managers and facets (#876)
    text.py            -- text normalization, position mapping, fuzzy matching
    text_edit.py       -- the text rules of an edit: check_edit_target refuses arguments that name no text, edit_text replaces a line range or the one match of old_text (#2865)
    links.py           -- link target computation and replacement; decode_link_target/decode_markdown_destination read a destination, build_plain_destination/encode_uri_path/encode_plain_destination/escape_link_text write one (#1494, #1513, #2417); find_bracket_span/iter_bracket_links/iter_inline_links live here, not in scanner.py, so the index and the rewrite agree on which links exist and where each destination starts (#1521, #1526); iter_bracket_links holds CommonMark's delimiter stack for both link families, each passing only its own test for what must follow a closed span (#1528) — the reference family's is a closure over the definition table, because its ladder resolves against it (#1531); inline_link_follows is that ladder's rung zero, asking whether an inline link *closed* on a span rather than whether it yielded a target, since §6.3 gives the inline form precedence and the shortcut rung resolves on text alone
    content_kind.py    -- is_note/has_md_suffix/artifact_suffix/is_allowed_artifact(_suffix): single owner of the note-vs-artifact boundary + the registry of the three '.md' axes (#1235); names_attachment/canonical_attachment_extensions: whether a link *target* names an attachment, and the allowlist's provenance rendering (#1333)
    fs.py              -- filesystem traversal helpers: symlink-aware iteration, directory pruning (#508, #835)
    fts.py             -- fts_row_to_note_info: FTS row → NoteInfo conversion shared across managers
  managers/
    citations.py       -- reverse citation attribution and scoped diagnostics (#1446)
    _vector_slot.py    -- VectorStoreSlot: the vault's one vector store, opened lazily through a VectorBackend for the readers and the writer, rebuilt when owned and corrupt or of another identity, closed when the vault opened it (#1777, #1778)
    __init__.py        -- package aggregator: re-exports DocumentManager/IndexManager/LinkManager/SearchManager
    link.py            -- LinkManager: backlinks, outlinks, broken, orphans, hubs, paths
    link_report.py     -- UnresolvedLinkReporter: the unresolved links one write/edit/append added, read back from the index rows get_broken_links uses (#1725); internal collaborator, not re-exported
    search.py          -- SearchManager: keyword/semantic/hybrid search, list, context, stats
    index.py           -- IndexManager: build_index, reindex, dirty-path FTS refresh; delegates embeddings to the composed EmbeddingsManager (#1157)
    embeddings.py      -- EmbeddingsManager: vector lifecycle — cold build, convergence, inline embed, deferred flush, status (#1157); internal collaborator, not re-exported
    embedding_import.py -- import_embeddings: `embeddings import` from another store — builds and closes its own vault; source resolution, the refusals in order, the dry-run count, EmbeddingSource/EmbeddingImportReport/EmbeddingImportRefused (#1505, #3200)
    document.py        -- DocumentManager: note CRUD, backlinks, delete/rename/move orchestration; artifact CRUD delegated to ArtifactStore (#1235)
    artifacts.py       -- ArtifactStore: validate/size/read/read_bytes/write/unlink/move for non-.md artifacts over the file layer and the manager's shared lock + notifier (#1235); internal collaborator, not re-exported
    _write_notifier.py -- WriteNotifier: single owner of write-callback dispatch shape incl. the old_path opt-in probe (#894, #1235) and the written-bytes one (#2726)
    _write_kernel.py   -- atomic_write / check_if_match / check_target_free / umask cache: the pure write primitives both the note and artifact paths use (#1235)
    _rewrite_ledger.py -- LinkRewriteLedger: bounded in-memory record of link rewrites (path, hash before/after) that lets a rename accept an etag only those rewrites made stale (#1492)
    git_query.py       -- GitQueryManager: git history/diff/revision reads (#610, #1137); always holds a store, which answers for a vault with no history (#2504)
    summarize.py       -- SummarizeManager: LLM-backed note/subtree summarization, map-reduce batching (#922)
    text_replace.py    -- TextReplacer: one literal or regex replacement across many notes' bodies, previewed as a stateless plan token (a seal over the arguments plus a path and etag tag per note) with counts and span-built diffs, and applied note by note through DocumentManager.rewrite, writing only notes still at their previewed etag, with applied/skipped/refused outcomes; selection and fixed bounds (#2031, #2592)
    _replace_worker.py -- literal_spans in-process, regex_spans in an isolated `python -I` child killed after a deadline; stdlib-only (#2031)
    okf_migrate.py     -- OkfMigrationManager: one-shot OKF transforms — link conversion, index generation (creates missing subfolder indexes, #1647), log seeding (#963)
    _ranking.py        -- pure ranking pipeline: downweight/boost/grouping/snippets (#759)
  stores/
    __init__.py        -- store backends package; exports nothing, import a backend from its module (#1766)
    _resident.py       -- Snapshot and ResidentStore: the resident float32 matrix, rows and tokens the numpy store and a resident-mode SQLite store read from, and the next-snapshot builders (#1497, #1377)
    _postgres_lease.py -- the PostgreSQL writer lease: a session advisory lock keyed by schema OID on its own connection; ensure() takes a lost lease back or refuses, naming the holder (#1504)
    _postgres_rows.py  -- what the PostgreSQL store can store, checked before any write: dimension known, finite vectors, metadata as jsonb would send it (no NaN), no NUL or lone surrogate, paths and folders short enough to index (#1504)
    _postgres_search.py -- searching the PostgreSQL store: <#> computed and sorted in PostgreSQL, folder by starts_with, a server-side cursor for a predicate, the document mean by avg; only metadata crosses the wire (#1504)
    _postgres_tables.py -- the PostgreSQL store's three tables: schema-qualified DDL, the pg_catalog layout check (none = empty, some = corrupt), the meta row (#1504)
    _streamed.py       -- the bounded exact scan: rows per batch, the folder condition's parameters, a running top-limit over a cursor (#1377)
    _identity.py       -- the embedding-identity check shared by the SQLite and PostgreSQL stores: persisted mapping, malformed = corrupt, another space = incompatible, wanted dimension 0 takes the stored one (#1504)
    _postgres.py       -- the PostgreSQL connection layer: conninfo defaults, connect/SQLSTATE failures as unavailable-with-reason (never corrupt), the vector extension and schema checks, the configured pool; never emits the DSN (#1504)
    _legacy.py         -- the sidecar files releases and edge builds left beside a store: legacy_paths, numbered_files, report_unused_sidecar (#1505)
    _writer_lock.py    -- one writer process per built-in store: the platform lock on {base}.lock, shared and counted within a process, a no-op where no lock can be taken; StoreBusyError otherwise (#1505)
    _quarantine.py     -- move_aside: a corrupt built-in store's files renamed to .corrupt-<UTC time> under one suffix, undone on a refused rename (StoreUnavailableError) (#1505)
    numpy_sidecar.py   -- NumpySidecarBackend/NumpySidecarStore: the resident snapshot persisted as `{base}.v2.json` naming a per-persist `{base}.v2.m<N>.npy`; a release's or edge build's `{base}.json` is read only through `legacy_only=True`, read-only, as an upgrade or import source (#1505)
    postgres_vectors.py -- PostgresVectorBackend/PostgresVectorStore: a vault's vectors in a PostgreSQL schema; open sorts every failure into the five outcomes, reads are REPEATABLE READ from the live meta row (#1504)
    registry.py        -- the (family, name) registry of backend factories: register_backend/get_backend/backend_names (#1766)
    sqlite_keyword.py  -- SqliteKeywordBackend: opens FTSIndex, classifies SQLite failures as unavailable or corrupt (#1766)
    sqlite_vectors.py  -- SqliteVectorBackend/SqliteVectorStore: vectors as SQLite rows in their own database, one BEGIN IMMEDIATE + synchronous=FULL commit per write, served from a resident snapshot (#1497)
  indexing/
    __init__.py        -- package aggregator: re-exports IndexWriteCoordinator, IndexWriter + writer job dataclasses, ReadinessState
    index_writer.py    -- IndexWriter: single-owner FIFO writer thread + job dataclasses/runners
    readiness.py       -- ReadinessState: query-readiness projection and compatibility transitions (#576, #1483)
    build_lifecycle.py -- BuildLifecycle: scheduling, per-attempt outcomes, marker writes and readiness publication; shared by sync/async/legacy entry points (#1483)
    offline_changes.py -- OfflineChanges: whether a scan of every file has reconciled offline changes, for get_index_status (#1542)
    coordinator.py     -- IndexWriteCoordinator: owns the writer + build/async orchestration (#576)
    head_reconciler.py -- IndexHeadReconciler: reindexes until the index reflects git HEAD, whatever moved it (#1532)
    _embedding_stage.py -- private temporary staging and repeatable generation replay for full embedding builds
    embedding_reconciler.py -- EmbeddingReconciler: the one writer of embedding rows, built from the keyword index with content_hash tokens; conditional replace, conflicts re-queued (#1768)
    donor.py           -- Donor: a read-only store whose compatible vectors a full build copies by embedding input, refusing an unknown or other identity (#1505)
  facets/
    __init__.py        -- package aggregator: re-exports the five facets (Reader/Writer/Graph/Index/Summarize)
    reader.py          -- ReaderFacet: search/read/list/toc/similar/context/stats/history (#604)
    writer.py          -- WriterFacet: write/edit/delete/rename/attachments (#604); preview_replace/apply_replace over a TextReplacer, with edit's upkeep after each written note (#2031); refuses client changes to a generated index.md after PathPolicy admission (#1419)
    graph.py           -- GraphFacet: backlinks/outlinks/broken/orphans/most-linked/paths (#604); neighborhood/hub graph views (#880)
    index.py           -- IndexFacet: build/reindex/embeddings, readiness, writer + embeddings status (#604)
    summarize.py       -- SummarizeFacet: readiness-gated summarization surface; present only when a backend is configured (#925)
  git/
    __init__.py        -- package facade preserving the historical single-module import surface (incl. test patch targets)
    _run.py            -- the runner the engine is built on: git subprocess + credential plumbing, root discovery (_find_git_root); literal_pathspec (#1303); with _cli_engine.py the only module that runs git (#1310)
    interfaces.py      -- HistorySource/RevisionReader/SyncHealthReporter/SyncTimeReporter/Syncer/Versioner/VersionedStore: the versioning seam; Versioner declares the batch entry point and the five dispatch flags a store answers (#1308); UnrecordedPathAnswers: a store's optional revision-only answers for a path it never recorded (#2686); GitWriteStrategy is the one implementation (#1229)
    strategy.py        -- GitWriteStrategy: auto-commit per write; composes RepoBootstrap + PushScheduler over one shared lock (#893); the recording policy (what forms one revision, its subject and identity) over RecordingPort (#2725); the sync policy (pull classification, merging a divergence that does not conflict, push outcomes) over ExchangePort (#2736, #2741, #2742); runs no git: the working-tree check goes through the ports too (#1310)
    bootstrap.py       -- RepoBootstrap: managed-clone bootstrap, remote-protocol validation, memoised git-root discovery (#893); decides only, the clone, the origin address and the version probe being asked of the engine builder it holds for the vault (#1310, #2749)
    push_scheduler.py  -- PushScheduler: deferred-push timer + pending-flag mechanics and push execution (#893), publishing and probing through ExchangePort (#2736)
    health.py          -- SyncHealthTracker: whether the clone is still reaching its remote; transition-logged, lock-free reads (#1287); dates the last synchronization (#3246)
    conflict.py        -- what a conflicted pull decides (resolve_conflicts: the other copy stands, this copy is kept as a .conflict-mcp sibling); policy only, runs no git command
    submodules.py      -- SubmoduleGuard: which paths lie in or hold a submodule (cached index gitlinks) or nested repository (live structural .git resolution with strict gitfile reads), so write managers refuse them (#1564, #1949); policy and caching over NestingPort, runs no git (#2503)
    query.py           -- read-only git history/diff/revision-read queries; lock-free pure functions; revision reads, a note's names, the history listing and comparisons are policy over ReadingPort, and the module runs no git command (#2513, #2719, #2720, #2714)
    _engine.py         -- ReadingPort, Change, Comparison, EngineError, RevisionChanges, RevisionInfo, StoredEntry, Window, RENAME_SIMILARITY_PERCENT: what the history policy needs from a version-control engine (#2513, #2719, #2720, #2714); RecordingPort, PendingChange, Accepted, Signatory, EngineCommandError, EngineRefusal: what the recording policy needs (#2725, #2727); ExchangePort: what the sync policy needs to receive, compare, advance and publish (#2736), and Integration, Conflict, Stored, Standing: what it needs to integrate two revisions and record the result (#2741); NestingPort: which paths a history records as nested histories and whether a directory is the root of one (#2503); Engine: the four ports together, what an engine builder returns (#2749), with the one question about the engine itself, keeps_history (#2748)
    _engines.py        -- EngineBuilder, GitCommandLine, GIT_COMMAND_LINE, NoVersionControl, NO_VERSION_CONTROL, engine_builder (the registry GitWriteSettings.version_control selects from, #2516): the one place that builds the engine for a vault, and the only module outside _cli_engine.py that names GitCliEngine; strategy, query, push_scheduler, bootstrap and submodules ask it (#2749); a folder found in no history gets NO_HISTORY from it, and every one of those modules asks that engine whether it keeps a history (#2748)
    _no_history.py     -- NoHistory, NO_HISTORY: the engine of a vault with no version control; implements the four ports, records nothing, has no history and says so (keeps_history is False); runs no process and reads no file (#2748)
    _cli_engine.py     -- GitCliEngine: the git command line as an engine; owns argv and output framing for the reading port, including the history listing's walks and the comparisons (#2513, #2719, #2720, #2714), and for the recording port: storing the handed bytes, the exclude probe, the no-change check, the private-index commit, its refusals and the live-index update (#2725, #2727), and for the exchange port: fetch, tracking-ref resolution, ancestry and count, ff-only merge, LFS pull, the unpushed probe and push (#2736), `merge-tree` with its conflict listing and `commit-tree` with two parents (#2741), the working-tree status check (#1310), and for the nesting port: the index gitlinks, the index file and `.git` resolution (#2503); off any port, what startup asks: clone, the origin address, the git version (#1310)
    types.py           -- PullResult/PushResult/RevisionQuery + pull-outcome and push-outcome constants, VersionControl (the values of GitWriteSettings.version_control, #2020)
  scanner.py           -- file discovery, frontmatter parsing, chunking; parse_note reads a file and parse_note_content parses a note's bytes without reading any store (#2861); link extraction, which decides which links the index holds while utils/links.py decides what a link is (#1521, #1526); reference openers still read their brackets through the escape-aware find_bracket_span (#1517, #1519) and wikilinks through the linear _find_wikilink (#1343)
  inventory.py         -- classify_listing / classify_entry: the content store's listing classified by OKF role, bundle membership, frontmatter state and retrieval state (index facts read once, IndexFacts); a pure layer, no surface yet (#1442)
  interfaces.py        -- KeywordIndex/GraphStore/KeywordGraphIndex: the search/index storage seam (#1230); RunsExactQueries: an index's optional exact population queries (#1842); ListsNoteStates: an index's optional frontmatter-free build-state listing (#1938); IteratesChunks: its optional paged chunk traversal; StoreBackend/StoreLifecycle/SourceProbe: the storage contract every store shares (#1766); ContentEnumerator: the content a store serves, as the presenting side asks it (#1442); VectorReader/VectorPublisher/EmbeddingStore: the vector store contract (#1767); ReportsResources: a store's optional cost report (#1377); DescribesStore: a store's optional account of where it lives (#1504); ReadsMetadataInBatches: a store's optional batched metadata read for reconcile passes (#1937); ReadsRowsInBatches: its optional batched row read for whole-store passes (#1970)
  fts_index.py         -- SQLite FTS5 schema, BM25 search; schema_version layout marker and checkpoint() (#1766)
  _fts_queries.py      -- exact distinct-note predicates, scoped FTS, consistent pages/counts/buckets and internal Unicode path lookup
  query_types.py       -- validated note/path requests and typed population/discovery results
  _path_search.py      -- exact/prefix/substring path tiers and bounded ASCII edit matching over indexed metadata
  _path_policy.py      -- PathPolicy: admits every client-supplied vault path at the facets and returns its canonical spelling; refuses `..` segments (#2605); closes the paths the server does not serve (by default every dot path, always `.git`) to clients, by spelling and by real location (#2602)
  _vault_files.py      -- VaultFiles / DiskFiles / DISK_FILES / FileFacts: the file operations vault units make (read, content hash, facts, atomic write, folders, remove, move, list), so a unit can take the in-memory double through a seam; refused is an error, never absent (#2859)
  _required_fields.py  -- RequiredFieldsGuard: names the required frontmatter fields a content write leaves out of a note it creates or removes from one, as advice for the write result; excluded paths and, in an active OKF bundle, reserved files exempt (#1606)
  _clock.py            -- Clock / SystemClock / SYSTEM_CLOCK: the time a unit reads and waits on (monotonic, now, sleep), so a small test passes the fake clock through a seam (#2860)
  _scheduler.py        -- Scheduler / ThreadScheduler / THREAD_SCHEDULER: delayed, cancellable callbacks; a small test passes the fake scheduler (#2890)
  _fts_connection.py   -- per-thread sqlite connection registry + SQLITE_LOCKED retry (#760); the retry waits on a Clock (#2860)
  embed_text.py        -- EmbedTextBuilder: single shared builder for (context-enriched) embedding input text
  providers.py         -- embedding provider ABC + implementations, EmbeddingProviderSettings and the factory that takes it (#3198)
  tracker.py           -- hash-based change detection
  hashing.py           -- compute_etag / compute_file_hash: shared SHA-256 helpers
  types.py             -- shared dataclasses and result types (NoteInfo, SkippedFile, SKIP_CATEGORIES, ...); storage-contract value types StoreFamily/RevisionToken/PublicationOutcome/SourceState (#1766); EmbeddingIdentity/VectorRow/DocumentRows/ANY_TOKEN (#1767)
  exceptions.py        -- exception hierarchy; NoHistoryError, what a head read raises for a vault that keeps no history (#2748); ConfigurationError, the canonical config error (#638, moved from pvl-core in #2283); StoreOpenError and its five outcomes (#1766)
  _templates.py        -- list_templates(): the vault's note templates, read from disk, behind Vault.list_templates (#2608)
  conventions.py       -- ConventionsResolver: per-folder .conventions.md authoring policy (deprecated _conventions.md fallback, #1605), accumulated root-first
  citations.py         -- literal footnote/source joins and indexed citation edges (#1446)
  okf.py               -- OKF detection probe + pure read-side annotations: type/status/staleness/trust (#961)
  okf_bundle.py        -- OKF bundle-zip export of the served content (the inventory, not the index; #1442), served via an okf-bundle download ref (#963)
  okf_navigation.py    -- a folder's navigation listing from the served notes: the rule generated index.md listings share, and the listing okf_navigation synthesizes without writing (#1442)
  _okf_convention.py   -- OKF reserved-file upkeep after writes, each under its own grant: log.md bullet (OKF_MAINTAIN_LOG) + index.md refresh of designated listings (OKF_MAINTAIN_INDEX, OKF_GENERATED_INDEXES) (#964, #2380); index.md refresh after delete/rename/move_folder (#1609), from the nearest indexed ancestor (#1647)
  _frontmatter_splice.py -- rewrite single top-level frontmatter keys in place, verified by re-reading, for the OKF stamp and okf_verify (#2419)
  _trivial_edit.py     -- whether a write is a trivial edit that keeps generated.at: equal frontmatter apart from server keys and an equal CommonMark token stream (#2418)
  _yaml12.py           -- YAML 1.2 core-schema frontmatter loader, 1.1/1.2-safe dumper and the python-frontmatter handler every read and write uses (#2415)
  _okf_write.py        -- OKF enforced-write runtime: `okf_producer`, the supported way to name who wrote a text (#2020), its contextvar carry, and the provenance stamp (#964)
  _okf_capabilities.py -- configured-versus-effective report of each OKF capability of the vault (stamp, index and log upkeep) with its reason (#1432)
  _okf_log_repair.py   -- exact-byte legacy log repair proposals, reviewed-etag binding and exclusive original retention, public as OkfLogRepairPreview/OkfLogRepairResult/OkfLogRepairInterruptedError (#1403, #3200); DocumentManager owns gated application, `admin repair-log` the operator entry
  _identity.py         -- `change_author`, the supported way to name who makes a change (#3200), over the Principal (a name and an email) and its contextvar carry (#1160); library code, reads no request or token (#2018)
  summarizer.py        -- Summarizer ABC + OpenAI-compatible chat-completions backend (#915), SummarizerSettings and the factory that takes it (#3198)
  source_probe.py      -- FileSourceProbe: the file-backed SourceProbe, a stat classified by errno; present carries the content hash (#1785); FileContentEnumerator: the served notes and attachments, without vault metadata, and whether the walk was complete (#1442)
  vault.py             -- thin composition root: settings-only construction (#1225), lifecycle, wiring, facet accessors (index-write → indexing/coordinator.py); builds, owns and closes the no-history store of a vault given none (#2504)
  vault_settings.py    -- VaultSettings: frozen Vault construction settings + pure effective_* derivations (#1158); the conventions filenames; knows nothing of the server's configuration (#3198)
  _commit_scope.py     -- CommitScope and context helpers behind Vault.group_writes: which open group a write belongs to (#1264, #3200)
  write_callback.py    -- WriteCallbackDispatcher: deferred git-commit callback worker (#599), scope-buffering (#1264), written bytes held for a callback that opted in (#2726)
src/markdown_vault_mcp/
  __init__.py        -- minimal template-skeleton root (docstring + __version__); import from submodules, not the root (#665, #903)
  utils/
    __init__.py        -- package marker
    serialization.py   -- toc_payload: TocEntry/SubtreeToc → JSON-able dicts
  _server_commit_scope.py -- CommitScopeMiddleware: runs each tool call inside Vault.group_writes (#1264)
  _write_tools.py      -- WRITE_TOOL_NAMES + write_tools_phrase: single source for the user-facing write-tool enumeration (#1009)
  config.py            -- template-owned skeleton: flat metadata-carrying ProjectConfig fields + section-view properties + from_env, all inside CONFIG-* sentinels (#900, #952)
  config_sections/
    __init__.py          -- package aggregator: re-exports the seven section configs (Content/Embeddings/Git/Indexing/Search/Summarize/Sync)
    _assembly.py         -- domain config-assembly kept out of template-owned config.py: to_vault_settings/to_vault_instances (#1225), settings_from_config (the map from ProjectConfig onto the library's VaultSettings, #3198), the same maps for the embedding and summarizer settings, derive_max_chunk_chars, git-strategy builder, from_env value resolvers (#900, #952); VaultInstances.close() closes the collaborators it built, after the vault (#1765)
    _helpers.py          -- shared env-reading helpers for the sections' from_env classmethods (no config.py import)
    content.py           -- ContentConfig: attachment/read limits, template/prompt folders, conventions file
    embeddings.py        -- EmbeddingsConfig: provider selection + per-provider and shared embedding knobs
    git.py               -- GitConfig: version control (VERSION_CONTROL_VALUES), git auth, identity, sync cadence; synchronises, the one mode rule
    indexing.py          -- IndexingConfig: paths, frontmatter, exclusions
    jobs.py              -- JobsConfig: JOBS_* soft deadline, job-record TTL and per-subject cap (#2308)
    search.py            -- SearchConfig: ranking weights + snippet-truncation knobs
    summarize.py         -- SummarizeConfig: OpenAI-compatible summarization backend settings
    server.py            -- ServerConfig: transport, host, port, auth (OIDC, bearer), stores, tool visibility, apps domain; from_env and server_config_env_suffixes (#2288)
    sync.py              -- SyncConfig: file-watcher + GitHub-webhook settings
    transfer.py          -- TransferConfig: TRANSFER_* link TTL default/max, grace window, lease and upload cap (#2321)
  domain.py            -- Service: owns the Vault lifecycle (build, boot index/reindex/embeddings jobs, file watcher); get_vault/get_config DI + vault singleton (#902)
  _auth.py             -- build_auth / build_bearer_auth / OIDC remote and proxy builders / resolve_auth_mode: the six auth modes and their provider dispatch (#2277)
  _config_surface.py   -- server_config_surface / domain_env_surface / domain_env_suffixes: AST introspection of from_env reads for scripts/gen_config_surface.py (#2289)
  _connection.py       -- connection_identity: protocol revision and client name/version of the current request (#2333)
  _debug.py            -- maybe_start_debugpy: DEBUG_PORT / DEBUG_WAIT remote-debugger listener (#2335)
  _env.py              -- env/env_int/env_float/parse_bool/parse_list: every {PREFIX}_{NAME} read; imports no server stack (#2275, #2016)
  _files.py            -- is_regular_file / is_directory / path_exists by stat, read_text_utf8, decode_utf8: for the files the server reads itself, never the vault's (#2020)
  _kv_store.py         -- build_kv_store (KV_STORE_URL backend dispatch, /data/state default) and build_event_store over it (#2279)
  _tool_visibility.py  -- apply_tool_visibility / effective_tool_names / registered_tool_names: TOOLS_ALLOW / TOOLS_DENY filtering, the startup warning for an entry that names no tool with its RENAMED_TOOLS table (#2801), and the tool-name enumerations the instructions builder prunes against (#2278)
  _tool_boundary.py    -- tool_boundary / is_tool_boundary: every tool's unexpected exception becomes one logged fault ToolError (#2280)
  _fetch.py            -- fetch_url / FetchResult: SSRF-hardened URL fetch (non-public-address rejection, DNS-rebind pin, per-hop revalidation, size cap, redaction) (#2282)
  _log_render.py       -- bind_record / render_rich / JsonFormatter / _NeverRaiseFilter: Rich and JSON rendering of conforming and non-conforming records (#2342)
  _logging_setup.py    -- configure_logging_from_env: the root handler chain (Rich or JSON), FastMCP neutralised, level resolution, noisy-logger and access-log policy (#2276)
  _log_grammar.py      -- parse_log_template: the event_name key=%s log-call grammar (#2340)
  _log_conformance.py  -- find_nonconforming_log_calls: AST check behind tests/test_logging_standard.py (#2340)
  _request_logging.py  -- RequestLoggingMiddleware / wire_middleware_stack: request_* / tool_call_* lines with timing, connection and trace fields (#2341)
  _jobs.py             -- Jobs / build_jobs: soft-deadline promotion of long-running calls to pollable jobs, yielding to native tasks (#2307)
  _job_store.py        -- JobStore and the job records: subject-scoped, TTL-pinned job records over the jobs KV namespace, with the per-subject cap (#2307)
  _job_tools.py        -- register_long_running_tool / register_job_tools: dual-mode long-running tools and the get_job_result poller (#2281)
  _subject.py          -- get_subject / get_claims / resolve_mcp_principal / get/set_current_auth_mode: the request subject across auth modes, the Principal made from it and the auth-mode context variable build_auth sets (#2350)
  _token_identity.py   -- Principal and principal_from_claims: who the caller is, classified from its token, with the claim keys and service subjects registered at assembly; sole owner of the subject rules (#1231, #3200)
  _tasks.py            -- configure_task_backend: resolves TASKS_URL / a redis KV_STORE_URL / FASTMCP_DOCKET_* and registers the SEP-2663 TasksExtension (#2292)
  _url.py              -- parse_operator_url / try_parse_url: parse an operator URL without echoing it into a message or log (#2279); redact_urls_in_text: redact URLs in free text for get_server_info and the health routes (#2333)
  _instructions.py     -- contribute_instructions: domain snippets added to the instructions builder from server.py's DOMAIN-WIRING (#901)
  _instructions_builder.py -- instructions_for / finalize_instructions / InstructionRole: per-server snippet builder, tool-aware pruning, role ordering, INSTANCE_DESCRIPTION / INSTRUCTIONS_EXTRA / INSTRUCTIONS env contract, UTF-16 budget warnings (#2305)
  _serve.py            -- run_http: uvicorn with log_config=None, lifespan on and the startup-failure exit (#2335)
  _server_info.py      -- register_server_info_tool: the get_server_info tool (versions, protocol revision, client identity, redacted upstream errors) (#2333)
  _server_apps.py      -- template-owned MCP Apps scaffold; its sentinels keep the template's text and call into _vault_apps / _vault_app_tools (#905)
  _vault_apps.py       -- domain helpers backing _server_apps sentinels: the app-shell AppConfig (Claude sandbox domain + CDN CSP) + GraphView→SPA wire serializer (#905)
  _vault_app_tools.py  -- the vault's MCP Apps tools (browse_vault, show_context, the SPA's app-only tools), registered from DOMAIN-APP-TOOLS
  _server_wiring.py    -- wire_domain(): the vault's make_server wiring (middleware, prompts, transfer, jobs, visibility), called from server.py's DOMAIN-WIRING
  _server_deps.py      -- server_lifespan + LifespanState: Service lifecycle and vault DI for request handlers
  tools.py             -- register_tools: the template's seeded registrar, delegating to the per-facet groups (#578)
  _tools/
    __init__.py        -- package marker; the groups below are registered by tools.py
    _common.py         -- shared tool plumbing: staleness-annotated results, drain waits
    _outcomes.py       -- library_outcomes: the library's deliberate outcomes raised as INFO/WARNING ToolError under tool_boundary (#1608)
    reader.py          -- read-side tool registrations (search/read/list/toc/context/...)
    query.py           -- exact page/count/aggregate MCP tools and typed wire projections
    writer.py          -- write-side tool registrations (write/edit/delete/rename/attachments; replace_text, #2031)
    graph.py           -- link-graph tool registrations
    index.py           -- index/reindex/embeddings-status tool registrations
    git.py             -- git sync/history/diff tool registrations
    summarize.py       -- dual-mode summarize job tool; registered from make_server's DOMAIN-WIRING (#1033)
  resources.py         -- register_resources: MCP resource registrations
  _skills.py           -- register_skills: serves skills/<name>/SKILL.md over MCP (SEP-2640) via SkillsDirectoryProvider (#1552); disable_skills hides a feature's skills with its tools (#2090)
  skills/              -- agent skills the server ships, one folder per skill (vault-workflow; okf-spec, the vendored OKF 0.3 SPEC.md with its Apache-2.0 LICENSE.md and PROVENANCE.md)
  prompts.py           -- register_prompts: MCP prompt registrations from static/prompts templates (#609)
  _server_queryable.py -- needs_queryable decorator: MCP-layer wait/block on index readiness (#513)
  _transfer_contract.py -- TransferSink / TransferValidator / TransferKind / TransferReadResult and the TransferSinkError family the sink raises (#2319)
  _transfer_routes.py  -- make_transfer_handler: the /transfer/{token} GET/POST/PUT handler (claim, size cap, sink status mapping, release on failure, grace-settle) (#2319)
  _transfer_store.py   -- TransferStore: single-use capability tokens in the transfer KV namespace (claim lease, release-on-failure, grace-settle, fencing) (#2320)
  _transfer_links.py   -- register_transfer_routes / build_transfer_links / TransferLinks / add_transfer_workflow: the /transfer route mount, the create_*_link tools and the transfer workflow snippet (#2318)
  _transfer_sink.py    -- VaultTransferSink: domain sink + validator hooks for the transfer routes in _transfer_routes / _transfer_links (#979)
  _debounce.py         -- Debouncer: one action for a burst of events, once it has been quiet for a while; the file watcher owns one (#2890)
  _file_watcher.py     -- watchdog external-change watcher, debounced through a Debouncer (#2890); used when git pull is off and no webhook can deliver on this transport (#558, #1263)
  _webhooks.py         -- GitHub + GitLab push-webhook routes and their mounting: per-host verify → answer, then force_pull + reindex + retry of a pending push (#530, #1178, #2506, #3238)
  _health.py           -- register_health_routes / HealthCheck: unauthenticated /health liveness and /health/ready readiness (KV write probe + domain checks, HEALTH_DETAIL) (#2334)
  _http_path.py        -- normalise_http_path: HTTP mount-path normalisation for serve and the health prefix (#2334)
  _http_logging.py     -- quiet_http_loggers: pin httpx/httpcore to WARNING unless root level is DEBUG (#792)
  _icons.py            -- Lucide SVG tool icons from static/icons/ as data URIs
  server.py            -- generic FastMCP server factory (make_server); template-owned, domain customization confined to DOMAIN-UPSTREAM/DOMAIN-WIRING (#901)
  _okf_report.py       -- the vault's OKF capability report completed with the server's okf_verify entry, for config://vault and stats (#1432, #3198)
  _cli_client.py       -- nonsecret client TOML/environment selection and credential/URL/timeout validation
  _cli_remote.py       -- lazy native MCP HTTP read transport, capability checks and read dispatch
  _cli_read.py         -- shared read runner seam, lazy local adapters and native read boundary policies
  _cli_discovery.py    -- note, attachment, metadata and context CLI commands
  _cli_graph.py        -- backlinks/outlinks/broken-links/orphans/hubs/connection CLI registration; native graph payloads through the shared read runner
  _cli_query.py        -- exact-population query, count and aggregate CLI commands
  _cli_paths.py        -- bounded native path-discovery CLI registration and common controls
  _cli_output.py       -- human/JSON/agent read rendering, freshness and terminal-safe records
  _cli_options.py      -- shared Typer option aliases (connection, folder, agent, drain) for the read commands
  _cli_reader.py       -- register_read_commands: search plus every read-only command, one unit a CLI mounts whole (#2005)
  _cli_admin.py        -- the admin group (index, reindex, embeddings import, repair-log #1403) and the hidden aliases for the first three's old names (#2005)
  _read_payloads.py    -- SDK-independent search controls, payload validation and injected OKF annotations
  cli.py               -- CLI entry point
```
