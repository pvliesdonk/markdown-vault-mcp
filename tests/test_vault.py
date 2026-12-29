"""Integration tests for Vault."""

from __future__ import annotations

import concurrent.futures
from typing import TYPE_CHECKING, Literal
from unittest.mock import create_autospec

import pytest

from markdown_vault_mcp.config_sections._assembly import (
    to_vault_instances,
    to_vault_settings,
)
from markdown_vault_mcp.exceptions import (
    ConcurrentModificationError,
    DocumentExistsError,
    DocumentNotFoundError,
    InvalidRequestError,
    NoteTooLargeError,
    ReadOnlyError,
)
from markdown_vault_mcp.git import GitWriteStrategy
from markdown_vault_mcp.hashing import compute_file_hash
from markdown_vault_mcp.types import (
    DeleteResult,
    EditResult,
    SubtreeToc,
    TocEntry,
    WriteResult,
)
from markdown_vault_mcp.vault import Vault, VaultSettings
from tests.conftest import wait_for_writer_drain
from tests.fixtures.embedding_provider import CountingProvider, MockEmbeddingProvider

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_vault(
    source_dir: Path,
    *,
    state_path: Path | None = None,
    read_only: bool = True,
    on_write: object = None,
    chunk_overlap_words: int = 0,
) -> Vault:
    """Create a Vault with an in-memory index and sensible defaults."""
    return Vault(
        source_dir=source_dir,
        settings=VaultSettings(
            state_path=state_path,
            read_only=read_only,
            chunk_overlap_words=chunk_overlap_words,
        ),
        on_write=on_write,
    )


# ---------------------------------------------------------------------------
# Vault initialization tests
# ---------------------------------------------------------------------------


class TestVaultInit:
    def test_vault_forwards_chunk_overlap_words_to_chunker(
        self, vault_path: Path
    ) -> None:
        """chunk_overlap_words is forwarded to the HeadingChunker."""
        col = _make_vault(vault_path, chunk_overlap_words=7)

        assert col._chunk_strategy.chunk_overlap_words == 7

        col.close()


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


@pytest.fixture
def writable(vault_path: Path) -> Iterator[Vault]:
    """Writable Vault backed by the clean vault fixture."""
    col = _make_vault(vault_path, read_only=False)
    try:
        col.index.build_index()
        yield col
    finally:
        col.close()


@pytest.fixture
def writable_with_embeddings(
    vault_path: Path,
    tmp_path: Path,
    mock_provider: MockEmbeddingProvider,
) -> Iterator[Vault]:
    """Writable Vault with mock embeddings enabled."""
    col = Vault(
        source_dir=vault_path,
        settings=VaultSettings(
            embeddings_path=tmp_path / "embeddings",
            read_only=False,
        ),
        embedding_provider=mock_provider,
    )
    try:
        col.index.build_index()
        col.index.build_embeddings()
        yield col
    finally:
        col.close()


class TestWrite:
    def test_write_updates_vector_index(self, writable_with_embeddings: Vault) -> None:
        """write() with embeddings configured makes the doc findable via semantic search."""
        writable_with_embeddings.writer.write(
            "new_semantic.md",
            "# Unique Quantum Entanglement\n\nContent about quantum physics.\n",
        )
        wait_for_writer_drain(writable_with_embeddings)

        results = writable_with_embeddings.reader.search(
            "quantum entanglement", mode="semantic"
        )
        paths = [r.path for r in results]
        assert "new_semantic.md" in paths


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


class TestDelete:
    def test_delete_removes_from_vector_index(
        self, writable_with_embeddings: Vault
    ) -> None:
        """delete() removes the document from semantic search results."""
        # Confirm the doc is reachable via semantic search first.
        before = writable_with_embeddings.reader.search(
            "simple document", mode="semantic"
        )
        assert any(r.path == "simple.md" for r in before)

        writable_with_embeddings.writer.delete("simple.md")
        wait_for_writer_drain(writable_with_embeddings)

        after = writable_with_embeddings.reader.search(
            "simple document", mode="semantic"
        )
        assert not any(r.path == "simple.md" for r in after)


