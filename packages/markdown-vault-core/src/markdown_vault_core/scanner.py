"""File discovery, frontmatter parsing, and chunking for markdown-vault-core.

The link, heading and code-span rules this module implements are checked
against the dated references in ``docs/design/reference/`` (``commonmark-gfm.md``
for the CommonMark and GFM rules, ``obsidian-markdown.md`` for wikilinks,
embeds and Obsidian's resolution). Consult them before changing a regex here;
a rule the reference does not settle is research first, not a guess.
"""

from __future__ import annotations

import errno
import fnmatch
import logging
import os
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

import frontmatter
import yaml
from frontmatter.default_handlers import BaseHandler, YAMLHandler

from markdown_vault_core._vault_files import DISK_FILES
from markdown_vault_core._yaml12 import YAML12_HANDLER
from markdown_vault_core.hashing import compute_etag
from markdown_vault_core.types import (
    Chunk,
    LinkInfo,
    NoteParts,
    ParsedNote,
    SkippedFile,
    TocEntry,
)
from markdown_vault_core.utils.content_kind import (
    effective_attachment_extensions,
    names_attachment,
)
from markdown_vault_core.utils.fs import (
    GLOB_SYMLINK_KWARGS,
    could_be_regular_file,
    iter_markdown_files,
)
from markdown_vault_core.utils.links import (
    _RE_FENCED_CODE,
    _RE_INLINE_CODE,
    decode_markdown_destination,
    is_anchor_destination,
    parse_markdown_destination,
)
from markdown_vault_core.utils.links import (
    FOOTNOTE_LABEL_PREFIX as _FOOTNOTE_LABEL_PREFIX,
)
from markdown_vault_core.utils.links import (
    inline_link_follows as _inline_link_follows,
)
from markdown_vault_core.utils.links import (
    iter_bracket_links as _iter_bracket_links,
)
from markdown_vault_core.utils.links import (
    iter_definition_matches as _iter_definition_matches,
)
from markdown_vault_core.utils.links import (
    iter_inline_links as _iter_inline_links,
)
from markdown_vault_core.utils.links import (
    iter_reference_targets as _iter_reference_targets,
)
from markdown_vault_core.utils.text import decode_utf8

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from pathlib import Path, PurePath

    from markdown_vault_core._vault_files import VaultFiles

logger = logging.getLogger(__name__)

# Threshold below which a document is not split (single chunk).
_SHORT_DOC_LINES = 30


@runtime_checkable
class ChunkStrategy(Protocol):
    """Protocol for document chunking strategies."""

    def chunk(self, content: str, _metadata: dict[str, Any]) -> list[Chunk]:
        """Chunk the markdown body into sections.

        Args:
            content: Markdown body after frontmatter has been stripped.
            _metadata: Parsed frontmatter dict (for context, not modification).
                Underscore prefix marks the parameter as unused-by-default in
                implementations; callers pass it positionally.

        Returns:
            List of Chunk objects.
        """
        ...


class WholeDocumentChunker:
    """Returns the entire document as a single chunk.

    Suitable for short documents or when per-section search is not needed.
    """

    def chunk(self, content: str, _metadata: dict[str, Any]) -> list[Chunk]:
        """Return the document as one chunk.

        Args:
            content: Markdown body after frontmatter has been stripped.
            _metadata: Parsed frontmatter dict (unused by this strategy).

        Returns:
            A list containing exactly one Chunk covering the full document.
        """
        return [
            Chunk(
                heading=None,
                heading_level=0,
                content=content,
                start_line=0,
            )
        ]


