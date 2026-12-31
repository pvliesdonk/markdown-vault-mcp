"""Retry FTS/graph work without paying again for completed embeddings (#1464)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from markdown_vault_core.indexing import FlushDirtyEmbeddings
from markdown_vault_core.vault import Vault, VaultSettings
from tests.fixtures.embedding_provider import CountingProvider
from tests.fixtures.vectors import metadata_by_path

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_CONTENT = (
    "---\ntitle: Note\nsummary: First\n---\n# Section\n\nBody\n\n## Tail\n\nTail body\n"
)


@pytest.fixture
def seeded(
    tmp_path: Path, request: pytest.FixtureRequest
) -> Iterator[tuple[Vault, CountingProvider]]:
    provider = CountingProvider()
    enriched = getattr(request, "param", True)
    (tmp_path / "note.md").write_text(_CONTENT)
    col = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(
            read_only=False,
            embeddings_path=tmp_path / ".vectors",
            embed_context=enriched,
            searchable_frontmatter_fields=["summary"] if enriched else [],
        ),
        embedding_provider=provider,
    )
    try:
        col.index.build_index()
        col.index.build_embeddings()
        provider.calls = 0
        yield col, provider
    finally:
        col.close()


def _flush(col: Vault) -> None:
    # The embedding rows come from the keyword index (#1768): refresh it
    # first, as ProcessDirtyPaths does before it queues the flush.
    col._index_mgr.process_dirty_paths({"note.md"})
    col._coordinator.writer.mark_embedding_dirty(["note.md"])
    col._coordinator.writer.submit(FlushDirtyEmbeddings()).result(5)


@pytest.mark.medium
@pytest.mark.parametrize(
    "content",
    [
        _CONTENT.replace("Body", "Changed body"),
        _CONTENT.replace("title: Note", "title: Renamed"),
        _CONTENT.replace("# Section", "# New heading"),
        _CONTENT.replace("\n## Tail", "\n\n## Tail"),
        _CONTENT.replace("summary: First", "summary: Second"),
        _CONTENT + "\n## Second section\n\nMore content\n",
    ],
    ids=["body", "title", "heading", "position", "preamble", "chunks"],
)
def test_changed_input_refreshes_once(
    seeded: tuple[Vault, CountingProvider], content: str
) -> None:
    col, provider = seeded
    (col.source_dir / "note.md").write_text(content)
    _flush(col)
    assert provider.calls == 1
    _flush(col)
    assert provider.calls == 1


@pytest.mark.medium
def test_failed_provider_attempt_is_retried(
    seeded: tuple[Vault, CountingProvider],
) -> None:
    col, provider = seeded
    (col.source_dir / "note.md").write_text(_CONTENT.replace("Body", "Changed"))
    provider.down = True
    _flush(col)  # the provider fails: rows kept, the path waits for a retry (#1768)
    assert col.index.is_drained()
    provider.down = False
    _flush(col)
    assert provider.calls == 2
    _flush(col)
    assert provider.calls == 2


@pytest.mark.medium
def test_failed_save_retries_without_reembedding(
    seeded: tuple[Vault, CountingProvider], monkeypatch: pytest.MonkeyPatch
) -> None:
    col, provider = seeded
    (col.source_dir / "note.md").write_text(_CONTENT.replace("Body", "Changed"))
    assert col._vectors is not None
    original = col._vectors.checkpoint
    saves = 0

    def fail_once() -> None:
        nonlocal saves
        saves += 1
        if saves == 1:
            raise OSError("save failed")
        original()

    monkeypatch.setattr(col._vectors, "checkpoint", fail_once)
    with pytest.raises(OSError, match="save failed"):
        _flush(col)
    _flush(col)
    assert saves == 2
    assert provider.calls == 1


@pytest.mark.medium
def test_deleted_and_recreated_note_is_embedded_again(
    seeded: tuple[Vault, CountingProvider],
) -> None:
    col, provider = seeded
    note = col.source_dir / "note.md"
    note.unlink()
    _flush(col)
    assert col._vectors is not None
    assert "note.md" not in metadata_by_path(col._vectors)
    note.write_text(_CONTENT)
    _flush(col)
    assert provider.calls == 1
    assert "note.md" in metadata_by_path(col._vectors)


@pytest.mark.medium
def test_persisted_vectors_are_reused_after_reload(
    seeded: tuple[Vault, CountingProvider],
) -> None:
    col, provider = seeded
    col._vectors = None
    _flush(col)
    assert provider.calls == 0
    assert col._vectors is not None
    assert "note.md" in metadata_by_path(col._vectors)


@pytest.mark.medium
@pytest.mark.parametrize(
    "error", [PermissionError("sidecar denied"), ValueError("rebuild failed")]
)
def test_vector_load_failure_retains_pending_updates(
    seeded: tuple[Vault, CountingProvider],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    col, provider = seeded
    manager = col._index_mgr._embeddings

    def fail_load() -> None:
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(manager, "_open_store", fail_load)
        with pytest.raises(type(error), match=str(error)):
            _flush(col)
        assert col.index.get_index_status()["dirty_embeddings"] == 1
    _flush(col)
    assert provider.calls == 0
    assert col.index.get_index_status()["dirty_embeddings"] == 0


@pytest.mark.medium
@pytest.mark.parametrize(
    "error", [OSError("provider failed"), ValueError("provider rejected input")]
)
def test_recoverable_provider_failure_preserves_rows(
    seeded: tuple[Vault, CountingProvider],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    col, provider = seeded
    assert col._vectors is not None
    before = metadata_by_path(col._vectors)
    (col.source_dir / "note.md").write_text(_CONTENT.replace("Body", "Changed"))

    def fail_embed(_texts: list[str]) -> list[list[float]]:
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(provider, "embed", fail_embed)
        _flush(col)
        assert metadata_by_path(col._vectors) == before
    _flush(col)
    assert provider.calls == 1
    _flush(col)
    assert provider.calls == 1


@pytest.mark.medium
@pytest.mark.parametrize("seeded", [False], indirect=True, ids=["raw-content"])
def test_empty_note_removes_vectors_without_provider_call(
    seeded: tuple[Vault, CountingProvider],
) -> None:
    col, provider = seeded
    (col.source_dir / "note.md").write_text("")
    _flush(col)
    assert provider.calls == 0
    assert col._vectors is not None
    assert "note.md" not in metadata_by_path(col._vectors)
