"""Unit tests for the Principal / identity layer (#1160).

Covers the frozen :class:`~markdown_vault_core._identity.Principal` value, its
OKF actor derivation, the contextvar binding helpers, and
:func:`~markdown_vault_core._identity.principal_from_claims` — including the
claim-extraction edge cases previously pinned on the git strategy's deleted
``_extract_claim`` (absent claim, empty string, non-string value, no
configured key, no token).

``test_subject.py`` covers reading the subject and claims from a request.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_core import _identity
from markdown_vault_core._identity import (
    Principal,
    bound_principal,
    configure_identity_claims,
    configure_service_subjects,
    current_principal,
    principal_from_claims,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _reset_identity_claims() -> Iterator[None]:
    """Isolate the module-level claim-key registration per test."""
    yield
    configure_identity_claims(name_claim=None, email_claim=None)
    configure_service_subjects(None)


@pytest.mark.small
class TestPrincipalOkfActor:
    """okf_actor implements the design-§6 actor rules."""

    def test_human_with_subject_is_human_actor(self) -> None:
        p = Principal(subject="peter", display_name=None, email=None, kind="human")
        assert p.okf_actor("1.2.3") == "human:peter"

    def test_local_kind_is_tool_actor(self) -> None:
        p = Principal(subject=None, display_name=None, email=None, kind="local")
        assert p.okf_actor("1.2.3") == "markdown-vault-mcp/1.2.3"

    def test_human_without_subject_is_tool_actor(self) -> None:
        """Defensive: a subject-less principal never stamps ``human:``."""
        p = Principal(subject=None, display_name="A", email=None, kind="human")
        assert p.okf_actor("1.2.3") == "markdown-vault-mcp/1.2.3"


@pytest.mark.small
class TestPrincipalContextVar:
    """bound_principal / current_principal mirror the OKF intent contextvar."""

    def test_unbound_is_none(self) -> None:
        assert current_principal() is None

    def test_bound_value_is_visible_and_reset(self) -> None:
        p = Principal(subject="s", display_name=None, email=None, kind="human")
        with bound_principal(p):
            assert current_principal() is p
        assert current_principal() is None

    def test_nested_bindings_restore_outer(self) -> None:
        outer = Principal(subject="o", display_name=None, email=None, kind="human")
        inner = Principal(subject="i", display_name=None, email=None, kind="human")
        with bound_principal(outer):
            with bound_principal(inner):
                assert current_principal() is inner
            assert current_principal() is outer


@pytest.mark.small
class TestPrincipalFromClaims:
    """principal_from_claims: subject rules + configured-claim extraction."""

    def test_authenticated_subject_makes_human_principal(self) -> None:
        p = principal_from_claims("peter", {"sub": "peter"})
        assert p.kind == "human"
        assert p.subject == "peter"

    def test_local_sentinel_makes_local_principal(self) -> None:
        """The auth-mode-none sentinel maps to kind='local', subject=None."""
        p = principal_from_claims("local", None)
        assert p.kind == "local"
        assert p.subject is None

    def test_no_subject_makes_local_principal(self) -> None:
        p = principal_from_claims(None, None)
        assert p.kind == "local"
        assert p.subject is None
        assert p.display_name is None
        assert p.email is None

    def test_configured_claims_populate_name_and_email(self) -> None:
        configure_identity_claims(name_claim="name", email_claim="email")
        p = principal_from_claims(
            "user123",
            {
                "sub": "user123",
                "name": "Alice Human",
                "email": "alice@humans.org",
            },
        )
        assert p == Principal(
            subject="user123",
            display_name="Alice Human",
            email="alice@humans.org",
            kind="human",
        )

    def test_unconfigured_claims_stay_none(self) -> None:
        """Without registered claim keys, name/email are never read."""
        p = principal_from_claims("user123", {"name": "Alice", "email": "a@b"})
        assert p.display_name is None
        assert p.email is None

    def test_absent_claim_is_none(self) -> None:
        configure_identity_claims(name_claim="name", email_claim="email")
        p = principal_from_claims("user123", {"sub": "user123"})
        assert p.display_name is None
        assert p.email is None

    def test_empty_string_claim_is_none(self) -> None:
        configure_identity_claims(name_claim="name", email_claim=None)
        assert principal_from_claims("user123", {"name": ""}).display_name is None

    def test_non_string_claim_is_none(self) -> None:
        configure_identity_claims(name_claim="email_verified", email_claim=None)
        assert (
            principal_from_claims("user123", {"email_verified": True}).display_name
            is None
        )

    def test_no_token_claims_none_is_handled(self) -> None:
        """get_claims() -> None (no token) yields None name/email."""
        configure_identity_claims(name_claim="name", email_claim="email")
        p = principal_from_claims("local", None)
        assert p.display_name is None
        assert p.email is None

    def test_claims_without_subject_still_populate_fields(self) -> None:
        """A token with claims but no usable subject keeps the claim fields.

        Matches the pre-#1160 behaviour where the git author claims and the
        OKF subject were independent reads: the commit author can come from
        the claims even when OKF attribution falls back to the tool actor.
        """
        configure_identity_claims(name_claim="name", email_claim=None)
        p = principal_from_claims(None, {"name": "Alice"})
        assert p.kind == "local"
        assert p.display_name == "Alice"


@pytest.mark.small
class TestConfigureIdentityClaims:
    def test_registration_is_read_by_resolution(self) -> None:
        configure_identity_claims(name_claim="nickname", email_claim=None)
        assert principal_from_claims("u", {"nickname": "Al"}).display_name == "Al"
        configure_identity_claims(name_claim=None, email_claim=None)
        assert principal_from_claims("u", {"nickname": "Al"}).display_name is None

    def test_module_state_is_set(self) -> None:
        configure_identity_claims(name_claim="a", email_claim="b")
        assert (_identity._name_claim, _identity._email_claim) == ("a", "b")


# ---------------------------------------------------------------------------
# A configured claim the token does not carry (#1331)
# ---------------------------------------------------------------------------


def _claim_lines(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """The claim diagnostic's records, matched on the event name."""
    return [r for r in caplog.records if "git_commit_claim_unusable" in r.message]


