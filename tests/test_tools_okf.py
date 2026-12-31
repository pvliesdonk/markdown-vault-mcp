"""End-to-end tests for OKF read semantics via the MCP server.

Covers the ``okf`` annotation on ``search`` / ``read`` / ``get_context``
results and the app-only ``vault_read`` / ``vault_context`` routes, the
``okf`` section of ``stats``, the effective indexed-field extension, the
filters, the ``config://vault`` fields, the server-instructions sentence, the
audit and migration tools, and that a non-OKF vault's note payloads carry no
OKF keys, while ``stats`` carries only the capability report (#1432).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from pathlib import Path
from fastmcp import Client
from fastmcp.exceptions import ToolError

from markdown_vault_mcp._server_apps import _hashed
from tests.fixtures.okf import malformed_okf_note as malformed_okf_note
from tests.server_factory import make_server

from .conftest import _parse_tool_data, wait_for_mcp_writer_drain

ROOT_INDEX = """---
okf_version: "0.2"
title: Bundle index
---
# Bundle

- [Playbook](/guides/playbook.md)
"""

PLAYBOOK = """---
type: Playbook
status: deprecated
stale_after: 2020-01-01
verified:
  - by: human:peter
    at: "2026-01-01T00:00:00Z"
sources:
  - resource: https://example.com/a
    id: a
  - resource: https://example.com/b
generated:
  by: process:enrich
  at: "2026-01-01T00:00:00Z"
---
# Playbook

Zebra migration steps.

## Steps

Zebra checklist body.
"""

PLAIN_NOTE = """# Plain

Zebra background notes.
"""

FOLDER_INDEX = """---
title: Guides
---
# Guides
"""

RESERVED_LOG = """---
title: Change history
---
# Log

## 2026-01-01

- Seeded the bundle.
"""


def _write_notes(vault: Path, *, declared: bool) -> None:
    (vault / "guides").mkdir(parents=True)
    if declared:
        (vault / "index.md").write_text(ROOT_INDEX, encoding="utf-8")
    (vault / "guides" / "playbook.md").write_text(PLAYBOOK, encoding="utf-8")
    (vault / "guides" / "plain.md").write_text(PLAIN_NOTE, encoding="utf-8")


@pytest.fixture
def okf_vault(tmp_path: Path) -> Path:
    """A vault declaring itself an OKF bundle in the root ``index.md``."""
    vault = tmp_path / "vault"
    _write_notes(vault, declared=True)
    return vault


@pytest.fixture
def plain_vault(tmp_path: Path) -> Path:
    """The same notes without any OKF declaration."""
    vault = tmp_path / "vault"
    _write_notes(vault, declared=False)
    return vault


@pytest.fixture
def scaffold_vault(tmp_path: Path) -> Path:
    """A declared bundle holding nothing but reserved files."""
    vault = tmp_path / "vault"
    (vault / "guides").mkdir(parents=True)
    (vault / "index.md").write_text(ROOT_INDEX, encoding="utf-8")
    (vault / "log.md").write_text(RESERVED_LOG, encoding="utf-8")
    (vault / "guides" / "index.md").write_text(FOLDER_INDEX, encoding="utf-8")
    return vault


@pytest.fixture
def _scaffold_env(
    _clear_env: None, scaffold_vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(scaffold_vault))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")


@pytest.fixture
def _okf_env(
    _clear_env: None, okf_vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(okf_vault))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")


@pytest.fixture
def _plain_env(
    _clear_env: None, plain_vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(plain_vault))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")


def _structured(result: Any) -> dict[str, Any]:
    data = result.structured_content
    assert isinstance(data, dict)
    return data


_MIGRATION_TOOLS = {"okf_convert_links", "okf_generate_index", "okf_seed_log"}
_APP_READ_KEYS = {"path", "title", "frontmatter", "content", "body", "modified_at"}
_APP_CONTEXT_KEYS = {
    "path",
    "title",
    "folder",
    "frontmatter",
    "frontmatter_error",
    "modified_at",
    "backlinks",
    "outlinks",
    "similar",
    "folder_notes",
    "tags",
}


async def _app_payloads(
    client: Client[Any], path: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the SPA's ``vault_read`` and ``vault_context`` payloads for *path*."""
    await wait_for_mcp_writer_drain(client)
    read = _parse_tool_data(
        await client.call_tool(_hashed("vault_read"), {"path": path})
    )
    context = _parse_tool_data(
        await client.call_tool(_hashed("vault_context"), {"path": path})
    )
    assert isinstance(read, dict)
    assert isinstance(context, dict)
    return read, context


