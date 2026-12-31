"""Push-event webhook handlers for GitHub (#530) and GitLab (#1178).

Both hosts notify the same thing — "the remote moved" — and the response is
identical: ``force_pull``, a reconcile of the index with HEAD (#1532), then a
retry of any push a write left pending (#2506). Only the envelope
differs, so :class:`WebhookProvider` holds the per-host parts (how a delivery
authenticates, which header names the event and the delivery id) and
:func:`make_webhook_handler` holds the one shared body.

Each host gets its own route, mounted only when that host's credentials are
set and the transport is HTTP/SSE:

- ``POST /github-webhook`` — ``MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET``
- ``POST /gitlab-webhook`` — ``MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN``
  and/or ``MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SECRET_TOKEN``

Integration points
------------------
- :func:`register_webhook_routes` — the whole mounting decision; the one
  call ``server.py``'s wiring block makes.
- :func:`webhook_routes_active` — the predicate behind that decision, shared
  with the file-watcher gate so both agree on whether a delivery can arrive
  at all (#1263).
- :func:`github_provider` / :func:`gitlab_provider` — build a provider from
  configured credentials.
- :func:`make_webhook_handler` — handler factory; produces the callable
  passed to ``mcp.custom_route()``.
- :func:`_verify_github_signature` / :func:`_verify_gitlab_signature` — pure
  credential checks, separate so tests can exercise them without a live
  HTTP server.
- :func:`get_vault_singleton` — reaches the live Vault from the module
  singleton set by the lifespan factory, since these handlers run outside
  FastMCP's ``Depends(get_vault)`` injection.

Neither host sends a failed delivery again on its own. What each does after a
non-2xx answer, with sources:
``docs/design/reference/webhook-delivery-failures.md``.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse

from markdown_vault_mcp.domain import get_vault_singleton
from markdown_vault_mcp.exceptions import ConfigurationError
from markdown_vault_mcp.git.types import (
    PULL_OUTCOME_NO_HISTORY,
    PULL_OUTCOME_PULL_DISABLED,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from starlette.requests import Request

logger = logging.getLogger(__name__)

#: How far `webhook-timestamp` may sit from now, in seconds, before a GitLab
#: signing-token delivery is rejected. GitLab's documentation requires a
#: freshness check without naming a window ("validate that the timestamp in
#: `webhook-timestamp` is recent"); 300 s is the Standard Webhooks convention
#: GitLab implements. Applied in both directions, so a clock ahead of ours is
#: rejected the same as one behind.
GITLAB_TIMESTAMP_TOLERANCE_S = 300


@dataclass(frozen=True)
class WebhookProvider:
    """The host-specific half of a push-webhook delivery.

    Attributes:
        name: Log prefix and route identity, e.g. ``"github_webhook"``.
        verify: Returns ``True`` when the delivery's headers and body
            authenticate against the configured credentials.
        event_header: Header naming the event type.
        push_event: Value of *event_header* that means "the remote moved".
        delivery_id_header: Header carrying the host's per-delivery id, used
            only for log correlation.
        ping_event: Value of *event_header* the host sends as a handshake,
            answered with a 200 and no pull. ``None`` for hosts that have no
            such event — GitLab's "Test" button sends a real ``Push Hook``.
    """

    name: str
    verify: Callable[[Mapping[str, str], bytes], bool]
    event_header: str
    push_event: str
    delivery_id_header: str
    ping_event: str | None = None


def _credentials_match(expected: str, provided: str | None) -> bool:
    """Constant-time comparison of two header-shaped values that never raises.

    ``hmac.compare_digest`` refuses two ``str`` operands when either holds a
    non-ASCII character, and ASGI hands header values through as latin-1
    decoded text. A hostile client can therefore put one byte above 0x7f in a
    signature header and turn this module's documented 401 into an unhandled
    500, since ``handle`` calls ``verify`` outside any exception guard.

    Comparing encoded bytes keeps the timing property and makes such a value
    simply fail to match. Every value that could legitimately match — a hex
    digest, a base64 digest, a configured token — is ASCII, so the encoding
    is byte-identical to the wire for anything that matters.

    Args:
        expected: The value computed or configured on this side.
        provided: The value the request presented, or ``None``.

    Returns:
        ``True`` only when both are present and equal.
    """
    if provided is None:
        return False
    return hmac.compare_digest(expected.encode(), provided.encode())


def _verify_github_signature(
    payload: bytes,
    secret: str,
    signature_header: str | None,
) -> bool:
    """Return ``True`` when *signature_header* matches the HMAC-SHA256 of *payload*.

    GitHub signs every webhook delivery with
    ``X-Hub-Signature-256: sha256=<hex>``.  This function validates that
    header using a constant-time comparison so the secret cannot be
    recovered via a timing side-channel.

    Args:
        payload: Raw request body bytes.
        secret: Shared secret configured via
            ``MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET``.
        signature_header: Value of the ``X-Hub-Signature-256`` header, or
            ``None`` when the header is absent.

    Returns:
        ``True`` when the signature is valid; ``False`` in all other cases
        (missing header, wrong prefix, digest mismatch).
    """
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    provided = signature_header[len("sha256=") :]
    expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return _credentials_match(expected, provided)


def _timestamp_is_fresh(raw: str, *, now: float | None = None) -> bool:
    """Return ``True`` when *raw* is a Unix second count within the tolerance.

    A signature that never expires can be captured and replayed forever, so
    GitLab's documentation requires this check before the payload is
    processed. The comparison is symmetric: a timestamp from the future is as
    suspect as a stale one, since only clock skew explains it.

    Args:
        raw: Value of the ``webhook-timestamp`` header. The only caller
            checks the header is present first, so this is never ``None``.
        now: Current Unix time; injected by tests.

    Returns:
        ``True`` when *raw* parses as an integer within
        :data:`GITLAB_TIMESTAMP_TOLERANCE_S` of *now*.
    """
    try:
        sent = int(raw)
    except ValueError:
        return False
    reference = time.time() if now is None else now
    return abs(reference - sent) <= GITLAB_TIMESTAMP_TOLERANCE_S


#: GitLab prefixes a generated signing token with this; the rest is the
#: base64-encoded HMAC key. Stripped before decoding, per GitLab's own
#: verification example.
GITLAB_SIGNING_TOKEN_PREFIX = "whsec_"


def _decode_base64_either_alphabet(body: str) -> bytes:
    """Decode *body* as base64, accepting the standard or URL-safe alphabet.

    GitLab's documented examples decode with `Base64.strict_decode64` and
    `base64.b64decode`, both of which are the standard alphabet, so that is
    tried first. The URL-safe fallback exists because the token is a value
    this server does not control and cannot re-issue: if any GitLab edition
    emits `-`/`_`, a strict-only decode would refuse to start the server
    rather than authenticate a delivery it could have verified.

    The fallback introduces no ambiguity. A token valid under both alphabets
    contains only characters they share, so both decodes agree; a token valid
    under just one is decoded by that one; a token valid under neither still
    raises.

    Args:
        body: The token with its ``whsec_`` prefix already removed.

    Returns:
        The decoded key bytes.

    Raises:
        ConfigurationError: If neither alphabet decodes *body*.
    """
    # Fold the two URL-safe characters onto their standard counterparts, then
    # decode once with validation. `urlsafe_b64decode` has no `validate`
    # parameter, so a two-decoder version could not reject a malformed token
    # as strictly on the fallback path as on the primary one.
    normalized = body.replace("-", "+").replace("_", "/")
    try:
        return base64.b64decode(normalized, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ConfigurationError(
            "MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN is not a GitLab "
            "signing token: the part after 'whsec_' must be base64, and this "
            f"value does not decode ({exc}). Copy the token GitLab shows when "
            "you select 'Generate signing token'."
        ) from exc


def gitlab_hmac_key(signing_token: str) -> bytes:
    """Decode a GitLab signing token to the raw bytes used as the HMAC key.

    GitLab generates the token as ``whsec_`` followed by a standard-base64
    key, and its verification example decodes that to raw bytes *before*
    computing the HMAC — the token text itself is not the key. Signing with
    the text produces a digest that never matches a real delivery, so this
    conversion is the difference between working and rejecting every push.

    Called once when the provider is built, so a token that cannot be a key
    is an error at startup rather than a 401 per delivery.

    Args:
        signing_token: The value copied from GitLab's **Generate signing
            token** button.

    Returns:
        The raw HMAC key bytes.

    Raises:
        ConfigurationError: If the token does not decode as base64, or
            decodes to an empty key.
    """
    if not signing_token.startswith(GITLAB_SIGNING_TOKEN_PREFIX):
        # Not fatal: the prefix is GitLab's convention, not part of the key,
        # and a future version could change it. It is a strong signal the
        # wrong value was pasted, so say so once rather than silently
        # authenticating nothing. GitLab generates this value; copy it from
        # 'Generate signing token' rather than inventing one — a self-chosen
        # string authenticates no delivery.
        logger.warning(
            "gitlab_signing_token_unprefixed prefix=%r",
            GITLAB_SIGNING_TOKEN_PREFIX,
        )
    body = signing_token.removeprefix(GITLAB_SIGNING_TOKEN_PREFIX)
    key = _decode_base64_either_alphabet(body)

    if not key:
        # `whsec_` alone decodes cleanly to b"", and HMAC accepts an empty
        # key — the route would mount with a key anyone can guess, so every
        # forged delivery would authenticate. Refuse rather than serve a
        # webhook that authenticates nothing.
        raise ConfigurationError(
            "MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN decodes to an "
            "empty key, which would authenticate any delivery. Copy the "
            "token GitLab shows when you select 'Generate signing token'."
        )
    return key


def _verify_gitlab_signature(
    payload: bytes,
    hmac_key: bytes,
    headers: Mapping[str, str],
    *,
    now: float | None = None,
) -> bool:
    """Return ``True`` when the Standard Webhooks signature authenticates.

    GitLab 19.0+ signs deliveries following the Standard Webhooks
    specification: the HMAC-SHA256 covers ``{webhook-id}.{webhook-timestamp}.``
    followed by the raw body — *not* the body alone — and the digest is
    base64, behind a ``v1,`` prefix. The header is documented as possibly
    carrying several space-separated signatures, so every candidate is
    checked and each comparison is constant-time.

    Args:
        payload: Raw request body bytes.
        hmac_key: Raw key bytes from :func:`gitlab_hmac_key` — the decoded
            signing token, not its text.
        headers: Request headers; ``webhook-id``, ``webhook-timestamp`` and
            ``webhook-signature`` are all inputs to the check.
        now: Current Unix time; injected by tests.

    Returns:
        ``True`` when a signature matches and the timestamp is fresh;
        ``False`` otherwise, including any header missing.
    """
    signature_header = headers.get("webhook-signature")
    webhook_id = headers.get("webhook-id")
    timestamp = headers.get("webhook-timestamp")
    if not signature_header or not webhook_id or not timestamp:
        return False
    if not _timestamp_is_fresh(timestamp, now=now):
        return False

    signed = f"{webhook_id}.{timestamp}.".encode() + payload
    digest = hmac.new(hmac_key, signed, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode()

    matched = False
    for candidate in signature_header.split():
        version, _, provided = candidate.partition(",")
        if version == "v1" and _credentials_match(expected, provided):
            matched = True
    return matched


def _verify_gitlab_secret_token(secret_token: str, provided: str | None) -> bool:
    """Return ``True`` when the plain ``X-Gitlab-Token`` header matches.

    GitLab's original webhook authentication, and the only one available
    below 19.0. It sends the shared secret in clear text rather than proving
    knowledge of it, so it offers no payload integrity and no replay
    protection — GitLab itself no longer recommends it for new webhooks. The
    comparison is still constant-time.

    Args:
        secret_token: Value of
            ``MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SECRET_TOKEN``.
        provided: Value of the ``X-Gitlab-Token`` header, or ``None``.

    Returns:
        ``True`` when the header is present and matches.
    """
    return _credentials_match(secret_token, provided)


def github_provider(secret: str) -> WebhookProvider:
    """Build the GitHub provider from its configured secret.

    Args:
        secret: Value of ``MARKDOWN_VAULT_MCP_GITHUB_WEBHOOK_SECRET``.

    Returns:
        A :class:`WebhookProvider` for ``POST /github-webhook``.
    """

    def verify(headers: Mapping[str, str], body: bytes) -> bool:
        return _verify_github_signature(
            body, secret, headers.get("X-Hub-Signature-256")
        )

    return WebhookProvider(
        name="github_webhook",
        verify=verify,
        event_header="X-GitHub-Event",
        push_event="push",
        delivery_id_header="X-GitHub-Delivery",
        ping_event="ping",
    )


def gitlab_provider(
    signing_token: str | None,
    secret_token: str | None,
) -> WebhookProvider:
    """Build the GitLab provider from whichever credentials are configured.

    Both forms may be set at once, which is what makes a migration possible:
    the signing token is tried first, and a delivery still authenticating with
    the legacy header keeps working until the webhook is reconfigured.

    Args:
        signing_token: Value of
            ``MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SIGNING_TOKEN``; GitLab 19.0+.
        secret_token: Value of
            ``MARKDOWN_VAULT_MCP_GITLAB_WEBHOOK_SECRET_TOKEN``; the plain-text
            form, and the only one older GitLab offers.

    Returns:
        A :class:`WebhookProvider` for ``POST /gitlab-webhook``.
    """

    hmac_key = gitlab_hmac_key(signing_token) if signing_token else None

    def verify(headers: Mapping[str, str], body: bytes) -> bool:
        if hmac_key is not None and _verify_gitlab_signature(body, hmac_key, headers):
            return True
        if not secret_token:
            return False
        return _verify_gitlab_secret_token(secret_token, headers.get("X-Gitlab-Token"))

    return WebhookProvider(
        name="gitlab_webhook",
        verify=verify,
        event_header="X-Gitlab-Event",
        push_event="Push Hook",
        delivery_id_header="X-Gitlab-Event-UUID",
    )


def _reconcile_after_pull(vault: Any, provider_name: str) -> None:
    """Reindex when the index does not yet reflect the pulled HEAD (#1532).

    Runs synchronously — intended to be called inside
    ``asyncio.to_thread`` from the async webhook handler.  Level-triggered:
    it compares HEAD with the head the index last reflected rather than
    asking whether this pull moved it, so a reindex an earlier delivery or
    pull-loop tick lost is retried here.

    Failure is logged at ERROR and not re-raised so callers can answer for
    the pull alone: the commits did arrive, and the next reconcile makes up
    for the lost reindex without another delivery.

    Args:
        vault: Live :class:`~markdown_vault_mcp.vault.Vault`.
        provider_name: Log prefix identifying the host.
    """
    try:
        vault.reconcile_index_with_revision(source=provider_name)
    except Exception:
        # The next reconcile (pull-loop tick, delivery, sync_now) retries.
        logger.error(
            "reindex_after_pull_failed kind=%s",
            provider_name,
            exc_info=True,
        )


def _retry_pending_push(vault: Any, provider_name: str) -> None:
    """Push what a write left pending, now that the delivery has pulled (#2506).

    Runs synchronously, inside ``asyncio.to_thread``, as the pull does.  It
    is the step the periodic pull's tick ends with: with that loop off, a
    push the remote rejected as behind otherwise waits for the next write.
    The store logs the attempt and reports it to sync health.

    Nothing here changes the delivery's answer.  A push the remote refuses
    is not the delivery's failure, and a non-200 would make the host record
    it as one; an unexpected error is logged at ERROR and dropped.

    Args:
        vault: Live :class:`~markdown_vault_mcp.vault.Vault`.
        provider_name: Log prefix identifying the host.
    """
    try:
        vault.retry_pending_push()
    except Exception:
        logger.error(
            "push_retry_after_pull_failed kind=%s",
            provider_name,
            exc_info=True,
        )


async def _process_push(vault: Any, name: str, delivery_id: str) -> JSONResponse:
    """Pull, reconcile the index with HEAD, and map the outcome to a status.

    Split out of the handler so the request-shaped concerns (authenticate,
    classify the event) stay separate from the git-shaped ones, and so each
    stays inside the project's complexity budget.

    ``force_pull`` runs regardless of ``is_queryable()``: it is a pure git
    operation with no FTS or vector-index dependency, and a delivery turned
    away while a large vault builds its first index would not come back.  The
    reconcile that follows defers on an unbuilt index; the boot reindex or a
    later reconcile covers the pulled tree.

    Every settled pull reconciles, including one reported as not applied: the
    index follows HEAD, not this pull's outcome (#1532), and an earlier
    reindex may have been lost or a commit may have arrived with no pull.

    Every settled pull is also followed by a retry of a push a write left
    pending (:func:`_retry_pending_push`), whatever the pull's outcome, as
    every tick of the periodic pull is.  The answer is the pull's alone.

    Args:
        vault: Live :class:`~markdown_vault_mcp.vault.Vault`.
        name: Provider name, used as the log prefix.
        delivery_id: The host's delivery id, for log correlation.

    Returns:
        200 when the delivery is settled — pulled, or nothing to pull; 503
        when the vault may still be behind, so the host lists it as failed.
    """
    try:
        pull_result = await asyncio.to_thread(vault.force_pull)
    except Exception:
        # The handler's contract is 401 / 200 / 503; an exception escaping
        # here would surface as an unhandled 500 with a traceback (#1128).
        # The vault may still be behind, so 503 rather than 200.
        logger.error(
            "webhook_force_pull_raised kind=%s delivery_id=%s",
            name,
            delivery_id,
            exc_info=True,
        )
        return JSONResponse({"error": "pull failed"}, status_code=503)

    if pull_result.outcome == PULL_OUTCOME_PULL_DISABLED:
        # A webhook credential set on a deployment with no managed remote
        # (#1128), or a vault a library caller built without a store
        # (#2504). Nothing was fetched and nothing can be: answer 200 so the
        # host does not record a failure on every push. Set
        # MARKDOWN_VAULT_MCP_GIT_REPO_URL (or unset the webhook credentials)
        # to fix.
        logger.warning(
            "webhook_pull_disabled kind=%s delivery_id=%s", name, delivery_id
        )
        return JSONResponse({"ok": True, "message": "pull disabled"})

    if pull_result.outcome == PULL_OUTCOME_NO_HISTORY:
        # A webhook credential and a token on a vault that keeps no history
        # (#2748). There is nothing to receive, now or later: answer 200 so
        # the host does not record a failure.
        logger.warning("webhook_no_history kind=%s delivery_id=%s", name, delivery_id)
        return JSONResponse({"ok": True, "message": "no history"})

    await asyncio.to_thread(_reconcile_after_pull, vault, name)
    await asyncio.to_thread(_retry_pending_push, vault, name)

    if not pull_result.applied:
        # The host lists the delivery as failed and does not send it again.
        # The next periodic pull or push tries again, or a person redelivers.
        logger.warning(
            "webhook_force_pull_not_applied kind=%s reason=%s delivery_id=%s",
            name,
            pull_result.outcome,
            delivery_id,
        )
        return JSONResponse(
            {"error": "pull not applied", "reason": pull_result.outcome},
            status_code=503,
        )

    logger.info(
        "webhook_push_processed kind=%s commits_pulled=%s delivery_id=%s",
        name,
        pull_result.revisions_received,
        delivery_id,
    )
    return JSONResponse(
        {
            "ok": True,
            "applied": pull_result.applied,
            "commits_pulled": pull_result.revisions_received,
        }
    )


def make_webhook_handler(provider: WebhookProvider) -> Callable[[Request], Any]:
    """Return a Starlette-compatible async handler for *provider*'s route.

    The returned handler:

    - Verifies the delivery with ``provider.verify``.
    - Returns 401 on invalid or absent credentials.
    - Returns 200 for the host's ping event, when it has one, and for
      any event that is not a push.
    - Returns 503 when the server has no vault: it has not yet initialised,
      or it started without one (#3076). The host then does not record the
      delivery as handled. The server logged the reason at startup.
    - Hands push events to :func:`_process_push`, which owns the pull, the
      conditional reindex, and the remaining status mapping.

    Args:
        provider: The host's envelope, from :func:`github_provider` or
            :func:`gitlab_provider`.

    Returns:
        An ``async`` callable compatible with ``mcp.custom_route()``.
    """

    async def handle(request: Request) -> JSONResponse:
        body = await request.body()
        name = provider.name
        delivery_id = request.headers.get(provider.delivery_id_header, "unknown")

        if not provider.verify(request.headers, body):
            logger.warning(
                "webhook_invalid_credentials kind=%s delivery_id=%s",
                name,
                delivery_id,
            )
            return JSONResponse({"error": "invalid signature"}, status_code=401)

        event = request.headers.get(provider.event_header, "")

        if provider.ping_event is not None and event == provider.ping_event:
            logger.info(
                "webhook_ping_received kind=%s delivery_id=%s", name, delivery_id
            )
            return JSONResponse({"ok": True, "message": "pong"})

        if event != provider.push_event:
            logger.debug(
                "webhook_event_ignored kind=%s event=%s delivery_id=%s",
                name,
                event,
                delivery_id,
            )
            return JSONResponse({"ok": True, "message": "event ignored"})

        try:
            vault = get_vault_singleton()
        except (RuntimeError, ConfigurationError):
            logger.info(
                "webhook_vault_not_initialised kind=%s delivery_id=%s",
                name,
                delivery_id,
            )
            return JSONResponse({"error": "vault not initialised"}, status_code=503)

        return await _process_push(vault, name, delivery_id)

    return handle


def webhook_routes_active(config: Any, transport: str) -> bool:
    """Return True when push-webhook routes are mounted on this transport.

    The one answer to "can a webhook delivery actually arrive here?", asked by
    :func:`register_webhook_routes` before it mounts anything and by the
    file-watcher gate before it stands down (#1263). Both used to answer it
    separately — the mounting site knew the transport and the gate did not, so
    a credential set under stdio mounted no route yet still disabled the
    watcher, leaving no external-change detection at all.

    Args:
        config: The project configuration; ``config.sync.webhook_configured``
            supplies the credential half.
        transport: The resolved transport name, as passed to ``make_server``.

    Returns:
        ``True`` when credentials are set *and* the transport can serve HTTP.
    """
    return bool(config.sync.webhook_configured) and transport != "stdio"


def register_webhook_routes(mcp: Any, config: Any, transport: str) -> None:
    """Mount each host's webhook route when its credentials are configured.

    Owns the whole decision — which routes exist, and every startup
    warning about a credential that is set but weak or inert — so
    ``server.py``'s wiring block makes one call rather than growing a second
    host's worth of branching.

    Nothing is mounted under stdio: there is no HTTP server to receive a POST,
    so the credentials have no effect there and a warning says so.

    Args:
        mcp: The ``FastMCP`` server to mount routes on.
        config: The project configuration; ``config.sync`` supplies the
            credentials and ``config.git`` the managed-remote check.
        transport: The resolved transport name.
    """
    if not webhook_routes_active(config, transport):
        if config.sync.webhook_configured:
            # Credentials set on a transport with no HTTP server to receive a
            # POST: no route mounts, so nothing can trigger a pull. Since
            # #1263 the file watcher covers change detection here rather than
            # standing down for a webhook that cannot deliver, but the
            # credential itself is still inert and the operator should hear it
            # once at startup rather than infer it from silence. Run with
            # --transport http to enable the endpoints, or unset the
            # credentials.
            logger.warning("webhook_transport_inert transport=%s", transport)
        return

    if not config.git.synchronises:
        # The routes still mount and answer 200, but every delivery is a
        # no-op: this deployment has no managed remote to pull from.  Say so
        # at startup rather than leaving the operator to infer it from
        # per-delivery logs (#1128). Set GIT_REPO_URL to enable sync, or
        # unset the webhook credentials to drop the endpoints.
        logger.warning("webhook_inert reason=no_managed_remote")

    if config.sync.github_webhook_secret:
        mcp.custom_route("/github-webhook", methods=["POST"])(
            make_webhook_handler(github_provider(config.sync.github_webhook_secret))
        )

    signing = config.sync.gitlab_webhook_signing_token
    secret = config.sync.gitlab_webhook_secret_token
    if signing or secret:
        if not signing:
            # Reachable only by choosing the weaker of two documented options,
            # which an operator on GitLab 19.0+ has no reason to do — so say it
            # once at startup rather than per delivery. The plain-text secret
            # token proves nothing about the body and cannot expire; set
            # GITLAB_WEBHOOK_SIGNING_TOKEN instead on GitLab 19.0+.
            logger.warning(
                "gitlab_webhook_secret_token_only hint=configure_signing_token"
            )
        mcp.custom_route("/gitlab-webhook", methods=["POST"])(
            make_webhook_handler(gitlab_provider(signing, secret))
        )
