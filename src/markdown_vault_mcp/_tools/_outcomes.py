"""The library's deliberate outcomes, raised to the model as ``ToolError`` (#1608).

``docs/design/design.md`` (Error Handling) maps each library signal to one
tool outcome. :func:`library_outcomes` is that table in code, applied to every
tool under ``_tool_boundary.tool_boundary``:

- a request the caller must change (``InvalidRequestError`` and its
  subclasses, ``EditConflictError``, ``DocumentExistsError``,
  ``ReadOnlyError``) reaches the model with the library's message at INFO;
- a stale ``if_match`` (``ConcurrentModificationError``) tells the model to
  read again and retry, at INFO;
- an index that is busy or still building tells it to retry shortly, at
  WARNING, because it heals itself;
- a full embedding build that kept the existing embeddings because provider
  batches failed (``EmbeddingsNotPublishedError``) tells it the request was
  fine and to retry later, at WARNING (#1505);
- a model change whose rebuild published nothing
  (``EmbeddingsRebuildFailedError``) tells it search by meaning is
  unavailable for now and to retry later, at WARNING (#1946);
- a note whose content cannot be read as it stands, because the call needs its
  frontmatter and that does not parse, it is not UTF-8, or the revision asked
  for holds a Git LFS pointer (``DocumentUnreadableError``), tells it that
  calling again will not help, at ERROR (#3224).

:func:`maps_library_outcomes` lets a test check that every tool carries it.

Anything else propagates to ``tool_boundary``, which logs it once at ERROR with
its traceback and tells the model the request was fine.
"""

from __future__ import annotations

import functools
import inspect
import logging
from typing import TYPE_CHECKING, Any, TypeVar

import yaml
from fastmcp.exceptions import ToolError

from markdown_vault_core.exceptions import (
    ConcurrentModificationError,
    DocumentExistsError,
    DocumentUnreadableError,
    EditConflictError,
    EmbeddingsNotPublishedError,
    EmbeddingsRebuildFailedError,
    IndexUnavailableError,
    InvalidRequestError,
    ReadOnlyError,
    VaultUnavailableError,
)

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

_F = TypeVar("_F", bound="Callable[..., Any]")

_MARKER = "_mvm_library_outcomes"

_CHANGE_THE_REQUEST = (
    InvalidRequestError,
    EditConflictError,
    DocumentExistsError,
    ReadOnlyError,
)

# The index reasons that heal themselves: lock contention, and a build that
# was still running when the bounded wait ended.
_TRANSIENT_INDEX = frozenset({"busy", "timeout"})


def _unreadable_content(exc: DocumentUnreadableError) -> ToolError | None:
    """Return the ``ToolError`` for content that no retry makes readable (#3224).

    Args:
        exc: The signal, with what stopped the read as its cause, or marked
            as a Git LFS pointer.

    Returns:
        The ``ToolError``, or ``None`` for any other cause: a file system that
        refused the read may answer the next one, so ``tool_boundary``'s advice
        to retry later is right there.
    """
    if isinstance(exc.__cause__, yaml.YAMLError):
        problem = "its frontmatter does not parse"
    elif isinstance(exc.__cause__, UnicodeDecodeError):
        problem = "its text is not valid UTF-8"
    elif exc.lfs_pointer:
        problem = "that revision holds a Git LFS pointer in place of its text"
    else:
        return None
    logger.error("document_unreadable path=%s", exc.path, exc_info=exc)
    return ToolError(
        f"{exc.path!r} exists, but {problem}, so the server cannot read it and "
        "calling again will not help. Tell the user what is wrong with it.",
        log_level=logging.ERROR,
    )


