"""A write reports the required frontmatter fields it leaves missing (#1606).

With ``required_frontmatter`` configured the index admits only notes carrying
every listed key. A write that creates a note missing one, or removes one from
a note that has it, still lands; its result names the fields as advice. A
change to a note that already lacks one reports nothing new, so a note can be
repaired in steps.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from fastmcp import Client

from markdown_vault_core._required_fields import RequiredFieldsGuard
from markdown_vault_core.okf import OkfState
from markdown_vault_core.types import EditResult, WriteResult
from markdown_vault_core.vault import Vault, VaultSettings
from markdown_vault_mcp._tools.writer import _write_payload
from tests.conftest import wait_for_mcp_writer_drain
from tests.fixtures.document_manager import document_manager
from tests.fixtures.logging import own_logs_at
from tests.server_factory import make_server

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from markdown_vault_core.managers.document import DocumentManager

TITLED = "---\ntitle: T\n---\nBody.\n"
BROKEN = "---\ntitle: [unclosed\n---\nBody.\n"
DECLARED = "---\nokf_version: '0.3'\n---\n"


def _no_state() -> OkfState:
    raise AssertionError("the state was probed for a path that is not reserved")


def _check(
    path: str,
    written: str,
    stored: str | None = None,
    *,
    required: tuple[str, ...] = ("title",),
    okf_state: Callable[[], OkfState] = _no_state,
) -> tuple[str, ...]:
    guard = RequiredFieldsGuard(
        required=required,
        is_excluded=lambda name: name.startswith("skip/"),
        okf_state=okf_state,
    )
    return guard.check(path, written, stored=stored)


@pytest.mark.small
class TestWhatIsMissing:
    @pytest.mark.parametrize(
        ("written", "missing"),
        [
            ("Body.\n", ("title",)),
            (TITLED, ()),
            ("---\ntitle:\n---\nBody.\n", ()),
            # A block that does not parse is a different admission failure.
            (BROKEN, ()),
        ],
        ids=["absent", "present", "null", "unparseable"],
    )
    def test_a_new_note(self, written: str, missing: tuple[str, ...]) -> None:
        assert _check("a.md", written) == missing

    @pytest.mark.parametrize(
        ("stored", "written", "missing"),
        [
            (TITLED, "Body.\n", ("title",)),
            (TITLED, "---\ntitle: U\n---\n", ()),
            ("Body.\n", "More.\n", ()),
            ("Body.\n", TITLED, ()),
            (BROKEN, "Body.\n", ()),
            ("", "Body.\n", ()),
        ],
        ids=[
            "removed",
            "kept",
            "lacked before",
            "added",
            "unparseable before",
            "empty before",
        ],
    )
    def test_a_changed_note(
        self, stored: str, written: str, missing: tuple[str, ...]
    ) -> None:
        assert _check("a.md", written, stored) == missing

    def test_each_field_is_judged_by_itself_in_the_configured_order(self) -> None:
        required = ("title", "tags", "kind")
        stored = "---\nkind: x\ntags: [a]\n---\nBody.\n"
        assert _check("a.md", "Body.\n", stored, required=required) == ("tags", "kind")
        assert _check("a.md", "Body.\n", required=required) == required

    def test_the_log_names_the_setting(self, caplog: pytest.LogCaptureFixture) -> None:
        with own_logs_at(caplog, logging.INFO):
            _check("a.md", "Body.\n")
        [record] = caplog.records
        assert record.levelno == logging.INFO
        assert record.getMessage() == (
            "write_missing_required_fields path=a.md change=create missing=title "
            "setting=MARKDOWN_VAULT_MCP_REQUIRED_FIELDS"
        )


@pytest.mark.small
class TestExemptPaths:
    def test_an_excluded_path_is_never_admitted_so_never_reported(self) -> None:
        assert _check("skip/a.md", "Body.\n") == ()

    @pytest.mark.parametrize(
        ("path", "missing"),
        [
            ("index.md", ()),
            ("log.md", ()),
            ("guides/index.md", ()),
            ("guides/log.md", ()),
            (".hidden/index.md", ("title",)),
        ],
    )
    def test_reserved_files_of_an_active_bundle(
        self, path: str, missing: tuple[str, ...]
    ) -> None:
        """A dot folder is not part of the bundle."""
        state = OkfState(mode="on", declared_version=None, active=True)
        assert _check(path, "# Guides\n", okf_state=lambda: state) == missing

    @pytest.mark.parametrize(
        ("mode", "path", "written", "missing"),
        [
            ("auto", "index.md", DECLARED, ()),
            ("auto", "index.md", "---\nokf_version: 0.3\n---\n", ()),
            ("auto", "index.md", "---\nokf_version: ' '\n---\n", ("title",)),
            ("auto", "index.md", "# Root\n", ("title",)),
            ("auto", "sub/index.md", DECLARED, ("title",)),
            ("auto", "log.md", DECLARED, ("title",)),
            ("off", "index.md", DECLARED, ("title",)),
        ],
        ids=["text", "number", "blank", "undeclared", "sub", "log", "off"],
    )
    def test_a_write_that_declares_the_bundle_is_its_root(
        self, mode: str, path: str, written: str, missing: tuple[str, ...]
    ) -> None:
        """The role is read from the written content (OKF north star).

        An operator's grant is no bundle: ``server_actions_active`` is ignored.
        """
        state = OkfState(
            mode=mode, declared_version=None, active=False, server_actions_active=True
        )
        assert _check(path, written, okf_state=lambda: state) == missing


@pytest.mark.medium
class TestDocumentManager:
    """What the manager asks the guard, and what it does with the answer."""

    @pytest.mark.parametrize(
        ("change", "written", "stored"),
        [
            (lambda mgr: mgr.write("new.md", "x"), "x", None),
            (lambda mgr: mgr.write("a.md", "x"), "x", "old\n"),
            (lambda mgr: mgr.write("latin1.md", "x"), "x", ""),
            (
                lambda mgr: mgr.append("new.md", "x", create_if_missing=True),
                "x",
                None,
            ),
            (lambda mgr: mgr.append("a.md", "x"), "old\nx", "old\n"),
            (lambda mgr: mgr.edit("a.md", "old", "x"), "x\n", "old\n"),
        ],
        ids=["write new", "write", "not UTF-8", "append new", "append", "edit"],
    )
    def test_the_guard_sees_the_text_before_and_after(
        self,
        tmp_path: Path,
        change: Callable[[DocumentManager], WriteResult | EditResult],
        written: str,
        stored: str | None,
    ) -> None:
        guard = Mock(spec=RequiredFieldsGuard)
        guard.check.return_value = ("title", "tags")
        manager = document_manager(
            tmp_path,
            {"a.md": "old\n", "latin1.md": b"caf\xe9"},
            read_only=False,
            required_fields=guard,
        )
        result = change(manager)
        assert result.missing_required_fields == ["title", "tags"]
        guard.check.assert_called_once_with(result.path, written, stored=stored)
        assert (tmp_path / result.path).read_text() == written

    def test_the_okf_stamp_is_part_of_the_checked_text(self, tmp_path: Path) -> None:
        guard = Mock(spec=RequiredFieldsGuard)
        guard.check.return_value = ()
        manager = document_manager(
            tmp_path,
            {},
            read_only=False,
            required_fields=guard,
            okf_write_enrich=lambda text, *_args, **_kwargs: f"stamped {text}",
        )
        assert manager.write("a.md", "x").missing_required_fields is None
        guard.check.assert_called_once_with("a.md", "stamped x", stored=None)


@pytest.mark.medium
def test_the_vaults_settings_decide_what_is_reported(tmp_path: Path) -> None:
    def missing(path: str, **settings: Any) -> list[str] | None:
        vault = Vault(
            source_dir=tmp_path, settings=VaultSettings(read_only=False, **settings)
        )
        try:
            vault.index.build_index()
            return vault.writer.write(path, "# A\n").missing_required_fields
        finally:
            vault.close()

    required = ["title", "tags"]
    assert missing("none.md") is None
    assert missing("a.md", required_frontmatter=required) == required
    skipped = missing(
        "skip/a.md", required_frontmatter=required, exclude_patterns=["skip/**"]
    )
    assert skipped is None
    assert missing("log.md", required_frontmatter=required, okf_mode="auto") == required
    assert missing("b/log.md", required_frontmatter=required, okf_mode="on") is None


class TestTools:
    @pytest.mark.medium
    async def test_each_write_tool_reports_the_fields(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "titled.md").write_text("---\ntitle: T\n---\nBody.\n")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(tmp_path))
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_READ_ONLY", "false")
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_REQUIRED_FIELDS", "title")
        monkeypatch.delenv("MARKDOWN_VAULT_MCP_INDEX_PATH", raising=False)
        calls = {
            "write": {"path": "w.md", "content": "Body.\n"},
            "edit": {"path": "titled.md", "old_text": "title: T\n", "new_text": ""},
            "append": {"path": "a.md", "content": "x\n", "create_if_missing": True},
        }
        async with Client(make_server()) as client:
            await wait_for_mcp_writer_drain(client)
            results = {
                name: (await client.call_tool(name, args)).structured_content
                for name, args in calls.items()
            }
            kept = (
                await client.call_tool(
                    "write",
                    {"path": "k.md", "content": "B\n", "frontmatter": {"title": "K"}},
                )
            ).structured_content
        for name in calls:
            assert results[name]["missing_required_fields"] == ["title"], name
        assert "missing_required_fields" not in kept

    @pytest.mark.small
    def test_the_key_is_absent_when_nothing_is_missing(self) -> None:
        assert "missing_required_fields" not in _write_payload(
            WriteResult(path="n.md", created=True)
        )
        assert _write_payload(
            EditResult(path="n.md", replacements=1, missing_required_fields=["title"])
        )["missing_required_fields"] == ["title"]