class HeadingChunker:
    """Split document on heading boundaries, descending adaptively when chunks
    exceed the configured word and/or character budget.

    Legacy behaviour (both ``max_chunk_words`` and ``max_chunk_chars`` are
    ``None``): split on H1/H2 only — the pre-2026-04 behaviour.  A document
    that contains only H3+ headings and no H1/H2 headings returns a
    **single** ``heading=None`` chunk in legacy mode (same as pre-2026-04).
    With a budget set, after the initial H1/H2 split each chunk that exceeds
    the budget is recursively re-split at the next heading level (H3, then
    H4, …, up to H6) until each chunk fits or no headings of the next level
    exist inside.  In adaptive mode, if H1/H2 yielded nothing the chunker
    descends H3→H6 to find the shallowest heading level present — so a doc
    with only H3 headings is still split at H3 rather than dropped into a
    single chunk.  When heading-based refinement cannot make further
    progress — a leaf section with no deeper headings, a preamble with no
    headings at all, or a short-doc / no-heading document —
    :meth:`_budget_split` falls back to paragraph, line, and word boundaries
    so the invariant ``not _over_budget(chunk.content)`` holds for every
    emitted chunk regardless of source structure (the sole exception being a
    single token longer than ``max_chunk_chars``, which is unsplittable; and,
    when ``chunk_overlap_words`` is greater than zero, an overlapped fragment
    may exceed either budget by up to ``chunk_overlap_words`` words).

    The ``max_chunk_chars`` cap bounds token-dense content — text with a high
    character-per-word ratio that fits ``max_chunk_words`` yet exceeds the
    embedding model's token context; it is derived from the model's context
    length (see :func:`markdown_vault_mcp.config.derive_max_chunk_chars`).

    Short documents (fewer than ``short_doc_lines`` lines) are returned as a
    single chunk when they fit the budget; if they exceed it, the same
    budget fallback applies.

    This is the default chunking strategy.
    """

    def __init__(
        self,
        short_doc_lines: int = _SHORT_DOC_LINES,
        *,
        max_chunk_words: int | None = None,
        max_chunk_chars: int | None = None,
        chunk_overlap_words: int = 0,
    ) -> None:
        """Initialise the chunker.

        Args:
            short_doc_lines: Line count at or below which the document is
                returned as a single chunk rather than split on headings.
            max_chunk_words: Word-count threshold above which a chunk is
                recursively re-split at the next heading level. ``None``
                preserves today's H1/H2-only behaviour.
            max_chunk_chars: Character-count threshold above which a chunk is
                re-split. Bounds token-dense content (many characters per
                word) that fits the word budget yet exceeds the embedding
                model's context. ``None`` disables the char cap; splitting
                then depends on ``max_chunk_words`` alone.
            chunk_overlap_words: Words of overlap prepended to each budget-split
                fragment from the previous fragment of the same section. ``0``
                disables overlap. Never crosses a heading boundary.
        """
        self.short_doc_lines = short_doc_lines
        self.max_chunk_words = max_chunk_words
        self.max_chunk_chars = max_chunk_chars
        self.chunk_overlap_words = chunk_overlap_words

    def _has_budget(self) -> bool:
        """True when either a word budget or a char budget is configured."""
        return self.max_chunk_words is not None or self.max_chunk_chars is not None

    def _over_budget(self, content: str) -> bool:
        """True when content exceeds either the word or the char budget."""
        if (
            self.max_chunk_words is not None
            and len(content.split()) > self.max_chunk_words
        ):
            return True
        return self.max_chunk_chars is not None and len(content) > self.max_chunk_chars

    def chunk(self, content: str, _metadata: dict[str, Any]) -> list[Chunk]:
        """Split content adaptively on heading boundaries.

        Args:
            content: Markdown body after frontmatter has been stripped.
            _metadata: Parsed frontmatter dict (unused).

        Returns:
            List of :class:`~markdown_vault_core.types.Chunk` objects.
        """
        lines = content.splitlines(keepends=True)

        if len(lines) <= self.short_doc_lines:
            single = Chunk(heading=None, heading_level=0, content=content, start_line=0)
            if self._over_budget(content):
                return self._budget_split(single)
            return [single]

        # Try the canonical H1+H2 split first.
        chunks = self._split_at_levels(lines, levels=(1, 2), base_line=0)

        # In adaptive mode, if H1/H2 yielded nothing, descend through H3..H6
        # to find any heading-level present in the doc, so the cap/snippet
        # pipeline still sees per-section chunks.  In legacy mode (no budget
        # configured) we preserve the pre-2026-04 H1/H2-only behaviour: a doc
        # with only deep headings falls through to the single-chunk-no-heading
        # return below.
        deepest_split_level = 2
        if not chunks and self._has_budget():
            for level in (3, 4, 5, 6):
                chunks = self._split_at_levels(lines, levels=(level,), base_line=0)
                if chunks:
                    deepest_split_level = level
                    break

        if not chunks:
            # No headings at all → single chunk with no heading.
            single = Chunk(heading=None, heading_level=0, content=content, start_line=0)
            if self._over_budget(content):
                return self._budget_split(single)
            return [single]

        if self._has_budget():
            chunks = self._refine_oversize(chunks, current_level=deepest_split_level)
        return chunks

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _split_at_levels(
        self,
        lines: list[str],
        *,
        levels: tuple[int, ...],
        base_line: int,
    ) -> list[Chunk]:
        """Split *lines* on any heading whose level is in *levels*.

        ``base_line`` is added to every emitted ``start_line`` so that
        ``start_line`` always refers to the *original* document, not the
        sub-slice passed in during recursion.

        Returns an empty list if the slice contains no matching headings.
        """
        # Walk and record split points (line index in this slice, level, text).
        split_points: list[tuple[int, int, str]] = []
        max_level = max(levels)
        pat = re.compile(rf"^(#{{1,{max_level}}})\s+(.+)$")
        for idx, line in _unfenced_lines(lines):
            m = pat.match(line.rstrip())
            if m:
                level = len(m.group(1))
                if level in levels:
                    split_points.append((idx, level, m.group(2).strip()))

        if not split_points:
            return []

        chunks: list[Chunk] = []

        # Preamble: anything before the first split point.
        first_line = split_points[0][0]
        if first_line > 0:
            preamble = "".join(lines[:first_line])
            if preamble.strip():
                chunks.append(
                    Chunk(
                        heading=None,
                        heading_level=0,
                        content=preamble,
                        start_line=base_line,
                    )
                )

        for i, (line_idx, level, heading_text) in enumerate(split_points):
            content_start = line_idx + 1
            content_end = (
                split_points[i + 1][0] if i + 1 < len(split_points) else len(lines)
            )
            section_content = "".join(lines[content_start:content_end])
            if not section_content.strip():
                continue
            chunks.append(
                Chunk(
                    heading=heading_text,
                    heading_level=level,
                    content=section_content,
                    start_line=base_line + line_idx,
                )
            )
        return chunks

    def _refine_oversize(
        self, chunks: list[Chunk], *, current_level: int
    ) -> list[Chunk]:
        """Recursively re-split chunks that exceed the configured budget.

        ``current_level`` is the deepest heading level already used as a
        split point. Refinement attempts ``current_level + 1`` next; if no
        deeper headings exist inside an oversize chunk (or we have already
        reached H6), :meth:`_budget_split` fragments it on paragraph and
        word boundaries so the invariant ``not _over_budget(chunk.content)``
        holds for every emitted chunk — including preamble chunks with no
        heading at all. See the class docstring for the two exceptions to
        this invariant, including the ``chunk_overlap_words`` case.
        """
        assert self._has_budget()  # guarded by caller
        out: list[Chunk] = []
        for chunk in chunks:
            if not self._over_budget(chunk.content):
                out.append(chunk)
                continue

            if chunk.heading is not None and current_level < 6:
                next_level = current_level + 1
                sub_chunks = self._split_at_levels(
                    chunk.content.splitlines(keepends=True),
                    levels=(next_level,),
                    base_line=chunk.start_line + 1,
                )
                if sub_chunks:
                    # The first sub-chunk may be the preamble of the parent
                    # section (text between the parent's heading and the
                    # first sub-heading).  ``_split_at_levels`` assigns it
                    # ``heading=None``; promote it to inherit the parent's
                    # heading so the inter-heading text stays attributed
                    # to the parent rather than appearing orphaned.
                    if sub_chunks[0].heading is None:
                        sub_chunks[0].heading = chunk.heading
                        sub_chunks[0].heading_level = chunk.heading_level
                    out.extend(
                        self._refine_oversize(sub_chunks, current_level=next_level)
                    )
                    continue

            out.extend(self._budget_split(chunk))
        return out

    def _budget_split(self, chunk: Chunk) -> list[Chunk]:
        """Split *chunk* on paragraph, line, and word boundaries until each
        fragment fits within the configured word **and** char budgets, then
        applies ``chunk_overlap_words`` overlap via :meth:`_apply_overlap`,
        which may push a returned fragment over either budget by up to that
        many words.

        Used as the last-resort splitter when no deeper heading is available
        (e.g. an H6 section longer than the budget, or a preamble with no
        internal structure).  Preserves the parent chunk's ``heading`` and
        ``heading_level`` on every fragment; ``start_line`` is the parent's
        ``start_line`` offset by the paragraph or line offset within the
        parent content.

        Splitting hierarchy (each level used only when the previous level
        cannot keep the budget):
        1. Paragraph boundaries — multiple paragraphs bin-pack into a
           single chunk when their combined word/char counts fit the
           budget, preserving inter-paragraph blank lines.
        2. Line boundaries inside an oversize paragraph — lines bin-pack
           the same way, so tables, lists, code blocks, and other
           line-structured content keep their layout.
        3. Word boundaries inside an oversize single line — last resort
           for a pathological single line longer than the whole budget;
           collapses internal whitespace and loses line structure (but
           the alternative is silent truncation by the embedding model).

        Args:
            chunk: A chunk whose word or char count exceeds the budget.

        Returns:
            One or more chunks. Each fits the word and char budgets from the
            bin-packing phase; after ``chunk_overlap_words`` overlap is applied
            a fragment may exceed either budget by up to that many words.
            Returns ``[chunk]`` unchanged when the content is whitespace-only
            (no paragraphs to split on).
        """
        assert self._has_budget()  # guarded by caller
        word_budget = self.max_chunk_words
        char_budget = self.max_chunk_chars

        def _over(words: int, chars: int) -> bool:
            return (word_budget is not None and words > word_budget) or (
                char_budget is not None and chars > char_budget
            )

        # Group consecutive non-blank lines into paragraphs and record each
        # paragraph's line offset within the chunk so fragments can carry
        # accurate ``start_line`` values.
        raw_lines = chunk.content.splitlines(keepends=True)
        paragraphs: list[tuple[int, list[str]]] = []
        cur_offset: int | None = None
        cur_lines: list[str] = []
        for idx, line in enumerate(raw_lines):
            if line.strip():
                if cur_offset is None:
                    cur_offset = idx
                cur_lines.append(line)
            elif cur_lines:
                assert cur_offset is not None
                paragraphs.append((cur_offset, cur_lines))
                cur_lines = []
                cur_offset = None
        if cur_lines:
            assert cur_offset is not None
            paragraphs.append((cur_offset, cur_lines))

        if not paragraphs:
            return [chunk]

        out: list[Chunk] = []
        pending_offset: int | None = None
        pending_lines: list[str] = []
        pending_words = 0
        pending_chars = 0

        def make_chunk(content: str, offset: int) -> Chunk:
            return Chunk(
                heading=chunk.heading,
                heading_level=chunk.heading_level,
                content=content,
                start_line=chunk.start_line + offset,
            )

        def emit() -> None:
            nonlocal pending_offset, pending_lines, pending_words, pending_chars
            if not pending_lines:
                return
            assert pending_offset is not None
            out.append(make_chunk("".join(pending_lines), pending_offset))
            pending_offset = None
            pending_lines = []
            pending_words = 0
            pending_chars = 0

        for offset, lines in paragraphs:
            words_in_para = sum(len(line.split()) for line in lines)
            chars_in_para = sum(len(line) for line in lines)

            if _over(words_in_para, chars_in_para):
                # Single paragraph exceeds a budget — flush, then bin-pack
                # its lines.  This preserves line-structured content
                # (tables, lists, code blocks) within an oversize paragraph
                # rather than flattening it via word-split.
                emit()
                self._budget_split_lines(
                    lines, offset, word_budget, char_budget, out, make_chunk
                )
                continue

            # +1 char accounts for the blank-line separator restored below
            # when this paragraph joins an existing pending group.
            sep_chars = 1 if pending_offset is not None else 0
            if _over(
                pending_words + words_in_para,
                pending_chars + sep_chars + chars_in_para,
            ):
                emit()
            if pending_offset is None:
                pending_offset = offset
            else:
                # Restore the blank-line separator that paragraph collection
                # stripped, so accumulated paragraphs stay valid markdown.
                pending_lines.append("\n")
                pending_chars += 1
            pending_lines.extend(lines)
            pending_words += words_in_para
            pending_chars += chars_in_para

        emit()
        return self._apply_overlap(out)

    def _apply_overlap(self, fragments: list[Chunk]) -> list[Chunk]:
        """Prepend each fragment's trailing words to the next (same section).

        Applied only to the budget-split fragments of one leaf section, so
        overlap never crosses a heading or heading-refined boundary. Words come
        from the original previous fragment (no accumulation); start_line is
        preserved (overlap is duplicated retrieval context, not new source).
        """
        n = self.chunk_overlap_words
        if n <= 0 or len(fragments) < 2:
            return fragments
        out: list[Chunk] = [fragments[0]]
        for i in range(1, len(fragments)):
            overlap = " ".join(fragments[i - 1].content.split()[-n:])
            cur = fragments[i]
            content = f"{overlap}\n\n{cur.content}" if overlap else cur.content
            out.append(
                Chunk(
                    heading=cur.heading,
                    heading_level=cur.heading_level,
                    content=content,
                    start_line=cur.start_line,
                )
            )
        return out

    def _budget_split_lines(
        self,
        lines: list[str],
        paragraph_offset: int,
        word_budget: int | None,
        char_budget: int | None,
        out: list[Chunk],
        make_chunk: Any,
    ) -> None:
        """Bin-pack the lines of a single oversize paragraph within budget.

        Each line keeps its trailing newline (``splitlines(keepends=True)``
        from the caller) so concatenation preserves the original layout —
        tables stay tabular, lists stay listed, code blocks stay
        line-broken.  Only when an individual line itself exceeds a budget
        do we resort to a word-split on that single line; this final
        fallback collapses internal whitespace but is bounded to
        pathological cases (a single line carrying more words/chars than the
        entire budget).

        Emits chunks via *make_chunk(content, offset)* so the parent
        chunk's ``heading`` / ``heading_level`` / ``start_line`` baseline
        is applied uniformly.

        Args:
            lines: All lines of the oversize paragraph, each with its
                trailing newline preserved.
            paragraph_offset: Line offset of the paragraph within the
                parent chunk's content.
            word_budget: Maximum word count per emitted chunk, or ``None``.
            char_budget: Maximum character count per emitted chunk, or
                ``None``.  At least one budget is non-``None``.
            out: Mutable list to append emitted chunks to.
            make_chunk: Callable ``(content, offset) -> Chunk`` that
                stamps the parent's metadata onto each fragment.
        """

        def _over(words: int, chars: int) -> bool:
            return (word_budget is not None and words > word_budget) or (
                char_budget is not None and chars > char_budget
            )

        line_pending: list[str] = []
        line_pending_words = 0
        line_pending_chars = 0
        line_pending_offset: int | None = None

        def flush_pending() -> None:
            nonlocal line_pending, line_pending_words, line_pending_chars
            nonlocal line_pending_offset
            if not line_pending:
                return
            assert line_pending_offset is not None
            out.append(make_chunk("".join(line_pending), line_pending_offset))
            line_pending = []
            line_pending_words = 0
            line_pending_chars = 0
            line_pending_offset = None

        for li, line in enumerate(lines):
            line_words = len(line.split())
            line_chars = len(line)
            line_offset = paragraph_offset + li

            if _over(line_words, line_chars):
                # Single line over a budget — flush pending, then word-split
                # this one line so each fragment fits BOTH budgets.  Collapses
                # internal whitespace and drops the trailing newline; bounded
                # to pathological cases where one line carries more
                # words/chars than the entire budget would allow.
                flush_pending()
                self._word_split_line(
                    line, line_offset, word_budget, char_budget, out, make_chunk
                )
                continue

            if line_pending and _over(
                line_pending_words + line_words,
                line_pending_chars + line_chars,
            ):
                flush_pending()
            if line_pending_offset is None:
                line_pending_offset = line_offset
            line_pending.append(line)
            line_pending_words += line_words
            line_pending_chars += line_chars

        flush_pending()

    def _word_split_line(
        self,
        line: str,
        line_offset: int,
        word_budget: int | None,
        char_budget: int | None,
        out: list[Chunk],
        make_chunk: Any,
    ) -> None:
        """Word-split a single oversize *line* into budget-fitting fragments.

        Greedily packs whitespace-delimited tokens into space-joined
        fragments, flushing before a token would push the fragment over the
        word or char budget.  A single token longer than the char budget is
        emitted alone (it is unsplittable without breaking the token), so the
        invariant may be violated only by such a pathological token.

        Args:
            line: The single oversize line (its trailing newline is dropped).
            line_offset: ``start_line`` offset for every emitted fragment.
            word_budget: Maximum word count per fragment, or ``None``.
            char_budget: Maximum character count per fragment, or ``None``.
            out: Mutable list to append emitted fragments to.
            make_chunk: Callable ``(content, offset) -> Chunk`` stamping
                parent metadata onto each fragment.
        """

        def _over(words: int, chars: int) -> bool:
            return (word_budget is not None and words > word_budget) or (
                char_budget is not None and chars > char_budget
            )

        def _emit(frag_tokens: list[str]) -> None:
            content = " ".join(frag_tokens)
            if char_budget is not None and len(content) > char_budget:
                # An unsplittable single token over the char budget (the one
                # invariant exception). Diagnostic only — the conservative cap
                # means it may still embed; a true overflow surfaces at embed
                # time as build_embeddings_skip_batch.
                logger.debug(
                    "chunker_unsplittable_token chars=%d budget=%d line_offset=%d",
                    len(content),
                    char_budget,
                    line_offset,
                )
            out.append(make_chunk(content, line_offset))

        tokens = line.split()
        cur: list[str] = []
        cur_words = 0
        cur_chars = 0
        for tok in tokens:
            # Char cost of adding this token: the token plus a joining space
            # when the fragment is non-empty.
            add_chars = len(tok) + (1 if cur else 0)
            if cur and _over(cur_words + 1, cur_chars + add_chars):
                _emit(cur)
                cur = []
                cur_words = 0
                cur_chars = 0
                add_chars = len(tok)
            cur.append(tok)
            cur_words += 1
            cur_chars += add_chars
        if cur:
            _emit(cur)


# ATX heading detection, matching ``HeadingChunker._split_at_levels``: an
# ``#``-run of 1-6 followed by whitespace and text, tested against the
# right-stripped line. Only lines :func:`_unfenced_lines` yields are tested:
# fenced code holds no headings (#2034), in the chunker, the section scan and
# the title alike, so a section's span still matches the chunk boundaries.
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")

# A fence opener (CommonMark §4.5): at most 3 spaces of indentation, then 3+
# backticks or 3+ tildes, then an info string. A closer is the same character,
# at least as long, followed by nothing but spaces or tabs.
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")


def _fence_opener(text: str) -> tuple[str, int] | None:
    """Return the ``(character, length)`` of the fence *text* opens, if any.

    A backtick fence's info string may not contain a backtick (§4.5 Ex. 145):
    such a line is inline code, not a fence.

    Args:
        text: One line without its line ending.

    Returns:
        The fence character and run length, or ``None`` for no opener.
    """
    m = _FENCE_OPEN_RE.match(text)
    if m is None:
        return None
    run, info = m.group(1), m.group(2)
    if run[0] == "`" and "`" in info:
        return None
    return run[0], len(run)


def _closes_fence(text: str, fence: tuple[str, int]) -> bool:
    """True when *text* closes *fence*: same character, at least as long."""
    m = _FENCE_CLOSE_RE.match(text)
    return m is not None and m.group(1)[0] == fence[0] and len(m.group(1)) >= fence[1]


