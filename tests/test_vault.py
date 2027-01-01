"""Integration tests for Vault."""

from __future__ import annotations

import math
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING
from unittest.mock import ANY, create_autospec

import pytest

from markdown_vault_core.exceptions import (
    ConcurrentModificationError,
    DocumentExistsError,
    DocumentNotFoundError,
    InvalidRequestError,
    NoteTooLargeError,
    ReadOnlyError,
)
from markdown_vault_core.git import GitWriteStrategy
from markdown_vault_core.hashing import compute_file_hash
from markdown_vault_core.scanner import HeadingChunker, WholeDocumentChunker
from markdown_vault_core.types import (
    DeleteResult,
    EditResult,
    SubtreeToc,
    TocEntry,
    WriteResult,
)
from markdown_vault_core.vault import Vault, VaultSettings, _resolve_chunk_strategy
from tests.conftest import wait_for_writer_drain
from tests.fixtures.embedding_provider import CountingProvider, MockEmbeddingProvider

if TYPE_CHECKING:
    from pathlib import Path


# ---------------------------------------------------------------------------
# Indexing and searching: what the vault passes on; tested in
# test_managers_index.py and test_managers_search.py
# ---------------------------------------------------------------------------


@pytest.mark.medium
def test_the_settings_decide_what_is_indexed_and_found(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    (root / "drafts").mkdir(parents=True)
    sections = "".join(f"## Part {n}\n\nzebra {n}\n\n" for n in range(3))
    (root / "tagged.md").write_text(f"---\ncluster: fiction\n---\n{sections}")
    (root / "plain.md").write_text("# Plain\n\nzebra\n")
    (root / "drafts/wip.md").write_text("# Wip\n\nzebra\n")
    vault = Vault(
        source_dir=root,
        settings=VaultSettings(
            embeddings_path=tmp_path / "embeddings",
            indexed_frontmatter_fields=["cluster"],
            exclude_patterns=["drafts/**"],
            max_chunk_words=5,
            chunks_per_file=1,
        ),
        embedding_provider=MockEmbeddingProvider(),
    )
    try:
        assert vault.index.build_index().documents_indexed == 2
        chunks = vault.index.build_embeddings()
        assert chunks == 4  # one for each part of the tagged note, one for the other
        reader = vault.reader
        for mode in ("keyword", "semantic", "hybrid"):
            found = reader.search("zebra", mode=mode)
            assert {hit.path for hit in found} == {"plain.md", "tagged.md"}, mode
            (tagged,) = reader.search(
                "zebra", mode=mode, filters={"cluster": "fiction"}
            )
            assert tagged.path == "tagged.md", mode
            assert len(tagged.sections) == 1, mode  # of three that match
        assert reader.list_tags("cluster") == ["fiction"]
        assert [note.path for note in reader.list_documents()] == [
            "plain.md",
            "tagged.md",
        ]
        stats = reader.stats()
        assert (stats.document_count, stats.chunk_count) == (2, chunks)
        assert stats.semantic_search_available is True
        assert vault.index.embeddings_status()["chunk_count"] == chunks
    finally:
        vault.close()


@pytest.mark.medium
def test_the_settings_decide_the_length_and_the_overlap_of_a_chunk(
    tmp_path: Path,
) -> None:
    """How a note is cut is tested in ``test_scanner_adaptive_chunking.py``."""
    (tmp_path / "a.md").write_text("ant bee cat dog elk fox")
    provider = CountingProvider()
    vault = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(
            max_chunk_chars=11, chunk_overlap_words=1, embed_context=False
        ),
        embedding_provider=provider,
    )
    try:
        vault.index.build_index()
        vault.index.build_embeddings()
    finally:
        vault.close()
    assert provider.texts == ["ant bee cat", "cat\n\ndog elk fox"]


