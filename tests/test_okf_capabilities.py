"""Each OKF capability's configured and effective state, with its reason (#1432)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client

from markdown_vault_mcp._okf_capabilities import OkfCapabilityGrants, capability_report
from markdown_vault_mcp.exceptions import InvalidRequestError
from markdown_vault_mcp.okf import OkfState
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.server_factory import make_server

if TYPE_CHECKING:
    from pathlib import Path

_DECLARATION = '---\nokf_version: "0.3"\n---\n'
_AUTO_UNDECLARED = OkfState(mode="auto", declared_version=None, active=False)
_AUTO_GRANTED = OkfState(
    mode="auto", declared_version=None, active=False, server_actions_active=True
)
_OFF = OkfState(mode="off", declared_version=None, active=False)


def _grants(**overrides: Any) -> OkfCapabilityGrants:
    values: dict[str, Any] = {
        "stamp": False,
        "maintain_index": False,
        "maintain_log": False,
        "generated_indexes": (),
        "verify": "elicit",
        "read_only": False,
    }
    values.update(overrides)
    return OkfCapabilityGrants(**values)


def _entry(configured: bool, reason: str) -> dict[str, Any]:
    return {"configured": configured, "effective": reason == "active", "reason": reason}


@pytest.mark.small
class TestGrantReasons:
    """Stamping, index upkeep and log upkeep each report why they are off."""

    @pytest.mark.parametrize("name", ["stamp", "maintain_log"])
    @pytest.mark.parametrize(
        ("granted", "read_only", "state", "reason"),
        [
            (True, False, _AUTO_GRANTED, "active"),
            (False, False, _AUTO_UNDECLARED, "not_granted"),
            (True, True, _AUTO_GRANTED, "read_only"),
            # okf_mode=off vetoes a grant before anything else is weighed.
            (True, True, _OFF, "okf_mode_off"),
            (False, True, _OFF, "okf_mode_off"),
            (False, True, _AUTO_UNDECLARED, "not_granted"),
        ],
    )
    def test_reason(
        self, name: str, granted: bool, read_only: bool, state: OkfState, reason: str
    ) -> None:
        report = capability_report(
            _grants(**{name: granted}, read_only=read_only), state
        )
        assert report[name] == _entry(granted, reason)

    @pytest.mark.parametrize(
        ("granted", "patterns", "read_only", "reason"),
        [
            (True, (".", "guides"), False, "active"),
            (True, (), False, "no_designation"),
            (False, ("**",), False, "not_granted"),
            (True, (), True, "read_only"),
        ],
    )
    def test_index_upkeep_needs_a_designation(
        self,
        granted: bool,
        patterns: tuple[str, ...],
        read_only: bool,
        reason: str,
    ) -> None:
        report = capability_report(
            _grants(
                maintain_index=granted,
                generated_indexes=patterns,
                read_only=read_only,
            ),
            _AUTO_GRANTED,
        )
        assert report["maintain_index"] == {
            **_entry(granted, reason),
            "generated_indexes": list(patterns),
        }

    def test_declaration_never_appears_in_a_grant_reason(self) -> None:
        declared = OkfState(
            mode="auto", declared_version="0.3", active=True, server_actions_active=True
        )
        report = capability_report(_grants(), declared)
        for name in ("stamp", "maintain_index", "maintain_log"):
            assert report[name]["reason"] == "not_granted"


@pytest.mark.small
class TestVerifyReasons:
    """okf_verify follows the general write policy, not a grant (#2380)."""

    @pytest.mark.parametrize(
        ("verify", "read_only", "state", "configured", "reason"),
        [
            ("elicit", False, _AUTO_UNDECLARED, True, "active"),
            ("trust-auth", False, _AUTO_UNDECLARED, True, "active"),
            ("off", False, _AUTO_UNDECLARED, False, "verify_off"),
            ("elicit", True, _AUTO_UNDECLARED, True, "read_only"),
            ("elicit", True, _OFF, True, "okf_mode_off"),
            ("off", True, _OFF, False, "okf_mode_off"),
        ],
    )
    def test_reason(
        self,
        verify: str,
        read_only: bool,
        state: OkfState,
        configured: bool,
        reason: str,
    ) -> None:
        report = capability_report(_grants(verify=verify, read_only=read_only), state)
        assert report["verify"] == _entry(configured, reason)


class TestReadSemantics:
    """Read semantics are reported apart from the capabilities."""

    @pytest.mark.small
    @pytest.mark.parametrize(
        ("state", "active", "reason"),
        [
            (
                OkfState(mode="on", declared_version=None, active=True),
                True,
                "okf_mode_on",
            ),
            (_OFF, False, "okf_mode_off"),
            (_AUTO_UNDECLARED, False, "not_declared"),
            (_AUTO_GRANTED, False, "not_declared"),
            (
                OkfState(mode="auto", declared_version="0.3", active=True),
                True,
                "declared",
            ),
        ],
    )
    def test_reason(self, state: OkfState, active: bool, reason: str) -> None:
        report = capability_report(_grants(stamp=True), state)
        assert report["read_semantics"] == {"active": active, "reason": reason}

    @pytest.mark.medium
    def test_a_latched_declaration_stays_declared(self, tmp_path: Path) -> None:
        index = tmp_path / "index.md"
        index.write_text(_DECLARATION, encoding="utf-8")
        vault = Vault(source_dir=tmp_path, settings=VaultSettings())
        try:
            index.unlink()
            state = vault.okf.state()
            assert state.declared_version is None
            assert vault.okf_capabilities(state)["read_semantics"] == {
                "active": True,
                "reason": "declared",
            }
        finally:
            vault.close()


@pytest.mark.medium
class TestReportFollowsBehaviour:
    """The report's ``effective`` agrees with what the server then does."""

    @pytest.mark.parametrize(
        ("mode", "stamp", "stamps"),
        [
            ("auto", False, False),
            ("auto", True, True),
            # Only a library caller can pair a grant with off; it never runs.
            ("off", True, False),
        ],
    )
    def test_stamp_effective_matches_a_stamped_write(
        self, tmp_path: Path, mode: str, stamp: bool, stamps: bool
    ) -> None:
        vault = Vault(
            source_dir=tmp_path,
            settings=VaultSettings(read_only=False, okf_mode=mode, okf_write=stamp),
        )
        try:
            effective = vault.okf_capabilities()["stamp"]["effective"]
            vault.writer.write("concept.md", "---\ntype: Guide\n---\n# Concept\n")
            body = (tmp_path / "concept.md").read_text(encoding="utf-8")
            assert ("generated:" in body) is effective is stamps
            assert vault.okf_write_state(active=True) == (stamp, stamps)
        finally:
            vault.close()

    @pytest.mark.parametrize(
        ("granted", "patterns"),
        [(True, ("guides",)), (True, ()), (False, ("guides",))],
    )
    def test_index_effective_matches_the_listing_refusal(
        self, tmp_path: Path, granted: bool, patterns: tuple[str, ...]
    ) -> None:
        vault = Vault(
            source_dir=tmp_path,
            settings=VaultSettings(
                read_only=False,
                okf_maintain_index=granted,
                okf_generated_indexes=patterns,
            ),
        )
        try:
            effective = vault.okf_capabilities()["maintain_index"]["effective"]
            try:
                vault.writer.write("guides/index.md", "# Guides\n")
            except InvalidRequestError:
                refused = True
            else:
                refused = False
            assert refused is effective is (granted and bool(patterns))
        finally:
            vault.close()

    @pytest.mark.parametrize(
        ("mode", "read_only", "verify", "offered"),
        [
            ("auto", False, "elicit", True),
            ("auto", False, "off", False),
            ("auto", True, "elicit", False),
            ("off", False, "trust-auth", False),
            ("on", False, "trust-auth", True),
        ],
    )
    async def test_verify_effective_matches_the_listed_tool(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mode: str,
        read_only: bool,
        verify: str,
        offered: bool,
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_MODE", mode)
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", str(read_only).lower())
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_VERIFY", verify)
        async with Client(make_server()) as client:
            listed = "okf_verify" in {tool.name for tool in await client.list_tools()}
            config = json.loads((await client.read_resource("config://vault"))[0].text)
        effective = config["okf_capabilities"]["verify"]["effective"]
        assert listed is effective is offered


@pytest.mark.medium
class TestSurfacesAgree:
    """config://vault and stats report the one report the vault builds."""

    @pytest.mark.parametrize("declared", [False, True])
    async def test_config_and_stats_carry_the_same_report(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, declared: bool
    ) -> None:
        if declared:
            (tmp_path / "index.md").write_text(_DECLARATION, encoding="utf-8")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_WRITE", "true")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_MAINTAIN_INDEX", "true")
        async with Client(make_server()) as client:
            config = json.loads((await client.read_resource("config://vault"))[0].text)
            stats = (await client.call_tool("stats", {})).structured_content
        assert stats is not None
        assert config["okf_capabilities"] == {
            "read_semantics": {
                "active": declared,
                "reason": "declared" if declared else "not_declared",
            },
            "stamp": _entry(True, "active"),
            "maintain_index": {
                **_entry(True, "no_designation"),
                "generated_indexes": [],
            },
            "maintain_log": _entry(False, "not_granted"),
            "verify": _entry(True, "active"),
        }
        assert stats["okf"]["capabilities"] == config["okf_capabilities"]
        assert config["okf_write_configured"] is True
        assert config["okf_write_effective"] is True
        if declared:
            assert stats["okf"]["write_configured"] is True
            assert stats["okf"]["write_effective"] is True
        else:
            assert set(stats["okf"]) == {"capabilities"}

    async def test_a_grant_on_a_read_only_vault_is_reported_as_not_effective(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "index.md").write_text(_DECLARATION, encoding="utf-8")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_WRITE", "true")
        async with Client(make_server()) as client:
            config = json.loads((await client.read_resource("config://vault"))[0].text)
            stats = (await client.call_tool("stats", {})).structured_content
        assert stats is not None
        assert config["okf_write_configured"] is True
        assert config["okf_write_effective"] is False
        assert stats["okf"]["write_configured"] is True
        assert stats["okf"]["write_effective"] is False