@pytest.mark.medium  # the writer thread brings both indexes up to date
@pytest.mark.parametrize("mode", ["keyword", "semantic"])
def test_a_renamed_note_is_found_at_its_new_path_only(
    writable_with_embeddings: Vault, mode: Literal["keyword", "semantic"]
) -> None:
    vault = writable_with_embeddings
    before = {r.path for r in vault.reader.search("Simple Document", mode=mode)}
    vault.writer.rename("simple.md", "new_folder/moved.md")
    wait_for_writer_drain(vault)
    after = {r.path for r in vault.reader.search("Simple Document", mode=mode)}
    assert "simple.md" in before
    assert after == before - {"simple.md"} | {"new_folder/moved.md"}


# ---------------------------------------------------------------------------
# Concurrent write safety
# ---------------------------------------------------------------------------


class TestConcurrentWrites:
    def test_concurrent_writes(self, writable: Vault, vault_path: Path) -> None:
        """10 simultaneous write() calls to distinct paths all succeed.

        Uses :class:`concurrent.futures.ThreadPoolExecutor` to exercise the
        ``_write_lock`` on a single Vault instance.
        """
        paths = [f"concurrent_write_{i}.md" for i in range(10)]

        def do_write(p: str) -> None:
            writable.writer.write(p, f"# Note {p}\n\nContent for {p}.\n")

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(do_write, p) for p in paths]
            for fut in concurrent.futures.as_completed(futures):
                fut.result()  # re-raise any exception from the thread

        wait_for_writer_drain(writable)

        # All 10 files must exist on disk.
        for p in paths:
            assert (vault_path / p).is_file(), f"Expected {p} to exist on disk"

        # All 10 files must be discoverable via search.
        results = writable.reader.search("Content for", mode="keyword", limit=20)
        result_paths = {r.path for r in results}
        for p in paths:
            assert p in result_paths, f"Expected {p} to be searchable"

    def test_concurrent_write_and_edit(self, writable: Vault, vault_path: Path) -> None:
        """Simultaneous edit() calls on distinct unique strings do not corrupt data.

        Writes a file with 10 uniquely-labelled sections, then submits 10
        concurrent edits each replacing a different label.  Verifies all
        replacements land without data loss.
        """
        # Build a file where each line contains a unique token.
        lines = [f"Section-Token-{i}: original text\n" for i in range(10)]
        writable.writer.write("concurrent_edit.md", "".join(lines))

        def do_edit(i: int) -> None:
            writable.writer.edit(
                "concurrent_edit.md",
                f"Section-Token-{i}: original text",
                f"Section-Token-{i}: replaced text",
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(do_edit, i) for i in range(10)]
            for fut in concurrent.futures.as_completed(futures):
                fut.result()

        # All replacements must appear in the final file; none lost.
        final = (vault_path / "concurrent_edit.md").read_text(encoding="utf-8")
        for i in range(10):
            assert f"Section-Token-{i}: replaced text" in final, (
                f"Token {i} replacement missing from final file"
            )
            assert f"Section-Token-{i}: original text" not in final, (
                f"Token {i} original text still present after replacement"
            )

    # Medium: the write waits on a second thread, and the pause is shown by its
    # not finishing within a short real wait.
    @pytest.mark.medium
    def test_pause_writes_blocks_write(self, vault_path: Path) -> None:
        """pause_writes() queues write() calls until the context exits."""
        import threading

        col = Vault(source_dir=vault_path, settings=VaultSettings(read_only=False))

        finished = threading.Event()

        def do_write() -> None:
            col.writer.write("paused.md", "# Paused\n")
            finished.set()

        with col.pause_writes():
            t = threading.Thread(target=do_write, daemon=True)
            t.start()
            assert not finished.wait(timeout=0.2), "the write did not wait"

        t.join(timeout=2.0)
        assert finished.is_set()

    def test_start_and_stop_delegate_to_git_strategy_close_does_not(
        self, vault_path: Path
    ) -> None:
        """start() and stop() call into the git strategy; close() leaves it to its owner (#1765)."""

        class DummyGitStrategy:
            def __init__(self) -> None:
                self.started: dict[str, object] | None = None
                self.stopped = False
                self.closed = False

            def set_commit_observer(self, observer: object) -> None:
                self.commit_observer = observer

            def set_write_quiescer(
                self, *, pause_writes: object, drain_writes: object
            ) -> None:
                # Vault wires the write-quiescer here at construction (#571).
                self.quiescer = {
                    "pause_writes": pause_writes,
                    "drain_writes": drain_writes,
                }

            def start(
                self,
                *,
                repo_path: Path,
                pull_interval_s: int,
                on_tick: object,
            ) -> None:
                self.started = {
                    "repo_path": repo_path,
                    "pull_interval_s": pull_interval_s,
                    "on_tick": on_tick,
                }

            def stop(self) -> None:
                self.stopped = True

            def close(self) -> None:
                self.closed = True

            def sync_once(self, _repo_path: Path) -> bool:
                return False

        git_strategy = DummyGitStrategy()
        col = Vault(
            source_dir=vault_path,
            settings=VaultSettings(
                read_only=False,
                git_pull_interval_s=60,
            ),
            git_strategy=git_strategy,  # type: ignore[arg-type]
        )

        col.start()
        assert git_strategy.started is not None
        assert git_strategy.started["repo_path"] == vault_path
        assert git_strategy.started["pull_interval_s"] == 60

        # Verify Vault.stop() delegates to git_strategy.stop() (Option C lifecycle).
        col.stop()
        assert git_strategy.stopped is True

        col.close()
        # The strategy was injected, so the vault must not close it (#1765).
        assert git_strategy.closed is False

    @pytest.mark.medium
    def test_a_forced_pull_is_the_stores_own_with_the_vaults_writes_held(
        self, vault_path: Path
    ) -> None:
        """The store holds the writes around its merge, so the vault does not (#571)."""
        store = create_autospec(GitWriteStrategy, instance=True)
        vault = Vault(source_dir=vault_path, git_strategy=store)
        try:
            # The recorder has no public name; only its own drain will do here.
            store.set_write_quiescer.assert_called_once_with(
                pause_writes=vault.pause_writes,
                drain_writes=vault._write_callback.drain,
            )
            assert vault.force_pull() is store.force_pull.return_value
            store.force_pull.assert_called_once_with()
        finally:
            vault.close()

    def test_close_leaves_an_injected_on_write_to_its_owner(
        self, vault_path: Path
    ) -> None:
        """close() drains pending write callbacks but never closes on_write (#1765)."""

        class RecordingCallback:
            def __init__(self) -> None:
                self.fired = 0
                self.closed = False

            def __call__(self, *_args: object, **_kwargs: object) -> None:
                self.fired += 1

            def close(self) -> None:
                self.closed = True

        on_write = RecordingCallback()
        col = Vault(
            source_dir=vault_path,
            settings=VaultSettings(read_only=False),
            on_write=on_write,  # type: ignore[arg-type]
        )
        col.index.build_index()
        col.writer.write("owned.md", "# Owned\n")
        col.close()

        assert on_write.fired == 1
        assert on_write.closed is False

    def test_close_stops_the_pull_loop_it_started_without_closing_the_strategy(
        self, vault_path: Path
    ) -> None:
        """close() stops what start() started; the strategy stays open for its owner (#1765)."""

        class DummyGitStrategy:
            def __init__(self) -> None:
                self.stopped = False
                self.closed = False

            def set_commit_observer(self, observer: object) -> None:
                self.commit_observer = observer

            def set_write_quiescer(
                self, *, pause_writes: object, drain_writes: object
            ) -> None:
                self.quiescer = (pause_writes, drain_writes)

            def start(
                self,
                *,
                repo_path: Path,
                pull_interval_s: int,
                on_tick: object,
            ) -> None:
                self.started = (repo_path, pull_interval_s, on_tick)

            def stop(self) -> None:
                self.stopped = True

            def close(self) -> None:
                self.closed = True

            def sync_once(self, _repo_path: Path) -> bool:
                return False

        git_strategy = DummyGitStrategy()
        col = Vault(
            source_dir=vault_path,
            settings=VaultSettings(read_only=False, git_pull_interval_s=60),
            git_strategy=git_strategy,  # type: ignore[arg-type]
        )
        col.start()

        col.close()

        assert git_strategy.stopped is True
        assert git_strategy.closed is False

    def test_sync_from_remote_before_index_calls_sync_once(
        self, vault_path: Path
    ) -> None:
        """sync_from_remote_before_index() calls git sync when enabled."""

        class DummyGitStrategy:
            def __init__(self) -> None:
                self.calls: list[Path] = []

            def set_commit_observer(self, observer: object) -> None:
                self.commit_observer = observer

            def set_write_quiescer(
                self, *, pause_writes: object, drain_writes: object
            ) -> None:
                # Vault wires the write-quiescer here at construction (#571).
                pass

            def sync_once(self, repo_path: Path) -> bool:
                self.calls.append(repo_path)
                return False

            def close(self) -> None:
                return None

        git_strategy = DummyGitStrategy()
        col = Vault(
            source_dir=vault_path,
            git_strategy=git_strategy,  # type: ignore[arg-type]
            settings=VaultSettings(
                git_pull_interval_s=60,
            ),
        )

        col.sync_from_remote_before_index()
        assert git_strategy.calls == [vault_path]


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
# Gap coverage: _resolve_chunk_strategy
# ---------------------------------------------------------------------------


