"""How the declaration and an operator grant combine under ``OKF_MODE=auto`` (#2487).

The OKF north star: a grant keeps the server's own actions on whatever the
root ``index.md`` says; without one, the declaration turns read semantics on
and never off while the server runs; turning on mid-run converges without a
restart.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import frontmatter as fm
import pytest

from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.conftest import wait_for_writer_drain

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_DECLARED = '---\nokf_version: "0.3"\n---\n# Index\n'
_CONCEPT = "---\ntype: Playbook\ntitle: P\n---\n# P\n"


def _vault(root: Path, *, granted: bool) -> Vault:
    # Stamping, index upkeep and log upkeep are separate grants (#2380);
    # these tests grant all three or none.
    vault = Vault(
        source_dir=root,
        settings=VaultSettings(
            read_only=False,
            okf_mode="auto",
            okf_write=granted,
            okf_maintain_index=granted,
            okf_generated_indexes=("**",),
            okf_maintain_log=granted,
        ),
    )
    vault.index.build_index()
    return vault


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "vault"
    (path / "guides").mkdir(parents=True)
    return path


@pytest.fixture
def granted_undeclared(root: Path) -> Iterator[Vault]:
    vault = _vault(root, granted=True)
    try:
        yield vault
    finally:
        vault.close()


def _meta(vault: Vault, path: str) -> dict[str, Any]:
    return dict(fm.loads((vault._source_dir / path).read_text("utf-8")).metadata)


def _write_concept(vault: Vault, path: str = "guides/p.md") -> None:
    vault.writer.write(path, _CONCEPT)
    wait_for_writer_drain(vault)


class TestGrantWithoutDeclaration:
    def test_stamps(self, granted_undeclared: Vault) -> None:
        _write_concept(granted_undeclared)
        assert "generated" in _meta(granted_undeclared, "guides/p.md")

    def test_maintains_reserved_files(self, granted_undeclared: Vault) -> None:
        _write_concept(granted_undeclared)
        assert (granted_undeclared._source_dir / "guides" / "log.md").is_file()

    def test_does_not_invent_a_declaration(self, granted_undeclared: Vault) -> None:
        _write_concept(granted_undeclared)
        # Upkeep creates the root listing, without frontmatter (OKF 0.3 §8.1).
        root_index = granted_undeclared._source_dir / "index.md"
        assert fm.loads(root_index.read_text("utf-8")).metadata == {}
        assert granted_undeclared.okf.state().declared_version is None

    def test_read_semantics_stay_off(self, granted_undeclared: Vault) -> None:
        _write_concept(granted_undeclared)
        state = granted_undeclared.okf.state()
        assert state.active is False
        assert state.server_actions_active is True
        assert granted_undeclared.reader.okf_stats() is None

    def test_reports_the_write_layer_effective(self, granted_undeclared: Vault) -> None:
        state = granted_undeclared.okf.state()
        assert granted_undeclared.okf_write_state(
            active=state.server_actions_active
        ) == (True, True)


class TestDeclarationRemovedMidRun:
    @pytest.fixture
    def declared(self, root: Path) -> Iterator[Vault]:
        (root / "index.md").write_text(_DECLARED, encoding="utf-8")
        vault = _vault(root, granted=True)
        try:
            yield vault
        finally:
            vault.close()

    def test_stamping_and_upkeep_continue(self, declared: Vault) -> None:
        (declared._source_dir / "index.md").write_text("# Index\n", encoding="utf-8")
        _write_concept(declared)
        assert "generated" in _meta(declared, "guides/p.md")
        assert (declared._source_dir / "guides" / "log.md").is_file()

    def test_read_semantics_stay_on(self, declared: Vault) -> None:
        (declared._source_dir / "index.md").write_text("# Index\n", encoding="utf-8")
        state = declared.okf.state()
        assert state.active is True
        assert state.declared_version is None
        assert declared.reader.okf_stats() is not None

    def test_unparseable_root_index_does_not_flap(self, root: Path) -> None:
        (root / "index.md").write_text(_DECLARED, encoding="utf-8")
        vault = _vault(root, granted=False)
        try:
            (root / "index.md").write_text(
                '---\nokf_version: "0.3\n---\n', encoding="utf-8"
            )
            assert vault.okf.state().active is True
            assert vault.reader.okf_stats() is not None
        finally:
            vault.close()


class TestDeclaredMidRunWithoutGrant:
    def test_read_semantics_and_type_tags_work_at_once(self, root: Path) -> None:
        (root / "guides" / "p.md").write_text(_CONCEPT, encoding="utf-8")
        (root / "guides" / "plain.md").write_text("# Plain\n", encoding="utf-8")
        vault = _vault(root, granted=False)
        try:
            assert vault.okf.state().active is False
            (root / "index.md").write_text(_DECLARED, encoding="utf-8")
            assert vault.okf.state().active is True
            # `type` rides document_tags, not the frontmatter blob, so this
            # is what a startup-only field extension left broken.
            assert vault.reader.list_tags("type") == ["Playbook"]
        finally:
            vault.close()

    def test_no_grant_means_no_server_actions(self, root: Path) -> None:
        vault = _vault(root, granted=False)
        try:
            (root / "index.md").write_text(_DECLARED, encoding="utf-8")
            _write_concept(vault)
            assert "generated" not in _meta(vault, "guides/p.md")
        finally:
            vault.close()


class TestIndexedFieldsUnderAuto:
    def test_undeclared_auto_vault_indexes_okf_keys(self, root: Path) -> None:
        vault = _vault(root, granted=False)
        try:
            fields = vault.reader.stats().indexed_frontmatter_fields
            assert {"type", "status", "stale_after"} <= set(fields)
        finally:
            vault.close()

    def test_off_mode_does_not_index_okf_keys(self, root: Path) -> None:
        vault = Vault(source_dir=root, settings=VaultSettings(okf_mode="off"))
        try:
            assert vault.reader.stats().indexed_frontmatter_fields == []
        finally:
            vault.close()

    def test_field_set_change_rebuilds_tags_for_unchanged_files(
        self, tmp_path: Path
    ) -> None:
        """The provenance check, not INDEX_SEMANTICS_VERSION, converges an upgrade."""
        root = tmp_path / "vault"
        root.mkdir()
        (root / "p.md").write_text(_CONCEPT, encoding="utf-8")
        index_path = tmp_path / "index.db"
        before = Vault(
            source_dir=root,
            settings=VaultSettings(okf_mode="off", index_path=index_path),
        )
        try:
            before.index.build_index()
        finally:
            before.close()
        after = Vault(
            source_dir=root,
            settings=VaultSettings(okf_mode="auto", index_path=index_path),
        )
        try:
            after.index.build_index()
            assert after.reader.list_tags("type") == ["Playbook"]
        finally:
            after.close()
