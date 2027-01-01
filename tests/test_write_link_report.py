"""The unresolved-link report on write / edit / append (#1725).

A writer that guesses a link target wrong learns about it at write time, from
the same index rows ``get_broken_links`` reads, and only for links its own call
added. Which links resolve is tested at the index.
"""

from __future__ import annotations

import base64
import threading
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from fastmcp import Client

from markdown_vault_core.exceptions import ReadOnlyError
from markdown_vault_core.facets.writer import WriterFacet
from markdown_vault_core.managers.link_report import UnresolvedLinkReporter
from markdown_vault_core.scanner import parse_note_content
from markdown_vault_core.types import EditResult, WriteResult
from markdown_vault_core.vault import Vault, VaultSettings
from markdown_vault_mcp._tools.writer import _write_payload
from tests.conftest import wait_for_mcp_writer_drain
from tests.fixtures.document_manager import document_manager
from tests.fixtures.link_index import link_index
from tests.fixtures.paths import ABSENT_DIR
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path


def _reporter(
    notes: Mapping[str, str], root: Path = ABSENT_DIR, **options: Any
) -> UnresolvedLinkReporter:
    """A reporter over an index that holds *notes*."""
    options.setdefault("attachment_extensions", None)
    options.setdefault("is_queryable", lambda: True)
    options.setdefault("refresh_index", lambda: None)
    return UnresolvedLinkReporter(fts=link_index(notes), source_dir=root, **options)


