"""``Vault.okf_write_state`` reflects the configured and live gates."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.vault import Vault, VaultSettings

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.medium
@pytest.mark.parametrize(
    ("declared", "write", "read_only", "effective"),
    [
        (True, True, False, True),
        (True, False, False, False),
        (True, True, True, False),
        # OKF_WRITE is the grant: effective without a declaration (#2487).
        (False, True, False, True),
        (False, False, False, False),
    ],
)
def test_write_state_uses_vault_settings(
    tmp_path: Path, declared: bool, write: bool, read_only: bool, effective: bool
) -> None:
    if declared:
        (tmp_path / "index.md").write_text(
            '---\nokf_version: "0.2"\n---\n', encoding="utf-8"
        )
    vault = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(read_only=read_only, okf_mode="auto", okf_write=write),
    )
    try:
        state = vault.okf.state()
        assert state.active is declared
        assert vault.okf_write_state(active=state.server_actions_active) == (
            write,
            effective,
        )
        if declared:
            section = vault.reader.okf_stats()
            assert section is not None
            assert section["write_configured"] is write
            assert section["write_effective"] is effective
    finally:
        vault.close()
