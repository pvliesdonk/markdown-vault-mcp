"""The vault's embedding sites go through one reconciler (#1768)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from markdown_vault_mcp.config_sections import VaultSettings
from markdown_vault_mcp.indexing import FlushDirtyEmbeddings
from markdown_vault_mcp.vault import Vault
from tests.fixtures.embedding_provider import CountingProvider, MockEmbeddingProvider
from tests.fixtures.vault_store_contract import VaultStoreContract
from tests.fixtures.vectors import metadata_by_path

if TYPE_CHECKING:
    from pathlib import Path


def _vault(tmp_path: Path, provider: MockEmbeddingProvider) -> Vault:
    root = tmp_path / "vault"
    if not root.exists():
        root.mkdir()
        (root / "alpha.md").write_text("# Alpha\n\nApples and pears.\n")
        (root / "beta.md").write_text("# Beta\n\nBoats and harbours.\n")
    return Vault(
        source_dir=root,
        settings=VaultSettings(index_path=tmp_path / "index.db", read_only=False),
        embedding_provider=provider,
    )


def _write(vault: Vault, name: str, text: str) -> None:
    (vault.source_dir / name).write_text(text)
    vault._index_mgr.process_dirty_paths({name})
    vault._index_mgr.flush_dirty_embeddings({name})


@pytest.mark.medium
def test_backlink_rewrite_flush_batches(tmp_path: Path) -> None:
    provider = CountingProvider()
    vault = _vault(tmp_path, provider)
    try:
        for name in ("alpha.md", "beta.md"):
            (vault.source_dir / name).write_text(f"# {name}\n\nSee [[old]].\n")
        vault.index.build_index()
        vault.index.build_embeddings()
        for name in ("alpha.md", "beta.md"):
            path = vault.source_dir / name
            path.write_text(path.read_text().replace("[[old]]", "[[new]]"))
        paths = {"alpha.md", "beta.md"}
        vault._index_mgr.process_dirty_paths(paths)
        store = vault._vectors
        provider.calls = 0
        vault._index_mgr.flush_dirty_embeddings(paths)
        assert provider.calls == 1
        for path in paths:
            assert "[[new]]" in store.rows_for(path)[0].metadata["content"]
    finally:
        vault.close()


@pytest.mark.medium
class TestParseErrorOnTheFlush:
    def test_a_note_edited_into_bad_frontmatter_keeps_its_vectors(
        self, tmp_path: Path
    ) -> None:
        vault = _vault(tmp_path, MockEmbeddingProvider())
        try:
            vault.index.build_index()
            vault.index.build_embeddings()
            _write(vault, "alpha.md", "---\ntitle: [unclosed\n---\nbody\n")
            # Kept until the note is fixed or deleted, out of search (#1505).
            assert sorted(metadata_by_path(vault._vectors)) == ["alpha.md", "beta.md"]  # type: ignore[arg-type]
        finally:
            vault.close()


@pytest.mark.medium
class TestRetriesFromEverySite:
    def test_a_failed_inline_embed_is_retried_by_the_next_flush(
        self, tmp_path: Path
    ) -> None:
        provider = CountingProvider()
        vault = _vault(tmp_path, provider)
        try:
            vault.index.build_index()
            vault.index.build_embeddings()
            provider.down = True
            (vault.source_dir / "alpha.md").write_text("# Alpha\n\nQuinces.\n")
            vault.index.reindex()
            # A retry is not pending work: the vault stays drained (#1768).
            assert vault.index.is_drained()
            assert vault.index.get_index_status()["dirty_embeddings"] == 0
            provider.down = False
            vault._coordinator.writer.submit(FlushDirtyEmbeddings()).result(5)
            rows = metadata_by_path(vault._vectors)["alpha.md"]  # type: ignore[arg-type]
            assert any("Quinces" in r["content"] for r in rows)
        finally:
            vault.close()

    @pytest.mark.parametrize("via_writer", [True, False])
    def test_a_rejected_note_is_retried_alone_by_the_next_flush(
        self, tmp_path: Path, via_writer: bool
    ) -> None:
        class Rejecting(MockEmbeddingProvider):
            def __init__(self) -> None:
                super().__init__(dim=32)
                self.calls: list[list[str]] = []

            def embed(self, texts: list[str]) -> list[list[float]]:
                self.calls.append(list(texts))
                if any("Rejected" in text for text in texts):
                    raise RuntimeError("rejected")
                return super().embed(texts)

        provider = Rejecting()
        vault = _vault(tmp_path, provider)
        writer = vault._coordinator.writer
        try:
            vault.index.build_index()
            vault.index.build_embeddings()

            def flush(texts: dict[str, str]) -> list[list[str]]:
                for name, text in texts.items():
                    (vault.source_dir / name).write_text(text)
                vault._index_mgr.process_dirty_paths(set(texts))
                provider.calls.clear()
                if via_writer:  # the retry waits in the writer
                    writer.mark_embedding_dirty(texts)
                    writer.submit(FlushDirtyEmbeddings()).result(5)
                else:  # the retry waits in the manager
                    vault._index_mgr.flush_dirty_embeddings(set(texts))
                return provider.calls

            calls = flush(
                {
                    "alpha.md": "# Alpha\n\nQuinces.\n",
                    "beta.md": "# Beta\n\nRejected boats.\n",
                    "gamma.md": "# Gamma\n\nGrapes.\n",
                }
            )
            assert [len(call) for call in calls] == [3, 1, 1, 1]
            calls = flush(
                {"alpha.md": "# Alpha\n\nPlums.\n", "gamma.md": "# Gamma\n\nFigs.\n"}
            )
            assert [len(call) for call in calls] == [1, 2]
            assert "Rejected" in calls[0][0]
            rows = metadata_by_path(vault._vectors)  # type: ignore[arg-type]
            assert "Plums" in rows["alpha.md"][0]["content"]
            assert "Figs" in rows["gamma.md"][0]["content"]
        finally:
            vault.close()


@pytest.mark.medium
class TestPurgesUseObservedTokens:
    def _spy(self, store: Any, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
        expected: list[Any] = []
        real = store.remove_document
        monkeypatch.setattr(
            store,
            "remove_document",
            lambda path, *, expected_token: (
                expected.append(expected_token)
                or real(path, expected_token=expected_token)
            ),
        )
        return expected

    def test_a_deleted_note(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        vault = _vault(tmp_path, MockEmbeddingProvider())
        try:
            vault.index.build_index()
            vault.index.build_embeddings()
            store = vault._vectors
            token = store.tokens()["beta.md"]  # type: ignore[union-attr]
            expected = self._spy(store, monkeypatch)
            (vault.source_dir / "beta.md").unlink()
            vault.index.reindex()
            assert expected == [token]
            assert sorted(metadata_by_path(store)) == ["alpha.md"]  # type: ignore[arg-type]
        finally:
            vault.close()

    def test_a_newly_excluded_note(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        vault = _vault(tmp_path, MockEmbeddingProvider())
        try:
            vault.index.build_index()
            vault.index.build_embeddings()
        finally:
            vault.close()
        root = tmp_path / "vault"
        vault = Vault(
            source_dir=root,
            settings=VaultSettings(
                index_path=tmp_path / "index.db",
                read_only=False,
                exclude_patterns=["beta.md"],
            ),
            embedding_provider=MockEmbeddingProvider(),
        )
        try:
            vault.index.build_index()
            vault.index.build_embeddings()
            store = vault._vectors
            token = store.tokens()["beta.md"]  # type: ignore[union-attr]
            expected = self._spy(store, monkeypatch)
            vault.index.reindex()
            assert expected == [token]
            assert sorted(metadata_by_path(store)) == ["alpha.md"]  # type: ignore[arg-type]
        finally:
            vault.close()


@pytest.mark.medium
class TestNumpyVaultConformance(VaultStoreContract):
    @pytest.fixture
    def store_settings(self) -> dict[str, Any]:
        return {"embedding_store": "numpy"}
