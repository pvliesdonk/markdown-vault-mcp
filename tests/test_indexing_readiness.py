"""What a vault and its server do while the index is not built (#525).

- Reads and writes of files work on disk and need no index.
- ``search``, ``list_documents`` and ``stats`` answer from what is indexed.
- Methods whose answer would be wrong on a partial index refuse at once. The
  tools over them wait instead (``test_server_queryable.py``).

When a build counts as done, and what a restart reuses, is tested in
``test_build_lifecycle.py``, ``test_index_readiness.py`` and
``test_index_coordinator.py``.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from markdown_vault_core.exceptions import IndexUnavailableError
from markdown_vault_core.types import ListedNote
from markdown_vault_core.vault import Vault, VaultSettings
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.domain import Service
from tests.fixtures.embedding_provider import MockEmbeddingProvider
from tests.fixtures.held_build import held_build

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

pytestmark = pytest.mark.medium

NOTE = "# A\n\nbody\n"


@pytest.fixture
def source(tmp_path: Path) -> Path:
    folder = tmp_path / "vault"
    folder.mkdir()
    (folder / "a.md").write_text(NOTE, encoding="utf-8")
    return folder


@pytest.fixture
def vault(source: Path, tmp_path: Path) -> Iterator[Vault]:
    """A writable vault with embeddings, whose index file is new."""
    col = Vault(
        source_dir=source,
        settings=VaultSettings(
            read_only=False,
            index_path=tmp_path / "fts.db",
            embeddings_path=tmp_path / "vectors",
            attachment_extensions=["bin"],
        ),
        embedding_provider=MockEmbeddingProvider(),
    )
    yield col
    col.close()


class TestAVaultThatIsNotBuilt:
    @pytest.mark.parametrize(
        ("change", "files"),
        [
            (
                lambda v: v.writer.write("b.md", "# B\n"),
                {"a.md": NOTE, "b.md": "# B\n"},
            ),
            (
                lambda v: v.writer.edit("a.md", old_text="body", new_text="new"),
                {"a.md": "# A\n\nnew\n"},
            ),
            (lambda v: v.writer.delete("a.md"), {}),
            (
                lambda v: v.writer.rename("a.md", "b.md", update_links=True),
                {"b.md": NOTE},
            ),
            (
                lambda v: (
                    v.writer.rename("a.md", "old/a.md"),
                    v.writer.move_folder("old", "new"),
                ),
                {"new/a.md": NOTE},
            ),
            (
                lambda v: v.writer.write_attachment("b.bin", b"bytes"),
                {"a.md": NOTE, "b.bin": "bytes"},
            ),
        ],
        ids=["write", "edit", "delete", "rename", "move-folder", "write-attachment"],
    )
    def test_files_can_be_changed(
        self,
        vault: Vault,
        source: Path,
        change: Callable[[Vault], object],
        files: dict[str, str],
    ) -> None:
        change(vault)
        assert {
            path.relative_to(source).as_posix(): path.read_text(encoding="utf-8")
            for path in source.rglob("*")
            if path.is_file()
        } == files
        assert not vault.index.is_queryable()

    def test_a_note_can_be_read(self, vault: Vault) -> None:
        note = vault.reader.read("a.md")
        assert note is not None
        assert note.content == NOTE

    def test_searches_and_lists_answer_from_what_is_indexed(self, vault: Vault) -> None:
        assert vault.reader.search("body") == []
        assert vault.reader.stats().document_count == 0
        # The files are listed all the same, each as one not indexed yet.
        assert [
            (note.path, note.state)
            for note in vault.reader.list_documents()
            if isinstance(note, ListedNote)
        ] == [("a.md", "not_indexed")]

    @pytest.mark.parametrize(
        "ask",
        [
            lambda v: v.graph.get_backlinks("a.md"),
            lambda v: v.graph.get_outlinks("a.md"),
            lambda v: v.graph.get_connection_path("a.md", "a.md"),
            lambda v: v.reader.get_similar("a.md"),
            lambda v: v.reader.get_context("a.md"),
            # It would say that a note that exists is not found.
            lambda v: v.reader.get_toc("a.md"),
            lambda v: v.reader.get_toc(".closed"),
            lambda v: v.writer.okf_convert_links(),
            lambda v: v.writer.okf_generate_index(),
        ],
        ids=[
            "backlinks",
            "outlinks",
            "path",
            "similar",
            "context",
            "toc",
            "toc-closed",
            "okf-convert-links",
            "okf-generate-index",
        ],
    )
    def test_what_needs_the_whole_index_refuses(
        self, vault: Vault, source: Path, ask: Callable[[Vault], object]
    ) -> None:
        with pytest.raises(IndexUnavailableError) as refused:
            ask(vault)
        assert refused.value.reason == "never_built"
        assert [path.name for path in source.iterdir()] == ["a.md"]

    def test_the_legacy_switch_asks_for_a_background_build(self, vault: Vault) -> None:
        assert vault.index.should_use_background_build()


def test_a_running_build_blocks_neither_a_refusal_nor_a_write(vault: Vault) -> None:
    # The pull loop reindexes with writes paused. If that waited for the
    # build, every write would wait along with it (#513).
    with held_build() as held:
        vault.index.build_index_async()
        assert held.started.wait(10)
        for refuse in (
            vault.index.reindex,
            lambda: vault.graph.get_backlinks("a.md"),
        ):
            with pytest.raises(IndexUnavailableError) as refused:
                refuse()
            assert refused.value.reason == "never_built"
        vault.writer.write("b.md", "# B\n")
        assert not vault.index.is_queryable()
        held.release()
        assert vault.index.wait_for_drain(timeout=10)
    assert vault.reader.stats().document_count == 2


async def test_the_server_starts_without_waiting_for_its_builds(
    source: Path, tmp_path: Path
) -> None:
    # The embeddings are queued behind the held build (#559, #674, #713).
    config = ProjectConfig(
        source_dir=source,
        index_path=tmp_path / "fts.db",
        embeddings_path=tmp_path / "vectors",
    )
    with (
        held_build() as held,
        patch(
            "markdown_vault_core.providers.get_embedding_provider",
            return_value=MockEmbeddingProvider(),
        ),
    ):
        service = Service(config)
        try:
            await service.start()
            index = service.vault.index
            # A start that waited returns only once the held build gave up.
            assert not index.is_drained()
            assert not index.is_queryable()
            held.release()
            assert await asyncio.to_thread(index.wait_for_drain, 10)
            assert index.is_queryable()
            assert index.embeddings_status()["chunk_count"] == 1
        finally:
            held.release()
            await service.stop()
