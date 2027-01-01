"""The push-webhook endpoints of GitHub (#530) and GitLab (#1178).

The two hosts share one handler and differ in how a delivery authenticates
and names its event.  So the credential checks are tested per host, on
``WebhookProvider.verify``; the handler's answers once, through GitHub's
provider; and the mounting of the routes on a bare server.

The handler runs the vault's pull in a worker thread, which is why the tests
of a push that reaches a vault are medium and the others are small.
``test_webhook_push_retry.py`` sends deliveries to a whole server over real
repositories.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
from typing import TYPE_CHECKING, Any
from unittest.mock import create_autospec

import httpx
import pytest
from fastmcp import FastMCP
from starlette.requests import Request

from markdown_vault_core.exceptions import ConfigurationError
from markdown_vault_core.git import PullResult
from markdown_vault_core.vault import Vault
from markdown_vault_mcp import domain
from markdown_vault_mcp._webhooks import (
    GITLAB_TIMESTAMP_TOLERANCE_S,
    WebhookProvider,
    _process_push,
    _verify_gitlab_signature,
    github_provider,
    gitlab_hmac_key,
    gitlab_provider,
    make_webhook_handler,
    register_webhook_routes,
    webhook_routes_active,
)
from markdown_vault_mcp.config import ProjectConfig
from tests.fixtures.webhooks import GITHUB_SECRET, PUSH_BODY, github_headers

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from pathlib import Path

    from starlette.responses import JSONResponse

    from markdown_vault_core.git import PullOutcome

_LOGGER = "markdown_vault_mcp._webhooks"

# A GitLab signing token is `whsec_` + standard base64 of the raw HMAC key.
# The tests sign with the key, as GitLab's own verification example does;
# signing with the token's text was the bug this shape exists to catch.
_SIGNING_KEY = b"\x9a" * 32
_SIGNING_TOKEN = "whsec_" + base64.b64encode(_SIGNING_KEY).decode()
_SECRET_TOKEN = "not-a-real-gitlab-token"
_DELIVERY = "0d8c2f4e-1a3b-4c5d-8e9f-0a1b2c3d4e5f"
#: ASGI hands a header over decoded as latin-1, so a client can put this in one.
_NON_ASCII = "caf\xe9"


def _gitlab_headers(
    event: str = "Push Hook",
    *,
    body: bytes = PUSH_BODY,
    key: bytes = _SIGNING_KEY,
    sent: int | None = None,
) -> dict[str, str]:
    """Return the headers GitLab 19 sends with *body*, signed with *key*."""
    timestamp = int(time.time()) if sent is None else sent
    signed = f"{_DELIVERY}.{timestamp}.".encode() + body
    digest = hmac.new(key, signed, hashlib.sha256).digest()
    return {
        "webhook-id": _DELIVERY,
        "webhook-timestamp": str(timestamp),
        "webhook-signature": f"v1,{base64.b64encode(digest).decode()}",
        "X-Gitlab-Event": event,
        "X-Gitlab-Event-UUID": "delivery-2",
    }


# ---------------------------------------------------------------------------
# Whether a delivery authenticates
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestAGitHubDeliveryAuthenticates:
    """``X-Hub-Signature-256`` is the HMAC of the body, in hex."""

    def test_a_signed_delivery_is_accepted(self) -> None:
        assert github_provider(GITHUB_SECRET).verify(github_headers(), PUSH_BODY)

    @pytest.mark.parametrize(
        "headers",
        [
            pytest.param({}, id="no-signature"),
            pytest.param(
                {
                    "X-Hub-Signature-256": hmac.new(
                        GITHUB_SECRET.encode(), PUSH_BODY, hashlib.sha256
                    ).hexdigest()
                },
                id="no-prefix",
            ),
            pytest.param(github_headers(secret="another"), id="another-secret"),
            pytest.param(github_headers(body=b"another body"), id="another-body"),
            pytest.param({"X-Hub-Signature-256": f"sha256={_NON_ASCII}"}, id="latin-1"),
        ],
    )
    def test_any_other_is_refused(self, headers: dict[str, str]) -> None:
        assert github_provider(GITHUB_SECRET).verify(headers, PUSH_BODY) is False


@pytest.mark.small
class TestAGitLabSignatureAuthenticates:
    """The Standard Webhooks signature, over the id, the timestamp and the body."""

    @staticmethod
    def _verify(headers: Mapping[str, str], body: bytes = PUSH_BODY) -> bool:
        return gitlab_provider(_SIGNING_TOKEN, None).verify(headers, body)

    def test_a_signed_delivery_is_accepted(self) -> None:
        assert self._verify(_gitlab_headers()) is True

    def test_one_valid_signature_among_several_is_enough(self) -> None:
        headers = _gitlab_headers()
        another = _gitlab_headers(key=b"\x11" * 32)["webhook-signature"]
        headers["webhook-signature"] = (
            f"{another} {headers['webhook-signature']} {another}"
        )
        assert self._verify(headers) is True

    def test_another_body_is_refused(self) -> None:
        assert self._verify(_gitlab_headers(), b'{"ref": "refs/heads/x"}') is False

    @pytest.mark.parametrize(
        ("header", "value"),
        [
            pytest.param("webhook-id", "another-delivery", id="another-id"),
            pytest.param("webhook-timestamp", "yesterday", id="no-number"),
            pytest.param("webhook-signature", f"v1,{_NON_ASCII}", id="latin-1"),
        ],
    )
    def test_a_changed_header_is_refused(self, header: str, value: str) -> None:
        assert self._verify(_gitlab_headers() | {header: value}) is False

    def test_a_delivery_given_a_newer_time_is_refused(self) -> None:
        headers = _gitlab_headers(sent=int(time.time()) - 60)
        headers["webhook-timestamp"] = str(int(time.time()))
        assert self._verify(headers) is False

    def test_another_version_of_the_signature_is_refused(self) -> None:
        headers = _gitlab_headers()
        signature = headers["webhook-signature"].removeprefix("v1,")
        assert self._verify(headers | {"webhook-signature": f"v2,{signature}"}) is False

    @pytest.mark.parametrize(
        "missing", ["webhook-id", "webhook-timestamp", "webhook-signature"]
    )
    def test_a_missing_header_is_refused(self, missing: str) -> None:
        headers = _gitlab_headers()
        del headers[missing]
        assert self._verify(headers) is False

    @pytest.mark.parametrize(
        "key",
        [
            pytest.param(b"\x11" * 32, id="another-key"),
            pytest.param(_SIGNING_TOKEN.encode(), id="the-text-of-the-token"),
        ],
    )
    def test_a_signature_made_with_another_key_is_refused(self, key: bytes) -> None:
        assert self._verify(_gitlab_headers(key=key)) is False

    @pytest.mark.parametrize(
        ("skew", "accepted"),
        [
            (-GITLAB_TIMESTAMP_TOLERANCE_S - 1, False),
            (-GITLAB_TIMESTAMP_TOLERANCE_S, True),
            (GITLAB_TIMESTAMP_TOLERANCE_S, True),
            (GITLAB_TIMESTAMP_TOLERANCE_S + 1, False),
        ],
    )
    def test_a_delivery_is_accepted_only_near_the_time_it_was_sent(
        self, skew: int, accepted: bool
    ) -> None:
        """A captured delivery cannot be replayed later, nor one be post-dated."""
        now = 1_800_000_000
        headers = _gitlab_headers(sent=now + skew)
        assert (
            _verify_gitlab_signature(PUSH_BODY, _SIGNING_KEY, headers, now=now)
            is accepted
        )

    def test_the_server_reads_the_clock_for_it(self) -> None:
        stale = int(time.time()) - GITLAB_TIMESTAMP_TOLERANCE_S - 60
        assert self._verify(_gitlab_headers(sent=stale)) is False


@pytest.mark.small
class TestAGitLabSecretTokenAuthenticates:
    """The plain ``X-Gitlab-Token``, all that GitLab below 19.0 offers."""

    @pytest.mark.parametrize(
        ("headers", "accepted"),
        [
            pytest.param({"X-Gitlab-Token": _SECRET_TOKEN}, True, id="the-token"),
            pytest.param({"X-Gitlab-Token": "wrong"}, False, id="another"),
            pytest.param({"X-Gitlab-Token": ""}, False, id="empty"),
            pytest.param({"X-Gitlab-Token": _NON_ASCII}, False, id="latin-1"),
            pytest.param({}, False, id="none"),
        ],
    )
    def test_only_the_token_itself_is_accepted(
        self, headers: dict[str, str], accepted: bool
    ) -> None:
        provider = gitlab_provider(None, _SECRET_TOKEN)
        assert provider.verify(headers, PUSH_BODY) is accepted

    def test_a_signature_is_refused_when_only_the_secret_token_is_configured(
        self,
    ) -> None:
        provider = gitlab_provider(None, _SECRET_TOKEN)
        assert provider.verify(_gitlab_headers(), PUSH_BODY) is False

    def test_it_is_refused_when_only_a_signing_token_is_configured(self) -> None:
        """Configuring the strong form does not leave the weak one open."""
        provider = gitlab_provider(_SIGNING_TOKEN, None)
        assert provider.verify({"X-Gitlab-Token": _SECRET_TOKEN}, PUSH_BODY) is False

    def test_either_form_is_accepted_when_both_are_configured(self) -> None:
        """So a live webhook can move from one to the other without a gap."""
        provider = gitlab_provider(_SIGNING_TOKEN, _SECRET_TOKEN)
        assert provider.verify({"X-Gitlab-Token": _SECRET_TOKEN}, PUSH_BODY) is True
        assert provider.verify(_gitlab_headers(), PUSH_BODY) is True


@pytest.mark.small
class TestTheKeyInASigningToken:
    """The token holds the key as base64, behind ``whsec_``."""

    def test_either_base64_alphabet_is_read(self) -> None:
        """GitLab documents the standard one; the operator cannot re-issue it."""
        key = bytes([0xFB, 0xFF, 0x3E, 0x00, 0xD2, 0x7F]) * 4
        standard = base64.b64encode(key).decode()
        url_safe = base64.urlsafe_b64encode(key).decode()
        assert standard != url_safe
        assert gitlab_hmac_key(f"whsec_{standard}") == key
        assert gitlab_hmac_key(f"whsec_{url_safe}") == key

    def test_a_token_without_the_prefix_is_read_with_a_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            key = gitlab_hmac_key(_SIGNING_TOKEN.removeprefix("whsec_"))
        assert key == _SIGNING_KEY
        assert [r.getMessage() for r in caplog.records] == [
            "gitlab_signing_token_unprefixed prefix='whsec_'"
        ]

    @pytest.mark.parametrize(
        ("token", "problem"),
        [
            pytest.param("whsec_pass word!", "is not a GitLab signing", id="text"),
            pytest.param("whsec_", "decodes to an empty key", id="empty"),
        ],
    )
    def test_a_token_that_holds_no_key_is_refused(
        self, token: str, problem: str
    ) -> None:
        """An empty key would authenticate every forged delivery."""
        with pytest.raises(ConfigurationError, match=problem):
            gitlab_provider(token, None)


# ---------------------------------------------------------------------------
# What the handler answers
# ---------------------------------------------------------------------------


async def _handle(
    provider: WebhookProvider, headers: Mapping[str, str], body: bytes = PUSH_BODY
) -> JSONResponse:
    """Return *provider*'s response to a POST, before it is sent."""

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": body, "more_body": False}

    wire = [(k.lower().encode(), v.encode("latin-1")) for k, v in headers.items()]
    request = Request({"type": "http", "method": "POST", "headers": wire}, receive)
    response: JSONResponse = await make_webhook_handler(provider)(request)
    return response


