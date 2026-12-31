"""Import vectors into the configured store from another store (#1505).

The explicit switch between stores (choice C: only the released sidecar
upgrades automatically). The source is opened read-only as a donor and never
modified; the destination is the configured store, filled by one full build
that copies every chunk the destination's own rows or the source hold and
embeds the rest, then publishes one generation. A dry run counts instead,
writing nothing. Each refusal says what is wrong, not which option or variable
of a caller fixes it: the caller adds that by its reason. It is logged once as
``embeddings_import_refused``.

The function builds the vault it imports into and closes it, because the
import writes the store on the caller's thread, not on the writer thread that
serializes the writes of a vault in use. The writer locks keep out another
process only.

Refusals that change nothing come first: a keyword index another process
writes, no provider, a destination kept in memory, the source being the
destination; then a built-in destination's writer lock (a running server) and
the source (identity, emptiness, damage). The keyword index is then brought up
to date with vectors deferred, so no vector store is opened, embedded into or
purged early; a vault that then holds no notes is refused, so a missing folder
never empties a store. Last the destination opens for writing, where a
PostgreSQL destination's lease refuses.

See ``docs/design/design.md`` § "The explicit import (#1505)".
"""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from markdown_vault_core.exceptions import (
    ConfigurationError,
    EmbeddingsNotConfiguredError,
    MarkdownMCPError,
    StoreBusyError,
    StoreOpenError,
)
from markdown_vault_core.indexing.donor import Donor, DonorRefused

if TYPE_CHECKING:
    from collections.abc import Iterator

    from markdown_vault_core.indexing.donor import DonorRefusal
    from markdown_vault_core.interfaces import EmbeddingStore, StoreBackend
    from markdown_vault_core.managers.embeddings import EmbeddingsManager
    from markdown_vault_core.providers import EmbeddingProvider
    from markdown_vault_core.scanner import ChunkStrategy
    from markdown_vault_core.vault import Vault
    from markdown_vault_core.vault_settings import VaultSettings

logger = logging.getLogger(__name__)

EmbeddingSourceKind = Literal["numpy", "sqlite", "postgres"]

EmbeddingImportRefusal = Literal[
    "no_provider",
    "in_memory",
    "same_store",
    "busy",
    "vault_empty",
    "no_source_path",
    "no_source_schema",
    "no_source_dsn",
    "source_not_configured",
    "source_empty",
    "identity_unknown",
    "identity_differs",
    "source_corrupt",
    "source_unavailable",
    "source_unsupported",
]


@dataclass(frozen=True)
class EmbeddingSource:
    """A store of embeddings to copy from; see :func:`import_embeddings`.

    Attributes:
        kind: What keeps the embeddings: ``"numpy"``, ``"sqlite"`` or
            ``"postgres"``, as in ``VaultSettings.embedding_store``.
        path: The base path of a numpy or SQLite source; ``None`` takes the
            configured one.
        schema: The schema of a PostgreSQL source; ``None`` takes the
            configured one.
        dsn: A PostgreSQL source's connection string; ``None`` takes the
            configured one, and a blank one is refused. It is left out of
            the ``repr``, since it may hold a password.
    """

    kind: EmbeddingSourceKind
    path: Path | None = None
    schema: str | None = None
    dsn: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class EmbeddingImportReport:
    """What an import did, or with *dry_run* would do.

    Attributes:
        source: ``<kind>:<location>``; never a connection string.
        destination: ``<kind>:<location>``; never a connection string.
        chunks: Every chunk of the vault.
        reused: Chunks copied (or, in a dry run, copyable).
        embedded: Inputs the provider embedded (or would embed).
        refused_rows: Source rows skipped for a broken vector.
        dry_run: Whether nothing was written.
        published: Whether the configured store was replaced.
        failed_batches: Batches the provider failed on. A store that was
            empty is filled without them (#649), and the next
            ``build_embeddings()`` embeds what is missing.
    """

    source: str
    destination: str
    chunks: int
    reused: int
    embedded: int
    refused_rows: int
    dry_run: bool
    published: bool
    failed_batches: int = 0


class _SourceUnreadable(MarkdownMCPError):
    """The source failed a read during the build; the build published nothing."""

    def __init__(self, exc: StoreOpenError) -> None:
        super().__init__(str(exc))
        self.cause = exc


class _SourceDonor(Donor):
    """The source as a donor whose failed read is told apart from the destination's."""

    def vectors_for(self, path: str) -> dict[str, Any]:
        """Return the source's vectors for *path*; see :meth:`Donor.vectors_for`.

        Raises:
            _SourceUnreadable: If the source can no longer be read.
        """
        try:
            return super().vectors_for(path)
        except StoreOpenError as exc:
            raise _SourceUnreadable(exc) from exc


