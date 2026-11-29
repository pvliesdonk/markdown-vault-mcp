"""Exception types for markdown-vault-mcp."""

from __future__ import annotations

from typing import Literal


class ConfigurationError(Exception):
    """Operator-visible misconfiguration detected at startup or load time.

    The project's one config error (#638): ``env_int`` / ``env_float`` with
    ``strict=True``, config validation and the git-remote checks all raise it,
    so a single ``except ConfigurationError`` catches every such failure. It
    was fastmcp-pvl-core's class until the fold (#2283); it is deliberately
    not a :class:`MarkdownMCPError`, because a startup config failure should
    fail hard rather than be caught by a library-error handler.
    """


class MarkdownMCPError(Exception):
    """Base exception for all markdown-vault-mcp errors."""


class InvalidRequestError(MarkdownMCPError, ValueError):
    """Raised when the caller's request cannot be served as sent.

    The caller must send a different request: an argument out of range, a
    path outside the vault, a wrong file type, a heading or document that does
    not exist. It is also a ``ValueError``, so an ``except ValueError`` handler
    written before this type existed still catches it (#1608).
    """


FIND_NOTE = "Find the path with search or list_documents."
"""The next step a note refusal gives the model (#1639)."""


class DocumentNotFoundError(InvalidRequestError):
    """Raised when the requested document path does not exist on disk.

    A caller's request naming a document that is not there, so an
    :class:`InvalidRequestError`, and through it a ``ValueError`` (#1608).
    The constructors below give each kind of target the same message: a
    ``"<Kind> not found: '<path>'"`` prefix callers match on, then the tool
    that finds the right path (#1639).
    """

    @classmethod
    def note(cls, path: str) -> DocumentNotFoundError:
        """A note that is not there."""
        return cls(f"Document not found: {path!r}. {FIND_NOTE}")

    @classmethod
    def attachment(cls, path: str) -> DocumentNotFoundError:
        """An attachment that is not there."""
        return cls(
            f"Attachment not found: {path!r}. Find the path with "
            "list_documents(include_attachments=True)."
        )

    @classmethod
    def folder(cls, path: str) -> DocumentNotFoundError:
        """A folder that is not there."""
        return cls(f"Folder not found: {path!r}. Find the path with list_folders.")


class NoteTooLargeError(InvalidRequestError):
    """Raised when ``read()`` of a whole note is over the server's read limit.

    A read at a git revision applies the same cap but raises a plain
    :class:`InvalidRequestError`.

    The caller can read the note one section at a time instead, so it is an
    :class:`InvalidRequestError`. Its own type lets a caller that skips such
    notes, such as ``summarize``, say why (#1637).
    """


_NEVER_COMMITTED = (
    "this server does not change files in these repositories, so the change would "
    "never be committed"
)


class SubmodulePathError(InvalidRequestError):
    """Raised for a write into a submodule or nested repository (#1564, #1949).

    Every git command addresses the enclosing repository, which cannot stage
    these files, so a write would land on disk and never reach git. The caller
    can pick a path outside the protected repository, so it is an
    :class:`InvalidRequestError`. The constructors name the argument, the path
    sent and the repository's vault-relative path.
    """

    @classmethod
    def inside(cls, argument: str, path: str, submodule: str) -> SubmodulePathError:
        """A path inside the protected repository, or the repository itself."""
        return cls(
            f"{argument} {path!r} is inside the git submodule or nested repository {submodule!r}; "
            f"{_NEVER_COMMITTED}. Pass {_article(argument)} {argument} outside "
            f"'{submodule}/', or change the file in its own "
            "repository."
        )

    @classmethod
    def into(
        cls, argument: str, path: str, submodule: str, landing: str
    ) -> SubmodulePathError:
        """A folder move that would put *landing* inside a protected repository."""
        return cls(
            f"{argument} {path!r} would move a file to {landing!r}, inside the "
            f"git submodule or nested repository {submodule!r}; {_NEVER_COMMITTED}. Pass "
            f"{_article(argument)} {argument} where no moved file lands inside "
            "a submodule or nested repository."
        )

    @classmethod
    def holds(cls, argument: str, path: str, submodule: str) -> SubmodulePathError:
        """A folder with a protected repository somewhere below it."""
        return cls(
            f"{argument} {path!r} holds the git submodule or nested repository {submodule!r}; "
            f"{_NEVER_COMMITTED}. Pass {_article(argument)} {argument} that "
            "holds no submodule or nested repository."
        )


