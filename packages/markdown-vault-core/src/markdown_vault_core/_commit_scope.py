"""Groups of writes that are recorded as one change.

A vault records each write on its own. That is correct for a single ``write``,
and wrong for anything that touches many: ``okf_convert_links`` over a real
vault produced **2,595 commits for one logical migration**, and every
concurrent write queued behind 2,595 sequential ``git commit`` invocations
until the call timed out (#1264).

:meth:`~markdown_vault_core.vault.Vault.group_writes` supplies the missing
boundary. It binds a scope for the duration of a block; the vault's dispatcher
snapshots that scope when a write is fired and groups the block's writes into
**one** change. A group that touched many files is named after its label; a
group that touched exactly one keeps that file's own path as the subject. A
folder move instead names its source and destination. Secondary writes (OKF
maintenance, a rename's backlink rewrites) are marked separately so they can
share that note's change without replacing its path subject with a count.

The scope travels in a :class:`~contextvars.ContextVar`. ``fire`` captures it
on the thread that writes: a ``to_thread`` worker's copied context carries the
variable. The dispatcher binds only the captured folder roots while invoking
a batch callback; its worker does not inherit the caller's context (#1218).
The variable is shared by every vault in the process, so a scope names the
dispatcher that opened it, and no other dispatcher groups by it (#3200).

Grouping is keyed by scope token rather than by queue position. The queue is
FIFO, but callers on several threads interleave in it, and position-based
grouping would fold two unrelated groups into one change — the failure this
boundary exists to prevent.
"""

from __future__ import annotations

import itertools
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

_counter = itertools.count()


@dataclass(slots=True)
class CommitScope:
    """One group of writes.

    Attributes:
        token: Process-unique id distinguishing concurrent groups. Two
            groups with the same label get different tokens, so their writes
            are never merged into one change.
        label: What the caller called the group. Becomes the subject of the
            change when the group wrote more than one file.
        owner: The dispatcher that opened the group.
        outer: The scope that was bound when this one was opened, or ``None``.
        closed: Whether the block has ended. A write that still carries the
            scope then, from work that outlived the block, is not grouped.
    """

    token: int
    label: str
    owner: object
    outer: CommitScope | None = None
    closed: bool = False


_scope_var: ContextVar[CommitScope | None] = ContextVar(
    "markdown_vault_mcp_commit_scope", default=None
)


@contextmanager
def bound_commit_scope(
    label: str, *, owner: object, close: Callable[[CommitScope], None]
) -> Iterator[None]:
    """Bind a fresh scope for the duration, then unbind and close it.

    Args:
        label: What the caller calls the group.
        owner: The dispatcher opening it.
        close: Called with the scope when the block ends, also when it raises.

    Yields:
        Control while the scope is bound.
    """
    scope = CommitScope(
        token=next(_counter), label=label, owner=owner, outer=_scope_var.get()
    )
    var_token = _scope_var.set(scope)
    try:
        yield
    finally:
        _scope_var.reset(var_token)
        close(scope)


def current_commit_scope(owner: object) -> CommitScope | None:
    """Return the innermost open scope that *owner* opened, or ``None``.

    ``None`` means the write belongs to no group of that dispatcher — a
    background or startup write, or one to another vault — and must be
    recorded on its own.

    Args:
        owner: The dispatcher asking.
    """
    scope = _scope_var.get()
    while scope is not None and (scope.owner is not owner or scope.closed):
        scope = scope.outer
    return scope


_folder_move_var: ContextVar[tuple[Path, Path] | None] = ContextVar(
    "markdown_vault_mcp_folder_move", default=None
)


@contextmanager
def bound_folder_move(roots: tuple[Path, Path] | None) -> Iterator[None]:
    """Bind a folder move's roots, and restore the prior context afterward.

    Bound around the writes a folder move fires, and again by the dispatcher
    around the batch callback that records them.

    Args:
        roots: Validated source and destination directories, or ``None``.

    Yields:
        Control while the roots are bound.
    """
    token = _folder_move_var.set(roots)
    try:
        yield
    finally:
        _folder_move_var.reset(token)


def current_folder_move() -> tuple[Path, Path] | None:
    """Return the roots of the folder move being fired or recorded, if any."""
    return _folder_move_var.get()


_auxiliary_var: ContextVar[bool] = ContextVar("auxiliary_commit_write", default=False)


@contextmanager
def auxiliary_commit_writes() -> Iterator[None]:
    """Mark secondary writes for commit subjects, without excluding their files."""
    token = _auxiliary_var.set(True)
    try:
        yield
    finally:
        _auxiliary_var.reset(token)


def is_auxiliary_commit_write() -> bool:
    """Return whether this callback is fired by secondary maintenance."""
    return _auxiliary_var.get()
