"""Embedding convergence at boot (#665, Problem 4).

``build_embeddings(force=False)`` over a non-empty vector index converges
it to the FTS chunk set instead of skipping all work: documents missing
from the vector index are embedded, documents whose indexed content
changed are re-embedded, and vectors for deleted documents are dropped.

This closes the gap that the boot reconciliation reindex (#665 PR2)
exposes: the boot ``ReindexAll`` job runs before the vector index is
loaded, so files changed while no server ran reach the FTS index but not
the vectors — the ``BuildEmbeddings`` job queued behind it (writer FIFO
order) now reconciles the difference rather than skipping because the
vector index is non-empty.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import Client

from markdown_vault_core.types import ANY_TOKEN
from markdown_vault_core.vault import Vault, VaultSettings
from tests.conftest import _parse_tool_data, wait_for_mcp_writer_drain
from tests.fixtures.embedding_provider import CountingProvider, MockEmbeddingProvider
from tests.fixtures.vectors import metadata_by_path

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_vault_core.interfaces import EmbeddingStore


def _make_vault_dir(tmp_path: Path, n_docs: int = 3) -> Path:
    """Create a vault directory with *n_docs* single-chunk notes."""
    vault = tmp_path / "vault"
    vault.mkdir(exist_ok=True)
    for i in range(n_docs):
        (vault / f"note_{i}.md").write_text(
            f"# Note {i}\n\nOriginal body {i}.\n", encoding="utf-8"
        )
    return vault


STORES = ["numpy", "sqlite"]


def _boot(
    vault_dir: Path,
    tmp_path: Path,
    provider: MockEmbeddingProvider,
    store: str = "numpy",
) -> Vault:
    """Replicate the server lifespan boot sequence at the Vault level.

    The lifespan submits BuildIndex, ReindexAll (#665 PR2), and
    BuildEmbeddings to the writer in FIFO order; the synchronous facet
    calls below run the same jobs on the same writer thread in the same
    order, with the same warm-restart short-circuits.
    """
    vault = Vault(
        source_dir=vault_dir,
        settings=VaultSettings(
            index_path=tmp_path / "fts.db",
            state_path=tmp_path / "s.json",
            embeddings_path=tmp_path / "vectors",
            embedding_store=store,
        ),
        embedding_provider=provider,
    )
    vault.index.build_index()
    vault.index.reindex()
    vault.index.build_embeddings()
    return vault


def _stored(
    tmp_path: Path,
    provider: MockEmbeddingProvider,
    *,
    store: str = "numpy",
) -> EmbeddingStore:
    """The *store* a booted vault wrote at ``tmp_path / "vectors"``.

    Opened with the default text format, which is what ``_boot``'s vault uses.
    """
    from markdown_vault_core.embed_text import EmbedTextBuilder
    from markdown_vault_core.stores.registry import get_backend
    from markdown_vault_core.types import EmbeddingIdentity

    identity = EmbeddingIdentity.of(provider, EmbedTextBuilder().format_token())
    opened: EmbeddingStore = get_backend("vector", store)().open(
        tmp_path / "vectors", identity
    )
    return opened


@pytest.mark.medium
@pytest.mark.parametrize("store", STORES)
class TestBootEmbeddingConvergence:
    """Boots must leave the vector index identical to the FTS chunk set."""

    def test_boot_with_no_drift_does_no_embedding_work(
        self, tmp_path: Path, store: str
    ) -> None:
        """vectors ≡ FTS → second boot embeds nothing and saves nothing."""
        provider = CountingProvider()
        vault_dir = _make_vault_dir(tmp_path)
        v1 = _boot(vault_dir, tmp_path, provider, store)
        status1 = v1.index.embeddings_status()
        count1 = status1["chunk_count"]
        assert count1 > 0
        v1.close()

        # Every numpy save rewrites the commit file, so its mtime shows a save.
        commit = tmp_path / "vectors.v2.json"
        mtime_before = commit.stat().st_mtime_ns if store == "numpy" else None
        provider.texts.clear()
        v2 = _boot(vault_dir, tmp_path, provider, store)

        assert provider.texts == []
        status2 = v2.index.embeddings_status()
        assert status2["chunk_count"] == count1
        assert count1 == v2._fts.count_chunks()
        # A converged index must not be re-saved.
        assert status2["generation"] == status1["generation"]
        if mtime_before is not None:
            assert commit.stat().st_mtime_ns == mtime_before
        v2.close()

    def test_boot_embeds_documents_added_while_down(
        self, tmp_path: Path, store: str
    ) -> None:
        """Files written externally while no server runs are embedded at boot."""
        provider = CountingProvider()
        vault_dir = _make_vault_dir(tmp_path)
        v1 = _boot(vault_dir, tmp_path, provider, store)
        count1 = v1.index.embeddings_status()["chunk_count"]
        v1.close()

        # External process (e.g. a session hook) writes notes while "down".
        (vault_dir / "hook_summary.md").write_text(
            "# Hook Summary\n\nSession summary written by a hook.\n",
            encoding="utf-8",
        )
        (vault_dir / "hook_followup.md").write_text(
            "# Hook Followup\n\nFollow-up note written by a hook.\n",
            encoding="utf-8",
        )

        provider.texts.clear()
        v2 = _boot(vault_dir, tmp_path, provider, store)

        # Exactly the new chunks were embedded — nothing re-embedded.
        embedded_texts = list(provider.texts)
        assert len(embedded_texts) == 2
        assert any("Session summary" in t for t in embedded_texts)
        assert any("Follow-up note" in t for t in embedded_texts)

        assert v2.index.embeddings_status()["chunk_count"] == count1 + 2
        assert count1 + 2 == v2._fts.count_chunks()

        # The new document is reachable via semantic search.  The mock
        # provider's vectors are hash-based (no real semantics), so use a
        # limit that returns every chunk and assert reachability only.
        results = v2.reader.search(
            "Session summary written by a hook", mode="semantic", limit=50
        )
        assert any(r.path == "hook_summary.md" for r in results)
        v2.close()

    def test_boot_removes_vectors_for_documents_deleted_while_down(
        self, tmp_path: Path, store: str
    ) -> None:
        """Vectors for files deleted externally are dropped at boot."""
        provider = CountingProvider()
        vault_dir = _make_vault_dir(tmp_path)
        v1 = _boot(vault_dir, tmp_path, provider, store)
        count1 = v1.index.embeddings_status()["chunk_count"]
        v1.close()

        doomed = _stored(tmp_path, provider, store=store)
        doomed_chunks = len(metadata_by_path(doomed)["note_2.md"])
        assert doomed_chunks > 0

        (vault_dir / "note_2.md").unlink()

        provider.texts.clear()
        v2 = _boot(vault_dir, tmp_path, provider, store)

        assert provider.texts == []
        assert (
            v2.index.embeddings_status()["chunk_count"]
            == count1 - doomed_chunks
            == v2._fts.count_chunks()
        )
        v2.close()

        persisted = _stored(tmp_path, provider, store=store)
        assert "note_2.md" not in metadata_by_path(persisted)

    def test_boot_refreshes_vectors_for_documents_modified_while_down(
        self, tmp_path: Path, store: str
    ) -> None:
        """Modified documents get fresh vectors; stale chunk content is gone."""
        provider = CountingProvider()
        vault_dir = _make_vault_dir(tmp_path)
        v1 = _boot(vault_dir, tmp_path, provider, store)
        v1.close()

        (vault_dir / "note_1.md").write_text(
            "# Note 1\n\nCompletely rewritten body about gardening.\n",
            encoding="utf-8",
        )

        provider.texts.clear()
        v2 = _boot(vault_dir, tmp_path, provider, store)

        # Only the modified document's chunks were embedded.
        embedded_texts = list(provider.texts)
        assert len(embedded_texts) > 0
        assert all("gardening" in t for t in embedded_texts)

        assert v2.index.embeddings_status()["chunk_count"] == v2._fts.count_chunks()
        v2.close()

        persisted = _stored(tmp_path, provider, store=store)
        by_path = metadata_by_path(persisted)
        assert all("gardening" in r["content"] for r in by_path["note_1.md"])
        # No stale vector metadata for the old content remains anywhere.
        all_rows = [r for rows in by_path.values() for r in rows]
        assert not any("Original body 1" in r["content"] for r in all_rows)

    def test_boot_persists_reused_vectors_for_moved_sections(
        self, tmp_path: Path, store: str
    ) -> None:
        """Swapping two sections of a long note embeds nothing, and the
        convergence checkpoints the moved rows before the vault closes."""

        def section(name: str) -> str:
            body = "\n".join(f"{name} line {i}." for i in range(20))
            return f"## {name}\n\n{body}\n\n"

        provider = CountingProvider()
        vault_dir = _make_vault_dir(tmp_path)
        note = vault_dir / "long.md"
        note.write_text(
            "# Long\n\n" + section("One") + section("Two") + section("End"),
            encoding="utf-8",
        )
        v1 = _boot(vault_dir, tmp_path, provider, store)
        v1.close()

        note.write_text(
            "# Long\n\n" + section("Two") + section("One") + section("End"),
            encoding="utf-8",
        )
        provider.texts.clear()
        v2 = _boot(vault_dir, tmp_path, provider, store)
        assert provider.texts == []
        fts_lines = {
            (r["content"], r["start_line"])
            for r in v2._fts.list_chunks()
            if r["path"] == "long.md"
        }

        # Read back from disk while v2 is open: close() would persist anyway.
        persisted = _stored(tmp_path, provider, store=store)
        vec_lines = {
            (r["content"], r["start_line"])
            for r in metadata_by_path(persisted)["long.md"]
        }
        v2.close()
        assert len(fts_lines) > 1
        assert vec_lines == fts_lines

    def test_failed_boot_embeddings_job_self_heals_on_next_boot(
        self, tmp_path: Path, store: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Provider outage during one boot's convergence heals on the next.

        A failed boot BuildEmbeddings job used to leave permanent drift:
        the no-op guard advanced past it forever.  Now the failure is just
        a larger diff for the next successful convergence.
        """
        import logging

        provider = CountingProvider()
        vault_dir = _make_vault_dir(tmp_path)
        v1 = _boot(vault_dir, tmp_path, provider, store)
        count1 = v1.index.embeddings_status()["chunk_count"]
        v1.close()

        (vault_dir / "offline_added.md").write_text(
            "# Offline\n\nWritten while the server was down.\n", encoding="utf-8"
        )

        # Boot 2: provider down for the whole convergence.  The job must
        # not raise; existing vectors stay intact.
        provider.down = True
        with caplog.at_level(
            logging.WARNING, logger="markdown_vault_core.managers.index"
        ):
            v2 = _boot(vault_dir, tmp_path, provider, store)
        assert v2.index.embeddings_status()["chunk_count"] == count1
        assert any(
            "embedding_reconcile_skip_doc" in r.getMessage() for r in caplog.records
        )
        v2.close()

        provider.down = False
        # Boot 3: provider back — exactly the missing chunks are embedded.
        provider.texts.clear()
        v3 = _boot(vault_dir, tmp_path, provider, store)
        embedded_texts = list(provider.texts)
        assert len(embedded_texts) == 1
        assert "Written while the server was down" in embedded_texts[0]
        assert (
            v3.index.embeddings_status()["chunk_count"]
            == count1 + 1
            == v3._fts.count_chunks()
        )
        v3.close()

    def test_force_rebuild_unchanged_by_convergence(
        self, tmp_path: Path, store: str
    ) -> None:
        """force=True still discards and re-embeds the entire corpus."""
        provider = CountingProvider()
        vault_dir = _make_vault_dir(tmp_path)
        v1 = _boot(vault_dir, tmp_path, provider, store)
        fts_chunks = v1._fts.count_chunks()
        v1.close()

        provider.texts.clear()
        v2 = Vault(
            source_dir=vault_dir,
            settings=VaultSettings(
                index_path=tmp_path / "fts.db",
                state_path=tmp_path / "s.json",
                embeddings_path=tmp_path / "vectors",
                embedding_store=store,
            ),
            embedding_provider=provider,
        )
        v2.index.build_index()
        embedded = v2.index.build_embeddings(force=True)

        assert embedded == fts_chunks
        assert len(provider.texts) == fts_chunks
        v2.close()


@pytest.mark.medium
class TestLifespanEmbeddingConvergence:
    """Full MCP lifespan: build + boot reindex + embeddings job converge."""

    @pytest.mark.parametrize("store", STORES)
    def test_warm_boot_lifespan_converges_offline_add(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: str
    ) -> None:
        from markdown_vault_mcp import domain as deps_mod
        from markdown_vault_mcp.server import make_server

        provider = CountingProvider()
        vault_dir = _make_vault_dir(tmp_path)
        pre = _boot(vault_dir, tmp_path, provider, store)
        count_before = pre.index.embeddings_status()["chunk_count"]
        pre.close()

        # Offline change while no server runs.
        (vault_dir / "offline_added.md").write_text(
            "# Offline\n\nWritten while the server was down.\n", encoding="utf-8"
        )

        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(vault_dir))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(tmp_path / "fts.db"))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_STATE_PATH", str(tmp_path / "s.json"))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_STORE", store)

        # Inject the mock provider into the resolved instances so the
        # lifespan submits the boot BuildEmbeddings job without a real
        # provider (domain.Service.start resolves via to_vault_instances /
        # to_vault_settings since #1158).
        import dataclasses

        original_to_instances = deps_mod.to_vault_instances
        original_to_settings = deps_mod.to_vault_settings

        served = CountingProvider()

        def patched_to_instances(config: Any) -> Any:
            return dataclasses.replace(
                original_to_instances(config),
                embedding_provider=served,
            )

        def patched_to_settings(config: Any, *, instances: Any = None) -> Any:
            settings = original_to_settings(config, instances=instances)
            return dataclasses.replace(settings, embeddings_path=tmp_path / "vectors")

        monkeypatch.setattr(deps_mod, "to_vault_instances", patched_to_instances)
        monkeypatch.setattr(deps_mod, "to_vault_settings", patched_to_settings)
        server = make_server()

        embedded_at_boot: list[int] = []

        async def _run() -> tuple[dict[str, Any], dict[str, Any], list[str]]:
            async with Client(server) as client:
                await wait_for_mcp_writer_drain(client)
                # Counted before the search below embeds its query.
                embedded_at_boot.append(len(served.texts))
                emb_res = await client.call_tool("embeddings_status", {})
                stats_res = await client.call_tool("stats", {})
                search_res = await client.call_tool(
                    "search",
                    {"query": "Offline", "mode": "semantic", "limit": 50},
                )
                return (
                    emb_res.structured_content or {},
                    stats_res.structured_content or {},
                    [r["path"] for r in _parse_tool_data(search_res)],
                )

        emb, stats, semantic_paths = asyncio.run(_run())
        # The boot reindex put the new doc into FTS; the embeddings job
        # behind it converged the vector index to the same chunk set.
        assert emb["chunk_count"] == stats["chunk_count"] == count_before + 1
        assert "offline_added.md" in semantic_paths
        # Only the offline note was embedded; the rest came from the store.
        assert embedded_at_boot == [1]


