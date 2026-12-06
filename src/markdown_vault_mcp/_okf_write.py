"""OKF enforced-write layer runtime (#964): request-scoped actor + enrichment.

The enforced-write layer (design §6) stamps ``generated`` provenance on concept
writes, attributing it to the authenticated identity, and keeps ``verified`` as
history (OKF 0.3 §5.3; #2405).
That identity is a FastMCP request-context dependency (``get_subject``), so it is
resolvable only inside a tool handler — but the write path runs deep under
``asyncio.to_thread``. The actor (and a *suppress* flag for ``okf_verify``, which
records a verification and must not restamp ``generated``) therefore travel via
a contextvar: ``asyncio.to_thread`` copies the current context into its worker, so
a value set around the ``to_thread`` call is visible to the enricher. This mirrors
the auth-mode contextvar in ``_subject``.

What the spec requires of the ``generated`` / ``verified`` stamps written here
(actor convention, timestamp form) is in ``docs/design/reference/okf-v0.2.md``;
the stamps' departure from it is #1372.

Actor resolution rules (design §6):

- ``human:<subject>`` for a principal classified as human by the identity layer.
- a tool actor ``markdown-vault-mcp/<version>`` otherwise (service credentials,
  unauthenticated callers, or a non-tool write with no request identity).

Those rules are applied once, in :mod:`markdown_vault_mcp._identity` —
including that a caller without a token has no human identity even when
``get_subject()`` returns the no-auth sentinel ``"local"``. An actual token
subject with that spelling is distinct. This module reads a ``Principal``
and never the request context directly (#1231); a second copy of the rules is a second thing to keep
in agreement.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from typing import TYPE_CHECKING, Protocol

from markdown_vault_mcp._identity import current_principal, resolve_mcp_principal
from markdown_vault_mcp.okf import apply_okf_write_stamp, is_written_concept

if TYPE_CHECKING:
    from collections.abc import Iterator

    from markdown_vault_mcp.okf import BundleMembership, OkfDetector
    from markdown_vault_mcp.types import WriteOperation

logger = logging.getLogger(__name__)

#: The subject recorded for an unattributable elicit-mode verification. Shares
#: its spelling with the ``get_subject()`` sentinel that :mod:`._identity`
#: treats as *no human identity*, but the role here is the opposite: this is a
#: value deliberately stamped (``human:local``), not one detected and
#: discarded. Kept separate so narrowing one never silently moves the other.
_LOCAL_SUBJECT = "local"


class OkfWriteEnrich(Protocol):
    """The ``DocumentManager`` write-enrichment hook's call shape."""

    def __call__(
        self,
        text: str,
        operation: WriteOperation,
        *,
        path: str,
        stored: str | None = None,
    ) -> str:
        """Return *text* as it should land.

        Args:
            text: The full note text the write would save.
            operation: The write operation.
            path: The vault-relative path being written, which with *text*
                decides whether the file is a concept (OKF 0.3 §3.2).
            stored: The note's text on disk before the write, or ``None``
                for a new note.
        """
        ...


@dataclass(frozen=True)
class OkfWriteIntent:
    """The current request's OKF write intent, carried across ``to_thread``.

    Attributes:
        actor: The provenance actor to stamp (``human:<subject>`` or a tool actor).
        suppress: When ``True`` the enricher is a no-op — used by ``okf_verify``,
            which records a verification and must not restamp ``generated``.
    """

    actor: str
    suppress: bool = False


_intent_var: ContextVar[OkfWriteIntent | None] = ContextVar(
    "okf_write_intent", default=None
)


@contextmanager
def okf_write_intent(intent: OkfWriteIntent) -> Iterator[None]:
    """Bind *intent* for the duration of a write, resetting it afterward.

    Enter this **before** the ``asyncio.to_thread`` write call so the copied
    worker context sees it.
    """
    token = _intent_var.set(intent)
    try:
        yield
    finally:
        _intent_var.reset(token)


