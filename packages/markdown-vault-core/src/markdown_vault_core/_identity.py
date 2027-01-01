"""Who a change is recorded under, and how that reaches the store (#1160).

- :class:`Principal` is a plain, frozen name and email: all that a recorded
  change carries. Who the caller of a server is, and what its token says, is
  the server's business (``docs/design/library-north-star.md``, #2018, #3200).
- :func:`change_author` is the supported way for a caller to name who makes a
  change (#3200).
- :func:`bound_principal` / :func:`current_principal` carry the value
  across ``asyncio.to_thread`` on a contextvar (the same pattern as
  ``_okf_write``'s intent), and
  :class:`~markdown_vault_core.write_callback.WriteCallbackDispatcher` snapshots
  it into the queue item at ``fire()`` time. The store records on the
  dispatcher's own thread, where no context of the write exists (#1218).
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator


@dataclass(frozen=True, slots=True)
class Principal:
    """Who a write is recorded under.

    Attributes:
        display_name: The author's name, or ``None`` when none was given.
        email: The author's email address, or ``None``.
    """

    display_name: str | None
    email: str | None


_principal_var: ContextVar[Principal | None] = ContextVar(
    "write_principal", default=None
)


@contextmanager
def bound_principal(principal: Principal) -> Iterator[None]:
    """Bind *principal* for the duration, resetting it afterward.

    Enter this **before** the ``asyncio.to_thread`` write call so the copied
    worker context — and the dispatcher's ``fire()`` snapshot taken there —
    sees it.
    """
    token = _principal_var.set(principal)
    try:
        yield
    finally:
        _principal_var.reset(token)


def current_principal() -> Principal | None:
    """Return the currently bound :class:`Principal`, or ``None``."""
    return _principal_var.get()


@contextmanager
def change_author(
    *, name: str | None = None, email: str | None = None
) -> Iterator[None]:
    """Record the changes made inside the block under this author.

    Without it, a change is recorded under the identity the store was
    configured with, ``commit_name`` and ``commit_email`` for a git
    repository. That identity still stands for a part left out here, and stays
    the committer of the change.

    The author is who asked for the change. It says nothing about who wrote
    the text: an OKF bundle's ``generated`` stamp does not take it, and
    :func:`okf_producer` names that.

    It covers every write made in the block's own context, to any vault. That
    includes :func:`asyncio.to_thread` and tasks started in the block, which
    keep the author when they outlive it, but not a :class:`threading.Thread`
    you start. A block inside a block replaces the author whole: a part the
    inner one leaves out does not come from the outer one.

    A change has one author. Inside
    :meth:`~markdown_vault_core.vault.Vault.group_writes`, a write by another
    author than the one before it starts a new change with the same label.

    Args:
        name: The author's name. Blanks around it are dropped, and a blank one
            counts as left out.
        email: The author's email address, treated the same way.

    Yields:
        Control while the author is set.
    """
    with bound_principal(Principal(_given(name), _given(email))):
        yield


def _given(value: str | None) -> str | None:
    """Return *value* without surrounding blanks, or ``None`` when that is all."""
    return (value or "").strip() or None


def same_author(one: Principal | None, other: Principal | None) -> bool:
    """Return whether two writes are recorded under the same author.

    Args:
        one: Who made the one write, or ``None`` when nobody was named.
        other: Who made the other.
    """
    return _author(one) == _author(other)


def _author(principal: Principal | None) -> tuple[str | None, str | None]:
    """Return the parts of *principal* that a recorded change carries."""
    if principal is None:
        return None, None
    return principal.display_name, principal.email