class EmbeddingImportRefused(MarkdownMCPError):
    """An import of embeddings may not run; ``str(exc)`` says why.

    Attributes:
        reason: Which problem it is, for a caller to say what to do about it.
    """

    def __init__(self, message: str, *, reason: EmbeddingImportRefusal) -> None:
        super().__init__(message)
        self.reason: EmbeddingImportRefusal = reason


@dataclass(frozen=True)
class _Side:
    """One side of an import: how to open it and how to recognise it."""

    backend: Any
    location: Path | str
    key: tuple[str, ...]
    label: str


_DONOR_REFUSALS: dict[DonorRefusal, EmbeddingImportRefusal] = {
    "empty": "source_empty",
    "identity_unknown": "identity_unknown",
    "identity_differs": "identity_differs",
    "corrupt": "source_corrupt",
    "unavailable": "source_unavailable",
    "unsupported": "source_unsupported",
    "not_configured": "source_not_configured",
}


def import_embeddings(  # noqa: PLR0913, RUF100 -- what a Vault is built from
    source: EmbeddingSource,
    *,
    source_dir: Path,
    settings: VaultSettings,
    embedding_provider: EmbeddingProvider | None,
    chunk_strategy: str | ChunkStrategy = "heading",
    dry_run: bool = False,
) -> EmbeddingImportReport:
    """Copy the embeddings of another store into the one a vault is configured with.

    Every chunk whose text and embedding model are unchanged is copied, from
    the configured store's own rows or from *source*; the provider embeds
    only the rest. The result replaces the configured store in one step, so
    a repeated import embeds nothing. The source is only read.

    The function opens the vault itself and closes it again. Close every
    :class:`~markdown_vault_core.vault.Vault` of your own on the same files
    first: one in another process is refused as ``busy``, one in this
    process is not noticed.

    Args:
        source: The store to copy from.
        source_dir: The vault's folder.
        settings: The vault's settings. They name the store to fill, and what
            *source* leaves out.
        embedding_provider: The provider the vault embeds with. It stays the
            caller's to close.
        chunk_strategy: How the vault splits its notes. Pass what you pass
            to :class:`~markdown_vault_core.vault.Vault`: the import also
            brings the vault's index up to date.
        dry_run: Count what would be copied and embedded, and stop. It writes
            nothing, asks the provider for no embedding and works while
            another vault uses the files.

    Returns:
        What the import did, or with *dry_run* would do. Check ``published``:
        it is ``False`` when the provider embedded none of the chunks and
        none could be copied.

    Raises:
        EmbeddingImportRefused: When the import may not run. No embeddings
            were changed.
        EmbeddingsNotPublishedError: If the provider failed on some chunks
            while the configured store held embeddings: it keeps those.
        StoreOpenError: If the vault's index or its configured store cannot
            be opened for another reason.
        ConfigurationError: If *settings* cannot work.
    """
    from markdown_vault_core.vault import Vault

    try:
        vault = Vault(
            source_dir=source_dir,
            settings=_read_only(settings) if dry_run else settings,
            embedding_provider=embedding_provider,
            chunk_strategy=chunk_strategy,
        )
    except StoreBusyError as exc:
        raise _busy(f"{exc.backend}:{exc.location}") from None
    try:
        return _import(vault, settings, source, dry_run=dry_run)
    finally:
        vault.close()


def _read_only(settings: VaultSettings) -> VaultSettings:
    """Return *settings* for a dry run: nothing they lead to is written.

    The keyword index and its state are built in memory, and the configured
    store is opened read-only where *settings* put it, beside the index the
    copy no longer names.
    """
    scratch: VaultSettings = dataclasses.replace(
        settings,
        embeddings_path=settings.effective_embeddings_path(),
        index_path=None,
        state_path=None,
        owns_index_files=False,
    )
    return scratch