def _quoted(fields: tuple[str, ...]) -> str:
    return ", ".join(repr(field) for field in fields)


class MissingRequiredFieldsError(InvalidRequestError):
    """Raised for a write that would leave a note without a required field (#1606).

    The vault indexes only notes carrying every configured required
    frontmatter key, so such a note would land on disk and drop out of
    search and listings. The caller can add the fields, so it is an
    :class:`InvalidRequestError`. The constructors give a create and a
    removal their own next step.

    Attributes:
        path: The vault-relative path of the note.
        missing: The required keys the written note would lack.
    """

    def __init__(self, message: str, *, path: str, missing: tuple[str, ...]) -> None:
        super().__init__(message)
        self.path = path
        self.missing = missing

    @classmethod
    def created(cls, path: str, missing: tuple[str, ...]) -> MissingRequiredFieldsError:
        """A new note that would lack *missing*."""
        return cls(
            f"{path!r} would be created without the frontmatter field(s) "
            f"{_quoted(missing)} this vault requires of every note, so nothing "
            "was written. Create it with write, giving each of those fields "
            "in its frontmatter parameter (fetch takes the same parameter).",
            path=path,
            missing=missing,
        )

    @classmethod
    def removed(cls, path: str, missing: tuple[str, ...]) -> MissingRequiredFieldsError:
        """A change that would drop *missing* from a note that has them."""
        return cls(
            f"This change would remove the frontmatter field(s) "
            f"{_quoted(missing)} from {path!r}, and this vault requires them "
            "of every note, so nothing was written. Send the change again "
            "with those fields kept.",
            path=path,
            missing=missing,
        )


def _article(word: str) -> str:
    return "an" if word[:1] in "aeiou" else "a"


class DocumentUnreadableError(MarkdownMCPError):
    """Raised when a document exists but the server cannot read or parse it.

    The file is there, so this is not "not found": the bytes are not valid
    UTF-8, the frontmatter block does not parse, or the file system refused a
    stat or a read. A revision read raises it too, when the note's content at
    that revision is not valid UTF-8 or is a Git LFS pointer. Not a
    ``ValueError``. The cause is chained as ``__cause__`` (#1608).

    Attributes:
        path: The vault-relative path that could not be read.
    """

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path} exists but cannot be read: {reason}")
        self.path = path


class ReadOnlyError(MarkdownMCPError):
    """Raised when a write operation is attempted on a read-only vault."""


class EditConflictError(MarkdownMCPError):
    """Raised when ``old_text`` is not found or appears more than once in a document.

    Attributes:
        closest_match_line: 1-based file line where ``old_text`` first diverges.
        first_diff_char: Character offset of the divergence within that line.
        expected_snippet: The divergent ``old_text`` line (truncated).
        found_snippet: The corresponding file line (truncated, empty past EOF).
    """

    def __init__(
        self,
        message: str,
        *,
        closest_match_line: int | None = None,
        first_diff_char: int | None = None,
        expected_snippet: str | None = None,
        found_snippet: str | None = None,
    ) -> None:
        super().__init__(message)
        self.closest_match_line = closest_match_line
        self.first_diff_char = first_diff_char
        self.expected_snippet = expected_snippet
        self.found_snippet = found_snippet


class EmbeddingsNotConfiguredError(InvalidRequestError):
    """Raised when an embeddings operation runs without a provider configured.

    Embeddings are opt-in and off by default, so a vault without them is a
    choice the operator made, not a broken configuration: the caller must
    change the request (keyword search instead of semantic), hence an
    :class:`InvalidRequestError` (#1608).

    Still a :class:`ValueError` (through :class:`InvalidRequestError`), so
    callers that catch ``ValueError`` (the historical "embeddings not
    configured" contract) still catch it, while callers that want *only* this
    case, such as the ``index``/``reindex`` CLI commands, can narrow to it and
    let genuine internal ``ValueError``s from a corrupt vector index surface
    (#774).
    """


class ExactQueriesNotSupportedError(InvalidRequestError):
    """Raised when an exact query runs on a keyword index without the capability.

    Exact queries are an optional part of the keyword index contract
    (:class:`~markdown_vault_mcp.interfaces.RunsExactQueries`, #1842), so an
    index without them is a deployment that lacks the feature, not a broken
    one: the caller must change the request (ranked ``search`` instead), hence
    an :class:`InvalidRequestError`. Its message is complete as it stands, so
    the tools pass it through without the field-configuration hint.
    """