def _unfenced_lines(lines: list[str]) -> Iterator[tuple[int, str]]:
    """Yield ``(index, line)`` for every line outside fenced code (#2034).

    The fence lines themselves are skipped too. An unclosed fence runs to the
    end of *lines*, as CommonMark has it (§4.5 Ex. 127), so nothing after it
    is yielded. Indented code needs no tracking here: a heading line starts at
    column 0, which an indented-code line never does.

    Args:
        lines: Document body lines, line endings kept or not.

    Yields:
        The index and text of each line not inside a fenced code block.
    """
    fence: tuple[str, int] | None = None
    for idx, line in enumerate(lines):
        text = line.rstrip("\r\n")
        if fence is not None:
            if _closes_fence(text, fence):
                fence = None
            continue
        fence = _fence_opener(text)
        if fence is None:
            yield idx, line


def normalize_heading(heading: str) -> str:
    """Collapse internal whitespace runs to single spaces and strip.

    Rendered TOCs and markdown editors normalise whitespace inconsistently
    (single vs double space after a numbered prefix, tabs vs spaces, trailing
    whitespace), so an LLM caller rarely reproduces the on-disk byte sequence.
    Normalising both sides before comparison closes that gap.

    Args:
        heading: Heading string to normalise.

    Returns:
        The heading with whitespace runs collapsed to single spaces, stripped.
    """
    return " ".join(heading.split())


def _scan_headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """Return ``(line_index, level, heading_text)`` for each ATX heading.

    Heading detection mirrors :meth:`HeadingChunker._split_at_levels` so the
    section spans derived here line up with how the document was chunked. A
    ``#`` line inside fenced code is code, not a heading (#2034).

    Args:
        lines: Document body lines (``splitlines(keepends=True)``).

    Returns:
        One tuple per heading, in document order.
    """
    out: list[tuple[int, int, str]] = []
    for idx, line in _unfenced_lines(lines):
        m = _HEADING_RE.match(line.rstrip())
        if m:
            out.append((idx, len(m.group(1)), m.group(2).strip()))
    return out


# ``types-PyYAML`` is a dev dependency, so this base remains visible to strict
# mypy as well as to every package call site that catches ``yaml.YAMLError``.
class MalformedFrontmatterError(yaml.YAMLError):
    """A leading frontmatter block no parser could read (#1408).

    ``python-frontmatter`` picks a handler by the block's opening delimiter
    and lets that handler's own error escape: YAML raises ``yaml.YAMLError``,
    the JSON handler raises ``json.JSONDecodeError``, and a TOML handler —
    registered whenever ``toml`` is importable in the consumer's
    environment — raises ``toml.TomlDecodeError``. Only the first was ever
    guarded, so a ``{``-delimited block that is not valid JSON aborted the
    whole OKF audit and escaped ``DocumentManager.read``.

    Subclassing ``yaml.YAMLError`` is what keeps that from needing a guard
    change per call site: every guard in this package, and any downstream
    consumer's, already names it, and the failure it describes — *this block
    did not parse* — is the same one whatever dialect the block was written
    in. Raised by :func:`parse_frontmatter`; the original error is the
    ``__cause__``.
    """


def frontmatter_handler(text: str) -> BaseHandler | None:
    """The handler for the frontmatter block *text* opens with, if any.

    A block opens on the first line of *text* or not at all. A YAML block's
    first line is exactly ``---`` (OKF 0.3 §4, #2452), read by
    :data:`~markdown_vault_core._yaml12.YAML12_HANDLER`. python-frontmatter
    stripped leading whitespace first and took ``----`` or ``--- `` as a
    delimiter. TOML and JSON blocks keep their own handlers, anchored at the
    first line the same way.

    Args:
        text: Raw markdown text, after any byte order mark.

    Returns:
        The handler, or ``None`` when *text* does not open with a block.
    """
    if YAML12_HANDLER.detect(text):
        return YAML12_HANDLER
    for handler in frontmatter.handlers:
        if not isinstance(handler, YAMLHandler) and handler.detect(text):
            return handler
    return None


@dataclass(frozen=True)
class LeadingBlock:
    """What stands between the two delimiters a note opens with.

    Attributes:
        kind: ``"properties"`` for a mapping; ``"empty"`` for a block with no
            value, so nothing or only comments; ``"text"`` for any other
            value, such as a list or a plain sentence between two horizontal
            rules, which belongs to the note's body (#3071); ``"unreadable"``
            for a block that does not parse.
        source: The text between the delimiters.
        after: The text after the closing delimiter.
    """

    kind: Literal["properties", "empty", "text", "unreadable"]
    source: str
    after: str

    @property
    def holds_only_comments(self) -> bool:
        """Whether the block has no value but does have text, so comments.

        No property says what stands there, so a tool that writes the note
        back from its properties has to keep the block itself (#3071).
        """
        return self.kind == "empty" and bool(self.source.strip())


def leading_block(text: str) -> LeadingBlock | None:
    """Read the delimited block *text* opens with, whatever it holds.

    Only a block of kind ``"text"`` is not frontmatter:
    :func:`parse_frontmatter` and :func:`strip_frontmatter_block` leave it in
    the body. The OKF audit reads it here, because OKF 0.3 §4 asks every such
    block to be a mapping.

    Args:
        text: Raw markdown text.

    Returns:
        The block, or ``None`` when *text* opens with none or never closes it.
    """
    candidate = text.removeprefix("\ufeff")
    handler = frontmatter_handler(candidate)
    if handler is None:
        return None
    try:
        source, after = handler.split(candidate)
    except ValueError:
        # Never closed: frontmatter.parse reads that as no frontmatter too.
        return None
    kind: Literal["properties", "empty", "text", "unreadable"]
    try:
        loaded = handler.load(source)
    except Exception:
        # Any error, not a list of them: a malformed ``!!timestamp`` raises
        # AttributeError. parse_frontmatter reports it to its caller.
        kind = "unreadable"
    else:
        if isinstance(loaded, dict):
            kind = "properties"
        else:
            kind = "empty" if loaded is None else "text"
    return LeadingBlock(kind, source, after)


def parse_frontmatter(text: str) -> frontmatter.Post:
    """Parse *text* as markdown-with-frontmatter, one error for one failure.

    The package's single entry point to ``frontmatter.parse``, so no caller
    has to know which handler will run or which error it raises (#1408).
    A YAML block is read by the YAML 1.2 core schema (OKF 0.3 §4, #2415), so
    a date or timestamp arrives as the string written, not a ``date``. A
    block opens only on the first line (:func:`frontmatter_handler`); one
    leading U+FEFF is an encoding signature, not content, and is skipped
    first, as OKF's own parser does (#2452). A
    YAML failure propagates as the ``yaml.YAMLError`` it already was; every
    other handler's failure is re-raised as :class:`MalformedFrontmatterError`,
    which is one. So is whatever else PyYAML raises for a value that does not
    fit its type tag, such as an ``AttributeError`` for a ``!!timestamp`` that
    is no timestamp (#3253, #3284).

    Args:
        text: Raw markdown text, frontmatter block included.

    Returns:
        The parsed post (metadata plus body). Text with no frontmatter
        yields empty metadata, exactly as ``frontmatter.parse`` does. A
        leading block that holds text, not properties, is part of the body
        (:class:`LeadingBlock`). A property keeps the name the block gives
        it, a number included.

    Raises:
        MalformedFrontmatterError: The block is present but unreadable.
    """
    text = text.removeprefix("\ufeff")
    handler = frontmatter_handler(text)
    if handler is None:
        return _without_frontmatter(text)
    try:
        metadata, content = frontmatter.parse(text, handler=handler)
    except ValueError as exc:
        # yaml.YAMLError is not a ValueError, so it is never caught here.
        raise MalformedFrontmatterError(str(exc)) from exc
    except RecursionError as exc:
        # Neither parser has an error of its own for every depth it gives up at.
        raise MalformedFrontmatterError("the block is nested too deeply") from exc
    except yaml.YAMLError:
        raise
    except Exception as exc:
        # Any error, not a list of them, as in leading_block: PyYAML builds a
        # tagged value without checking it. Its message names its internals,
        # so it stays the cause.
        raise MalformedFrontmatterError(
            "a value does not fit its type tag, such as a !!timestamp that is no "
            "date or an empty !!float"
        ) from exc
    if not metadata:
        # frontmatter.parse drops a list or a sentence without a word (#3071).
        block = leading_block(text)
        if block is not None and block.kind == "text":
            return _without_frontmatter(text)
    return _post(content, metadata, handler)


def frontmatter_error_reason(exc: yaml.YAMLError) -> str:
    """Say on one line what :func:`parse_frontmatter` could not read (#3253).

    Args:
        exc: The error it raised.

    Returns:
        The parser's reason. For YAML it opens with the line of the file the
        parser stopped at, and names the line where the value it was reading
        began when that is an earlier one.
    """
    problem = getattr(exc, "problem", None)
    mark = getattr(exc, "problem_mark", None)
    if not problem or mark is None:
        return " ".join(str(exc).split())
    # A mark counts from 0. The text it counts in starts with the line break
    # after the opening delimiter, so its lines are the file's lines.
    reason = f"line {mark.line + 1}: {problem}"
    if exc_context := getattr(exc, "context", None):
        reason += f" {exc_context}"
        start = getattr(exc, "context_mark", None)
        if start is not None and start.line < mark.line:
            reason += f" that starts on line {start.line + 1}"
    return reason


def _without_frontmatter(text: str) -> frontmatter.Post:
    """What ``frontmatter.parse`` returns for text with no block.

    Built here so that it cannot strip leading blank lines and find a block
    after them (#2452).
    """
    return frontmatter.Post(text.replace("\r\n", "\n").strip())


def _parse_as_indexed(text: str) -> tuple[frontmatter.Post, str | None]:
    """Parse *text* as the index reads it: a block that does not parse is text.

    Args:
        text: Raw markdown text, after any byte order mark.

    Returns:
        The post, and why its block could not be read or ``None``. With a
        reason, the post holds the whole text and no properties (#3225).
    """
    try:
        return parse_frontmatter(text), None
    except yaml.YAMLError as exc:
        return _without_frontmatter(text), frontmatter_error_reason(exc)


def _post(
    content: str,
    metadata: Mapping[str, Any],
    handler: BaseHandler | None = None,
) -> frontmatter.Post:
    """Build a ``Post`` that holds *metadata* whatever its properties are called.

    ``Post(content, **metadata)`` takes each property as a named argument:
    ``content`` and a name that is not a string raise ``TypeError``, and
    ``handler`` is taken for the post's own handler and lost.
    ``frontmatter.loads`` does the same and raises for ``handler`` too (#2951).
    """
    post = frontmatter.Post(content, handler)
    post.metadata = dict(metadata)
    return post


def dump_note(content: str, metadata: Mapping[str, Any]) -> str:
    """Serialize a note whole: *metadata* as a YAML block, then *content*.

    Args:
        content: The note's body, without frontmatter.
        metadata: The frontmatter, written in its own order.

    Returns:
        The note's text, read back by YAML 1.1 and 1.2 readers alike.
    """
    return frontmatter.dumps(
        _post(content, metadata), handler=YAML12_HANDLER, sort_keys=False
    )


def strip_frontmatter_block(text: str) -> str:
    """Return *text* without its leading frontmatter block, body verbatim.

    The counterpart of a ``write(body, frontmatter=...)``: a read-modify-write
    that carries frontmatter across the rewrite must hand the writer the body
    alone, or the serializer stacks a second block above the first (#1391).
    ``NoteContent.content`` — and every other raw file text in this package —
    includes the block, so it has to come off first.

    Detection is :func:`leading_block`'s, so this and
    :func:`parse_frontmatter` agree about *where* the block ends: the same
    handlers, the same first-line anchoring (a block after a blank line, or
    later in the body, is body text), and the same reading of an unterminated
    block, or of one that holds text, as no frontmatter at all. A block that
    does not parse is cut off like any other. Unlike
    :func:`frontmatter.parse` the body is not stripped, so a first line that
    is an indented code block keeps its indentation.

    The newlines separating the block from the body are dropped — they are the
    delimiter's, not the body's, and ``frontmatter.dumps`` re-inserts them on
    the way back. Keeping them would add a blank line per rewrite.

    Args:
        text: Raw markdown file text (frontmatter included).

    Returns:
        The body. *text* unchanged when it opens with no frontmatter block.
    """
    block = leading_block(text)
    if block is None or block.kind == "text":
        return text
    return block.after.lstrip("\n")


