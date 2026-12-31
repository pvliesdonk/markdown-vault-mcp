"""The server adds the state of its ``okf_verify`` tool to the vault's report."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import call, create_autospec

import pytest

from markdown_vault_core.okf import OkfState
from markdown_vault_core.vault import Vault
from markdown_vault_mcp._okf_report import capabilities_payload, stats_payload
from markdown_vault_mcp.config import ProjectConfig
from tests.fixtures.paths import ABSENT_DIR

if TYPE_CHECKING:
    from unittest.mock import Mock

pytestmark = pytest.mark.small

_STATE = OkfState(mode="auto", declared_version=None, active=False)
_OWN = {"read_semantics": {"active": False}, "stamp": {"configured": True}}
_ACTIVE = {"configured": True, "effective": True, "reason": "active"}


def _config(**fields: Any) -> ProjectConfig:
    return ProjectConfig(source_dir=ABSENT_DIR, **fields)


def _vault() -> Mock:
    vault: Mock = create_autospec(Vault, instance=True)
    vault.okf_capabilities.return_value = _OWN
    vault.okf_stats_report.return_value = {"stale_count": 2, "capabilities": _OWN}
    return vault


@pytest.mark.parametrize(
    ("verify", "read_only", "mode", "configured", "reason"),
    [
        ("elicit", False, "auto", True, "active"),
        ("trust-auth", False, "auto", True, "active"),
        ("off", False, "auto", False, "verify_off"),
        ("off", True, "auto", False, "verify_off"),
        ("elicit", True, "auto", True, "read_only"),
        ("elicit", True, "off", True, "okf_mode_off"),
        ("off", True, "off", False, "okf_mode_off"),
    ],
)
def test_verify_names_the_first_thing_that_hides_the_tool(
    verify: str, read_only: bool, mode: str, configured: bool, reason: str
) -> None:
    """The tool follows the general write policy, not a grant (#2380)."""
    config = _config(okf_verify=verify, read_only=read_only, okf_mode=mode)
    assert capabilities_payload(_vault(), config, _STATE)["verify"] == {
        "configured": configured,
        "effective": reason == "active",
        "reason": reason,
    }


def test_the_vaults_own_entries_come_from_the_given_snapshot() -> None:
    vault = _vault()
    report = capabilities_payload(vault, _config(), _STATE)
    assert report == {**_OWN, "verify": _ACTIVE}
    assert vault.okf_capabilities.mock_calls == [call(_STATE)]


def test_the_stats_section_keeps_its_counts() -> None:
    assert stats_payload(_vault(), _config()) == {
        "stale_count": 2,
        "capabilities": {**_OWN, "verify": _ACTIVE},
    }