@pytest.mark.medium
def test_the_settings_decide_how_a_note_is_ranked_and_shown(tmp_path: Path) -> None:
    """What each setting does is tested in ``test_managers_search.py``."""
    (tmp_path / "high").mkdir()
    (tmp_path / "low").mkdir()
    text = "zebra ant bee cat dog elk fox"
    (tmp_path / "high" / "one.md").write_text(f"# One\n\n{text}\n")
    (tmp_path / "low" / "one.md").write_text(f"# One\n\n{text}\n")
    (tmp_path / "high" / "two.md").write_text(
        f"# Two\n\n{text}\n\n## More\n" + "\nhen\n" * 20
    )
    vault = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(
            folder_weights={"low": 0.5}, length_downweight_alpha=1.0, snippet_words=3
        ),
    )
    try:
        vault.index.build_index()
        hits = {hit.path: hit for hit in vault.reader.search("zebra", mode="keyword")}
    finally:
        vault.close()
    score = hits["high/one.md"].score
    assert hits["low/one.md"].score == pytest.approx(score * 0.5)
    # Ranked down for its length: its match is one of two chunks.
    assert hits["high/two.md"].score == pytest.approx(score / (1 + math.log(2)))
    (section,) = hits["high/one.md"].sections
    assert "zebra" in section.content
    assert "dog" not in section.content


@pytest.mark.medium
def test_a_restarted_vault_goes_on_from_its_files(tmp_path: Path) -> None:
    root = tmp_path / "vault"
    root.mkdir()
    (root / "kept.md").write_text("# Kept\n\nzebra\n")
    (root / "gone.md").write_text("# Gone\n\nzebra\n")
    settings = VaultSettings(
        index_path=tmp_path / "index.db",
        embeddings_path=tmp_path / "embeddings",
        state_path=tmp_path / "state.json",
    )
    provider = CountingProvider()
    first = Vault(source_dir=root, settings=settings, embedding_provider=provider)
    try:
        first.index.build_index()
        assert first.index.build_embeddings() == 2
    finally:
        first.close()

    provider.requests.clear()
    (root / "gone.md").unlink()
    (root / "new.md").write_text("# New\n\nzebra\n")
    second = Vault(source_dir=root, settings=settings, embedding_provider=provider)
    try:
        # Nothing is read again until the reindex compares the files.
        built = second.index.build_index()
        assert (built.documents_indexed, built.chunks_indexed) == (2, 0)
        result = second.index.reindex()
        assert (result.added, result.modified, result.deleted) == (1, 0, 1)
        assert result.unchanged == 1
        assert second.index.build_embeddings() == 1
        ((embedded,),) = provider.requests
        assert "# New" in embedded
        for mode in ("keyword", "semantic"):
            found = second.reader.search("zebra", mode=mode)
            assert {hit.path for hit in found} == {"kept.md", "new.md"}, mode
    finally:
        second.close()


# ---------------------------------------------------------------------------
# Reading: what the vault passes on; tested in test_managers_document_read.py
# ---------------------------------------------------------------------------


@pytest.mark.medium
def test_reading_takes_its_arguments_and_the_read_limit(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.md").write_text("# A\n## Part\nbody\n")
    (tmp_path / "sub" / "b.md").write_text("b")
    vault = Vault(source_dir=tmp_path, settings=VaultSettings(max_note_read_bytes=8))
    try:
        vault.index.build_index()
        reader = vault.reader
        small = reader.read("sub/b.md")
        assert small is not None
        assert (small.path, small.content) == ("sub/b.md", "b")
        assert reader.read_etag("sub/b.md").etag == small.etag
        with pytest.raises(NoteTooLargeError):
            reader.read("sub/a.md")
        section = reader.read("sub/a.md", section="Part")
        assert section is not None
        assert section.content == "body"
        outline = reader.get_toc("sub", max_level=1, max_notes=1)
        assert isinstance(outline, SubtreeToc)
        assert [(n.path, n.headings) for n in outline.notes] == [
            ("sub/a.md", [TocEntry("A", 1)])
        ]
        assert outline.truncated is True
    finally:
        vault.close()


# ---------------------------------------------------------------------------
# Write operations
# ---------------------------------------------------------------------------


@pytest.mark.medium
def test_writes_take_their_arguments_and_reach_the_index(tmp_path: Path) -> None:
    """What each write does is tested in ``test_managers_document_write.py``."""
    note, log = tmp_path / "a.md", tmp_path / "log.md"
    reports: list[tuple[object, ...]] = []
    vault = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(read_only=False),
        on_write=lambda *write: reports.append(write),
    )

    def found(word: str) -> list[str]:
        wait_for_writer_drain(vault)
        return [hit.path for hit in vault.reader.search(word, mode="keyword")]

    try:
        vault.index.build_index()
        created = vault.writer.write("a.md", "walnut", {"kind": "tree"})
        assert created == WriteResult(path="a.md", created=True)
        assert found("walnut") == ["a.md"]
        with pytest.raises(ConcurrentModificationError):
            vault.writer.write("a.md", "x", if_match="stale")
        with pytest.raises(ConcurrentModificationError):
            vault.writer.append("a.md", "x", "stale")
        with pytest.raises(ConcurrentModificationError):
            vault.writer.delete("a.md", "stale")
        with pytest.raises(DocumentNotFoundError):
            vault.writer.append("log.md", "hazel")
        started = vault.writer.append("log.md", "hazel", create_if_missing=True)
        assert started == WriteResult(path="log.md", created=True)
        assert found("hazel") == ["log.md"]
        deleted = vault.writer.delete("a.md", compute_file_hash(note))
        assert deleted == DeleteResult(path="a.md")
        assert found("walnut") == []
    finally:
        vault.close()  # the reports are made on another thread
    assert not note.exists()
    assert reports == [
        (note, "---\nkind: tree\n---\n\nwalnut", "write"),
        (log, "hazel", "edit"),
        (note, "", "delete"),
    ]