class TestResolveChunkStrategy:
    def test_whole_returns_whole_document_chunker(self) -> None:
        """_resolve_chunk_strategy('whole') returns a WholeDocumentChunker."""
        from markdown_vault_mcp.scanner import WholeDocumentChunker
        from markdown_vault_mcp.vault import _resolve_chunk_strategy

        result = _resolve_chunk_strategy("whole")
        assert isinstance(result, WholeDocumentChunker)

    def test_heading_returns_heading_chunker(self) -> None:
        """_resolve_chunk_strategy('heading') returns a HeadingChunker."""
        from markdown_vault_mcp.scanner import HeadingChunker
        from markdown_vault_mcp.vault import _resolve_chunk_strategy

        result = _resolve_chunk_strategy("heading")
        assert isinstance(result, HeadingChunker)

    def test_unknown_string_raises_value_error(self) -> None:
        """_resolve_chunk_strategy raises ValueError for unrecognised string."""
        from markdown_vault_mcp.vault import _resolve_chunk_strategy

        with pytest.raises(ValueError, match="Unknown chunk_strategy"):
            _resolve_chunk_strategy("paragraph")

    def test_strategy_instance_passes_through(self) -> None:
        """_resolve_chunk_strategy passes a ChunkStrategy instance through unchanged."""
        from markdown_vault_mcp.scanner import WholeDocumentChunker
        from markdown_vault_mcp.vault import _resolve_chunk_strategy

        strategy = WholeDocumentChunker()
        result = _resolve_chunk_strategy(strategy)
        assert result is strategy


