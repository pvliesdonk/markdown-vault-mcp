"""Unit tests for the Principal / identity layer (#1160).

Covers the frozen :class:`~markdown_vault_mcp._identity.Principal` value, its
OKF actor derivation, the contextvar binding helpers, and
:func:`~markdown_vault_mcp._identity.resolve_mcp_principal` — including the
claim-extraction edge cases previously pinned on the git strategy's deleted
``_extract_claim`` (absent claim, empty string, non-string value, no
configured key, no token).

The monkeypatch targets are the ``markdown_vault_mcp._subject`` attributes —
enabled by the deliberate function-local imports in ``_identity`` (the same
pattern ``_okf_write`` uses).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_mcp import _identity
from markdown_vault_mcp._identity import (
    Principal,
    bound_principal,
    configure_identity_claims,
    configure_service_subjects,
    current_principal,
    resolve_mcp_principal,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _reset_identity_claims() -> Iterator[None]:
    """Isolate the module-level claim-key registration per test."""
    yield
    configure_identity_claims(name_claim=None, email_claim=None)
    configure_service_subjects(None)


def _patch_context(
    monkeypatch: pytest.MonkeyPatch,
    *,
    subject: str | None,
    claims: dict[str, Any] | None,
) -> None:
    monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: subject)
    monkeypatch.setattr("markdown_vault_mcp._subject.get_claims", lambda: claims)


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
class TestResolveMcpPrincipal:
    """resolve_mcp_principal: subject rules + configured-claim extraction."""

    def test_authenticated_subject_makes_human_principal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_context(monkeypatch, subject="peter", claims={"sub": "peter"})
        p = resolve_mcp_principal()
        assert p.kind == "human"
        assert p.subject == "peter"

    def test_local_sentinel_makes_local_principal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The auth-mode-none sentinel maps to kind='local', subject=None."""
        _patch_context(monkeypatch, subject="local", claims=None)
        p = resolve_mcp_principal()
        assert p.kind == "local"
        assert p.subject is None

    def test_no_subject_makes_local_principal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_context(monkeypatch, subject=None, claims=None)
        p = resolve_mcp_principal()
        assert p.kind == "local"
        assert p.subject is None
        assert p.display_name is None
        assert p.email is None

    def test_configured_claims_populate_name_and_email(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_identity_claims(name_claim="name", email_claim="email")
        _patch_context(
            monkeypatch,
            subject="user123",
            claims={
                "sub": "user123",
                "name": "Alice Human",
                "email": "alice@humans.org",
            },
        )
        p = resolve_mcp_principal()
        assert p == Principal(
            subject="user123",
            display_name="Alice Human",
            email="alice@humans.org",
            kind="human",
        )

    def test_unconfigured_claims_stay_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without registered claim keys, name/email are never read."""
        _patch_context(
            monkeypatch, subject="user123", claims={"name": "Alice", "email": "a@b"}
        )
        p = resolve_mcp_principal()
        assert p.display_name is None
        assert p.email is None

    def test_absent_claim_is_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        configure_identity_claims(name_claim="name", email_claim="email")
        _patch_context(monkeypatch, subject="user123", claims={"sub": "user123"})
        p = resolve_mcp_principal()
        assert p.display_name is None
        assert p.email is None

    def test_empty_string_claim_is_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        configure_identity_claims(name_claim="name", email_claim=None)
        _patch_context(monkeypatch, subject="user123", claims={"name": ""})
        assert resolve_mcp_principal().display_name is None

    def test_non_string_claim_is_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        configure_identity_claims(name_claim="email_verified", email_claim=None)
        _patch_context(monkeypatch, subject="user123", claims={"email_verified": True})
        assert resolve_mcp_principal().display_name is None

    def test_no_token_claims_none_is_handled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """get_claims() -> None (no token) yields None name/email."""
        configure_identity_claims(name_claim="name", email_claim="email")
        _patch_context(monkeypatch, subject="local", claims=None)
        p = resolve_mcp_principal()
        assert p.display_name is None
        assert p.email is None

    def test_claims_without_subject_still_populate_fields(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A token with claims but no usable subject keeps the claim fields.

        Matches the pre-#1160 behaviour where the git author claims and the
        OKF subject were independent reads: the commit author can come from
        the claims even when OKF attribution falls back to the tool actor.
        """
        configure_identity_claims(name_claim="name", email_claim=None)
        _patch_context(monkeypatch, subject=None, claims={"name": "Alice"})
        p = resolve_mcp_principal()
        assert p.kind == "local"
        assert p.display_name == "Alice"


@pytest.mark.small
class TestOkfResolversPreferBoundPrincipal:
    """_okf_write's resolvers use the bound Principal when one exists (#1160).

    The context-reading fallback path is pinned — unmodified — by
    ``tests/test_okf_write_stamp.py``; these tests cover the new preferred branch.
    """

    def test_resolve_human_subject_uses_principal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from markdown_vault_mcp._okf_write import resolve_human_subject

        monkeypatch.setattr("markdown_vault_mcp._subject.get_subject", lambda: "other")
        p = Principal(subject="peter", display_name=None, email=None, kind="human")
        with bound_principal(p):
            assert resolve_human_subject() == "peter"

    def test_resolve_human_subject_local_principal_is_none(self) -> None:
        from markdown_vault_mcp._okf_write import resolve_human_subject

        p = Principal(subject=None, display_name=None, email=None, kind="local")
        with bound_principal(p):
            assert resolve_human_subject() is None


@pytest.mark.small
class TestConfigureIdentityClaims:
    def test_registration_is_read_by_resolution(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_context(monkeypatch, subject="u", claims={"nickname": "Al"})
        configure_identity_claims(name_claim="nickname", email_claim=None)
        assert resolve_mcp_principal().display_name == "Al"
        configure_identity_claims(name_claim=None, email_claim=None)
        assert resolve_mcp_principal().display_name is None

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
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_identity_claims(name_claim="name", email_claim=None)
        _patch_context(monkeypatch, subject="sub-1", claims={"sub": "sub-1"})
        with caplog.at_level(logging.WARNING):
            first = resolve_mcp_principal()
            second = resolve_mcp_principal()
        assert first.display_name is None
        assert second.display_name is None
        lines = _claim_lines(caplog)
        assert len(lines) == 1, "one line per key per process, not one per write"
        assert lines[0].args[-1] == "absent"

    def test_an_empty_claim_is_reported_as_empty(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Present but empty has the same effect and a distinguishable cause."""
        configure_identity_claims(name_claim="name", email_claim=None)
        _patch_context(monkeypatch, subject="sub-1", claims={"name": ""})
        with caplog.at_level(logging.WARNING):
            resolve_mcp_principal()
        assert _claim_lines(caplog)[0].args[-1] == "empty"

    def test_a_non_string_claim_is_reported_as_such(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_identity_claims(name_claim="name", email_claim=None)
        _patch_context(monkeypatch, subject="sub-1", claims={"name": 123})
        with caplog.at_level(logging.WARNING):
            assert resolve_mcp_principal().display_name is None
        assert _claim_lines(caplog)[0].args[-1] == "not_a_string"

    def test_both_fields_are_reported_independently(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_identity_claims(name_claim="name", email_claim="email")
        _patch_context(monkeypatch, subject="sub-1", claims={"sub": "sub-1"})
        with caplog.at_level(logging.WARNING):
            resolve_mcp_principal()
        assert {r.args[0] for r in _claim_lines(caplog)} == {"display_name", "email"}

    def test_both_fields_on_the_same_claim_are_both_reported(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Dedup is per field, so a shared key cannot hide the second field."""
        configure_identity_claims(name_claim="name", email_claim="name")
        _patch_context(monkeypatch, subject="sub-1", claims={"sub": "sub-1"})
        with caplog.at_level(logging.WARNING):
            resolve_mcp_principal()
        assert [r.args[0] for r in _claim_lines(caplog)] == ["display_name", "email"]

    def test_a_present_claim_says_nothing(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_identity_claims(name_claim="name", email_claim=None)
        _patch_context(monkeypatch, subject="sub-1", claims={"name": "Ada"})
        with caplog.at_level(logging.WARNING):
            assert resolve_mcp_principal().display_name == "Ada"
        assert _claim_lines(caplog) == []

    def test_an_unauthenticated_caller_says_nothing(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No token means no claims to be missing; the fallback is intended."""
        configure_identity_claims(name_claim="name", email_claim=None)
        _patch_context(monkeypatch, subject=None, claims=None)
        with caplog.at_level(logging.WARNING):
            resolve_mcp_principal()
        assert _claim_lines(caplog) == []

    def test_no_configured_claim_says_nothing(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_identity_claims(name_claim=None, email_claim=None)
        _patch_context(monkeypatch, subject="sub-1", claims={"sub": "sub-1"})
        with caplog.at_level(logging.WARNING):
            resolve_mcp_principal()
        assert _claim_lines(caplog) == []

    def test_reconfiguring_clears_the_warned_set(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A reconfiguration is a new question and deserves a fresh answer."""
        _patch_context(monkeypatch, subject="sub-1", claims={"sub": "sub-1"})
        with caplog.at_level(logging.WARNING):
            configure_identity_claims(name_claim="name", email_claim=None)
            resolve_mcp_principal()
            configure_identity_claims(name_claim="name", email_claim=None)
            resolve_mcp_principal()
        assert len(_claim_lines(caplog)) == 2


@pytest.mark.small
class TestServicePrincipals:
    @pytest.mark.parametrize("subject", ["bearer-anon", "agent", "user:peter", "local"])
    async def test_real_bearer_verifier_is_not_human(self, subject: str) -> None:
        from mcp.server.auth.middleware.auth_context import auth_context_var
        from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

        from markdown_vault_mcp._auth import build_bearer_auth
        from markdown_vault_mcp._subject import get_claims, get_subject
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
    def test_unusable_sub_never_promotes_client_identity(
        self, monkeypatch: pytest.MonkeyPatch, sub: Any
    ) -> None:
        configure_identity_claims(name_claim="name", email_claim="email")
        _patch_context(
            monkeypatch,
            subject="client",
            claims={"sub": sub, "client_id": "client", "name": "Agent", "email": "a@b"},
        )
        principal = resolve_mcp_principal()
        assert principal == Principal("client", "Agent", "a@b", "service")

    def test_authenticated_local_sub_is_not_the_no_auth_sentinel(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_context(monkeypatch, subject="local", claims={"sub": "local"})
        assert resolve_mcp_principal().kind == "human"

    def test_bound_service_subject_cannot_attest_as_human(self) -> None:
        from markdown_vault_mcp._okf_write import (
            resolve_human_subject,
            resolve_verify_subject,
        )

        with bound_principal(Principal("service", None, None, "service")):
            assert resolve_human_subject() is None
            assert resolve_verify_subject() == "local"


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
    def test_application_token_is_a_service(
        self, monkeypatch: pytest.MonkeyPatch, claims: dict[str, Any]
    ) -> None:
        _patch_context(monkeypatch, subject=claims["sub"], claims=claims)
        principal = resolve_mcp_principal()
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
    def test_user_token_stays_human(
        self, monkeypatch: pytest.MonkeyPatch, claims: dict[str, Any]
    ) -> None:
        _patch_context(monkeypatch, subject="user-7", claims=claims)
        assert resolve_mcp_principal() == Principal("user-7", None, None, "human")

    def test_application_token_cannot_attest_as_human(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from markdown_vault_mcp._okf_write import resolve_human_subject

        _patch_context(
            monkeypatch, subject="app-1", claims={"sub": "app-1", "client_id": "app-1"}
        )
        with bound_principal(resolve_mcp_principal()):
            assert resolve_human_subject() is None


@pytest.mark.small
class TestDeclaredServiceSubjects:
    """A subject the operator declares is a service, whatever the token says (#1480)."""

    def test_declared_subject_is_a_service(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_service_subjects(("4f7e-sa", "other"))
        _patch_context(
            monkeypatch,
            subject="4f7e-sa",
            claims={"sub": "4f7e-sa", "azp": "reporting-job"},
        )
        principal = resolve_mcp_principal()
        assert principal == Principal("4f7e-sa", None, None, "service")
        assert principal.okf_actor("test") == "markdown-vault-mcp/test"

    def test_declared_subject_keeps_git_attribution_claims(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_identity_claims(name_claim="name", email_claim="email")
        configure_service_subjects(("4f7e-sa",))
        _patch_context(
            monkeypatch,
            subject="4f7e-sa",
            claims={"sub": "4f7e-sa", "name": "Reports", "email": "r@example.org"},
        )
        assert resolve_mcp_principal() == Principal(
            "4f7e-sa", "Reports", "r@example.org", "service"
        )

    def test_configuring_logs_the_count_not_the_subjects(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO, logger="markdown_vault_mcp._identity"):
            configure_service_subjects(("4f7e-sa", "91ab-sa"))
        assert "service_subjects_configured count=2" in caplog.text
        assert "4f7e-sa" not in caplog.text

    def test_undeclared_subject_stays_human(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_service_subjects(("4f7e-sa",))
        _patch_context(
            monkeypatch, subject="user-7", claims={"sub": "user-7", "azp": "app"}
        )
        assert resolve_mcp_principal().kind == "human"

    def test_reconfiguring_replaces_the_list(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_context(monkeypatch, subject="4f7e-sa", claims={"sub": "4f7e-sa"})
        configure_service_subjects(("4f7e-sa",))
        configure_service_subjects(None)
        assert resolve_mcp_principal().kind == "human"

    def test_declared_subject_cannot_attest_as_human(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from markdown_vault_mcp._okf_write import resolve_human_subject

        configure_service_subjects(("4f7e-sa",))
        _patch_context(monkeypatch, subject="4f7e-sa", claims={"sub": "4f7e-sa"})
        with bound_principal(resolve_mcp_principal()):
            assert resolve_human_subject() is None