def split_note(text: str) -> NoteParts:
    """Split a note's text into its frontmatter and its body.

    It splits where the vault does when it reads and indexes a note: a list or
    a sentence between two ``---`` lines at the top is part of the body, not
    frontmatter. Frontmatter that cannot be read raises nothing; the result
    says why.

    Args:
        text: The text of a note, such as :attr:`NoteContent.content` of a
            whole note. A byte order mark at the start is left out.

    Returns:
        The parts.
    """
    text = text.removeprefix("\ufeff")
    block = leading_block(text)
    if block is None or block.kind == "text":
        return NoteParts(frontmatter={}, body=text)
    post, error = _parse_as_indexed(text)
    return NoteParts(
        frontmatter=post.metadata,
        body=strip_frontmatter_block(text),
        frontmatter_block=text.removesuffix(block.after).strip(),
        frontmatter_error=error,
    )


def _restore_first_indent(text: str, stripped: str) -> str:
    """Give *stripped* back the indentation its first line had in *text*.

    Args:
        text: Raw markdown file text (frontmatter included).
        stripped: The body as python-frontmatter returns it, stripped of
            whitespace at both ends.

    Returns:
        *stripped* with the first non-blank line's leading spaces and tabs
        restored; ``""`` when *stripped* is empty.
    """
    if not stripped:
        return stripped
    verbatim = strip_frontmatter_block(text)
    leading = verbatim[: len(verbatim) - len(verbatim.lstrip())]
    # The spaces and tabs ending the leading whitespace: the first non-blank
    # line's indentation, all CommonMark counts as indentation. Sliced rather
    # than matched: a regex search here is quadratic in a long space run
    # ending in a line break.
    indent = leading[len(leading.rstrip(" \t")) :]
    return indent + stripped


def note_body(text: str, *, unread_as_text: bool = False) -> str:
    """Return a note's body as the index reads it (#2036).

    python-frontmatter strips the body at both ends, which also strips the
    first line's indentation: a note opening with an indented code block lost
    it and its ``#`` line became a heading and the title. This keeps the
    stripped body, so every other note reads byte for byte as before, and
    restores only that indentation (spaces and tabs). Leading blank lines and
    trailing whitespace stay dropped; CommonMark ignores both.

    Args:
        text: Raw markdown file text (frontmatter included).
        unread_as_text: Take a frontmatter block that does not parse for part
            of the body, as the index does (#3225), instead of raising.

    Returns:
        The body, frontmatter removed.

    Raises:
        yaml.YAMLError: The frontmatter block is present but unreadable (see
            :func:`parse_frontmatter`), and *unread_as_text* is not set.
    """
    post = _parse_as_indexed(text)[0] if unread_as_text else parse_frontmatter(text)
    return _restore_first_indent(text, post.content)


def list_section_headings(text: str, *, unread_as_text: bool = False) -> list[str]:
    """Return the document's ATX heading texts in document order.

    Frontmatter is stripped before scanning. Used to build "did you mean"
    suggestions when a section lookup misses.

    Args:
        text: Raw markdown file text (frontmatter included).
        unread_as_text: As :func:`note_body` takes it.

    Returns:
        Heading strings as written (whitespace not normalised), in order.
    """
    body = note_body(text, unread_as_text=unread_as_text)
    return [h for _, _, h in _scan_headings(body.splitlines(keepends=True))]


def extract_section(
    text: str, heading: str, *, unread_as_text: bool = False
) -> str | None:
    """Return the full body of the first section matching *heading*.

    The span runs from just after the matched heading line to the line before
    the next heading at the same or higher level (or end of document). The
    heading line itself is excluded, matching the chunker's section-content
    convention. Matching collapses internal whitespace and is case-sensitive.
    Frontmatter is stripped before scanning.

    Unlike a per-chunk lookup, this reconstructs the whole section regardless of
    how the chunker fragmented it (an over-budget body split on paragraphs, or a
    parent split at its sub-headings), so the complete section is returned (#741).

    Args:
        text: Raw markdown file text (frontmatter included).
        heading: Heading to match (internal whitespace collapsed).
        unread_as_text: As :func:`note_body` takes it.

    Returns:
        The section's body text, or ``None`` when no heading matches.
    """
    norm_query = normalize_heading(heading)
    if not norm_query:
        return None
    body = note_body(text, unread_as_text=unread_as_text)
    lines = body.splitlines(keepends=True)
    headings = _scan_headings(lines)
    for i, (idx, level, htext) in enumerate(headings):
        if normalize_heading(htext) != norm_query:
            continue
        end = len(lines)
        for nxt_idx, nxt_level, _ in headings[i + 1 :]:
            if nxt_level <= level:
                end = nxt_idx
                break
        return "".join(lines[idx + 1 : end])
    return None


def _frontmatter_title(metadata: dict[str, Any], key: str) -> str | None:
    """Return the stripped string value of *key*, or ``None`` when unusable."""
    value = metadata.get(key)
    if isinstance(value, str):
        title = value.strip()
        if title:
            return title
    return None


def _resolve_title(
    metadata: dict[str, Any],
    content: str,
    path: PurePath,
    title_field: str = "title",
) -> str:
    """Resolve the document title using the priority order from the design spec.

    Priority: frontmatter *title_field* → frontmatter ``title`` (only when
    *title_field* is not ``"title"``) → first H1 heading → filename without
    extension. Non-string or empty frontmatter values are skipped.

    Args:
        metadata: Parsed frontmatter dict.
        content: Markdown body (frontmatter stripped).
        path: The note's path, absolute or vault-relative; only its stem is
            read, as the filename fallback.
        title_field: Frontmatter key consulted first for the title.

    Returns:
        Resolved title string.
    """
    # 1. Configured frontmatter title field.
    title = _frontmatter_title(metadata, title_field)
    if title is not None:
        return title

    # 2. Standard ``title`` field, when a custom field was configured.
    if title_field != "title":
        title = _frontmatter_title(metadata, "title")
        if title is not None:
            return title

    # 3. First H1 heading in content, by the same scan as every other
    # heading, so a "# comment" in fenced code is never the title (#2034).
    for _, level, text in _scan_headings(content.splitlines()):
        if level == 1:
            return text

    # 4. Filename without extension.
    return path.stem


# Protocol-relative URLs (``//host/path``) carry no scheme for
# :data:`_RE_URI_SCHEME` to match, so they are named here.
_EXTERNAL_URL_PREFIXES = ("//",)
# A URI scheme, per RFC 3986, anchored at the start of a destination. Two or
# more characters are required before the colon: a single letter is a Windows
# drive (``C:/notes/topic.md``), which is a path and not a scheme (#1335).
# Matching the *shape* rather than an allowlist of four prefixes is what keeps
# ``file:``, ``ftp:``, ``obsidian:`` and ``zotero:`` out of vault-path
# resolution. The known cost: a file name shaped like ``draft:v2.md`` reads
# as a scheme too.
_RE_URI_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]+:")

#: Wikilink: [[path]], [[path|alias]], or [[path\|alias]] (Obsidian
#: table-cell escape). The target excludes a line ending: a name carrying
#: one names no file, and the row it stored was broken by construction
#: (#1334).
#:
#: Split into three pieces read by :func:`_find_wikilink` rather than left
#: as one pattern (#1343). ``\[\[([^\]|\n]+)(?:\|([^\]]+))?\]\]``
#: rescans forward from every ``[[``, so a run of ``[`` that never closes
#: costs O(n²): 16000 of them took about 6 s, and a single such file
#: stalled the whole vault, since indexing runs one write queue.
_RE_WIKILINK_OPEN = re.compile(r"\[\[")
#: A single closing bracket is a literal target character; only a pair
#: closes the link (#1384). Pipes and line endings still end the target.
_RE_WIKILINK_TARGET_END = re.compile(r"\]\]|[|\n]")

# Line shapes at which a paragraph ends, each decidable from the line alone
# (no container state beyond the quote depth read off the line itself). The
# rows come from ``docs/design/reference/commonmark-gfm.md``, "Paragraph
# boundaries the scanner should honour"; which rows are honoured, and the
# departures, are the decision on #1334. The block-quote prefix is stripped
# before a line's shape is read, so ``>>``, ``> ***`` and ``> # h`` are what
# they are inside the quote (Codex on #1348: a blank line inside a quote is
# spelled with the marker). A separator carries no link content and is
# dropped; a heading is a region by itself; a list item, or a line whose
# quote depth grew, opens a region that includes the line, so links written
# on such a line survive (the #1348 regression stated as a requirement).
_RE_LINE_QUOTE_PREFIX = re.compile(r"^(?: {0,3}>[ \t]?)+")
_RE_LINE_SEPARATOR = re.compile(
    r"^(?:"
    r"[ \t]*"  # blank or whitespace-only (§2.1, §4.8); a bare `>` after the strip
    r"| {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})"  # break (§4.1)
    r"| {0,3}(?:=+|-+)[ \t]*"  # setext underline (§4.3)
    r")$"
)
_RE_LINE_ATX_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
# Bullet or ordered item with content. Every ordered marker opens a region,
# not only ``1.`` — §5.2 Ex. 304 makes ``2. text`` after prose continuation
# text, but converted PDFs are numbered lists and a stray ``[`` in one item
# must not pair into the next; the split soft-break link is the known cost.
_RE_LINE_LIST_ITEM = re.compile(r"^ {0,3}(?:[-+*]|\d{1,9}[.)])[ \t]+\S")


# The parenthesised text of a plain-form inline link, up to and including the
# ``)`` that closes it: any character but a control character (tab excepted),
# an escaped character, or a balanced parenthesis group nested up to three
# deep — the depth §6.3's examples reach (Ex. 496-498). The three alternatives
# are mutually exclusive per character, so the match runs in one linear pass
# and unwinds linearly on failure. Spaces are accepted, the recorded departure
# that keeps ``[x](my note.md)`` working; a line ending is a control character
# and ends the match with no link (the #1334 rule).


def _is_external_target(target: str) -> bool:
    """Return whether a raw link destination points outside the vault.

    A destination carrying a URI scheme names a resource somewhere else and is
    not a vault-relative path, however unfamiliar the scheme (#1335).

    Args:
        target: Raw destination string as written in the document.

    Returns:
        ``True`` when *target* is external and should not be resolved as a
        vault path.
    """
    return target.startswith(_EXTERNAL_URL_PREFIXES) or bool(
        _RE_URI_SCHEME.match(target)
    )


def _normalise_line_endings(content: str) -> str:
    """Rewrite CRLF and lone CR line endings as LF.

    CommonMark treats all three spellings as a line ending (§2.1).
    python-frontmatter already rewrites CRLF on the ``parse_note`` path, so
    only a CR-only note and direct callers ever see the other two; doing it
    here once means every pattern below reasons about ``\\n`` alone
    (#1334).

    Args:
        content: Raw markdown body text.

    Returns:
        *content* with every line ending spelled ``\\n``.
    """
    return content.replace("\r\n", "\n").replace("\r", "\n")


_SEPARATOR = "separator"
_HEADING = "heading"
_OPENER = "opener"
_CONTINUATION = "continuation"


def _line_shape(line: str, previous_depth: int) -> tuple[str, int]:
    """Classify one line for :func:`_paragraph_regions`.

    The block-quote prefix is stripped first and its depth counted, so the
    shape rules read the content *inside* the quote. A line opens a region
    when it is a list item or when its quote depth grew — a block quote
    interrupts a paragraph (§5.1), while a line at the same or a shallower
    depth is the paragraph continuing (Ex. 233's lazy continuation).

    Args:
        line: One LF-terminated line, without its ending.
        previous_depth: Quote depth of the line before, ``0`` on the first
            line of the body.

    Returns:
        ``(shape, depth)`` with *shape* one of the four module constants.
    """
    prefix = _RE_LINE_QUOTE_PREFIX.match(line)
    depth = prefix.group(0).count(">") if prefix else 0
    inner = line[prefix.end() :] if prefix else line
    if _RE_LINE_SEPARATOR.match(inner):
        return _SEPARATOR, depth
    if _RE_LINE_ATX_HEADING.match(inner):
        return _HEADING, depth
    if depth > previous_depth or _RE_LINE_LIST_ITEM.match(inner):
        return _OPENER, depth
    return _CONTINUATION, depth