def _import(
    vault: Vault, settings: VaultSettings, source: EmbeddingSource, *, dry_run: bool
) -> EmbeddingImportReport:
    """Import into *vault*'s store, or count a dry run; see :func:`import_embeddings`.

    Args:
        vault: The vault of the configured store; for a dry run, one built
            from :func:`_read_only` settings.
        settings: The settings the caller gave.
        source: The store to import from.
        dry_run: Whether to count only.
    """
    manager: EmbeddingsManager = vault._index_mgr._embeddings
    destination = _destination(manager, settings)
    side = _source(settings, source)
    if side.key == destination.key:
        raise _refuse(
            "same_store",
            f"{side.label} is the configured store.",
        )
    logger.info(
        "embeddings_import_started source=%s destination=%s dry_run=%s",
        side.label,
        destination.label,
        dry_run,
    )
    if dry_run:
        return _preview(vault, manager, side, destination)
    try:
        with _destination_lock(destination), _donor(manager, side) as donor:
            with manager.vectors_deferred():
                vault.index.build_index()
                vault.index.reindex()
            _refuse_an_empty_vault(
                manager, root_empty=vault._index_mgr.vault_root_empty
            )
            try:
                outcome = manager.import_from(donor)
            except _SourceUnreadable as exc:
                raise _refuse(
                    "source_unavailable",
                    f"{side.label} cannot be read: {str(exc).rstrip('.')}. "
                    "Nothing was published.",
                ) from exc.cause
            refused_rows = donor.refused_rows
    except StoreBusyError:
        raise _busy(destination.label) from None
    logger.info(
        "embeddings_import_completed source=%s destination=%s chunks=%d reused=%d "
        "embedded=%d refused_rows=%d failed_batches=%d published=%s",
        side.label,
        destination.label,
        outcome.attempted,
        outcome.reused,
        outcome.embedded,
        refused_rows,
        outcome.failed_batches,
        outcome.published,
    )
    return EmbeddingImportReport(
        side.label,
        destination.label,
        outcome.attempted,
        outcome.reused,
        outcome.embedded,
        refused_rows,
        dry_run=False,
        published=outcome.published,
        failed_batches=outcome.failed_batches,
    )


def _refuse_an_empty_vault(
    manager: EmbeddingsManager, *, root_empty: bool = False
) -> None:
    """Refuse a vault with no notes: its build would empty the destination.

    A vault folder the keyword update found empty is refused even though the
    index still holds its notes: that pass was unavailable and kept them
    (#1791), and importing against them would hide an unmounted volume.
    """
    if root_empty or manager._fts.count_chunks() == 0:
        raise _refuse(
            "vault_empty",
            "the vault holds no notes to import vectors for, so the configured "
            "store was left as it is.",
        )


def _preview(
    vault: Vault, manager: EmbeddingsManager, side: _Side, destination: _Side
) -> EmbeddingImportReport:
    """Count a dry run against *vault*'s scratch keyword index."""
    with _donor(manager, side) as donor:
        vault.index.build_index()
        _refuse_an_empty_vault(manager)  # a scratch index: no chunks is the test
        preview = manager.preview_import(donor)
        refused_rows = donor.refused_rows
    logger.info(
        "embeddings_import_previewed source=%s chunks=%d reusable=%d to_embed=%d "
        "refused_rows=%d",
        side.label,
        preview.chunks,
        preview.reusable,
        preview.to_embed,
        refused_rows,
    )
    return EmbeddingImportReport(
        side.label,
        destination.label,
        preview.chunks,
        preview.reusable,
        preview.to_embed,
        refused_rows,
        dry_run=True,
        published=False,
    )


def _destination(manager: EmbeddingsManager, settings: VaultSettings) -> _Side:
    """Describe the configured store, refusing one an import cannot fill."""
    try:
        manager._require_vectors()
    except EmbeddingsNotConfiguredError:
        raise _refuse(
            "no_provider",
            "no embedding provider is configured, so there is nothing to import into.",
        ) from None
    slot = manager._slot
    if slot is None or slot.location is None:
        raise _refuse(
            "in_memory",
            "the configured store keeps vectors in memory only.",
        )
    name = slot.backend_name
    if name == "postgres":
        dsn = settings.embedding_postgres_dsn or ""
        key: tuple[str, ...] = ("postgres", *_server(dsn), str(slot.location))
    else:
        key = (name, _lock_key(slot.location))
    return _Side(None, slot.location, key, f"{name}:{slot.location}")


def _source(settings: VaultSettings, source: EmbeddingSource) -> _Side:
    """Resolve *source* to a backend and location, opening nothing."""
    if source.kind == "postgres":
        return _postgres_source(settings, source)
    base = source.path or settings.effective_embeddings_path()
    if base is None:
        raise _refuse(
            "no_source_path",
            f"no base path is known for the {source.kind} source.",
        )
    base = Path(base)
    if source.kind == "sqlite":
        from markdown_vault_core.stores.sqlite_vectors import SqliteVectorBackend

        return _Side(
            SqliteVectorBackend(),
            base,
            ("sqlite", _lock_key(base)),
            f"sqlite:{base}",
        )
    from markdown_vault_core.stores.numpy_sidecar import (
        NumpySidecarBackend,
        committed_json,
    )

    # The numpy store at this base once it committed, else the sidecar a
    # release or an edge build left there (#1505).
    if committed_json(base) is not None:
        return _Side(
            NumpySidecarBackend(),
            base,
            ("numpy", _lock_key(base)),
            f"numpy:{base}",
        )
    return _Side(
        NumpySidecarBackend(legacy_only=True),
        base,
        ("numpy-released", _lock_key(base)),
        f"numpy:{base}",
    )