async def _config(client: Client[Any]) -> dict[str, Any]:
    resource = await client.read_resource("config://vault")
    payload = json.loads(resource[0].text)  # type: ignore[union-attr]
    assert isinstance(payload, dict)
    return payload


async def _search(client: Client[Any], **kwargs: Any) -> list[dict[str, Any]]:
    await wait_for_mcp_writer_drain(client)
    result = await client.call_tool("search", {"query": "zebra", **kwargs})
    hits = _parse_tool_data(result)
    assert isinstance(hits, list)
    return hits


@pytest.mark.medium
@pytest.mark.usefixtures("_plain_env")
class TestNonOkfBaseline:
    """A vault without a declaration gets no OKF note annotations."""

    async def test_notes_carry_no_okf_key(self) -> None:
        async with Client(make_server()) as client:
            hits = await _search(client)
            assert hits and all("okf" not in hit for hit in hits)
            read = _structured(
                await client.call_tool("read", {"path": "guides/playbook.md"})
            )
            assert "okf" not in read
            context = _structured(
                await client.call_tool(
                    "get_context",
                    {"path": "guides/playbook.md", "similar_limit": 0},
                )
            )
            assert "okf" not in context
            app_read, app_context = await _app_payloads(client, "guides/playbook.md")
        assert set(app_read) == _APP_READ_KEYS
        assert set(app_context) == _APP_CONTEXT_KEYS

    async def test_reports_say_okf_is_not_declared(self) -> None:
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            stats = _structured(await client.call_tool("stats", {}))
            config = await _config(client)
            # The audit is the "should I declare?" tool: usable before declaring.
            report = _structured(await client.call_tool("okf_validate", {}))
        # The capability report is always present (#1432); the OKF counts
        # are not, since read semantics are off.
        assert set(stats["okf"]) == {"capabilities"}
        assert stats["okf"]["capabilities"]["read_semantics"] == {
            "active": False,
            "reason": "not_declared",
        }
        # Stored under auto whether or not the vault declares OKF, so a
        # mid-run declaration needs no rebuild (#2487); they carry no OKF
        # semantics until then.
        assert "type" in stats["indexed_frontmatter_fields"]
        assert config["okf_mode"] == "auto"
        assert config["okf_active"] is False
        assert config["okf_declared_version"] is None
        assert report["active"] is False
        assert report["declared_version"] is None
        assert report["root_index_missing"] is True
        assert report["total_notes"] == 1
        assert report["missing_type"]["examples"] == ["guides/plain.md"]