def _paragraph_regions(clean: str) -> Iterator[str]:
    """Split code-stripped, LF-normalised content into paragraph regions.

    A region is the run of lines inside which a link may span a soft break;
    a stray ``[`` in one region cannot pair with a ``](`` in the next. The
    walk reads line shapes only (see :func:`_line_shape`): it tracks no open
    items or fences and no quote state beyond the depth on the line itself,
    so a nested item indented four or more spaces is continuation text and a
    quote line following a lazy continuation line opens a new region.

    Args:
        clean: Body text with code removed and line endings normalised.

    Yields:
        Each region's lines joined with ``\\n``, in document order.
    """
    lines: list[str] = []
    previous_depth = 0
    for line in clean.split("\n"):
        shape, previous_depth = _line_shape(line, previous_depth)
        if shape is _CONTINUATION:
            lines.append(line)
            continue
        if lines:
            yield "\n".join(lines)
            lines = []
        if shape is _HEADING:
            yield line
        elif shape is _OPENER:
            lines.append(line)
    if lines:
        yield "\n".join(lines)


def _strip_fenced_code(content: str) -> str:
    """Remove fenced code blocks from LF-normalised markdown content.

    Fences are block-level, so they go before the body is split into
    paragraph regions; a fence ends the paragraph before it (§4.5), and the
    line its removal leaves behind is blank, which is the right boundary.

    Args:
        content: Body text with line endings normalised.

    Returns:
        *content* with every closed fenced block replaced by nothing.
    """
    return _RE_FENCED_CODE.sub("", content)


def _strip_inline_code(region: str) -> str:
    """Remove inline code spans from one paragraph region.

    Runs *after* the region split, not before: a span that fills a whole
    line (`` `code` `` on its own) would otherwise leave an empty line
    behind, and the walker would read that as a blank line and split the
    paragraph the span sits in (#1334).

    Args:
        region: One paragraph region.

    Returns:
        *region* with every inline code span replaced by nothing.
    """
    return _RE_INLINE_CODE.sub("", region)


def is_out_of_root_target(path: str) -> bool:
    """Tell whether a stored link target lies above the vault root.

    Such a target is what :func:`_link_row_target` keeps for a link whose
    ``..`` climbs past the root (#2416): external for resolution, so never
    a note, an edge or a rename candidate, but kept as a link row so the
    broken-link report lists it.

    Args:
        path: A link row's ``target_path``.

    Returns:
        True when *path* is ``..`` or begins with ``../``.
    """
    return path == ".." or path.startswith("../")


def _resolve_link_path(
    target: str, source_rel: str, *, decode_markdown: bool = False
) -> tuple[str | None, str | None]:
    """Resolve a raw link target to a vault path, or ``None`` if it is external.

    The resolution is :func:`_link_row_target`'s; a target whose ``..``
    segments climb above the vault root is external, as OKF 0.3 §6 defines
    it ("A value that resolves to a location outside the bundle root is
    external"), and resolves to ``None`` rather than to a path inside the
    vault (#2416).

    Args:
        target: Raw target string from the link (may include ``#fragment``).
        source_rel: Relative POSIX path of the source document.
        decode_markdown: Whether *target* is a markdown destination as
            written (see :func:`_link_row_target`).

    Returns:
        A ``(resolved_path, fragment)`` tuple; ``resolved_path`` is ``None``
        when the target lies outside the vault root.
    """
    resolved, fragment = _link_row_target(
        target, source_rel, decode_markdown=decode_markdown
    )
    if is_out_of_root_target(resolved):
        return None, fragment
    return resolved, fragment


def _link_row_target(
    target: str, source_rel: str, *, decode_markdown: bool = False
) -> tuple[str, str | None]:
    """Resolve a raw link target against the source document's directory.

    Splits off any fragment identifier (``#heading``) and resolves the path
    relative to the source document using POSIX semantics. A target whose
    ``..`` segments climb above the vault root keeps the surplus ``..``
    segments in front (``../../x.md`` from ``a/n.md`` gives ``../x.md``):
    that names its location relative to the root, and no indexed note can
    have such a path, so the link row is reported broken (#2416).

    Args:
        target: Raw target string from the link (may include ``#fragment``).
        source_rel: Relative POSIX path of the source document
            (e.g. ``"Journal/2024/today.md"``).
        decode_markdown: Whether *target* is a markdown destination as
            written — pointy brackets, backslash escapes, entities and
            percent-escapes to decode (#1353, #1332). False for wikilinks,
            which Obsidian writes literally.

    Returns:
        A ``(resolved_path, fragment)`` tuple where ``resolved_path`` is the
        root-relative POSIX path with forward slashes, led by ``..`` segments
        when the target lies above the vault root, and ``fragment`` is the
        heading identifier or ``None``.
    """
    # Split fragment BEFORE decoding: an encoded ``%23`` or an escaped
    # ``\#`` is a literal ``#`` in the file name, and decoding first would
    # read it as the fragment marker and truncate the target (#1332, #1353).
    # The ``<…>`` brackets come off first, since they enclose the fragment.
    # A wikilink arrives with its fragment already split off by its
    # extractor, so only a markdown destination is split here.
    fragment: str | None = None
    if decode_markdown:
        # A refused percent-escape leaves that layer as written, so it never
        # invents a resolvable name; the root check below still runs on
        # whatever comes out, so a decoded ``%2E%2E`` that climbs above the
        # root is external like a literal ``..``. See :func:`~markdown_vault_core.utils.links.decode_markdown_destination`.
        parsed = parse_markdown_destination(target)
        target, fragment = parsed.path, parsed.fragment

    if not target:
        # Link with only a fragment — points to the source document itself.
        return source_rel, fragment

    if target.startswith("/"):
        # Vault-root-absolute link (`/guides/note.md` — OKF's recommended
        # style, #969): resolve against the vault root. Joining an absolute
        # path onto a base with pathlib would *replace* the base and keep
        # the leading slash, serializing as an unresolvable `//...` target.
        # removeprefix (not lstrip): exactly one slash marks root-relative;
        # `//`-prefixed targets never reach here (external-URL filter), and
        # this keeps that invariant from silently mattering.
        resolved = PurePosixPath(target.removeprefix("/"))
    else:
        # Resolve relative to the source document's directory.
        resolved = PurePosixPath(source_rel).parent / target

    # Normalise (collapse /../ and /./). A ``..`` with nothing left to pop
    # leaves the vault root: the target is external (OKF 0.3 §6), and
    # dropping the segment instead would land on an unrelated in-vault note,
    # so it is counted and kept in front of what remains.
    above = 0
    normalised: list[str] = []
    for part in resolved.parts:
        if part == "..":
            if normalised:
                normalised.pop()
            else:
                above += 1
        elif part != ".":
            normalised.append(part)

    resolved_str = "/".join([".."] * above + normalised)

    return resolved_str, fragment


def extract_links(
    content: str,
    source_path: str,
    *,
    attachment_extensions: frozenset[str] | None = None,
) -> list[LinkInfo]:
    """Extract all links from a markdown document body.

    Handles three link formats:

    * **Inline markdown**: ``[text](path.md)``
    * **Reference-style**: ``[text][ref]`` with ``[ref]: path.md``
    * **Wikilinks**: ``[[path]]`` or ``[[path|alias]]``

    Links inside fenced code blocks and inline code spans are ignored.
    External destinations are skipped: any URI scheme (``https:``,
    ``mailto:``, ``file:``, ``obsidian:``, and so on, by shape rather than
    by allowlist, #1335) and protocol-relative ``//host`` targets. So are
    same-document anchors in every spelling — ``[text](#heading)``,
    ``[text][ref]`` with a ``#`` target, and ``[[#heading]]``. A target whose
    ``..`` climbs above the vault root is external too (OKF 0.3 §6) but is
    kept, led by ``..``, so it is reported as a broken link (#2416).

    The link graph is notes-only (#1333): a target whose extension is on the
    attachment allowlist names a file the index never holds, so recording
    it produced a link that was broken by construction (``![[pic.png]]``
    stored ``pic.png.md``). Such references — embed or not, in any of the
    three spellings — are skipped at every site, as ``![alt](src)`` always
    was. The allowlist is therefore an input to the stored rows, and the
    index records it as build provenance.

    Args:
        content: Markdown body text (frontmatter already stripped).
        source_path: Relative POSIX path of the source document, used for
            resolving relative link targets (e.g. ``"Journal/2024/today.md"``).
        attachment_extensions: Effective attachment allowlist, as returned by
            :func:`~markdown_vault_core.utils.content_kind.effective_attachment_extensions`;
            ``None`` uses the default set.

    Returns:
        List of :class:`~markdown_vault_core.types.LinkInfo` objects.
    """
    body = _strip_fenced_code(_normalise_line_endings(content))
    extensions = (
        effective_attachment_extensions(None)
        if attachment_extensions is None
        else attachment_extensions
    )
    # Definitions live wherever the author put them, so they are collected
    # over the whole body; usages, inline links and wikilinks are matched one
    # paragraph region at a time so nothing pairs across a boundary (#1334).
    # Inline code is stripped per region, after the split, so that a span
    # filling a whole line does not read as a blank line. The result stays
    # grouped by kind — callers index into it.
    ref_defs = _collect_reference_definitions(_strip_inline_code(body))
    inline: list[LinkInfo] = []
    reference: list[LinkInfo] = []
    wiki: list[LinkInfo] = []
    for raw_region in _paragraph_regions(body):
        region = _strip_inline_code(raw_region)
        inline.extend(_extract_inline_links(region, source_path, extensions))
        reference.extend(
            _extract_reference_links(region, ref_defs, source_path, extensions)
        )
        wiki.extend(_extract_wikilinks(region, source_path, extensions))
    return [*inline, *reference, *wiki]


def _extract_inline_links(
    region: str, source_path: str, attachment_extensions: frozenset[str]
) -> list[LinkInfo]:
    """Extract inline ``[text](path.md)`` links from one paragraph region.

    The grammar — where the text opens and closes, which spans are images —
    is :func:`~markdown_vault_core.utils.links.iter_inline_links`, shared
    with the rewrite side so the two cannot disagree about which links
    exist (#1521). This function decides only which of those links the
    index holds: external URLs, pure anchor links (``#section`` within the
    same document) and destinations naming an attachment (#1333) are not
    vault links and are skipped here. A target above the vault root is kept,
    led by ``..``, as a broken link (#2416).
    """
    links: list[LinkInfo] = []
    for link in _iter_inline_links(region):
        raw_target = link.raw_target
        # The external test looks at what the spelling names, not at its
        # brackets or escapes; the anchor test at the spelling itself, since
        # a decoded ``%23x.md`` begins with ``#`` and is not an anchor (#1353).
        if _is_external_target(decode_markdown_destination(raw_target)):
            continue
        if is_anchor_destination(raw_target):
            # Pure anchor link — skip (points to a section in the same doc).
            continue
        # A target above the vault root keeps its row, led by ``..``, so the
        # broken-link report lists it; it can never be a note (#2416).
        resolved, fragment = _link_row_target(
            raw_target, source_path, decode_markdown=True
        )
        if names_attachment(resolved, attachment_extensions):
            # [paper](x.pdf) names a file the index never holds; the
            # non-image spelling of the reference ![alt](src) already skips.
            continue
        links.append(
            LinkInfo(
                target_path=resolved,
                link_text=link.link_text,
                link_type="markdown",
                fragment=fragment,
                raw_target=raw_target,
            )
        )

    return links


#: §6.3's cap on a link label's length, in characters between the
#: brackets. Enforced for faithfulness and relied on for cost: it is what
#: bounds :func:`_parse_link_label`'s forward scan.
_MAX_LABEL_CHARS = 999


