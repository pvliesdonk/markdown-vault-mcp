"""The SQLite vector backend (#1497).

Rows live in their own SQLite database: one ``chunks`` row per vector (a
float32 BLOB and its metadata as a JSON object), one ``documents`` row per
document with its token, and a ``meta`` table holding the format version,
the identity and the generation. Reads are served from a resident snapshot
loaded at open (:mod:`._resident`), or, with ``search="streamed"``, from a
bounded batch scan of the tables in one read transaction per call
(:mod:`._streamed`, #1377); a store held in memory is always resident.

Each write is one ``BEGIN IMMEDIATE`` transaction that checks the token the
database holds, writes, and commits with ``synchronous=FULL``; only then is
the next snapshot installed. A published write is durable when it returns,
and a failed one leaves the database's rows and the reads as they were.
``checkpoint()`` only folds the WAL into the main file. What WAL with
``synchronous=FULL`` promises, and why the WAL-reset bug does not reach this
single-writer use, is recorded in
``docs/design/reference/sqlite-wal-durability.md``.

A store from :meth:`SqliteVectorBackend.open_fresh` reads nothing at its
location. Before its first write it moves aside a file that is not a vector
store, whose own rows do not decode, or whose pages are damaged, with its
``-wal`` and ``-shm``
(``<name>.corrupt-<UTC time>``, never deleted, #1505), whatever that
write's outcome; the write then empties a usable database inside its own
transaction, so a conflict or an interrupt keeps the old rows. Until then
a reader still opens them.

:meth:`SqliteVectorStore.verify` reads the whole database again from disk,
rows and pages, for damage that arrived after the open; a full rebuild runs
it before publishing into the store (#1881).

Reachable open outcomes: *unavailable* (a parent that is not a directory,
a refused open), *corrupt* (not a database, not a vector store, a vector
of the wrong length, metadata that is not an object, text that will not
decode as UTF-8, #1881), *unsupported schema*
(a ``format_version`` above :data:`FORMAT_VERSION`) and *incompatible
identity*. *Not configured* cannot happen: no location means in memory.
"""

from __future__ import annotations

import collections
import contextlib
import itertools
import json
import logging
import sqlite3
import weakref
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, TypeVar

from markdown_vault_core._fts_connection import SqliteConnectionRegistry
from markdown_vault_core.exceptions import (
    StoreCorruptError,
    StoreOpenError,
    StoreUnavailableError,
    StoreUnsupportedSchemaError,
)
from markdown_vault_core.stores._identity import (
    identity_from_mapping,
    identity_mapping,
    served_identity,
)
from markdown_vault_core.stores._legacy import report_unused_sidecar
from markdown_vault_core.stores._quarantine import move_aside
from markdown_vault_core.stores._resident import (
    NUMPY_AVAILABLE,
    ResidentStore,
    Snapshot,
    conflicts,
    fresh_snapshot,
    frozen,
    generation_snapshot,
    hollow_snapshot,
    numbered,
    row_metadata,
    row_vectors,
    unit_vector,
    with_document,
    without_document,
)
from markdown_vault_core.stores._streamed import (
    DEFAULT_WORKSPACE_BYTES,
    batches,
    blob_matrix,
    folder_params,
    rows_per_batch,
    scan,
)
from markdown_vault_core.stores._writer_lock import (
    WriterLock,
    hold_writer_lock,
    release_from_finalizer,
)
from markdown_vault_core.stores.registry import register_backend
from markdown_vault_core.types import (
    ANY_TOKEN,
    EmbeddingIdentity,
    StoreResources,
    VectorRow,
)
from markdown_vault_core.utils.fs import file_bytes, is_directory, path_exists

with contextlib.suppress(ImportError):  # numpy is the embeddings extra
    import numpy as np

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from datetime import datetime

    from markdown_vault_core.types import (
        DocumentRows,
        ExpectedToken,
        PublicationOutcome,
        RevisionToken,
        StoreFamily,
    )

logger = logging.getLogger(__name__)

#: The on-disk layout this code writes and the highest it reads.
FORMAT_VERSION = 1

_BACKEND_NAME = "sqlite"
_SUFFIX = ".sqlite3"
_MEMORY = ":memory:"
_TABLES = frozenset({"meta", "documents", "chunks"})
_SELECT_TOKENS = "SELECT path, token FROM documents"
_CORRUPT_ERRORNAMES = frozenset({"SQLITE_NOTADB", "SQLITE_CORRUPT"})

#: How Python's sqlite3 reports a text cell that is not UTF-8. It carries no
#: SQLite error name: the bytes read, but damaged pages left them unreadable
#: as the text the store wrote (#1881).
_UNDECODABLE = "Could not decode to UTF-8"

_SCHEMA = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE documents (path TEXT PRIMARY KEY, token TEXT)",
    "CREATE TABLE chunks ("
    " id INTEGER PRIMARY KEY,"
    " path TEXT NOT NULL REFERENCES documents(path) ON DELETE CASCADE,"
    " ordinal INTEGER NOT NULL,"
    " folder TEXT NOT NULL,"
    " vector BLOB NOT NULL,"
    " metadata TEXT NOT NULL,"
    " UNIQUE (path, ordinal))",
)
_UPSERT_DOCUMENT = (
    "INSERT INTO documents(path, token) VALUES (?, ?) "
    "ON CONFLICT(path) DO UPDATE SET token = excluded.token"
)
_INSERT_CHUNK = (
    "INSERT INTO chunks(path, ordinal, folder, vector, metadata) VALUES (?, ?, ?, ?, ?)"
)
_UPSERT_META = (
    "INSERT INTO meta(key, value) VALUES (?, ?) "
    "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
)

SearchMode = Literal["resident", "streamed"]
_SEARCH_MODES: tuple[str, ...] = ("resident", "streamed")

# Streamed reads (#1377): constant statements, optional conditions as
# "? IS NULL OR ...", so no SQL is ever built from values.
_SCAN = (
    "SELECT id, vector, CASE WHEN ? THEN metadata END FROM chunks"
    " WHERE (? IS NULL OR folder = ? OR substr(folder, 1, ?) = ?)"
    " AND (? IS NULL OR path != ?)"
)
_ANY_ROW = "SELECT 1 FROM chunks LIMIT 1"
_COUNT_CHUNKS = "SELECT COUNT(*) FROM chunks"
_ROW_METADATA = "SELECT metadata FROM chunks WHERE id = ?"
_DOCUMENT_ROWS = "SELECT vector, metadata FROM chunks WHERE path = ? ORDER BY ordinal"
_HOLDS_DOCUMENT = "SELECT 1 FROM documents WHERE path = ?"
_DOCUMENT_VECTORS = "SELECT vector FROM chunks WHERE path = ?"
_STATE = "SELECT key, value FROM meta WHERE key IN ('identity', 'generation')"