@pytest.mark.medium
@pytest.mark.usefixtures("_okf_env")
class TestDeclaredBundle:
    """A declared vault gains annotations on every read surface."""

    async def test_malformed_provenance_survives_public_reads(
        self, malformed_okf_note: tuple[str, Path, bytes]
    ) -> None:
        path, note, before = malformed_okf_note
        async with Client(make_server()) as client:
            hits = await _search(client, mode="keyword")
            hit = next(hit for hit in hits if hit["path"] == path)
            read = _structured(await client.call_tool("read", {"path": path}))
            context = _structured(
                await client.call_tool(
                    "get_context", {"path": path, "similar_limit": 0}
                )
            )
            assert read["frontmatter"]["sources"] == "https://example.com"
            assert read["frontmatter"]["generated"] == "codex at a date"
            assert "Zebra malformed provenance." in read["content"]
            for payload in (hit, read, context):
                assert payload["okf"]["attribution"] == {
                    "state": "malformed",
                    "recorded_entries": 0,
                    "malformed_entries": 1,
                    "basis": "supplied_metadata_only",
                }
                assert payload["okf"]["generation"] == {
                    "state": "malformed",
                    "basis": "supplied_metadata_only",
                }
                assert "malformed_sources" not in payload["okf"]
                assert "malformed_generated" not in payload["okf"]
            report = _structured(await client.call_tool("okf_validate", {}))
            for field in ("malformed_sources", "malformed_generated"):
                assert report[field] == {"count": 1, "examples": [path]}
        assert note.read_bytes() == before

    async def test_search_hits_carry_annotations(self) -> None:
        async with Client(make_server()) as client:
            hits = await _search(client)
        by_path = {hit["path"]: hit for hit in hits}
        playbook = by_path["guides/playbook.md"]["okf"]
        assert playbook["type"] == "Playbook"
        assert playbook["status"] == "deprecated"
        assert playbook["stale"] is True
        assert playbook["trust_tier"] == "human-reviewed"
        assert playbook["review_applicability"] == {
            "state": "unknown",
            "basis": "no_snapshot_binding",
        }
        assert playbook["sources_count"] == 2
        assert "sources" not in playbook
        assert playbook["attribution"]["state"] == "recorded"
        assert playbook["generation"]["state"] == "recorded"
        plain = by_path["guides/plain.md"]["okf"]
        assert plain == {
            "status": "stable",
            "stale": False,
            "trust_tier": "unverified",
            "freshness": {"state": "missing", "basis": "no_expiry_supplied"},
            "review": {
                "state": "missing",
                "recorded_entries": 0,
                "malformed_entries": 0,
                "basis": "supplied_metadata_only",
                "current_entries": 0,
                "earlier_entries": 0,
                "currency": "no_generation",
            },
            "review_applicability": {"state": "none", "basis": "no_review_supplied"},
            "attribution": {
                "state": "missing",
                "recorded_entries": 0,
                "malformed_entries": 0,
                "basis": "supplied_metadata_only",
            },
            "generation": {"state": "missing", "basis": "supplied_metadata_only"},
        }

    async def test_reading_one_note_carries_its_annotation(self) -> None:
        path = "guides/playbook.md"
        async with Client(make_server()) as client:
            # Section resolution consults the index, so wait for the build.
            await wait_for_mcp_writer_drain(client)
            read = _structured(await client.call_tool("read", {"path": path}))
            section = _structured(
                await client.call_tool("read", {"path": path, "section": "Steps"})
            )
            context = _structured(
                await client.call_tool(
                    "get_context", {"path": path, "similar_limit": 0}
                )
            )
        okf = read["okf"]
        assert okf["trust_tier"] == "human-reviewed"
        assert okf["review_applicability"] == {
            "state": "unknown",
            "basis": "no_snapshot_binding",
        }
        # A read lists the sources in full; a search hit only counts them.
        assert [s["resource"] for s in okf["sources"]] == [
            "https://example.com/a",
            "https://example.com/b",
        ]
        assert "sources_count" not in okf
        assert "okf" not in section
        assert context["okf"]["type"] == "Playbook"
        assert context["okf"]["review_applicability"] == okf["review_applicability"]

    async def test_app_payloads_carry_annotation(self) -> None:
        async with Client(make_server()) as client:
            read, context = await _app_payloads(client, "guides/playbook.md")
            plain_read, plain_context = await _app_payloads(client, "guides/plain.md")
        assert set(read) == _APP_READ_KEYS | {"okf"}
        assert set(context) == _APP_CONTEXT_KEYS | {"okf"}
        for payload in (read, context):
            assert payload["okf"]["review_applicability"] == {
                "state": "unknown",
                "basis": "no_snapshot_binding",
            }
        for payload in (plain_read, plain_context):
            assert payload["okf"]["review_applicability"] == {
                "state": "none",
                "basis": "no_review_supplied",
            }

    async def test_reports_describe_the_bundle(self) -> None:
        server = make_server()
        assert server.instructions is not None
        assert "'stats' reports an OKF bundle" in server.instructions
        async with Client(server) as client:
            await wait_for_mcp_writer_drain(client)
            stats = _structured(await client.call_tool("stats", {}))
            report = _structured(await client.call_tool("okf_validate", {}))
            config = await _config(client)
        okf = stats["okf"]
        assert okf["mode"] == "auto"
        assert okf["declared_version"] == "0.2"
        assert okf["types"] == {"Playbook": 1}
        assert okf["untyped_count"] == 1  # plain.md; index.md is reserved
        assert okf["status"] == {"deprecated": 1, "stable": 1}
        assert okf["trust"] == {"human-reviewed": 1, "unverified": 1}
        assert okf["stale_count"] == 1
        assert okf["reserved_count"] == 1  # index.md
        assert stats["document_count"] == 3
        assert {"type", "status", "stale_after"} <= set(
            stats["indexed_frontmatter_fields"]
        )
        assert report["active"] is True
        assert report["declared_version"] == "0.2"
        # plain.md has no type: not a concept, so a warning, not a note. The
        # audit counts the same notes as stats (#1251).
        assert report["total_notes"] == 1
        assert report["conformant_notes"] == 1
        assert report["missing_type"]["count"] == 1
        assert report["missing_type"]["examples"] == ["guides/plain.md"]
        assert report["root_index_missing"] is False
        assert config["okf_active"] is True
        assert config["okf_declared_version"] == "0.2"