def _parse_link_label(region: str, pos: int) -> tuple[str, int] | None:
    r"""Read a CommonMark link label at *pos*, or report that none is there.

    Distinct from :func:`_find_bracket_span`, and the distinction decides a
    rung of the ladder: ``[[]`` is a bracket span but not a label.

    This **balances** brackets rather than rejecting them. The spec is
    stricter — §4.7's link label says "unescaped square bracket characters
    are not allowed inside the opening and closing square brackets",
    without the "or balanced" allowance that §6.3 grants a link *text* —
    so ``[a[b]]`` is not a label to the letter of the spec and is one
    here. The oracle behaves as this does: markdown-it's label scan counts
    nesting, so it reads ``[a[b]]`` as a label too, and the corpora assert
    equality with it. [unverified] whether cmark agrees; it is reported to
    stop at the first inner ``[``, which would make ``[x][a[b]]`` a
    shortcut link on ``x`` where both this scanner and markdown-it make no
    link at all. Recorded in ``docs/design/reference/commonmark-gfm.md``
    rather than resolved here.

    The empty label parses (``[]`` returns ``("", 2)``) although §4.7 wants
    a non-whitespace character. That is deliberate and load-bearing: the
    *collapsed* rung is spelled ``[text][]``, so the second span has to
    parse before anything can tell it is empty. The emptiness test lives
    in ``follow``, where the rung is chosen.

    That is what separates the two ways a full reference can fail. When the
    label is *valid but undefined*, the reader has spent the second span on
    it and the whole thing is simply not a link. When no label parses at
    all, the second span was never a candidate, so the reader falls back to
    reading the first span as a shortcut. Telling those apart is the
    difference between ``[ar][a]`` (no link, ``a`` undefined) and
    ``[a][[]`` (a shortcut link on ``a``).

    The 999-character cap is §6.3's own ("A link label can have at most 999
    characters inside the square brackets"), and it is what keeps the walk
    linear rather than merely what keeps it faithful. Without it a run of
    ``[ar][`` is quadratic: every closed span starts a parse that reads to
    the end of the region looking for a balance that never comes. With it
    each parse is bounded, so the run costs a constant per span. Measured
    at 20000 repeats, which is the shape
    ``tests/test_links_shortcut_references.py`` pins.

    Args:
        region: The text being scanned.
        pos: Index of the candidate ``[``.

    Returns:
        ``(label, end)`` with *end* just past the closing ``]``, or ``None``
        when no balanced label is written here.
    """
    if pos >= len(region) or region[pos] != "[":
        return None
    depth = 0
    index = pos
    limit = min(len(region), pos + _MAX_LABEL_CHARS + 2)
    while index < limit:
        char = region[index]
        if char == "\\":
            index += 2
            continue
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return region[pos + 1 : index], index + 1
        index += 1
    return None


def _make_reference_follow(
    ref_defs: Mapping[str, str],
) -> Callable[[str, int, int], tuple[str, int] | None]:
    """Build the reference family's shape test, closed over *ref_defs*.

    CommonMark §6.3 does not test one shape but walks a **ladder**, and the
    rungs are not independent: the full form ``[text][label]`` counts only
    when *label is defined*, and when it is not, the parser falls back to
    reading the first span as a collapsed or shortcut reference. So the
    test cannot be purely syntactic the way the inline one is — it has to
    see the definition table, which is why this is a closure rather than a
    plain function (#1531).

    The rungs, in order:

    * **full** — ``[text][label]`` with *label* defined;
    * **collapsed** — ``[text][]``, resolving on *text*;
    * **shortcut** — ``[text]`` with nothing usable after it, resolving on
      *text*.

    A label that is not defined is not a link on any rung, so the walk is
    told ``None`` and the span stays literal, exactly as a reader leaves
    it.

    Args:
        ref_defs: The document's definitions, keyed by lower-cased label.

    Returns:
        A ``follow`` callable for
        :func:`~markdown_vault_core.utils.links.iter_bracket_links`.
    """

    def resolve(label: str) -> str | None:
        return ref_defs.get(label.strip().lower())

    def follow(
        region: str, open_index: int, close_index: int
    ) -> tuple[str, int] | None:
        if _inline_link_follows(region, close_index):
            # Rung zero, and the reason it has to be here rather than in
            # the caller: CommonMark tries the inline destination before
            # any reference rung (§6.3), so a span the inline family owns
            # is not a reference at all. The two families are separate
            # scans over the same region, which was safe while a reference
            # needed a *second bracket span* — a ``(`` can never be one —
            # and stopped being safe the moment the shortcut rung landed,
            # because the shortcut resolves on the text alone. Without
            # this, ``[a](x.md)`` with ``[a]`` defined stored the inline
            # row *and* a second row to the definition's target.
            return None
        text = region[open_index + 1 : close_index]
        parsed = _parse_link_label(region, close_index + 1)
        if parsed is not None:
            label, label_end = parsed
            if label.strip():
                # Full form. A label that parses but is not defined ends
                # the ladder: the reader spent the second span on it and
                # does not reread the first as a shortcut.
                target = resolve(label)
                return (target, label_end) if target is not None else None
            # Collapsed: an empty second span resolves on the text, and
            # likewise ends the ladder if that is undefined.
            target = resolve(text)
            return (target, label_end) if target is not None else None
        # No label parsed at all — an unbalanced ``[[]`` is a bracket span
        # but not a label — so the second span was never a candidate and
        # the ladder falls through to the shortcut rung below.
        # Shortcut: the span resolves on its own text, and consumes only
        # itself. Definitions cannot reach here — they are blanked out of
        # the region before the scan (:func:`_blank_reference_definitions`).
        target = resolve(text)
        return (target, close_index + 1) if target is not None else None

    return follow


def _iter_reference_usages(
    region: str, ref_defs: Mapping[str, str]
) -> Iterator[tuple[str, str]]:
    r"""Yield every reference usage in *region*, honouring escapes.

    All three forms, since #1531: full (``[text][label]``), collapsed
    (``[text][]``) and shortcut (``[text]``). Which one applies is not a
    property of the span alone, so *ref_defs* is consulted while walking
    rather than afterwards; :func:`_make_reference_follow` holds the
    ladder.

    Both labels honour escapes, so an escaped ``]`` closes neither:
    ``[Bra\]cket][ref]`` is a valid CommonMark reference link that the class
    this replaced could not see (#1519).

    The text opens at the **nearest unmatched** ``[``, not at the first one
    since the last unescaped ``]``, because the walk is
    :func:`~markdown_vault_core.utils.links.iter_bracket_links` — the same
    one the inline family uses. That is #1528: ``[a[b][r]`` reads as ``b``
    and not ``a[b``, ``[a [b] c][r]`` is a link rather than nothing, and
    ``![alt][r]`` is an image and stores no row where it used to store one.
    All three follow from the shared rule; none needed its own repair.

    Args:
        region: One paragraph region, code already stripped (#1334), with
            definitions already blanked out by
            :func:`_blank_reference_definitions`.
        ref_defs: The document's definitions, keyed by lower-cased label.
            The ladder resolves against these to decide whether a span is
            a link at all, so an undefined label yields nothing.

    Yields:
        ``(text, raw_target)`` — the link text as written and the target
        its label resolved to. The *target* rather than the label, because
        the ladder has already looked it up: handing back the label would
        make the caller repeat the lookup, and a second lookup is a second
        chance to normalise differently from the first.

        Matches stay non-overlapping, as ``finditer``'s were — which is
        what makes ``[^a][^b][^c]`` skip the third label (#1104).
    """
    for open_index, close_index, raw_target, _end in _iter_bracket_links(
        region, _make_reference_follow(ref_defs)
    ):
        yield region[open_index + 1 : close_index], raw_target


def _iter_reference_definitions(clean: str) -> Iterator[tuple[str, str]]:
    """Yield ``(label, target)`` for each ``[label]: target`` line."""
    for label, target, *_ in _iter_definition_matches(clean):
        yield label, target


def _blank_spans(region: str, spans: list[tuple[int, int]]) -> str:
    """Return *region* with each of *spans* replaced by spaces.

    Length and every line ending are preserved, because the region's line
    structure is what paragraph bounds and the definition scan both read.
    A span really can hold a line ending: a definition's destination may
    sit on the line below its label, and a wikilink alias may run across
    one (``[[a|b\nc]]``), so the newline skip is load-bearing rather than
    defensive.
    """
    if not spans:
        return region
    out = list(region)
    for start, end in spans:
        for index in range(start, end):
            if out[index] != "\n":
                out[index] = " "
    return "".join(out)


def _blank_reference_definitions(region: str) -> str:
    """Return *region* with every definition replaced by spaces.

    A reader takes reference definitions out of the document before it
    parses inlines, and until #1531 this scanner never had to: no usage
    shape could match ``[r]: x.md``. The shortcut form matches it at once,
    so without this every definition in a vault would resolve as a link to
    itself.

    The cut stops at the destination (and its title), not at the line's
    end, because the definition scan's tail is deliberately greedy and so
    over-matches: ``[TODO]: revisit [a][r] later`` is yielded as a
    definition. Cutting the whole line would take the ``[a][r]`` link with
    it — a row ``main`` stores and a CommonMark reader agrees with.
    :func:`_blank_end` draws that line.

    Doing it this way rather than by testing each span in place is what
    makes it *right* instead of nearly right. A span-local test has to
    guess at what the definition scan already knows, and three successive
    guesses were each wrong on some input the generated corpus found:
    a bare ``:`` is not enough (``See [ar]: here`` is a link), a
    line-initial ``:`` is not either (``[ar]:`` with no destination
    defines nothing), and the destination may sit on the following line.
    Here there is nothing to guess: the definitions removed are precisely
    the ones collected.
    """
    return _blank_spans(
        region,
        [(start, end) for _l, _t, start, end, _o in _iter_definition_matches(region)],
    )


def _blank_wikilinks(region: str) -> str:
    """Return *region* with every wikilink replaced by spaces.

    ``[[a]]`` is a wikilink here, and its inner ``[a]`` is a bracket span
    like any other, so the shortcut rung read it as a reference the moment
    the rung existed: a vault using both forms grew a spurious row
    wherever a wikilink target matched a definition label.

    Blanked from the wikilink scan's **own answer** rather than tested for
    by shape, for the reason :func:`_blank_reference_definitions` gives at
    length — a span-local guess has to re-derive what another scan already
    knows, and ``[[a]b][r]`` (where a reader *does* read ``[a]`` as a
    shortcut) is exactly the input a shape test gets wrong.
    """
    spans: list[tuple[int, int]] = []
    pos = 0
    while (found := _find_wikilink(region, pos)) is not None:
        pos, _target, _alias, start = found
        spans.append((start, pos))
    return _blank_spans(region, spans)


def _collect_reference_definitions(clean: str) -> dict[str, str]:
    """Collect ``[ref]: path.md`` definitions from the whole document body.

    Definitions apply document-wide and commonly sit far from the usages
    they serve, so they are gathered over the full body rather than per
    paragraph region (#1334). Optional CommonMark titles are stripped. A
    footnote definition (``[^label]: body``) is prose, not a link target,
    and is skipped (#1104).

    Args:
        clean: Body text with code removed and line endings normalised.

    Returns:
        Lower-cased label to raw target; a later definition wins.
    """
    return {key: dest for key, dest, _ in _iter_reference_targets(clean)}