@pytest.mark.medium
@pytest.mark.parametrize(
    ("settings", "refusal"),
    [
        (VaultSettings(), ReadOnlyError),
        (
            VaultSettings(read_only=False, write_protect_existing=True),
            DocumentExistsError,
        ),
    ],
    ids=["by default", "protected"],
)
def test_the_settings_decide_what_may_be_written(
    tmp_path: Path, settings: VaultSettings, refusal: type[Exception]
) -> None:
    (tmp_path / "a.md").write_text("old\n")
    vault = Vault(source_dir=tmp_path, settings=settings)
    try:
        vault.index.build_index()
        with pytest.raises(refusal):
            vault.writer.write("a.md", "new\n")
    finally:
        vault.close()
    assert (tmp_path / "a.md").read_text() == "old\n"


@pytest.mark.medium
def test_an_edit_takes_its_arguments_and_reaches_the_index(tmp_path: Path) -> None:
    """What an edit replaces is tested in ``test_utils_text_edit.py``."""
    note = tmp_path / "a.md"
    note.write_text("walnut\noak\nwalnut\n")
    reports: list[tuple[object, ...]] = []
    vault = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(read_only=False),
        on_write=lambda *write: reports.append(write),
    )

    def found(word: str) -> list[str]:
        return [hit.path for hit in vault.reader.search(word, mode="keyword")]

    try:
        vault.index.build_index()
        assert found("walnut") == ["a.md"]
        with pytest.raises(ConcurrentModificationError):
            vault.writer.edit("a.md", "walnut", "x", "stale", line_start=1, line_end=1)
        for start, end, etag in ((2, 3, compute_file_hash(note)), (1, 2, None)):
            result = vault.writer.edit(
                "a.md", "walnut", "hazel", etag, line_start=start, line_end=end
            )
            assert result == EditResult(path="a.md", replacements=1)
        assert note.read_text() == "hazel\noak\nhazel\n"
        wait_for_writer_drain(vault)
        assert (found("hazel"), found("walnut")) == (["a.md"], [])
    finally:
        vault.close()  # the reports are made on another thread
    assert reports == [
        (note, "walnut\noak\nhazel\n", "edit"),
        (note, "hazel\noak\nhazel\n", "edit"),
    ]


@pytest.mark.medium
def test_the_vectors_follow_each_write(tmp_path: Path) -> None:
    """The writer thread embeds what a write changed, with nobody asking."""
    root = tmp_path / "vault"
    root.mkdir()
    (root / "old.md").write_text("# Old\n\nzebra\n")
    vault = Vault(
        source_dir=root,
        settings=VaultSettings(
            embeddings_path=tmp_path / "embeddings", read_only=False
        ),
        embedding_provider=MockEmbeddingProvider(),
    )

    def found() -> set[str]:
        wait_for_writer_drain(vault)
        return {hit.path for hit in vault.reader.search("zebra", mode="semantic")}

    try:
        vault.index.build_index()
        vault.index.build_embeddings()
        assert found() == {"old.md"}
        vault.writer.write("new.md", "# New\n\nzebra\n")
        assert found() == {"old.md", "new.md"}
        vault.writer.rename("new.md", "sub/moved.md")
        assert found() == {"old.md", "sub/moved.md"}
        vault.writer.delete("old.md")
        assert found() == {"sub/moved.md"}
    finally:
        vault.close()


# ---------------------------------------------------------------------------
# Lifecycle: what the vault starts, holds and stops, and what it leaves to its
# caller
# ---------------------------------------------------------------------------