@pytest.mark.medium
@pytest.mark.usefixtures("_okf_env")
class TestModeOff:
    """``OKF_MODE=off`` restores the non-OKF baseline on a declared vault."""

    @pytest.fixture(autouse=True)
    def _off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_MODE", "off")

    async def test_no_okf_surfaces(
        self, malformed_okf_note: tuple[str, Path, bytes]
    ) -> None:
        path, note, before = malformed_okf_note
        server = make_server()
        async with Client(server) as client:
            hits = await _search(client)
            assert hits and all("okf" not in hit for hit in hits)
            hit = next(hit for hit in hits if hit["path"] == path)
            read = _structured(await client.call_tool("read", {"path": path}))
            context = _structured(
                await client.call_tool(
                    "get_context", {"path": path, "similar_limit": 0}
                )
            )
            app_read, app_context = await _app_payloads(client, path)
            for payload in (hit, read, context, app_read, app_context):
                assert "okf" not in payload
            assert read["frontmatter"]["sources"] == "https://example.com"
            assert read["frontmatter"]["generated"] == "codex at a date"
            assert "Zebra malformed provenance." in read["content"]
            stats = _structured(await client.call_tool("stats", {}))
            assert set(stats["okf"]) == {"capabilities"}
            assert stats["okf"]["capabilities"]["read_semantics"] == {
                "active": False,
                "reason": "okf_mode_off",
            }
            assert "type" not in stats["indexed_frontmatter_fields"]
            config = await _config(client)
            assert config["okf_mode"] == "off"
            assert config["okf_active"] is False
            assert config["okf_capabilities"] == stats["okf"]["capabilities"]
            # Plain tag filters: no absent-means-stable default, and no
            # 'status' tag is indexed with OKF off, so nothing matches.
            assert await _search(client, filters={"status": "stable"}) == []
            tools = {tool.name for tool in await client.list_tools()}
            assert not (_MIGRATION_TOOLS | {"okf_validate"}) & tools
        assert note.read_bytes() == before
        assert server.instructions is not None
        assert "okf_version" not in server.instructions