class TestReindexThreadSafety:
    """Verify that reindex() and write() do not corrupt the index when concurrent."""

    def test_reindex_and_write_concurrent(
        self, tmp_path: Path, vault_path: Path
    ) -> None:
        """Concurrent reindex + write does not crash or corrupt the FTS index."""
        state_path = tmp_path / "state.json"
        col = _make_vault(vault_path, state_path=state_path, read_only=False)
        col.index.build_index()

        # Add a file that reindex will discover.
        (vault_path / "concurrent_new.md").write_text(
            "# Concurrent\n\nNew file for reindex.\n"
        )

        def do_reindex() -> None:
            col.index.reindex()

        def do_write() -> None:
            col.writer.write("written_during_reindex.md", "# Written\n\nBody.\n")

        # Run reindex and write concurrently — should not raise.
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(do_reindex), pool.submit(do_write)]
            for f in concurrent.futures.as_completed(futures):
                f.result()  # raises if the thread raised

        # Both documents must be readable — index is not corrupted.
        concurrent_note = col.reader.read("concurrent_new.md")
        assert concurrent_note is not None, "reindex should have indexed the new file"
        written = col.reader.read("written_during_reindex.md")
        assert written is not None, "write during reindex must persist"


# ---------------------------------------------------------------------------
# Deferred embedding and callback tests (issue #175)
# ---------------------------------------------------------------------------