@pytest.mark.small
class TestAbsentCommitClaimIsReported:
    """The silent half of #1331: a configured claim that never arrives.

    The fallback itself is correct; what was missing is any signal that the
    operator's configured attribution is inert. It looks identical to a
    deployment that never configured it. The request-side resolver reports
    unusable configured claims so the two cases are distinguishable.
    """

    def test_absent_claim_warns_once_and_falls_back(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        configure_identity_claims(name_claim="name", email_claim=None)
        with caplog.at_level(logging.WARNING):
            first = principal_from_claims("sub-1", {"sub": "sub-1"})
            second = principal_from_claims("sub-1", {"sub": "sub-1"})
        assert first.display_name is None
        assert second.display_name is None
        lines = _claim_lines(caplog)
        assert len(lines) == 1, "one line per key per process, not one per write"
        assert lines[0].args[-1] == "absent"

    def test_an_empty_claim_is_reported_as_empty(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Present but empty has the same effect and a distinguishable cause."""
        configure_identity_claims(name_claim="name", email_claim=None)
        with caplog.at_level(logging.WARNING):
            principal_from_claims("sub-1", {"name": ""})
        assert _claim_lines(caplog)[0].args[-1] == "empty"

    def test_a_non_string_claim_is_reported_as_such(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        configure_identity_claims(name_claim="name", email_claim=None)
        with caplog.at_level(logging.WARNING):
            assert principal_from_claims("sub-1", {"name": 123}).display_name is None
        assert _claim_lines(caplog)[0].args[-1] == "not_a_string"

    def test_both_fields_are_reported_independently(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        configure_identity_claims(name_claim="name", email_claim="email")
        with caplog.at_level(logging.WARNING):
            principal_from_claims("sub-1", {"sub": "sub-1"})
        assert {r.args[0] for r in _claim_lines(caplog)} == {"display_name", "email"}

    def test_both_fields_on_the_same_claim_are_both_reported(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Dedup is per field, so a shared key cannot hide the second field."""
        configure_identity_claims(name_claim="name", email_claim="name")
        with caplog.at_level(logging.WARNING):
            principal_from_claims("sub-1", {"sub": "sub-1"})
        assert [r.args[0] for r in _claim_lines(caplog)] == ["display_name", "email"]

    def test_a_present_claim_says_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        configure_identity_claims(name_claim="name", email_claim=None)
        with caplog.at_level(logging.WARNING):
            assert principal_from_claims("sub-1", {"name": "Ada"}).display_name == "Ada"
        assert _claim_lines(caplog) == []

    def test_an_unauthenticated_caller_says_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """No token means no claims to be missing; the fallback is intended."""
        configure_identity_claims(name_claim="name", email_claim=None)
        with caplog.at_level(logging.WARNING):
            principal_from_claims(None, None)
        assert _claim_lines(caplog) == []

    def test_no_configured_claim_says_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        configure_identity_claims(name_claim=None, email_claim=None)
        with caplog.at_level(logging.WARNING):
            principal_from_claims("sub-1", {"sub": "sub-1"})
        assert _claim_lines(caplog) == []

    def test_reconfiguring_clears_the_warned_set(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A reconfiguration is a new question and deserves a fresh answer."""
        with caplog.at_level(logging.WARNING):
            configure_identity_claims(name_claim="name", email_claim=None)
            principal_from_claims("sub-1", {"sub": "sub-1"})
            configure_identity_claims(name_claim="name", email_claim=None)
            principal_from_claims("sub-1", {"sub": "sub-1"})
        assert len(_claim_lines(caplog)) == 2


@pytest.mark.small
class TestServicePrincipals:
    @pytest.mark.parametrize("subject", ["bearer-anon", "agent", "user:peter", "local"])
    async def test_real_bearer_verifier_is_not_human(self, subject: str) -> None:
        from mcp.server.auth.middleware.auth_context import auth_context_var
        from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

        from markdown_vault_mcp._auth import build_bearer_auth
        from markdown_vault_mcp._subject import (
            get_claims,
            get_subject,
            resolve_mcp_principal,
        )
        from markdown_vault_mcp.config_sections.server import ServerConfig

        verifier = build_bearer_auth(
            ServerConfig(bearer_token="test-only-1463", bearer_default_subject=subject)
        )
        assert verifier is not None
        token = await verifier.verify_token("test-only-1463")
        assert token is not None
        marker = auth_context_var.set(AuthenticatedUser(token))
        try:
            assert get_subject() == subject
            assert get_claims() == {"client_id": subject, "scopes": ["read", "write"]}
            principal = resolve_mcp_principal()
        finally:
            auth_context_var.reset(marker)
        assert principal == Principal(subject, None, None, "service")
        assert principal.okf_actor("test") == "markdown-vault-mcp/test"

    @pytest.mark.parametrize("sub", [None, "", 7, False, [], {}])
    def test_unusable_sub_never_promotes_client_identity(self, sub: Any) -> None:
        configure_identity_claims(name_claim="name", email_claim="email")
        principal = principal_from_claims(
            "client",
            {"sub": sub, "client_id": "client", "name": "Agent", "email": "a@b"},
        )
        assert principal == Principal("client", "Agent", "a@b", "service")

    def test_authenticated_local_sub_is_not_the_no_auth_sentinel(self) -> None:
        assert principal_from_claims("local", {"sub": "local"}).kind == "human"


@pytest.mark.small
class TestIssuerServiceMarkers:
    """A token the issuer marks as issued to an application is a service (#1480).

    Claim shapes follow ``docs/design/reference/authenticated-subjects.md``.
    """

    @pytest.mark.parametrize(
        "claims",
        [
            pytest.param({"sub": "app-1", "client_id": "app-1"}, id="cognito-authelia"),
            pytest.param({"sub": "app-1", "cid": "app-1"}, id="okta"),
            pytest.param({"sub": "app-1", "azp": "app-1"}, id="azp"),
            pytest.param(
                {"sub": "app-1@clients", "azp": "app-1", "gty": "client-credentials"},
                id="auth0",
            ),
            pytest.param(
                {"sub": "9f2c", "azp": "app-guid", "idtyp": "app"}, id="entra"
            ),
        ],
    )
    def test_application_token_is_a_service(self, claims: dict[str, Any]) -> None:
        principal = principal_from_claims(claims["sub"], claims)
        assert principal == Principal(claims["sub"], None, None, "service")
        assert principal.okf_actor("test") == "markdown-vault-mcp/test"

    @pytest.mark.parametrize(
        "claims",
        [
            pytest.param(
                {"sub": "user-7", "client_id": "app-1", "azp": "app-1"},
                id="user-token",
            ),
            pytest.param(
                {"sub": "user-7", "azp": "app-1", "gty": "authorization_code"},
                id="auth0-user",
            ),
            pytest.param(
                {"sub": "user-7", "azp": "app-1", "idtyp": "user"}, id="entra-user"
            ),
            pytest.param({"sub": "user-7", "idtyp": ["app"]}, id="non-string-marker"),
        ],
    )
    def test_user_token_stays_human(self, claims: dict[str, Any]) -> None:
        assert principal_from_claims("user-7", claims) == Principal(
            "user-7", None, None, "human"
        )


@pytest.mark.small
class TestDeclaredServiceSubjects:
    """A subject the operator declares is a service, whatever the token says (#1480)."""

    def test_declared_subject_is_a_service(self) -> None:
        configure_service_subjects(("4f7e-sa", "other"))
        principal = principal_from_claims(
            "4f7e-sa", {"sub": "4f7e-sa", "azp": "reporting-job"}
        )
        assert principal == Principal("4f7e-sa", None, None, "service")
        assert principal.okf_actor("test") == "markdown-vault-mcp/test"

    def test_declared_subject_keeps_git_attribution_claims(self) -> None:
        configure_identity_claims(name_claim="name", email_claim="email")
        configure_service_subjects(("4f7e-sa",))
        assert principal_from_claims(
            "4f7e-sa", {"sub": "4f7e-sa", "name": "Reports", "email": "r@example.org"}
        ) == Principal("4f7e-sa", "Reports", "r@example.org", "service")

    def test_configuring_logs_the_count_not_the_subjects(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO, logger="markdown_vault_core._identity"):
            configure_service_subjects(("4f7e-sa", "91ab-sa"))
        assert "service_subjects_configured count=2" in caplog.text
        assert "4f7e-sa" not in caplog.text

    def test_undeclared_subject_stays_human(self) -> None:
        configure_service_subjects(("4f7e-sa",))
        assert (
            principal_from_claims("user-7", {"sub": "user-7", "azp": "app"}).kind
            == "human"
        )

    def test_reconfiguring_replaces_the_list(self) -> None:
        configure_service_subjects(("4f7e-sa",))
        configure_service_subjects(None)
        assert principal_from_claims("4f7e-sa", {"sub": "4f7e-sa"}).kind == "human"