@pytest.mark.small
class TestAccessors:
    """Unit coverage for the two convergence accessors."""

    def test_vector_chunks_by_path_groups_copies(self) -> None:
        from markdown_vault_core.stores.numpy_sidecar import NumpySidecarBackend
        from markdown_vault_core.types import DocumentRows, EmbeddingIdentity, VectorRow

        provider = CountingProvider()
        index = NumpySidecarBackend().open(None, EmbeddingIdentity.of(provider, "v1"))
        meta = [
            {"path": "a.md", "title": "A", "content": "one"},
            {"path": "b.md", "title": "B", "content": "two"},
            {"path": "a.md", "title": "A", "content": "three"},
        ]
        vectors = provider.embed(["one", "two", "three"])
        for path in ("a.md", "b.md"):
            rows = [
                VectorRow(v, m)
                for v, m in zip(vectors, meta, strict=True)
                if m["path"] == path
            ]
            index.replace_document(
                DocumentRows(path, None, rows), expected_token=ANY_TOKEN
            )

        grouped = metadata_by_path(index)
        assert sorted(grouped) == ["a.md", "b.md"]
        assert [r["content"] for r in grouped["a.md"]] == ["one", "three"]
        # Returned rows are copies — mutating them must not corrupt the index.
        grouped["a.md"][0]["content"] = "mutated"
        assert metadata_by_path(index)["a.md"][0]["content"] == "one"


