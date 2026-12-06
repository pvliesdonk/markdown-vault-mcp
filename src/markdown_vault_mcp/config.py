"""Configuration for Markdown Vault MCP.

Composes :class:`~markdown_vault_mcp.config_sections.ServerConfig` via the domain
:class:`ProjectConfig` dataclass — never inherits.

Add domain-specific fields between the CONFIG-FIELDS sentinels, populate
them in ``from_env`` between the CONFIG-FROM-ENV sentinels, and enforce
their invariants in ``__post_init__`` between the CONFIG-VALIDATE
sentinels; copier update preserves all three blocks across template
updates.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from markdown_vault_mcp.exceptions import (
    # For CONFIG-VALIDATE, which raises it.  The redundant alias marks an
    # explicit re-export, so ruff accepts the import whether or not a check
    # uses it; a `noqa: F401` would become an unused directive (RUF100) the
    # moment one does, and fixing that means editing outside the sentinels.
    ConfigurationError as ConfigurationError,
)

# isort: split
# (keeps the import above in its own statement, so adding a name to the one
#  below never makes ruff re-sort the two — that fix would be outside the
#  sentinels.)
# Used by `_default_server_name` below, and re-exported so CONFIG-FROM-ENV
# additions don't need a new import.  No `noqa: F401` — that factory makes
# the import genuinely used, and a redundant directive fails RUF100.
from markdown_vault_mcp._env import env
from markdown_vault_mcp._write_tools import write_tools_phrase
from markdown_vault_mcp.config_sections import (
    ContentConfig,
    EmbeddingsConfig,
    GitConfig,
    IndexingConfig,
    JobsConfig,
    SearchConfig,
    SummarizeConfig,
    SyncConfig,
    TransferConfig,
)
from markdown_vault_mcp.config_sections._assembly import (
    DEFAULT_SOURCE_DIR,
    normalize_templates_folder,
    resolve_attachment_extensions,
    resolve_conventions_file,
    resolve_git_repo_url,
    resolve_prompts_folder,
    resolve_searchable_fields,
    resolve_source_dir,
    resolve_summarize_api_key,
    resolve_summarize_base_url,
    to_bool,
)
from markdown_vault_mcp.config_sections._assembly import (
    derive_max_chunk_chars as derive_max_chunk_chars,  # re-export: tests / scanner xref
)
from markdown_vault_mcp.config_sections._helpers import (
    WeightMap,
    env_float,
    env_int,
    opt_list,
    opt_path,
    parse_opt_int,
    parse_weight_map,
)
from markdown_vault_mcp.config_sections.embeddings import read_embed_context
from markdown_vault_mcp.config_sections.indexing import (
    read_exclude,
    store_default_search,
)
from markdown_vault_mcp.config_sections.server import ServerConfig
from markdown_vault_mcp.okf_capabilities import DEFAULT_VERIFY

_ENV_PREFIX = "MARKDOWN_VAULT_MCP"


def _default_server_name() -> str:
    """``MARKDOWN_VAULT_MCP_SERVER_NAME``, falling back to the project name.

    A module-level factory rather than a read inside `from_env`, for two
    reasons that both bite if it moves:

    - The generator AST-scans `ProjectConfig.from_env` for literal
      ``env(prefix, "SUFFIX")`` calls and turns each into a *domain* var.
      ``MARKDOWN_VAULT_MCP_SERVER_NAME`` is already declared with template
      provenance in the template's `config-presentation.yml`, so a read in
      `from_env` would be discovered twice and fail generation with the
      duplicate-name error. `docs/design/config-migration.md` documents this
      case and prescribes exactly this workaround; the scan only walks
      `from_env`, so a module-level helper stays invisible to it.
    - As a ``default_factory`` the env read happens per construction, so
      ``ProjectConfig()`` still honours the environment while
      ``ProjectConfig(server_name=...)`` wins outright — which is the whole
      point of the field.
    """
    return env(_ENV_PREFIX, "SERVER_NAME", "markdown-vault-mcp")


@dataclass(frozen=True)
class ProjectConfig:
    """Domain config for Markdown Vault MCP.  Compose — don't inherit."""

    server: ServerConfig = field(default_factory=ServerConfig)

    # Template-owned, deliberately OUTSIDE the CONFIG-FIELDS sentinels: the
    # server's own name is part of the scaffold's contract with
    # `server.py`, which uses it for both `FastMCP(name=...)` and the shaped
    # instruction identity so the two cannot disagree.  Do not redeclare it
    # inside the block below.
    server_name: str = field(default_factory=_default_server_name)

    # CONFIG-FIELDS-START — domain fields; kept across copier update
    #
    # One flat field per env var, named exactly after the var's suffix, so
    # the config-surface generator pairs each field's metadata with the
    # matching literal env read in from_env. The section views the codebase
    # consumes (config.git, config.search, ...) are properties below.
    source_dir: Path = field(
        default=DEFAULT_SOURCE_DIR,
        metadata={
            "help": (
                "Path to the markdown vault directory. When it does not exist, "
                "or the server cannot access it, the server starts but every "
                "tool fails with a message saying which until it is fixed "
                "(managed git mode clones into it). Symbolic links inside the "
                "vault are followed on Python 3.13+."
            ),
            "tags": ("vault", "readme"),
        },
    )
    read_only: bool = field(
        default=False,
        metadata={
            "help": (
                "Set to true to hide the write tools "
                f"({write_tools_phrase()}) and serve a search-only vault."
            ),
            "tags": ("vault", "readme"),
        },
    )
    write_protect_existing: bool = field(
        default=True,
        metadata={
            "help": (
                "Refuse a write that would overwrite an "
                "existing file when no if_match etag is supplied. "
                "Deliberate replacement still works: read the file first, "
                "then pass if_match. Unaffected: edit, append, delete, "
                "rename. Set to false to allow blind overwrites."
            ),
            "tags": ("vault", "readme"),
        },
    )
    no_access: Sequence[str] | None = field(
        default=None,
        metadata={
            "help": (
                "Comma-separated glob patterns, matched like INDEX_EXCLUDE, of "
                "paths the server does not serve to clients, the index or the "
                "watcher. Unset closes every dot path. Setting it replaces that "
                "list, e.g. .obsidian/**,.trash/**,private/** serves .claude/. "
                "Patterns match in any letter case. .git is always closed."
            ),
            "tags": ("vault",),
        },
    )
    report_unresolved_links: bool = field(
        default=False,
        metadata={
            "help": (
                "Set to true to have write, edit and append list, under "
                "unresolved_links, the target of each link the call added "
                "that get_broken_links reports. Links the note already held "
                "are left out. Off by default, leaving those responses "
                "unchanged."
            ),
            "tags": ("vault", "readme"),
        },
    )
    disable_apps_ui: bool = field(
        default=False,
        metadata={
            "help": (
                "Hide the MCP Apps UI tools (browse_vault, show_context) from "
                "the tool listing for clients that do not render MCP Apps "
                "panels."
            ),
            "tags": ("apps",),
            "wizard": {"group": "MCP Apps"},
        },
    )
    index_path: Path | None = field(
        default=None,
        metadata={
            "help": (
                "Path to the SQLite FTS5 index file; unset keeps the index "
                "in memory. Set it for persistence across restarts."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    state_path: Path | None = field(
        default=None,
        metadata={
            "help": (
                "Path to the change-tracking state file. Defaults to "
                "INDEX_PATH plus .state.json (index.db.state.json beside "
                "index.db); without INDEX_PATH the state is kept in memory. "
                "Never written into the vault by default."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    embeddings_path: Path | None = field(
        default=None,
        metadata={
            "help": (
                "Base path for the embeddings files. Defaults beside "
                "INDEX_PATH (index-db-embeddings.sqlite3 beside index.db, or "
                "index-db-embeddings.v2.json and the matrix it names with "
                "EMBEDDING_STORE=numpy; the first build copies in the vectors a "
                "release's sidecar there holds, then leaves it alone); without INDEX_PATH the "
                "vectors are kept in "
                "memory and rebuilt at each start. "
                "Setting it also lets the provider be auto-detected."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    embedding_store: str = field(
        default="sqlite",
        metadata={
            "help": (
                "Where embeddings are stored. 'sqlite' (the default) keeps "
                "them in one SQLite database beside the index "
                "(index-db-embeddings.sqlite3), each change written durably "
                "on its own; 'numpy' keeps them in files there and rewrites "
                "them all on each save. Without INDEX_PATH or "
                "EMBEDDINGS_PATH both keep them in memory. 'postgres' keeps "
                "them in a PostgreSQL schema with pgvector "
                "(EMBEDDING_POSTGRES_DSN and EMBEDDING_POSTGRES_SCHEMA; the "
                "postgres extra)."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    embedding_search: str = field(
        default="",
        metadata={
            "help": (
                "How semantic search reads the embeddings. 'resident' "
                "holds them all in memory, the fastest; 'streamed' "
                "keeps none in memory and reads them from the store in "
                "batches for each search, slower as the vault grows. "
                "'streamed' needs EMBEDDING_STORE=sqlite or postgres, and "
                "postgres is always streamed; vectors kept in memory (no "
                "INDEX_PATH or EMBEDDINGS_PATH) are always resident. Unset, it "
                "is the store's default: 'streamed' with sqlite and postgres, "
                "'resident' with numpy."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    embedding_search_workspace_mb: int = field(
        default=1,
        metadata={
            "help": (
                "With EMBEDDING_STORE=sqlite and EMBEDDING_SEARCH=streamed, the "
                "embeddings one batch of a search may hold, in MiB (at least "
                "1). It bounds the search's working memory, not the process's; "
                "postgres scores in the database and does not use it."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    embedding_postgres_dsn: str | None = field(
        default=None,
        repr=False,
        metadata={
            "help": (
                "With EMBEDDING_STORE=postgres, the libpq connection string or "
                "URI of the database holding the embeddings. A secret: never "
                "logged or shown. The password may instead come from "
                "PGPASSWORD or a .pgpass file."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing", "secret": True},
        },
    )
    embedding_postgres_schema: str | None = field(
        default=None,
        metadata={
            "help": (
                "With EMBEDDING_STORE=postgres, the schema this vault's "
                "embeddings live in: one schema per vault, created by the "
                "operator. The vault creates only its own tables there."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    embedding_postgres_pool_size: int = field(
        default=4,
        metadata={
            "help": (
                "With EMBEDDING_STORE=postgres, the most connections the store "
                "opens (at least 1)."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    embedding_postgres_statement_timeout_s: float = field(
        default=30.0,
        metadata={
            "help": (
                "With EMBEDDING_STORE=postgres, the longest one query may run, "
                "in seconds (0 sets none; at most 2147483.647). The bulk write "
                "of a full rebuild is never limited."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    indexed_fields: Sequence[str] | None = field(
        default=None,
        metadata={
            "help": (
                "Comma-separated frontmatter fields promoted to the tag index "
                "for structured filtering. Changing it cold-rebuilds the index "
                "once on next startup; SEARCHABLE_FIELDS inherits this value "
                "when unset."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    required_fields: Sequence[str] | None = field(
        default=None,
        metadata={
            "help": (
                "Comma-separated frontmatter fields required on every "
                "document; documents missing any are excluded from the index. "
                "A write that creates a document without them, or drops one, "
                "still lands and names the missing fields in its result."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    index_exclude: Sequence[str] | None = field(
        default=None,
        metadata={
            "help": (
                "Comma-separated glob patterns for files the index leaves "
                "out, e.g. .obsidian/**,.trash/**. Search, listings, "
                "embeddings and the link graph skip a matched file; tools "
                "given its exact path still read and write it, and OKF bundle "
                "membership never depends on it. Replaces EXCLUDE."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    exclude: Sequence[str] | None = field(
        default=None,
        metadata={
            "help": (
                "Deprecated name of INDEX_EXCLUDE, still read. Setting it logs "
                "a deprecation warning; setting both to different patterns "
                "fails at startup."
            ),
            "tags": ("indexing",),
            "wizard": {"control": "none", "group": "Indexing"},
        },
    )
    title_field: str = field(
        default="title",
        metadata={
            "help": (
                "Frontmatter field used as the document title (falls back to "
                "title, the first H1, then the filename). Changing it "
                "cold-rebuilds the index once on next startup."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    searchable_fields: Sequence[str] | None = field(
        default=None,
        metadata={
            "help": (
                "Comma-separated frontmatter fields whose text values become "
                "keyword-searchable; under EMBED_INPUT=context+fields they "
                "also enrich first-chunk embeddings. Inherits INDEXED_FIELDS "
                "when unset; the sentinel none means filterable but not "
                "searchable. Changing it cold-rebuilds the index once on next "
                "startup, and re-embeds once when the values reach the "
                "embedding provider."
            ),
            "tags": ("indexing",),
            "wizard": {"group": "Indexing"},
        },
    )
    templates_folder: str = field(
        default="_templates",
        metadata={
            "help": (
                "Relative folder where note templates live (used by the "
                "create_from_template prompt)."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    prompts_folder: str | None = field(
        default=None,
        metadata={
            "help": (
                "Directory of .md prompt files that extend or override "
                "built-in prompts; a relative path is resolved against "
                "SOURCE_DIR."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    conventions_file: str | None = field(
        default=".conventions.md",
        metadata={
            "help": (
                "Filename of the per-folder conventions files surfaced to "
                "clients at write time (bare .md filename without glob "
                "characters). A folder without the default .conventions.md "
                "falls back to the deprecated _conventions.md and logs a "
                "warning. Set to none to disable folder conventions."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    okf_mode: str = field(
        default="auto",
        metadata={
            "help": (
                "OKF (Open Knowledge Format) read semantics. With auto "
                "(the default), read annotations switch on when the vault "
                "declares an OKF version in its root index.md and stay on "
                "until the server restarts. Use off to "
                "disable OKF semantics entirely, or on to force them for an "
                "undeclared vault. OKF maintenance and independent review require "
                "active semantics; the OKF_WRITE alias also permits review of an "
                "undeclared vault in auto mode."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    okf_write: bool = field(
        default=False,
        metadata={
            "help": (
                "OKF (Open Knowledge Format) provenance stamping. When true, "
                "the server stamps generated provenance, whatever the root "
                "index.md declares, on each write of a concept (a .md file "
                "other than index.md and log.md with a non-empty type) and "
                "keeps any recorded verified events as history. It stamps "
                "only: index.md and log.md upkeep are OKF_MAINTAIN_INDEX and "
                "OKF_MAINTAIN_LOG. Requires OKF_MODE to be auto or on (a true "
                "value with OKF_MODE=off is a config error). Off by default."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    okf_maintain_index: bool = field(
        default=False,
        metadata={
            "help": (
                "OKF (Open Knowledge Format) index upkeep. When true, the "
                "server keeps the folder index.md listings that "
                "OKF_GENERATED_INDEXES designates current after the writes, "
                "deletes, renames and folder moves made through it, whatever "
                "the root index.md declares; it leaves every other index.md "
                "as it is. Regenerating the root index.md keeps its "
                "frontmatter, the OKF version declaration included. "
                "Requires OKF_MODE to be auto or on (a true value with "
                "OKF_MODE=off is a config error). Off by default."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    okf_maintain_log: bool = field(
        default=False,
        metadata={
            "help": (
                "OKF (Open Knowledge Format) log upkeep. When true, the server "
                "appends a dated entry to a folder's log.md after each write "
                "or edit made through it to a note in that folder, whatever "
                "the root index.md declares, in every folder: "
                "OKF_GENERATED_INDEXES does not limit it. Requires OKF_MODE "
                "to be auto or on (a true value with OKF_MODE=off is a "
                "config error). Off by default."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    okf_generated_indexes: Sequence[str] | None = field(
        default=None,
        metadata={
            "help": (
                "Comma-separated vault-relative folders whose index.md "
                "OKF_MAINTAIN_INDEX may regenerate as generated output; "
                "every other index.md is left as it is. Use . for the vault "
                "root; * matches one folder name and ** any depth, so "
                ".,* designates the root and its top-level folders, and "
                ".,** every folder. A pattern matches whole folder names, so "
                "docs designates docs but not docs/a. Without a value nothing "
                "is designated, and OKF_MAINTAIN_INDEX alone regenerates no "
                "listing. It does not limit an explicit call to the OKF index "
                "generation tool. Under OKF_MAINTAIN_INDEX the server refuses "
                "a client's write, edit, delete, rename, upload or text "
                "replacement of a designated index.md."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    okf_verify: str = field(
        default=DEFAULT_VERIFY,
        metadata={
            "help": (
                "How the okf_verify tool attributes a human review. The tool "
                "is listed on a writable vault whenever OKF_MODE is not off. "
                "With elicit (the default), okf_verify asks the human to confirm "
                "the review through an MCP elicitation, then records the "
                "attestation only on an affirmative reply. It fails closed "
                "when the client cannot elicit or the human declines, so a "
                "model holding the human's token cannot self-attest. Set "
                "trust-auth instead to attribute to a token's sub claim with no "
                "confirmation; it rejects static bearer credentials, other "
                "client-ID-only identities, and OAuth tokens the issuer marks "
                "as an application's. This is safe only when the sole "
                "caller is a human-driven UI. Set off to hide the tool, "
                "leaving attestation to external tooling. With OKF_MODE=off "
                "the tool is hidden and this setting is ignored."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    service_subjects: Sequence[str] | None = field(
        default=None,
        metadata={
            "help": (
                "Comma-separated token sub values that belong to applications, "
                "not people. A caller whose sub is listed is a service: its OKF "
                "writes stamp the tool actor instead of human:<sub>, and "
                "okf_verify records its review as local (elicit) or refuses it "
                "(trust-auth). Entries match the token's sub exactly. Use it "
                "for issuers whose "
                "client-credentials tokens carry nothing that marks them as an "
                "application's, such as a Keycloak, authentik or Zitadel "
                "service account; list that account's sub (for Keycloak, the "
                "service-account user's ID, not its name)."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    attachment_extensions: Sequence[str] | None = field(
        default=None,
        metadata={
            "help": (
                "Comma-separated allowed attachment extensions (e.g. "
                "pdf,png,jpg); case and a leading dot are ignored, so PDF "
                "and .pdf name the same type. Use * to allow every "
                "non-markdown file. Unset selects the built-in allowlist. "
                "A link whose target has a listed extension is not part of "
                "the link graph; changing the list rebuilds the index once."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    max_attachment_size_mb: float = field(
        default=1.0,
        metadata={
            "help": (
                "Maximum attachment size in MB returned by read / accepted "
                "by write; 0 disables the limit."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    max_note_read_bytes: int = field(
        default=262144,
        metadata={
            "help": (
                "Maximum bytes returned by a full-document read of a note; "
                "use `read(path, section=…)` for partial reads. 0 disables "
                "the limit."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    default_search_mode: str = field(
        default="auto",
        metadata={
            "help": (
                "Mode used when a search call omits 'mode': auto, keyword, "
                "semantic, or hybrid. The default 'auto' picks hybrid when "
                "embeddings are configured and keyword when they are not. "
                "Pin 'keyword' to keep unqualified searches off the "
                "embedding provider (each hybrid or semantic search embeds "
                "the query, which costs an API call on a metered provider). "
                "A configured semantic/hybrid default also degrades to "
                "keyword without embeddings, so no setting can make a vault "
                "unsearchable; an explicit mode= argument is never "
                "downgraded."
            ),
            "tags": ("search", "readme"),
            "wizard": {"group": "Search tuning"},
        },
    )
    chunks_per_file: int = field(
        default=2,
        metadata={
            "help": "Maximum chunks returned per document in search results.",
            "tags": ("search",),
            "wizard": {"group": "Search tuning"},
        },
    )
    snippet_words: int = field(
        default=200,
        metadata={
            "help": (
                "Width of the snippet window (words) in search results; 0 "
                "returns full chunk content."
            ),
            "tags": ("search",),
            "wizard": {"group": "Search tuning"},
        },
    )
    length_downweight_alpha: float = field(
        default=0.25,
        metadata={
            "help": (
                "Down-weights longer chunks in ranking: "
                "score / (1 + alpha * log(chunk_count))."
            ),
            "tags": ("search",),
            "wizard": {"group": "Search tuning"},
        },
    )
    max_chunk_words: int = field(
        default=400,
        metadata={
            "help": (
                "Word cap per chunk; the adaptive chunker splits at deeper "
                "heading levels, then paragraph/word boundaries, to respect "
                "it. Match it to the embedding model's context. A reindex "
                "applies a new value."
            ),
            "tags": ("search",),
            "wizard": {"group": "Search tuning"},
        },
    )
    max_chunk_chars: int | None = field(
        default=None,
        metadata={
            "help": (
                "Character cap enforced alongside MAX_CHUNK_WORDS to bound "
                "token-dense chunks. Unset derives "
                "min(1500, model context * 2.8). Set a positive value for an "
                "exact cap, or -1 to scale with the model's full context "
                "(can exhaust memory on long-context models). A reindex "
                "applies a new value."
            ),
            "tags": ("search",),
            "wizard": {"group": "Search tuning"},
        },
    )
    chunk_overlap_words: int = field(
        default=40,
        metadata={
            "help": (
                "Words of overlap between adjacent budget-split fragments of "
                "the same heading section (0 disables). A reindex applies a "
                "new value."
            ),
            "tags": ("search",),
            "wizard": {"group": "Search tuning"},
        },
    )
    folder_weights: WeightMap | None = field(
        default=None,
        metadata={
            "help": (
                "Folder-prefix score multipliers (`prefix:weight` pairs, "
                "comma-separated, weights > 0) applied to all search modes; the deepest "
                "matching prefix wins (sessions:0.5 demotes sessions/**). Repeated keys "
                "that normalize to the same prefix must have equal weights."
            ),
            "tags": ("search",),
            "wizard": {"group": "Search tuning"},
        },
    )
    fts_weights: WeightMap | None = field(
        default=None,
        metadata={
            "help": (
                "Per-column BM25 weights (`column:weight` pairs, comma-separated, "
                "weights >= 0) for keyword ranking. Columns: path, title, folder, "
                "heading, content, summary. Rejected when all six columns resolve to 0 "
                "(omitted columns weigh 1). Repeated keys must have equal weights."
            ),
            "tags": ("search",),
            "wizard": {"group": "Search tuning"},
        },
    )
    embedding_provider: str | None = field(
        default=None,
        metadata={
            "help": (
                "Embedding provider: openai, voyage, ollama, or fastembed; "
                "setting it turns on search by meaning. Unset auto-detects "
                "from the environment (never voyage), but only when "
                "EMBEDDINGS_PATH is set or EMBEDDING_STORE=postgres. Any "
                "OpenAI-compatible endpoint works with openai plus "
                "OPENAI_BASE_URL; see the embeddings guide."
            ),
            "tags": ("embeddings", "readme"),
            "wizard": {"group": "Embeddings"},
        },
    )
    # ollama_host / (embeddings) openai_api_key / voyage_api_key are read
    # from the BARE environment (OLLAMA_HOST / OPENAI_API_KEY /
    # VOYAGE_API_KEY, ecosystem conventions) — invisible to the prefixed AST
    # scan, so they are declared in config-presentation.domain.yml instead of
    # via metadata here.
    ollama_host: str = "http://localhost:11434"
    openai_api_key: str | None = None
    voyage_api_key: str | None = None
    voyage_model: str = field(
        default="voyage-4",
        metadata={
            "help": "Voyage AI embedding model name.",
            "tags": ("embeddings",),
            "wizard": {"group": "Embeddings"},
        },
    )
    ollama_model: str = field(
        default="nomic-embed-text",
        metadata={
            "help": "Ollama embedding model name.",
            "tags": ("embeddings",),
            "wizard": {"group": "Embeddings"},
        },
    )
    ollama_cpu_only: bool = field(
        default=False,
        metadata={
            "help": "Force Ollama to embed on CPU only.",
            "tags": ("embeddings",),
            "wizard": {"group": "Embeddings"},
        },
    )
    openai_base_url: str = field(
        default="https://api.openai.com/v1",
        metadata={
            "help": (
                "OpenAI-compatible API base URL for embeddings; the bare "
                "OPENAI_BASE_URL is honoured as a fallback."
            ),
            "tags": ("embeddings",),
            "wizard": {"group": "Embeddings"},
        },
    )
    openai_embedding_model: str = field(
        default="text-embedding-3-small",
        metadata={
            "help": (
                "OpenAI-compatible embedding model name; the bare "
                "OPENAI_EMBEDDING_MODEL is honoured as a fallback."
            ),
            "tags": ("embeddings",),
            "wizard": {"group": "Embeddings"},
        },
    )
    fastembed_model: str = field(
        default="BAAI/bge-small-en-v1.5",
        metadata={
            "help": "FastEmbed model name.",
            "tags": ("embeddings",),
            "wizard": {"group": "Embeddings"},
        },
    )
    fastembed_cache_dir: str | None = field(
        default=None,
        metadata={
            "help": (
                "FastEmbed model cache directory (in Docker, stored under "
                "/data/state/fastembed)."
            ),
            "tags": ("embeddings",),
            "wizard": {"group": "Embeddings"},
        },
    )
    embed_input: str | None = field(
        default=None,
        metadata={
            "help": (
                "What each chunk sends to the embedding provider. body sends "
                "the chunk text only. context adds the note title and chunk "
                "heading. context+fields adds the SEARCHABLE_FIELDS values to "
                "each note's first chunk as well. Keyword search and "
                "filters are the same under all three. Unset derives it from "
                "the deprecated EMBED_CONTEXT and from SEARCHABLE_FIELDS: "
                "context+fields when EMBED_CONTEXT is true or any searchable "
                "field is set, else body. Changing what reaches the provider "
                "re-embeds the vault once on next startup."
            ),
            "tags": ("embeddings",),
            "wizard": {"group": "Embeddings"},
        },
    )
    embed_context: bool | None = field(
        default=None,
        metadata={
            "help": (
                "Deprecated in favour of EMBED_INPUT, which takes precedence "
                "when both are set. Alone, true is the same as "
                "EMBED_INPUT=context+fields and false is the same as leaving "
                "it unset. Beside EMBED_INPUT, true asserts that the title and "
                "heading reach the provider, so EMBED_INPUT=body fails at "
                "startup. Setting it logs a deprecation warning."
            ),
            "tags": ("embeddings",),
            "wizard": {"control": "none", "group": "Embeddings"},
        },
    )
    embed_timeout_s: float = field(
        default=30.0,
        metadata={
            "help": (
                "Per-request wall-clock budget in seconds for a single "
                "embedding HTTP call (OpenAI/Ollama). The local FastEmbed "
                "backend runs in-process with no network call and ignores "
                "this. CPU-only or large-model workloads may need 60-120 s; "
                "raise this if batches time out."
            ),
            "tags": ("embeddings",),
            "wizard": {"group": "Embeddings"},
        },
    )
    embedding_batch_size: int = field(
        default=4,
        metadata={
            "help": (
                "Number of chunks sent per embedding request. Smaller "
                "batches shorten each request (useful under a tight "
                "timeout on slow models) at the cost of more round-trips."
            ),
            "tags": ("embeddings",),
            "wizard": {"group": "Embeddings"},
        },
    )
    git_repo_url: str | None = field(
        default=None,
        metadata={
            "help": (
                "HTTPS remote URL for managed git mode: the server clones "
                "into an empty SOURCE_DIR on startup (or validates an "
                "existing origin) and enables the pull loop, auto-commit, "
                "and deferred push."
            ),
            "tags": ("git", "readme"),
            "wizard": {"group": "Git sync"},
        },
    )
    git_token: str | None = field(
        default=None,
        metadata={
            "help": (
                "Token/password for HTTPS git auth; remotes must be HTTPS when set."
            ),
            "tags": ("git",),
            "wizard": {"group": "Git sync", "secret": True},
        },
    )
    git_username: str = field(
        default="x-access-token",
        metadata={
            "help": (
                "Username for HTTPS git auth prompts (x-access-token for "
                "GitHub, oauth2 for GitLab, the account name for Bitbucket)."
            ),
            "tags": ("git",),
            "wizard": {"group": "Git sync"},
        },
    )
    git_pull_interval_s: int = field(
        default=600,
        metadata={
            "help": (
                "Seconds between git fetch + fast-forward update attempts; "
                "0 disables periodic pull."
            ),
            "tags": ("git",),
            "wizard": {"group": "Git sync"},
        },
    )
    git_push_delay_s: float = field(
        default=30.0,
        metadata={
            "help": (
                "Seconds of write-idle time before pushing; 0 pushes only on shutdown."
            ),
            "tags": ("git",),
            "wizard": {"group": "Git sync"},
        },
    )
    git_commit_name: str = field(
        default="markdown-vault-mcp",
        metadata={
            "help": (
                "Git committer name for auto-commits, and the author name "
                "too unless an OIDC claim supplies one; set this in Docker "
                "where git config user.name is empty."
            ),
            "tags": ("git",),
            "wizard": {"group": "Git sync"},
        },
    )
    git_commit_email: str = field(
        default="noreply@markdown-vault-mcp",
        metadata={
            "help": (
                "Git committer email for auto-commits, and the author email "
                "too unless an OIDC claim supplies one."
            ),
            "tags": ("git",),
            "wizard": {"group": "Git sync"},
        },
    )
    git_commit_name_claim: str | None = field(
        default=None,
        metadata={
            "help": (
                "OIDC claim key used as the commit author name (e.g. name) "
                "when an OIDC token is present; the committer stays "
                "GIT_COMMIT_NAME. The claim is resolved when the tool call arrives "
                "and carried to the background commit, so it applies on "
                "every write. A configured claim the token does not carry "
                "is reported once at WARNING and the static identity is used."
            ),
            "tags": ("git",),
            "wizard": {"group": "Git sync"},
        },
    )
    git_commit_email_claim: str | None = field(
        default=None,
        metadata={
            "help": (
                "OIDC claim key used as the commit author email (e.g. "
                "email) when an OIDC token is present; the committer stays "
                "GIT_COMMIT_EMAIL. Resolved and carried the same way as the "
                "name claim."
            ),
            "tags": ("git",),
            "wizard": {"group": "Git sync"},
        },
    )
    git_lfs: bool = field(
        default=True,
        metadata={
            "help": (
                "Run git lfs pull on startup to fetch LFS-tracked "
                "attachments; set to false for repos without LFS."
            ),
            "tags": ("git",),
            "wizard": {"group": "Git sync"},
        },
    )
    file_watcher: bool = field(
        default=True,
        metadata={
            "help": (
                "Watch the vault for external filesystem changes; "
                "auto-disabled when git pull is active or a webhook can "
                "deliver (HTTP/SSE transports only). "
                "Requires the file-watcher extra."
            ),
            "tags": ("sync", "readme"),
            "wizard": {"group": "Change detection"},
        },
    )
    file_watcher_debounce_s: float = field(
        default=2.0,
        metadata={
            "help": (
                "Seconds of quiet after the last filesystem event before reindexing."
            ),
            "tags": ("sync",),
            "wizard": {"group": "Change detection"},
        },
    )
    file_watcher_root_floor: bool = field(
        default=True,
        metadata={
            "help": (
                "Keep the non-recursive watch on the vault root; set false "
                "to register zero source-dir-rooted FSEvents streams (avoids "
                "repeated macOS access prompts on a home-rooted vault) at "
                "the cost of root-level files relying on scans."
            ),
            "tags": ("sync",),
            "wizard": {"group": "Change detection"},
        },
    )
    boot_reindex: bool = field(
        default=True,
        metadata={
            "help": (
                "Reconcile offline changes at startup by reindexing once the "
                "initial build completes. Set false on a large vault to start "
                "without paying a full filesystem scan per server start; "
                "changes made while no server was running are then invisible "
                "until a reindex runs (the reindex tool, or "
                "'markdown-vault-mcp admin reindex'). `get_index_status` reports "
                "`offline_changes` as `not_reconciled` until the server itself "
                "runs one; a reindex from the command line updates the index "
                "but not that status. Note that "
                "`index_stale` reports writer idleness, not agreement with "
                "disk, so it reads false while the index may still differ "
                "from the vault."
            ),
            "tags": ("sync",),
            "wizard": {"group": "Change detection"},
        },
    )
    github_webhook_secret: str | None = field(
        default=None,
        metadata={
            "help": (
                "Shared secret for the GitHub push-event webhook; when set, "
                "mounts POST /github-webhook on HTTP/SSE transports to "
                "trigger an immediate pull + reindex on push events."
            ),
            "tags": ("sync",),
            "wizard": {"group": "Change detection", "when": "server", "secret": True},
        },
    )
    gitlab_webhook_signing_token: str | None = field(
        default=None,
        metadata={
            "help": (
                "Signing token for the GitLab push-event webhook (GitLab "
                "19.0+); when set, mounts POST /gitlab-webhook on HTTP/SSE "
                "transports to trigger an immediate pull + reindex on push "
                "events. GitLab generates this value; copy the `whsec_` "
                "token it shows under Generate signing token rather than "
                "inventing one. Deliveries are authenticated by HMAC-SHA256 "
                "over the webhook id, timestamp and body, and a delivery "
                "older than 5 minutes is rejected."
            ),
            "tags": ("sync",),
            "wizard": {"group": "Change detection", "when": "server", "secret": True},
        },
    )
    gitlab_webhook_secret_token: str | None = field(
        default=None,
        metadata={
            "help": (
                "Secret token for the GitLab push-event webhook, GitLab's "
                "plain-text form and the only one below 19.0; also mounts "
                "POST /gitlab-webhook. It proves nothing about the body and "
                "cannot expire, so prefer the signing token where the GitLab "
                "version offers it. Setting both accepts either, which is how "
                "an existing webhook migrates."
            ),
            "tags": ("sync",),
            "wizard": {"group": "Change detection", "when": "server", "secret": True},
        },
    )
    summarize_provider: str | None = field(
        default=None,
        metadata={
            "help": (
                "Summarization backend (only openai is recognised). Unset "
                "auto-detects: the backend activates when credentials or an "
                "explicit endpoint are present."
            ),
            "tags": ("summarize",),
            "wizard": {"group": "Summarize"},
        },
    )
    summarize_openai_api_key: str | None = field(
        default=None,
        metadata={
            "help": (
                "API key for the OpenAI-compatible summarize endpoint; the "
                "bare OPENAI_API_KEY is honoured as a fallback. Unset works "
                "for keyless local endpoints (Ollama)."
            ),
            "tags": ("summarize",),
            "wizard": {"group": "Summarize", "secret": True},
        },
    )
    summarize_openai_base_url: str | None = field(
        default=None,
        metadata={
            "help": (
                "OpenAI-compatible endpoint base URL for the summarize tool; "
                "setting it enables the tool even without an API key. The "
                "bare OPENAI_BASE_URL routes traffic only when a key already "
                "enables the feature."
            ),
            "tags": ("summarize", "readme"),
            "wizard": {"group": "Summarize"},
        },
    )
    summarize_openai_model: str = field(
        default="gpt-5-mini",
        metadata={
            "help": "Chat model id used for summaries.",
            "tags": ("summarize",),
            "wizard": {"group": "Summarize"},
        },
    )
    summarize_max_tokens: int = field(
        default=8192,
        metadata={
            "help": (
                "Upper bound on generated tokens per summarize call; on "
                "reasoning models this budget also covers internal reasoning "
                "tokens."
            ),
            "tags": ("summarize",),
            "wizard": {"group": "Summarize"},
        },
    )
    summarize_max_notes: int = field(
        default=50,
        metadata={
            "help": (
                "Cap on the number of notes summarised in one call (subtree "
                "expansion truncates to this many)."
            ),
            "tags": ("summarize",),
            "wizard": {"group": "Summarize"},
        },
    )
    summarize_max_input_chars: int = field(
        default=200_000,
        metadata={
            "help": (
                "Aggregate cap on note characters sent to the model in one "
                "call; excess is truncated with a flag on the result."
            ),
            "tags": ("summarize",),
            "wizard": {"group": "Summarize"},
        },
    )
    summarize_timeout: float = field(
        default=120.0,
        metadata={
            "help": (
                "Per-request wall-clock budget in seconds for a single "
                "summarize backend call; keep it below the MCP client's "
                "request timeout so the server-side error wins the race."
            ),
            "tags": ("summarize",),
            "wizard": {"group": "Summarize"},
        },
    )
    # The soft deadline before a still-running summarize call is promoted to
    # a background job is no longer a summarize-specific knob: it is owned by
    # the jobs section (JOBS_SOFT_DEADLINE_S and friends, #1033).
    # The transfer settings (link TTL default/max, post-success grace window,
    # crashed-handler lease, per-upload cap) are ``config_sections.TransferConfig``
    # (#2321). Compose it as a single field: the config-surface generator
    # discovers its env vars by AST-walking ``TransferConfig.from_env`` and
    # documents them from its field metadata (help/tags/wizard), so no flat
    # mirror field is needed.
    transfer: TransferConfig = field(
        default_factory=TransferConfig,
        metadata={"tags": ("transfer",)},
    )

    # The jobs settings (soft deadline before a slow tool call is promoted to
    # a pollable background job, job-record TTL, per-subject cap) are
    # ``config_sections.JobsConfig`` (#1033, #2308). Composed the same way as
    # ``transfer`` above, so the config-surface generator discovers the
    # ``JOBS_*`` env vars from that class's field metadata.
    jobs: JobsConfig = field(
        default_factory=JobsConfig,
        metadata={"tags": ("jobs",)},
    )

    @property
    def git(self) -> GitConfig:
        """The git section assembled from the flat ``git_*`` fields.

        A property rather than a composed field so the config-surface
        generator documents the flat fields' metadata. Construction runs
        ``GitConfig.__post_init__`` validation.
        """
        return GitConfig(
            token=self.git_token,
            repo_url=self.git_repo_url,
            username=self.git_username,
            push_delay_s=self.git_push_delay_s,
            commit_name=self.git_commit_name,
            commit_email=self.git_commit_email,
            commit_name_claim=self.git_commit_name_claim,
            commit_email_claim=self.git_commit_email_claim,
            lfs=self.git_lfs,
            pull_interval_s=self.git_pull_interval_s,
        )

    @property
    def indexing(self) -> IndexingConfig:
        """The indexing section assembled from the flat index/frontmatter fields."""
        return IndexingConfig(
            index_path=self.index_path,
            state_path=self.state_path,
            embeddings_path=self.embeddings_path,
            embedding_store=self.embedding_store,
            embedding_search=self.embedding_search,
            embedding_search_workspace_mb=self.embedding_search_workspace_mb,
            embedding_postgres_dsn=self.embedding_postgres_dsn,
            embedding_postgres_schema=self.embedding_postgres_schema,
            embedding_postgres_pool_size=self.embedding_postgres_pool_size,
            embedding_postgres_statement_timeout_s=(
                self.embedding_postgres_statement_timeout_s
            ),
            indexed_frontmatter_fields=self.indexed_fields,
            required_frontmatter=self.required_fields,
            exclude_patterns=self.index_exclude or self.exclude,
            title_field=self.title_field,
            searchable_frontmatter=self.searchable_fields,
        )

    @property
    def embeddings(self) -> EmbeddingsConfig:
        """The embeddings section assembled from the flat embedding fields."""
        return EmbeddingsConfig(
            provider=self.embedding_provider,
            ollama_host=self.ollama_host,
            ollama_model=self.ollama_model,
            ollama_cpu_only=self.ollama_cpu_only,
            openai_api_key=self.openai_api_key,
            openai_base_url=self.openai_base_url,
            openai_embedding_model=self.openai_embedding_model,
            voyage_api_key=self.voyage_api_key,
            voyage_model=self.voyage_model,
            fastembed_model=self.fastembed_model,
            fastembed_cache_dir=self.fastembed_cache_dir,
            embed_context=bool(self.embed_context),
            embed_input=self.embed_input,
            embed_timeout_s=self.embed_timeout_s,
            embedding_batch_size=self.embedding_batch_size,
        )

    @property
    def search(self) -> SearchConfig:
        """The search section assembled from the flat ranking/chunking fields."""
        return SearchConfig(
            chunks_per_file=self.chunks_per_file,
            snippet_words=self.snippet_words,
            length_downweight_alpha=self.length_downweight_alpha,
            max_chunk_words=self.max_chunk_words,
            max_chunk_chars_override=self.max_chunk_chars,
            chunk_overlap_words=self.chunk_overlap_words,
            folder_weights=self.folder_weights,
            fts_weights=self.fts_weights,
            default_mode=self.default_search_mode,
        )

    @property
    def summarize(self) -> SummarizeConfig:
        """The summarize section assembled from the flat ``summarize_*`` fields."""
        return SummarizeConfig(
            provider=self.summarize_provider,
            openai_api_key=self.summarize_openai_api_key,
            openai_base_url=self.summarize_openai_base_url,
            openai_model=self.summarize_openai_model,
            max_tokens=self.summarize_max_tokens,
            max_notes=self.summarize_max_notes,
            max_input_chars=self.summarize_max_input_chars,
            timeout=self.summarize_timeout,
        )

    @property
    def sync(self) -> SyncConfig:
        """The sync section assembled from the flat watcher/webhook fields."""
        return SyncConfig(
            file_watcher_enabled=self.file_watcher,
            file_watcher_debounce_s=self.file_watcher_debounce_s,
            file_watcher_root_floor=self.file_watcher_root_floor,
            github_webhook_secret=self.github_webhook_secret,
            gitlab_webhook_signing_token=self.gitlab_webhook_signing_token,
            gitlab_webhook_secret_token=self.gitlab_webhook_secret_token,
        )

    @property
    def content(self) -> ContentConfig:
        """The content section assembled from the flat attachment/folder fields.

        A relative ``prompts_folder`` is resolved against ``source_dir`` here,
        so direct construction and ``from_env`` behave identically.
        """
        return ContentConfig(
            attachment_extensions=self.attachment_extensions,
            max_attachment_size_mb=self.max_attachment_size_mb,
            max_note_read_bytes=self.max_note_read_bytes,
            templates_folder=self.templates_folder,
            prompts_folder=resolve_prompts_folder(self.prompts_folder, self.source_dir),
            conventions_file=self.conventions_file,
            okf_mode=self.okf_mode,
            okf_write=self.okf_write,
            okf_maintain_index=self.okf_maintain_index,
            okf_maintain_log=self.okf_maintain_log,
            okf_generated_indexes=self.okf_generated_indexes,
            okf_verify=self.okf_verify,
            okf_author=self.okf_author,
            okf_index=self.okf_index,
            okf_log=self.okf_log,
            okf_folders=self.okf_folders,
            service_subjects=self.service_subjects,
        )

    def _check_exclude_alias(self) -> None:
        """Refuse ``INDEX_EXCLUDE`` and its deprecated alias set apart (#2607).

        Empty counts as unset, so only two non-empty pattern lists that
        differ conflict; the same patterns under both names are accepted.

        Raises:
            ConfigurationError: If ``index_exclude`` and ``exclude`` are both
                non-empty and differ.
        """
        if self.index_exclude and self.exclude and self.index_exclude != self.exclude:
            raise ConfigurationError(
                "MARKDOWN_VAULT_MCP_INDEX_EXCLUDE and its deprecated name "
                "MARKDOWN_VAULT_MCP_EXCLUDE are both set, to different "
                f"patterns ({','.join(self.index_exclude)!r} and "
                f"{','.join(self.exclude)!r}); set only INDEX_EXCLUDE"
            )

    def _check_embedding_store(self) -> None:
        """Check the embedding store and search settings; resolve an unset search mode."""
        embedding_stores = ("numpy", "sqlite", "postgres")
        if self.embedding_store not in embedding_stores:
            raise ConfigurationError(
                f"MARKDOWN_VAULT_MCP_EMBEDDING_STORE must be one of "
                f"{', '.join(embedding_stores)}; got {self.embedding_store!r}."
            )
        if not self.embedding_search:  # unset: the store's default
            object.__setattr__(
                self, "embedding_search", store_default_search(self.embedding_store)
            )
        embedding_searches = ("resident", "streamed")
        if self.embedding_search not in embedding_searches:
            raise ConfigurationError(
                f"MARKDOWN_VAULT_MCP_EMBEDDING_SEARCH must be one of "
                f"{', '.join(embedding_searches)}; got {self.embedding_search!r}."
            )
        if self.embedding_search_workspace_mb < 1:
            raise ConfigurationError(
                "MARKDOWN_VAULT_MCP_EMBEDDING_SEARCH_WORKSPACE_MB must be at "
                f"least 1; got {self.embedding_search_workspace_mb}."
            )
        if self.embedding_search == "streamed" and self.embedding_store not in (
            "sqlite",
            "postgres",
        ):
            raise ConfigurationError(
                "MARKDOWN_VAULT_MCP_EMBEDDING_SEARCH=streamed needs "
                "MARKDOWN_VAULT_MCP_EMBEDDING_STORE=sqlite or postgres; the "
                f"{self.embedding_store!r} store serves its embeddings from memory "
                "only. Set EMBEDDING_STORE=sqlite, or EMBEDDING_SEARCH=resident."
            )
        if self.embedding_store == "postgres":
            self._check_postgres()

    def _check_postgres(self) -> None:
        """Refuse PostgreSQL store settings that cannot work; never quotes the DSN."""
        if self.embedding_search != "streamed":
            raise ConfigurationError(
                "MARKDOWN_VAULT_MCP_EMBEDDING_STORE=postgres searches in the "
                "database: set MARKDOWN_VAULT_MCP_EMBEDDING_SEARCH=streamed, or "
                "leave it unset, which defaults to streamed with postgres."
            )
        if not (self.embedding_postgres_dsn or "").strip():
            raise ConfigurationError(
                "MARKDOWN_VAULT_MCP_EMBEDDING_STORE=postgres needs "
                "MARKDOWN_VAULT_MCP_EMBEDDING_POSTGRES_DSN, the database to use."
            )
        if not (self.embedding_postgres_schema or "").strip():
            raise ConfigurationError(
                "MARKDOWN_VAULT_MCP_EMBEDDING_STORE=postgres needs "
                "MARKDOWN_VAULT_MCP_EMBEDDING_POSTGRES_SCHEMA, the schema this "
                "vault's embeddings live in."
            )
        if self.embedding_postgres_pool_size < 1:
            raise ConfigurationError(
                "MARKDOWN_VAULT_MCP_EMBEDDING_POSTGRES_POOL_SIZE must be at least "
                f"1; got {self.embedding_postgres_pool_size}."
            )
        timeout = self.embedding_postgres_statement_timeout_s
        # PostgreSQL holds statement_timeout as an int of milliseconds; NaN
        # fails both comparisons.
        if not 0 <= timeout <= 2147483.647:
            raise ConfigurationError(
                "MARKDOWN_VAULT_MCP_EMBEDDING_POSTGRES_STATEMENT_TIMEOUT_S must be "
                f"between 0 and 2147483.647 (about 24.8 days); got {timeout}."
            )

    okf_author: bool | None = field(
        default=None,
        metadata={
            "help": "Prepare explicit OKF authoring authority; defaults to false. Runtime gates do not yet use this setting.",
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    okf_index: bool | None = field(
        default=None,
        metadata={
            "help": "Enable automatic index maintenance in designated folders; defaults to false.",
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    okf_log: str | None = field(
        default=None,
        metadata={
            "help": "OKF log authority: off (default), events, or writes. Writes appends an entry on each server write.",
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    okf_folders: Sequence[str] | None = field(
        default=None,
        metadata={
            "help": (
                "Comma-separated designated OKF folder globs; defaults to root (.). "
                "* matches one folder level; ** spans levels. Leading ./ or / "
                "and trailing / are ignored."
            ),
            "tags": ("content",),
            "wizard": {"group": "Content"},
        },
    )
    # CONFIG-FIELDS-END

    def __post_init__(self) -> None:
        """Validate composed domain fields.  Raise ``ConfigurationError`` when invalid.

        ``ConfigurationError`` is what ``serve`` turns into its one-line
        ``ERROR: configuration error: ...`` exit; any other exception,
        ``ValueError`` included, escapes as a full traceback.  Name the
        variable and the problem in the message.

        This hook checks *values* — bounds, formats, cross-field rules.  A
        variable that must be *set* belongs on ``env(..., required=True)`` in
        CONFIG-FROM-ENV instead: that refuses at startup and marks the var
        required in the generated docs.  Never refuse an empty required field
        here — tests and programmatic callers construct ``ProjectConfig(...)``
        directly, without the environment.

        Runs on EVERY construction path — ``from_env`` and a direct
        ``ProjectConfig(field=...)`` alike.  That is what makes this the right
        home for a field invariant: ``env_float`` / ``env_int`` bounds check
        only the *env-sourced* value, never the default, so a direct
        construction slips past them.  They also cannot express an exclusive
        bound (their ``minimum`` / ``maximum`` are inclusive, so "must be > 0"
        lets ``0`` through) or a cross-field rule (A requires B,
        mutually-exclusive pairs).  All three belong here.

        The dataclass is ``frozen=True``: read fields freely, but plain
        assignment raises.  To *normalise* rather than merely check, use
        ``object.__setattr__(self, "name", value)``.
        """
        # CONFIG-VALIDATE-START — validate domain fields below; kept across copier update
        # Freeze sequence-valued flat fields into tuples for deep
        # immutability (#639); reject a bare str/bytes, which is itself a
        # Sequence[str] and would silently split into characters.
        sequence_fields = (
            "indexed_fields",
            "required_fields",
            "index_exclude",
            "exclude",
            "no_access",
            "searchable_fields",
            "attachment_extensions",
            "okf_folders",
        )
        for name in sequence_fields:
            value = getattr(self, name)
            if value is None:
                continue
            if isinstance(value, (str, bytes)):
                raise ConfigurationError(
                    f"{name} must be a sequence of strings, not a single "
                    f"{type(value).__name__}"
                )
            if not isinstance(value, tuple):
                object.__setattr__(self, name, tuple(value))
        self._check_exclude_alias()
        object.__setattr__(
            self, "templates_folder", normalize_templates_folder(self.templates_folder)
        )
        # Constructing every section view runs its own __post_init__
        # bounds/shape validation (#638) on every construction path.
        _ = self.git
        _ = self.indexing
        _ = self.embeddings
        _ = self.search
        _ = self.summarize
        _ = self.sync
        _ = self.content
        # ``transfer`` and ``jobs`` are composed section fields (not
        # section-view properties); each validates its own bounds in its
        # ``__post_init__`` at construction time (default_factory and from_env
        # alike), so neither needs re-construction here.
        self._check_embedding_store()
        # CONFIG-VALIDATE-END

    @classmethod
    def from_env(cls) -> ProjectConfig:
        """Load :class:`ProjectConfig` from ``MARKDOWN_VAULT_MCP_*`` env vars."""
        return cls(
            server=ServerConfig.from_env(_ENV_PREFIX),
            # CONFIG-FROM-ENV-START — populate domain fields below; kept across copier update
            #
            # Every prefixed read is a literal env(_ENV_PREFIX, "SUFFIX")
            # call so the config-surface generator's AST scan sees the full
            # domain surface; cross-field reuse threads through walrus
            # bindings. The bare-environment reads (OLLAMA_HOST,
            # OPENAI_API_KEY, and the OPENAI_BASE_URL /
            # OPENAI_EMBEDDING_MODEL fallbacks) are declared in
            # config-presentation.domain.yml instead.
            source_dir=resolve_source_dir(env(_ENV_PREFIX, "SOURCE_DIR")),
            read_only=to_bool(env(_ENV_PREFIX, "READ_ONLY"), default=False),
            write_protect_existing=to_bool(
                env(_ENV_PREFIX, "WRITE_PROTECT_EXISTING"), default=True
            ),
            no_access=opt_list(env(_ENV_PREFIX, "NO_ACCESS")),
            report_unresolved_links=to_bool(
                env(_ENV_PREFIX, "REPORT_UNRESOLVED_LINKS"), default=False
            ),
            disable_apps_ui=to_bool(env(_ENV_PREFIX, "DISABLE_APPS_UI"), default=False),
            index_path=opt_path(env(_ENV_PREFIX, "INDEX_PATH")),
            state_path=opt_path(env(_ENV_PREFIX, "STATE_PATH")),
            embeddings_path=opt_path(env(_ENV_PREFIX, "EMBEDDINGS_PATH")),
            embedding_store=(env(_ENV_PREFIX, "EMBEDDING_STORE") or "sqlite")
            .strip()
            .lower(),
            # Unset is "the store's default", resolved in __post_init__:
            # resident for numpy, streamed otherwise.
            embedding_search=(env(_ENV_PREFIX, "EMBEDDING_SEARCH") or "")
            .strip()
            .lower(),
            embedding_search_workspace_mb=env_int(
                _ENV_PREFIX, "EMBEDDING_SEARCH_WORKSPACE_MB", 1
            ),
            embedding_postgres_dsn=(
                (env(_ENV_PREFIX, "EMBEDDING_POSTGRES_DSN") or "").strip() or None
            ),
            embedding_postgres_schema=(
                (env(_ENV_PREFIX, "EMBEDDING_POSTGRES_SCHEMA") or "").strip() or None
            ),
            embedding_postgres_pool_size=env_int(
                _ENV_PREFIX, "EMBEDDING_POSTGRES_POOL_SIZE", 4
            ),
            embedding_postgres_statement_timeout_s=env_float(
                _ENV_PREFIX, "EMBEDDING_POSTGRES_STATEMENT_TIMEOUT_S", 30.0
            ),
            indexed_fields=(_indexed := opt_list(env(_ENV_PREFIX, "INDEXED_FIELDS"))),
            required_fields=opt_list(env(_ENV_PREFIX, "REQUIRED_FIELDS")),
            index_exclude=opt_list(env(_ENV_PREFIX, "INDEX_EXCLUDE")),
            exclude=read_exclude(env(_ENV_PREFIX, "EXCLUDE")),
            title_field=(env(_ENV_PREFIX, "TITLE_FIELD") or "").strip() or "title",
            searchable_fields=resolve_searchable_fields(
                env(_ENV_PREFIX, "SEARCHABLE_FIELDS"), _indexed
            ),
            templates_folder=normalize_templates_folder(
                env(_ENV_PREFIX, "TEMPLATES_FOLDER")
            ),
            prompts_folder=env(_ENV_PREFIX, "PROMPTS_FOLDER") or None,
            conventions_file=resolve_conventions_file(
                env(_ENV_PREFIX, "CONVENTIONS_FILE")
            ),
            okf_mode=(env(_ENV_PREFIX, "OKF_MODE", "auto") or "auto").strip().lower(),
            okf_write=to_bool(env(_ENV_PREFIX, "OKF_WRITE"), default=False),
            okf_maintain_index=to_bool(
                env(_ENV_PREFIX, "OKF_MAINTAIN_INDEX"), default=False
            ),
            okf_maintain_log=to_bool(
                env(_ENV_PREFIX, "OKF_MAINTAIN_LOG"), default=False
            ),
            okf_generated_indexes=opt_list(env(_ENV_PREFIX, "OKF_GENERATED_INDEXES")),
            okf_verify=(env(_ENV_PREFIX, "OKF_VERIFY", "elicit") or "elicit")
            .strip()
            .lower(),
            okf_author=(
                None
                if (okf_author_raw := env(_ENV_PREFIX, "OKF_AUTHOR")) is None
                else to_bool(okf_author_raw, default=False)
            ),
            okf_index=(
                None
                if (okf_index_raw := env(_ENV_PREFIX, "OKF_INDEX")) is None
                else to_bool(okf_index_raw, default=False)
            ),
            okf_log=(env(_ENV_PREFIX, "OKF_LOG") or "").strip().lower() or None,
            okf_folders=opt_list(env(_ENV_PREFIX, "OKF_FOLDERS")),
            service_subjects=opt_list(env(_ENV_PREFIX, "SERVICE_SUBJECTS")),
            attachment_extensions=resolve_attachment_extensions(
                env(_ENV_PREFIX, "ATTACHMENT_EXTENSIONS")
            ),
            max_attachment_size_mb=env_float(
                _ENV_PREFIX, "MAX_ATTACHMENT_SIZE_MB", 1.0
            ),
            max_note_read_bytes=env_int(_ENV_PREFIX, "MAX_NOTE_READ_BYTES", 262144),
            default_search_mode=env(_ENV_PREFIX, "DEFAULT_SEARCH_MODE") or "auto",
            chunks_per_file=env_int(_ENV_PREFIX, "CHUNKS_PER_FILE", 2),
            snippet_words=env_int(_ENV_PREFIX, "SNIPPET_WORDS", 200),
            length_downweight_alpha=env_float(
                _ENV_PREFIX, "LENGTH_DOWNWEIGHT_ALPHA", 0.25
            ),
            max_chunk_words=env_int(_ENV_PREFIX, "MAX_CHUNK_WORDS", 400),
            max_chunk_chars=parse_opt_int(
                env(_ENV_PREFIX, "MAX_CHUNK_CHARS"), f"{_ENV_PREFIX}_MAX_CHUNK_CHARS"
            ),
            chunk_overlap_words=env_int(_ENV_PREFIX, "CHUNK_OVERLAP_WORDS", 40),
            folder_weights=parse_weight_map(
                env(_ENV_PREFIX, "FOLDER_WEIGHTS"), f"{_ENV_PREFIX}_FOLDER_WEIGHTS"
            ),
            fts_weights=parse_weight_map(
                env(_ENV_PREFIX, "FTS_WEIGHTS"), f"{_ENV_PREFIX}_FTS_WEIGHTS"
            ),
            embedding_provider=env(_ENV_PREFIX, "EMBEDDING_PROVIDER") or None,
            ollama_host=os.environ.get("OLLAMA_HOST") or "http://localhost:11434",
            ollama_model=env(_ENV_PREFIX, "OLLAMA_MODEL") or "nomic-embed-text",
            ollama_cpu_only=to_bool(env(_ENV_PREFIX, "OLLAMA_CPU_ONLY"), default=False),
            openai_api_key=(os.environ.get("OPENAI_API_KEY") or "").strip() or None,
            voyage_api_key=(os.environ.get("VOYAGE_API_KEY") or "").strip() or None,
            voyage_model=env(_ENV_PREFIX, "VOYAGE_MODEL") or "voyage-4",
            openai_base_url=(
                env(_ENV_PREFIX, "OPENAI_BASE_URL")
                or os.environ.get("OPENAI_BASE_URL")
                or ""
            ).strip()
            or "https://api.openai.com/v1",
            openai_embedding_model=(
                env(_ENV_PREFIX, "OPENAI_EMBEDDING_MODEL")
                or os.environ.get("OPENAI_EMBEDDING_MODEL")
                or ""
            ).strip()
            or "text-embedding-3-small",
            fastembed_model=env(_ENV_PREFIX, "FASTEMBED_MODEL")
            or "BAAI/bge-small-en-v1.5",
            fastembed_cache_dir=env(_ENV_PREFIX, "FASTEMBED_CACHE_DIR") or None,
            embed_input=(env(_ENV_PREFIX, "EMBED_INPUT") or "").strip().lower() or None,
            embed_context=read_embed_context(env(_ENV_PREFIX, "EMBED_CONTEXT")),
            embed_timeout_s=env_float(_ENV_PREFIX, "EMBED_TIMEOUT_S", 30.0),
            embedding_batch_size=env_int(_ENV_PREFIX, "EMBEDDING_BATCH_SIZE", 4),
            git_token=(_git_token := env(_ENV_PREFIX, "GIT_TOKEN") or None),
            git_repo_url=resolve_git_repo_url(
                env(_ENV_PREFIX, "GIT_REPO_URL"), _git_token, _ENV_PREFIX
            ),
            git_username=env(_ENV_PREFIX, "GIT_USERNAME") or "x-access-token",
            git_pull_interval_s=env_int(_ENV_PREFIX, "GIT_PULL_INTERVAL_S", 600),
            git_push_delay_s=env_float(_ENV_PREFIX, "GIT_PUSH_DELAY_S", 30.0),
            git_commit_name=env(_ENV_PREFIX, "GIT_COMMIT_NAME") or "markdown-vault-mcp",
            git_commit_email=env(_ENV_PREFIX, "GIT_COMMIT_EMAIL")
            or "noreply@markdown-vault-mcp",
            git_commit_name_claim=env(_ENV_PREFIX, "GIT_COMMIT_NAME_CLAIM") or None,
            git_commit_email_claim=env(_ENV_PREFIX, "GIT_COMMIT_EMAIL_CLAIM") or None,
            git_lfs=to_bool(env(_ENV_PREFIX, "GIT_LFS"), default=True),
            file_watcher=to_bool(env(_ENV_PREFIX, "FILE_WATCHER"), default=True),
            file_watcher_debounce_s=env_float(
                _ENV_PREFIX, "FILE_WATCHER_DEBOUNCE_S", 2.0
            ),
            file_watcher_root_floor=to_bool(
                env(_ENV_PREFIX, "FILE_WATCHER_ROOT_FLOOR"), default=True
            ),
            boot_reindex=to_bool(env(_ENV_PREFIX, "BOOT_REINDEX"), default=True),
            github_webhook_secret=env(_ENV_PREFIX, "GITHUB_WEBHOOK_SECRET") or None,
            gitlab_webhook_signing_token=(
                env(_ENV_PREFIX, "GITLAB_WEBHOOK_SIGNING_TOKEN") or None
            ),
            gitlab_webhook_secret_token=(
                env(_ENV_PREFIX, "GITLAB_WEBHOOK_SECRET_TOKEN") or None
            ),
            summarize_provider=env(_ENV_PREFIX, "SUMMARIZE_PROVIDER") or None,
            summarize_openai_api_key=(
                _summarize_key := resolve_summarize_api_key(
                    env(_ENV_PREFIX, "SUMMARIZE_OPENAI_API_KEY")
                )
            ),
            summarize_openai_base_url=resolve_summarize_base_url(
                env(_ENV_PREFIX, "SUMMARIZE_OPENAI_BASE_URL"), _summarize_key
            ),
            summarize_openai_model=env(_ENV_PREFIX, "SUMMARIZE_OPENAI_MODEL")
            or "gpt-5-mini",
            summarize_max_tokens=env_int(_ENV_PREFIX, "SUMMARIZE_MAX_TOKENS", 8192),
            summarize_max_notes=env_int(_ENV_PREFIX, "SUMMARIZE_MAX_NOTES", 50),
            summarize_max_input_chars=env_int(
                _ENV_PREFIX, "SUMMARIZE_MAX_INPUT_CHARS", 200_000
            ),
            summarize_timeout=env_float(_ENV_PREFIX, "SUMMARIZE_TIMEOUT", 120.0),
            transfer=TransferConfig.from_env(_ENV_PREFIX),
            jobs=JobsConfig.from_env(_ENV_PREFIX),
            # CONFIG-FROM-ENV-END
        )
