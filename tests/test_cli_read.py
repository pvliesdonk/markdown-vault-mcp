"""A read of a local vault: how it is opened, read and closed again.

The commands that ask for a read are tested in ``test_cli_discovery.py``,
``test_cli_graph.py``, ``test_cli_paths.py`` and ``test_cli_queries.py``.
"""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, patch

import pytest
import typer
from hypothesis import given, settings
from hypothesis import strategies as st

from markdown_vault_core.conventions import ConventionsResolver
from markdown_vault_core.exceptions import (
    ConfigurationError,
    DocumentNotFoundError,
    IndexUnavailableError,
    InvalidRequestError,
)
from markdown_vault_core.facets.index import IndexFacet
from markdown_vault_core.facets.reader import ReaderFacet
from markdown_vault_core.fts_index import FTSIndex
from markdown_vault_core.git.bootstrap import RepoBootstrap
from markdown_vault_core.types import (
    AttachmentContent,
    NoteContent,
    RevisionContent,
)
from markdown_vault_core.vault import Vault
from markdown_vault_mcp._cli_read import local_read, read_payload
from markdown_vault_mcp._read_payloads import ReadPayloadError
from markdown_vault_mcp.config_sections._assembly import VaultInstances
from tests.fixtures.git import _git_commit
from tests.fixtures.hypothesis_budget import examples

if TYPE_CHECKING:
    from datetime import date


# Every read of the reader facet, except those that need stored vectors.
_READS: list[tuple[str, dict[str, Any]]] = [
    ("read", {"path": "alpha.md", "section": "Detail"}),
    ("list_documents", {}),
    ("list_folders", {}),
    ("list_tags", {}),
    ("stats", {}),
    ("get_recent", {}),
    ("get_toc", {"path": "alpha.md"}),
    ("get_context", {"path": "alpha.md", "similar_limit": 0}),
]


def _vault() -> Mock:
    """A vault that is no bundle and whose reader is a stub."""
    vault = Mock(spec=Vault)
    vault.reader = Mock(spec=ReaderFacet)
    vault.okf.state.return_value.active = False
    return vault