# ---------------------------------------------------------------------------
# Curated ranking: preamble-aware convergence
# ---------------------------------------------------------------------------


def _boot_enriched(
    vault_dir: Path, tmp_path: Path, provider: MockEmbeddingProvider
) -> Vault:
    """Boot like :func:`_boot` with searchable frontmatter enrichment on."""
    vault = Vault(
        source_dir=vault_dir,
        settings=VaultSettings(
            index_path=tmp_path / "fts.db",
            state_path=tmp_path / "s.json",
            embeddings_path=tmp_path / "vectors",
            embedding_store="numpy",
            searchable_frontmatter_fields=["summary"],
        ),
        embedding_provider=provider,
    )
    vault.index.build_index()
    vault.index.reindex()
    vault.index.build_embeddings()
    return vault


@pytest.mark.medium
class TestPreambleConvergence:
    def test_offline_summary_only_edit_re_embeds(self, tmp_path: Path) -> None:
        """Body unchanged, frontmatter summary changed while down → re-embed.

        The chunk (title, heading, content, start_line) signature is
        untouched by a frontmatter-only edit; only the 5th preamble term
        catches it.
        """
        provider = CountingProvider()
        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        note = vault_dir / "doc.md"
        note.write_text(
            "---\nsummary: old summary\n---\n# Doc\n\nstable body\n",
            encoding="utf-8",
        )
        v1 = _boot_enriched(vault_dir, tmp_path, provider)
        v1.close()

        note.write_text(
            "---\nsummary: new summary\n---\n# Doc\n\nstable body\n",
            encoding="utf-8",
        )
        provider.texts.clear()
        v2 = _boot_enriched(vault_dir, tmp_path, provider)
        try:
            embedded = list(provider.texts)
            assert any("new summary" in t for t in embedded)
            rows = metadata_by_path(v2._vectors)["doc.md"]
            assert rows[0]["preamble"] == "new summary"
        finally:
            v2.close()

    def test_enriched_boot_converges_to_no_op(self, tmp_path: Path) -> None:
        """No edits between enriched boots → second boot embeds nothing."""
        provider = CountingProvider()
        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        (vault_dir / "doc.md").write_text(
            "---\nsummary: a summary\n---\n# Doc\n\nstable body\n",
            encoding="utf-8",
        )
        v1 = _boot_enriched(vault_dir, tmp_path, provider)
        v1.close()

        provider.texts.clear()
        v2 = _boot_enriched(vault_dir, tmp_path, provider)
        try:
            assert provider.texts == []
        finally:
            v2.close()

    def test_v2_sidecar_search_path_loads_clean_without_rebuild(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A semantic search opens a v2 store with the v2 format token.

        ``IndexManager`` and ``SearchManager`` share the vault's slot, which
        carries ``embed_text_format``; a semantic search is the sole trigger
        for the slot's lazy read when no build ran. If the read used the
        default ``"v1"``, it would see the ``"v2;fields=summary"`` store as
        incompatible and rebuild it on every boot. The slot logs
        ``vector_store_rebuild_started`` synchronously before running the
        rebuild, so its absence proves the token matched; the doc is also
        returned.
        """
        import logging

        provider = CountingProvider()
        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        (vault_dir / "doc.md").write_text(
            "---\nsummary: a crisp summary\n---\n# Doc\n\nstable body\n",
            encoding="utf-8",
        )
        v1 = _boot_enriched(vault_dir, tmp_path, provider)
        v1.close()

        # Construct an enriched Vault and build ONLY the FTS index, leaving
        # SearchManager's vector slot cold: build_embeddings would pre-populate
        # it and bypass the on-disk load entirely, so a semantic query is the
        # sole trigger for SearchManager's independent, lazy sidecar load.
        v2 = Vault(
            source_dir=vault_dir,
            settings=VaultSettings(
                index_path=tmp_path / "fts.db",
                state_path=tmp_path / "s.json",
                embeddings_path=tmp_path / "vectors",
                embedding_store="numpy",
                searchable_frontmatter_fields=["summary"],
            ),
            embedding_provider=provider,
        )
        v2.index.build_index()
        try:
            with caplog.at_level(
                logging.WARNING, logger="markdown_vault_core.managers._vector_slot"
            ):
                results = v2.reader.search("crisp summary", mode="semantic", limit=50)
            assert any(r.path == "doc.md" for r in results)
            # A mis-wired token would open as incompatible and log this before
            # rebuilding; a matching token loads clean.
            assert not any(
                "vector_store_rebuild_started" in r.getMessage() for r in caplog.records
            )
        finally:
            v2.close()

    def test_legacy_rows_without_preamble_do_not_re_embed_under_defaults(
        self, tmp_path: Path
    ) -> None:
        """A pre-upgrade sidecar (no preamble keys, no format token) loads
        clean under the default config and converges with zero work."""
        import json as _json

        provider = CountingProvider()
        vault_dir = _make_vault_dir(tmp_path)
        v1 = _boot(vault_dir, tmp_path, provider)
        v1.close()

        # Rewrite the sidecar to the pre-upgrade shape: strip the per-row
        # preamble keys and the index-level embed_text_format token.
        json_path = tmp_path / "vectors.v2.json"
        payload = _json.loads(json_path.read_text(encoding="utf-8"))
        for row in payload["rows"]:
            row.pop("preamble", None)
        payload["index_metadata"].pop("embed_text_format", None)
        json_path.write_text(_json.dumps(payload), encoding="utf-8")

        provider.texts.clear()
        v2 = _boot(vault_dir, tmp_path, provider)
        try:
            assert provider.texts == []
        finally:
            v2.close()
