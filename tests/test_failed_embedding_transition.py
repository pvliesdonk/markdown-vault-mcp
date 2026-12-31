"""A failed automatic embedding transition is never an empty search (#1946)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import pytest

from markdown_vault_core.exceptions import EmbeddingsRebuildFailedError
from markdown_vault_core.vault import Vault
from markdown_vault_core.vault_settings import VaultSettings
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.vector_store_files import stored_vector_files

if TYPE_CHECKING:
    from pathlib import Path


class _DocumentsDown(MockEmbeddingProvider):
    """Queries work, but every document embedding batch fails."""

    documents_down = True
    document_calls = 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.document_calls += 1
        if self.documents_down:
            raise RuntimeError("synthetic document embedding failure")
        return super().embed(texts)

    def embed_query(self, texts: list[str]) -> list[list[float]]:
        return MockEmbeddingProvider.embed(self, texts)


def _vault(root: Path, backend: str, provider: MockEmbeddingProvider) -> Vault:
    source = root / "vault"
    if not source.exists():
        source.mkdir()
        (source / "alpha.md").write_text("# Alpha\n\nApples and pears.\n")
    return Vault(
        source_dir=source,
        settings=VaultSettings(
            index_path=root / "index.db",
            embeddings_path=root / "vectors",
            embedding_store=backend,
            read_only=False,
        ),
        embedding_provider=provider,
    )


Mode = Literal["semantic", "hybrid"]
Change = Literal["model", "dimension"]
Recovery = Literal["read", "build", "reopen", "force"]


def _providers(change: Change) -> tuple[MockEmbeddingProvider, _DocumentsDown]:
    """Return the provider that built the store and the one that replaces it.

    Only one thing differs between the two. A store of another model does not
    open; one that differs in dimension alone opens, and is found out later.
    """
    if change == "model":
        return MockEmbeddingProvider(16, "before"), _DocumentsDown(16, "after")
    return MockEmbeddingProvider(16, "fixed"), _DocumentsDown(32, "fixed")


def _assert_failed_transition(
    root: Path, backend: str, change: Change, mode: Mode, recovery: Recovery
) -> None:
    previous, current = _providers(change)
    first = _vault(root, backend, previous)
    try:
        first.index.build_index()
        assert first.index.build_embeddings() == 1
    finally:
        first.close()
    before = stored_vector_files(root)
    assert before
    second = _vault(root, backend, current)
    try:
        second.index.build_index()
        for _ in range(2):
            if recovery == "force":
                with pytest.raises(EmbeddingsRebuildFailedError):
                    second.index.build_embeddings(force=True)
            with pytest.raises(EmbeddingsRebuildFailedError):
                second.reader.search("Apples and pears.", mode=mode)
        failed_calls = 4 if recovery == "force" else 2
        assert current.document_calls == failed_calls
        assert stored_vector_files(root) == before
        # The preserved vectors still work with their original embedding model.
        original = _vault(root, backend, previous)
        try:
            original.index.build_index()
            results = original.reader.search("Apples and pears.", mode="semantic")
            assert [result.path for result in results] == ["alpha.md"]
        finally:
            original.close()
        current.documents_down = False
        if recovery in ("build", "force"):
            second.index.build_embeddings(force=recovery == "force")
        elif recovery == "reopen":
            second.close()
            second = _vault(root, backend, current)
            second.index.build_index()
        results = second.reader.search("Apples and pears.", mode=mode)
        assert [result.path for result in results] == ["alpha.md"]
        identity = second.index.embeddings_status()["identity"]
        assert (identity["model"], identity["dimension"]) == (
            current.model_name,
            current.dimension,
        )
        assert second.reader.search("Apples and pears.", mode=mode)
        assert current.document_calls == failed_calls + 1
    finally:
        second.close()


# The axes interact: the change decides whether the store opens, a forced build
# and a read each check that for themselves, and each backend keeps its own files.
@pytest.mark.medium
@pytest.mark.parametrize("backend", ["numpy", "sqlite"])
@pytest.mark.parametrize("change", ["model", "dimension"])
@pytest.mark.parametrize("recovery", ["read", "force"])
def test_failed_transition_refuses_repeated_reads(
    tmp_path: Path, backend: str, change: Change, recovery: Recovery
) -> None:
    _assert_failed_transition(tmp_path, backend, change, "semantic", recovery)


@pytest.mark.medium
@pytest.mark.parametrize("change", ["model", "dimension"])
def test_failed_transition_refuses_repeated_hybrid_reads(
    tmp_path: Path, change: Change
) -> None:
    _assert_failed_transition(tmp_path, "sqlite", change, "hybrid", "read")


@pytest.mark.medium
@pytest.mark.parametrize("backend", ["numpy", "sqlite"])
@pytest.mark.parametrize("recovery", ["build", "reopen"])
def test_a_failed_transition_recovers_through_a_build_or_a_restart(
    tmp_path: Path, backend: str, recovery: Recovery
) -> None:
    _assert_failed_transition(tmp_path, backend, "dimension", "semantic", recovery)


# The axes interact: a forced build and a read reach the empty rebuild by
# different routes, and each publishes only when the index is authoritative.
@pytest.mark.medium
@pytest.mark.parametrize("backend", ["numpy", "sqlite"])
@pytest.mark.parametrize("authoritative", [False, True])
@pytest.mark.parametrize("force", [False, True])
def test_an_empty_model_transition_requires_an_authoritative_index(
    tmp_path: Path,
    backend: str,
    force: bool,
    authoritative: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "vault").mkdir()
    first = _vault(tmp_path, backend, MockEmbeddingProvider(dim=16))
    try:
        first.index.build_index()
        assert first.index.build_embeddings() == 0
    finally:
        first.close()
    second = _vault(tmp_path, backend, _DocumentsDown(dim=32))
    try:
        second.index.build_index()
        if not authoritative:
            monkeypatch.setattr(second._fts, "is_build_walk_complete", lambda: False)
        for _ in range(2):
            if authoritative:
                if force:
                    assert second.index.build_embeddings(force=True) == 0
                assert second.reader.search("Apples", mode="semantic") == []
            else:
                if force:
                    with pytest.raises(EmbeddingsRebuildFailedError):
                        second.index.build_embeddings(force=True)
                with pytest.raises(EmbeddingsRebuildFailedError):
                    second.reader.search("Apples", mode="semantic")
        if authoritative:
            assert second.index.embeddings_status()["generation"] == (2 if force else 1)
    finally:
        second.close()


@pytest.mark.medium
@pytest.mark.parametrize("backend", ["numpy", "sqlite"])
def test_force_without_previous_vectors_keeps_the_cold_failure_contract(
    tmp_path: Path, backend: str
) -> None:
    vault = _vault(tmp_path, backend, _DocumentsDown(dim=32))
    try:
        vault.index.build_index()
        assert vault.index.build_embeddings(force=True) == 0
        assert vault.reader.search("Apples", mode="semantic") == []
    finally:
        vault.close()


@pytest.mark.medium
@pytest.mark.parametrize("case", ["index", "explicit", "none"])
def test_vault_scratch_directory_follows_state_path(tmp_path: Path, case: str) -> None:
    source = tmp_path / "vault"
    source.mkdir()
    state_path = tmp_path / "state-volume" / "state.json"
    settings = {
        "index": VaultSettings(index_path=tmp_path / "index.db"),
        "explicit": VaultSettings(index_path=None, state_path=state_path),
        "none": VaultSettings(index_path=None),
    }[case]
    vault = Vault(
        source_dir=source, settings=settings, embedding_provider=MockEmbeddingProvider()
    )
    try:
        expected = {"index": tmp_path, "explicit": state_path.parent, "none": None}[
            case
        ]
        assert vault._index_mgr._embeddings._reconciler._scratch_dir == expected
    finally:
        vault.close()