@pytest.mark.medium  # the paused write waits on a second thread
def test_a_write_waits_until_the_pause_ends(tmp_path: Path) -> None:
    vault = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with vault.pause_writes():
                write = pool.submit(vault.writer.write, "a.md", "text")
                # Nothing tells that the write reached the pause, so a write
                # that does not wait is given the time to end.
                with pytest.raises(TimeoutError):
                    write.result(timeout=0.2)
                assert not (tmp_path / "a.md").exists()
            assert write.result(timeout=10).created is True
    finally:
        vault.close()


@pytest.mark.medium
class TestTheStoreItWasGiven:
    """A vault drives the store that keeps its history; its caller closes it."""

    def test_it_is_synced_started_and_stopped_but_not_closed(
        self, tmp_path: Path
    ) -> None:
        store = create_autospec(GitWriteStrategy, instance=True)
        vault = Vault(
            source_dir=tmp_path,
            settings=VaultSettings(git_pull_interval_s=60),
            git_strategy=store,
        )
        try:
            vault.sync_from_remote_before_index()
            store.sync_once.assert_called_once_with(tmp_path)
            store.start.assert_not_called()
            vault.start()
            store.start.assert_called_once_with(
                repo_path=tmp_path, pull_interval_s=60, on_tick=ANY
            )
            store.stop.assert_not_called()
            vault.stop()
            store.stop.assert_called_once_with()
            store.stop.reset_mock()
        finally:
            vault.close()
        # Closing ends the pull loop, which calls back into the vault (#1765).
        store.stop.assert_called_once_with()
        store.close.assert_not_called()

    def test_without_an_interval_nothing_is_pulled(self, tmp_path: Path) -> None:
        store = create_autospec(GitWriteStrategy, instance=True)
        vault = Vault(source_dir=tmp_path, git_strategy=store)
        try:
            vault.sync_from_remote_before_index()
            vault.start()
        finally:
            vault.close()
        store.sync_once.assert_not_called()
        store.start.assert_not_called()

    def test_a_forced_pull_is_the_stores_own_with_the_vaults_writes_held(
        self, tmp_path: Path
    ) -> None:
        """The store holds the writes around its merge, so the vault does not (#571)."""
        store = create_autospec(GitWriteStrategy, instance=True)
        vault = Vault(source_dir=tmp_path, git_strategy=store)
        try:
            # The recorder has no public name; only its own drain will do here.
            store.set_write_quiescer.assert_called_once_with(
                pause_writes=vault.pause_writes,
                drain_writes=vault._write_callback.drain,
            )
            assert vault.force_pull() is store.force_pull.return_value
            store.force_pull.assert_called_once_with(dry_run=False)
        finally:
            vault.close()


@pytest.mark.medium
def test_closing_ends_its_threads_and_leaves_the_callback_open(tmp_path: Path) -> None:
    """The callback is closed by who built it (#1765)."""
    before = set(threading.enumerate())
    on_write = create_autospec(GitWriteStrategy, instance=True)
    vault = Vault(
        source_dir=tmp_path, settings=VaultSettings(read_only=False), on_write=on_write
    )
    try:
        vault.writer.write("a.md", "text")
    finally:
        vault.close()
    assert set(threading.enumerate()) <= before
    on_write.assert_called_once()
    assert on_write.call_args.args == (tmp_path / "a.md", "text", "write")
    on_write.close.assert_not_called()


# ---------------------------------------------------------------------------
# Attachments: what the vault passes on; the behaviour is tested at ArtifactStore,
# SearchManager and the content store
# ---------------------------------------------------------------------------