def _extract_reference_links(
    region: str,
    ref_defs: dict[str, str],
    source_path: str,
    attachment_extensions: frozenset[str],
) -> list[LinkInfo]:
    """Extract reference-style links from one paragraph region.

    All four forms, since #1531: inline beats reference, full and
    collapsed beat shortcut, and :func:`_make_reference_follow` walks that
    ladder. Definitions are removed from the region first, because a
    definition line is itself a label standing alone and the shortcut rung
    would read every one of them as a link to itself.

    What arrives here has therefore **already resolved**: the ladder
    consults *ref_defs* to decide whether a span is a link at all, so this
    receives the target rather than the label and does not look it up
    again. Two guards went with that. A usage whose label is undefined
    never reaches here, and neither does a footnote reference — a
    footnote's definition is prose and
    :func:`_collect_reference_definitions` keeps it out of the table
    (#1104), so its label resolves to nothing and the ladder declines it.
    The footnote guard is only *half* subsumed, which self-review caught:
    the ladder handles a footnote in the **second** span, because its
    definition is prose and never enters the table, but ``[^a][r]`` has a
    real label there and the ladder makes a link whose text is a footnote
    reference. That half is still a live check below.

    What is decided here is only which resolved targets the index holds:
    external URLs, pure anchors and attachments (#1333) are skipped; a
    target above the vault root is kept, led by ``..``, as a broken link
    (#2416).
    """
    links: list[LinkInfo] = []
    usable = _blank_wikilinks(_blank_reference_definitions(region))
    for text, raw_target in _iter_reference_usages(usable, ref_defs):
        if text.startswith(_FOOTNOTE_LABEL_PREFIX):
            # #1104's *text*-side guard, which the ladder does not
            # subsume. The label side it does: a footnote definition is
            # prose, so `_collect_reference_definitions` keeps it out of
            # the table and `[a][^b]` resolves to nothing. But `[^a][r]`
            # has a real label in its second span, so the ladder makes a
            # link whose text is a footnote reference. CommonMark agrees
            # with the ladder here; GFM does not, and treating footnotes
            # as prose rather than vault links is this project's
            # deliberate departure (#1104), so it outlives the rewrite.
            continue
        if _is_external_target(decode_markdown_destination(raw_target)):
            continue
        if is_anchor_destination(raw_target):
            continue
        resolved, fragment = _link_row_target(
            raw_target, source_path, decode_markdown=True
        )
        if names_attachment(resolved, attachment_extensions):
            continue
        links.append(
            LinkInfo(
                target_path=resolved,
                link_text=text,
                link_type="reference",
                fragment=fragment,
                raw_target=raw_target,
            )
        )

    return links


def _find_wikilink(region: str, pos: int) -> tuple[int, str, str | None, int] | None:
    """Find the next ``[[target]]`` or ``[[target|alias]]`` at or after *pos*.

    Replaces ``\\[\\[([^\\]|\\n]+)(?:\\|([^\\]]+))?\\]\\]`` (#1343). That
    pattern is quadratic on a run of ``[`` that never closes, because the
    engine retries from every one of them and each retry reads the rest of
    the run: 16000 such characters cost about 6 s, and one file like that
    stalled a whole vault, since indexing runs single-threaded over one
    write queue. The shape is not hypothetical — a botched bracketed-citation
    export, or pasted log or JSON that was never fenced, produces it.

    What makes the scan *linear* is that those retries are all the same
    question. A target ends at the first ``]]``, ``|`` or line ending after
    the ``[[``, and that stop is the same character whichever ``[[`` of a
    run opened it; everything the match then needs is read from the stop
    onwards. So one failure at the stop is a failure for every opener
    before it, and the search resumes past the stop rather than at the
    next ``[``.

    The argument has to be applied at **every** forward search, not only
    the first, which is the trap this function fell into once already: a
    pipe is also a stop, and the alias search that follows it left its
    resume point back at the pipe, so a run of ``[[x|`` re-ran that search
    once per opener and was quadratic exactly like the pattern it
    replaced. Target searches advance past each stop. Alias searches cache
    the next closing bracket: a failed alias must retry openers after its
    pipe, since a single bracket can belong to an inner target (#1384).
    Those retries reuse that bracket until the target scan passes it, so
    each character is still looked at a bounded number of times.

    Since #1384 a target may hold a single ``]``; only ``]]``, ``|`` or a
    line ending stops it. Other rules still follow the old pattern: the
    alias may hold everything but ``]``; both must be non-empty; the
    leftmost ``[[`` wins, so ``[[[a]]`` links ``[a``.

    Args:
        region: One paragraph region, code already stripped (#1334).
        pos: Index to resume from.

    Returns:
        ``(end, target, alias, start)`` with *end* the index after the
        closing ``]]``, *alias* ``None`` when the link carries none, and
        *start* the index of the first ``[``; ``None`` when the region
        holds no further wikilink. *start* is returned rather than
        re-derived because :func:`_blank_wikilinks` needs the span the
        scan actually matched, not one inferred from its end — the
        leftmost ``[[`` wins, so the two differ on ``[[[a]]``.
    """
    alias_close = -1
    while (opener := _RE_WIKILINK_OPEN.search(region, pos)) is not None:
        start = opener.end()
        stop_match = _RE_WIKILINK_TARGET_END.search(region, start)
        if stop_match is None:
            # No character that could end a target, so no ``]]`` either,
            # here or after any later opener.
            return None
        stop = stop_match.start()
        # Every opener up to here shares this stop and so fails with it.
        # The stop is never ``[``, so no opener begins at it either.
        pos = stop + 1
        if stop == start:
            continue  # empty target
        if region[stop] == "|":
            if alias_close <= stop:
                alias_close = region.find("]", stop + 1)
            if alias_close < 0:
                return None  # no closing bracket for this or any later opener
            if alias_close == stop + 1:
                continue  # empty alias
            close = alias_close
        elif region[stop] == "]":
            close = stop
        else:
            continue  # a line ending: the target ran out before ``]]``
        # On alias failure, retry after the pipe, not after its bracket:
        # ``[[a|text [[Sq]uare]]`` contains a valid inner target. Reusing
        # alias_close above keeps those retries from re-scanning the tail.
        if region[close : close + 2] == "]]":
            alias = region[stop + 1 : close] if close != stop else None
            return close + 2, region[start:stop], alias, opener.start()
    return None


def _extract_wikilinks(
    region: str, source_path: str, attachment_extensions: frozenset[str]
) -> list[LinkInfo]:
    """Extract ``[[path]]`` / ``[[path|alias]]`` wikilinks from one region.

    Handles the Obsidian table-cell pipe escape (#731), fragment splitting
    before the ``.md`` append, and Obsidian vault-wide resolution
    semantics: only explicit relative prefixes (``./`` / ``../``) resolve
    source-relative; bare and path-qualified wikilinks are stored as-is
    for ``FTSIndex.resolve_vault_wikilinks()`` to resolve vault-wide.

    Fragment-only wikilinks (``[[#Heading]]``) are skipped, matching how
    :func:`_extract_inline_links` treats ``[text](#heading)`` (#1107); so
    are targets carrying a URI scheme (#1335) and targets naming an
    attachment (#1333) — ``![[pic.png]]`` and ``[[pic.png]]`` alike, since
    the embed marker does not change what the target names.
    """
    links: list[LinkInfo] = []
    pos = 0
    while (found := _find_wikilink(region, pos)) is not None:
        pos, target, alias_raw, _start = found
        raw_path = target.strip()
        # Obsidian escapes the alias pipe as `\|` in table cells, so the target
        # keeps a trailing `\` (#731). Strip it BEFORE wikilink_raw_target is
        # built — raw_target is the resolve_vault_wikilinks() anchor and must be
        # the clean stem, else the link never resolves.
        if raw_path.endswith("\\"):
            raw_path = raw_path[:-1]
        link_text = alias_raw.strip() if alias_raw else raw_path

        # Split fragment BEFORE appending .md so [[note#heading]] works.
        fragment = None
        if "#" in raw_path:
            idx = raw_path.index("#")
            fragment = raw_path[idx + 1 :] or None
            raw_path = raw_path[:idx]

        if not raw_path:
            # Fragment-only wikilink ([[#Heading]]) — Obsidian's same-note
            # heading reference, not a vault link. Skipped for the same
            # reason _extract_inline_links skips [text](#heading): it is
            # intra-document navigation, and recording it would add a
            # self-edge that suppresses orphan detection and inflates
            # backlink counts. Appending ".md" to the empty path portion is
            # what used to store the literal target ".md", which cannot
            # exist and so was always reported broken (#1107).
            continue

        if _is_external_target(raw_path):
            # [[https://example.com]] is a URL Obsidian renders as one; it
            # used to gain a ``.md`` suffix and be stored as a vault target
            # that could never exist (#1335).
            continue

        if names_attachment(raw_path, attachment_extensions):
            # [[Figure 1.png]] keeps its extension in Obsidian and names the
            # file; the unconditional ``.md`` append below stored
            # ``Figure 1.png.md`` instead, a target that could never exist,
            # so every image and PDF embed was permanently broken (#1333).
            continue

        # raw_target for wikilinks: path portion before .md is appended,
        # with fragment re-attached so the original [[Note#section]] is preserved.
        wikilink_raw_target = raw_path + ("#" + fragment if fragment else "")

        # Wikilinks without .md extension: append it.
        if not raw_path.lower().endswith(".md"):
            raw_path = raw_path + ".md"

        # Obsidian vault-wide resolution semantics:
        # Only explicit relative prefixes (./  ../) use source-relative path
        # resolution.  All other wikilinks — bare [[Note]] and path-qualified
        # [[folder/Note]] — are stored as-is so that
        # FTSIndex.resolve_vault_wikilinks() can resolve them vault-wide
        # against the full indexed document set.
        if raw_path.startswith("./") or raw_path.startswith("../"):
            # Above the vault root it keeps its ``..`` lead and reads as
            # broken (#2416).
            resolved, path_fragment = _link_row_target(raw_path, source_path)
            fragment = fragment or path_fragment
        else:
            resolved = raw_path
        links.append(
            LinkInfo(
                target_path=resolved,
                link_text=link_text,
                link_type="wikilink",
                fragment=fragment,
                raw_target=wikilink_raw_target,
            )
        )

    return links


def parse_note(
    path: Path,
    source_dir: Path,
    chunk_strategy: ChunkStrategy | None = None,
    *,
    title_field: str = "title",
    attachment_extensions: frozenset[str] | None = None,
    files: VaultFiles = DISK_FILES,
) -> ParsedNote:
    """Parse a single markdown file into a ParsedNote.

    Reads the file's raw bytes and modification time through *files*, and
    hands them with the note's vault-relative path to
    :func:`parse_note_content`, which does the parsing.

    Args:
        path: Absolute path to the markdown file.
        source_dir: Root directory of the vault; used to derive the
            document's relative identity path.
        chunk_strategy: Chunking strategy to apply. Defaults to
            :class:`HeadingChunker`.
        title_field: Frontmatter key consulted first when resolving the
            document title (see :func:`_resolve_title`).
        attachment_extensions: Effective attachment allowlist, forwarded to
            :func:`extract_links` (``None`` = the default set).
        files: The file layer to read through; the real filesystem by
            default, the in-memory double in a small test (#2859).

    Returns:
        A :class:`~markdown_vault_core.types.ParsedNote` instance.

    Raises:
        UnicodeDecodeError: If the file cannot be decoded as UTF-8. Callers
            such as :func:`scan_directory` catch this and skip the file.
        OSError: If the file cannot be read, or is gone by the time its
            modification time is read.
    """
    raw_bytes = files.read_bytes(path)
    facts = files.facts(path)
    if facts is None:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
    modified_at = facts.modified_at
    # Relative path from source_dir, always using forward slashes.
    rel_str = path.relative_to(source_dir).as_posix()
    return parse_note_content(
        raw_bytes,
        rel_str,
        modified_at,
        chunk_strategy,
        title_field=title_field,
        attachment_extensions=attachment_extensions,
    )


