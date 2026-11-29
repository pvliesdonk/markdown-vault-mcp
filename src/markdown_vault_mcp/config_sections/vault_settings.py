"""Settings object for :class:`~markdown_vault_mcp.vault.Vault` construction.

:class:`VaultSettings` groups every *config-derived* ``Vault.__init__``
parameter into one frozen dataclass so the constructor no longer needs one
keyword per knob (#1158).  The collaborator objects —
``embedding_provider``, ``summarizer``, ``git_strategy``, ``on_write``, and
``chunk_strategy`` — stay explicit ``Vault`` keywords; the server path resolves
providers and the Git strategy in :class:`~markdown_vault_mcp.config_sections._assembly.VaultInstances`.

Field defaults preserve the established *library* defaults, which is why ``chunk_overlap_words`` defaults to ``0`` here while
:class:`~markdown_vault_mcp.config_sections.search.SearchConfig` defaults to
``40``, and ``read_only`` defaults to ``True`` while the server env default is
``False`` — the two tiers are distinct on purpose (see ``read_only`` below).
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from markdown_vault_mcp.config import ProjectConfig
    from markdown_vault_mcp.embed_text import EmbedInput

#: Where the state file defaulted to before #1693, under the vault root.
#: Nothing writes there now; ``Vault`` copies a leftover file into the new
#: location when that is missing, and reports it at each start while present.
#: ``markdown_vault_mcp.vault`` re-exports both names.
_DEFAULT_STATE_SUBDIR = ".markdown_vault_mcp"
_DEFAULT_STATE_FILENAME = "state.json"
#: Suffix of the default state file beside the index: ``index.db`` gives
#: ``index.db.state.json``. The whole file name, so ``notes.db`` and
#: ``notes.sqlite`` in one directory never share a state file.
_DEFAULT_STATE_SUFFIX = ".state.json"
#: Suffix of the default embeddings base beside the index. The base is the
#: index file name with its dots made dashes: ``index.db`` gives
#: ``index-db-embeddings``, whose numpy store is ``index-db-embeddings.v2.json``
#: and its ``.v2.m<N>.npy`` matrix (a release's ``.json``/``.npy`` pair beside
#: it is left alone, #1505). Dot-free, so ``Path.with_suffix`` adds to the whole name instead
#: of cutting it at a dot (#819), and built from the whole name, so
#: ``notes.db`` and ``notes.sqlite`` never share vectors.
_DEFAULT_EMBEDDINGS_SUFFIX = "-embeddings"


DEFAULT_CONVENTIONS_FILE = ".conventions.md"
LEGACY_CONVENTIONS_FILE = "_conventions.md"


def conventions_filenames(name: str | None) -> tuple[str, ...]:
    """Return the ordered filenames used for the configured conventions name.

    Args:
        name: Configured filename, or None when conventions are disabled.

    Returns:
        The primary filename and, for the default, its legacy fallback.
    """
    names: list[str] = [] if name is None else [name]
    if name == DEFAULT_CONVENTIONS_FILE:
        names.append(LEGACY_CONVENTIONS_FILE)
    return tuple(names)


@dataclasses.dataclass(frozen=True)
class VaultSettings:
    """Config-derived construction settings for a :class:`~markdown_vault_mcp.vault.Vault`.

    One field per configuration knob, preserving the names, types, and
    defaults of the constructor keywords removed in #1225, plus
    ``owns_index_files``, which only a library caller sets. Construct
    directly for library use, or from a served config via
    :meth:`from_project_config` /
    :func:`~markdown_vault_mcp.config_sections._assembly.to_vault_settings`.

    Attributes:
        index_path: Path to the SQLite index file.  ``None`` (default) uses
            an in-memory database that is discarded when the object is
            collected.
        embeddings_path: Base path of the embedding store's files (the
            SQLite store's ``{path}.sqlite3``; the numpy store's
            ``{path}.v2.json`` and ``{path}.v2.m<N>.npy``).  ``None`` (default) puts them
            beside ``index_path`` as ``{index name}-embeddings`` (dots made
            dashes: ``index-db-embeddings``), or keeps
            the vectors in memory without an index path (#1708). Semantic
            search is on whenever ``Vault`` is given an embedding provider.
        embedding_store: The vector backend's registry name; ``"sqlite"``
            (the default, #1900) keeps the vectors in one SQLite database at
            ``embeddings_path``, ``"numpy"`` in files there, ``"postgres"`` in
            the PostgreSQL schema ``embedding_postgres_schema`` names (#1504).
        embedding_search: ``"resident"`` holds the vectors in memory;
            ``"streamed"`` keeps none resident and reads them in batches per
            search (#1377), and needs ``embedding_store="sqlite"`` or
            ``"postgres"``, which must be streamed. ``""`` (the default) is
            the store's own: streamed for SQLite and PostgreSQL, resident for
            numpy. A store held in memory is always resident.
        embedding_search_workspace_bytes: The vector bytes one streamed
            batch may hold (default 1 MiB).
        embedding_postgres_dsn: With ``embedding_store="postgres"``, the
            libpq connection string of the database; a secret, left out of
            the ``repr``.
        embedding_postgres_schema: With ``embedding_store="postgres"``, the
            schema the vectors live in; the slot's location.
        embedding_postgres_pool_size: The most connections the PostgreSQL
            store opens (default 4).
        embedding_postgres_statement_timeout_s: The longest one PostgreSQL
            query may run, in seconds (default 30; ``0`` sets none).
        owns_index_files: When ``True`` (default), this vault owns the
            index files on disk: the SQLite index, the vector sidecar and the
            state file. ``False`` is for a process that reads files another
            one owns, such as the CLI ``search`` reading a running server's
            index, and leaves them as they are: an on-disk index opens
            read-only and ranks with the weights stored in it (#1758), a
            search that finds the vector store incompatible or corrupt raises
            :exc:`~markdown_vault_mcp.exceptions.StoreIncompatibleError` or
            :exc:`~markdown_vault_mcp.exceptions.StoreCorruptError` instead of
            rebuilding it (#1734, #1778), and a pre-#1693 state file is
            not copied into place. An in-memory index is this process's own
            and stays writable. A library setting with no configuration knob
            behind it.
        read_only: When ``True`` (default), write operations raise
            :exc:`~markdown_vault_mcp.exceptions.ReadOnlyError`.

            This library default deliberately stays ``True`` even though
            the server's ``MARKDOWN_VAULT_MCP_READ_ONLY`` now defaults to
            ``False`` (#1113). They are separate tiers: the operator default
            is a product decision about what an installed server should do,
            while this one is a fail-safe for a downstream Python consumer
            who constructs a ``Vault`` without naming the argument. Keeping
            it costs nothing — the server path always passes the value
            explicitly through ``to_vault_settings`` — and moving it would be
            an independent breaking change to the public library interface.
        write_protect_existing: When ``True``, a write that would overwrite an
            existing file without an *if_match* etag raises
            :exc:`~markdown_vault_mcp.exceptions.DocumentExistsError`
            (default ``False``, i.e. writes overwrite unconditionally).
        report_unresolved_links: When ``True``, the ``write`` / ``edit`` /
            ``append`` MCP tools add ``unresolved_links`` to their response:
            the links the call added that ``get_broken_links`` reports
            (default ``False``, #1725).  Read by the tool layer through
            :attr:`~markdown_vault_mcp.vault.Vault.report_unresolved_links`;
            library callers ask per call instead.
        state_path: Path to the hash-state JSON file used by
            :class:`~markdown_vault_mcp.tracker.ChangeTracker`.  Defaults to
            ``{index file name}.state.json`` beside ``index_path``, and to
            memory when the index is; never inside the vault (#1693).
        indexed_frontmatter_fields: Frontmatter keys whose values are
            promoted to the ``document_tags`` table for structured filtering.
        required_frontmatter: If provided, documents missing any listed field
            are excluded from the index entirely.
        git_pull_interval_s: Interval in seconds for periodic pulls. ``0``
            disables the pull loop.
        exclude_patterns: Glob patterns (relative to *source_dir*) for files
            and directories the index leaves out, set by
            ``MARKDOWN_VAULT_MCP_INDEX_EXCLUDE``: search, listings,
            embeddings and the link graph skip a matched file, while
            exact-path tools still reach it.
        no_access_patterns: Glob patterns, matched as *exclude_patterns* are,
            of paths the server does not serve (#2602), set by
            ``MARKDOWN_VAULT_MCP_NO_ACCESS``: no client reaches them, and they
            are never indexed, listed or watched; a folder matches when
            ``<folder>/`` does. ``None`` (default) closes every dot path; a
            list replaces that default. Patterns match in any letter case,
            and ``.git`` is always closed.
        attachment_extensions: Allowlist of extensions for binary
            attachments, in any case and with or without leading dots
            (``"pdf"``, ``"PDF"`` and ``".pdf"`` are the same type).
            ``["*"]`` accepts all extensions. Also decides which link
            targets are attachment references rather than note links
            (#1333), so it is recorded as index provenance and a change
            rebuilds the index once.
        max_attachment_size_mb: Attachment context-size cap in megabytes,
            enforced by the ``read`` / ``write`` / ``fetch`` MCP tools (not by
            the vault library). ``0`` disables the limit (default ``1.0``).
        max_note_read_bytes: Maximum bytes returned by full-document reads.
            ``0`` disables the limit (default ``262144``, i.e. 256 KB).
        chunks_per_file: Search results kept per file before grouping.
        snippet_words: Snippet truncation length in words.
        length_downweight_alpha: Length-downweight exponent for ranking.
        default_search_mode: Mode used when ``search`` gets no ``mode``.
        max_chunk_words: Word cap for the default heading chunker.
        max_chunk_chars: Character cap for the default heading chunker.
        max_chunk_chars_override: Explicit operator char-cap override — the
            stable warm-restart key (#649).
        chunk_overlap_words: Overlap carried between split chunks.
        summarize_max_notes: Cap on notes summarised per ``summarize`` call
            (subtree expansion is truncated to this many notes; default 50).
        summarize_max_input_chars: Aggregate cap on note characters sent to the
            summarization backend per call (default 200000).
        title_field: Frontmatter key consulted first when resolving document
            titles (default ``"title"``; falls back to ``title`` → first H1
            → filename stem).
        searchable_frontmatter_fields: Frontmatter keys whose scalar values
            are keyword-searchable via the FTS ``summary`` column; under
            ``embed_input="context+fields"`` they are also prefixed to
            first-chunk embedding text. ``None`` means no searchable fields.
        embed_context: Deprecated in favour of ``embed_input``. Consulted
            only when ``embed_input`` is ``None``, where ``True`` selects
            ``context+fields`` (default ``False``).
        embed_input: What reaches the embedding provider: ``"body"``,
            ``"context"`` (title and heading) or ``"context+fields"`` (also
            the searchable-field values on the first chunk). ``None``
            (default) derives it as before #2311: ``context+fields`` when
            ``embed_context`` is set or any searchable field is configured,
            else ``body``. ``Vault`` raises ``ValueError`` for an unknown
            value, or for ``"body"`` with ``embed_context=True``.
        embedding_batch_size: Maximum number of chunk texts sent to the
            embedding provider per call in the cold-build, convergence, and
            inline-reindex paths (default ``4``).
        folder_weights: Folder-prefix score multipliers applied to search
            results just before file grouping (``None`` disables).
        fts_weights: Per-column BM25 weights persisted into the FTS5 rank
            configuration (``None`` or all-``1.0`` keeps the default).
        conventions_file: Well-known per-folder conventions filename resolved
            by :attr:`~markdown_vault_mcp.vault.Vault.conventions`
            (default ``".conventions.md"``); ``None``
            disables folder conventions. When set, the filename (and, for
            the default, its deprecated ``"_conventions.md"`` fallback) is
            automatically appended to *exclude_patterns* (in both fnmatch
            forms) so convention files stay out of the index while remaining
            disk-readable. Must not contain fnmatch metacharacters. Vault
            metadata, never content (#1442).
        templates_folder: Vault-relative folder of note templates, vault
            metadata the content store never lists as content (#1442);
            ``None`` (default) names none. The server passes its
            ``TEMPLATES_FOLDER``.
        okf_mode: OKF (Open Knowledge Format) read-semantics mode —
            ``"auto"`` (default; follow the vault's ``okf_version``
            declaration in the root ``index.md``), ``"off"``, or ``"on"``.
            When read semantics are active at construction time, the OKF
            scalar keys (``type`` / ``status`` / ``stale_after``) extend the
            effective *indexed_frontmatter_fields* set. See
            :attr:`~markdown_vault_mcp.vault.Vault.okf`.
        okf_write: Grant OKF provenance stamping on writes of a concept.
            It stamps only (#2380).
        okf_maintain_index: Grant the server's upkeep of folder ``index.md``
            listings after writes, deletes, renames and folder moves.
        okf_maintain_log: Grant the server's upkeep of a folder's ``log.md``
            after writes and edits.
        okf_generated_indexes: Folder patterns whose ``index.md`` the index
            grant may regenerate (``.`` the root, ``*`` one folder name,
            ``**`` any depth); ``None`` designates nothing.
        okf_verify: How the server's ``okf_verify`` tool attests a review
            (``"elicit"``, ``"trust-auth"`` or ``"off"``). The tool is
            registered by the MCP layer; the vault records the setting only
            for :meth:`~markdown_vault_mcp.vault.Vault.okf_capabilities`.
    """

    index_path: Path | None = None
    embeddings_path: Path | None = None
    embedding_store: str = "sqlite"
    embedding_search: str = ""
    embedding_search_workspace_bytes: int = 1 << 20
    embedding_postgres_dsn: str | None = dataclasses.field(default=None, repr=False)
    embedding_postgres_schema: str | None = None
    embedding_postgres_pool_size: int = 4
    embedding_postgres_statement_timeout_s: float = 30.0
    read_only: bool = True
    write_protect_existing: bool = False
    report_unresolved_links: bool = False
    state_path: Path | None = None
    indexed_frontmatter_fields: Sequence[str] | None = None
    required_frontmatter: Sequence[str] | None = None
    git_pull_interval_s: int = 0
    exclude_patterns: Sequence[str] | None = None
    no_access_patterns: Sequence[str] | None = None
    attachment_extensions: Sequence[str] | None = None
    max_attachment_size_mb: float = 1.0
    max_note_read_bytes: int = 262144
    chunks_per_file: int = 2
    snippet_words: int = 200
    length_downweight_alpha: float = 0.25
    default_search_mode: str = "auto"
    max_chunk_words: int = 400
    max_chunk_chars: int | None = None
    max_chunk_chars_override: int | None = None
    chunk_overlap_words: int = 0
    summarize_max_notes: int = 50
    summarize_max_input_chars: int = 200_000
    title_field: str = "title"
    searchable_frontmatter_fields: Sequence[str] | None = None
    embed_context: bool = False
    embed_input: EmbedInput | None = None
    embedding_batch_size: int = 4
    folder_weights: dict[str, float] | None = None
    fts_weights: dict[str, float] | None = None
    conventions_file: str | None = DEFAULT_CONVENTIONS_FILE
    templates_folder: str | None = None
    okf_mode: str = "auto"
    okf_write: bool = False
    okf_maintain_index: bool = False
    okf_maintain_log: bool = False
    okf_generated_indexes: Sequence[str] | None = None
    okf_verify: str = "elicit"
    owns_index_files: bool = True

    @classmethod
    def from_project_config(
        cls,
        config: ProjectConfig,
        *,
        embedding_context_length: int | None = None,
    ) -> VaultSettings:
        """Map a served :class:`ProjectConfig` onto vault settings.

        Maps server configuration names onto library setting names
        (``searchable_frontmatter`` → ``searchable_frontmatter_fields``,
        ``default_mode`` → ``default_search_mode``) and the weight-map
        tuple → dict conversions (#639).  The git pull interval resolves the
        same way the git-strategy assembly does: ``config.git.pull_interval_s``
        only when a remote is configured (repo URL or token), else ``0``.

        Args:
            config: The served project configuration.
            embedding_context_length: Token context length of the resolved
                embedding provider, used to derive ``max_chunk_chars``
                (``None`` — no provider — falls back to the bounded ceiling).
                Prefer
                :func:`~markdown_vault_mcp.config_sections._assembly.to_vault_settings`,
                which resolves the provider and threads this automatically.

        Returns:
            The mapped :class:`VaultSettings`.
        """
        # Function-local import: _assembly imports the git package at module
        # level; keep this module import-light and cycle-free.
        from markdown_vault_mcp.config_sections._assembly import derive_max_chunk_chars
        from markdown_vault_mcp.embed_text import check_embed_input

        git = config.git
        return cls(
            index_path=config.indexing.index_path,
            embeddings_path=config.indexing.embeddings_path,
            embedding_store=config.indexing.embedding_store,
            embedding_search=config.indexing.embedding_search,
            embedding_search_workspace_bytes=(
                config.indexing.embedding_search_workspace_mb << 20
            ),
            embedding_postgres_dsn=config.indexing.embedding_postgres_dsn,
            embedding_postgres_schema=config.indexing.embedding_postgres_schema,
            embedding_postgres_pool_size=config.indexing.embedding_postgres_pool_size,
            embedding_postgres_statement_timeout_s=(
                config.indexing.embedding_postgres_statement_timeout_s
            ),
            read_only=config.read_only,
            write_protect_existing=config.write_protect_existing,
            report_unresolved_links=config.report_unresolved_links,
            state_path=config.indexing.state_path,
            indexed_frontmatter_fields=config.indexing.indexed_frontmatter_fields,
            required_frontmatter=config.indexing.required_frontmatter,
            # Mirrors the git-strategy assembly: only the managed and
            # token-compat modes run the pull loop; commit-only mode never
            # pulls, whatever the (defaulted) configured interval says.
            git_pull_interval_s=(
                git.pull_interval_s
                if (git.repo_url is not None or git.token is not None)
                else 0
            ),
            exclude_patterns=config.indexing.exclude_patterns,
            no_access_patterns=config.no_access,
            attachment_extensions=config.content.attachment_extensions,
            max_attachment_size_mb=config.content.max_attachment_size_mb,
            max_note_read_bytes=config.content.max_note_read_bytes,
            chunks_per_file=config.search.chunks_per_file,
            snippet_words=config.search.snippet_words,
            length_downweight_alpha=config.search.length_downweight_alpha,
            default_search_mode=config.search.default_mode,
            max_chunk_words=config.search.max_chunk_words,
            max_chunk_chars=derive_max_chunk_chars(
                context_length=embedding_context_length,
                override=config.search.max_chunk_chars_override,
            ),
            max_chunk_chars_override=config.search.max_chunk_chars_override,
            chunk_overlap_words=config.search.chunk_overlap_words,
            summarize_max_notes=config.summarize.max_notes,
            summarize_max_input_chars=config.summarize.max_input_chars,
            title_field=config.indexing.title_field,
            searchable_frontmatter_fields=config.indexing.searchable_frontmatter,
            embed_context=config.embeddings.embed_context,
            embed_input=check_embed_input(
                config.embeddings.embed_input,
                embed_context=config.embeddings.embed_context,
            ),
            embedding_batch_size=config.embeddings.embedding_batch_size,
            # Weight maps are stored as frozen sorted tuples on the config
            # (#639); the Vault API takes plain dicts.
            folder_weights=config.search.folder_weight_map,
            fts_weights=config.search.fts_weight_map,
            conventions_file=config.content.conventions_file,
            templates_folder=config.content.templates_folder,
            okf_mode=config.content.okf_mode,
            okf_write=config.content.okf_write,
            okf_maintain_index=config.content.okf_maintain_index,
            okf_maintain_log=config.content.okf_maintain_log,
            okf_generated_indexes=config.content.okf_generated_indexes,
            okf_verify=config.content.okf_verify,
        )

    def effective_indexed_fields(self) -> list[str]:
        """Return the indexed-frontmatter set, OKF-extended unless OKF is off.

        Under any ``okf_mode`` but ``"off"``, the OKF scalar keys (``type`` /
        ``status`` / ``stale_after``) join the configured set so
        ``document_tags`` carries them (design okf.md §3). Under ``"auto"``
        they are stored whether or not the vault declares OKF, so a bundle
        declared mid-run has them at once with no rebuild (#2487); storing a
        key gives it no OKF semantics, which still follow detection.

        Returns:
            The effective field list (possibly empty, never ``None``).
        """
        # Imported here rather than at module scope: `markdown_vault_mcp.okf`
        # imports `python-frontmatter`, which is outside the config import
        # floor this module is bound by (see `_assembly`'s module docstring).
        from markdown_vault_mcp.okf import OKF_INDEXED_FIELDS

        fields = list(self.indexed_frontmatter_fields or [])
        if self.okf_mode != "off":
            fields.extend(key for key in OKF_INDEXED_FIELDS if key not in fields)
        return fields

    def effective_exclude_patterns(self) -> Sequence[str] | None:
        """Return the exclusion patterns with the conventions-file derivation.

        When a conventions file is configured, both fnmatch forms of each
        name :func:`conventions_filenames` returns for it are appended
        (``name`` and ``**/name`` — the ``**/`` form alone does not match a
        root-level file) so convention files stay out of the index
        while remaining disk-readable.  Without one, the configured patterns
        pass through unchanged (possibly ``None``).

        Returns:
            The effective pattern sequence, or ``None`` when nothing is
            excluded.

        Raises:
            ValueError: If *conventions_file* contains fnmatch
                metacharacters (which would invert the exclusion).
        """
        if not self.conventions_file:
            return self.exclude_patterns
        if any(ch in self.conventions_file for ch in "*?[]"):
            raise ValueError(
                "conventions_file must not contain fnmatch metacharacters "
                f"(*, ?, [, ]), got {self.conventions_file!r}"
            )
        return [
            *(self.exclude_patterns or []),
            *(
                pattern
                for name in conventions_filenames(self.conventions_file)
                for pattern in (name, f"**/{name}")
            ),
        ]

    def effective_embeddings_path(self) -> Path | None:
        """Return the embeddings sidecar base, defaulting beside the index (#1708).

        Returns:
            The explicit ``embeddings_path``; else ``{index name}-embeddings``
            with the name's dots made dashes,
            beside an on-disk ``index_path``; else ``None``, meaning the
            vectors are held in memory and rebuilt at each start. ``None``
            too for a PostgreSQL store, which keeps no files.
        """
        if self.embedding_store == "postgres":
            return None  # a database store keeps no files (#1504)
        if self.embeddings_path is not None:
            return self.embeddings_path
        if self.index_path is not None and str(self.index_path) != ":memory:":
            base_name = self.index_path.name.replace(".", "-")
            return self.index_path.with_name(f"{base_name}{_DEFAULT_EMBEDDINGS_SUFFIX}")
        return None

    def effective_state_path(self, source_dir: Path) -> Path | None:
        """Return the hash-state path, defaulting beside the index (#1693).

        The state records which notes the index holds, so it lives with the
        index and never inside the vault: with no on-disk index there is
        nothing for a state file to describe, and the state stays in memory.

        Args:
            source_dir: The vault root. Unused since the default left the
                vault (#1693); kept so existing calls keep working.

        Returns:
            The explicit ``state_path``; else ``{index file name}.state.json``
            beside an on-disk ``index_path``; else ``None``, meaning in memory
            (no ``index_path``, or SQLite's ``:memory:``).
        """
        del source_dir
        if self.state_path is not None:
            return self.state_path
        if self.index_path is not None and str(self.index_path) != ":memory:":
            return self.index_path.with_name(
                f"{self.index_path.name}{_DEFAULT_STATE_SUFFIX}"
            )
        return None