def outcome_error(exc: Exception) -> ToolError | None:
    """Return the ``ToolError`` a library signal maps to, or ``None``.

    Args:
        exc: An exception a tool's library call raised.

    Returns:
        The ``ToolError`` to raise in its place, or ``None`` when *exc* is the
        server failing and belongs to ``tool_boundary``.
    """
    if isinstance(exc, ConcurrentModificationError):
        return ToolError(
            f"{exc.path!r} changed since etag {exc.expected!r} was read, so "
            "resending this call fails again. Call read for the current text "
            "and etag, reapply the change, and pass the new etag as if_match.",
            log_level=logging.INFO,
        )
    if isinstance(exc, _CHANGE_THE_REQUEST):
        return ToolError(str(exc), log_level=logging.INFO)
    if isinstance(exc, DocumentUnreadableError):
        return _unreadable_content(exc)
    if isinstance(exc, VaultUnavailableError):
        # The volume, or an unreadable folder, may come back by itself; the
        # message tells the model to retry later or tell the user (#1791,
        # #1442).
        return ToolError(str(exc), log_level=logging.WARNING)
    if isinstance(exc, EmbeddingsNotPublishedError):
        return ToolError(
            "Some embedding requests failed, so the existing embeddings were kept "
            "unchanged; the request was fine. Retry later, and tell the user if "
            "it keeps failing.",
            log_level=logging.WARNING,
        )
    if isinstance(exc, EmbeddingsRebuildFailedError):
        return ToolError(
            "Rebuilding the embeddings for the changed model failed, so search "
            "by meaning is unavailable; the request was fine. Retry later, or "
            "search by keyword, and tell the user if it keeps failing.",
            log_level=logging.WARNING,
        )
    if isinstance(exc, IndexUnavailableError) and exc.reason in _TRANSIENT_INDEX:
        # The middleware logs the ToolError at WARNING; nothing to add here.
        return ToolError(
            "The search index is busy or still building; the request was fine. "
            "Retry in a minute.",
            log_level=logging.WARNING,
        )
    return None


def library_outcomes(fn: _F) -> _F:
    """Raise the library's deliberate outcomes from *fn* as ``ToolError``.

    Apply it directly under ``@tool_boundary`` (or under
    ``@register_long_running_tool``, which carries the boundary itself). Any
    exception :func:`outcome_error` does not map propagates unchanged.

    Args:
        fn: The tool function, sync or async.

    Returns:
        The wrapped function, of the same kind as *fn*.
    """
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except Exception as exc:
                mapped = outcome_error(exc)
                if mapped is None:
                    raise
                raise mapped from None

        setattr(async_wrapper, _MARKER, True)
        return async_wrapper  # type: ignore[return-value]

    @functools.wraps(fn)
    def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            mapped = outcome_error(exc)
            if mapped is None:
                raise
            raise mapped from None

    setattr(sync_wrapper, _MARKER, True)
    return sync_wrapper  # type: ignore[return-value]


def maps_library_outcomes(fn: Callable[..., Any]) -> bool:
    """Report whether *fn* carries :func:`library_outcomes` inside its boundary.

    Follows ``__wrapped__`` from the registered function down. The mapping
    must sit below ``tool_boundary``: above it, the boundary would already
    have turned every library signal into a server fault.

    Args:
        fn: A registered tool's function.

    Returns:
        ``True`` if :func:`library_outcomes` wraps *fn*'s body below the
        boundary.
    """
    seen: set[int] = set()
    current: Any = fn
    below_boundary = False
    while current is not None and id(current) not in seen:
        if below_boundary and getattr(current, _MARKER, False):
            return True
        if is_tool_boundary_wrapper(current):
            below_boundary = True
        seen.add(id(current))
        current = getattr(current, "__wrapped__", None)
    return False


def is_tool_boundary_wrapper(fn: Callable[..., Any]) -> bool:
    """Whether *fn* carries ``tool_boundary``'s marker attribute.

    ``_tool_boundary.is_tool_boundary`` follows ``__wrapped__`` all the way
    down, so it cannot say where in the chain the boundary sits; this reads
    the same private marker at one level only.
    """
    return bool(getattr(fn, "_pvl_tool_boundary", False))
