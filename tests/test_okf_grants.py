"""Each OKF grant permits only its own server action (#2380).

The OKF north star: "Each switch is off by default, and none implies
another" and "Stamping, maintenance and repair are independent
capabilities". ``OKF_WRITE`` stamps; ``OKF_MAINTAIN_INDEX`` keeps folder
``index.md`` listings current; ``OKF_MAINTAIN_LOG`` keeps ``log.md``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import frontmatter as fm
import pytest

from markdown_vault_core.exceptions import ConfigurationError
from markdown_vault_core.vault import Vault, VaultSettings
from markdown_vault_mcp._server_wiring import report_okf_settings
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections._assembly import settings_from_config
from markdown_vault_mcp.config_sections.content import ContentConfig
from tests.conftest import wait_for_writer_drain
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_DECLARED = '---\nokf_version: "0.3"\n---\n# Index\n'
_CONCEPT = "---\ntype: Playbook\ntitle: P\n---\n# P\n"

#: Grant name -> the VaultSettings keywords that grant it alone.
_GRANTS: dict[str, dict[str, bool]] = {
    "stamp": {"okf_write": True},
    "index": {"okf_maintain_index": True},
    "log": {"okf_maintain_log": True},
}


@pytest.fixture(params=[False, True], ids=["undeclared", "declared"])
def root(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    path = tmp_path / "vault"
    (path / "guides").mkdir(parents=True)
    if request.param:
        (path / "index.md").write_text(_DECLARED, encoding="utf-8")
    return path


def _vault(root: Path, **grants: bool) -> Vault:
    # Every folder is designated, so a listing appears only where the
    # index grant is on: the designation itself grants nothing.
    vault = Vault(
        source_dir=root,
        settings=VaultSettings(
            read_only=False,
            okf_mode="auto",
            okf_generated_indexes=("**",),
            **grants,
        ),
    )
    vault.index.build_index()
    return vault


@pytest.fixture(params=sorted(_GRANTS))
def granted(request: pytest.FixtureRequest, root: Path) -> Iterator[tuple[str, Vault]]:
    vault = _vault(root, **_GRANTS[request.param])
    try:
        yield request.param, vault
    finally:
        vault.close()


def _meta(vault: Vault, path: str) -> dict[str, Any]:
    return dict(fm.loads((vault._source_dir / path).read_text("utf-8")).metadata)


def _write_concept(vault: Vault, path: str = "guides/p.md") -> None:
    vault.writer.write(path, _CONCEPT)
    wait_for_writer_drain(vault)


@pytest.mark.medium
class TestEachGrantAlone:
    def test_a_write_triggers_only_the_granted_action(
        self, granted: tuple[str, Vault]
    ) -> None:
        name, vault = granted
        assert vault.okf.state().server_actions_active is True
        _write_concept(vault)
        folder = vault.source_dir / "guides"
        done = {
            "stamp": "generated" in _meta(vault, "guides/p.md"),
            "log": (folder / "log.md").is_file(),
            "index": (folder / "index.md").is_file(),
        }
        assert done == {action: action == name for action in _GRANTS}

    def test_refreshes_after_delete_only_under_maintain_index(
        self, granted: tuple[str, Vault]
    ) -> None:
        name, vault = granted
        (vault._source_dir / "guides" / "index.md").write_text(
            "# guides\n\n- [Gone](/guides/gone.md)\n", encoding="utf-8"
        )
        (vault._source_dir / "guides" / "gone.md").write_text(
            "# Gone\n", encoding="utf-8"
        )
        vault.index.build_index()
        vault.writer.delete("guides/gone.md")
        wait_for_writer_drain(vault)
        listing = (vault._source_dir / "guides" / "index.md").read_text("utf-8")
        assert ("gone.md" in listing) is (name != "index")


@pytest.mark.medium
class TestNoGrant:
    def test_no_server_action(self, root: Path) -> None:
        vault = _vault(root)
        try:
            _write_concept(vault)
            assert "generated" not in _meta(vault, "guides/p.md")
            assert not (root / "guides" / "log.md").exists()
            assert not (root / "guides" / "index.md").exists()
        finally:
            vault.close()


@pytest.mark.medium
class TestBothUpkeepGrants:
    def test_log_and_listing_without_stamp(self, root: Path) -> None:
        vault = _vault(root, okf_maintain_index=True, okf_maintain_log=True)
        try:
            _write_concept(vault)
            assert "generated" not in _meta(vault, "guides/p.md")
            assert (root / "guides" / "log.md").is_file()
            assert (root / "guides" / "index.md").is_file()
        finally:
            vault.close()


@pytest.mark.small
class TestConfigValidation:
    @pytest.mark.parametrize(
        "grant", ["okf_write", "okf_maintain_index", "okf_maintain_log"]
    )
    def test_a_grant_requires_non_off_mode(self, grant: str) -> None:
        with pytest.raises(ConfigurationError, match=grant):
            ContentConfig(okf_mode="off", **{grant: True})

    @pytest.mark.parametrize("mode", ["auto", "on"])
    def test_a_grant_is_allowed_with_active_modes(self, mode: str) -> None:
        assert ContentConfig(okf_mode=mode, okf_write=True).okf_write is True

    @pytest.mark.parametrize("grant", ["okf_maintain_index", "okf_maintain_log"])
    def test_upkeep_grants_default_off(self, grant: str) -> None:
        assert getattr(ContentConfig(), grant) is False
        assert getattr(VaultSettings(), grant) is False

    @pytest.mark.parametrize("okf_write", [False, True])
    @pytest.mark.parametrize("mode", ["elicit", "off", "trust-auth"])
    def test_okf_verify_does_not_depend_on_okf_write(
        self, mode: str, okf_write: bool
    ) -> None:
        cfg = ContentConfig(okf_write=okf_write, okf_verify=mode)
        assert cfg.okf_verify == mode

    def test_okf_verify_defaults_to_elicit(self) -> None:
        assert ContentConfig().okf_verify == "elicit"

    @pytest.mark.parametrize("bad", ["nope", "ELICIT", ""])
    def test_okf_verify_rejects_unknown_value(self, bad: str) -> None:
        with pytest.raises(ConfigurationError, match="okf_verify must be one of"):
            ContentConfig(okf_verify=bad)

    def test_okf_verify_with_okf_mode_off_is_not_an_error(self) -> None:
        cfg = ContentConfig(okf_mode="off", okf_verify="trust-auth")
        assert cfg.okf_verify == "trust-auth"


# ---------------------------------------------------------------------------
# Server surface: env parsing, startup report, guidance
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestEnv:
    @pytest.mark.parametrize(
        ("var", "field"),
        [
            ("OKF_MAINTAIN_INDEX", "okf_maintain_index"),
            ("OKF_MAINTAIN_LOG", "okf_maintain_log"),
        ],
    )
    def test_reads_upkeep_grant(
        self,
        absent_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
        var: str,
        field: str,
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(absent_dir))
        monkeypatch.setenv(f"MARKDOWN_VAULT_MCP_{var}", "true")
        config = ProjectConfig.from_env()
        assert getattr(config.content, field) is True
        settings = settings_from_config(config)
        assert getattr(settings, field) is True


_STAMPING_ONLY = (
    logging.WARNING,
    "okf_write_stamping_only "
    "needs=okf_maintain_index,okf_generated_indexes,okf_maintain_log",
)
_NO_DESIGNATION = (
    logging.WARNING,
    "okf_generated_indexes_empty grant=okf_maintain_index",
)
_NO_INDEX_GRANT = (
    logging.INFO,
    "okf_generated_indexes_inert reason=no_index_grant",
)


def _inert(*, write: bool = False, index: bool = False, log: bool = False) -> Any:
    return (
        logging.INFO,
        f"okf_grants_inert reason=read_only okf_write={write} "
        f"okf_maintain_index={index} okf_maintain_log={log}",
    )


def _reported(caplog: pytest.LogCaptureFixture) -> list[tuple[int, str]]:
    return [
        (r.levelno, r.getMessage())
        for r in caplog.records
        if r.name == "markdown_vault_mcp._server_wiring"
        and r.getMessage().startswith("okf_")
    ]


class TestStartupReport:
    """What the server logs once at startup about OKF settings that do little."""

    @pytest.mark.small
    @pytest.mark.parametrize(
        ("read_only", "content", "expected"),
        [
            (False, {}, []),
            (False, {"okf_write": True}, [_STAMPING_ONLY]),
            (False, {"okf_write": True, "okf_maintain_log": True}, []),
            (
                False,
                {"okf_write": True, "okf_maintain_index": True},
                [_NO_DESIGNATION],
            ),
            (
                False,
                {"okf_maintain_index": True, "okf_generated_indexes": ["."]},
                [],
            ),
            (False, {"okf_generated_indexes": ["."]}, [_NO_INDEX_GRANT]),
            (True, {}, []),
            (False, {"okf_mode": "off"}, []),
            (True, {"okf_generated_indexes": ["."]}, []),
            (True, {"okf_write": True}, [_inert(write=True)]),
            (True, {"okf_maintain_index": True}, [_inert(index=True)]),
            (True, {"okf_maintain_log": True}, [_inert(log=True)]),
            (
                False,
                {"okf_mode": "off", "okf_verify": "trust-auth"},
                [
                    (
                        logging.INFO,
                        "okf_verify_inert reason=okf_mode_off okf_verify=trust-auth",
                    )
                ],
            ),
        ],
    )
    def test_messages(
        self,
        absent_dir: Path,
        caplog: pytest.LogCaptureFixture,
        read_only: bool,
        content: dict[str, Any],
        expected: list[tuple[int, str]],
    ) -> None:
        config = ProjectConfig(source_dir=absent_dir, read_only=read_only, **content)
        with caplog.at_level(logging.INFO, logger="markdown_vault_mcp._server_wiring"):
            report_okf_settings(config)
        assert _reported(caplog) == expected

    @pytest.mark.medium
    @pytest.mark.usefixtures("_mcp_env")
    def test_the_server_reports_when_it_is_made(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_WRITE", "true")
        with caplog.at_level(logging.INFO, logger="markdown_vault_mcp._server_wiring"):
            make_server(transport="stdio")
        assert _reported(caplog) == [_inert(write=True)]


@pytest.mark.small
class TestGuidance:
    @staticmethod
    def _okf_sentence(**grants: object) -> str:
        from markdown_vault_mcp._instructions import GuidanceConfig, _domain_snippets

        snippets = _domain_snippets(
            GuidanceConfig(read_only=False, okf_mode="auto", **grants)  # type: ignore[arg-type]
        )
        (sentence,) = [s.text for s in snippets if "OKF bundle" in s.text]
        return sentence

    def test_both_upkeep_grants_leave_reserved_files_to_server(self) -> None:
        text = self._okf_sentence(
            okf_maintain_index=True,
            okf_maintain_log=True,
            okf_generated_indexes=("**",),
        )
        assert "Leave 'log.md', and 'index.md' in folders matching '**', to" in text

    def test_no_upkeep_grant_asks_the_agent(self) -> None:
        text = self._okf_sentence()
        assert "For edits, update 'log.md'/'index.md'." in text

    def test_log_only(self) -> None:
        text = self._okf_sentence(okf_maintain_log=True)
        assert "Leave 'log.md' to the server; for edits, update 'index.md'." in text

    def test_index_only(self) -> None:
        text = self._okf_sentence(okf_maintain_index=True, okf_generated_indexes=(".",))
        assert (
            "Leave 'index.md' in folders matching '.' to the server; for "
            "edits, update 'log.md' and any other 'index.md'."
        ) in text
