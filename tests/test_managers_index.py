"""What :class:`IndexManager` adds to the units it drives.

The scanner's skip categories, the tracker's comparison, the reconciler's
decisions and the vector slot's recovery have tests of their own. These check
what the manager does with their answers over a real folder.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest

from markdown_vault_core import scanner as scanner_module
from markdown_vault_core._path_policy import closed_patterns
from markdown_vault_core.embed_text import EmbedTextBuilder
from markdown_vault_core.exceptions import (
    EmbeddingsNotPublishedError,
    InvalidRequestError,
)
from markdown_vault_core.fts_index import (
    INDEX_SEMANTICS_VERSION,
    ChunkingMeta,
    FTSIndex,
)
from markdown_vault_core.managers import index as index_module
from markdown_vault_core.scanner import HeadingChunker
from markdown_vault_core.stores.numpy_sidecar import NumpySidecarBackend
from markdown_vault_core.tracker import ChangeTracker
from markdown_vault_core.types import EmbeddingIdentity
from markdown_vault_core.utils.fs import ClosedPattern
from tests.fixtures.clock import FakeClock
from tests.fixtures.embedding_provider import CountingProvider
from tests.fixtures.index_manager import make_index_manager
from tests.fixtures.vectors import metadata_by_path

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_core.managers.index import IndexManager
    from markdown_vault_core.types import ParsedNote
    from tests.fixtures.index_manager import LoadedStore

NOTES = {
    "alpha.md": "---\ntitle: Alpha\n---\n# Alpha\n\nHello world.\n",
    "beta.md": "---\ntitle: Beta\n---\n# Beta\n\nSee [[gamma]].\n",
    "notes/gamma.md": "---\ntitle: Gamma\n---\n# Gamma\n\nGamma content.\n",
    "notes/delta.md": "---\ntitle: Delta\n---\n# Delta\n\nDelta content.\n",
}
# One skip whose parse returned a hash, and one the manager has to hash itself.
SKIPS = {
    "missing_frontmatter": b"# No title\n\nbody\n",
    "encoding_error": b"# Caf\xe9\n",
}
SKIP_DETAILS = {"missing_frontmatter": "title", "encoding_error": "utf-8"}
SCANS = ["build_index", "reindex"]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A vault folder that holds :data:`NOTES`."""
    vault = tmp_path / "vault"
    (vault / "notes").mkdir(parents=True)
    for path, text in NOTES.items():
        (vault / path).write_text(text, encoding="utf-8")
    return vault


def _paths(fts: FTSIndex) -> set[str]:
    return {row["path"] for row in fts.list_notes()}


def _titles(fts: FTSIndex) -> dict[str, str]:
    return {row["path"]: row["title"] for row in fts.list_notes()}


def _edit_titles(root: Path, *paths: str) -> None:
    for path in paths:
        (root / path).write_text("# New\n", encoding="utf-8")


def _vanish(path: Path, *_: object, **__: object) -> None:
    """A ``parse_note`` whose file is deleted while it reads it."""
    path.unlink()
    raise FileNotFoundError(path)


def _embedding_manager(
    root: Path, tmp_path: Path, provider: CountingProvider, **overrides: Any
) -> tuple[IndexManager, FTSIndex, LoadedStore]:
    return make_index_manager(
        root,
        tmp_path,
        embeddings_path=tmp_path / "embeddings",
        embedding_provider=provider,
        **overrides,
    )


def _on_disk(tmp_path: Path, provider: CountingProvider) -> dict[str, Any]:
    """The rows a fresh process would read, by path."""
    identity = EmbeddingIdentity.of(provider, "v1")
    store = NumpySidecarBackend().open(tmp_path / "embeddings", identity)
    return metadata_by_path(store)


def _messages(caplog: pytest.LogCaptureFixture, event: str) -> list[Any]:
    return [r for r in caplog.records if r.msg.startswith(f"{event} ")]