def parse_note_content(
    raw_bytes: bytes,
    rel_path: str,
    modified_at: float,
    chunk_strategy: ChunkStrategy | None = None,
    *,
    title_field: str = "title",
    attachment_extensions: frozenset[str] | None = None,
) -> ParsedNote:
    """Parse one note's bytes into a ParsedNote, without reading any store.

    Computes the content hash over the raw bytes, decodes them as UTF-8,
    parses frontmatter with ``python-frontmatter``, resolves the title,
    chunks the body, and derives links, headings and literal citation edges
    from the same snapshot. :func:`parse_note` reads a file and calls this;
    any other store can hand it a note's bytes the same way.

    A note whose frontmatter does not parse is text as a whole, the block
    included. It has no properties and no citations, which need declared
    sources, and ``frontmatter_error`` says why (#3225).

    Args:
        raw_bytes: The note's content as stored, a byte-order mark included.
        rel_path: The note's vault-relative POSIX path, its identity.
        modified_at: The note's last-modified time, as a Unix timestamp.
        chunk_strategy: Chunking strategy to apply. Defaults to
            :class:`HeadingChunker`.
        title_field: Frontmatter key consulted first when resolving the
            document title (see :func:`_resolve_title`).
        attachment_extensions: Effective attachment allowlist, forwarded to
            :func:`extract_links` (``None`` = the default set).

    Returns:
        A :class:`~markdown_vault_core.types.ParsedNote` instance.

    Raises:
        UnicodeDecodeError: If the bytes cannot be decoded as UTF-8.
    """
    if chunk_strategy is None:
        chunk_strategy = HeadingChunker()

    content_hash = compute_etag(raw_bytes)

    # Decode for frontmatter parsing, stripping a leading BOM (#673). The hash
    # above is over the raw stored bytes (BOM included). May raise
    # UnicodeDecodeError — propagated to caller.
    text = decode_utf8(raw_bytes)

    # python-frontmatter strips the YAML block and returns the body separately.
    post, frontmatter_error = _parse_as_indexed(text)
    metadata: dict[str, Any] = dict(post.metadata)
    # As note_body reads it: the first line keeps its indentation (#2036).
    body: str = _restore_first_indent(text, post.content)

    title = _resolve_title(metadata, body, PurePosixPath(rel_path), title_field)

    chunks = chunk_strategy.chunk(body, metadata)
    links = extract_links(body, rel_path, attachment_extensions=attachment_extensions)
    # Measured here rather than summed from `chunks`: overlap duplicates text
    # across chunk boundaries, so a sum would over-count multi-chunk notes.
    content_chars = len(body)
    # The outline's source (#2033): the same scan read(section=) addresses
    # sections by, never the chunks, which keep only some headings.
    headings = [
        TocEntry(heading=text, level=level)
        for _, level, text in _scan_headings(body.splitlines(keepends=True))
    ]

    from markdown_vault_core.citations import citation_edges

    note = ParsedNote(
        path=rel_path,
        frontmatter=metadata,
        title=title,
        chunks=chunks,
        content_hash=content_hash,
        modified_at=modified_at,
        links=links,
        content_chars=content_chars,
        headings=headings,
        citations=citation_edges(text) if frontmatter_error is None else [],
        frontmatter_error=frontmatter_error,
    )
    logger.debug(
        "parse_note path=%s title=%r chunks=%d links=%d",
        rel_path,
        title,
        len(chunks),
        len(links),
    )
    return note


@dataclass(frozen=True)
class CategorizedSkip:
    """A deterministic skip from :func:`parse_note_categorized`.

    Wraps the surfaced :class:`~markdown_vault_core.types.SkippedFile` with
    the parsed note's ``content_hash`` when parsing itself succeeded (the
    ``missing_frontmatter`` category), so callers can record the hash of
    the exact bytes that were evaluated instead of re-hashing from disk —
    a second read could capture newer, now-valid content and stick the
    file in the skip state (#888 review). ``content_hash`` is ``None``
    for the exception categories, where no parsed note exists.

    Kept scanner-internal (not in ``types.py``): ``SkippedFile`` itself is
    serialized into the ``get_index_status`` tool output, and this wrapper
    must not widen that schema.
    """

    skip: SkippedFile
    content_hash: str | None = None


def missing_fields_skip(
    note: ParsedNote, required: Sequence[str] | None
) -> SkippedFile | None:
    """The skip of a note without the frontmatter fields the vault requires.

    A note whose frontmatter could not be read has none of them, and the
    detail then says why, so the reader can tell a typing error from an
    absent field (#3225).

    Args:
        note: The parsed note.
        required: The required frontmatter keys, if any.

    Returns:
        The ``missing_frontmatter`` skip, or ``None`` when no field is missing.
    """
    missing = [field for field in required or [] if field not in note.frontmatter]
    if not missing:
        return None
    detail = f"missing: {missing}"
    if note.frontmatter_error is not None:
        detail += f"; frontmatter could not be read: {note.frontmatter_error}"
    return SkippedFile(path=note.path, category="missing_frontmatter", detail=detail)


def parse_note_categorized(
    abs_path: Path,
    source_dir: Path,
    chunk_strategy: ChunkStrategy | None,
    *,
    rel_path: str,
    title_field: str = "title",
    attachment_extensions: frozenset[str] | None = None,
    required_frontmatter: list[str] | None = None,
    log_context: str = "scan",
    files: VaultFiles = DISK_FILES,
) -> ParsedNote | CategorizedSkip | None:
    """Parse one markdown file, classifying failures into the skip taxonomy.

    The single owner of the deterministic-skip policy shared by
    :func:`scan_directory` and ``IndexManager.reindex`` (#762): decode,
    and unexpected parse failures surface as categorized
    :class:`CategorizedSkip` values, while a possibly-transient
    ``OSError`` returns ``None`` — callers must record nothing for it, so
    the file retries on the next scan (#775). A ``required_frontmatter``
    miss returns a ``missing_frontmatter`` skip carrying the parsed
    note's ``content_hash``, so callers can record the hash of the exact
    bytes that were evaluated without a second (raceable) disk read.

    Exception arms are logged here, prefixed with *log_context* (WARNING
    for decode/I/O; ERROR with traceback for unexpected failures), and so is
    a note taken as text because its frontmatter does not parse (WARNING).
    The missing-frontmatter case is **not** logged here — each caller
    reports it at its own level (scan: DEBUG per file plus an aggregate
    INFO; reindex: INFO per file).

    Args:
        abs_path: Absolute path of the file to parse.
        source_dir: Vault root, forwarded to :func:`parse_note`.
        chunk_strategy: Chunking strategy, forwarded to :func:`parse_note`.
        rel_path: Vault-relative POSIX path, used for the ``SkippedFile``
            and log messages.
        title_field: Frontmatter key consulted first for the title.
        attachment_extensions: Effective attachment allowlist, forwarded to
            :func:`parse_note`.
        required_frontmatter: Frontmatter keys that must be present.
        log_context: Prefix identifying the calling pipeline in logs.
        files: The file layer to read through, forwarded to
            :func:`parse_note`.

    Returns:
        The parsed note on success, a :class:`CategorizedSkip` for a
        deterministic skip, or ``None`` for a transient I/O failure.
    """
    try:
        note = parse_note(
            abs_path,
            source_dir,
            chunk_strategy,
            title_field=title_field,
            attachment_extensions=attachment_extensions,
            files=files,
        )
    except UnicodeDecodeError as exc:
        logger.warning(
            "scan_skip_file caller=%s path=%s reason=decode_error error=%s",
            log_context,
            rel_path,
            exc,
        )
        return CategorizedSkip(
            SkippedFile(path=rel_path, category="encoding_error", detail=str(exc))
        )
    except OSError as exc:
        # Possibly transient (I/O error) — do not surface; retry next scan.
        logger.warning(
            "scan_skip_file caller=%s path=%s reason=io_error error=%s",
            log_context,
            rel_path,
            exc,
        )
        return None
    except Exception as exc:
        logger.error(
            "scan_skip_file caller=%s path=%s reason=unexpected_error error=%s",
            log_context,
            rel_path,
            exc,
            exc_info=True,
        )
        return CategorizedSkip(
            SkippedFile(path=rel_path, category="internal_error", detail=str(exc))
        )

    if note.frontmatter_error is not None:
        logger.warning(
            "note_frontmatter_unread caller=%s path=%s error=%s",
            log_context,
            rel_path,
            note.frontmatter_error,
        )
    skip = missing_fields_skip(note, required_frontmatter)
    if skip is not None:
        return CategorizedSkip(skip, content_hash=note.content_hash)
    return note


def scan_directory(
    source_dir: Path,
    *,
    glob_pattern: str = "**/*.md",
    exclude_patterns: list[str] | None = None,
    required_frontmatter: list[str] | None = None,
    chunk_strategy: ChunkStrategy | None = None,
    on_skip: Callable[[SkippedFile], None] | None = None,
    title_field: str = "title",
    attachment_extensions: frozenset[str] | None = None,
    on_walk_error: Callable[[OSError], None] | None = None,
) -> Iterator[ParsedNote]:
    """Discover and parse all markdown files under ``source_dir``.

    Yields :class:`~markdown_vault_core.types.ParsedNote` objects. Fault-tolerant:
    a single bad file (UTF-8 decode error, I/O error) is skipped and the
    scan continues, logged at ``WARNING`` — except a genuinely
    unexpected parse failure (surfaced as ``internal_error``), which is logged
    at ``ERROR`` with a traceback.

    Args:
        source_dir: Root directory to scan.
        glob_pattern: Glob pattern relative to ``source_dir`` that selects
            files to scan. Defaults to ``"**/*.md"``.
        exclude_patterns: List of glob patterns matched against each file's
            relative POSIX path using :func:`fnmatch.fnmatch`. Files whose
            path matches any pattern are excluded. Supports ``**`` on all
            Python versions (unlike :meth:`pathlib.Path.match` in < 3.12).
            Example: ``[".obsidian/**", "_templates/**"]``.
        required_frontmatter: If provided, documents missing any of the listed
            frontmatter fields are excluded from the results. The number of
            skipped documents is logged at ``INFO`` level after the scan.
        chunk_strategy: Chunking strategy to pass to :func:`parse_note`.
            Defaults to :class:`HeadingChunker`.
        on_skip: Optional callback invoked once per *surfaced* deterministic
            skip with a :class:`~markdown_vault_core.types.SkippedFile`
            (categories ``"encoding_error"``, ``"missing_frontmatter"``, or
            ``"internal_error"``). It is
            **not** called for exclude-pattern matches (intentional) or
            transient ``OSError`` skips (self-healing). ``None`` (default)
            preserves the historical behaviour of silently skipping such
            files (#775).
        title_field: Frontmatter key consulted first when resolving each
            document's title; passed through to :func:`parse_note`.
        attachment_extensions: Effective attachment allowlist; passed
            through to :func:`parse_note` (``None`` = the default set).
        on_walk_error: Called with each ``OSError`` the directory walk meets,
            such as an unreadable subdirectory, so the caller can tell an
            incomplete scan from a complete one (#1785). ``None`` keeps the
            historical silent skip. A non-default ``glob_pattern`` cannot
            report walk errors.

    Yields:
        Parsed notes in filesystem traversal order.
    """
    exclude_patterns = exclude_patterns or []
    skipped_required: int = 0

    # For the default pattern, walk with directory pruning so excluded subtrees
    # are never descended; a non-default glob_pattern keeps the raw glob so its
    # semantics are unchanged. The per-file exclude filter below stays the
    # correctness layer either way.
    if glob_pattern == "**/*.md":
        discovered: Iterable[Path] = iter_markdown_files(
            source_dir, exclude_patterns, on_error=on_walk_error
        )
    else:
        discovered = source_dir.glob(glob_pattern, **GLOB_SYMLINK_KWARGS)

    for abs_path in sorted(discovered):
        if not could_be_regular_file(abs_path):
            continue

        # Compute relative path for exclude matching.
        try:
            rel = abs_path.relative_to(source_dir)
        except ValueError:
            # Shouldn't happen, but be safe.
            logger.warning("scan_file_outside_source_dir path=%s", abs_path)
            continue

        # Check exclude patterns against the relative POSIX path string.
        # fnmatch is used instead of Path.match() because Path.match() does
        # not support ** patterns in Python < 3.12.
        rel_posix = rel.as_posix()
        if any(fnmatch.fnmatch(rel_posix, pat) for pat in exclude_patterns):
            logger.debug("scan_exclude_pattern_match path=%s", rel)
            continue

        # Parse and categorize; skip on decode / I/O / YAML / frontmatter.
        outcome = parse_note_categorized(
            abs_path,
            source_dir,
            chunk_strategy,
            rel_path=rel_posix,
            title_field=title_field,
            attachment_extensions=attachment_extensions,
            required_frontmatter=required_frontmatter,
            log_context="scan",
        )
        if outcome is None:
            # Transient I/O failure (already logged) — retry next scan.
            continue
        if isinstance(outcome, CategorizedSkip):
            if outcome.skip.category == "missing_frontmatter":
                logger.debug(
                    "scan_skip_missing_frontmatter path=%s detail=%s",
                    rel,
                    outcome.skip.detail,
                )
                skipped_required += 1
            if on_skip is not None:
                on_skip(outcome.skip)
            continue

        yield outcome

    if skipped_required:
        logger.info(
            "scan_skipped_missing_frontmatter count=%d",
            skipped_required,
        )