_T = TypeVar("_T")


@dataclass(frozen=True)
class _Mode:
    """How a file-backed store serves reads (#1377)."""

    streamed: bool = False
    workspace_bytes: int = DEFAULT_WORKSPACE_BYTES


_RESIDENT = _Mode()


@dataclass(frozen=True)
class _Scan:
    """One streamed query: what to score against and what to keep."""

    query: Any  # the query vector; a unit float32 vector once resolved
    limit: int
    folder: str | None = None
    exclude: str | None = None
    predicate: Callable[[dict[str, Any]], bool] | None = None

    def around(self, query: Any, exclude: str | None = None) -> _Scan:
        """Return this request scoring against the unit *query*, without *exclude*."""
        return _Scan(query, self.limit, self.folder, exclude, self.predicate)


def _require_numpy() -> None:
    if not NUMPY_AVAILABLE:  # pragma: no cover - exercised only without the extra
        raise ImportError(
            "SqliteVectorBackend requires 'numpy'. "
            "Install it with: pip install 'markdown-vault-mcp[embeddings]'"
        )


def _db_file(location: Path | str) -> Path:
    return Path(location).with_suffix(_SUFFIX)


def _outcome(kind: type[StoreOpenError], message: str, where: str) -> StoreOpenError:
    return kind(message, backend=_BACKEND_NAME, location=where)


def _classified(
    exc: sqlite3.Error, where: str, action: str = "opened"
) -> StoreOpenError:
    """Return the outcome a SQLite error stands for on open, read or write.

    Damage is corrupt: a file SQLite does not recognise, pages it reports
    corrupt, or a text cell that no longer decodes. Anything else, such as a
    refused permission or an I/O error, is unavailable.
    """
    name = getattr(exc, "sqlite_errorname", "")
    # First: the decode message quotes the cell, which may say anything.
    if str(exc).startswith(_UNDECODABLE):
        return _outcome(
            StoreCorruptError,
            f"Vector store at {where} holds text that will not decode: {exc}",
            where,
        )
    if name in _CORRUPT_ERRORNAMES or "not a database" in str(exc):
        return _outcome(
            StoreCorruptError,
            f"Vector store at {where} is not a SQLite database: {exc}",
            where,
        )
    return _outcome(
        StoreUnavailableError,
        f"Vector store at {where} cannot be {action}: {exc}",
        where,
    )


def _registry(path: Path | None, *, read_only: bool) -> SqliteConnectionRegistry:
    return SqliteConnectionRegistry(
        path if path is not None else _MEMORY,
        owner_name="SqliteVectorStore",
        read_only=read_only,
        synchronous="FULL",
        autocommit=True,
        memory_prefix="vectors",
    )


def _tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {str(row[0]) for row in rows}


def _prepare_writable(conn: sqlite3.Connection) -> None:
    """Put a new or vector-store database in WAL mode; give a new one the schema.

    A database holding other tables is left as it is: the load refuses it,
    and a writable open must not change someone else's journal mode first.
    """
    tables = _tables(conn)
    if tables and not _TABLES.issubset(tables):
        return
    conn.execute("PRAGMA journal_mode = WAL")
    if tables:
        return  # already a vector store: nothing to create, no write lock taken
    conn.execute("BEGIN IMMEDIATE")
    try:
        for statement in _SCHEMA:
            conn.execute(statement)
        conn.execute(_UPSERT_META, ("format_version", str(FORMAT_VERSION)))
        conn.execute("COMMIT")
    except BaseException:
        with contextlib.suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        raise


def _prepare_nothing(_conn: sqlite3.Connection) -> None:
    """A read-only connection changes nothing."""


def _memory_probe(registry: SqliteConnectionRegistry) -> Callable[[], None]:
    def probe() -> None:
        other = registry.connect()
        try:
            other.execute("SELECT 1 FROM meta LIMIT 1")
        finally:
            other.close()

    return probe


def _count(raw: str, key: str, where: str) -> int:
    if not (raw.isascii() and raw.isdigit()):
        raise _outcome(
            StoreCorruptError,
            f"Vector store at {where} has a malformed {key}: {raw!r}.",
            where,
        )
    return int(raw)


def _format_meta(conn: sqlite3.Connection, where: str) -> dict[str, str] | None:
    """Return the ``meta`` table, or ``None`` for a database with no tables.

    Raises:
        StoreCorruptError: If the database holds other tables, or a malformed
            format version.
        StoreUnsupportedSchemaError: If its format is newer.
    """
    tables = _tables(conn)
    if not tables:
        return None
    if not _TABLES.issubset(tables):
        raise _outcome(
            StoreCorruptError,
            f"Vector store at {where} is a SQLite database without the vector "
            f"store tables.",
            where,
        )
    meta = {str(k): str(v) for k, v in conn.execute("SELECT key, value FROM meta")}
    version = _count(meta.get("format_version", ""), "format_version", where)
    if version > FORMAT_VERSION:
        raise _outcome(
            StoreUnsupportedSchemaError,
            f"Vector store at {where} has format_version {version}; "
            f"this version reads up to {FORMAT_VERSION}.",
            where,
        )
    return meta


def _identity_json(identity: EmbeddingIdentity) -> str:
    return json.dumps(identity_mapping(identity))


def _stored_identity(raw: str | None, where: str) -> EmbeddingIdentity | None:
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise _outcome(
            StoreCorruptError,
            f"Vector store at {where} has a malformed identity: {exc}",
            where,
        ) from exc
    return identity_from_mapping(data, backend=_BACKEND_NAME, where=where)


def _served_identity(
    stored: EmbeddingIdentity, wanted: EmbeddingIdentity, where: str
) -> EmbeddingIdentity:
    """Return the identity to serve, refusing another embedding space (``_identity``)."""
    return served_identity(stored, wanted, backend=_BACKEND_NAME, where=where)


