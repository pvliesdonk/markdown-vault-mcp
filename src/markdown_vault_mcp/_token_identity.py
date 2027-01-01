"""Classify the caller of a request from its token (#1160, #3200).

:func:`principal_from_claims` turns a request's subject and token claims into
the :class:`Principal` who asks for it, applying the claim keys registered via
:func:`configure_identity_claims` and the subjects registered via
:func:`configure_service_subjects`. It is the only place these rules live
(#1231). Reading the request is
:func:`markdown_vault_mcp._subject.resolve_mcp_principal`'s part.

External identity semantics: ``docs/design/reference/authenticated-subjects.md``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Collection
    from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is asking, resolved once at the MCP tool edge (#1160).

    Credentials (``GIT_TOKEN``) and permissions (``read_only``) are left out:
    they are configuration of the service, not properties of the caller. The
    library is never given one. It is told the name and email to record a
    change under, and who wrote a text, each by its own operation.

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

    @property
    def human_subject(self) -> str | None:
        """The subject when it is a person's, ``None`` for any other caller."""
        return self.subject if self.kind == "human" else None


# The OIDC claim keys used for display_name/email resolution. Registered once
# at startup (config assembly) via ``configure_identity_claims``; module-level
# because the claim keys are deployment configuration, not per-request state.
_name_claim: str | None = None
_email_claim: str | None = None

#: ``(field, key)`` pairs already reported unusable, so the diagnostic below
#: is one line per field per process rather than one per write. Keyed on the
#: pair, not the key alone: both fields may be configured to the same claim,
#: and each deserves its own line. Cleared whenever the configured keys
#: change, so a reconfiguration gets a fresh answer.
_warned_absent_claims: set[tuple[str, str]] = set()

#: Token subjects the operator declares are applications (#1480), for issuers
#: whose client-credentials tokens carry no marker. Deployment configuration,
#: registered once at startup like the claim keys.
_service_subjects: frozenset[str] = frozenset()

#: Claims that carry the requesting client's ID: RFC 9068's ``client_id``,
#: OIDC's ``azp`` and Okta's ``cid``. A ``sub`` equal to one of them is the
#: issuer naming the application itself as the subject (#1480).
_CLIENT_ID_CLAIMS = ("client_id", "azp", "cid")

#: ``(claim, value)`` pairs an issuer puts only in a token issued to an
#: application: Entra ID's ``idtyp`` and Auth0's grant type ``gty`` (#1480).
_APPLICATION_TOKEN_MARKERS = (("idtyp", "app"), ("gty", "client-credentials"))


def configure_identity_claims(
    *, name_claim: str | None, email_claim: str | None
) -> None:
    """Register the OIDC claim keys used to resolve display name and email.

    Called once during config assembly with the
    ``GIT_COMMIT_NAME_CLAIM`` / ``GIT_COMMIT_EMAIL_CLAIM`` settings so
    :func:`principal_from_claims` knows which claims to read.

    Args:
        name_claim: Claim key for the human-readable display name, or ``None``
            when unconfigured.
        email_claim: Claim key for the email address, or ``None``.
    """
    global _name_claim, _email_claim
    _name_claim = name_claim
    _email_claim = email_claim
    _warned_absent_claims.clear()


def configure_service_subjects(subjects: Collection[str] | None) -> None:
    """Register the token subjects the operator declares are applications.

    Called once during config assembly with the ``SERVICE_SUBJECTS``
    setting. A token whose ``sub`` is listed resolves to a ``"service"``
    principal in :func:`principal_from_claims`, whatever its claims say.

    Args:
        subjects: The declared ``sub`` values, or ``None`` for none.
    """
    global _service_subjects
    _service_subjects = frozenset(subjects or ())
    if _service_subjects:
        # The count, never the values: an operator can confirm the list took
        # effect without subjects reaching the log.
        logger.info("service_subjects_configured count=%s", len(_service_subjects))


def _claim_value(claims: dict[str, Any] | None, key: str | None) -> str | None:
    """Return the non-empty string value of *key* in *claims*, else ``None``."""
    if key is None or claims is None:
        return None
    value = claims.get(key)
    return value if isinstance(value, str) and value else None


