"""Reading a note through ``DocumentManager``: whole, a section, its etag, its outline.

Which lines a section spans is tested at ``extract_section`` in
``test_scanner.py``. Which headings an outline holds is tested at the index, in
``test_toc_headings.py`` and ``test_fts_subtree_toc.py``.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from markdown_vault_mcp.exceptions import (
    DocumentNotFoundError,
    DocumentUnreadableError,
    InvalidRequestError,
    NoteTooLargeError,
)
from markdown_vault_mcp.managers.document import (
    DocumentManager,
    require_frontmatter,
)
from markdown_vault_mcp.scanner import WholeDocumentChunker
from markdown_vault_mcp.types import FileEtag, NoteContent, SubtreeToc, TocEntry
from tests.fixtures.document_manager import document_manager
from tests.fixtures.hypothesis_budget import examples
from tests.fixtures.link_index import link_index
from tests.fixtures.paths import ABSENT_DIR

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from markdown_vault_mcp.types import Chunk

NOTE = """---
title: Topic
tags: [x]
---
# Topic
intro
## Part
part body
### Detail
detail body
## Empty
## Last
end
"""

needs_permissions = pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs POSIX permissions enforced for the current user",
)


def _indexed(notes: Mapping[str, str], root: Path = ABSENT_DIR) -> DocumentManager:
    """A manager whose index holds *notes*; no file is written."""
    return DocumentManager(
        fts=link_index(notes),
        source_dir=root,
        write_lock=threading.RLock(),
        chunk_strategy=WholeDocumentChunker(),
    )


@pytest.mark.small
class TestRequireFrontmatter:
    """The refusal of callers that need what the block says (#3253)."""

    @pytest.mark.parametrize("note", [None, NoteContent("a.md", "A", "", "", {}, 1.0)])
    def test_a_readable_or_missing_note_passes(self, note: NoteContent | None) -> None:
        assert require_frontmatter(note) is note

    def test_a_block_that_did_not_parse_is_refused(self) -> None:
        note = NoteContent("a.md", "A", "", "", {}, 1.0, frontmatter_error="line 2: x")
        with pytest.raises(DocumentUnreadableError, match=r"a\.md.*line 2: x") as exc:
            require_frontmatter(note)
        # What makes a tool say that calling again will not help (#3224).
        assert isinstance(exc.value.__cause__, yaml.YAMLError)


@pytest.mark.medium
class TestWholeNote:
    def test_the_text_comes_with_its_metadata(self, tmp_path: Path) -> None:
        manager = document_manager(tmp_path, {"sub/topic.md": NOTE})
        assert manager.read("sub/topic.md") == NoteContent(
            path="sub/topic.md",
            title="Topic",
            folder="sub",
            content=NOTE,
            frontmatter={"title": "Topic", "tags": ["x"]},
            modified_at=(tmp_path / "sub/topic.md").stat().st_mtime,
            etag=hashlib.sha256(NOTE.encode()).hexdigest(),
        )

    def test_a_note_at_the_root_has_an_empty_folder(self, tmp_path: Path) -> None:
        note = document_manager(tmp_path, {"a.md": "text"}).read("a.md")
        assert note is not None
        assert note.folder == ""

    def test_the_etag_is_of_the_raw_bytes_and_the_text_is_normalized(
        self, tmp_path: Path
    ) -> None:
        raw = b"\xef\xbb\xbf# Title\r\n\r\nbody\r\n"
        note = document_manager(tmp_path, {"a.md": raw}).read("a.md")
        assert note is not None
        assert note.content == "# Title\n\nbody\n"
        assert note.etag == hashlib.sha256(raw).hexdigest()

    @given(st.text())
    @settings(max_examples=examples(20), deadline=None)
    def test_only_the_line_ends_of_the_text_change(self, body: str) -> None:
        text = "# Title\n\n" + body
        with TemporaryDirectory() as directory:
            note = document_manager(Path(directory), {"a.md": text}).read("a.md")
        assert note is not None
        assert note.content == text.replace("\r\n", "\n").replace("\r", "\n")

    @pytest.mark.parametrize(
        "path", ["gone.md", "a.md/below.md", "folder.md", "../out.md", "link.md"]
    )
    def test_no_note_there_is_none(self, tmp_path: Path, path: str) -> None:
        """Nothing, below a file, a folder, and outside the vault in two ways."""
        root = tmp_path / "vault"
        manager = document_manager(root, {"a.md": "text"})
        (root / "folder.md").mkdir()
        (tmp_path / "out.md").write_text("secret")
        (root / "link.md").symlink_to(tmp_path / "out.md")
        assert manager.read(path) is None

    def test_a_note_removed_during_the_read_is_none(self, tmp_path: Path) -> None:
        class RemovingChunker(WholeDocumentChunker):
            """Chunking falls between the read's look at the file and its text."""

            def chunk(self, content: str, metadata: dict[str, Any]) -> list[Chunk]:
                (tmp_path / "a.md").unlink()
                return super().chunk(content, metadata)

        manager = document_manager(
            tmp_path, {"a.md": "text"}, chunk_strategy=RemovingChunker()
        )
        assert manager.read("a.md") is None

    def test_a_note_that_does_not_decode_is_unreadable(self, tmp_path: Path) -> None:
        """The cause decides what a tool advises, so it stays chained (#3224)."""
        manager = document_manager(tmp_path, {"a.md": b"# caf\xe9\n"})
        with pytest.raises(DocumentUnreadableError, match=r"a\.md") as exc:
            manager.read("a.md")
        assert isinstance(exc.value.__cause__, UnicodeDecodeError)

    def test_a_note_whose_frontmatter_does_not_parse_is_read_as_text(
        self, tmp_path: Path
    ) -> None:
        """#3253: whole, so that the block can be repaired."""
        raw = b"\xef\xbb\xbf---\r\ntitle: a: b\r\n---\r\n# Topic\r\n"
        note = document_manager(tmp_path, {"sub/a.md": raw}).read("sub/a.md")
        assert note == NoteContent(
            path="sub/a.md",
            title="Topic",
            folder="sub",
            content="---\ntitle: a: b\n---\n# Topic\n",
            frontmatter={},
            modified_at=(tmp_path / "sub/a.md").stat().st_mtime,
            etag=hashlib.sha256(raw).hexdigest(),
            frontmatter_error="line 2: mapping values are not allowed in this context",
        )

    def test_a_heading_inside_the_block_titles_the_note(self, tmp_path: Path) -> None:
        """The block is text throughout; what it was meant as is not guessed."""
        raw = "---\n# In the block\n**b** c\n---\n# Below\n"
        note = document_manager(tmp_path, {"a.md": raw}).read("a.md")
        assert note is not None
        assert note.title == "In the block"

    def test_such_a_note_without_a_heading_is_titled_by_its_file(
        self, tmp_path: Path
    ) -> None:
        note = document_manager(tmp_path, {"a.md": "---\n**b** c\n---\n"}).read("a.md")
        assert note is not None
        assert (note.title, note.folder) == ("a", "")

    @pytest.mark.parametrize(
        ("change", "outcome"),
        [
            (lambda path: path.unlink(), None),
            (lambda path: path.write_bytes(b"\xff"), DocumentUnreadableError),
        ],
        ids=["removed", "no longer decodes"],
    )
    def test_such_a_note_changed_during_the_read(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        change: Callable[[Path], object],
        outcome: type[Exception] | None,
    ) -> None:
        manager = document_manager(tmp_path, {"a.md": "---\n**b** c\n---\n"})

        # The only point between the parse and the second look at the file.
        def reason(_exc: yaml.YAMLError) -> str:
            change(tmp_path / "a.md")
            return "bad"

        monkeypatch.setattr(
            "markdown_vault_mcp.managers.document.frontmatter_error_reason", reason
        )
        if outcome is None:
            assert manager.read("a.md") is None
        else:
            with pytest.raises(outcome):
                manager.read("a.md")

    @needs_permissions
    @pytest.mark.parametrize("locked", ["sub", "sub/a.md"])
    def test_a_refused_note_is_unreadable_not_missing(
        self, tmp_path: Path, locked: str
    ) -> None:
        manager = document_manager(tmp_path, {"sub/a.md": "text"})
        (tmp_path / locked).chmod(0)
        try:
            with pytest.raises(DocumentUnreadableError, match=r"a\.md"):
                manager.read("sub/a.md")
        finally:
            (tmp_path / locked).chmod(0o700)


@pytest.mark.medium
class TestReadLimit:
    @pytest.mark.parametrize("limit", [4, 0], ids=["exactly the size", "no limit"])
    def test_a_note_within_the_limit_is_read(self, tmp_path: Path, limit: int) -> None:
        manager = document_manager(
            tmp_path, {"a.md": "text"}, max_note_read_bytes=limit
        )
        note = manager.read("a.md")
        assert note is not None
        assert note.content == "text"

    def test_a_larger_note_is_refused_with_a_way_to_read_it(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The setting is the operator's: it is logged, not told (#1639)."""
        manager = document_manager(tmp_path, {"a.md": "texts"}, max_note_read_bytes=4)
        with (
            caplog.at_level(logging.INFO),
            pytest.raises(NoteTooLargeError, match=r"section=") as raised,
        ):
            manager.read("a.md")
        assert "MAX_NOTE_READ_BYTES" not in str(raised.value)
        assert "setting=MARKDOWN_VAULT_MCP_MAX_NOTE_READ_BYTES" in caplog.text

    def test_the_limit_is_for_notes_only(self, tmp_path: Path) -> None:
        manager = document_manager(tmp_path, {"a.txt": "texts"}, max_note_read_bytes=4)
        other = manager.read("a.txt")
        assert other is not None
        assert other.content == "texts"


@pytest.mark.medium
class TestSection:
    @pytest.fixture
    def manager(self, tmp_path: Path) -> DocumentManager:
        """One note, indexed and on disk, over the limit of a whole read."""
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "topic.md").write_text(NOTE)
        return DocumentManager(
            fts=link_index({"sub/topic.md": NOTE}),
            source_dir=tmp_path,
            write_lock=threading.RLock(),
            chunk_strategy=WholeDocumentChunker(),
            max_note_read_bytes=10,
        )

    def test_the_whole_section_is_given_without_frontmatter_or_etag(
        self, manager: DocumentManager
    ) -> None:
        """From the file, not a chunk, of which this note has only one (#741)."""
        assert manager.read("sub/topic.md", section=" Part ") == NoteContent(
            path="sub/topic.md",
            title="Topic",
            folder="sub",
            content="part body\n### Detail\ndetail body\n",
            frontmatter={},
            modified_at=0.0,  # the index's, not the file's
            etag="",
        )

    def test_a_section_without_text_is_not_a_missing_one(
        self, manager: DocumentManager
    ) -> None:
        section = manager.read("sub/topic.md", section="Empty")
        assert section is not None
        assert section.content == ""

    @pytest.mark.parametrize(
        ("text", "suggestion"),
        [
            (
                "## Two\n## One\n## Two\n",
                r"in document sub/topic\.md — available headings include: 'Two', 'One'$",
            ),
            (
                "".join(f"## H{n}\n" for n in range(12)),
                r"include: 'H0', .*'H9'$",
            ),
            ("text\n", r"\(document has no headings\)$"),
        ],
        ids=["each once", "ten at most", "none"],
    )
    def test_an_unknown_heading_is_refused_with_the_known_ones(
        self, manager: DocumentManager, tmp_path: Path, text: str, suggestion: str
    ) -> None:
        (tmp_path / "sub" / "topic.md").write_text(text)
        with pytest.raises(InvalidRequestError, match=suggestion):
            manager.read("sub/topic.md", section="Nope")

    def test_a_note_gone_since_it_was_indexed_is_not_found(
        self, manager: DocumentManager, tmp_path: Path
    ) -> None:
        (tmp_path / "sub" / "topic.md").unlink()
        with pytest.raises(DocumentNotFoundError, match="no longer exists"):
            manager.read("sub/topic.md", section="Part")

    @pytest.mark.parametrize(
        "raw",
        [b"## Part\n\xff\n", b"---\ntitle: [open\n---\n## Part\ntext\n"],
        ids=["not UTF-8", "bad YAML"],
    )
    def test_a_note_broken_since_it_was_indexed_is_unreadable(
        self, manager: DocumentManager, tmp_path: Path, raw: bytes
    ) -> None:
        (tmp_path / "sub" / "topic.md").write_bytes(raw)
        with pytest.raises(DocumentUnreadableError, match=r"topic\.md"):
            manager.read("sub/topic.md", section="Part")

    @needs_permissions
    def test_a_refused_note_is_unreadable(
        self, manager: DocumentManager, tmp_path: Path
    ) -> None:
        (tmp_path / "sub" / "topic.md").chmod(0)
        with pytest.raises(DocumentUnreadableError, match=r"topic\.md"):
            manager.read("sub/topic.md", section="Part")

    def test_a_note_at_the_root_has_an_empty_folder(self, tmp_path: Path) -> None:
        (tmp_path / "a.md").write_text(NOTE)
        section = _indexed({"a.md": NOTE}, tmp_path).read("a.md", section="Part")
        assert section is not None
        assert section.folder == ""


@pytest.mark.small
def test_a_section_of_an_unindexed_note_is_not_found() -> None:
    with pytest.raises(DocumentNotFoundError, match="not indexed or does not exist"):
        _indexed({}).read("gone.md", section="Part")


@pytest.mark.small
def test_a_blank_section_is_refused() -> None:
    with pytest.raises(InvalidRequestError, match="non-empty heading"):
        _indexed({}).read("gone.md", section="  ")


@pytest.mark.small
def test_a_path_with_a_nul_byte_is_refused() -> None:
    with pytest.raises(InvalidRequestError, match="NUL"):
        _indexed({}).read("a\x00.md")


@pytest.mark.medium
class TestReadEtag:
    """The etag without the body (#2124)."""

    @pytest.mark.parametrize("path", ["a.md", "assets/a.pdf"])
    @pytest.mark.parametrize(
        "raw", [b"\xef\xbb\xbfone\r\n", b""], ids=["text", "empty"]
    )
    def test_it_is_the_hash_of_the_raw_bytes_at_any_size(
        self, tmp_path: Path, path: str, raw: bytes
    ) -> None:
        manager = document_manager(tmp_path, {path: raw}, max_note_read_bytes=1)
        assert manager.read_etag(path) == FileEtag(
            path=path,
            size_bytes=len(raw),
            modified_at=(tmp_path / path).stat().st_mtime,
            etag=hashlib.sha256(raw).hexdigest(),
        )

    @pytest.mark.parametrize(
        ("path", "message"),
        [
            ("gone.md", "Document not found"),
            ("folder.md", "Document not found"),
            ("a.md/below.md", "Document not found"),
            ("link.md", "Document not found"),
            ("../out.md", "Document not found"),
            ("gone.pdf", "Attachment not found"),
            ("folder.pdf", "Attachment not found"),
        ],
    )
    def test_no_file_there_is_not_found(
        self, tmp_path: Path, path: str, message: str
    ) -> None:
        root = tmp_path / "vault"
        manager = document_manager(root, {"a.md": "text"})
        (root / "folder.md").mkdir()
        (root / "folder.pdf").mkdir()
        (tmp_path / "out.md").write_text("secret")
        (root / "link.md").symlink_to(tmp_path / "out.md")
        with pytest.raises(DocumentNotFoundError, match=message):
            manager.read_etag(path)

    @pytest.mark.parametrize(
        ("path", "message"),
        [("a.exe", "allowlist"), ("../out.pdf", "traversal"), ("a\x00.md", "NUL")],
    )
    def test_a_path_no_read_takes_is_refused(
        self, tmp_path: Path, path: str, message: str
    ) -> None:
        with pytest.raises(InvalidRequestError, match=message):
            document_manager(tmp_path, {"a.exe": "x"}).read_etag(path)

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
    def test_a_pipe_is_not_found_instead_of_waited_on(self, tmp_path: Path) -> None:
        os.mkfifo(tmp_path / "pipe.md")
        with pytest.raises(DocumentNotFoundError):
            document_manager(tmp_path, {}).read_etag("pipe.md")

    @needs_permissions
    def test_a_refused_file_is_unreadable(self, tmp_path: Path) -> None:
        manager = document_manager(tmp_path, {"a.md": "text"})
        (tmp_path / "a.md").chmod(0)
        with pytest.raises(DocumentUnreadableError, match=r"a\.md"):
            manager.read_etag("a.md")


OUTLINED = {
    "sub/a.md": "# A\n# Other\n## A\n",
    "sub/b.md": "---\ntitle: B\n---\n## B1\n",
    "top.md": "# Top\n",
}
A_TOC = [TocEntry("A", 1), TocEntry("Other", 1), TocEntry("A", 2)]


@pytest.mark.small
class TestOutline:
    def test_a_note_starts_with_its_title_once(self) -> None:
        assert _indexed(OUTLINED).get_toc("sub/a.md") == A_TOC

    def test_a_folder_gives_each_note_below_it(self) -> None:
        toc = _indexed(OUTLINED).get_toc("sub/")
        assert isinstance(toc, SubtreeToc)
        assert (toc.path, toc.truncated) == ("sub", False)
        assert [(n.path, n.title, n.headings) for n in toc.notes] == [
            ("sub/a.md", "A", A_TOC),
            ("sub/b.md", "B", [TocEntry("B", 1), TocEntry("B1", 2)]),
        ]

    def test_the_level_and_the_count_can_be_limited(self) -> None:
        manager = _indexed(OUTLINED)
        assert manager.get_toc("sub/a.md", max_level=1) == A_TOC[:2]
        toc = manager.get_toc("sub", max_level=1, max_notes=1)
        assert isinstance(toc, SubtreeToc)
        assert [n.headings for n in toc.notes] == [A_TOC[:2]]
        assert toc.truncated is True

    def test_a_folder_without_notes_is_empty(self) -> None:
        toc = _indexed(OUTLINED).get_toc("none")
        assert toc == SubtreeToc(path="none", notes=[], truncated=False)

    def test_a_note_the_index_does_not_hold_is_not_found(self) -> None:
        with pytest.raises(DocumentNotFoundError, match="Document not found"):
            _indexed(OUTLINED).get_toc("gone.md")

    @pytest.mark.parametrize(
        ("path", "limits", "message"),
        [
            ("sub", {"max_notes": 0}, "max_notes must be >= 1"),
            ("sub", {"max_level": 0}, "max_level must be >= 1"),
            ("../out", {}, "traversal"),
            ("../out.md", {}, "traversal"),
            (".", {}, "Invalid folder path"),
            ("", {}, "Invalid folder path"),
            ("sub/..", {}, "vault root"),
        ],
    )
    def test_a_limit_or_folder_that_makes_no_sense_is_refused(
        self, path: str, limits: dict[str, int], message: str
    ) -> None:
        with pytest.raises(InvalidRequestError, match=message):
            _indexed(OUTLINED).get_toc(path, **limits)