@pytest.mark.medium
@pytest.mark.usefixtures("_plain_env")
class TestModeOn:
    """``OKF_MODE=on`` forces read semantics without a declaration."""

    @pytest.fixture(autouse=True)
    def _on(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_OKF_MODE", "on")

    async def test_annotations_and_stats_without_declaration(self) -> None:
        async with Client(make_server()) as client:
            hits = await _search(client)
            assert all("okf" in hit for hit in hits)
            stats = _structured(await client.call_tool("stats", {}))
        assert stats["okf"]["mode"] == "on"
        assert stats["okf"]["declared_version"] is None


@pytest.mark.medium
@pytest.mark.usefixtures("_okf_env")
async def test_okf_filters_reach_the_tools() -> None:
    """The filter rules themselves are tested in ``tests/test_okf.py`` (#961)."""
    async with Client(make_server()) as client:
        typed = await _search(
            client, filters={"trust_tier": "human-reviewed", "type": "Playbook"}
        )
        stable = await _search(client, filters={"status": "stable"})
        listing = _parse_tool_data(
            await client.call_tool("list_documents", {"filters": {"stale": "true"}})
        )
        with pytest.raises(ToolError, match="stale filter"):
            await _search(client, filters={"stale": "banana"})
    assert [hit["path"] for hit in typed] == ["guides/playbook.md"]
    assert [hit["path"] for hit in stable] == ["guides/plain.md"]
    assert [note["path"] for note in listing] == ["guides/playbook.md"]


@pytest.mark.medium
@pytest.mark.usefixtures("_scaffold_env")
class TestReservedOnlyBundle:
    """#1251: a bundle of nothing but reserved files holds zero notes."""

    async def test_stats_counts_reserved_files_apart(self) -> None:
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            stats = _structured(await client.call_tool("stats", {}))
            report = _structured(await client.call_tool("okf_validate", {}))
        okf = stats["okf"]
        assert okf["types"] == {}
        assert okf["untyped_count"] == 0
        assert okf["status"] == {}
        assert okf["trust"] == {}
        assert okf["stale_count"] == 0
        # index.md, guides/index.md and log.md — the whole indexed vault.
        assert okf["reserved_count"] == 3
        assert okf["reserved_count"] == stats["document_count"]
        assert report["total_notes"] == 0
        assert report["missing_type"]["count"] == 0
        # Both indexes carry a title, which only the root may (§8.1).
        assert report["index_frontmatter"]["examples"] == ["guides/index.md"]
        # log.md has no frontmatter (§9), so its block is a finding of its own.
        assert report["log_frontmatter"]["examples"] == ["log.md"]


@pytest.fixture
def _okf_env_writable(
    _clear_env: None, okf_vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A declared OKF bundle, writable (for the migration transforms, #963)."""
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(okf_vault))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")


@pytest.mark.medium
@pytest.mark.usefixtures("_okf_env_writable")
class TestOkfMigrationTools:
    """Phase 4 (#963): the migration transform tools end-to-end."""

    async def test_each_tool_runs_and_reports(self) -> None:
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            converted = _parse_tool_data(
                await client.call_tool("okf_convert_links", {})
            )
            generated = _parse_tool_data(
                await client.call_tool("okf_generate_index", {})
            )
            read = _structured(await client.call_tool("read", {"path": "index.md"}))
            seeded = _parse_tool_data(await client.call_tool("okf_seed_log", {}))
            await wait_for_mcp_writer_drain(client)
            with pytest.raises(ToolError, match=r"log\.md"):
                await client.call_tool("okf_seed_log", {})
        # The seed bundle has no wikilink, so nothing to convert.
        assert set(converted) == {
            "files_changed",
            "links_converted",
            "links_skipped",
            "notes_scanned",
        }
        assert generated["path"] == "index.md"
        assert generated["frontmatter_preserved"] is True
        assert read["frontmatter"]["okf_version"] == "0.2"
        assert seeded["path"] == "log.md"

    async def test_hidden_when_read_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "true")
        async with Client(make_server()) as client:
            names = {t.name for t in await client.list_tools()}
        assert "okf_validate" in names
        assert not _MIGRATION_TOOLS & names
