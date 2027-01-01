"""Tests for markdown_vault_core.scanner module.

Parsing is tested small, on bytes, through :func:`parse_note_content`; only
the file wrapper :func:`parse_note`, directory discovery and the skip
classification of :func:`parse_note_categorized` read the disk, and those
tests are medium.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
from typing import TYPE_CHECKING, Any

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

from markdown_vault_core.hashing import compute_etag
from markdown_vault_core.scanner import (
    CategorizedSkip,
    ChunkStrategy,
    HeadingChunker,
    WholeDocumentChunker,
    extract_section,
    list_section_headings,
    normalize_heading,
    parse_frontmatter,
    parse_note,
    parse_note_categorized,
    parse_note_content,
    scan_directory,
    split_note,
    strip_frontmatter_block,
)
from markdown_vault_core.types import SKIP_CATEGORIES, Chunk, NoteParts, ParsedNote
from tests.fixtures.vault_files import MemoryFiles

if TYPE_CHECKING:
    from pathlib import Path

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

SIMPLE = """# Simple Document

This is a simple document with no frontmatter.

## Section Two

More content here. See also [no frontmatter](no_frontmatter.md).
"""

FULL_FRONTMATTER = """---
title: Full Frontmatter Note
cluster: fiction
topics:
  - horror
  - gothic
tags:
  - dark
  - atmospheric
author: Test Author
---

# Full Frontmatter Note

This document has complete frontmatter with all fields.

## Characters

The characters in this story are complex.
"""

DEEP_HEADINGS = """---
title: Deep Headings
---

# Heading 1

Content under h1.

## Heading 2

Content under h2.

### Heading 3

Content under h3.

#### Heading 4