@pytest.mark.medium
class TestAttachmentWiring:
    def test_the_settings_decide_what_is_served(self, tmp_path: Path) -> None:
        for name in ("assets/a.xyz", "assets/b.png", "trash/c.xyz"):
            (tmp_path / name).parent.mkdir(exist_ok=True)
            (tmp_path / name).write_bytes(b"x")
        settings = VaultSettings(
            attachment_extensions=["xyz"], exclude_patterns=["trash/**"]
        )
        vault = Vault(source_dir=tmp_path, settings=settings)
        try:
            vault.index.build_index()
            listed = vault.reader.list_documents(include_attachments=True)
            assert [item.path for item in listed] == ["assets/a.xyz"]
            assert vault.reader.stats().attachment_extensions == ["xyz"]
            assert vault.reader.read_attachment("assets/a.xyz").size_bytes == 1
            with pytest.raises(InvalidRequestError, match="allowlist"):
                vault.reader.read_attachment("assets/b.png")
        finally:
            vault.close()

    def test_a_stale_etag_refuses_each_change(self, tmp_path: Path) -> None:
        (tmp_path / "a.png").write_bytes(b"x")
        vault = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
        try:
            vault.index.build_index()
            with pytest.raises(ConcurrentModificationError):
                vault.writer.write_attachment("a.png", b"y", if_match="stale")
            with pytest.raises(ConcurrentModificationError):
                vault.writer.rename("a.png", "b.png", if_match="stale")
            with pytest.raises(ConcurrentModificationError):
                vault.writer.delete("a.png", if_match="stale")
        finally:
            vault.close()
        assert [f.name for f in tmp_path.glob("*.png")] == ["a.png"]
        assert (tmp_path / "a.png").read_bytes() == b"x"

    def test_each_change_lands_and_is_reported_once(self, tmp_path: Path) -> None:
        reports: list[tuple[object, ...]] = []
        vault = Vault(
            source_dir=tmp_path,
            settings=VaultSettings(read_only=False),
            on_write=lambda *write: reports.append(write),
        )
        first, second = tmp_path / "a.png", tmp_path / "docs" / "b.png"
        try:
            vault.index.build_index()
            vault.writer.write_attachment("a.png", b"x")
            assert first.read_bytes() == b"x"
            renamed = vault.writer.rename("a.png", "docs/b.png")
            assert (renamed.old_path, renamed.new_path) == ("a.png", "docs/b.png")
            assert not first.exists()
            assert second.read_bytes() == b"x"
            assert vault.writer.delete("docs/b.png").path == "docs/b.png"
            assert not second.exists()
        finally:
            vault.close()  # the reports are made on another thread
        assert reports == [
            (first, "", "write"),
            (second, "", "rename"),
            (second, "", "delete"),
        ]


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------


@pytest.mark.small
@pytest.mark.parametrize(
    ("name", "chunker"), [("whole", WholeDocumentChunker), ("heading", HeadingChunker)]
)
def test_a_chunk_strategy_has_a_name(name: str, chunker: type) -> None:
    assert type(_resolve_chunk_strategy(name)) is chunker


@pytest.mark.small
def test_a_chunk_strategy_may_be_the_callers_own() -> None:
    strategy = WholeDocumentChunker()
    assert _resolve_chunk_strategy(strategy) is strategy


@pytest.mark.small
def test_an_unknown_chunk_strategy_is_refused() -> None:
    with pytest.raises(ValueError, match="Unknown chunk_strategy 'paragraph'"):
        _resolve_chunk_strategy("paragraph")


# The 39 flat delegators removed in PR4a (#627) — reachable only via the facets.
_REMOVED_FLAT_METHODS = [
    "search", "read", "read_attachment", "list_documents", "list_folders",
    "list_tags", "get_toc", "get_recent", "get_similar", "get_context",
    "get_history", "get_diff", "stats", "write", "edit", "delete", "rename",
    "write_attachment", "get_backlinks", "get_outlinks", "get_broken_links",
    "get_orphan_notes", "get_most_linked", "get_connection_path", "build_index",
    "build_index_async", "reindex", "reindex_async", "build_embeddings",
    "build_embeddings_async", "is_queryable", "is_drained", "wait_for_drain",
    "wait_until_queryable", "write_generation", "get_index_status",
    "embeddings_status", "start_background_build_index", "should_use_background_build",
]  # fmt: skip
# Facet accessors + lifecycle the thin facade still exposes.
_RETAINED_SURFACE = [
    "reader", "writer", "graph", "index",
    "start", "stop", "close", "pause_writes", "force_pull",
    "sync_from_remote_before_index",
]  # fmt: skip


@pytest.mark.small
class TestVaultThinSurface:
    """The facade is a thin composition root after the flat delegators (PR4a)."""

    def test_flat_delegators_are_gone(self) -> None:
        present = [m for m in _REMOVED_FLAT_METHODS if hasattr(Vault, m)]
        assert present == [], f"flat delegators still on Vault: {present}"

    def test_facet_accessors_and_lifecycle_retained(self) -> None:
        missing = [m for m in _RETAINED_SURFACE if not hasattr(Vault, m)]
        assert missing == [], f"retained surface missing from Vault: {missing}"