class TestDeferredEmbeddings:
    """Tests for the deferred embedding update mechanism."""

    def test_dirty_docs_flushed_on_semantic_search(
        self,
        vault_path: Path,
        tmp_path: Path,
        mock_provider: MockEmbeddingProvider,
    ) -> None:
        """Dirty documents are re-embedded via the writer after a write (#559).

        Pre-#559 the test asserted on ``_index_mgr._dirty_embeddings`` and
        relied on ``semantic_search`` triggering an inline flush.  Now the
        single-owner :class:`IndexWriter` owns the vector-dirty set and
        flushes it as a follow-up job; ``wait_for_writer_drain`` is the
        observation point.
        """
        col = Vault(
            source_dir=vault_path,
            settings=VaultSettings(
                embeddings_path=tmp_path / "embeddings",
                read_only=False,
            ),
            embedding_provider=mock_provider,
        )
        col.index.build_index()
        col.index.build_embeddings()

        col.writer.write(
            "deferred_doc.md",
            "# Deferred Embedding\n\nUniqueContentForTest.\n",
        )

        # Drain the writer so FTS update + vector flush both complete.
        wait_for_writer_drain(col)

        # Semantic search no longer triggers an inline flush; the writer
        # has already done the work by the time drain returns.
        results = col.reader.search("UniqueContentForTest", mode="semantic")
        paths = [r.path for r in results]
        assert "deferred_doc.md" in paths
        # Writer's vector-dirty set should be empty after the drain.
        assert col._coordinator.writer.get_status()["dirty_embeddings"] == 0

    def test_dirty_docs_flushed_on_close(
        self,
        vault_path: Path,
        tmp_path: Path,
        mock_provider: MockEmbeddingProvider,
    ) -> None:
        """Dirty documents are re-embedded when close() is called (#559).

        Post-#559 the writer joins on close, so any pending vector work
        finishes before ``close()`` returns.
        """
        embeddings_path = tmp_path / "embeddings"
        col = Vault(
            source_dir=vault_path,
            settings=VaultSettings(
                embeddings_path=embeddings_path,
                read_only=False,
            ),
            embedding_provider=mock_provider,
        )
        col.index.build_index()
        col.index.build_embeddings()

        col.writer.write(
            "close_flush.md",
            "# Close Flush\n\nContent to be flushed on close.\n",
        )

        col.close()
        # After close, the writer's queue and dirty sets must be empty.
        status = col._coordinator.writer.get_status()
        assert status["dirty_paths"] == 0
        assert status["dirty_embeddings"] == 0

    def test_git_callback_fires_eventually(self, vault_path: Path) -> None:
        """Git callback fires in the background after write returns."""
        import threading

        event = threading.Event()
        calls: list = []

        def slow_callback(*args: object) -> None:
            calls.append(args)
            event.set()

        col = _make_vault(vault_path, read_only=False, on_write=slow_callback)
        col.index.build_index()

        col.writer.write("bg_callback.md", "# Background\n\nTest.\n")

        # Callback hasn't fired yet (it's in a background thread).
        # Wait for it to complete.
        event.wait(timeout=5)
        assert len(calls) == 1
        _, _, operation = calls[0]
        assert operation == "write"
        col.close()


