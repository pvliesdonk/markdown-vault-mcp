"""Settings-only Vault construction and typed server assembly (#1225)."""

from __future__ import annotations

import dataclasses
import inspect
from pathlib import Path
from typing import Any

import pytest

from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections import VaultSettings
from markdown_vault_mcp.config_sections._assembly import (
    VaultInstances,
    to_vault_instances,
    to_vault_settings,
)
from markdown_vault_mcp.vault import Vault

# The Vault.__init__ keywords that are NOT config-derived and therefore have
# no VaultSettings field: the root, the five collaborators, and settings.
_NON_SETTINGS_PARAMS = {
    "self",
    "source_dir",
    "embedding_provider",
    "summarizer",
    "git_strategy",
    "on_write",
    "chunk_strategy",
    "vector_store",
    "vector_backend",
    "settings",
}


class TestConstructorContract:
    """The public constructor accepts settings and explicit collaborators only."""

    @pytest.mark.small
    def test_only_root_settings_and_collaborators(self) -> None:
        params = inspect.signature(Vault.__init__).parameters
        assert set(params) == _NON_SETTINGS_PARAMS
        assert all(
            param.kind is inspect.Parameter.KEYWORD_ONLY
            for name, param in params.items()
            if name != "self"
        )
        assert params["source_dir"].default is inspect.Parameter.empty
        assert params["settings"].default is None

    @pytest.mark.small
    @pytest.mark.parametrize("explicit_settings", [False, True])
    @pytest.mark.parametrize(
        "field", dataclasses.fields(VaultSettings), ids=lambda f: f.name
    )
    def test_removed_keywords_rejected_even_at_defaults(
        self, absent_dir: Path, explicit_settings: bool, field: dataclasses.Field[Any]
    ) -> None:
        kwargs: dict[str, Any] = {field.name: field.default}
        if explicit_settings:
            kwargs["settings"] = VaultSettings()
        with pytest.raises(
            TypeError, match=f"unexpected keyword argument '{field.name}'"
        ):
            Vault(source_dir=absent_dir, **kwargs)

    @pytest.mark.medium
    @pytest.mark.parametrize("settings", [None, VaultSettings()])
    def test_library_defaults_preserved(
        self, tmp_path: Path, settings: VaultSettings | None
    ) -> None:
        from markdown_vault_mcp.exceptions import ReadOnlyError

        vault = Vault(source_dir=tmp_path, settings=settings)
        try:
            with pytest.raises(ReadOnlyError):
                vault.writer.write("note.md", "body")
            assert vault._chunk_strategy.chunk_overlap_words == 0
            assert vault._state_path is None
        finally:
            vault.close()

    @pytest.mark.medium
    def test_collaborator_combines_with_settings(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.scanner import WholeDocumentChunker

        vault = Vault(
            source_dir=tmp_path,
            settings=VaultSettings(read_only=False),
            chunk_strategy="whole",
        )
        try:
            vault.writer.write("note.md", "body")
            assert vault.reader.read("note.md").content == "body"
            assert isinstance(vault._chunk_strategy, WholeDocumentChunker)
        finally:
            vault.close()

    @pytest.mark.small
    def test_removed_bridge_is_not_importable(self) -> None:
        import markdown_vault_mcp.config as config
        import markdown_vault_mcp.config_sections._assembly as assembly

        assert not hasattr(config, "to_vault_kwargs")
        assert not hasattr(assembly, "to_vault_kwargs")


@pytest.mark.small
class TestSettingsDerivations:
    """The pure derivation methods own the construction-time normalisation."""

    @pytest.mark.parametrize("mode", ["auto", "on"])
    def test_effective_indexed_fields_extends_unless_okf_off(self, mode: str) -> None:
        # Under auto the keys are stored whether or not the vault declares
        # OKF, so a mid-run declaration needs no rebuild (#2487).
        settings = VaultSettings(
            indexed_frontmatter_fields=["cluster", "status"], okf_mode=mode
        )
        assert settings.effective_indexed_fields() == [
            "cluster",
            "status",
            "type",
            "stale_after",
        ]

    def test_effective_indexed_fields_unextended_when_okf_off(self) -> None:
        settings = VaultSettings(
            indexed_frontmatter_fields=["cluster", "status"], okf_mode="off"
        )
        assert settings.effective_indexed_fields() == ["cluster", "status"]

    def test_effective_exclude_patterns_passthrough_without_conventions(self) -> None:
        assert VaultSettings(conventions_file=None).effective_exclude_patterns() is None
        settings = VaultSettings(conventions_file=None, exclude_patterns=(".git/**",))
        assert settings.effective_exclude_patterns() == (".git/**",)

    def test_convention_exclusions_follow_default_and_custom_names(self) -> None:
        assert VaultSettings().effective_exclude_patterns() == [
            ".conventions.md",
            "**/.conventions.md",
            "_conventions.md",
            "**/_conventions.md",
        ]
        assert VaultSettings(
            conventions_file="AGENTS.md"
        ).effective_exclude_patterns() == ["AGENTS.md", "**/AGENTS.md"]

    def test_effective_exclude_patterns_rejects_metacharacters(self) -> None:
        settings = VaultSettings(conventions_file="a*.md")
        with pytest.raises(ValueError, match="fnmatch metacharacters"):
            settings.effective_exclude_patterns()

    def test_effective_state_path_prefers_explicit(self, absent_dir: Path) -> None:
        explicit = absent_dir / "elsewhere" / "s.json"
        settings = VaultSettings(state_path=explicit, index_path=absent_dir / "i.db")
        assert settings.effective_state_path(absent_dir) == explicit

    def test_effective_state_path_sits_beside_the_index(self, absent_dir: Path) -> None:
        settings = VaultSettings(index_path=absent_dir / "state" / "index.db")
        assert (
            settings.effective_state_path(absent_dir)
            == absent_dir / "state" / "index.db.state.json"
        )

    def test_effective_state_path_is_none_for_a_memory_index(
        self, absent_dir: Path
    ) -> None:
        settings = VaultSettings(index_path=Path(":memory:"))
        assert settings.effective_state_path(absent_dir) is None

    def test_effective_embeddings_path_prefers_explicit(self, absent_dir: Path) -> None:
        explicit = absent_dir / "vectors" / "emb"
        settings = VaultSettings(
            embeddings_path=explicit, index_path=absent_dir / "i.db"
        )
        assert settings.effective_embeddings_path() == explicit

    @pytest.mark.parametrize(
        ("index_name", "sidecar"),
        [
            ("index.db", "index-db-embeddings.npy"),
            ("my.vault.sqlite", "my-vault-sqlite-embeddings.npy"),
            ("notes.sqlite", "notes-sqlite-embeddings.npy"),
        ],
    )
    def test_effective_embeddings_path_sits_beside_the_index(
        self, absent_dir: Path, index_name: str, sidecar: str
    ) -> None:
        settings = VaultSettings(index_path=absent_dir / "state" / index_name)
        base = settings.effective_embeddings_path()
        assert base is not None
        assert base.parent == absent_dir / "state"
        # The sidecars derive with with_suffix, which must neither cut the
        # name at a dot (#819) nor let two indexes share a sidecar.
        assert base.with_suffix(".npy").name == sidecar

    def test_effective_embeddings_path_is_none_for_a_memory_index(self) -> None:
        settings = VaultSettings(index_path=Path(":memory:"))
        assert settings.effective_embeddings_path() is None

    def test_effective_embeddings_path_is_none_without_an_index(self) -> None:
        assert VaultSettings().effective_embeddings_path() is None

    def test_effective_state_path_is_none_without_an_index(
        self, absent_dir: Path
    ) -> None:
        assert VaultSettings().effective_state_path(absent_dir) is None


@pytest.mark.medium
class TestStateLocation:
    """The vault folder holds only the owner's files by default (#1693)."""

    @staticmethod
    def _vault_with_note(tmp_path: Path) -> Path:
        root = tmp_path / "vault"
        root.mkdir()
        (root / "a.md").write_text("# Hello\n\nworld of notes\n", encoding="utf-8")
        return root

    @pytest.mark.parametrize("read_only", [True, False])
    def test_index_build_writes_nothing_into_the_vault(
        self, tmp_path: Path, read_only: bool
    ) -> None:
        root = self._vault_with_note(tmp_path)
        vault = Vault(source_dir=root, settings=VaultSettings(read_only=read_only))
        try:
            vault.index.build_index()
            vault.index.reindex()
        finally:
            vault.close()
        assert sorted(p.name for p in root.rglob("*")) == ["a.md"]

    def test_state_file_sits_beside_the_index(self, tmp_path: Path) -> None:
        root = self._vault_with_note(tmp_path)
        index = tmp_path / "state" / "index.db"
        index.parent.mkdir()
        vault = Vault(source_dir=root, settings=VaultSettings(index_path=index))
        try:
            vault.index.build_index()
        finally:
            vault.close()
        assert (tmp_path / "state" / "index.db.state.json").is_file()
        assert sorted(p.name for p in root.rglob("*")) == ["a.md"]

    def test_legacy_state_folder_is_reported_not_read(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        root = self._vault_with_note(tmp_path)
        legacy = root / ".markdown_vault_mcp" / "state.json"
        legacy.parent.mkdir()
        legacy.write_text("{}", encoding="utf-8")
        with caplog.at_level("INFO", logger="markdown_vault_mcp.vault"):
            vault = Vault(source_dir=root, settings=VaultSettings())
            vault.close()
        assert legacy.read_text(encoding="utf-8") == "{}"
        assert any(
            r.message.startswith("legacy_state_file_unused") for r in caplog.records
        )

    def test_legacy_state_seeds_the_new_location_once(self, tmp_path: Path) -> None:
        """An upgrade keeps its change tracking: no full re-parse (#1693)."""
        root = self._vault_with_note(tmp_path)
        index = tmp_path / "state" / "index.db"
        index.parent.mkdir()
        legacy = root / ".markdown_vault_mcp" / "state.json"
        before = Vault(
            source_dir=root,
            settings=VaultSettings(index_path=index, state_path=legacy),
        )
        try:
            before.index.build_index()
        finally:
            before.close()

        after = Vault(source_dir=root, settings=VaultSettings(index_path=index))
        try:
            after.index.build_index()
            result = after.index.reindex()
        finally:
            after.close()

        assert (result.added, result.modified, result.unchanged) == (0, 0, 1)
        assert (tmp_path / "state" / "index.db.state.json").read_bytes() == (
            legacy.read_bytes()
        )

    def test_legacy_location_spelled_differently_is_not_reported(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        root = self._vault_with_note(tmp_path)
        legacy = root / ".markdown_vault_mcp" / "state.json"
        legacy.parent.mkdir()
        legacy.write_text("{}", encoding="utf-8")
        monkeypatch.chdir(tmp_path)
        relative = Path("vault/.markdown_vault_mcp/../.markdown_vault_mcp/state.json")
        with caplog.at_level("INFO", logger="markdown_vault_mcp.vault"):
            vault = Vault(source_dir=root, settings=VaultSettings(state_path=relative))
            vault.close()
        assert not any(
            r.message.startswith("legacy_state_file_unused") for r in caplog.records
        )

    def test_failed_legacy_copy_is_reported_and_leaves_no_partial_file(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import shutil

        root = self._vault_with_note(tmp_path)
        legacy = root / ".markdown_vault_mcp" / "state.json"
        legacy.parent.mkdir()
        legacy.write_text("{}", encoding="utf-8")
        index = tmp_path / "state" / "index.db"
        index.parent.mkdir()

        def _full_disk(*_args: object, **_kwargs: object) -> None:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(shutil, "copyfile", _full_disk)
        with caplog.at_level("WARNING", logger="markdown_vault_mcp.vault"):
            vault = Vault(source_dir=root, settings=VaultSettings(index_path=index))
            vault.close()
        assert any(
            r.message.startswith("legacy_state_file_copy_failed")
            for r in caplog.records
        )
        # The index and its writer lock (#1890); no partial state file.
        assert sorted(p.name for p in index.parent.iterdir()) == [
            "index.db",
            "index.db.lock",
        ]

    def test_embeddings_without_an_index_stay_in_memory(self, tmp_path: Path) -> None:
        from tests.conftest import MockEmbeddingProvider

        root = self._vault_with_note(tmp_path)
        vault = Vault(
            source_dir=root,
            settings=VaultSettings(),
            embedding_provider=MockEmbeddingProvider(),
        )
        try:
            vault.index.build_index()
            assert vault.index.build_embeddings() > 0
            hits = vault.reader.search("world of notes", mode="semantic")
        finally:
            vault.close()
        assert [h.path for h in hits] == ["a.md"]
        assert sorted(p.name for p in tmp_path.rglob("*")) == ["a.md", "vault"]

    def test_in_memory_embeddings_before_the_first_build(self, tmp_path: Path) -> None:
        from tests.conftest import MockEmbeddingProvider

        root = self._vault_with_note(tmp_path)
        vault = Vault(
            source_dir=root,
            settings=VaultSettings(),
            embedding_provider=MockEmbeddingProvider(),
        )
        try:
            vault.index.build_index()
            status = vault.index.embeddings_status()
            hits = vault.reader.search("world of notes", mode="semantic")
            # A reader must not install the shared slot: a build running on
            # the writer thread would lose its vectors to the empty index.
            installed = vault._vectors
        finally:
            vault.close()
        assert status == {
            "available": True,
            "provider": "MockEmbeddingProvider",
            "chunk_count": 0,
            "path": None,
            "backend": "sqlite",
            "identity": None,
            "generation": None,
            "search_mode": None,
            "search_workspace_bytes": None,
            "stored_bytes": None,
            "resident_vector_bytes": None,
            "store_details": None,
        }
        assert hits == []
        assert installed is None

    def test_embeddings_sidecar_sits_beside_the_index(self, tmp_path: Path) -> None:
        from tests.conftest import MockEmbeddingProvider

        root = self._vault_with_note(tmp_path)
        index = tmp_path / "state" / "index.db"
        index.parent.mkdir()
        vault = Vault(
            source_dir=root,
            settings=VaultSettings(index_path=index),
            embedding_provider=MockEmbeddingProvider(),
        )
        try:
            vault.index.build_index()
            vault.index.build_embeddings()
        finally:
            vault.close()
        assert (tmp_path / "state" / "index-db-embeddings.sqlite3").is_file()
        assert sorted(p.name for p in root.rglob("*")) == ["a.md"]

    def test_legacy_location_chosen_explicitly_is_not_reported(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        root = self._vault_with_note(tmp_path)
        legacy = root / ".markdown_vault_mcp" / "state.json"
        legacy.parent.mkdir()
        legacy.write_text("{}", encoding="utf-8")
        with caplog.at_level("INFO", logger="markdown_vault_mcp.vault"):
            vault = Vault(source_dir=root, settings=VaultSettings(state_path=legacy))
            vault.close()
        assert not any(
            r.message.startswith("legacy_state_file_unused") for r in caplog.records
        )


@pytest.mark.small
class TestFromProjectConfig:
    """from_project_config absorbs the renames and conversions."""

    def test_renames_and_weight_conversion(self) -> None:
        config = ProjectConfig(
            source_dir=Path("/tmp/vault"),
            searchable_fields=["cluster"],
            default_search_mode="keyword",
            folder_weights={"notes/": 2.0},
            fts_weights={"title": 3.0},
        )
        settings = VaultSettings.from_project_config(config)
        # Renames: searchable_frontmatter -> searchable_frontmatter_fields,
        # default_mode -> default_search_mode.
        assert settings.searchable_frontmatter_fields == ("cluster",)
        assert settings.default_search_mode == "keyword"
        # Weight maps: frozen config tuples back to plain dicts (#639).
        assert settings.folder_weights == {"notes": 2.0}
        assert settings.fts_weights == {"title": 3.0}

    def test_templates_folder_reaches_vault_settings(self) -> None:
        config = ProjectConfig(source_dir=Path("/tmp/vault"), templates_folder="tpl/")
        assert VaultSettings.from_project_config(config).templates_folder == "tpl"
        assert VaultSettings().templates_folder is None

    def test_chunk_char_cap_derivation(self) -> None:
        config = ProjectConfig(source_dir=Path("/tmp/vault"))
        # No provider context: bounded ceiling fallback (#790).
        assert VaultSettings.from_project_config(config).max_chunk_chars == 1500
        derived = VaultSettings.from_project_config(
            config, embedding_context_length=512
        )
        assert derived.max_chunk_chars == round(512 * 2.8)

    def test_git_pull_interval_resolution(self, absent_dir: Path) -> None:
        """Only remote-configured modes resolve a non-zero pull interval."""
        commit_only = ProjectConfig(source_dir=absent_dir, git_pull_interval_s=123)
        assert VaultSettings.from_project_config(commit_only).git_pull_interval_s == 0
        token_mode = ProjectConfig(
            source_dir=absent_dir, git_token="ghp_secret", git_pull_interval_s=123
        )
        assert VaultSettings.from_project_config(token_mode).git_pull_interval_s == 123


class TestAssemblyBridges:
    """Typed settings and collaborator assembly."""

    @pytest.mark.medium
    def test_settings_and_instances_agree_on_pull_interval(
        self, tmp_path: Path
    ) -> None:
        """The pure settings derivation matches the git-assembly resolution."""
        for config in (
            ProjectConfig(source_dir=tmp_path, git_pull_interval_s=42),
            ProjectConfig(
                source_dir=tmp_path, git_token="ghp_secret", git_pull_interval_s=42
            ),
        ):
            instances = to_vault_instances(config)
            settings = to_vault_settings(config, instances=instances)
            assert settings.git_pull_interval_s == instances.git_pull_interval_s

    @pytest.mark.medium
    def test_replace_override_pattern(self, tmp_path: Path) -> None:
        """The CLI-style dataclasses.replace override lands in the vault."""
        config = ProjectConfig(source_dir=tmp_path)
        settings = dataclasses.replace(
            to_vault_settings(config), index_path=tmp_path / "cli.db"
        )
        vault = Vault(source_dir=tmp_path, settings=settings)
        try:
            assert vault._index_path == tmp_path / "cli.db"
        finally:
            vault.close()

    @pytest.mark.small
    def test_close_closes_each_constructed_collaborator_once(self) -> None:
        """close() closes the strategy once, even when it is also on_write (#1765)."""

        class Closeable:
            def __init__(self) -> None:
                self.closed = 0

            def close(self) -> None:
                self.closed += 1

        git = Closeable()
        provider = Closeable()
        instances = VaultInstances(
            embedding_provider=provider,  # type: ignore[arg-type]
            summarizer=object(),  # type: ignore[arg-type]  # no close(): skipped
            git_strategy=git,  # type: ignore[arg-type]
            on_write=git,  # type: ignore[arg-type]  # same object as the strategy
            git_pull_interval_s=0,
        )

        instances.close()

        assert git.closed == 1
        assert provider.closed == 1

    @pytest.mark.small
    def test_close_closes_a_distinct_on_write_and_is_repeatable(self) -> None:
        """A separate on_write with close() is closed; a second close() is harmless."""

        class Closeable:
            def __init__(self) -> None:
                self.closed = 0

            def close(self) -> None:
                self.closed += 1

        git = Closeable()
        on_write = Closeable()
        instances = VaultInstances(
            embedding_provider=None,
            summarizer=None,
            git_strategy=git,  # type: ignore[arg-type]
            on_write=on_write,  # type: ignore[arg-type]
            git_pull_interval_s=0,
        )

        instances.close()
        instances.close()

        assert git.closed == 2
        assert on_write.closed == 2


@pytest.mark.medium
class TestServiceStart:
    """domain.Service.start builds settings+instances and uses them as oracle."""

    async def test_start_without_embedding_provider(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from markdown_vault_mcp.domain import Service, set_vault_singleton

        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        (vault_dir / "n.md").write_text("# N\n", encoding="utf-8")
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH", raising=False)
        service = Service(
            ProjectConfig(
                source_dir=vault_dir,
                index_path=tmp_path / "fts.db",
                state_path=tmp_path / "s.json",
            )
        )
        try:
            await service.start()
            assert service.vault._embedding_provider is None
            assert service.vault.index.embeddings_status()["available"] is False
        finally:
            await service.stop()
            set_vault_singleton(None)

    async def test_start_with_embedding_provider(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from markdown_vault_mcp import domain as domain_mod
        from markdown_vault_mcp.domain import Service, set_vault_singleton
        from tests.conftest import MockEmbeddingProvider

        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        (vault_dir / "n.md").write_text("# N\n", encoding="utf-8")
        provider = MockEmbeddingProvider()
        original_to_instances = domain_mod.to_vault_instances
        monkeypatch.setattr(
            domain_mod,
            "to_vault_instances",
            lambda config: dataclasses.replace(
                original_to_instances(config), embedding_provider=provider
            ),
        )
        service = Service(
            ProjectConfig(
                source_dir=vault_dir,
                index_path=tmp_path / "fts.db",
                state_path=tmp_path / "s.json",
                embeddings_path=tmp_path / "vectors",
            )
        )
        try:
            await service.start()
            assert service.vault._embedding_provider is provider
        finally:
            await service.stop()
            set_vault_singleton(None)


@pytest.mark.medium
class TestIndexOpensThroughTheRegistry:
    """The vault opens its keyword index through the store registry (#1766)."""

    def test_an_unopenable_index_raises_the_typed_outcome(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.exceptions import StoreUnavailableError

        blocker = tmp_path / "blocker"
        blocker.write_text("not a directory")
        settings = VaultSettings(index_path=blocker / "index.db")
        with pytest.raises(StoreUnavailableError):
            Vault(source_dir=tmp_path, settings=settings)

    def test_a_corrupt_index_raises_corrupt_and_is_left_alone(
        self, tmp_path: Path
    ) -> None:
        from markdown_vault_mcp.exceptions import StoreCorruptError

        index = tmp_path / "index.db"
        junk = b"not sqlite " * 64
        index.write_bytes(junk)
        settings = VaultSettings(index_path=index)
        with pytest.raises(StoreCorruptError):
            Vault(source_dir=tmp_path, settings=settings)
        assert index.read_bytes() == junk

    def test_in_memory_index_is_writable_when_files_are_not_owned(
        self, tmp_path: Path
    ) -> None:
        # The CLI search path with shared_files=True and no index path (#1758).
        vault = Vault(
            source_dir=tmp_path,
            settings=VaultSettings(owns_index_files=False),
        )
        try:
            vault.index.build_index()
        finally:
            vault.close()


@pytest.mark.small
class TestEmbeddingStoreSetting:
    def test_reaches_vault_settings(self, absent_dir: Path) -> None:
        settings = VaultSettings.from_project_config(
            ProjectConfig(source_dir=absent_dir)
        )
        assert (settings.embedding_store, settings.embedding_search) == (
            "sqlite",
            "streamed",
        )

    def test_search_mode_and_workspace_reach_vault_settings(
        self, absent_dir: Path
    ) -> None:
        settings = VaultSettings.from_project_config(
            ProjectConfig(
                source_dir=absent_dir,
                embedding_store="sqlite",
                embedding_search="streamed",
                embedding_search_workspace_mb=3,
            )
        )
        assert settings.embedding_search == "streamed"
        assert settings.embedding_search_workspace_bytes == 3 << 20