@contextmanager
def okf_write_suppressed() -> Iterator[None]:
    """Bind a suppressing intent so the enricher is a no-op for the duration.

    For writes that must not restamp ``generated`` — the one-shot migration
    transforms (mechanical rewrites) and ``okf_verify`` (a verification, not a
    generation; OKF 0.3 §5.2). Enter it **before** the ``asyncio.to_thread``
    write call.
    """
    with okf_write_intent(OkfWriteIntent(actor="", suppress=True)):
        yield


def current_okf_intent() -> OkfWriteIntent | None:
    """Return the current request's :class:`OkfWriteIntent`, or ``None``."""
    return _intent_var.get()


@lru_cache(maxsize=1)
def package_version() -> str:
    """Return the installed package version, or ``"unknown"`` if undeterminable."""
    try:
        return _pkg_version("markdown-vault-mcp")
    except PackageNotFoundError:  # pragma: no cover - packaging edge
        return "unknown"


def tool_actor(version: str) -> str:
    """The non-human provenance actor: ``markdown-vault-mcp/<version>``."""
    return f"markdown-vault-mcp/{version}"


def resolve_human_subject() -> str | None:
    """Return the authenticated human subject, or ``None`` if unattributable.

    Used by ``okf_verify`` to decide whether a verification is attributable
    (``None`` for service credentials or when no human subject is present).

    Prefers the principal bound at the tool edge (#1160), whose ``kind``
    distinguishes human attribution from a service identifier. With none bound —
    a driver that
    is not the MCP server, or a call outside ``write_identity_scope`` — it
    resolves one from the request context rather than re-deriving the rules
    here, so the rule that decides what counts as a human subject — including
    the ``"local"`` sentinel — is applied in exactly one place (#1231).
    """
    principal = current_principal()
    if principal is None:
        principal = resolve_mcp_principal()
    return principal.subject if principal.kind == "human" else None


def resolve_verify_subject() -> str:
    """Return the subject to stamp once an elicit-mode review is confirmed.

    The human principal's subject when present, else the ``local`` sentinel. Under
    ``OKF_VERIFY=elicit`` the elicitation — not the token — is the
    human-presence proof, so a human using no auth or a service credential
    records an attributable ``human:local`` entry after confirming through the client UI.
    """
    return resolve_human_subject() or _LOCAL_SUBJECT


def build_okf_write_enrich(
    *,
    okf_write: bool,
    detector: OkfDetector,
    version: str,
    membership: BundleMembership,
) -> OkfWriteEnrich | None:
    """Build the ``DocumentManager`` write-enrichment hook, or ``None`` when off.

    Returns ``None`` (zero overhead, no detector probe) when ``okf_write`` is
    disabled. Otherwise returns a callable that, for ``write`` / ``edit`` of a
    concept while the server's own OKF actions are on (the grant keeps them on
    whatever the declaration says, #2487), stamps ``generated`` provenance and
    carries the stored note's ``verified`` across in place of the written
    text's — unless the current request carries a suppressing
    :class:`OkfWriteIntent` (``okf_verify``). A concept is a non-reserved
    ``.md`` file whose written frontmatter has a non-empty ``type`` (OKF 0.3
    §3.2); every other file, reserved ones and files whose block does not
    parse included, is returned as given (#2486).

    Args:
        okf_write: The ``OKF_WRITE`` operator flag.
        detector: The vault's OKF detector (server-actions probe).
        version: The package version for the tool actor default.
        membership: Judges whether a written path is part of the bundle, so
            a write through a link into a dot folder is not stamped (#2683).

    Returns:
        The enrichment callable, or ``None``.
    """
    if not okf_write:
        return None
    default_actor = tool_actor(version)

    def enrich(
        text: str,
        operation: WriteOperation,
        *,
        path: str,
        stored: str | None = None,
    ) -> str:
        if operation not in ("write", "edit"):
            return text
        intent = current_okf_intent()
        if intent is not None and intent.suppress:
            return text
        if not detector.state().server_actions_active:
            return text
        if not is_written_concept(path, text, membership):
            # The stamp is for concepts (OKF north star, #2486): any other
            # file, reserved ones included, is written as given.
            return text
        actor = intent.actor if intent is not None else default_actor
        return apply_okf_write_stamp(
            text, actor=actor, now=datetime.now(UTC), stored=stored
        )

    return enrich