@pytest.mark.small
class TestReadPayload:
    """The payload of one read, which the MCP tool returns too."""

    def test_a_note_is_its_fields(self) -> None:
        vault = _vault()
        vault.reader.read.return_value = NoteContent(
            path="a.md",
            title="A",
            folder="",
            content="# A",
            frontmatter={},
            modified_at=1.0,
            etag="e",
        )
        assert read_payload(vault, "a.md", max_attachment_size_mb=1.0) == {
            "path": "a.md",
            "title": "A",
            "folder": "",
            "content": "# A",
            "frontmatter": {},
            "modified_at": 1.0,
            "etag": "e",
            "frontmatter_error": None,
        }

    def test_a_note_without_readable_frontmatter_has_no_annotation(self) -> None:
        """#3253: an annotation would report its records as missing."""
        vault = _vault()
        vault.okf.state.return_value.active = True
        note = NoteContent("a.md", "A", "", "text", {}, 1.0, frontmatter_error="bad")
        vault.reader.read.return_value = note
        payload = read_payload(vault, "a.md", max_attachment_size_mb=1.0)
        assert payload["frontmatter_error"] == "bad"
        assert "okf" not in payload

    def test_a_missing_note_is_an_error(self) -> None:
        vault = _vault()
        vault.reader.read.return_value = None
        with pytest.raises(DocumentNotFoundError, match=r"a\.md"):
            read_payload(vault, "a.md", max_attachment_size_mb=1.0)

    def test_a_revision_has_no_etag_and_no_annotation(self) -> None:
        vault = _vault()
        vault.okf.state.return_value.active = True
        revision = RevisionContent("a.md", "old.md", "abc", "# Old")
        vault.reader.read_revision.return_value = revision
        assert read_payload(
            vault, "a.md", max_attachment_size_mb=1.0, revision="ab", section="Old"
        ) == {
            "path": "a.md",
            "historical_path": "old.md",
            "revision": "abc",
            "content": "# Old",
        }
        vault.reader.read_revision.assert_called_once_with("a.md", "ab", section="Old")

    @pytest.mark.parametrize(
        ("cap_mb", "size"),
        [(16 / 1048576, 16), (0, 5 * 1048576)],
        ids=["at-the-cap", "no-cap"],
    )
    def test_an_attachment_within_the_cap_is_read(
        self, cap_mb: float, size: int
    ) -> None:
        vault = _vault()
        vault.reader.attachment_size.return_value = size
        vault.reader.read_attachment.return_value = AttachmentContent(
            path="a.png",
            mime_type="image/png",
            size_bytes=size,
            content_base64="eA==",
            modified_at=1.0,
            etag="e",
        )
        assert read_payload(vault, "a.png", max_attachment_size_mb=cap_mb) == {
            "path": "a.png",
            "mime_type": "image/png",
            "size_bytes": size,
            "content_base64": "eA==",
            "modified_at": 1.0,
            "etag": "e",
        }

    def test_an_attachment_over_the_cap_is_refused_unread(self) -> None:
        vault = _vault()
        vault.reader.attachment_size.return_value = 17
        with pytest.raises(InvalidRequestError, match="17 bytes, over the 16-byte"):
            read_payload(vault, "a.png", max_attachment_size_mb=16 / 1048576)
        vault.reader.read_attachment.assert_not_called()


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The vault that the environment names, with one note of one section."""
    root = tmp_path / "vault"
    root.mkdir()
    (root / "note.md").write_text("# Note\n\n## Detail\n\nHere.\n")
    monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", str(root))
    return root


@pytest.fixture
def unfinished_index(stored_reader_index: Path) -> Path:
    """The stored index as a build that was cut short leaves it."""
    index = FTSIndex(stored_reader_index)
    try:
        index.clear_build_completed()
    finally:
        index.close()
    return stored_reader_index


@pytest.mark.medium  # A vault reads files, and most of these build its index.
class TestTheSource:
    """Which folder a local read takes its notes from."""

    @pytest.mark.parametrize("by_option", [False, True], ids=["environment", "option"])
    @pytest.mark.parametrize("spelling", ["symlink", "relative"])
    def test_a_folder_may_be_named_another_way(
        self,
        source: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        by_option: bool,
        spelling: str,
    ) -> None:
        # A note's path is resolved, so the root has to be resolved as well.
        alias = tmp_path / "alias"
        alias.symlink_to(source, target_is_directory=True)
        monkeypatch.chdir(tmp_path)
        root = str(alias) if spelling == "symlink" else source.name
        configured = str(tmp_path / "absent") if by_option else root
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_SOURCE_DIR", configured)
        option = root if by_option else None
        note = local_read("read", {"path": "note.md"}, option)
        assert note["content"] == "# Note\n\n## Detail\n\nHere.\n"
        assert [item["path"] for item in local_read("list_documents", {}, option)] == [
            "note.md"
        ]

    @pytest.mark.parametrize("path", ["../outside.md", "linked.md"])
    def test_a_note_outside_an_aliased_folder_is_refused(
        self, source: Path, tmp_path: Path, path: str
    ) -> None:
        outside = tmp_path / "outside.md"
        outside.write_text("a private note")
        (source / "linked.md").symlink_to(outside)
        alias = tmp_path / "alias"
        alias.symlink_to(source, target_is_directory=True)
        with pytest.raises(InvalidRequestError) as refused:
            local_read("read", {"path": path}, str(alias))
        assert "private" not in str(refused.value)

    def test_a_folder_that_does_not_exist_is_not_created(self, tmp_path: Path) -> None:
        missing = tmp_path / "missing"
        with pytest.raises(ConfigurationError, match="does not exist"):
            local_read("read", {"path": "note.md"}, str(missing))
        assert not missing.exists()

    def test_a_link_to_itself_does_not_exist(self, tmp_path: Path) -> None:
        loop = tmp_path / "loop"
        loop.symlink_to("loop", target_is_directory=True)
        with pytest.raises(ConfigurationError, match="does not exist"):
            local_read("read", {"path": "note.md"}, str(loop))

    @pytest.mark.usefixtures("source")
    def test_a_managed_repository_is_read_as_it_is(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(
            "MARKDOWN_VAULT_MCP_GIT_REPO_URL", "https://example.com/vault.git"
        )
        with patch.object(RepoBootstrap, "ensure_managed_repo", autospec=True) as clone:
            note = local_read("read", {"path": "note.md"}, None)
        assert note["path"] == "note.md"
        clone.assert_not_called()


@pytest.mark.medium  # A vault reads files, and most of these build its index.
class TestThePayload:
    """What a local read makes of the vault's answer."""

    def test_a_note_too_large_to_read_whole_gives_its_section(
        self, source: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        size = (source / "note.md").stat().st_size
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_NOTE_READ_BYTES", str(size - 1))
        with pytest.raises(InvalidRequestError, match="section"):
            local_read("read", {"path": "note.md"}, None)
        section = local_read("read", {"path": "note.md", "section": "Detail"}, None)
        assert section["content"].strip() == "Here."

    def test_an_attachment_over_the_configured_limit_is_refused(
        self, source: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (source / "a.png").write_bytes(b"x" * 1100)
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_MAX_ATTACHMENT_SIZE_MB", "0.001")
        with pytest.raises(InvalidRequestError, match="1,100 bytes, over the 1,048"):
            local_read("read", {"path": "a.png"}, None)

    @pytest.mark.usefixtures("source")
    def test_a_context_without_its_conventions_is_still_a_context(self) -> None:
        with patch.object(
            ConventionsResolver, "for_path", autospec=True, side_effect=ValueError
        ):
            context = local_read(
                "get_context", {"path": "note.md", "similar_limit": 0}, None
            )
        assert context["path"] == "note.md"
        assert "conventions" not in context

    @given(st.dates())
    @settings(max_examples=examples(20), deadline=None)
    def test_a_date_is_its_iso_text(self, value: date) -> None:
        with TemporaryDirectory() as directory:
            note = Path(directory) / "note.md"
            note.write_text(f"---\npublished: {value.isoformat()}\n---\n# Note\n")
            payload = local_read("read", {"path": "note.md"}, directory)
        assert payload["frontmatter"] == {"published": value.isoformat()}

    @pytest.mark.parametrize("value", [b"\xff", object()], ids=["bytes", "object"])
    @pytest.mark.usefixtures("source")
    def test_a_value_that_json_cannot_hold_is_refused(self, value: object) -> None:
        with (
            patch.object(ReaderFacet, "list_tags", autospec=True, return_value=[value]),
            pytest.raises(ReadPayloadError, match="not JSON-compatible") as refused,
        ):
            local_read("list_tags", {}, None)
        assert refused.value.code == 1


@pytest.mark.medium  # The index is a file, or is built from files.
class TestTheIndex:
    """A read uses the index of the operator and leaves it as it is."""

    def test_every_file_of_the_operator_is_left_as_it_is(
        self, stored_reader_index: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        state = tmp_path / "state.json"
        state.write_text('{"kept": true}')
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_STATE_PATH", str(state))
        before = stored_reader_index.read_bytes()
        with patch.object(IndexFacet, "build_index", autospec=True) as build:
            for tool, arguments in _READS:
                assert local_read(tool, arguments, None), tool
        build.assert_not_called()
        assert stored_reader_index.read_bytes() == before
        assert state.read_text() == '{"kept": true}'

    @pytest.mark.parametrize("index_path", ["", ":memory:"], ids=["unset", "named"])
    @pytest.mark.usefixtures("source")
    def test_an_index_in_memory_writes_no_state(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, index_path: str
    ) -> None:
        state = tmp_path / "state.json"
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", index_path)
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_STATE_PATH", str(state))
        assert local_read("list_folders", {}, None) == [""]
        assert not state.exists()

    def test_an_index_whose_build_did_not_finish_is_refused(
        self, unfinished_index: Path
    ) -> None:
        before = unfinished_index.read_bytes()
        with pytest.raises(IndexUnavailableError) as refused:
            local_read("get_toc", {"path": "alpha.md"}, None)
        assert refused.value.reason == "never_built"
        assert unfinished_index.read_bytes() == before

    @pytest.mark.usefixtures("unfinished_index")
    def test_a_whole_note_needs_no_index(self) -> None:
        assert local_read("read", {"path": "alpha.md"}, None)["title"] == "Alpha"

    @pytest.mark.parametrize("stored_reader_index", [True], indirect=True)
    @pytest.mark.usefixtures("stored_reader_index")
    def test_an_index_of_no_notes_answers(self) -> None:
        assert local_read("list_documents", {}, None) == []
        assert local_read("get_toc", {"path": "notes"}, None) == {
            "path": "notes",
            "notes": [],
            "truncated": False,
        }

    @pytest.mark.usefixtures("source")
    def test_no_index_file_is_made(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        index = tmp_path / "absent.sqlite"
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_INDEX_PATH", str(index))
        with pytest.raises(typer.Exit) as stopped:
            local_read("list_folders", {}, None)
        assert stopped.value.exit_code == 1
        assert f"no index at {index}" in capsys.readouterr().err
        assert not index.exists()

    @pytest.mark.usefixtures("source")
    def test_a_model_whose_vectors_are_not_kept_is_not_loaded(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MARKDOWN_VAULT_MCP_EMBEDDING_PROVIDER", "fastembed")
        with patch(
            "markdown_vault_core.providers.get_embedding_provider", autospec=True
        ) as get_model:
            assert local_read("list_folders", {}, None) == [""]
        get_model.assert_not_called()


@pytest.mark.medium  # git keeps the history in a repository on disk.
def test_a_section_of_a_revision_needs_no_index(git_repo: Path) -> None:
    revision = _git_commit(git_repo, "note.md", "# Note\n\n## Old\n\nWas.\n", "add")
    _git_commit(git_repo, "note.md", "# Changed\n", "change")
    asked = {"path": "note.md", "revision": revision, "section": "Old"}
    with patch.object(IndexFacet, "build_index", autospec=True) as build:
        payload = local_read("read", asked, str(git_repo))
    assert payload["content"].strip() == "Was."
    assert payload["revision"] == revision
    build.assert_not_called()


@pytest.mark.medium  # A vault starts its writer thread.
@pytest.mark.usefixtures("source")
@pytest.mark.parametrize(
    "broken",
    [(Vault, "__init__"), (ReaderFacet, "read")],
    ids=["opening", "reading"],
)
def test_a_fault_closes_what_was_opened(broken: tuple[type, str]) -> None:
    fault = ValueError("a fault of the store")
    with (
        patch.object(*broken, autospec=True, side_effect=fault),
        patch.object(
            VaultInstances, "close", autospec=True, side_effect=VaultInstances.close
        ) as close,
        pytest.raises(ValueError, match="a fault of the store") as raised,
    ):
        local_read("read", {"path": "note.md"}, None)
    assert raised.value is fault
    close.assert_called_once()