async def _no_request() -> dict[str, Any]:
    """Stand in for the request a response is sent after; nothing reads it."""
    raise AssertionError("the response read the request")


async def _answer(
    provider: WebhookProvider, headers: Mapping[str, str], body: bytes = PUSH_BODY
) -> tuple[int, Any]:
    """Return the status and the JSON *provider*'s handler answers a POST with."""
    response = await _handle(provider, headers, body)
    return response.status_code, json.loads(response.body)


def _logged(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    return [(r.levelname, r.getMessage()) for r in caplog.records if r.name == _LOGGER]


@pytest.fixture
def serve() -> Iterator[Callable[..., None]]:
    """Make a vault the one the routes reach, until the test ends."""
    yield domain.set_vault_singleton
    domain.set_vault_singleton(None)


@pytest.mark.small
class TestADeliveryToAServerWithoutAVault:
    """Only a push looks for the vault, so only a push is answered 503."""

    @pytest.mark.parametrize(
        ("headers", "delivery"),
        [
            pytest.param(github_headers(secret="another"), "delivery-1", id="wrong"),
            pytest.param(
                {"X-Hub-Signature-256": f"sha256={_NON_ASCII}"}, "unknown", id="latin-1"
            ),
        ],
    )
    async def test_one_github_did_not_sign_is_answered_401(
        self, caplog: pytest.LogCaptureFixture, headers: dict[str, str], delivery: str
    ) -> None:
        with caplog.at_level(logging.DEBUG, logger=_LOGGER):
            answer = await _answer(github_provider(GITHUB_SECRET), headers)
        assert answer == (401, {"error": "invalid signature"})
        assert _logged(caplog) == [
            (
                "WARNING",
                "webhook_invalid_credentials kind=github_webhook "
                f"delivery_id={delivery}",
            )
        ]

    async def test_one_gitlab_did_not_sign_is_answered_401(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.DEBUG, logger=_LOGGER):
            answer = await _answer(
                gitlab_provider(_SIGNING_TOKEN, None),
                _gitlab_headers(key=b"\x11" * 32),
            )
        assert answer == (401, {"error": "invalid signature"})
        assert _logged(caplog) == [
            (
                "WARNING",
                "webhook_invalid_credentials kind=gitlab_webhook "
                "delivery_id=delivery-2",
            )
        ]

    async def test_githubs_ping_is_answered(self) -> None:
        answer = await _answer(github_provider(GITHUB_SECRET), github_headers("ping"))
        assert answer == (200, {"ok": True, "message": "pong"})

    async def test_another_event_of_github_is_ignored(self) -> None:
        answer = await _answer(github_provider(GITHUB_SECRET), github_headers("issues"))
        assert answer == (200, {"ok": True, "message": "event ignored"})

    @pytest.mark.parametrize("event", ["Issue Hook", "ping", ""])
    async def test_another_event_of_gitlab_is_ignored(self, event: str) -> None:
        """It has no ping either: its "Test" button sends a real push."""
        answer = await _answer(
            gitlab_provider(_SIGNING_TOKEN, None), _gitlab_headers(event)
        )
        assert answer == (200, {"ok": True, "message": "event ignored"})

    async def test_a_push_before_the_vault_is_there_is_answered_503(self) -> None:
        answer = await _answer(github_provider(GITHUB_SECRET), github_headers())
        assert answer == (503, {"error": "vault not initialised"})

    async def test_a_push_to_a_server_without_a_vault_is_answered_503(
        self, serve: Callable[..., None]
    ) -> None:
        """The reason names a folder, so the answer leaves it out (#3076)."""
        serve(None, unavailable="no folder /srv/vault")
        answer = await _answer(github_provider(GITHUB_SECRET), github_headers())
        assert answer == (503, {"error": "vault not initialised"})


def _pulled(outcome: PullOutcome, *, applied: bool, received: int = 0) -> PullResult:
    return PullResult(
        applied=applied,
        revisions_received=received,
        revision_before="aaa",
        revision_after="bbb" if received else "aaa",
        outcome=outcome,
    )


def _vault(pulled: PullResult) -> Any:
    """Return a vault that records its calls and whose pull gives *pulled*."""
    vault = create_autospec(Vault, instance=True)
    vault.force_pull.return_value = pulled
    return vault


def _calls(vault: Any) -> list[tuple[str, dict[str, Any]]]:
    return [(name, kwargs) for name, _args, kwargs in vault.method_calls]


def _whole_delivery(kind: str) -> list[tuple[str, dict[str, Any]]]:
    """Return the calls of a delivery whose pull ran, in their order."""
    return [
        ("force_pull", {}),
        ("reconcile_index_with_revision", {"source": kind}),
        ("retry_pending_push", {}),
    ]


class TestAPushIsAnsweredBeforeItIsActedOn:
    """A host stops waiting after 10 seconds, whatever the pull needs (#3238)."""

    @pytest.mark.small
    async def test_the_answer_waits_for_no_pull(
        self, serve: Callable[[Vault], None]
    ) -> None:
        vault = _vault(_pulled("advanced", applied=True, received=1))
        serve(vault)

        response = await _handle(github_provider(GITHUB_SECRET), github_headers())

        assert response.status_code == 202
        assert json.loads(response.body) == {"ok": True, "message": "accepted"}
        assert _calls(vault) == []

    @pytest.mark.medium  # The pull runs in a worker thread.
    @pytest.mark.parametrize(
        ("provider", "headers", "kind"),
        [
            pytest.param(
                github_provider(GITHUB_SECRET),
                github_headers,
                "github_webhook",
                id="github",
            ),
            pytest.param(
                gitlab_provider(_SIGNING_TOKEN, None),
                _gitlab_headers,
                "gitlab_webhook",
                id="gitlab",
            ),
        ],
    )
    async def test_the_work_follows_once_the_answer_is_sent(
        self,
        serve: Callable[[Vault], None],
        provider: WebhookProvider,
        headers: Callable[[], dict[str, str]],
        kind: str,
    ) -> None:
        vault = _vault(_pulled("advanced", applied=True, received=1))
        serve(vault)
        calls_when_sent: list[Any] = []

        async def send(message: Any) -> None:
            if message["type"] == "http.response.body":
                assert not message.get("more_body")
                calls_when_sent.extend(_calls(vault))

        response = await _handle(provider, headers())
        await response({"type": "http"}, _no_request, send)

        assert calls_when_sent == []
        assert _calls(vault) == _whole_delivery(kind)


@pytest.mark.small
class TestAPushReachesTheVault:
    """A pull, then the index, then a pending push; the log says how it went."""

    @pytest.mark.parametrize(
        ("outcome", "received"),
        [("advanced", 2), ("merged", 1), ("conflicts_kept", 1), ("up_to_date", 0)],
    )
    def test_a_pull_that_worked_is_logged(
        self,
        caplog: pytest.LogCaptureFixture,
        outcome: PullOutcome,
        received: int,
    ) -> None:
        """Also with nothing new, which retries a reindex that was lost (#1532)."""
        vault = _vault(_pulled(outcome, applied=True, received=received))

        with caplog.at_level(logging.INFO, logger=_LOGGER):
            _process_push(vault, "github_webhook", "delivery-1")

        assert _calls(vault) == _whole_delivery("github_webhook")
        assert _logged(caplog) == [
            (
                "INFO",
                f"webhook_push_processed kind=github_webhook commits_pulled={received} "
                "delivery_id=delivery-1",
            )
        ]

    @pytest.mark.parametrize(
        "outcome",
        [
            "blocked_by_unrecorded_changes",
            "not_combined",
            "unrelated_history",
            "remote_unreachable",
            "no_remote",
        ],
    )
    def test_a_pull_that_failed_is_logged(
        self,
        caplog: pytest.LogCaptureFixture,
        outcome: PullOutcome,
    ) -> None:
        """The index still follows: such a pull can have moved the vault (#1532)."""
        vault = _vault(_pulled(outcome, applied=False))

        with caplog.at_level(logging.INFO, logger=_LOGGER):
            _process_push(vault, "github_webhook", "delivery-1")

        assert _calls(vault) == _whole_delivery("github_webhook")
        assert _logged(caplog) == [
            (
                "WARNING",
                "webhook_force_pull_not_applied kind=github_webhook "
                f"reason={outcome} delivery_id=delivery-1",
            )
        ]

    @pytest.mark.parametrize(
        ("outcome", "event"),
        [
            ("pull_disabled", "webhook_pull_disabled"),
            ("no_history", "webhook_no_history"),
        ],
    )
    def test_a_vault_with_nothing_to_pull_from_is_named_in_the_log(
        self,
        caplog: pytest.LogCaptureFixture,
        outcome: PullOutcome,
        event: str,
    ) -> None:
        """Nothing was pulled, so nothing follows the pull (#1128)."""
        vault = _vault(_pulled(outcome, applied=False))

        with caplog.at_level(logging.INFO, logger=_LOGGER):
            _process_push(vault, "github_webhook", "delivery-1")

        assert _calls(vault) == [("force_pull", {})]
        assert _logged(caplog) == [
            ("WARNING", f"{event} kind=github_webhook delivery_id=delivery-1")
        ]

    def test_a_pull_that_raises_is_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        vault = _vault(_pulled("up_to_date", applied=True))
        vault.force_pull.side_effect = RuntimeError("the pull broke")

        with caplog.at_level(logging.INFO, logger=_LOGGER):
            _process_push(vault, "github_webhook", "delivery-1")

        assert _calls(vault) == [("force_pull", {})]
        assert _logged(caplog) == [
            (
                "ERROR",
                "webhook_force_pull_raised kind=github_webhook delivery_id=delivery-1",
            )
        ]
        assert caplog.records[0].exc_info

    @pytest.mark.parametrize(
        ("step", "event"),
        [
            ("reconcile_index_with_revision", "reindex_after_pull_failed"),
            ("retry_pending_push", "push_retry_after_pull_failed"),
        ],
    )
    @pytest.mark.parametrize(
        "pulled",
        [
            pytest.param(_pulled("merged", applied=True, received=1), id="pulled"),
            pytest.param(_pulled("not_combined", applied=False), id="not-pulled"),
        ],
    )
    def test_a_later_step_that_raises_does_not_stop_the_next(
        self,
        caplog: pytest.LogCaptureFixture,
        step: str,
        event: str,
        pulled: PullResult,
    ) -> None:
        vault = _vault(pulled)
        getattr(vault, step).side_effect = RuntimeError("the step broke")

        with caplog.at_level(logging.ERROR, logger=_LOGGER):
            _process_push(vault, "github_webhook", "delivery-1")

        assert _calls(vault) == _whole_delivery("github_webhook")
        assert _logged(caplog) == [("ERROR", f"{event} kind=github_webhook")]
        assert caplog.records[0].exc_info


# ---------------------------------------------------------------------------
# Which routes a server has
# ---------------------------------------------------------------------------

_GITHUB = {"github_webhook_secret": GITHUB_SECRET}
_GITLAB_SIGNED = {"gitlab_webhook_signing_token": _SIGNING_TOKEN}
_GITLAB_PLAIN = {"gitlab_webhook_secret_token": _SECRET_TOKEN}
_REMOTE = {"git_repo_url": "https://example.invalid/vault.git"}


def _config(root: Path, settings: dict[str, str]) -> ProjectConfig:
    return ProjectConfig(source_dir=root, **settings)  # type: ignore[arg-type]


@pytest.mark.small
@pytest.mark.parametrize(
    ("settings", "transport", "active"),
    [
        (_GITHUB, "http", True),
        (_GITHUB, "sse", True),
        (_GITHUB, "stdio", False),
        ({}, "http", False),
        ({}, "stdio", False),
    ],
)
def test_a_delivery_can_arrive_only_with_a_credential_over_http(
    absent_dir: Path, settings: dict[str, str], transport: str, active: bool
) -> None:
    """The file watcher and the sync tool stand down on the same answer (#1263)."""
    assert webhook_routes_active(_config(absent_dir, settings), transport) is active


@pytest.mark.small
class TestTheRoutesOfAServer:
    """Each host's route exists when that host's credential is set."""

    @staticmethod
    async def _statuses(server: FastMCP) -> tuple[int, int]:
        """Return what each host's route answers an event that is no push."""
        transport = httpx.ASGITransport(app=server.http_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://x") as http:
            github = await http.post(
                "/github-webhook", content=PUSH_BODY, headers=github_headers("issues")
            )
            gitlab = await http.post(
                "/gitlab-webhook",
                content=PUSH_BODY,
                headers=_gitlab_headers("Issue Hook")
                | {"X-Gitlab-Token": _SECRET_TOKEN},
            )
        return github.status_code, gitlab.status_code

    @pytest.mark.parametrize(
        ("settings", "transport", "statuses"),
        [
            pytest.param(_GITHUB, "http", (200, 404), id="github"),
            pytest.param(_GITLAB_SIGNED, "http", (404, 200), id="gitlab-signed"),
            pytest.param(_GITLAB_PLAIN, "http", (404, 200), id="gitlab-plain"),
            pytest.param(_GITHUB, "stdio", (404, 404), id="stdio"),
        ],
    )
    async def test_a_credential_mounts_its_own_hosts_route(
        self,
        absent_dir: Path,
        settings: dict[str, str],
        transport: str,
        statuses: tuple[int, int],
    ) -> None:
        server = FastMCP("webhooks")
        config = _config(absent_dir, settings | _REMOTE)
        register_webhook_routes(server, config, transport)
        assert await self._statuses(server) == statuses

    @pytest.mark.parametrize(
        ("settings", "transport", "lines"),
        [
            pytest.param(_GITHUB | _REMOTE, "http", [], id="nothing-to-say"),
            pytest.param(
                _GITHUB,
                "http",
                ["webhook_inert reason=no_managed_remote"],
                id="no-remote",
            ),
            pytest.param(
                _GITHUB,
                "stdio",
                ["webhook_transport_inert transport=stdio"],
                id="no-http",
            ),
            pytest.param({}, "stdio", [], id="no-credential"),
            pytest.param(
                _GITLAB_PLAIN | _REMOTE,
                "http",
                ["gitlab_webhook_secret_token_only hint=configure_signing_token"],
                id="gitlab-plain-alone",
            ),
            pytest.param(
                _GITLAB_SIGNED | _GITLAB_PLAIN | _REMOTE,
                "http",
                [],
                id="gitlab-both-forms",
            ),
        ],
    )
    def test_a_credential_that_does_little_is_named_at_startup(
        self,
        absent_dir: Path,
        caplog: pytest.LogCaptureFixture,
        settings: dict[str, str],
        transport: str,
        lines: list[str],
    ) -> None:
        config = _config(absent_dir, settings)
        with caplog.at_level(logging.INFO, logger=_LOGGER):
            register_webhook_routes(FastMCP("webhooks"), config, transport)
        assert _logged(caplog) == [("WARNING", line) for line in lines]