@pytest.mark.small
class TestIntroduced:
    def test_the_unresolved_links_are_reported_as_written(self) -> None:
        text = (
            "[ref][r] [md](gone.md) [[Zed#part]] [[ada]] [[Countess]]\n\n[r]: no.md\n"
        )
        reporter = _reporter(
            {"n.md": text, "ada.md": "---\naliases: [Countess]\n---\n"}
        )
        links = [
            ("wikilink", "Zed#part"),
            ("wikilink", "ada"),
            ("wikilink", "Countess"),
            ("markdown", "gone.md"),
            ("reference", "no.md"),
            ("wikilink", "Zed#part"),
        ]
        assert reporter.introduced("n.md", [], links) == [
            "Zed#part",
            "gone.md",
            "no.md",
        ]

    def test_a_link_the_note_held_before_is_not_reported(self) -> None:
        """Its kind counts: a wikilink and a markdown link are two links."""
        reporter = _reporter({"n.md": "[[Old]] [[x.md]] [x](x.md)\n"})
        before = [("wikilink", "Old"), ("wikilink", "x.md")]
        after = [*before, ("markdown", "x.md")]
        assert reporter.introduced("n.md", before, after) == ["x.md"]

    def test_a_later_writers_link_is_not_this_writes(self) -> None:
        reporter = _reporter({"n.md": "[[Mine]] [[Theirs]]\n"})
        assert reporter.introduced("n.md", [], [("wikilink", "Mine")]) == ["Mine"]

    def test_a_link_out_of_the_vault_is_reported(self) -> None:
        reporter = _reporter({"n.md": "[x](../x.md)\n"})
        links = [("markdown", "../x.md")]
        assert reporter.introduced("n.md", [], links) == ["../x.md"]

    def test_the_index_is_asked_for_its_own_spelling_of_the_path(self) -> None:
        reporter = _reporter({"notes/n.md": "[[Nope]]\n"})
        links = [("wikilink", "Nope")]
        assert reporter.introduced("./notes//n.md", [], links) == ["Nope"]

    def test_a_note_outside_the_index_reports_nothing(self) -> None:
        assert _reporter({}).introduced("n.md", [], [("wikilink", "Nope")]) == []

    def test_the_index_is_refreshed_before_it_is_read(self) -> None:
        index = link_index({})
        reporter = UnresolvedLinkReporter(
            fts=index,
            source_dir=ABSENT_DIR,
            attachment_extensions=None,
            is_queryable=lambda: True,
            refresh_index=lambda: index.build_from_notes(
                [parse_note_content(b"[[New]]\n", "n.md", 0.0)]
            ),
        )
        assert reporter.introduced("n.md", [], [("wikilink", "New")]) == ["New"]

    def test_an_index_that_is_not_built_gives_no_answer(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        reporter = _reporter({"n.md": "[[Nope]]\n"}, is_queryable=lambda: False)
        assert reporter.introduced("n.md", [], [("wikilink", "Nope")]) is None
        assert "path=n.md reason=index_not_built" in caplog.text

    def test_a_failed_refresh_gives_no_answer(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The write has landed, so an error would make the caller repeat it."""
        refresh = Mock(side_effect=TimeoutError("index refresh timed out"))
        reporter = _reporter({"n.md": "[[Nope]]\n"}, refresh_index=refresh)
        assert reporter.introduced("n.md", [], [("wikilink", "Nope")]) is None
        assert "path=n.md reason=index_refresh_failed" in caplog.text
        assert "index refresh timed out" in caplog.text


@pytest.mark.medium
class TestNoteLinks:
    def test_the_links_on_disk_grouped_by_kind(self, tmp_path: Path) -> None:
        """Neither frontmatter nor a link to an attachment counts."""
        text = "---\nup: '[[Up]]'\n---\n[[A]] [r][r] [b](b.md) [f](f.xyz) [[A]]\n\n[r]: c.md\n"
        (tmp_path / "n.md").write_text(text)
        links = [
            ("markdown", "b.md"),
            ("reference", "c.md"),
            ("wikilink", "A"),
            ("wikilink", "A"),
        ]
        reporter = _reporter({}, tmp_path, attachment_extensions=["xyz"])
        assert reporter.note_links("n.md") == links

    @pytest.mark.parametrize("raw", [None, b"[[A]] caf\xe9"])
    def test_a_note_the_index_skips_has_no_links(
        self, tmp_path: Path, raw: bytes | None
    ) -> None:
        if raw is not None:
            (tmp_path / "n.md").write_bytes(raw)
        assert _reporter({}, tmp_path).note_links("n.md") == []

    def test_unread_frontmatter_is_text_and_its_links_count(
        self, tmp_path: Path
    ) -> None:
        """#3225: the index holds the same links."""
        (tmp_path / "n.md").write_text("---\n**b** [[A]]\n---\n[[B]]\n")
        links = _reporter({}, tmp_path).note_links("n.md")
        assert links == [("wikilink", "A"), ("wikilink", "B")]


#: write, edit and append, each putting ``new`` in a note that holds ``keep``.
CALLS: dict[str, Callable[[WriterFacet, bool], WriteResult | EditResult]] = {
    "write": lambda writer, report: writer.write(
        "n.md", "[[Old]] new", report_unresolved_links=report
    ),
    "edit": lambda writer, report: writer.edit(
        "n.md", "keep", "new", report_unresolved_links=report
    ),
    "append": lambda writer, report: writer.append(
        "n.md", "new", report_unresolved_links=report
    ),
}


@pytest.mark.parametrize("call", CALLS.values(), ids=CALLS)
class TestWriterFacet:
    @pytest.mark.medium
    def test_a_report_compares_the_note_before_and_after(
        self, tmp_path: Path, call: Callable[[WriterFacet, bool], Any]
    ) -> None:
        """The lock covers both looks, and is free while the index catches up."""
        lock = threading.RLock()
        note = tmp_path / "n.md"
        seen: list[tuple[str, bool]] = []

        def is_free() -> bool:
            free: list[bool] = []

            def look() -> None:
                free.append(lock.acquire(blocking=False))
                if free[0]:
                    lock.release()

            other = threading.Thread(target=look)
            other.start()
            other.join()
            return free[0]

        def note_links(path: str) -> list[tuple[str, str]]:
            seen.append((path, is_free()))
            return [("text", note.read_text())]

        def introduced(path: str, before: object, after: object) -> list[str]:
            seen.append((path, is_free()))
            assert before == [("text", "[[Old]] keep")]
            assert after == [("text", note.read_text())]
            return ["New"]

        reporter = Mock(spec=UnresolvedLinkReporter)
        reporter.note_links.side_effect = note_links
        reporter.introduced.side_effect = introduced
        manager = document_manager(
            tmp_path, {"n.md": "[[Old]] keep"}, read_only=False, write_lock=lock
        )
        result = call(WriterFacet(manager, link_reporter=reporter), True)
        assert result.unresolved_links == ["New"]
        assert note.read_text().endswith("new")
        assert seen == [("n.md", False), ("n.md", False), ("n.md", True)]

    @pytest.mark.medium
    def test_nothing_is_looked_up_unless_asked(
        self, tmp_path: Path, call: Callable[[WriterFacet, bool], Any]
    ) -> None:
        reporter = Mock(spec=UnresolvedLinkReporter)
        manager = document_manager(tmp_path, {"n.md": "keep"}, read_only=False)
        result = call(WriterFacet(manager, link_reporter=reporter), False)
        assert result.unresolved_links is None
        assert reporter.method_calls == []

    @pytest.mark.small
    def test_a_read_only_vault_refuses_before_reading(
        self, call: Callable[[WriterFacet, bool], Any]
    ) -> None:
        reporter = Mock(spec=UnresolvedLinkReporter)
        writer = WriterFacet(document_manager(ABSENT_DIR, {}), link_reporter=reporter)
        with pytest.raises(ReadOnlyError):
            call(writer, True)
        assert reporter.method_calls == []

    @pytest.mark.small
    def test_a_facet_without_a_reporter_refuses(
        self, call: Callable[[WriterFacet, bool], Any]
    ) -> None:
        writer = WriterFacet(document_manager(ABSENT_DIR, {}, read_only=False))
        with pytest.raises(RuntimeError, match="not configured"):
            call(writer, True)


@pytest.mark.medium
class TestVault:
    def test_the_report_is_exactly_the_new_broken_links(self, tmp_path: Path) -> None:
        """``p.png`` counts: this vault serves another type of attachment only."""
        (tmp_path / "ada.md").write_text("---\naliases: [Countess]\n---\n# Ada\n")
        (tmp_path / "n.md").write_text("[[Old]] keep\n")
        settings = VaultSettings(read_only=False, attachment_extensions=["xyz"])
        vault = Vault(source_dir=tmp_path, settings=settings)
        links = "[[Old]] [[New]] [m](missing.md) [[ada]] [[Countess]] [[p.png]]"

        def broken() -> set[str]:
            vault.index.wait_for_drain(timeout=30)
            return {link.raw_target for link in vault.graph.get_broken_links()}

        try:
            vault.index.build_index()
            before = broken()
            result = vault.writer.edit(
                "n.md", "keep", links, report_unresolved_links=True
            )
            assert result.unresolved_links is not None
            assert set(result.unresolved_links) == broken() - before
            assert set(result.unresolved_links) == {"New", "missing.md", "p.png"}
        finally:
            vault.close()

    def test_no_answer_before_the_index_is_built(self, tmp_path: Path) -> None:
        vault = Vault(source_dir=tmp_path, settings=VaultSettings(read_only=False))
        try:
            result = vault.writer.write(
                "n.md", "[[Nope]]\n", report_unresolved_links=True
            )
        finally:
            vault.close()
        assert result.unresolved_links is None


def _serve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, report: str | None
) -> None:
    """Point make_server at a writable vault holding ``people/ada.md``."""
    (tmp_path / "people").mkdir()
    (tmp_path / "people" / "ada.md").write_text("# Ada\n", encoding="utf-8")
    (tmp_path / "n.md").write_text("[[Old]] keep\n", encoding="utf-8")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
    monkeypatch.delenv("MARKDOWN_VAULT_MCP_INDEX_PATH", raising=False)
    if report is None:
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_REPORT_UNRESOLVED_LINKS", raising=False)
    else:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_REPORT_UNRESOLVED_LINKS", report)


async def _call_writes(client: Client) -> dict[str, dict[str, Any]]:
    """Drive write, edit and append, each adding one resolving and one broken link."""
    await wait_for_mcp_writer_drain(client)
    calls = {
        "write": {"path": "w.md", "content": "[[ada]] [[NoW]]\n"},
        "edit": {"path": "n.md", "old_text": "keep", "new_text": "[[ada]] [[NoE]]"},
        "append": {"path": "n.md", "content": "[[Old]] [[NoA]]\n"},
    }
    return {
        name: (await client.call_tool(name, args)).structured_content
        for name, args in calls.items()
    }


@pytest.mark.medium
class TestTools:
    async def test_setting_on_reports_on_each_tool(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _serve(tmp_path, monkeypatch, report="true")
        async with Client(make_server()) as client:
            results = await _call_writes(client)
        assert results["write"]["unresolved_links"] == ["NoW"]
        assert results["edit"]["unresolved_links"] == ["NoE"]
        assert results["append"]["unresolved_links"] == ["NoA"]

    @pytest.mark.parametrize("report", [None, "false"])
    async def test_setting_off_leaves_responses_unchanged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, report: str | None
    ) -> None:
        _serve(tmp_path, monkeypatch, report=report)
        async with Client(make_server()) as client:
            results = await _call_writes(client)
        assert set(results["write"]) == {"path", "created"}
        assert set(results["edit"]) == {"path", "replacements", "match_type"}
        assert set(results["append"]) == {"path", "created"}

    async def test_attachment_write_carries_no_report(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _serve(tmp_path, monkeypatch, report="true")
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            result = await client.call_tool(
                "write",
                {
                    "path": "pic.png",
                    "content_base64": base64.b64encode(b"png").decode(),
                },
            )
        assert "unresolved_links" not in result.structured_content


@pytest.mark.small
class TestPayload:
    @pytest.mark.parametrize(
        "result",
        [
            WriteResult(path="n.md", created=True),
            EditResult(path="n.md", replacements=1),
        ],
        ids=["write", "edit"],
    )
    def test_null_report_is_kept_when_asked(
        self, result: WriteResult | EditResult
    ) -> None:
        """Null there says the check could not run; absence would hide that."""
        data = _write_payload(result, link_report=True)
        assert "unresolved_links" in data
        assert data["unresolved_links"] is None

    def test_report_is_dropped_when_not_asked(self) -> None:
        result = EditResult(path="n.md", replacements=1, unresolved_links=["X"])
        assert "unresolved_links" not in _write_payload(result)