def _metadata_object(raw: object, where: str) -> dict[str, Any]:
    try:
        value = json.loads(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise _outcome(
            StoreCorruptError,
            f"Vector store at {where} has unreadable row metadata: {exc}",
            where,
        ) from exc
    if not isinstance(value, dict):
        raise _outcome(
            StoreCorruptError,
            f"Vector store at {where} has row metadata that is not an object.",
            where,
        )
    return value


def _checked_blob(blob: object, width: int, where: str) -> bytes:
    """Return *blob* if it is a vector of *width* bytes.

    Raises:
        StoreCorruptError: If it is not.
    """
    if not isinstance(blob, bytes) or len(blob) != width:
        size = len(blob) if isinstance(blob, bytes) else 0
        raise _outcome(
            StoreCorruptError,
            f"Vector store at {where} holds a vector of {size} bytes, not {width}.",
            where,
        )
    return blob


def _validated_rows(
    conn: sqlite3.Connection, dimension: int, where: str
) -> Iterator[tuple[bytes, dict[str, Any]]]:
    """Yield every chunk's vector and metadata, in storage order, refusing bad ones."""
    width = dimension * 4
    cursor = conn.execute("SELECT vector, metadata FROM chunks ORDER BY path, ordinal")
    for blob, raw in cursor:
        yield _checked_blob(blob, width, where), _metadata_object(raw, where)


def _loaded_rows(
    conn: sqlite3.Connection, dimension: int, where: str
) -> tuple[Any, tuple[dict[str, Any], ...]]:
    """Read every chunk into one float32 matrix and its metadata, in storage order."""
    count = int(conn.execute(_COUNT_CHUNKS).fetchone()[0])
    matrix = np.empty((count, dimension), dtype=np.float32)
    rows: list[dict[str, Any]] = []
    for i, (blob, meta) in enumerate(_validated_rows(conn, dimension, where)):
        matrix[i] = np.frombuffer(blob, dtype="<f4")
        rows.append(meta)
    return matrix, tuple(rows)


def _load(
    conn: sqlite3.Connection,
    identity: EmbeddingIdentity,
    where: str,
    *,
    resident: bool = True,
) -> Snapshot:
    """Read the stored state in one read transaction.

    A streamed store (*resident* false) checks every row the same way but
    keeps none: its snapshot carries the identity and generation only.
    """
    conn.execute("BEGIN")
    try:
        meta = _format_meta(conn, where)
        stored = _stored_identity(meta.get("identity"), where) if meta else None
        if stored is None:
            if (
                meta is not None
                and conn.execute("SELECT 1 FROM documents LIMIT 1").fetchone()
            ):
                raise _outcome(
                    StoreCorruptError,
                    f"Vector store at {where} holds documents but no identity.",
                    where,
                )
            return fresh_snapshot(identity)
        served = _served_identity(stored, identity, where)
        generation = _count(meta.get("generation", "0"), "generation", where)  # type: ignore[union-attr]
        if not resident:
            collections.deque(_validated_rows(conn, served.dimension, where), maxlen=0)
            return hollow_snapshot(served, generation)
        matrix, rows = _loaded_rows(conn, served.dimension, where)
        tokens: dict[str, RevisionToken | None] = {
            str(path): token for path, token in conn.execute(_SELECT_TOKENS)
        }
    finally:
        with contextlib.suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
    return Snapshot(served, generation, frozen(matrix), rows, MappingProxyType(tokens))


def _chunk_rows(
    path: str, metadata: Sequence[dict[str, Any]], vectors: Any
) -> list[tuple[Any, ...]]:
    """Return the ``chunks`` rows for one document.

    Raises:
        ValueError: If row metadata cannot be stored as JSON.
    """
    try:
        return [
            (
                path,
                ordinal,
                str(meta.get("folder") or ""),
                np.ascontiguousarray(vector, dtype="<f4").tobytes(),
                json.dumps(meta, ensure_ascii=False),
            )
            for ordinal, (meta, vector) in enumerate(
                zip(metadata, vectors, strict=True)
            )
        ]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Row metadata of {path} cannot be stored: {exc}") from exc


def _generation_chunks(snap: Snapshot) -> Iterator[tuple[Any, ...]]:
    """Yield the ``chunks`` rows of *snap*, document by document, in its order.

    A generation's rows are contiguous per document and each names its
    document's path, so the runs of one path are the documents.

    Raises:
        ValueError: If row metadata cannot be stored as JSON.
    """
    at = 0
    for path, run in itertools.groupby(snap.rows, key=lambda row: row["path"]):
        metadata = list(run)
        yield from _chunk_rows(path, metadata, snap.matrix[at : at + len(metadata)])
        at += len(metadata)


def _clear_rows(conn: sqlite3.Connection) -> None:
    """Delete every chunk and document row, leaving the store's metadata."""
    conn.execute("DELETE FROM chunks")
    conn.execute("DELETE FROM documents")


def _stream_generation(
    conn: sqlite3.Connection, documents: Iterable[DocumentRows], dimension: int
) -> int:
    """Replace every row with *documents*, checking each as it arrives (#1938).

    Holds one document's rows and the set of paths seen, never the whole
    generation; the caller's transaction makes the result all or nothing.

    Returns:
        The number of chunk rows written.

    Raises:
        ValueError: If a path appears twice, or a row is of another
            dimension, not finite, or its metadata cannot be stored.
    """
    _clear_rows(conn)
    seen: set[str] = set()
    written = 0
    for document in documents:
        if document.path in seen:
            raise ValueError(f"publish_generation got {document.path} twice.")
        seen.add(document.path)
        vectors = row_vectors(document.rows, dimension)
        chunks = _chunk_rows(document.path, row_metadata(document), vectors)
        conn.execute(_UPSERT_DOCUMENT, (document.path, document.token))
        conn.executemany(_INSERT_CHUNK, chunks)
        written += len(chunks)
    return written


def _token_conflicts(
    conn: sqlite3.Connection, path: str, expected: ExpectedToken
) -> bool:
    """Whether the token the database holds for *path* is not *expected*."""
    if expected is ANY_TOKEN:
        return False
    row = conn.execute("SELECT token FROM documents WHERE path = ?", (path,)).fetchone()
    return (row[0] if row is not None else None) != expected


def _empty(conn: sqlite3.Connection) -> None:
    _clear_rows(conn)
    conn.execute("DELETE FROM meta WHERE key IN ('identity', 'generation')")


def _write_meta(
    conn: sqlite3.Connection, identity: EmbeddingIdentity, generation: int
) -> None:
    """Record the identity and generation: the last statement before a commit."""
    conn.executemany(
        _UPSERT_META,
        [("identity", _identity_json(identity)), ("generation", str(generation))],
    )


def _check_pages(conn: sqlite3.Connection, where: str) -> None:
    """Refuse a database whose pages SQLite's ``quick_check`` finds damaged.

    Raises:
        StoreCorruptError: If the check reports anything but ``ok``.
    """
    verdict = str(conn.execute("PRAGMA quick_check").fetchone()[0])
    if verdict != "ok":
        raise _outcome(
            StoreCorruptError,
            f"Vector store at {where} has damaged pages: {verdict}",
            where,
        )


def _replace_if_unusable(path: Path) -> None:
    """Move *path* (and its WAL files) aside unless it is a vector store to empty.

    A store whose own tables read but whose pages are damaged is unusable
    too: emptying it in place would fail on those pages. Its files are
    renamed with a ``.corrupt-<time>`` suffix, never deleted (#1505).

    Raises:
        StoreUnsupportedSchemaError: If it is a vector store of a newer format.
        StoreUnavailableError: If it cannot be read or moved aside.
    """
    where = str(path)
    probe = _registry(path, read_only=True)
    try:
        conn = probe.conn()
        _format_meta(conn, where)
        _check_pages(conn, where)
        return
    except StoreCorruptError:
        pass
    except sqlite3.DatabaseError as exc:
        outcome = _classified(exc, where)
        if not isinstance(outcome, StoreCorruptError):
            raise outcome from exc
    finally:
        probe.close()
    move_aside(
        (path, Path(f"{path}-wal"), Path(f"{path}-shm")),
        backend=_BACKEND_NAME,
        location=str(path.with_suffix("")),
        reason="unusable",
    )


def _create(path: Path, *, replace_unusable: bool) -> SqliteConnectionRegistry:
    """Open *path* for writing, creating its directory, file and schema.

    Raises:
        StoreUnavailableError: If the directory cannot be created, or an
            unusable file there cannot be checked or moved aside.
        StoreUnsupportedSchemaError: If the file there is a vector store of
            a newer format.
        sqlite3.Error: If the database cannot be opened.
    """
    where = str(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if replace_unusable and path_exists(path):
            _replace_if_unusable(path)
    except OSError as exc:
        raise _outcome(
            StoreUnavailableError,
            f"Vector store at {where} cannot be created: {exc}",
            where,
        ) from exc
    registry = _registry(path, read_only=False)
    registry.open_primary(_prepare_writable, _memory_probe(registry))
    return registry


def stored_chunk_count(location: Path | str) -> int:
    """Count the chunks the database at *location* holds, opening no store.

    For ``embeddings_status`` before the vault has opened its store.

    Args:
        location: The store's base path.

    Returns:
        The number of chunk rows; 0 when there is no database or no tables.

    Raises:
        sqlite3.Error: If the database cannot be read.
    """
    path = _db_file(location)
    if not path_exists(path):
        return 0
    registry = _registry(path, read_only=True)
    try:
        conn = registry.conn()
        if "chunks" not in _tables(conn):
            return 0
        return int(conn.execute(_COUNT_CHUNKS).fetchone()[0])
    finally:
        registry.close()


def _live_state(conn: sqlite3.Connection, snap: Snapshot, where: str) -> Snapshot:
    """Return the identity and generation the database holds now, as a snapshot.

    Another process may have published since this store opened; a read
    must score the rows it reads with their own identity, or refuse them.

    Raises:
        StoreIncompatibleError: If the database now holds another identity.
        StoreCorruptError: If the identity or generation is malformed.
    """
    meta = {str(k): str(v) for k, v in conn.execute(_STATE)}
    stored = _stored_identity(meta.get("identity"), where)
    if stored is None:
        return snap
    served = _served_identity(stored, snap.identity, where)
    generation = _count(meta.get("generation", "0"), "generation", where)
    return hollow_snapshot(served, generation)


def _row_count(conn: sqlite3.Connection, _snap: Snapshot) -> int:
    return int(conn.execute(_COUNT_CHUNKS).fetchone()[0])


def _stored_tokens(
    conn: sqlite3.Connection, _snap: Snapshot
) -> dict[str, RevisionToken | None]:
    return {str(p): t for p, t in conn.execute(_SELECT_TOKENS)}


def _document_rows(
    conn: sqlite3.Connection, path: str, dimension: int, where: str
) -> list[VectorRow]:
    """Return *path*'s rows from the database, vectors as stored (normalised)."""
    return [
        VectorRow(
            vector=np.frombuffer(
                _checked_blob(blob, dimension * 4, where), dtype="<f4"
            ).tolist(),
            metadata=_metadata_object(raw, where),
        )
        for blob, raw in conn.execute(_DOCUMENT_ROWS, (path,))
    ]


def _document_mean(
    conn: sqlite3.Connection, path: str, dimension: int, batch_rows: int, where: str
) -> Any | None:
    """Return the mean of *path*'s vectors, read a batch at a time; ``None`` if none.

    Raises:
        StoreCorruptError: If a vector is of the wrong width.
    """
    width = dimension * 4
    total = np.zeros(dimension, dtype=np.float64)
    count = 0
    for batch in batches(conn.execute(_DOCUMENT_VECTORS, (path,)), batch_rows):
        blobs = [_checked_blob(row[0], width, where) for row in batch]
        total += blob_matrix(blobs, dimension).sum(axis=0, dtype=np.float64)
        count += len(blobs)
    return (total / count).astype(np.float32) if count else None


def _query_unit(vector: Sequence[float], dimension: int) -> Any:
    """Return *vector* as a unit float32 query, refusing another dimension.

    Raises:
        ValueError: If it is not of *dimension*.
    """
    query = np.asarray(vector, dtype=np.float32)
    if query.shape != (dimension,):
        raise ValueError(
            f"Query dimension mismatch: the store holds dimension {dimension}, "
            f"the query has {query.shape[-1]}."
        )
    return unit_vector(query)


def _streamed_rows(
    conn: sqlite3.Connection, request: _Scan, batch_rows: int, where: str
) -> list[dict[str, Any]]:
    """Run *request* over the chunks; return the winners' metadata with scores."""
    wanted = request.predicate
    cursor = conn.execute(
        _SCAN,
        (
            wanted is not None,
            *folder_params(request.folder),
            request.exclude,
            request.exclude,
        ),
    )
    keep = (
        None if wanted is None else lambda row: wanted(_metadata_object(row[2], where))
    )
    width = len(request.query) * 4
    winners = scan(
        batches(cursor, batch_rows, keep),
        request.query,
        limit=request.limit,
        check_blob=lambda blob: _checked_blob(blob, width, where),
    )
    return [
        {
            **_metadata_object(
                conn.execute(_ROW_METADATA, (rowid,)).fetchone()[0], where
            ),
            "score": score,
        }
        for rowid, score in winners
    ]


class SqliteVectorStore(ResidentStore):
    """A vector store kept in its own SQLite database.

    Reads are served from memory, or streamed from the database (#1377).
    Construct through :class:`SqliteVectorBackend`.
    """

    def __init__(
        self,
        snapshot: Snapshot,
        *,
        path: Path | None,
        read_only: bool,
        registry: SqliteConnectionRegistry | None,
        reset_pending: bool = False,
        mode: _Mode = _RESIDENT,
        writer_lock: WriterLock | None = None,
    ) -> None:
        super().__init__(snapshot, read_only=read_only)
        # This writer's share of {base}.lock, released at close (#1505), or
        # when the store is collected unclosed: it can write nothing then.
        self._writer_lock = writer_lock
        if writer_lock is not None:
            weakref.finalize(self, release_from_finalizer, writer_lock)
        self._path = path
        self._registry = registry
        self._reset_pending = reset_pending
        self._streamed = mode.streamed
        self._workspace_bytes = mode.workspace_bytes

    @property
    def _where(self) -> str:
        return str(self._path) if self._path is not None else _MEMORY

    def _reading(
        self, read: Callable[[sqlite3.Connection, Snapshot], _T], empty: _T
    ) -> _T:
        """Run *read* in one read transaction; *empty* when there is nothing to read.

        Before the database exists, and until a fresh store's first write
        commits, the store is empty whatever the file holds. *read* gets the
        identity and generation the database holds at this transaction.

        Raises:
            RuntimeError: If the store is closed.
            StoreIncompatibleError: If another process has since published
                another identity.
            StoreCorruptError: If the database or a row is damaged.
            StoreUnavailableError: If the database cannot be read.
        """
        snap = self._current()
        registry = self._registry
        if registry is None or self._reset_pending:
            return empty
        try:
            conn = registry.conn()
            conn.execute("BEGIN")
            try:
                return read(conn, _live_state(conn, snap, self._where))
            finally:
                with contextlib.suppress(sqlite3.Error):
                    conn.execute("ROLLBACK")
        except sqlite3.Error as exc:
            if self._closed:
                raise RuntimeError("The vector store is closed.") from exc
            raise _classified(exc, self._where, "read") from exc

    def _streamed_search(
        self, request: _Scan, path: str | None = None
    ) -> list[dict[str, Any]]:
        """Scan for *request*; around the mean of *path*'s rows when given."""

        def read(conn: sqlite3.Connection, snap: Snapshot) -> list[dict[str, Any]]:
            if conn.execute(_ANY_ROW).fetchone() is None:
                return []
            dimension = snap.identity.dimension
            batch_rows = rows_per_batch(self._workspace_bytes, dimension)
            if path is not None:
                mean = _document_mean(conn, path, dimension, batch_rows, self._where)
                if mean is None:
                    return []
                todo = request.around(unit_vector(mean), exclude=path)
            else:
                todo = request.around(_query_unit(request.query, dimension))
            return _streamed_rows(conn, todo, batch_rows, self._where)

        return self._reading(read, [])

    @property
    def generation(self) -> int:
        """Bumped by each ``publish_generation``, whichever process published.

        Raises:
            RuntimeError: If the store is closed.
            StoreIncompatibleError: If a streamed read finds another identity
                published since open.
            StoreCorruptError: If a streamed read finds the database damaged.
            StoreUnavailableError: If a streamed read cannot read the database.
        """
        if not self._streamed:
            return super().generation
        return self._reading(
            lambda _conn, snap: snap.generation, self._current().generation
        )

    @property
    def count(self) -> int:
        """The number of stored rows.

        Raises:
            RuntimeError: If the store is closed.
            StoreIncompatibleError: If a streamed read finds another identity
                published since open.
            StoreCorruptError: If a streamed read finds the database damaged.
            StoreUnavailableError: If a streamed read cannot read the database.
        """
        return self._reading(_row_count, 0) if self._streamed else super().count

    def verify(self) -> None:
        """Read the whole database again from disk to find damage (#1881).

        The open reads every chunk row but not every page, and a streamed
        store keeps none resident, so damage can arrive after the open.
        This repeats the open's row checks, reads every document row (which
        a streamed open skips), and runs SQLite's ``quick_check``. It reads
        through a connection of its own, because the store's connection may
        still hold clean copies of pages that are damaged on disk. It costs
        a full read; a rebuild runs it before publishing into the store.

        Raises:
            RuntimeError: If the store is closed.
            StoreCorruptError: If a page or a row is damaged.
            StoreUnavailableError: If the database cannot be read.
        """
        if self._closed:
            raise RuntimeError("The vector store is closed.")
        if self._path is None or self._registry is None or self._reset_pending:
            return  # nothing on disk is this store's yet
        dimension = self._current().identity.dimension
        probe = _registry(self._path, read_only=True)
        try:
            conn = probe.conn()
            conn.execute("BEGIN")
            _check_pages(conn, self._where)
            rows = _validated_rows(conn, dimension, self._where)
            collections.deque(rows, maxlen=0)
            collections.deque(conn.execute(_SELECT_TOKENS), maxlen=0)
        except sqlite3.Error as exc:
            raise _classified(exc, self._where, "read") from exc
        finally:
            probe.close()

    def tokens(self) -> dict[str, RevisionToken | None]:
        """Return each stored document's token; ``None`` when unknown.

        Raises:
            RuntimeError: If the store is closed.
            StoreIncompatibleError: If a streamed read finds another identity
                published since open.
            StoreCorruptError: If a streamed read finds the database damaged.
            StoreUnavailableError: If a streamed read cannot read the database.
        """
        return self._reading(_stored_tokens, {}) if self._streamed else super().tokens()

    def rows_for(self, path: str) -> list[VectorRow]:
        """Return *path*'s rows, vectors normalised, in storage order.

        Raises:
            RuntimeError: If the store is closed.
            StoreIncompatibleError: If a streamed read finds another identity
                published since open.
            StoreCorruptError: If a streamed read finds the database damaged.
            StoreUnavailableError: If a streamed read cannot read the database.
        """
        if not self._streamed:
            return super().rows_for(path)
        return self._reading(
            lambda conn, snap: _document_rows(
                conn, path, snap.identity.dimension, self._where
            ),
            [],
        )

    def search(
        self,
        vector: Sequence[float],
        *,
        limit: int = 10,
        predicate: Callable[[dict[str, Any]], bool] | None = None,
        folder: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return the rows nearest *vector*; see :class:`~markdown_vault_core.interfaces.VectorReader`.

        Raises:
            ValueError: If *vector* is not of the store's dimension.
            RuntimeError: If the store is closed.
            StoreIncompatibleError: If a streamed read finds another identity
                published since open.
            StoreCorruptError: If a streamed read meets a damaged row.
            StoreUnavailableError: If a streamed read cannot read the database.
        """
        if not self._streamed:
            return super().search(
                vector, limit=limit, predicate=predicate, folder=folder
            )
        if limit <= 0:
            self._current()
            return []
        return self._streamed_search(
            _Scan(vector, limit, folder=folder, predicate=predicate)
        )

    def similar_to_document(
        self,
        path: str,
        *,
        limit: int = 10,
        predicate: Callable[[dict[str, Any]], bool] | None = None,
        folder: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return the rows nearest the mean of *path*'s rows, excluding *path*.

        Raises:
            RuntimeError: If the store is closed.
            StoreIncompatibleError: If a streamed read finds another identity
                published since open.
            StoreCorruptError: If a streamed read meets a damaged row.
            StoreUnavailableError: If a streamed read cannot read the database.
        """
        if not self._streamed:
            return super().similar_to_document(
                path, limit=limit, predicate=predicate, folder=folder
            )
        if limit <= 0:
            self._current()
            return []
        return self._streamed_search(
            _Scan(None, limit, folder=folder, predicate=predicate), path
        )

    def resources(self) -> StoreResources:
        """Return the search mode, workspace and measured sizes (#1377).

        Raises:
            RuntimeError: If the store is closed.
            OSError: If a stat of the database files is refused.
        """
        snap = self._current()
        stored = None
        if self._path is not None:
            wal, shm = Path(f"{self._path}-wal"), Path(f"{self._path}-shm")
            stored = sum(file_bytes(p) for p in (self._path, wal, shm))
        return StoreResources(
            search_mode="streamed" if self._streamed else "resident",
            search_workspace_bytes=self._workspace_bytes if self._streamed else None,
            stored_bytes=stored,
            resident_vector_bytes=int(snap.matrix.nbytes),
        )

    def _holds(self, path: str) -> bool:
        """Whether the database holds a document row for *path*."""
        return self._reading(
            lambda conn, _snap: (
                conn.execute(_HOLDS_DOCUMENT, (path,)).fetchone() is not None
            ),
            False,
        )

    def _connection(self) -> sqlite3.Connection:
        if self._registry is None:
            if self._path is None:  # pragma: no cover - memory opens at once
                raise RuntimeError("An in-memory vector store has no database.")
            self._registry = _create(self._path, replace_unusable=self._reset_pending)
        return self._registry.conn()

    def _commit(
        self, op: str, work: Callable[[sqlite3.Connection], PublicationOutcome]
    ) -> PublicationOutcome:
        """Run *work* in one write transaction; commit unless it reports a conflict.

        Raises:
            StoreUnavailableError: If the first write cannot create the
                database; nothing was written.
            StoreCorruptError: If SQLite reports damaged pages; nothing was written.
            sqlite3.Error: If another transaction error occurs; nothing was written.
        """
        try:
            conn = self._connection()
            conn.execute("BEGIN IMMEDIATE")
            try:
                if self._reset_pending:
                    _empty(conn)
                outcome = work(conn)
                conn.execute("ROLLBACK" if outcome == "conflict" else "COMMIT")
            except BaseException:
                with contextlib.suppress(sqlite3.Error):
                    conn.execute("ROLLBACK")
                raise
        except (sqlite3.Error, StoreUnavailableError) as exc:
            logger.warning(
                "sqlite_vector_store_write_failed path=%s op=%s err=%s",
                self._where,
                op,
                exc,
            )
            if isinstance(exc, sqlite3.Error):
                classified = _classified(exc, self._where, "written")
                if isinstance(classified, StoreCorruptError):
                    raise classified from exc
            raise
        if outcome != "conflict":
            self._reset_pending = False
        return outcome

    def replace_document(
        self, document: DocumentRows, *, expected_token: ExpectedToken
    ) -> PublicationOutcome:
        """Replace ``document.path``'s rows, durably; see :class:`~markdown_vault_core.interfaces.VectorPublisher`.

        Raises:
            ReadOnlyError: If the store was opened read-only.
            ValueError: If a row is of another dimension or not finite, or its
                metadata cannot be stored as JSON.
            StoreUnavailableError: If the first write cannot create the
                database; nothing changed.
            StoreCorruptError: If SQLite reports damaged pages; nothing changed.
            sqlite3.Error: If another write error occurs; nothing changed.
        """
        with self._lock:
            snap = self._writable()
            vectors = row_vectors(document.rows, snap.identity.dimension)
            chunks = _chunk_rows(document.path, row_metadata(document), vectors)
            new = snap if self._streamed else with_document(snap, document, vectors)

            def work(conn: sqlite3.Connection) -> PublicationOutcome:
                if _token_conflicts(conn, document.path, expected_token):
                    return "conflict"
                conn.execute("DELETE FROM chunks WHERE path = ?", (document.path,))
                conn.execute(_UPSERT_DOCUMENT, (document.path, document.token))
                conn.executemany(_INSERT_CHUNK, chunks)
                _write_meta(conn, snap.identity, snap.generation)
                return "published"

            outcome = self._commit("replace", work)
            if outcome == "published":
                self._snap = new
        return outcome

    def remove_document(
        self, path: str, *, expected_token: ExpectedToken
    ) -> PublicationOutcome:
        """Remove *path*'s rows and token, durably, with the same condition.

        Raises:
            ReadOnlyError: If the store was opened read-only.
            StoreUnavailableError: If the first write cannot create the
                database, or a streamed store cannot read whether it holds
                *path*; nothing changed.
            StoreIncompatibleError: If a streamed store finds another
                identity published since open; nothing changed.
            StoreCorruptError: If the database is damaged; nothing changed.
            sqlite3.Error: If another write error occurs; nothing changed.
        """
        with self._lock:
            snap = self._writable()
            if self._streamed:
                # No documents row means no rows and no token: chunks reference it.
                new = snap if self._holds(path) else None
            else:
                new = without_document(snap, path)
            if new is None:
                return (
                    "conflict" if conflicts(snap, path, expected_token) else "published"
                )

            def work(conn: sqlite3.Connection) -> PublicationOutcome:
                if _token_conflicts(conn, path, expected_token):
                    return "conflict"
                conn.execute("DELETE FROM documents WHERE path = ?", (path,))
                _write_meta(conn, snap.identity, snap.generation)
                return "published"

            outcome = self._commit("remove", work)
            if outcome == "published":
                self._snap = new
        return outcome

    def publish_generation(
        self, identity: EmbeddingIdentity, documents: Iterable[DocumentRows]
    ) -> None:
        """Replace the store with *documents* under *identity* in one commit.

        A streamed store writes each document as it arrives
        (:meth:`_publish_streamed`). A resident one reads *documents* twice
        and holds its vectors in one matrix
        (:func:`~markdown_vault_core.stores._resident.generation_snapshot`),
        checking them all before it starts writing.

        Raises:
            ReadOnlyError: If the store was opened read-only.
            TypeError: If a resident store gets a single-pass iterator as
                *documents*; nothing is written.
            ValueError: If a path appears twice, a row is of another
                dimension, not finite, or its metadata cannot be stored, or
                a resident store's *documents* yields other documents on its
                second pass.
            StoreUnavailableError: If the first write cannot create the
                database; the previous generation stands.
            StoreCorruptError: If SQLite reports damaged pages; the previous
                generation stands.
            sqlite3.Error: If another write error occurs; the previous generation stands.
        """
        if self._streamed:
            self._publish_streamed(identity, documents)
            return
        prepared = generation_snapshot(identity, documents)
        with self._lock:
            snap = self._writable()
            new = numbered(prepared, snap.generation + 1)

            def work(conn: sqlite3.Connection) -> PublicationOutcome:
                _clear_rows(conn)
                conn.executemany(_UPSERT_DOCUMENT, prepared.tokens.items())
                conn.executemany(_INSERT_CHUNK, _generation_chunks(prepared))
                _write_meta(conn, identity, new.generation)
                return "published"

            self._commit("publish_generation", work)
            self._snap = new
            self._truncate_wal()
        logger.info(
            "sqlite_vector_store_generation_published path=%s generation=%d rows=%d",
            self._where,
            new.generation,
            len(prepared.rows),
        )

    def _publish_streamed(
        self, identity: EmbeddingIdentity, documents: Iterable[DocumentRows]
    ) -> None:
        """Publish *documents* as they stream, inside the write transaction (#1938).

        Each document is checked and written before the next is read, so
        the store holds no copy of the generation; a refused document, or
        any other error from *documents*, rolls the transaction back and
        the previous generation stands. On a store's first write the
        database file is created first and stays behind, holding no rows
        and no identity: it opens as an empty store, as no file does.
        *documents* is read inside the write transaction, so one that reads
        this store from the publishing thread fails as unavailable
        (:class:`~markdown_vault_core.exceptions.StoreUnavailableError`) and
        the publish rolls back.

        Raises:
            ReadOnlyError: If the store was opened read-only.
            ValueError: If a path appears twice, or a row is of another
                dimension, not finite, or its metadata cannot be stored.
            StoreUnavailableError: If the first write cannot create the
                database; the previous generation stands.
            StoreCorruptError: If SQLite reports damaged pages; the previous
                generation stands.
            sqlite3.Error: If another write error occurs; the previous generation stands.
        """
        with self._lock:
            snap = self._writable()
            new = hollow_snapshot(identity, snap.generation + 1)
            written = 0

            def work(conn: sqlite3.Connection) -> PublicationOutcome:
                nonlocal written
                written = _stream_generation(conn, documents, identity.dimension)
                _write_meta(conn, identity, new.generation)
                return "published"

            self._commit("publish_generation", work)
            self._snap = new
            self._truncate_wal()
        logger.info(
            "sqlite_vector_store_generation_published path=%s generation=%d rows=%d",
            self._where,
            new.generation,
            written,
        )

    def checkpoint(self) -> None:
        """Fold the WAL into the database file; a no-op in memory or read-only.

        Every published write is already durable, so this makes nothing more
        so, and a checkpoint that fails loses nothing: it is logged at
        WARNING, not raised.

        Raises:
            RuntimeError: If the store is closed.
        """
        with self._lock:
            self._current()
            if self._path is None or self._read_only or self._registry is None:
                return
            try:
                self._registry.conn().execute("PRAGMA wal_checkpoint(PASSIVE)")
            except sqlite3.Error as exc:
                logger.warning(
                    "sqlite_vector_store_checkpoint_failed path=%s err=%s",
                    self._where,
                    exc,
                )

    def _truncate_wal(self) -> None:
        """Fold the WAL into the database and truncate it, best effort.

        After a generation publish the WAL holds the whole store; a passive
        checkpoint folds it but leaves the file that size until close. The
        truncate does not wait for readers: a read transaction still open
        (a streamed scan, here or in another process) makes SQLite skip it,
        which is logged, and the WAL keeps its size until a later
        truncate succeeds (#1377).
        """
        if self._registry is None or self._path is None or self._read_only:
            return
        try:
            conn = self._registry.conn()
            waits = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
            conn.execute("PRAGMA busy_timeout = 0")
            try:
                busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
            finally:
                conn.execute(f"PRAGMA busy_timeout = {waits:d}")
        except sqlite3.Error as exc:
            logger.warning(
                "sqlite_vector_store_truncate_failed path=%s err=%s", self._where, exc
            )
            return
        if busy:
            logger.warning("sqlite_vector_store_truncate_busy path=%s", self._where)

    def close(self) -> None:
        """Fold the WAL away and release the database. Idempotent."""
        if self._closed:
            return
        with self._lock:
            if self._closed:  # another close() got here first
                return
            try:
                self._truncate_wal()
            finally:
                self._closed = True
                try:
                    if self._registry is not None:
                        self._registry.close()
                finally:
                    if self._writer_lock is not None:
                        self._writer_lock.release()


def _open_memory(identity: EmbeddingIdentity) -> SqliteVectorStore:
    registry = _registry(None, read_only=False)
    registry.open_primary(_prepare_writable, _memory_probe(registry))
    return SqliteVectorStore(
        fresh_snapshot(identity), path=None, read_only=False, registry=registry
    )


def _open_file(
    path: Path,
    identity: EmbeddingIdentity,
    *,
    read_only: bool,
    mode: _Mode,
    writer_lock: WriterLock | None,
) -> SqliteVectorStore:
    where = str(path)
    try:
        if path_exists(path.parent) and not is_directory(path.parent):
            raise _outcome(
                StoreUnavailableError,
                f"Vector store at {where} cannot be opened: {path.parent} is not a "
                f"directory.",
                where,
            )
        exists = path_exists(path)
    except OSError as exc:
        raise _outcome(
            StoreUnavailableError,
            f"Vector store at {where} cannot be checked: {exc}",
            where,
        ) from exc
    if not exists:
        return SqliteVectorStore(
            fresh_snapshot(identity),
            path=path,
            read_only=read_only,
            registry=None,
            mode=mode,
            writer_lock=writer_lock,
        )
    registry = _registry(path, read_only=read_only)
    try:
        registry.open_primary(
            _prepare_nothing if read_only else _prepare_writable,
            _memory_probe(registry),
        )
        snap = _load(registry.conn(), identity, where, resident=not mode.streamed)
    except sqlite3.Error as exc:
        registry.close()
        raise _classified(exc, where) from exc
    except BaseException:
        registry.close()
        raise
    logger.info(
        "sqlite_vector_store_opened path=%s search=%s generation=%d",
        where,
        "streamed" if mode.streamed else "resident",
        snap.generation,
    )
    if not read_only:
        report_unused_sidecar(path.with_suffix(""))
    return SqliteVectorStore(
        snap,
        path=path,
        read_only=read_only,
        registry=registry,
        mode=mode,
        writer_lock=writer_lock,
    )


class SqliteVectorBackend:
    """Open a :class:`SqliteVectorStore` at a base path, or in memory."""

    family: StoreFamily = "vector"
    name = _BACKEND_NAME

    def __init__(
        self,
        search: SearchMode = "resident",
        workspace_bytes: int = DEFAULT_WORKSPACE_BYTES,
    ) -> None:
        """Choose how the stores this backend opens serve reads (#1377).

        Args:
            search: ``"resident"`` holds the rows in memory; ``"streamed"``
                keeps nothing per row resident and scans the database in
                batches. A store held in memory is always resident.
            workspace_bytes: The vector bytes one streamed batch may hold.

        Raises:
            ValueError: If *search* is another mode or *workspace_bytes* is
                below 1.
        """
        if search not in _SEARCH_MODES:
            raise ValueError(
                f"search must be one of {', '.join(_SEARCH_MODES)}; got {search!r}."
            )
        if workspace_bytes < 1:
            raise ValueError(
                f"workspace_bytes must be at least 1; got {workspace_bytes}."
            )
        self._mode = _Mode(search == "streamed", workspace_bytes)

    def open(
        self,
        location: Path | str | None,
        identity: object | None = None,
        *,
        owns_files: bool = True,
    ) -> SqliteVectorStore:
        """Open the store.

        Args:
            location: The base path; the database is ``{base}.sqlite3``.
                ``None`` or ``":memory:"`` keeps the store in memory.
            identity: The :class:`~markdown_vault_core.types.EmbeddingIdentity`
                the rows must belong to.
            owns_files: ``False`` opens the database read-only; ignored in
                memory.

        Returns:
            The open store.

        Raises:
            ImportError: If numpy is not installed.
            ValueError: If *identity* is not an ``EmbeddingIdentity``.
            StoreUnavailableError: If the database cannot be reached.
            StoreCorruptError: If it is not a vector store.
            StoreUnsupportedSchemaError: If its format is newer.
            StoreIncompatibleError: If it holds another identity.
        """
        _require_numpy()
        if not isinstance(identity, EmbeddingIdentity):
            raise ValueError("A vector store opens against an EmbeddingIdentity.")
        if location is None or str(location) == _MEMORY:
            return _open_memory(identity)
        lock = (
            hold_writer_lock(Path(location), backend=_BACKEND_NAME)
            if owns_files
            else None
        )
        try:
            return _open_file(
                _db_file(location),
                identity,
                read_only=not owns_files,
                mode=self._mode,
                writer_lock=lock,
            )
        except BaseException:
            if lock is not None:
                lock.release()
            raise

    def hold_writer(self, location: Path | str) -> WriterLock:
        """Take a writer's share of *location*'s lock without opening a store.

        For a caller that closes one store and opens another on the same
        location, so the lock is not given up in between (#1505).

        Args:
            location: The store's base path; ``":memory:"`` locks nothing.

        Returns:
            The share, to release once the new store is open.

        Raises:
            StoreBusyError: If another process holds the lock.
        """
        if str(location) == ":memory:":
            return WriterLock(None)
        return hold_writer_lock(Path(location), backend=_BACKEND_NAME)

    def quarantine(
        self,
        location: Path | str,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> list[Path]:
        """Rename this store's own files at *location* aside: it is corrupt (#1505).

        ``{base}.sqlite3`` and its ``-wal`` and ``-shm`` are renamed to
        ``<name>.corrupt-<UTC time>`` under the writer lock; ``{base}.lock``
        is left.

        Args:
            location: The store's base path; ``":memory:"`` moves nothing.
            clock: Supplies the time the suffix is stamped with.

        Returns:
            The files' new paths; empty when there were none.

        Raises:
            StoreBusyError: If another process holds the lock.
            StoreUnavailableError: If a file cannot be renamed; none is.
        """
        if str(location) == _MEMORY:
            return []
        base = Path(location)
        db = _db_file(base)
        files = [db, Path(f"{db}-wal"), Path(f"{db}-shm")]
        lock = hold_writer_lock(base, backend=_BACKEND_NAME)
        try:
            return move_aside(
                files, backend=_BACKEND_NAME, location=str(base), clock=clock
            )
        finally:
            lock.release()

    def open_fresh(
        self, location: Path | str | None, identity: EmbeddingIdentity
    ) -> SqliteVectorStore:
        """Open *location* as an empty store at *identity*, reading nothing there.

        Before the first write, a file that is not a vector store or whose
        pages are damaged is moved aside with its ``-wal`` and ``-shm``
        (``.corrupt-<time>``), whatever that write's outcome; the
        write empties a usable database in its own transaction. Until then
        a reader opens the old rows. Unlike :meth:`open`, this checks
        nothing at the location: the first write raises
        :class:`~markdown_vault_core.exceptions.StoreUnavailableError` when
        the database cannot be created there.

        Raises:
            ImportError: If numpy is not installed.
        """
        _require_numpy()
        if location is None or str(location) == _MEMORY:
            return _open_memory(identity)
        lock = hold_writer_lock(Path(location), backend=_BACKEND_NAME)
        try:
            return SqliteVectorStore(
                fresh_snapshot(identity),
                path=_db_file(location),
                read_only=False,
                registry=None,
                reset_pending=True,
                mode=self._mode,
                writer_lock=lock,
            )
        except BaseException:
            lock.release()
            raise


register_backend("vector", _BACKEND_NAME, SqliteVectorBackend)