Content under h4.
"""


def _parse(
    content: str | bytes,
    rel_path: str = "note.md",
    chunk_strategy: ChunkStrategy | None = None,
    **kwargs: Any,
) -> ParsedNote:
    """Parse *content* as the note at *rel_path*, with no file behind it."""
    raw = content.encode("utf-8") if isinstance(content, str) else content
    return parse_note_content(raw, rel_path, 0.0, chunk_strategy, **kwargs)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


@pytest.mark.medium
def test_scan_directory_discovers_all_md_files(fixtures_path: Path) -> None:
    """scan_directory yields all .md files except invalid_utf8.

    invalid_utf8.md is skipped due to UnicodeDecodeError, without aborting the
    scan. malformed_yaml.md is taken as text (#3225).
    """
    paths = {n.path for n in scan_directory(fixtures_path)}

    expected = {
        "simple.md",
        "malformed_yaml.md",
        "full_frontmatter.md",
        "minimal_frontmatter.md",
        "no_frontmatter.md",
        "deep_headings.md",
        "unicode.md",
        "empty.md",
        "subfolder/nested.md",
        "subfolder/deep/doc.md",
    }
    assert paths == expected


@pytest.mark.medium
@pytest.mark.skipif(
    sys.version_info < (3, 13),
    reason="recurse_symlinks kwarg added in 3.13",
)
def test_scan_directory_follows_symlinked_subdirs(tmp_path: Path) -> None:
    # Python 3.13 changed Path.glob to skip symlinked subdirs by default; this
    # would silently zero-index symlink-farm vault layouts (issue #508).
    real = tmp_path / "real"
    real.mkdir()
    (real / "linked.md").write_text("# Linked\nBody.\n")

    vault = tmp_path / "vault"
    vault.mkdir()
    try:
        (vault / "via_symlink").symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation not supported here: {exc}")

    paths = {n.path for n in scan_directory(vault)}
    assert "via_symlink/linked.md" in paths


@pytest.mark.medium
def test_scan_directory_non_default_glob_uses_raw_glob(tmp_path: Path) -> None:
    """A non-default glob_pattern falls back to the raw glob, not the walker.

    The pruning walker only serves the default ``**/*.md`` pattern; any other
    pattern must keep the plain ``source_dir.glob`` so its semantics are
    unchanged. Here a ``*.md`` (single-level) pattern must yield only the
    top-level file, not the nested one a recursive walk would find.
    """
    (tmp_path / "top.md").write_text("# top\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "deep.md").write_text("# deep\n", encoding="utf-8")

    paths = {n.path for n in scan_directory(tmp_path, glob_pattern="*.md")}

    assert paths == {"top.md"}


@pytest.mark.medium
def test_required_frontmatter_filters(fixtures_path: Path) -> None:
    """scan_directory excludes documents missing required frontmatter fields.

    Requiring both 'title' and 'cluster' should match only full_frontmatter.md,
    since it is the only fixture that contains a 'cluster' field.
    """
    notes = list(
        scan_directory(fixtures_path, required_frontmatter=["title", "cluster"])
    )

    assert [n.path for n in notes] == ["full_frontmatter.md"]


@pytest.mark.medium
def test_exclude_patterns(fixtures_path: Path) -> None:
    """scan_directory excludes files whose relative path matches exclude_patterns.

    Using patterns 'subfolder/*' and 'subfolder/**/*' excludes both direct
    children and deeper descendants of subfolder/.
    """
    notes = scan_directory(
        fixtures_path, exclude_patterns=["subfolder/*", "subfolder/**/*"]
    )
    paths = {n.path for n in notes}

    assert "subfolder/nested.md" not in paths
    assert "subfolder/deep/doc.md" not in paths
    # Root-level documents are unaffected.
    assert "simple.md" in paths


# ---------------------------------------------------------------------------
# The file wrapper
# ---------------------------------------------------------------------------


@pytest.mark.medium
def test_parse_note_reads_the_file_under_its_vault_relative_path(
    tmp_path: Path,
) -> None:
    """parse_note hands the file's bytes, mtime and relative path to the parser."""
    target = tmp_path / "sub" / "deep" / "doc.md"
    target.parent.mkdir(parents=True)
    raw = b"\xef\xbb\xbfbody without a heading\n"
    target.write_bytes(raw)
    mtime = 1_700_000_000.5
    os.utime(target, (mtime, mtime))

    note = parse_note(target, tmp_path, title_field="name")

    assert note.path == "sub/deep/doc.md"
    assert note.modified_at == mtime
    assert note.content_hash == hashlib.sha256(raw).hexdigest()
    assert note.title == "doc"


# ---------------------------------------------------------------------------
# Frontmatter and title resolution
# ---------------------------------------------------------------------------


@pytest.mark.small
def test_parse_note_with_frontmatter() -> None:
    """Frontmatter fields are read and the title derives from them."""
    note = _parse(FULL_FRONTMATTER, "full_frontmatter.md")

    assert note.title == "Full Frontmatter Note"
    assert note.frontmatter["cluster"] == "fiction"
    assert note.frontmatter["author"] == "Test Author"
    assert note.frontmatter["topics"] == ["horror", "gothic"]
    assert "dark" in note.frontmatter["tags"]
    assert len(note.chunks) >= 1


@pytest.mark.small
def test_parse_note_without_frontmatter() -> None:
    """A note with no YAML block has an empty frontmatter dict."""
    note = _parse("A document with no YAML frontmatter at all.\n")

    assert note.frontmatter == {}


@pytest.mark.small
def test_parse_note_minimal_frontmatter() -> None:
    """A frontmatter block with only a title field parses to that field."""
    note = _parse("---\ntitle: Minimal Note\n---\n\nJust a title.\n")

    assert note.title == "Minimal Note"
    assert list(note.frontmatter.keys()) == ["title"]


@pytest.mark.small
def test_title_from_h1() -> None:
    """When there is no frontmatter title, the first H1 heading becomes the title."""
    note = _parse(SIMPLE, "simple.md")

    assert note.title == "Simple Document"
    assert note.frontmatter == {}


@pytest.mark.small
def test_title_from_filename() -> None:
    """With no frontmatter title and no H1, the path's stem is the title."""
    note = _parse("Just plain markdown content.\n", "sub/no_frontmatter.md")

    assert note.title == "no_frontmatter"


# ---------------------------------------------------------------------------
# HeadingChunker
# ---------------------------------------------------------------------------


@pytest.mark.small
def test_heading_chunker_splits_on_h1_h2() -> None:
    """HeadingChunker splits at H1 and H2 boundaries.

    short_doc_lines=0 disables the short-document bypass so the 7-line
    document is actually split.
    """
    note = _parse(SIMPLE, "simple.md", HeadingChunker(short_doc_lines=0))

    assert [(c.heading, c.heading_level) for c in note.chunks] == [
        ("Simple Document", 1),
        ("Section Two", 2),
    ]


@pytest.mark.small
def test_heading_chunker_deep_headings() -> None:
    """HeadingChunker only splits on H1/H2; H3 and H4 do not create new chunks."""
    note = _parse(DEEP_HEADINGS, "deep_headings.md", HeadingChunker(short_doc_lines=0))

    assert [c.heading_level for c in note.chunks] == [1, 2]
    # H3/H4 content must appear inside the H2 chunk, not as a separate chunk.
    assert "### Heading 3" in note.chunks[1].content
    assert "#### Heading 4" in note.chunks[1].content


@pytest.mark.small
def test_heading_chunker_short_doc_bypass() -> None:
    """HeadingChunker returns a single chunk for documents under short_doc_lines."""
    # SIMPLE has 7 lines, well under the default 30-line threshold.
    note = _parse(SIMPLE, "simple.md", HeadingChunker())

    assert len(note.chunks) == 1
    assert note.chunks[0].heading is None
    assert note.chunks[0].heading_level == 0


# ---------------------------------------------------------------------------
# WholeDocumentChunker
# ---------------------------------------------------------------------------


@pytest.mark.small
def test_whole_document_chunker() -> None:
    """WholeDocumentChunker always returns exactly one chunk for any document."""
    note = _parse(FULL_FRONTMATTER, "full_frontmatter.md", WholeDocumentChunker())

    assert len(note.chunks) == 1
    chunk = note.chunks[0]
    assert chunk.heading is None
    assert chunk.heading_level == 0
    assert "Full Frontmatter Note" in chunk.content


# ---------------------------------------------------------------------------
# Decoding, hashing, Unicode
# ---------------------------------------------------------------------------


@pytest.mark.small
def test_parse_note_invalid_utf8_raises() -> None:
    """Bytes that are not UTF-8 raise UnicodeDecodeError."""
    with pytest.raises(UnicodeDecodeError):
        _parse(b"Valid start\n\xff\xfe\x80 invalid\n")


@pytest.mark.small
def test_content_hash_is_sha256() -> None:
    """content_hash is the SHA-256 hex digest of the raw bytes (64 chars)."""
    raw = SIMPLE.encode("utf-8")

    note = _parse(raw, "simple.md")

    assert note.content_hash == hashlib.sha256(raw).hexdigest()


@pytest.mark.small
def test_unicode_content() -> None:
    """Unicode content (Japanese, accented, emoji) is preserved."""
    note = _parse(
        "---\ntitle: ユニコード文書\n---\n\n# 日本語テスト\n\n## Ñoño Español\n\n"
        "## Emoji Section 🎉\n",
        "unicode.md",
    )

    assert note.title == "ユニコード文書"
    full_content = " ".join(c.content for c in note.chunks)
    assert "日本語テスト" in full_content
    assert "Ñoño" in full_content
    assert "🎉" in full_content


# ---------------------------------------------------------------------------
# Chunk start lines
# ---------------------------------------------------------------------------


@pytest.mark.small
def test_chunk_start_lines() -> None:
    """The H1 chunk starts at line 0 and the H2 chunk at a later line."""
    note = _parse(SIMPLE, "simple.md", HeadingChunker(short_doc_lines=0))

    assert note.chunks[0].start_line == 0
    assert note.chunks[1].start_line > 0


# ---------------------------------------------------------------------------
# Protocol conformance
# ---------------------------------------------------------------------------


@pytest.mark.small
def test_chunk_strategy_protocol() -> None:
    """HeadingChunker and WholeDocumentChunker satisfy the ChunkStrategy Protocol."""
    assert isinstance(HeadingChunker(), ChunkStrategy)
    assert isinstance(WholeDocumentChunker(), ChunkStrategy)


@pytest.mark.small
def test_chunk_strategy_protocol_custom() -> None:
    """A custom class with a matching chunk() signature satisfies ChunkStrategy."""

    class MyChunker:
        def chunk(self, content: str, _metadata: dict[str, Any]) -> list[Chunk]:
            return [Chunk(heading=None, heading_level=0, content=content, start_line=0)]

    assert isinstance(MyChunker(), ChunkStrategy)


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


@pytest.mark.small
def test_empty_file() -> None:
    """Zero bytes parse without raising, titled by the path's stem."""
    note = _parse(b"", "empty.md")

    assert note.title == "empty"
    assert note.frontmatter == {}
    assert len(note.chunks) == 1


@pytest.mark.small
@pytest.mark.parametrize(
    ("raw", "title", "reason"),
    [
        pytest.param(
            "---\n- a\n\n**Recall** the plan [[B]]\n---\n[[C]] end\n",
            "n",
            "line 4: ",
            id="prose between rules",
        ),
        pytest.param(
            "---\ntitle: a: b\ntags: [x]\n---\n[[B]]\n# H\n[[C]]\n",
            "H",
            "line 2: ",
            id="typing error",
        ),
        pytest.param(
            '{\n"title": [[B]]\n}\n[[C]]\n', "n", "Expecting", id="broken JSON"
        ),
    ],
)
def test_a_note_whose_block_does_not_parse_is_text_throughout(
    raw: str, title: str, reason: str
) -> None:
    """#3225: block included, with no properties and the parser's reason."""
    note = parse_note_content(
        raw.encode(), "n.md", 1.0, WholeDocumentChunker(), title_field="title"
    )
    assert [chunk.content for chunk in note.chunks] == [raw.strip()]
    assert (note.frontmatter, note.title) == ({}, title)
    assert [link.raw_target for link in note.links] == ["B", "C"]
    assert (note.content_chars, note.citations) == (len(raw.strip()), [])
    assert note.frontmatter_error is not None
    assert note.frontmatter_error.startswith(reason)


@pytest.mark.small
def test_unread_frontmatter_with_footnotes_has_no_citations() -> None:
    """A citation needs a declared source, and no property could be read."""
    raw = b"---\nsources: a: b\n---\nText[^1].\n\n[^1]: note\n"
    assert parse_note_content(raw, "n.md", 1.0).citations == []


# ---------------------------------------------------------------------------
# HeadingChunker preamble (content before first heading)
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestHeadingChunkerPreamble:
    def test_preamble_before_first_heading_is_its_own_chunk(self) -> None:
        """Text before the first H1/H2 becomes a preamble chunk with heading=None."""
        # Build a document long enough to avoid the short-doc bypass (>30 lines).
        intro_lines = ["Introductory text — no heading yet.\n"] * 5
        padding = [f"More intro line {i}.\n" for i in range(30)]
        heading_section = [
            "# First Section\n",
            "Section body content.\n",
            "More section content.\n",
        ]
        content = "".join(intro_lines + padding + heading_section)

        note = _parse(content, "with_preamble.md", HeadingChunker(short_doc_lines=0))

        # There must be at least two chunks: a preamble and the first section.
        assert len(note.chunks) >= 2

        preamble = note.chunks[0]
        assert preamble.heading is None
        assert preamble.heading_level == 0
        assert "Introductory text" in preamble.content

        section = note.chunks[1]
        assert section.heading == "First Section"
        assert section.heading_level == 1

    def test_no_preamble_when_heading_is_first_line(self) -> None:
        """When the document starts immediately with a heading, no preamble chunk."""
        # 35+ lines starting directly with a heading.
        lines = ["# Opening Heading\n"]
        lines += [f"body line {i}\n" for i in range(35)]
        content = "".join(lines)

        note = _parse(content, "heading_first.md", HeadingChunker(short_doc_lines=0))

        # All chunks must have a non-None heading (no preamble).
        assert all(c.heading is not None for c in note.chunks)


# ---------------------------------------------------------------------------
# HeadingChunker empty section body skipped
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestHeadingChunkerEmptySection:
    def test_empty_body_section_not_in_chunks(self) -> None:
        """A heading immediately followed by the next heading (no body) is skipped."""
        # Three headings; the first has no body content.
        lines = ["# Ghost Heading\n"]  # line 0 — empty body
        lines += ["## Real Section\n"]  # line 1
        lines += [f"Real content line {i}.\n" for i in range(35)]

        content = "".join(lines)
        note = _parse(content, "empty_section.md", HeadingChunker(short_doc_lines=0))

        headings = [c.heading for c in note.chunks]
        # "Ghost Heading" had no body — it must not appear as a chunk.
        assert "Ghost Heading" not in headings
        # "Real Section" has body content — it must appear.
        assert "Real Section" in headings

    def test_multiple_consecutive_empty_sections_skipped(self) -> None:
        """Multiple consecutive heading-only sections are all skipped."""
        lines = [
            "# Empty A\n",
            "# Empty B\n",
            "# Empty C\n",
            "## Content Section\n",
        ]
        lines += [f"content {i}\n" for i in range(35)]

        content = "".join(lines)
        note = _parse(content, "multi_empty.md", HeadingChunker(short_doc_lines=0))

        headings = [c.heading for c in note.chunks]
        assert "Empty A" not in headings
        assert "Empty B" not in headings
        assert "Empty C" not in headings
        assert "Content Section" in headings


# ---------------------------------------------------------------------------
# HeadingChunker char-budget cap (#649)
# ---------------------------------------------------------------------------


def _within_budget(content: str, *, words: int, chars: int) -> bool:
    """Return whether *content* fits the chunker's word and character caps."""
    return len(content.split()) <= words and len(content) <= chars


@pytest.mark.small
def test_char_cap_splits_token_dense_chunk_under_word_cap() -> None:
    """A chunk under the word cap but over the char cap is split."""
    dense = " ".join("x" * 40 for _ in range(300))  # 300 words, ~12k chars
    doc = f"# Title\n\n{dense}\n"
    chunks = HeadingChunker(max_chunk_words=400, max_chunk_chars=8000).chunk(doc, {})
    assert len(chunks) >= 2
    assert all(len(c.content) <= 8000 for c in chunks)


@pytest.mark.small
def test_char_cap_none_preserves_word_only_behaviour() -> None:
    """No char cap means a chunk under the word cap stays a single chunk."""
    dense = " ".join("x" * 40 for _ in range(300))
    doc = f"# Title\n\n{dense}\n"
    chunks = HeadingChunker(max_chunk_words=400, max_chunk_chars=None).chunk(doc, {})
    assert len(chunks) == 1


@pytest.mark.small
def test_normal_prose_unaffected_by_generous_char_cap() -> None:
    """A generous char cap does not split normal prose under it."""
    body = "\n\n".join("word " * 50 for _ in range(3))
    doc = f"# Title\n\n{body}\n"
    assert (
        len(HeadingChunker(max_chunk_words=400, max_chunk_chars=22000).chunk(doc, {}))
        == 1
    )


@pytest.mark.small
def test_char_cap_invariant_and_metadata_preserved_on_mixed_doc() -> None:
    """Every fragment satisfies the char budget and keeps heading/start_line.

    Mixes a heading section, a token-dense paragraph well over the char cap,
    and a giant heading-less table-like block. Every emitted chunk must stay
    within both caps, and each fragment must carry the parent section's ``heading`` plus a
    monotone, in-range ``start_line``.
    """
    dense_para = " ".join("x" * 30 for _ in range(200))  # ~6k chars, 200 words
    table_block = "\n".join(
        "| " + " | ".join("y" * 20 for _ in range(8)) + " |" for _ in range(40)
    )
    doc = (
        "# Heading One\n\n"
        f"{dense_para}\n\n"
        "## Heading Two\n\n"
        f"{table_block}\n\n"
        "Closing prose paragraph with a few words.\n"
    )
    chunker = HeadingChunker(max_chunk_words=400, max_chunk_chars=3000)
    total_lines = len(doc.splitlines(keepends=True))
    chunks = chunker.chunk(doc, {})

    assert len(chunks) >= 3
    for c in chunks:
        # Invariant: no emitted chunk exceeds either budget (the only allowed
        # exception is a single unsplittable token longer than the cap, which
        # this fixture does not contain).
        assert _within_budget(c.content, words=400, chars=3000)
        assert 0 <= c.start_line < total_lines
        # Every fragment keeps a heading attribution (None only for a true
        # preamble; this doc has none before its first heading).
        assert c.heading in {"Heading One", "Heading Two"}


@pytest.mark.small
def test_unsplittable_token_emitted_intact_over_budget() -> None:
    """The one allowed invariant exception: a single whitespace-free token
    longer than max_chunk_chars is emitted alone and intact (not corrupted by
    mid-string splitting), while every other chunk stays within budget."""
    giant = "z" * 5000  # one token, no split points, > the 1000-char cap
    doc = f"# Title\n\nsmall intro paragraph.\n\n{giant}\n"
    chunker = HeadingChunker(max_chunk_words=400, max_chunk_chars=1000)
    chunks = chunker.chunk(doc, {})

    # The giant token survives intact as exactly one chunk's content.
    assert any(c.content == giant for c in chunks)
    # Every other chunk respects the budget; only the giant token may exceed.
    for c in chunks:
        assert c.content == giant or _within_budget(c.content, words=400, chars=1000)


# ---------------------------------------------------------------------------
# UTF-8 BOM normalization (#673)
# ---------------------------------------------------------------------------


@pytest.mark.small
def test_parse_note_strips_bom_so_frontmatter_parses() -> None:
    """A UTF-8 BOM before the frontmatter fence must not prevent parsing (#673)."""
    note = _parse(b"\xef\xbb\xbf---\ntitle: BOM Note\ntags: [x]\n---\n\n# Body\n")

    # BOM must not swallow the frontmatter — title and tags must be parsed.
    assert note.frontmatter.get("title") == "BOM Note"
    assert note.frontmatter.get("tags") == ["x"]
    # The YAML block must not appear in any body chunk.
    all_body = "".join(c.content for c in note.chunks)
    assert "title:" not in all_body


# ---------------------------------------------------------------------------
# Section extraction helpers (#741)
# ---------------------------------------------------------------------------


@pytest.mark.small
class TestExtractSection:
    def test_spans_subsections_until_next_same_level(self) -> None:
        """A section's span includes its sub-sections and stops at the next
        heading of the same or higher level."""
        text = (
            "# Title\n"
            "## Parent\n"
            "parent preamble.\n"
            "### Child\n"
            "child body.\n"
            "## Sibling\n"
            "sibling body.\n"
        )
        out = extract_section(text, "Parent")
        assert out is not None
        assert "parent preamble." in out
        assert "child body." in out
        assert "sibling body." not in out
        # The heading line itself is excluded.
        assert "## Parent" not in out

    def test_last_section_spans_to_end(self) -> None:
        text = "# Title\n## First\nfirst.\n## Last\nlast line one.\nlast line two.\n"
        out = extract_section(text, "Last")
        assert out is not None
        # Spans both lines of the final section, excludes the earlier section.
        # (Frontmatter parsing may drop a trailing newline, so compare loosely.)
        assert out.splitlines() == ["last line one.", "last line two."]

    def test_fenced_hash_line_is_not_a_boundary(self) -> None:
        """A '#'-prefixed line inside a code fence is code, not a heading, for
        extraction and the chunker alike (#2034). Characterises the contract on
        both sides so a change to one cannot silently desync extraction from
        indexing."""
        text = (
            "# Title\n"
            "## Section\n"
            "before fence.\n"
            "```sh\n"
            "# not really a heading\n"
            "```\n"
            "after fence.\n"
            "## Next\nnext body.\n"
        )
        out = extract_section(text, "Section")
        assert out is not None
        assert "before fence." in out
        # The fenced '#' line is code, so the span runs past the fence to the
        # next real heading.
        assert "# not really a heading" in out
        assert "after fence." in out
        assert "next body." not in out
        # The chunker splits at the same lines: no chunk starts at the comment.
        # (The bodiless "# Title" gets no chunk; that is chunking, see #2033.)
        chunks = HeadingChunker(short_doc_lines=0).chunk(text, {})
        assert [c.heading for c in chunks] == ["Section", "Next"]

    def test_empty_section_returns_empty_string_not_none(self) -> None:
        """A present-but-empty section (heading immediately followed by a
        same-or-higher heading) returns "" — distinct from the None that a
        *missing* heading returns. _read_section keys 'not found' on None, so
        this `"" is not None` boundary must hold."""
        text = "# A\n## Empty\n## Next\nnext body.\n"
        assert extract_section(text, "Empty") == ""
        assert extract_section(text, "Missing") is None

    def test_returns_none_for_missing_heading(self) -> None:
        assert extract_section("# A\nbody.\n", "Nope") is None

    def test_returns_none_for_empty_heading(self) -> None:
        assert extract_section("# A\nbody.\n", "   ") is None

    def test_whitespace_normalized_match(self) -> None:
        text = "# Title\n## 1.3.  Reducing deps\nbody content.\n"
        out = extract_section(text, "1.3. Reducing deps")
        assert out is not None
        assert "body content." in out

    def test_strips_frontmatter_before_scanning(self) -> None:
        text = "---\ntitle: Doc\ntags: [x]\n---\n# Title\n## Section\nsection body.\n"
        out = extract_section(text, "Section")
        assert out is not None
        assert "section body." in out
        assert "tags:" not in out

    def test_first_occurrence_when_duplicate(self) -> None:
        text = (
            "# Title\n"
            "## Repeat\nfirst body.\n"
            "## Middle\nmid.\n"
            "## Repeat\nsecond body.\n"
        )
        out = extract_section(text, "Repeat")
        assert out is not None
        assert "first body." in out
        assert "second body." not in out


@pytest.mark.small
class TestListSectionHeadings:
    def test_returns_headings_in_order(self) -> None:
        text = "# A\n## One\nx\n### Deep\ny\n## Two\nz\n"
        assert list_section_headings(text) == ["A", "One", "Deep", "Two"]

    def test_empty_when_no_headings(self) -> None:
        assert list_section_headings("just plain text\nno headings here\n") == []

    def test_strips_frontmatter(self) -> None:
        text = "---\ntitle: Doc\n---\n# Only\nbody\n"
        assert list_section_headings(text) == ["Only"]


@pytest.mark.small
def test_normalize_heading_collapses_whitespace() -> None:
    assert normalize_heading("1.3.   Reducing   deps  ") == "1.3. Reducing deps"
    assert normalize_heading("\tA\nB\t") == "A B"


@pytest.mark.medium
class TestScanDirectoryOnSkip:
    """scan_directory reports surfaced skips through on_skip (#775).

    Which category a file gets is the categoriser's, tested small in
    :class:`TestParseNoteCategorized`; these check what only the walk does.
    """

    def _collect(self, source_dir: Path) -> tuple[list, list]:
        from markdown_vault_core.scanner import scan_directory
        from markdown_vault_core.types import SkippedFile

        skips: list[SkippedFile] = []
        notes = list(
            scan_directory(
                source_dir,
                required_frontmatter=["title"],
                exclude_patterns=["excluded/**"],
                on_skip=skips.append,
            )
        )
        return notes, skips

    def test_reports_encoding_error(self, tmp_path: Path) -> None:
        (tmp_path / "bad.md").write_bytes(b"# Caf\xe9\n")
        _notes, skips = self._collect(tmp_path)
        assert [s.category for s in skips] == ["encoding_error"]
        assert skips[0].path == "bad.md"
        assert skips[0].detail

    def test_not_called_for_excluded(self, tmp_path: Path) -> None:
        (tmp_path / "excluded").mkdir()
        (tmp_path / "excluded" / "bad.md").write_text(
            "---\ntitle: [unclosed\n---\n", encoding="utf-8"
        )
        _notes, skips = self._collect(tmp_path)
        assert skips == []

    def test_omitting_on_skip_preserves_behavior(self, tmp_path: Path) -> None:
        from markdown_vault_core.scanner import scan_directory

        (tmp_path / "good.md").write_text("---\ntitle: ok\n---\nbody", encoding="utf-8")
        (tmp_path / "bad.md").write_text(
            "---\ntitle: [unclosed\n---\n", encoding="utf-8"
        )
        notes = list(scan_directory(tmp_path, required_frontmatter=["title"]))
        assert [n.path for n in notes] == ["good.md"]


# ---------------------------------------------------------------------------
# Configurable title field (curated ranking)
# ---------------------------------------------------------------------------


class TestTitleField:
    """Titles resolve via the configured frontmatter field."""

    @pytest.mark.small
    def test_custom_field_wins_over_title(self) -> None:
        note = _parse(
            "---\nname: Custom Name\ntitle: Standard Title\n---\n# H1 Heading\n",
            title_field="name",
        )
        assert note.title == "Custom Name"

    @pytest.mark.small
    def test_missing_custom_field_falls_back_to_title(self) -> None:
        note = _parse(
            "---\ntitle: Standard Title\n---\n# H1 Heading\n", title_field="name"
        )
        assert note.title == "Standard Title"

    @pytest.mark.small
    def test_falls_back_to_h1_then_stem(self) -> None:
        note = _parse("# From Heading\n\nbody\n", "h1.md", title_field="name")
        assert note.title == "From Heading"

        note = _parse("just a body\n", "bare.md", title_field="name")
        assert note.title == "bare"

    @pytest.mark.small
    def test_non_string_custom_value_is_skipped(self) -> None:
        note = _parse(
            "---\nname: 42\ntitle: Standard Title\n---\nbody\n", title_field="name"
        )
        assert note.title == "Standard Title"

    @pytest.mark.small
    def test_empty_custom_value_is_skipped(self) -> None:
        note = _parse(
            "---\nname: '   '\ntitle: Standard Title\n---\nbody\n", title_field="name"
        )
        assert note.title == "Standard Title"

    @pytest.mark.small
    def test_default_title_field_unchanged(self) -> None:
        note = _parse("---\nname: Custom Name\ntitle: Standard Title\n---\nbody\n")
        assert note.title == "Standard Title"

    @pytest.mark.medium
    def test_scan_directory_passes_title_field_through(self, tmp_path: Path) -> None:
        (tmp_path / "a.md").write_text(
            "---\nname: A Name\ntitle: A Title\n---\nbody\n", encoding="utf-8"
        )
        (tmp_path / "b.md").write_text(
            "---\ntitle: B Title\n---\nbody\n", encoding="utf-8"
        )
        titles = {n.path: n.title for n in scan_directory(tmp_path, title_field="name")}
        assert titles == {"a.md": "A Name", "b.md": "B Title"}


@pytest.mark.small
class TestParseNoteCategorized:
    """The shared parse-and-categorize skip primitive (#762), on the in-memory file layer."""

    @staticmethod
    def _outcome(
        data: bytes | None,
        *,
        refused: bool = False,
        chunk_strategy: ChunkStrategy | None = None,
        required: list[str] | None = None,
    ) -> ParsedNote | CategorizedSkip | None:
        """Categorize ``/vault/f/n.md`` holding *data*; ``None`` leaves it absent."""
        files = MemoryFiles()
        folder = files.root / "f"
        files.make_folders(folder)
        if data is not None:
            files.add(folder / "n.md", data)
        if refused:
            files.refuse(folder)
        return parse_note_categorized(
            folder / "n.md",
            files.root,
            chunk_strategy,
            rel_path="f/n.md",
            required_frontmatter=required,
            files=files,
        )

    def test_a_readable_note_parses_with_its_modification_time(self) -> None:
        outcome = self._outcome(b"---\ntitle: T\n---\nbody\n", required=["title"])
        assert isinstance(outcome, ParsedNote)
        assert (outcome.path, outcome.title) == ("f/n.md", "T")
        assert outcome.modified_at > 0

    def test_missing_frontmatter_carries_the_hash_of_the_bytes_evaluated(
        self,
    ) -> None:
        """The skip reuses the parsed note's hash: no second read.

        Recording the hash of the exact bytes evaluated keeps a file that
        gains valid frontmatter mid-scan from getting stuck in the skip
        state (#888 review).
        """
        data = b"# No frontmatter\n\nbody\n"
        outcome = self._outcome(data, required=["title"])
        assert isinstance(outcome, CategorizedSkip)
        assert outcome.skip.category == "missing_frontmatter"
        assert "title" in outcome.skip.detail
        assert outcome.content_hash == compute_etag(data)

    @pytest.mark.parametrize(
        ("data", "category"),
        [
            pytest.param(b"\xff\xfe\x00\x00 not utf-8", "encoding_error", id="bytes"),
        ],
    )
    def test_a_failed_parse_is_a_skip_without_a_hash(
        self, data: bytes, category: str
    ) -> None:
        outcome = self._outcome(data)
        assert isinstance(outcome, CategorizedSkip)
        assert (outcome.skip.category, outcome.skip.path) == (category, "f/n.md")
        assert outcome.skip.category in SKIP_CATEGORIES
        assert outcome.content_hash is None

    def test_an_unexpected_failure_is_an_internal_error(self) -> None:
        class ExplodingChunker:
            def chunk(self, _content: str, _metadata: dict[str, Any]) -> list[Chunk]:
                raise RuntimeError("chunker exploded")

        outcome = self._outcome(
            b"---\ntitle: ok\n---\nbody", chunk_strategy=ExplodingChunker()
        )
        assert isinstance(outcome, CategorizedSkip)
        assert outcome.skip.category == "internal_error"
        assert "chunker exploded" in outcome.skip.detail

    @pytest.mark.parametrize(
        ("data", "refused"),
        [
            pytest.param(b"x", True, id="refused"),
            pytest.param(None, False, id="vanished"),
        ],
    )
    def test_a_failed_read_records_nothing_so_the_file_retries(
        self, data: bytes | None, refused: bool
    ) -> None:
        # Possibly transient: no skip is recorded, so the next scan retries (#775).
        assert self._outcome(data, refused=refused) is None

    def test_a_note_removed_after_its_read_records_nothing(self) -> None:
        files = MemoryFiles()
        note = files.root / "n.md"
        files.add(note, "---\ntitle: T\n---\nbody\n")
        files.after_read = files.remove_file
        outcome = parse_note_categorized(
            note, files.root, HeadingChunker(), rel_path="n.md", files=files
        )
        assert outcome is None


@pytest.mark.small
class TestParseFrontmatter:
    """#1408: one exception for a block no handler could read."""

    def test_malformed_json_raises_the_normalised_error(self) -> None:

        from markdown_vault_core.scanner import (
            MalformedFrontmatterError,
            parse_frontmatter,
        )

        with pytest.raises(MalformedFrontmatterError) as excinfo:
            parse_frontmatter("{\n  not json,\n}\n# body\n")
        # A subclass of the error every existing guard already names, so the
        # guards keep working and a consumer's `except yaml.YAMLError` does too.
        assert isinstance(excinfo.value, yaml.YAMLError)
        assert isinstance(excinfo.value.__cause__, json.JSONDecodeError)

    @pytest.mark.parametrize(
        ("block", "reason"),
        [
            (
                "---\na: 1\nb: c: d\n---\n",
                "line 3: mapping values are not allowed in this context",
            ),
            (
                "---\nb: [c\nd: e\n---\n",
                "line 3: did not find expected ',' or ']' while parsing a flow "
                "sequence that starts on line 2",
            ),
            (
                "---\n**b** c\n---\n",
                "line 2: did not find expected alphabetic or numeric character "
                "while scanning an alias",
            ),
            (
                "---\na: \x01\n---\n",
                "unacceptable character #x0001: control characters are not allowed "
                'in "<unicode string>", position 4',
            ),
            (
                "{\n not json,\n}\n",
                "Expecting property name enclosed in double quotes: line 2 column 2 "
                "(char 3)",
            ),
            (
                "---\na: !!timestamp b\n---\n",
                "a value does not fit its type tag, such as a !!timestamp that is no "
                "date or an empty !!float",
            ),
            (
                "---\na: !!float ''\n---\n",
                "a value does not fit its type tag, such as a !!timestamp that is no "
                "date or an empty !!float",
            ),
            (
                f"---\na: !!float '{'1:' * 400}1'\n---\n",
                "a value does not fit its type tag, such as a !!timestamp that is no "
                "date or an empty !!float",
            ),
        ],
        ids=[
            "mark",
            "context",
            "same line",
            "no mark",
            "json",
            "timestamp",
            "empty float",
            "huge float",
        ],
    )
    def test_the_reason_is_one_line_that_says_where(
        self, block: str, reason: str
    ) -> None:
        """#3253: an agent repairs the block by it."""

        from markdown_vault_core.scanner import (
            frontmatter_error_reason,
            parse_frontmatter,
        )

        with pytest.raises(yaml.YAMLError) as excinfo:
            parse_frontmatter(block)
        assert frontmatter_error_reason(excinfo.value) == reason

    def test_a_block_nested_too_deeply_has_a_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#3284: how deep the reader gets depends on the machine's stack."""
        from markdown_vault_core.scanner import (
            MalformedFrontmatterError,
            parse_frontmatter,
        )

        def too_deep(*_args: object, **_kwargs: object) -> None:
            raise RecursionError

        monkeypatch.setattr("frontmatter.default_handlers.json.loads", too_deep)

        with pytest.raises(MalformedFrontmatterError, match="nested too deeply"):
            parse_frontmatter('{\n"a": [[1]]\n}\n')

    def test_malformed_yaml_still_raises_the_yaml_error_itself(self) -> None:

        from markdown_vault_core.scanner import parse_frontmatter

        with pytest.raises(yaml.YAMLError):
            parse_frontmatter("---\ntitle: [unclosed\n---\n# body\n")

    def test_well_formed_json_frontmatter_parses(self) -> None:
        from markdown_vault_core.scanner import parse_frontmatter

        post = parse_frontmatter('{\n"title": "T"\n}\n# body\n')
        assert post.metadata == {"title": "T"}

    @pytest.mark.parametrize(
        ("block", "metadata"),
        [
            ("---\ncontent: x\n---", {"content": "x"}),
            ("---\nhandler: x\n---", {"handler": "x"}),
            ("---\n2025: 400\n---", {2025: 400}),
            ('{\n"content": "x"\n}', {"content": "x"}),
        ],
        ids=["content", "handler", "number", "json"],
    )
    def test_any_property_name_is_read(
        self, block: str, metadata: dict[Any, Any]
    ) -> None:
        """#2951: python-frontmatter takes the properties as named arguments."""
        from markdown_vault_core.scanner import parse_frontmatter

        post = parse_frontmatter(f"{block}\nBody\n")
        assert (post.metadata, post.content) == (metadata, "Body")


@pytest.mark.small
class TestContentChars:
    """Body-size measurement backing the enumeration signal (#1039)."""

    def test_excludes_frontmatter(self) -> None:
        """The same body measures the same with or without a frontmatter block."""
        body = "# Title\n\nSome body text.\n"

        bare = _parse(body)
        with_fm = _parse(f"---\ntitle: T\ncluster: fiction\n---\n{body}")

        assert with_fm.content_chars == bare.content_chars
        assert with_fm.content_chars > 0

    def test_tracks_body_length(self) -> None:
        short = "short body"
        long = "a much longer body " * 20

        assert _parse(short).content_chars == len(short)
        assert _parse(long).content_chars == len(long.rstrip())

    def test_is_not_inflated_by_chunk_overlap(self) -> None:
        """Overlap duplicates text across chunks; the count must not follow.

        Summing the stored chunks is the tempting shortcut and is wrong for
        exactly this reason, so the property is pinned rather than assumed.
        """
        body = " ".join(f"word{i}" for i in range(400))

        overlapped = _parse(
            body,
            chunk_strategy=HeadingChunker(
                short_doc_lines=0, max_chunk_words=50, chunk_overlap_words=20
            ),
        )

        unoverlapped = _parse(
            body,
            chunk_strategy=HeadingChunker(
                short_doc_lines=0, max_chunk_words=50, chunk_overlap_words=0
            ),
        )

        assert len(overlapped.chunks) > 1
        summed = sum(len(c.content) for c in overlapped.chunks)
        assert summed > len(body)  # the shortcut would over-count
        assert overlapped.content_chars == len(body)
        assert overlapped.content_chars == unoverlapped.content_chars

    def test_empty_body_is_zero(self) -> None:
        assert _parse("---\ntitle: T\n---\n").content_chars == 0


@pytest.mark.small
class TestStripFrontmatterBlock:
    """The read side of a ``write(body, frontmatter=...)`` round-trip (#1391)."""

    def test_the_opening_block_comes_off_with_its_separator(self) -> None:
        assert strip_frontmatter_block("---\ntitle: Log\n---\n\n# Log\n") == "# Log\n"

    def test_a_file_with_no_block_is_returned_unchanged(self) -> None:
        text = "# Log\n\n## 2026-09-08\n"
        assert strip_frontmatter_block(text) == text

    def test_an_empty_block_is_still_a_block(self) -> None:
        # ``---\n---`` parses to empty metadata, so "carried no keys" does not
        # distinguish it from "carried no block" — the delimiters do.
        assert strip_frontmatter_block("---\n---\n# Log\n") == "# Log\n"

    def test_an_unterminated_block_is_not_frontmatter(self) -> None:
        # How ``frontmatter.parse`` reads it, and so how the indexer does.
        text = "---\ntitle: Log\n# Log\n"
        assert strip_frontmatter_block(text) == text

    def test_only_the_block_that_opens_the_text_comes_off(self) -> None:
        # An identical block further down is body — a log quoting its own
        # frontmatter as a sample keeps it. Deciding otherwise needs a rule
        # about body content, which this function does not have (#1403).
        text = "---\ntitle: Log\n---\n\n---\ntitle: Log\n---\n\n# Log\n"
        assert strip_frontmatter_block(text) == "---\ntitle: Log\n---\n\n# Log\n"

    def test_the_body_is_not_normalised(self) -> None:
        # ``frontmatter.parse`` strips the body at both ends, which silently
        # de-indents a leading code block; this returns the raw remainder.
        body = "    indented code\n\nprose\n\n\n"
        assert strip_frontmatter_block(f"---\ntitle: T\n---\n\n{body}") == body

    @pytest.mark.parametrize(
        "text",
        [
            "\n\n---\ntitle: T\n---\n\n# T\n",
            " ---\ntitle: T\n---\n# T\n",
            "--- \ntitle: T\n---\n# T\n",
            "----\ntitle: T\n----\n# T\n",
        ],
    )
    def test_a_block_not_opened_by_an_exact_first_line_is_body(self, text: str) -> None:
        # OKF 0.3 §4: "The file MUST start with a line that is exactly
        # `---`" (#2452); parse_frontmatter agrees, so nothing stacks.
        assert strip_frontmatter_block(text) == text
        assert parse_frontmatter(text).metadata == {}

    def test_only_an_exact_line_closes_the_block(self) -> None:
        # "The block ends at the next line that is exactly `---`": a
        # `--- ` with a trailing space closes nothing, so the block is open.
        text = "---\ntitle: T\n--- \n# T\n"
        assert parse_frontmatter(text).metadata == {}
        assert strip_frontmatter_block(text) == text

    @pytest.mark.parametrize(
        "text", ["\ufeff---\ntype: N\n---\n# T\n", "---\r\ntype: N\r\n---\r\n# T\r\n"]
    )
    def test_a_bom_and_crlf_line_endings_still_open_a_block(self, text: str) -> None:
        # A leading U+FEFF is an encoding signature, as OKF's own parser,
        # validator and scanner read it (#2452).
        assert parse_frontmatter(text).metadata == {"type": "N"}
        assert strip_frontmatter_block(text).lstrip("\r\n").startswith("# T")


@pytest.mark.medium
def test_an_unreadable_directory_is_reported_not_swallowed(tmp_path: Path) -> None:
    """A walk error reaches the caller instead of passing for a complete scan (#1785)."""
    (tmp_path / "ok.md").write_text("# Ok\n\nbody\n")
    shut = tmp_path / "shut"
    shut.mkdir()
    (shut / "hidden.md").write_text("# Hidden\n\nbody\n")
    shut.chmod(0)
    errors: list[OSError] = []
    try:
        notes = list(scan_directory(tmp_path, on_walk_error=errors.append))
    finally:
        shut.chmod(0o755)
    assert [n.path for n in notes] == ["ok.md"]
    assert len(errors) == 1


@pytest.mark.small
def test_scanner_populates_citations() -> None:
    note = _parse(
        "---\nsources:\n  - id: a\n    resource: urn:s\n---\n[^a]\n", "one.md"
    )
    assert note.citations[0].resource == "urn:s"


# --- a leading block that holds text, not properties (#3071) ---

_A_LIST = "---\n\n- Recall batch 7\n- Do not ship\n\n---\nAgenda follows.\n"
_A_SENTENCE = "---\nDo not ship batch 7.\n---\nAgenda follows.\n"


@pytest.mark.small
@pytest.mark.parametrize("text", [_A_LIST, _A_SENTENCE], ids=["list", "sentence"])
@pytest.mark.parametrize(
    ("bom", "nl"),
    [("", "\n"), ("", "\r\n"), ("\ufeff", "\n")],
    ids=["lf", "crlf", "bom"],
)
def test_text_between_two_rules_is_in_the_body(text: str, bom: str, nl: str) -> None:
    stored = bom + text.replace("\n", nl)

    post = parse_frontmatter(stored)

    assert (post.metadata, post.content) == ({}, text.strip())
    assert strip_frontmatter_block(stored) == stored


@pytest.mark.small
def test_text_between_two_rules_is_indexed() -> None:
    note = parse_note_content(_A_LIST.encode(), "n.md", 0.0)

    assert "Recall batch 7" in "".join(chunk.content for chunk in note.chunks)
    assert note.content_chars == len(_A_LIST.strip())


@pytest.mark.small
@pytest.mark.parametrize("source", ["", "# a comment\n", "Note: x\n"])
def test_a_block_with_a_property_or_no_text_is_frontmatter(source: str) -> None:
    text = f"---\n{source}---\nBody\n"

    assert parse_frontmatter(text).content == "Body"
    assert strip_frontmatter_block(text) == "Body\n"


@pytest.mark.small
@pytest.mark.parametrize(
    "source", ["title: [x", "a: !!timestamp foo"], ids=["syntax", "value"]
)
def test_a_block_that_cannot_be_read_is_still_cut_off(source: str) -> None:
    assert strip_frontmatter_block(f"---\n{source}\n---\nBody\n") == "Body\n"


@pytest.mark.medium  # Hypothesis
@given(
    tag=st.sampled_from(
        [
            "null",
            "bool",
            "int",
            "float",
            "binary",
            "timestamp",
            "omap",
            "pairs",
            "set",
            "str",
            "seq",
            "map",
        ]
    ),
    value=st.text("019abz:.-+_~ []{},", max_size=12),
)
def test_a_tagged_value_is_read_or_refused_as_yaml(tag: str, value: str) -> None:
    """#3284: no other error gets out, whatever PyYAML makes of the value."""
    with contextlib.suppress(yaml.YAMLError):
        parse_frontmatter(f"---\na: !!{tag} {value}\nb: !!{tag} '{value}'\n---\n")


# --- a note's text in its parts ---


@pytest.mark.small
@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("---\na: 1\n---\n\n    code\n", ({"a": 1}, "    code\n", "---\na: 1\n---")),
        ("\ufeff---\r\na: 1\r\n---\r\nB", ({"a": 1}, "B", "---\r\na: 1\r\n---")),
        ('{\n"a": 1\n}\n\nB\n', ({"a": 1}, "B\n", '{\n"a": 1\n}')),
        ("---\n# why\n---\nB\n", ({}, "B\n", "---\n# why\n---")),
        ("---\na: 1\n---", ({"a": 1}, "", "---\na: 1\n---")),
        (_A_LIST, ({}, _A_LIST, "")),
        ("\ufeff\nB\n", ({}, "\nB\n", "")),
        ("---\na: 1\n", ({}, "---\na: 1\n", "")),
    ],
    ids=[
        "properties",
        "mark and crlf",
        "json",
        "comment",
        "no body",
        "list",
        "no block",
        "never closed",
    ],
)
def test_a_note_is_split(text: str, parts: tuple[dict[str, object], str, str]) -> None:
    assert split_note(text) == NoteParts(*parts)


@pytest.mark.small
def test_a_note_with_unread_frontmatter_is_split_and_says_why() -> None:
    assert split_note("---\na: b: c\n---\n\nB\n") == NoteParts(
        frontmatter={},
        body="B\n",
        frontmatter_block="---\na: b: c\n---",
        frontmatter_error="line 2: mapping values are not allowed in this context",
    )
