"""Unit tests for the Principal value and how it is bound (#1160).

``test_token_identity.py`` covers making one from a request's token.
"""

from __future__ import annotations

import pytest

from markdown_vault_core._identity import (
    Principal,
    bound_principal,
    current_principal,
)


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
