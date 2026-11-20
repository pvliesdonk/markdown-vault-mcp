"""Index + scanner configuration (paths, frontmatter, exclusions)."""

from __future__ import annotations

import logging

# Imported at runtime (not under TYPE_CHECKING) so the frozen dataclass's field
# annotations stay resolvable if anything introspects them via get_type_hints.
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from markdown_vault_mcp.config_sections._helpers import opt_list
from markdown_vault_mcp.exceptions import ConfigurationError

logger = logging.getLogger(__name__)

# Deprecated variables already reported in this process: a CLI command can
# read the environment more than once (``_local_search`` then
# ``_build_vault``), and the operator needs the notice once.
_DEPRECATIONS_LOGGED: set[str] = set()

_SEQUENCE_FIELDS = (
    "indexed_frontmatter_fields",
    "required_frontmatter",
    "exclude_patterns",
    "searchable_frontmatter",
)


def read_exclude(raw: str | None) -> tuple[str, ...] | None:
    """Parse the deprecated ``EXCLUDE`` env value, logging its deprecation.

    ``MARKDOWN_VAULT_MCP_EXCLUDE`` is the old name of
    ``MARKDOWN_VAULT_MCP_INDEX_EXCLUDE`` (#2607). Called from
    ``ProjectConfig.from_env`` only, never from a ``__post_init__``; the
    warning is logged once per process, and only when the value parses to at
    least one pattern.

    Args:
        raw: The already-read ``EXCLUDE`` env value; ``None`` when unset.

    Returns:
        The parsed patterns, or ``None`` when unset or blank.
    """
    patterns = opt_list(raw)
    if patterns is not None and "EXCLUDE" not in _DEPRECATIONS_LOGGED:
        _DEPRECATIONS_LOGGED.add("EXCLUDE")
        # At the effective level when it is above WARNING, as the
        # FASTMCP_LOG_LEVEL notice does, so a stricter LOG_LEVEL still shows it.
        logger.log(
            max(logging.WARNING, logger.getEffectiveLevel()),
            "exclude_env_deprecated old=MARKDOWN_VAULT_MCP_EXCLUDE "
            "new=MARKDOWN_VAULT_MCP_INDEX_EXCLUDE patterns=%d",
            len(patterns),
        )
    return patterns


def store_default_search(store: str) -> str:
    """The search mode an embedding store gets when none is set (#1900).

    The SQLite and PostgreSQL stores stream their vectors, so the default
    store's memory does not grow with the vault; the numpy store, and any
    other, holds them in memory.

    Args:
        store: The embedding store's registry name.

    Returns:
        ``"streamed"`` for ``"sqlite"`` and ``"postgres"``, ``"resident"``
        for any other store.
    """
    return "streamed" if store in ("sqlite", "postgres") else "resident"


@dataclass(frozen=True)
class IndexingConfig:
    """SQLite/vector index paths and what gets scanned + indexed."""

    index_path: Path | None = None
    state_path: Path | None = None
    embeddings_path: Path | None = None
    embedding_store: str = "sqlite"
    embedding_search: str = ""
    embedding_search_workspace_mb: int = 1
    embedding_postgres_dsn: str | None = field(default=None, repr=False)
    embedding_postgres_schema: str | None = None
    embedding_postgres_pool_size: int = 4
    embedding_postgres_statement_timeout_s: float = 30.0
    indexed_frontmatter_fields: Sequence[str] | None = None
    required_frontmatter: Sequence[str] | None = None
    # INDEX_EXCLUDE (#2607): what the index, search, listings, embeddings and
    # graph leave out; exact-path tools still reach a matched file.
    exclude_patterns: Sequence[str] | None = None
    title_field: str = "title"
    searchable_frontmatter: Sequence[str] | None = None

    @property
    def vector_storage_configured(self) -> bool:
        """Whether configuration names somewhere to keep the vectors.

        ``EMBEDDINGS_PATH`` names files; ``EMBEDDING_STORE=postgres`` names a
        database (#1504). Without either, an on-disk index may still keep
        them beside itself, which callers that know the index path check.
        """
        return self.embeddings_path is not None or self.embedding_store == "postgres"

    def __post_init__(self) -> None:
        """Freeze the sequence fields into tuples for deep immutability (#639).

        The fields accept any ``Sequence[str]`` (e.g. a list from ``from_env``)
        but are stored as tuples so a caller cannot mutate the frozen config's
        contents after construction. A bare ``str``/``bytes`` is rejected: it is
        itself a ``Sequence[str]`` and would otherwise be silently split into
        individual characters.

        ``title_field`` is stripped and must be non-empty. An unset
        ``embedding_search`` becomes the store's own (#1900).

        Raises:
            ConfigurationError: If a sequence field is set to a ``str`` or
                ``bytes`` instead of a sequence of strings, or if
                ``title_field`` is empty/whitespace.
        """
        if not self.embedding_search:
            object.__setattr__(
                self, "embedding_search", store_default_search(self.embedding_store)
            )
        for name in _SEQUENCE_FIELDS:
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
        title = (self.title_field or "").strip()
        if not title:
            raise ConfigurationError("title_field must be a non-empty string")
        object.__setattr__(self, "title_field", title)