@pytest.mark.medium
class TestBuildIndex:
    @pytest.mark.parametrize("force", [False, True])
    def test_every_build_indexes_every_note_and_saves_the_baseline(
        self, root: Path, tmp_path: Path, force: bool
    ) -> None:
        mgr, fts, _ = make_index_manager(root, tmp_path)
        assert mgr.build_index().documents_indexed == 4
        assert mgr.build_index(force=force).documents_indexed == 4
        assert _paths(fts) == set(NOTES)
        result = mgr.reindex()
        assert (result.added, result.modified, result.deleted) == (0, 0, 0)
        assert result.unchanged == 4

    def test_an_excluded_file_is_neither_indexed_nor_skipped(
        self, root: Path, tmp_path: Path
    ) -> None:
        # The walk does not prune a pattern of this shape, so it yields the files.
        mgr, fts, _ = make_index_manager(root, tmp_path, exclude_patterns=["notes/*"])
        assert mgr.build_index().skipped == 0
        (root / "notes/new.md").write_bytes(SKIPS["encoding_error"])
        result = mgr.reindex()
        assert (result.added, result.skipped) == (0, 0)
        assert mgr.skipped_files() == []
        assert _paths(fts) == {"alpha.md", "beta.md"}

    @pytest.mark.parametrize("kind", ["folder", "dangling link"])
    def test_a_name_that_is_no_file_is_not_a_skip(
        self, root: Path, tmp_path: Path, kind: str
    ) -> None:
        if kind == "folder":
            (root / "odd.md").mkdir()
        else:
            (root / "odd.md").symlink_to(root / "nowhere.md")
        mgr, fts, _ = make_index_manager(root, tmp_path)
        assert mgr.build_index().skipped == 0
        assert mgr.reindex().skipped == 0
        assert _paths(fts) == set(NOTES)