def test_vault_constructs_chunker_with_max_chunk_words(tmp_path):
    """Vault plumbs max_chunk_words into HeadingChunker."""
    from markdown_vault_mcp.scanner import HeadingChunker
    from markdown_vault_mcp.vault import Vault

    coll = Vault(source_dir=tmp_path, settings=VaultSettings(max_chunk_words=250))
    assert isinstance(coll._chunk_strategy, HeadingChunker)
    assert coll._chunk_strategy.max_chunk_words == 250


def test_vault_build_index_uses_writer(tmp_path):
    """IndexFacet.build_index() routes through the IndexWriter."""
    from markdown_vault_mcp.vault import Vault

    col = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
    try:
        stats = col.index.build_index()
        # IndexWriter is non-None; build_index returned via writer.
        assert col._coordinator.writer is not None
        assert stats is not None
    finally:
        col.close()


def test_vault_writer_is_started_after_construction(tmp_path):
    """The IndexWriter is started by Vault construction."""
    from markdown_vault_mcp.vault import Vault

    col = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
    try:
        assert col._coordinator.writer is not None
        assert col._coordinator.writer._thread is not None  # thread started
        assert col._coordinator.writer._thread.is_alive()
    finally:
        col.close()


def test_vault_build_index_async_returns_future(tmp_path):
    from concurrent.futures import Future

    from markdown_vault_mcp.vault import Vault

    col = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
    try:
        future = col.index.build_index_async()
        assert isinstance(future, Future)
        future.result(timeout=10)
    finally:
        col.close()


def test_vault_reindex_async_returns_future(tmp_path):
    from concurrent.futures import Future

    from markdown_vault_mcp.vault import Vault

    col = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
    try:
        col.index.build_index()  # required precondition
        future = col.index.reindex_async()
        assert isinstance(future, Future)
        future.result(timeout=10)
    finally:
        col.close()


def test_vault_build_embeddings_async_returns_future(tmp_path):
    from concurrent.futures import Future

    from markdown_vault_mcp.vault import Vault
    from tests.conftest import MockEmbeddingProvider

    col = Vault(
        source_dir=tmp_path,
        settings=VaultSettings(
            read_only=False,
            embeddings_path=tmp_path / "vec",
        ),
        embedding_provider=MockEmbeddingProvider(),
    )
    try:
        col.index.build_index()
        future = col.index.build_embeddings_async()
        assert isinstance(future, Future)
        future.result(timeout=10)
    finally:
        col.close()