def _resolve_claim(
    claims: dict[str, Any] | None, key: str | None, field: str
) -> str | None:
    """Read a configured claim, reporting once when it is not usable.

    An operator who configures ``GIT_COMMIT_NAME_CLAIM`` has asked for
    attribution deliberately. When the claim is not in the access token the
    commit silently falls back to the static identity, which looks exactly
    like a deployment that never configured it. Report the unusable claim
    here, where the request token is available (#1331).

    Only fires for an authenticated caller: with no token there are no claims
    to be missing, and the fallback is the intended behaviour.

    Args:
        claims: The token claims, or ``None`` when there is no token.
        key: The configured claim key, or ``None`` when none is configured.
        field: The identity field being resolved, for the log line.

    Returns:
        The claim value, or ``None`` when it is absent, empty, or not a
        string; the log line says which.
    """
    value = _claim_value(claims, key)
    if value is not None or key is None or claims is None:
        return value
    if (field, key) not in _warned_absent_claims:
        _warned_absent_claims.add((field, key))
        logger.warning(
            "git_commit_claim_unusable field=%s claim=%s state=%s "
            "detail=static_identity_fallback",
            field,
            key,
            _claim_state(claims, key),
        )
    return None


def _claim_state(claims: dict[str, Any], key: str) -> str:
    """Name why a configured claim was unusable, for the diagnostic line."""
    if key not in claims:
        return "absent"
    return "empty" if claims[key] == "" else "not_a_string"


def _is_application_token(claims: dict[str, Any]) -> bool:
    """Return whether *claims* belong to an application rather than a person.

    True without a usable ``sub`` (the client-ID fallback), and when the
    issuer marks the token as an application's. The check needs no
    knowledge of the issuer. A ``sub`` equal to the client's ID can still be
    a person's where an issuer lets client and user IDs collide, which
    RFC 9700 tells it to prevent. Tokens without a marker, including the
    service accounts some issuers mint, are not application tokens here;
    :func:`principal_from_claims` still makes them services when
    :func:`configure_service_subjects` lists their subject (#1480; the
    issuer survey is in ``docs/design/reference/authenticated-subjects.md``).
    """
    sub = _claim_value(claims, "sub")
    if sub is None:
        return True
    if any(_claim_value(claims, key) == sub for key in _CLIENT_ID_CLAIMS):
        return True
    return any(claims.get(key) == value for key, value in _APPLICATION_TOKEN_MARKERS)


def principal_from_claims(
    subject: str | None, claims: dict[str, Any] | None
) -> Principal:
    """Classify an authenticated caller as a :class:`Principal`.

    The caller supplies what its request says about identity; the MCP server
    does so in :func:`markdown_vault_mcp._subject.resolve_mcp_principal`.
    A usable token ``sub`` retains human attribution unless the issuer marks
    the token as issued to an application: its ``sub`` equals the client's
    ID, or it carries Entra ID's ``idtyp: app`` or Auth0's
    ``gty: client-credentials``, or the operator lists its subject in
    :func:`configure_service_subjects` (#1480). Such a token, and a client-ID
    fallback (static and mapped bearer credentials), is a service identity.
    Without an attributable token the principal is local. Display name and
    email are read from the token claims using the keys registered via
    :func:`configure_identity_claims` (non-empty strings only); a configured
    claim an authenticated caller's token does not carry is reported once
    per process (#1331).

    Args:
        subject: The request's authenticated identifier, or ``None``.
        claims: The token's claims, or ``None`` when there is no token. A
            *subject* without a token is not an authenticated one.

    Returns:
        The classified principal. Never ``None`` — an unauthenticated caller
        resolves to a ``"local"`` principal with every field ``None``.
    """
    display_name = _resolve_claim(claims, _name_claim, "display_name")
    email = _resolve_claim(claims, _email_claim, "email")
    if subject and claims is not None:
        return Principal(
            subject=subject,
            display_name=display_name,
            email=email,
            kind=(
                "service"
                if subject in _service_subjects or _is_application_token(claims)
                else "human"
            ),
        )
    return Principal(subject=None, display_name=display_name, email=email, kind="local")