@pytest.mark.medium
class TestReindex:
    def test_each_kind_of_change_reaches_the_index(
        self, root: Path, tmp_path: Path
    ) -> None:
        mgr, fts, _ = make_index_manager(root, tmp_path)
        mgr.build_index()
        (root / "new.md").write_text("# New\n", encoding="utf-8")
        (root / "alpha.md").write_text("# Alpha renamed\n", encoding="utf-8")
        (root / "beta.md").unlink()
        result = mgr.reindex()
        assert (result.added, result.modified, result.deleted) == (1, 1, 1)
        assert result.unchanged == 2
        assert _paths(fts) == {"new.md", "alpha.md", "notes/gamma.md", "notes/delta.md"}
        assert fts.get_note("alpha.md")["title"] == "Alpha renamed"

    def test_a_note_that_fails_to_index_does_not_stop_the_others(
        self,
        root: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        mgr, fts, _ = make_index_manager(root, tmp_path)
        mgr.build_index()
        for name in ("a_first.md", "b_second.md"):
            (root / name).write_text("# New\n", encoding="utf-8")
        real = fts.upsert_note

        def refuse_the_first(note: ParsedNote) -> int:
            if note.path == "a_first.md":
                raise TypeError("cannot be stored")
            return real(note)

        with monkeypatch.context() as patch:
            patch.setattr(fts, "upsert_note", refuse_the_first)
            assert mgr.reindex().added == 1
        assert _paths(fts) == {*NOTES, "b_second.md"}
        (logged,) = _messages(caplog, "reindex_index_failed")
        assert logged.args == ("a_first.md",)
        assert mgr.reindex().added == 1
        assert _paths(fts) == {*NOTES, "a_first.md", "b_second.md"}


@pytest.mark.medium
@pytest.mark.parametrize("scan", SCANS)
class TestEveryScan:
    def test_it_resolves_wikilinks(self, root: Path, tmp_path: Path, scan: str) -> None:
        mgr, fts, _ = make_index_manager(root, tmp_path)
        getattr(mgr, scan)()
        assert [r["source_path"] for r in fts.get_backlinks("notes/gamma.md")] == [
            "beta.md"
        ]

    # The axes interact: a reindex hashes only a skip that brings no hash.
    @pytest.mark.parametrize("category", sorted(SKIPS))
    def test_a_skip_is_recorded_once_with_its_reason(
        self,
        root: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        scan: str,
        category: str,
    ) -> None:
        (root / "bad.md").write_bytes(SKIPS[category])
        mgr, fts, _ = make_index_manager(root, tmp_path, required_frontmatter=["title"])
        assert getattr(mgr, scan)().skipped == 1
        (skip,) = mgr.skipped_files()
        assert (skip.path, skip.category) == ("bad.md", category)
        assert SKIP_DETAILS[category] in skip.detail
        assert fts.get_tombstone("bad.md")["skip_category"] == category

        def reparsed(path: Path, *_args: object, **_kwargs: object) -> None:
            pytest.fail(f"read again: {path}")

        monkeypatch.setattr(index_module, "parse_note_categorized", reparsed)
        assert mgr.reindex().skipped == 1
        assert mgr.skipped_files() == [skip]

    def test_a_repaired_skip_is_indexed_and_forgotten(
        self, root: Path, tmp_path: Path, scan: str
    ) -> None:
        (root / "bad.md").write_bytes(SKIPS["encoding_error"])
        mgr, fts, _ = make_index_manager(root, tmp_path)
        getattr(mgr, scan)()
        (root / "bad.md").write_text("# Repaired\n", encoding="utf-8")
        result = mgr.reindex()
        assert (result.added, result.skipped) == (1, 0)
        assert "bad.md" in _paths(fts)
        assert mgr.skipped_files() == []

    def test_a_failed_read_is_no_skip_and_is_retried(
        self, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scan: str
    ) -> None:
        mgr, fts, _ = make_index_manager(root, tmp_path)
        real = scanner_module.parse_note

        def flaky(path: Path, *args: Any, **kwargs: Any) -> ParsedNote:
            if path.name == "alpha.md":
                raise OSError("transient")
            return real(path, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(scanner_module, "parse_note", flaky)
            getattr(mgr, scan)()
        assert _paths(fts) == set(NOTES) - {"alpha.md"}
        assert mgr.skipped_files() == []
        assert mgr.reindex().added == 1

    def test_a_skip_that_cannot_be_hashed_is_retried(
        self,
        root: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        scan: str,
    ) -> None:
        (root / "bad.md").write_bytes(SKIPS["encoding_error"])
        mgr, _, _ = make_index_manager(root, tmp_path)
        with monkeypatch.context() as patch:
            patch.setattr(
                index_module, "compute_file_hash", MagicMock(side_effect=OSError)
            )
            getattr(mgr, scan)()
        assert mgr.skipped_files() == []
        # A build had already counted the skip, so dropping it is said aloud.
        dropped = _messages(caplog, "skip_hash_dropped")
        assert len(dropped) == (1 if scan == "build_index" else 0)
        assert mgr.reindex().skipped == 1
        assert [s.path for s in mgr.skipped_files()] == ["bad.md"]


UNREAD = "---\ntitle: a: b\n---\nbody\n"
UNREAD_REASON = "line 2: mapping values are not allowed in this context"
REFRESHES: dict[str, Callable[[IndexManager], object]] = {
    "build_index": lambda mgr: mgr.build_index(),
    "reindex": lambda mgr: mgr.reindex(),
    "dirty paths": lambda mgr: mgr.process_dirty_paths({"bad.md"}),
}


@pytest.mark.medium
@pytest.mark.parametrize("refresh", REFRESHES.values(), ids=REFRESHES)
class TestUnreadFrontmatter:
    """#3225: every way into the index treats such a note alike."""

    def test_the_note_is_indexed_as_text_until_its_block_is_repaired(
        self,
        root: Path,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        refresh: Callable[[IndexManager], object],
    ) -> None:
        (root / "bad.md").write_text(UNREAD, encoding="utf-8")
        mgr, fts, _ = make_index_manager(root, tmp_path)
        refresh(mgr)
        row = fts.get_note("bad.md")
        assert row is not None
        assert row["frontmatter_error"] == UNREAD_REASON
        assert mgr.skipped_files() == []
        assert len(_messages(caplog, "note_frontmatter_unread")) == 1

        (root / "bad.md").write_text("---\ntitle: B\n---\nbody\n", encoding="utf-8")
        refresh(mgr)
        row = fts.get_note("bad.md")
        assert row is not None
        assert (row["title"], row["frontmatter_error"]) == ("B", None)

    def test_a_vault_that_requires_fields_leaves_it_out_and_says_why(
        self,
        root: Path,
        tmp_path: Path,
        refresh: Callable[[IndexManager], object],
    ) -> None:
        for path in NOTES:
            (root / path).unlink()
        (root / "bad.md").write_text(UNREAD, encoding="utf-8")
        mgr, fts, _ = make_index_manager(root, tmp_path, required_frontmatter=["title"])
        refresh(mgr)
        assert fts.get_note("bad.md") is None
        (skip,) = mgr.skipped_files()
        assert (skip.path, skip.category) == ("bad.md", "missing_frontmatter")
        assert skip.detail == (
            f"missing: ['title']; frontmatter could not be read: {UNREAD_REASON}"
        )


@pytest.mark.medium
def test_a_reindex_logs_missing_frontmatter_once(
    root: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (root / "bad.md").write_bytes(SKIPS["missing_frontmatter"])
    mgr, _, _ = make_index_manager(root, tmp_path, required_frontmatter=["title"])
    with caplog.at_level(logging.INFO):
        mgr.reindex()
        mgr.reindex()
    assert len(_messages(caplog, "reindex_skip_missing_frontmatter")) == 1


@pytest.mark.medium
class TestReindexWithVectors:
    @pytest.mark.parametrize(
        ("change", "saves"), [("none", 0), ("edited", 1), ("deleted", 1)]
    )
    def test_it_saves_the_open_store_only_after_a_change(
        self,
        root: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        change: str,
        saves: int,
    ) -> None:
        mgr, _, opened = _embedding_manager(root, tmp_path, CountingProvider())
        mgr.build_index()
        mgr.build_embeddings()
        store = opened["vectors"]
        assert store is not None
        checkpoint = MagicMock(wraps=store.checkpoint)
        monkeypatch.setattr(store, "checkpoint", checkpoint)
        if change == "edited":
            (root / "alpha.md").write_text("# Alpha\n\nEdited.\n", encoding="utf-8")
        elif change == "deleted":
            (root / "alpha.md").unlink()
        mgr.reindex()
        assert checkpoint.call_count == saves

    def test_a_deleted_note_leaves_the_open_store(
        self, root: Path, tmp_path: Path
    ) -> None:
        mgr, _, opened = _embedding_manager(root, tmp_path, CountingProvider())
        mgr.build_index()
        mgr.build_embeddings()
        store = opened["vectors"]
        assert store is not None
        assert set(metadata_by_path(store)) == set(NOTES)
        (root / "alpha.md").unlink()
        assert mgr.reindex().deleted == 1
        assert set(metadata_by_path(store)) == set(NOTES) - {"alpha.md"}

    def test_a_note_that_fails_to_embed_is_still_indexed(
        self, root: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        provider = CountingProvider()
        mgr, fts, opened = _embedding_manager(root, tmp_path, provider)
        mgr.build_index()
        mgr.build_embeddings()
        store = opened["vectors"]
        assert store is not None
        before = metadata_by_path(store)
        provider.down = True
        (root / "alpha.md").write_text("# Alpha\n\nEdited.\n", encoding="utf-8")
        assert mgr.reindex().modified == 1
        assert any("Edited." in row["content"] for row in fts.list_chunks())
        assert metadata_by_path(store) == before
        (logged,) = _messages(caplog, "reindex_inline_embed_failed_docs")
        assert logged.args == (1,)

    def test_a_changed_note_is_embedded_in_batches_of_the_configured_size(
        self, root: Path, tmp_path: Path
    ) -> None:
        provider = CountingProvider()
        mgr, _, _ = _embedding_manager(
            root,
            tmp_path,
            provider,
            embedding_batch_size=2,
            chunk_strategy=HeadingChunker(short_doc_lines=0),
        )
        mgr.build_index()
        mgr.build_embeddings()
        provider.requests.clear()
        sections = [f"## S{i}\n\nbody {i}\n" for i in range(5)]
        (root / "alpha.md").write_text("\n".join(sections), encoding="utf-8")
        mgr.reindex()
        assert [len(request) for request in provider.requests] == [2, 2, 1]


@pytest.mark.medium
@pytest.mark.parametrize("scan", SCANS)
def test_a_purge_opens_the_vector_store_only_for_a_stale_note(
    root: Path, tmp_path: Path, scan: str
) -> None:
    provider = CountingProvider()
    mgr, fts, _ = _embedding_manager(root, tmp_path, provider)
    mgr.build_index()
    mgr.build_embeddings()

    excluding: dict[str, Any] = {"fts": fts, "exclude_patterns": ["alpha.md"]}
    purging, _, opened = _embedding_manager(root, tmp_path, provider, **excluding)
    getattr(purging, scan)()
    assert opened["vectors"] is not None
    assert set(_on_disk(tmp_path, provider)) == set(NOTES) - {"alpha.md"}

    clean, _, unopened = _embedding_manager(root, tmp_path, provider, **excluding)
    getattr(clean, scan)()
    assert unopened["vectors"] is None


@pytest.mark.medium
class TestBuildEmbeddings:
    def test_the_builders_input_is_sent_and_the_note_text_stored(
        self, root: Path, tmp_path: Path
    ) -> None:
        for path in NOTES:
            (root / path).unlink()
        (root / "doc.md").write_text(
            "---\ntitle: Doc\nsummary: Crisp.\n---\n# One\n\nfirst\n\n# Two\n\nsecond\n",
            encoding="utf-8",
        )
        provider = CountingProvider()
        mgr, _, opened = _embedding_manager(
            root,
            tmp_path,
            provider,
            fts=FTSIndex(db_path=":memory:", searchable_frontmatter_fields=["summary"]),
            embed_text_builder=EmbedTextBuilder(
                embed_context=True, searchable_fields=("summary",)
            ),
            chunk_strategy=HeadingChunker(short_doc_lines=0),
        )
        mgr.build_index()
        assert mgr.build_embeddings() == 2
        assert [text.split() for text in provider.texts] == [
            ["Doc", "One", "Crisp.", "first"],
            ["Doc", "Two", "second"],
        ]
        store = opened["vectors"]
        assert store is not None
        rows = metadata_by_path(store)["doc.md"]
        assert [row["content"].strip() for row in rows] == ["first", "second"]
        assert rows[0]["preamble"] == "Crisp."
        # The line orders the sections of a note in a result (#469).
        assert [row["start_line"] for row in rows] == [0, 4]

    def test_a_note_without_a_body_is_indexed_but_never_embedded(
        self, root: Path, tmp_path: Path
    ) -> None:
        empty = {"zero.md": "", "matter.md": "---\nkind: x\n---\n", "space.md": " \n\n"}
        for path, text in empty.items():
            (root / path).write_text(text, encoding="utf-8")
        provider = CountingProvider()
        mgr, fts, _ = _embedding_manager(root, tmp_path, provider)
        mgr.build_index()
        assert _paths(fts) == set(NOTES) | set(empty)
        assert mgr.build_embeddings() == 4
        # An endpoint refuses a whole batch for one blank text (#1087).
        assert all(text.strip() for text in provider.texts)
        # Nor may the missing vectors look like a change to every later pass.
        provider.calls = 0
        assert mgr.build_embeddings() == 0
        assert provider.calls == 0

    def test_a_full_build_reads_the_index_not_the_file(
        self, root: Path, tmp_path: Path
    ) -> None:
        provider = CountingProvider()
        mgr, _, _ = _embedding_manager(root, tmp_path, provider)
        mgr.build_index()
        (root / "alpha.md").write_bytes(SKIPS["encoding_error"])
        assert mgr.build_embeddings(force=True) == 4
        assert "alpha.md" in _on_disk(tmp_path, provider)

    def test_a_build_that_embeds_nothing_warns_and_saves_nothing(
        self, root: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        provider = CountingProvider()
        provider.down = True
        mgr, _, _ = _embedding_manager(root, tmp_path, provider)
        mgr.build_index()
        assert mgr.build_embeddings() == 0
        assert len(_messages(caplog, "build_embeddings_all_batches_failed")) == 1
        # The writer's lock file stays; no part of a store does.
        assert [p.name for p in tmp_path.glob("embeddings*")] == ["embeddings.lock"]

    def test_a_failed_batch_of_a_full_build_keeps_the_saved_store(
        self, root: Path, tmp_path: Path
    ) -> None:
        provider = CountingProvider()
        mgr, _, _ = _embedding_manager(root, tmp_path, provider, embedding_batch_size=2)
        mgr.build_index()
        mgr.build_embeddings()
        (root / "alpha.md").write_text("# Alpha\n\nEdited.\n", encoding="utf-8")
        mgr.build_index(force=True)
        before = _on_disk(tmp_path, provider)
        provider.rejects = "Edited."
        with pytest.raises(EmbeddingsNotPublishedError) as kept:
            mgr.build_embeddings(force=True)
        assert kept.value.failed_batches == 1
        assert _on_disk(tmp_path, provider) == before

    def test_a_note_that_fails_to_converge_is_left_out_with_a_warning(
        self, root: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        provider = CountingProvider()
        mgr, _, _ = _embedding_manager(root, tmp_path, provider)
        mgr.build_index()
        mgr.build_embeddings()
        (root / "alpha.md").write_text("# Alpha\n\nEdited.\n", encoding="utf-8")
        mgr.build_index(force=True)
        before = _on_disk(tmp_path, provider)
        provider.rejects = "Edited."
        assert mgr.build_embeddings() == 0
        (logged,) = _messages(caplog, "build_embeddings_converge_failed_chunks")
        assert logged.args == (1,)
        assert _on_disk(tmp_path, provider) == before


@pytest.mark.medium
class TestEmbeddingsStatus:
    def test_without_a_provider_nothing_is_available(
        self, root: Path, tmp_path: Path
    ) -> None:
        status = make_index_manager(root, tmp_path)[0].embeddings_status()
        assert status["available"] is False
        assert (status["provider"], status["path"]) == (None, None)
        assert status["chunk_count"] == 0

    def test_an_unopened_store_is_counted_from_its_files(
        self, root: Path, tmp_path: Path
    ) -> None:
        # A path with an extension names the same files as one without (#836).
        wiring = {"embeddings_path": tmp_path / "embeddings.npy"}
        built, _, _ = make_index_manager(
            root, tmp_path, embedding_provider=CountingProvider(), **wiring
        )
        built.build_index()
        built.build_embeddings()
        mgr, _, opened = make_index_manager(
            root, tmp_path, embedding_provider=CountingProvider(), **wiring
        )
        status = mgr.embeddings_status()
        assert opened["vectors"] is None
        assert status["available"] is True
        assert status["provider"] == "CountingProvider"
        assert status["path"] == str(tmp_path / "embeddings.npy")
        assert status["chunk_count"] == 4


@pytest.mark.medium
class TestDirtyPaths:
    def test_each_path_is_brought_up_to_date(self, root: Path, tmp_path: Path) -> None:
        mgr, fts, _ = make_index_manager(
            root, tmp_path, exclude_patterns=["_conventions.md"]
        )
        mgr.build_index()
        (root / "alpha.md").write_text("# Alpha renamed\n", encoding="utf-8")
        (root / "beta.md").unlink()
        (root / "_conventions.md").write_text("Rules.\n", encoding="utf-8")
        mgr.process_dirty_paths(
            {"alpha.md", "beta.md", "_conventions.md", "never-there.md"}
        )
        assert _paths(fts) == set(NOTES) - {"beta.md"}
        assert fts.get_note("alpha.md")["title"] == "Alpha renamed"

    def test_a_note_that_fails_does_not_hold_up_the_others(
        self, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mgr, fts, _ = make_index_manager(root, tmp_path)
        mgr.build_index()
        _edit_titles(root, "alpha.md", "beta.md", "notes/gamma.md")
        errors = {"alpha.md": OSError("first"), "beta.md": ValueError("second")}
        parse = index_module.parse_note

        def fail(path: Path, *args: Any, **kwargs: Any) -> ParsedNote:
            if path.name in errors:
                raise errors[path.name]
            return parse(path, *args, **kwargs)

        refreshed: list[str] = []
        # A list, so that the notes that fail come before the one that does not.
        paths: Any = ["alpha.md", "beta.md", "notes/gamma.md"]
        with monkeypatch.context() as patch:
            patch.setattr(index_module, "parse_note", fail)
            with pytest.raises(OSError, match="first"):
                mgr.process_dirty_paths(paths, on_refreshed=refreshed.append)
        assert refreshed == ["notes/gamma.md"]
        assert _titles(fts) == {
            "alpha.md": "Alpha",
            "beta.md": "Beta",
            "notes/gamma.md": "New",
            "notes/delta.md": "Delta",
        }
        mgr.process_dirty_paths(set(paths))
        assert _titles(fts) == {
            **dict.fromkeys(paths, "New"),
            "notes/delta.md": "Delta",
        }

    def test_a_note_that_vanishes_while_it_is_read_is_deleted(
        self, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mgr, fts, _ = make_index_manager(root, tmp_path)
        mgr.build_index()
        refreshed: list[str] = []
        monkeypatch.setattr(index_module, "parse_note", _vanish)
        mgr.process_dirty_paths({"alpha.md"}, on_refreshed=refreshed.append)
        assert _paths(fts) == set(NOTES) - {"alpha.md"}
        assert refreshed == ["alpha.md"]

    def test_a_vanished_note_whose_row_stays_is_a_failure(
        self, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mgr, fts, _ = make_index_manager(root, tmp_path)
        mgr.build_index()
        refreshed: list[str] = []
        with monkeypatch.context() as patch:
            patch.setattr(index_module, "parse_note", _vanish)
            patch.setattr(fts, "delete_by_path", MagicMock(side_effect=OSError("row")))
            with pytest.raises(OSError, match="row"):
                mgr.process_dirty_paths({"alpha.md"}, on_refreshed=refreshed.append)
        assert refreshed == []
        mgr.process_dirty_paths({"alpha.md"})
        assert _paths(fts) == set(NOTES) - {"alpha.md"}

    def test_a_failed_link_pass_fails_the_job(
        self, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mgr, fts, _ = make_index_manager(root, tmp_path)
        mgr.build_index()
        links = MagicMock(side_effect=OSError("links"))
        monkeypatch.setattr(fts, "resolve_vault_wikilinks", links)
        refreshed: list[str] = []
        with pytest.raises(OSError, match="links"):
            mgr.process_dirty_paths({"alpha.md"}, on_refreshed=refreshed.append)
        # A note that was refreshed can be embedded, whatever the links do.
        assert refreshed == ["alpha.md"]

    def test_a_failed_link_pass_does_not_hide_an_earlier_error(
        self, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mgr, fts, _ = make_index_manager(root, tmp_path)
        mgr.build_index()
        links = MagicMock(side_effect=OSError("links"))
        monkeypatch.setattr(fts, "resolve_vault_wikilinks", links)
        parse = MagicMock(side_effect=RuntimeError("parse"))
        monkeypatch.setattr(index_module, "parse_note", parse)
        with pytest.raises(RuntimeError, match="parse"):
            mgr.process_dirty_paths({"alpha.md"})
        links.assert_called_once_with()

    def test_a_flush_embeds_the_named_notes_from_the_index(
        self, root: Path, tmp_path: Path
    ) -> None:
        provider = CountingProvider()
        mgr, _, opened = _embedding_manager(root, tmp_path, provider)
        mgr.build_index()
        mgr.flush_dirty_embeddings(set())
        assert opened["vectors"] is None  # nothing to do, so nothing is opened
        (root / "alpha.md").write_text("# Alpha\n\nUnread.\n", encoding="utf-8")
        mgr.flush_dirty_embeddings({"alpha.md"})
        assert provider.texts == ["# Alpha\n\nHello world."]
        assert set(_on_disk(tmp_path, provider)) == {"alpha.md"}


def _edit_every_note(root: Path) -> None:
    for path, text in NOTES.items():
        (root / path).write_text(f"{text}\nEdited.\n", encoding="utf-8")


def _slow_upserts(
    monkeypatch: pytest.MonkeyPatch, fts: FTSIndex, clock: FakeClock, seconds: float
) -> None:
    """Have each note take *seconds* on *clock* to store in *fts*."""
    real = fts.upsert_note

    def slow(note: ParsedNote) -> int:
        clock.advance(seconds)
        return real(note)

    monkeypatch.setattr(fts, "upsert_note", slow)


@pytest.mark.medium
class TestReindexCheckpoints:
    """State saved in the middle of a pass, so an interrupted one resumes (#1535)."""

    def test_an_interrupted_pass_redoes_only_the_rest(
        self, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = FakeClock()
        mgr, fts, _ = make_index_manager(root, tmp_path, clock=clock)
        mgr.build_index()
        _edit_every_note(root)
        real, written = fts.upsert_note, []

        def stop_after_two(note: ParsedNote) -> int:
            if len(written) == 2:
                raise KeyboardInterrupt
            written.append(note.path)
            clock.advance(30.0)
            return real(note)

        with monkeypatch.context() as patch:
            patch.setattr(fts, "upsert_note", stop_after_two)
            with pytest.raises(KeyboardInterrupt):
                mgr.reindex()
        assert mgr.reindex().modified == 2

    def test_a_failed_save_does_not_stop_the_pass(
        self,
        root: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        clock = FakeClock()
        tracker = ChangeTracker(tmp_path / "state.json")
        mgr, fts, _ = make_index_manager(root, tmp_path, tracker=tracker, clock=clock)
        mgr.build_index()
        _edit_every_note(root)
        _slow_upserts(monkeypatch, fts, clock, 30.0)
        monkeypatch.setattr(
            tracker, "checkpoint_state", MagicMock(side_effect=OSError("full"))
        )
        assert mgr.reindex().modified == 4
        assert "reindex_checkpoint_failed" in caplog.text

    def test_the_interval_starts_again_after_each_save(
        self, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Notes two and four each end thirty seconds after the last start."""
        clock = FakeClock()
        tracker = ChangeTracker(tmp_path / "state.json")
        mgr, fts, _ = make_index_manager(root, tmp_path, tracker=tracker, clock=clock)
        mgr.build_index()
        _edit_every_note(root)
        _slow_upserts(monkeypatch, fts, clock, 15.0)
        save = MagicMock(wraps=tracker.checkpoint_state)
        monkeypatch.setattr(tracker, "checkpoint_state", save)
        assert mgr.reindex().modified == 4
        assert save.call_count == 2


PROVENANCE: dict[str, Any] = {
    "embed_model_name": "example-model",
    "max_chunk_chars_override": 900,
    "title_field": "name",
    "embed_text_builder": EmbedTextBuilder(searchable_fields=("summary", "type")),
    "indexed_frontmatter_fields": ["type", "status"],
}


@pytest.mark.medium
@pytest.mark.parametrize(
    ("extensions", "rendered"),
    [(None, ""), ([], "[]"), ([" PNG ", ".PDF", "png"], '["pdf", "png"]')],
    ids=["default", "none", "listed"],
)
def test_a_build_records_the_settings_it_derived_the_rows_from(
    root: Path, tmp_path: Path, extensions: list[str] | None, rendered: str
) -> None:
    mgr, fts, _store = make_index_manager(
        root, tmp_path, attachment_extensions=extensions, **PROVENANCE
    )
    assert mgr.chunking_meta == ChunkingMeta(
        model="example-model",
        max_chunk_chars_override=900,
        title_field="name",
        searchable_fields="summary,type",
        indexed_frontmatter_fields="type,status",
        attachment_extensions=rendered,
        semantics_version=INDEX_SEMANTICS_VERSION,
    )
    mgr.build_index()
    assert fts.get_chunking_meta() == mgr.chunking_meta


def _closed(*no_access: str) -> list[str]:
    """The patterns the vault adds for what it does not serve."""
    return [ClosedPattern(p) for p in closed_patterns(no_access or None)]


@pytest.mark.medium  # looks up where the folder really lies
@pytest.mark.parametrize(
    ("patterns", "folder", "left_out"),
    [
        pytest.param(None, "notes", False, id="nothing-excluded"),
        pytest.param(["go/**"], "go", True, id="excluded-as-a-whole"),
        pytest.param(["go/**"], "/go/src/", True, id="below-an-excluded-one"),
        pytest.param(["go/**"], "google", False, id="a-longer-name"),
        pytest.param(["go/**"], "", False, id="the-root"),
        pytest.param(["go/*.md"], "go", False, id="only-some-files"),
        # `**/x/**` needs a folder above x, so a top-level x is indexed.
        pytest.param(["**/node_modules/**"], "node_modules", False, id="top-level"),
        pytest.param(["**/node_modules/**"], "a/node_modules", True, id="any-depth"),
        pytest.param(_closed(), ".claude", True, id="a-dot-folder"),
        pytest.param(_closed("Private/**"), ".claude", False, id="an-open-one"),
        pytest.param(_closed("Private/**"), "PRIVATE", True, id="in-any-case"),
        pytest.param(_closed("Private/**"), ".GIT", True, id="always-git"),
    ],
)
def test_a_folder_is_left_out_as_a_whole(
    tmp_path: Path, patterns: list[str] | None, folder: str, left_out: bool
) -> None:
    mgr, fts, _ = make_index_manager(tmp_path, tmp_path, exclude_patterns=patterns)
    assert mgr.leaves_out_folder(folder) is left_out
    fts.close()


@pytest.mark.medium
def test_a_linked_folder_is_left_out_by_where_it_leads(tmp_path: Path) -> None:
    """A link into a closed folder is; one into an excluded folder is not."""
    vault = tmp_path / "vault"
    for name in (".claude", "go"):
        (vault / name).mkdir(parents=True)
    (tmp_path / ".outside").mkdir()
    (vault / "closed").symlink_to(vault / ".claude", target_is_directory=True)
    (vault / "excluded").symlink_to(vault / "go", target_is_directory=True)
    (vault / "outside").symlink_to(tmp_path / ".outside", target_is_directory=True)
    (vault / "loop").symlink_to(vault / "loop")
    mgr, fts, _ = make_index_manager(
        vault, tmp_path, exclude_patterns=["go/**", *_closed()]
    )
    links = ("closed", "excluded", "outside", "loop")
    assert [name for name in links if mgr.leaves_out_folder(name)] == ["closed"]
    fts.close()


@pytest.mark.medium
def test_a_folder_outside_the_vault_is_refused(tmp_path: Path) -> None:
    mgr, fts, _ = make_index_manager(tmp_path, tmp_path)
    with pytest.raises(InvalidRequestError, match=r"'\.\.' segment"):
        mgr.leaves_out_folder("../notes")
    fts.close()