class EmbeddingsNotPublishedError(MarkdownMCPError, RuntimeError):
    """Raised when a full embedding build kept a populated store unchanged.

    A build that would replace a store already holding vectors publishes
    nothing unless every provider batch succeeded, so a provider that fails
    part-way never shrinks a working store (#1505). The request was fine:
    the previous embeddings still serve searches, and a retry once the
    provider recovers completes the build. A server-side failure, not a
    request the caller must change.

    Attributes:
        failed_batches: How many provider batches failed.
    """

    def __init__(self, *, failed_batches: int) -> None:
        super().__init__(
            f"{failed_batches} embedding provider batch(es) failed, so the existing "
            "embeddings were kept unchanged."
        )
        self.failed_batches = failed_batches


class EmbeddingsRebuildFailedError(MarkdownMCPError, RuntimeError):
    """Raised when a model or dimension change's rebuild published nothing.

    The stored vectors belong to the previous model and cannot answer the
    new one's queries, so a semantic or hybrid search fails rather than
    returning nothing (#1946). The request was fine: the next search retries
    the rebuild, which succeeds once the provider recovers. A server-side
    failure, not a request the caller must change.
    """

    def __init__(self) -> None:
        super().__init__(
            "The embedding rebuild for the changed model published no "
            "embeddings, so search by meaning is unavailable until a rebuild "
            "succeeds."
        )


class SummarizeTimeoutError(InvalidRequestError, RuntimeError):
    """Raised when a summarization request outruns its per-request budget.

    The caller can fit under the budget by asking for less (fewer paths, a
    smaller ``max_notes``, a narrower ``focus``, ``per_note`` mode), so it is
    an :class:`InvalidRequestError`. It is also a ``RuntimeError``, the type
    summarization raised for a timeout before (#937), so a handler written
    against that contract still catches it (#1608).
    """


class DocumentExistsError(MarkdownMCPError):
    """Raised when the target path already exists (e.g. rename destination)."""


class FolderMoveInterruptedError(MarkdownMCPError, OSError):
    """Raised when an OS error stops ``move_folder`` after files began moving.

    The subtree may be partly moved and the index still names the old paths;
    a reindex reconciles it. Subclasses :class:`OSError`, which the move phase
    raised before this type existed, so existing handlers still catch it. The
    original error is the ``__cause__``.

    Attributes:
        old_dir: The folder being moved.
        new_dir: Its destination.
    """

    def __init__(self, old_dir: str, new_dir: str) -> None:
        self.old_dir = old_dir
        self.new_dir = new_dir
        super().__init__(
            f"move_folder {old_dir!r} -> {new_dir!r} stopped part-way on an OS error"
        )


class ConcurrentModificationError(MarkdownMCPError):
    """Raised when an ``if_match`` etag does not match the current file state.

    Attributes:
        path: Relative path of the document that was modified concurrently.
        expected: The etag value the caller provided.
        actual: The etag value found on disk.
    """

    def __init__(self, path: str, expected: str, actual: str) -> None:
        self.path = path
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"Concurrent modification on {path}: "
            f"expected etag {expected!r}, actual {actual!r}"
        )


IndexUnavailableReason = Literal[
    "never_built", "build_failed", "timeout", "broken", "busy"
]
"""Discriminator for IndexUnavailableError's cause.

- ``"never_built"`` — no build has been scheduled (cold vault on a
  fresh process; ``build_index()`` / ``build_index_async()`` never called).
- ``"build_failed"`` — a build was scheduled, ran, and failed; the captured
  error is available via ``get_index_status()``'s ``error`` field (#586).
- ``"timeout"`` — caller waited via ``wait_until_queryable()`` and the
  bounded timeout elapsed before the build event was set.
- ``"broken"`` — a SQLite ``OperationalError`` surfaced from a
  bucket-3/4 handler call with an errorname OUTSIDE the busy set
  (e.g., ``SQLITE_CORRUPT``, ``SQLITE_NOTADB``, ``SQLITE_CANTOPEN``,
  ``SQLITE_SCHEMA``, ``SQLITE_IOERR``, ``SQLITE_FULL``, generic
  ``SQLITE_ERROR``). The chained ``__cause__`` carries the original
  exception with full traceback. Operator action: inspect the cause
  and likely rebuild the index or free disk space, depending on the
  underlying errorname.
- ``"busy"`` — a SQLite ``OperationalError`` with errorname in
  ``{SQLITE_BUSY, SQLITE_LOCKED}`` — lock contention from concurrent
  connections. The chained ``__cause__`` carries the original
  exception. A retry after a short backoff may succeed.
"""


