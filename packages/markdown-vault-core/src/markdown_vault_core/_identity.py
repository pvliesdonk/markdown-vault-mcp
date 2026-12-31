"""Request-scoped write identity: the Principal value and its propagation (#1160).

The vault's write path historically read "who is acting" from the MCP request
context in two places with two different rules: the git strategy pulled OIDC
claims via FastMCP's ``get_access_token`` per commit, and the OKF enforced-write
layer read ``fastmcp_pvl_core.get_subject`` per tool call. The git read ran on
the write-callback dispatcher's own daemon thread, where no request context
exists, so the configured name/email claims silently never applied (#1218).

This module replaces both reads with a single resolution at the tool edge:

- :class:`Principal` is a plain, frozen "who" — subject, display name, email,
  and kind. Credentials (``GIT_TOKEN``) and permissions (``read_only``) are
  deliberately excluded: they are service-level configuration, not properties
  of the caller, and a Principal must stay boundary-serializable.
- Making one from a request, its token and the operator's settings is the
  server's part, done once in
  :func:`markdown_vault_mcp._subject.resolve_mcp_principal`: this module
  belongs to the library, which never imports the server or its framework
  (``docs/design/library-north-star.md``, #2018, #3200).
- :func:`change_author` is the supported way for a caller to name who makes a
  change (#3200). It takes a name and an email, all that a recorded change
  carries.
- :func:`bound_principal` / :func:`current_principal` carry the resolved value
  across ``asyncio.to_thread`` on a contextvar (the same pattern as
  ``_okf_write``'s intent), and
  :class:`~markdown_vault_core.write_callback.WriteCallbackDispatcher` snapshots
  it into the queue item at ``fire()`` time so it survives the hop onto the
  dispatcher thread.

External identity semantics: ``docs/design/reference/authenticated-subjects.md``.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Iterator


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is performing a write, resolved once at the MCP tool edge.

    Attributes:
        subject: Stable authenticated identifier (OIDC ``sub`` or the mapped
            bearer subject), or ``None`` when the caller is unattributable.
        display_name: Human-readable name from the configured name claim, or
            ``None`` when the claim is unconfigured or absent.
        email: Email address from the configured email claim, or ``None``.
        kind: ``"human"`` for a usable token ``sub`` the issuer does not
            mark as an application's and the operator does not declare one;
            ``"service"`` for a caller identified only by client ID, whose
            token the issuer marks as issued to an application, or whose
            subject the operator declares a service (#1480); ``"local"``
            without an attributable token.
    """

    subject: str | None
    display_name: str | None
    email: str | None
    kind: Literal["human", "service", "local"]

    def okf_actor(self, version: str) -> str:
        """Return the OKF provenance actor this principal stamps.

        ``human:<subject>`` for an authenticated human, else the tool actor
        ``markdown-vault-mcp/<version>`` — the exact rules of
        the design-§6 actor rules, expressed over the resolved value.

        Args:
            version: Package version used for the tool actor.
        """
        # Function-local, so that importing this module does not load the OKF
        # parser; config assembly imports it to register the claim keys.
        from markdown_vault_core._okf_write import tool_actor
        from markdown_vault_core.okf import _HUMAN_ACTOR_PREFIX

        if self.kind == "human" and self.subject:
            return f"{_HUMAN_ACTOR_PREFIX}{self.subject}"
        return tool_actor(version)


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
    the text: an OKF bundle's ``generated`` stamp does not take it.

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
    with bound_principal(
        Principal(
            subject=None,
            display_name=_given(name),
            email=_given(email),
            kind="local",
        )
    ):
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