class TestIsDrained:
    """Tests for IndexFacet.is_drained() (#534)."""

    def test_returns_true_on_idle_writer(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.vault import Vault

        col = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
        try:
            col.index.build_index()
            assert col.index.is_drained() is True
        finally:
            col.close()

    def test_returns_false_when_dirty_paths_present(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.vault import Vault

        col = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
        try:
            col.index.build_index()
            col._coordinator.writer.mark_dirty(["fake.md"])
            assert col.index.is_drained() is False
        finally:
            col.close()

    def test_returns_false_when_dirty_embeddings_present(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.vault import Vault

        col = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
        try:
            col.index.build_index()
            col._coordinator.writer.mark_embedding_dirty(["fake.md"])
            assert col.index.is_drained() is False
        finally:
            col.close()

    def test_returns_false_during_in_flight_job(self, tmp_path: Path) -> None:
        import threading

        from markdown_vault_mcp.indexing import BuildIndex
        from markdown_vault_mcp.vault import Vault

        col = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
        try:
            col.index.build_index()
            release = threading.Event()
            started = threading.Event()
            original_runner = col._coordinator.writer._runners["build_index"]

            def _blocking_runner(job, ctx):
                started.set()
                release.wait(timeout=5)
                return original_runner(job, ctx)

            col._coordinator.writer._runners["build_index"] = _blocking_runner
            try:
                fut = col._coordinator.writer.submit(BuildIndex())
                started.wait(timeout=5)
                assert col.index.is_drained() is False
            finally:
                release.set()
                fut.result(timeout=5)
        finally:
            col.close()


class TestWriteGeneration:
    """Tests for IndexFacet.write_generation() (#534)."""

    def test_increments_on_job_completion(self, tmp_path: Path) -> None:
        from markdown_vault_mcp.vault import Vault

        col = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
        try:
            col.index.build_index()
            gen_before = col.index.write_generation()
            # Submit a no-op write (mark + flush dirty paths) so a job
            # cycle completes through the writer.
            col._coordinator.writer.mark_dirty(["sentinel.md"])
            col._coordinator.writer.drain_dirty_paths()
            from markdown_vault_mcp.indexing import BuildIndex

            col._coordinator.writer.submit(BuildIndex()).result(timeout=5)
            assert col.index.write_generation() > gen_before
        finally:
            col.close()

    def test_monotonic_across_multiple_jobs(self, tmp_path: Path) -> None:
        from itertools import pairwise

        from markdown_vault_mcp.indexing import BuildIndex
        from markdown_vault_mcp.vault import Vault

        col = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
        try:
            col.index.build_index()
            samples = [col.index.write_generation()]
            for _ in range(3):
                col._coordinator.writer.submit(BuildIndex()).result(timeout=5)
                samples.append(col.index.write_generation())
            for prev, cur in pairwise(samples):
                assert cur > prev
        finally:
            col.close()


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


class TestVaultThinSurface:
    """The facade is a thin composition root after the flat delegators (PR4a)."""

    def test_flat_delegators_are_gone(self) -> None:
        present = [m for m in _REMOVED_FLAT_METHODS if hasattr(Vault, m)]
        assert present == [], f"flat delegators still on Vault: {present}"

    def test_facet_accessors_and_lifecycle_retained(self) -> None:
        missing = [m for m in _RETAINED_SURFACE if not hasattr(Vault, m)]
        assert missing == [], f"retained surface missing from Vault: {missing}"


class TestMaxChunkCharsWiring:
    """max_chunk_chars threads from Vault into the default HeadingChunker."""

    def test_vault_passes_max_chunk_chars_to_chunker(self, tmp_path: Path) -> None:
        """An explicit Vault max_chunk_chars reaches the chunker."""
        col = Vault(
            source_dir=tmp_path,
            settings=VaultSettings(
                max_chunk_words=400,
                max_chunk_chars=1234,
            ),
        )
        try:
            assert col._chunk_strategy.max_chunk_chars == 1234
        finally:
            col.close()

    def test_config_derives_chunk_chars_from_provider_context(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """to_vault_instances derives the cap from the provider's context_length.

        A provider reporting a 512-token context yields a char cap of
        round(512 * 2.8) in the kwargs that build the Vault's chunker.
        """
        from markdown_vault_mcp import providers as providers_mod
        from markdown_vault_mcp.config import ProjectConfig
        from tests.conftest import MockEmbeddingProvider

        class _Ctx512Provider(MockEmbeddingProvider):
            @property
            def context_length(self) -> int | None:
                return 512

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDINGS_PATH", str(tmp_path / "emb"))
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_MAX_CHUNK_CHARS", raising=False)
        monkeypatch.setattr(
            providers_mod,
            "get_embedding_provider",
            lambda _config: _Ctx512Provider(),
        )

        config = ProjectConfig.from_env()
        instances = to_vault_instances(config)
        settings = to_vault_settings(config, instances=instances)
        assert settings.max_chunk_chars == round(512 * 2.8)

        col = Vault(
            source_dir=config.source_dir,
            settings=settings,
            embedding_provider=instances.embedding_provider,
            summarizer=instances.summarizer,
            git_strategy=instances.git_strategy,
            on_write=instances.on_write,
        )
        try:
            assert col._chunk_strategy.max_chunk_chars == round(512 * 2.8)
        finally:
            col.close()