class IndexUnavailableError(MarkdownMCPError):
    """Raised when the FTS index is not in a state to serve a query.

    Attributes:
        reason: One of ``"never_built"``, ``"build_failed"``,
            ``"timeout"``, ``"broken"``, ``"busy"`` — disambiguates which
            of the operational situations below fired. See the
            :data:`IndexUnavailableReason` Literal for definitions.

    Covers the following operational situations:

    - **Never built** (``reason="never_built"``). No build has been
      scheduled — the Vault has never had ``build_index()`` /
      ``build_index_async()`` called (cold vault on a fresh process).
    - **Build did not complete successfully** (``reason="build_failed"``).
      A previous build was scheduled, ran, raised, and was not retried
      (``_index_built`` remained False; the captured error is available
      via :meth:`IndexFacet.get_index_status`'s ``error`` field) (#586).
    - **Timeout** (``reason="timeout"``). A caller waited via
      :meth:`IndexFacet.wait_until_queryable` and the bounded timeout
      elapsed before the background build signaled completion.
    - **SQLite operational error — broken** (``reason="broken"``). A
      bucket-3/4 MCP handler call raised ``sqlite3.OperationalError``
      with an errorname outside the busy whitelist (e.g.,
      ``SQLITE_CORRUPT``, ``SQLITE_NOTADB``, ``SQLITE_IOERR``). The
      chained ``__cause__`` carries the original; operators should
      inspect and likely rebuild the index from scratch.
    - **SQLite operational error — busy** (``reason="busy"``). A
      bucket-3/4 MCP handler call raised ``sqlite3.OperationalError``
      with errorname in ``{SQLITE_BUSY, SQLITE_LOCKED}`` — lock
      contention from concurrent connections. A retry after a short
      backoff may succeed.

    A captured background-build error is NOT a separate exception
    class: it is diagnostic state surfaced via
    :meth:`IndexFacet.get_index_status`'s ``error`` field.
    """

    def __init__(self, message: str, *, reason: IndexUnavailableReason) -> None:
        super().__init__(message)
        self.reason: IndexUnavailableReason = reason


class VaultUnavailableError(MarkdownMCPError):
    """The vault folder is empty while the index holds notes; writes are refused.

    What an unmounted volume or an empty bind mount looks like: one file
    written there would end the protection that keeps the index and the
    embeddings (#1791), so writes wait until the volume is back.
    """


class StoreOpenError(MarkdownMCPError):
    """Opening a store failed in a way its backend could classify (#1766).

    One subclass per outcome. None of them means "empty store": a caller
    that cannot open its store never cold-builds over it. Only
    :class:`StoreCorruptError` may lead to a self-heal, and only when the
    vault owns the files.

    Attributes:
        backend: The registry name of the backend that refused.
        location: The location it was asked to open, as given.
    """

    def __init__(self, message: str, *, backend: str, location: str) -> None:
        super().__init__(message)
        self.backend = backend
        self.location = location


class StoreNotConfiguredError(StoreOpenError):
    """The backend needs a location or service that is not configured."""


class StoreUnavailableError(StoreOpenError):
    """The store exists, or may, but cannot be reached now.

    A service that is down, a volume that is not mounted, a parent that is
    not a directory, a permission that is refused. Possibly transient; never
    a reason to rebuild.
    """


class StoreBusyError(StoreUnavailableError):
    """Another process is writing the store; stop it first.

    A built-in store's writer lock (``{base}.lock``) or PostgreSQL's writer
    lease is held elsewhere (#1505). Unavailable for now, never a reason to
    rebuild.
    """


class StoreIncompatibleError(StoreOpenError):
    """The store holds data for a different identity than the one asked for."""


class StoreUnsupportedSchemaError(StoreOpenError):
    """The store's layout is newer than, or unknown to, this version."""


class StoreCorruptError(StoreOpenError):
    """The store's bytes are not a store of this backend's kind."""