def _postgres_source(settings: VaultSettings, source: EmbeddingSource) -> _Side:
    """Resolve a PostgreSQL source; no message quotes its DSN."""
    from markdown_vault_core.vault import _postgres_backend

    if source.dsn is not None and not source.dsn.strip():
        raise _refuse(
            "no_source_dsn", "the connection string of the postgres source is blank."
        )
    dsn = (
        source.dsn if source.dsn is not None else settings.embedding_postgres_dsn or ""
    )
    schema = (source.schema or settings.embedding_postgres_schema or "").strip()
    if not schema:
        raise _refuse("no_source_schema", "no schema is known for the postgres source.")
    try:
        from markdown_vault_core.vault_settings import VaultSettings

        fields = {
            f.name: getattr(settings, f.name) for f in dataclasses.fields(settings)
        }
        fields.update(
            embedding_store="postgres",
            embedding_search="streamed",
            embedding_postgres_dsn=dsn,
            embedding_postgres_schema=schema,
        )
        source_settings = VaultSettings(**fields)
        backend = _postgres_backend(source_settings)
    except ConfigurationError as exc:  # its message never quotes the DSN
        raise _refuse("source_not_configured", f"{exc}") from None
    return _Side(
        backend, schema, ("postgres", *_server(dsn), schema), f"postgres:{schema}"
    )


def _lock_key(base: Path | str) -> str:
    """Name a built-in store by its writer lock's path.

    The stores name their files with ``Path.with_suffix`` (#819), so ``emb``,
    ``emb.npy`` and ``emb.sqlite3`` are one base, as they are one lock.
    """
    return os.path.realpath(Path(base).with_suffix(".lock"))


def _server(dsn: str) -> tuple[str, str, str]:
    """Return the host, port and database *dsn* names, for comparing two DSNs."""
    try:
        from psycopg.conninfo import conninfo_to_dict

        parts = conninfo_to_dict(dsn)
    except Exception:
        return (dsn, "", "")
    return (
        str(parts.get("host") or ""),
        str(parts.get("port") or "5432"),
        str(parts.get("dbname") or ""),
    )


@contextlib.contextmanager
def _destination_lock(destination: _Side) -> Iterator[None]:
    """Hold a built-in destination's writer lock for the whole import.

    PostgreSQL's lease is taken when the destination opens for writing.

    Raises:
        StoreBusyError: If another process writes the destination.
    """
    if destination.key[0] == "postgres":
        yield
        return
    from markdown_vault_core.stores._writer_lock import hold_writer_lock

    share = hold_writer_lock(Path(destination.location), backend=destination.key[0])
    try:
        yield
    finally:
        share.release()


@contextlib.contextmanager
def _donor(manager: EmbeddingsManager, side: _Side) -> Iterator[Donor]:
    """Open *side* read-only as a donor, refusing one that may not donate."""
    if manager._slot is None:  # pragma: no cover - _destination() checked
        raise RuntimeError("No vector store slot without an embedding provider.")
    backend: StoreBackend[EmbeddingStore] = side.backend
    opened = _SourceDonor.open(
        backend,
        side.location,
        manager._slot.identity,
        builder=manager._embed_builder,
    )
    if isinstance(opened, DonorRefused):
        raise _refuse(_DONOR_REFUSALS[opened.reason], _donor_message(side, opened))
    try:
        yield opened
    finally:
        opened.close()


def _donor_message(side: _Side, refused: DonorRefused) -> str:
    """Say why a source may not donate."""
    reason: DonorRefusal = refused.reason
    if reason == "empty":
        return f"{side.label} holds no vectors; nothing to import."
    if reason == "identity_unknown":
        return (
            f"{side.label} records no embedding identity, so its vectors cannot be "
            "reused."
        )
    detail = str(refused.detail).rstrip(".")
    if reason == "identity_differs":
        return f"{side.label} holds vectors of another embedding model ({detail})."
    return f"{side.label} cannot be read: {detail}. No vectors were changed."


def _busy(label: str) -> EmbeddingImportRefused:
    """Refuse an import into files that another process is writing."""
    return _refuse("busy", f"{label} is being written by another process.")


def _refuse(reason: EmbeddingImportRefusal, message: str) -> EmbeddingImportRefused:
    """Log one refusal and return it for the caller to raise."""
    logger.warning("embeddings_import_refused reason=%s", reason)
    return EmbeddingImportRefused(message, reason=reason)
