"""Data types for markdown-vault-core."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol, TypeAlias, get_args

if TYPE_CHECKING:
    from markdown_vault_core._identity import Principal
    from markdown_vault_core.citations import CitationEdge
    from markdown_vault_core.providers import EmbeddingProvider

# The four deterministic, non-excluded skip categories surfaced via
# get_index_status.skipped_files. A plain frozenset (not an enum) keeps the
# tool payload JSON-trivial; tests/test_types.py pins the legal values and
# the producer tests assert each category is emitted for the right failure.
# ``internal_error`` covers a genuinely-unexpected exception from parse_note
# (a code/chunker bug). ``parse_error`` has had no producer since #3225, which
# indexes such a note as text; it stays legal for state an older release wrote.
SKIP_CATEGORIES: frozenset[str] = frozenset(
    {"parse_error", "encoding_error", "missing_frontmatter", "internal_error"}
)


#: The modes ``search`` dispatches on. Every result carries one of these as
#: its ``search_type``.
SEARCH_MODES: tuple[str, ...] = ("keyword", "semantic", "hybrid")

#: The values :attr:`~markdown_vault_core.VaultSettings.default_search_mode`
#: takes.
DefaultSearchMode = Literal["auto", "keyword", "semantic", "hybrid"]

#: The columns a keyword search ranks on: the keys
#: :attr:`~markdown_vault_core.VaultSettings.fts_weights` takes. In the order
#: of the keyword index's columns, which is the order of bm25()'s arguments.
SearchColumn = Literal["path", "title", "folder", "heading", "content", "summary"]

#: Values accepted for a vault's *configured* default mode: the dispatchable
#: modes plus ``"auto"``, which resolves per-vault at search time rather than
#: naming a channel. Shared so the configuration boundary
#: (:class:`~markdown_vault_mcp.config_sections.SearchConfig`) and the
#: constructor boundary (``SearchManager``) accept exactly the same set — the
#: env route validated while the library route did not, and an unrecognised
#: value reached the dispatch's final branch and ran hybrid silently (#1205).
DEFAULT_SEARCH_MODES: tuple[str, ...] = get_args(DefaultSearchMode)

#: notes_fts column order is the bm25() argument order.
FTS_COLUMNS: tuple[str, ...] = get_args(SearchColumn)


@dataclass(frozen=True)
class SkippedFile:
    """A file deliberately dropped from the index for a surfaced reason.

    Attributes:
        path: Source-dir-relative POSIX path of the skipped file.
        category: One of :data:`SKIP_CATEGORIES` — ``"encoding_error"``,
            ``"missing_frontmatter"``, ``"internal_error"``, or
            ``"parse_error"``, which only an older release records.
        detail: Human-readable reason (a decode error message, or
            ``"missing: [field, ...]"`` for missing frontmatter, with the
            parser's reason when the frontmatter could not be read).
    """

    path: str
    category: str
    detail: str


@dataclass
class Chunk:
    """A chunk of a document, typically a section under a heading.

    Attributes:
        heading: Section heading text, or ``None`` for the document intro.
        heading_level: Markdown heading level (1-6); 0 for intro chunks.
        content: Plain text content of this chunk.
        start_line: 1-based line number where this chunk begins in the source.
    """

    heading: str | None
    heading_level: int
    content: str
    start_line: int


@dataclass
class LinkInfo:
    """A link extracted from a markdown document.

    Attributes:
        target_path: Resolved relative path of the link target.
        link_text: Display text of the link.
        link_type: Link syntax: ``"markdown"`` (``[text](path)``), ``"wikilink"`` (``[[path]]``), or ``"reference"`` (``[text][ref]``).
        fragment: Heading anchor (``#section``) if present in the link target.
        raw_target: The unresolved link target exactly as written in the source.
    """

    target_path: str
    link_text: str
    link_type: Literal["markdown", "wikilink", "reference"]
    fragment: str | None = None
    raw_target: str = ""


@dataclass
class ParsedNote:
    """A parsed markdown document with extracted structure.

    Attributes:
        path: Relative path from the vault root.
        frontmatter: Parsed YAML frontmatter as a dict.
        title: Document title derived from the first H1 heading or filename.
        chunks: Ordered list of content chunks split by heading.
        content_hash: SHA-256 hash of the raw file content for change detection.
        modified_at: Last-modified time as a Unix timestamp float.
        links: All links extracted from the document body.
        citations: Literal citation edges extracted from this note snapshot.
        content_chars: Character count of the document body as parsed:
            frontmatter removed and surrounding whitespace normalised by the
            frontmatter parser, except that the first line keeps its
            indentation (:func:`~markdown_vault_core.scanner.note_body`,
            #2036). Measured before chunking, because
            ``chunk_overlap_words`` duplicates text across chunks and would
            inflate any count summed from :attr:`chunks`.
        headings: Every ATX heading in the body, in document order, as
            ``read(path, section=...)`` finds them. Kept apart from
            :attr:`chunks` because a chunk carries at most one heading and
            the chunker drops some (a short note, a heading with no body, a
            parent split at its sub-headings), so an outline read from chunks
            misses them (#2033).
        frontmatter_error: Why the frontmatter block could not be read, on
            one line, as :attr:`NoteContent.frontmatter_error` gives it;
            :attr:`frontmatter` is then empty although the file has a block.
            ``None`` for every other note (#3257).
    """

    path: str
    frontmatter: dict[str, Any]
    title: str
    chunks: list[Chunk]
    content_hash: str
    modified_at: float
    links: list[LinkInfo] = field(default_factory=list)
    content_chars: int = 0
    headings: list[TocEntry] = field(default_factory=list)
    citations: list[CitationEdge] = field(default_factory=list)
    frontmatter_error: str | None = None


@dataclass
class DocumentMeta:
    """Lightweight document metadata from the index, without loading content.

    Returned by :meth:`~markdown_vault_core.facets.reader.ReaderFacet.get_metadata`.
    Sourced from the FTS ``documents`` row, so callers that need only a title /
    folder / frontmatter (e.g. graph node labels) avoid the full, size-capped
    :meth:`~markdown_vault_core.facets.reader.ReaderFacet.read`. Like
    :class:`NoteInfo` but without ``modified_at`` / ``kind`` — a pure label
    source, not a directory-listing entry.

    Attributes:
        path: Relative document path.
        title: Document title (frontmatter title, first H1, or filename).
        folder: Parent folder path.
        frontmatter: Parsed YAML frontmatter.
    """

    path: str
    title: str
    folder: str
    frontmatter: dict[str, Any]


@dataclass
class SearchResult:
    """A search result from :meth:`~markdown_vault_core.facets.reader.ReaderFacet.search`.

    Attributes:
        path: Relative path of the document containing this chunk.
        title: Document title.
        folder: Parent folder path.
        heading: Section heading this chunk falls under, or ``None`` for the intro.
        content: Matched chunk text — a query-relevant snippet by default
            (approximately ``snippet_words`` words plus optional leading/trailing
            ellipsis markers, centred on matched terms). Pass
            ``snippet_words=0`` to ``search`` for the full chunk verbatim,
            or recover the full chunk after seeing a snippet via
            ``read(path, section=heading)``.
        score: Relevance score. Higher is better; not comparable across search types.
        search_type: ``"keyword"`` (BM25), ``"semantic"`` (cosine similarity),
            or ``"hybrid"`` (chunk appeared in both keyword and semantic channels).
        frontmatter: Parsed YAML frontmatter of the parent document.
    """

    path: str
    title: str
    folder: str
    heading: str | None
    content: str
    score: float
    search_type: Literal["keyword", "semantic", "hybrid"]
    frontmatter: dict[str, Any]


@dataclass
class SectionHit:
    """One section's contribution to a :class:`GroupedResult`.

    Attributes:
        heading: Section heading text, or ``None`` for the document intro.
        content: Matched snippet — query-relevant window by default, or full
            chunk if ``snippet_words=0`` was passed.
        score: Chunk-level relevance score after length-downweight.  Not
            comparable across search modes.
    """

    heading: str | None
    content: str
    score: float


@dataclass
class GroupedResult:
    """A file-grouped search result.

    Replaces the flat per-chunk :class:`SearchResult` across ``search``,
    ``get_similar``, and ``get_context.similar``.  See issue #469.

    Attributes:
        path: Relative path of the document.
        title: Document title.
        folder: Parent folder path.
        score: File-level score = ``max(section.score for section in sections)``.
        search_type: ``"keyword"``, ``"semantic"``, or ``"hybrid"``.
        frontmatter: Parsed YAML frontmatter.
        sections: Up to the per-file cap best-matching sections, sorted by
            ``(score DESC, start_line ASC, section_id ASC)`` so ties surface
            in document order — the ``section_id`` key gives a fully
            deterministic order even when chunks share a ``start_line``
            (e.g. word-split fragments of one oversize source line).
        frontmatter_error: Why the note's frontmatter could not be read, as
            :attr:`NoteContent.frontmatter_error` gives it; ``None`` for
            every other note (#3258).
    """

    path: str
    title: str
    folder: str
    score: float
    search_type: Literal["keyword", "semantic", "hybrid"]
    frontmatter: dict[str, Any]
    sections: list[SectionHit]
    frontmatter_error: str | None = None


@dataclass
class FTSResult:
    """A raw search result from the FTS5 index layer.

    Attributes:
        path: Relative path of the document containing this chunk.
        title: Document title.
        folder: Parent folder path.
        heading: Section heading this chunk falls under, or ``None``.
        content: Matched chunk text — full chunk by default; truncated to a
            tokenizer-aware snippet when ``snippet_words`` is passed to the
            search call.
        score: BM25 relevance score (higher is better).
        chunk_count: Total number of chunks belonging to the parent document.
        start_line: Line number of the chunk's first line in the source
            document.  Defaults to ``0`` for the document intro chunk and as
            a fallback when the underlying section row cannot be resolved.
        section_id: ``sections`` table rowid of the matched chunk, used as
            the final deterministic tie-break when chunks share both
            ``score`` and ``start_line`` (e.g. word-split fragments of one
            oversize source line).  Defaults to ``0`` when the section row
            cannot be resolved (legacy index) or for non-keyword channels.
    """

    path: str
    title: str
    folder: str
    heading: str | None
    content: str
    score: float
    chunk_count: int = 1
    start_line: int = 0
    section_id: int = 0


@dataclass
class NoteContent:
    """Full content of a document, returned by :meth:`~markdown_vault_core.facets.reader.ReaderFacet.read`.

    Attributes:
        path: Relative path from the vault root (e.g. ``Journal/note.md``).
        title: Document title derived from the first H1 heading or filename.
        folder: Parent folder path (empty string for root-level documents).
        content: The note's raw file text, frontmatter block included.
            A caller rewriting this through ``write(body, frontmatter=...)``
            takes the block off first with
            :func:`~markdown_vault_core.split_note`, or the writer stacks a
            second one above it (#1391).
        frontmatter: Parsed YAML frontmatter as a dict.
        modified_at: Last-modified time as a Unix timestamp float.
        etag: Lowercase hex SHA-256 of the file's raw bytes, frontmatter
            and any byte-order mark included; pass it as ``if_match`` to
            guard a write. It hashes the bytes on disk, not ``content``,
            which is decoded text. Empty for a section read.
        frontmatter_error: Why the frontmatter block could not be read, on one
            line, such as ``"line 2: mapping values are not allowed in this
            context"``; ``frontmatter`` is then empty although the file has a
            block. ``None`` for every other note and for a section read
            (#3253).
    """

    path: str
    title: str
    folder: str
    content: str
    frontmatter: dict[str, Any]
    modified_at: float
    etag: str | None = None
    frontmatter_error: str | None = None


@dataclass(frozen=True)
class NoteParts:
    """A note's text in its parts, returned by :func:`~markdown_vault_core.split_note`.

    Attributes:
        frontmatter: The properties. Empty for a note without frontmatter, and
            for one whose frontmatter could not be read.
        body: The text below the frontmatter as written, without the blank
            lines that follow the block. The whole text for a note without
            frontmatter.
        frontmatter_block: The frontmatter as written, both delimiters
            included; ``""`` for a note without.
        frontmatter_error: Why the frontmatter could not be read, as
            :attr:`NoteContent.frontmatter_error` gives it; ``None`` when it
            could, and for a note without.
    """

    frontmatter: dict[str, Any]
    body: str
    frontmatter_block: str = ""
    frontmatter_error: str | None = None


@dataclass
class RevisionContent:
    """A note's content at a git revision, returned by :meth:`~markdown_vault_core.facets.reader.ReaderFacet.read_revision`.

    Deliberately carries neither ``etag`` nor ``modified_at``: both describe
    the note as it is *now*, and an etag taken from a revision read and fed
    back as ``if_match`` would assert a read of the current file that the
    caller never made.

    Attributes:
        path: Relative path the note has today — the one the caller asked for.
        historical_path: Relative path the note carried at *revision*.  Differs
            from ``path`` when the note has been renamed since.
        revision: The commit the content was read from.
        content: Raw markdown at that revision, frontmatter included — or, when
            a section was requested, just that section's body, matching what a
            section read of the note on disk returns.  Either way this is the
            committed blob, so a repository with ``core.autocrlf`` or an
            ``eol`` attribute returns the normalised form rather than whatever
            line endings the file had on disk.
    """

    path: str
    historical_path: str
    revision: str
    content: str


#: Whether search can return a listed note, and if not, why (#1442).
NoteState = Literal[
    "searchable",
    "malformed",
    "unreadable",
    "not_indexed",
    "not_admitted",
    "unavailable",
]


@dataclass
class NoteInfo:
    """Summary info for a document, returned by :meth:`~markdown_vault_core.facets.reader.ReaderFacet.list_documents`.

    Attributes:
        path: Relative path from the vault root.
        title: Document title.
        folder: Parent folder path.
        frontmatter: Parsed YAML frontmatter.
        modified_at: Last-modified time as a Unix timestamp float.
        kind: Always ``"note"`` for markdown documents; distinguishes from :class:`AttachmentInfo`.
        content_chars: Character count of the note body, frontmatter excluded,
            so a caller can budget batches without reading the note (#1039).
            ``0`` for a row indexed before this field existed, for rows
            from queries that select a narrower column set, and for a
            :class:`ListedNote` the index holds no row for.
    """

    path: str
    title: str
    folder: str
    frontmatter: dict[str, Any]
    modified_at: float
    kind: str = "note"
    content_chars: int = 0


@dataclass
class ListedNote(NoteInfo):
    """A note as :meth:`~markdown_vault_core.facets.reader.ReaderFacet.list_documents` lists it (#1442).

    The listing comes from the content store, so it also holds notes the
    index holds no row for. Such a note carries its frontmatter and the
    title the index would give it; one that is not readable as text is
    titled by its file stem and carries none.

    Attributes:
        state: Whether search can return the note: ``"searchable"`` when the
            index holds it, ``"malformed"`` when it does but the note's
            frontmatter does not parse, so it is searched as text without
            properties (#3225); otherwise why not: ``"unreadable"`` (the
            store cannot read it as text), ``"not_indexed"`` (readable, but
            the index holds no row for it yet), ``"not_admitted"`` (its
            frontmatter lacks a field the vault requires, so the index does
            not admit it), or ``"unavailable"`` (the
            store could not be read where the index last saw it).
    """

    state: NoteState = "searchable"


@dataclass
class WriteResult:
    """Result of a write operation.

    Attributes:
        path: Relative path of the document that was written.
        created: ``True`` if the document was newly created; ``False`` if overwritten.
        previous_revision: Set only by an overwriting
            :meth:`~markdown_vault_core.facets.writer.WriterFacet.write`; every
            other producer of this result — ``append``, ``write_attachment``,
            and direct ``DocumentManager`` writes — leaves it ``None``.  On a
            vault that keeps a history it names the revision holding the content the write
            replaced, the route back to it via
            :meth:`~markdown_vault_core.facets.reader.ReaderFacet.read_revision`.
            ``None`` whenever no revision *provably* holds it: a create, a vault
            without history, a note not recorded yet, or a folder that had
            already moved on from its newest revision. Content that never
            reached a revision is not recoverable from history, and a breadcrumb is
            withheld rather than pointing at an older revision that would look
            like the replaced content without being it.

            The probe and the write share the vault's write lock, so no other
            vault writer can change which note occupies the path in between.
        unresolved_links: Set only when the caller asked for the link report
            (``report_unresolved_links=True`` on
            :meth:`~markdown_vault_core.facets.writer.WriterFacet.write` or
            :meth:`~markdown_vault_core.facets.writer.WriterFacet.append`).
            The target, as written, of each link this call added to the note
            that ``get_broken_links`` reports as broken; links the note held
            before the call are left out.  ``[]`` when every new link
            resolves; ``None`` when the report was not asked for, or the index
            could not be brought up to date to answer it.
        missing_required_fields: Advice, set only on a vault with
            ``required_frontmatter``: the required keys this write left out
            of a note it created, or removed from a note that had them, in
            configured order (#1606). The write landed all the same, and the
            index leaves the note out until the keys are added. ``None``
            when nothing is missing, or the note already lacked them.
    """

    path: str
    created: bool
    previous_revision: str | None = None
    unresolved_links: list[str] | None = None
    missing_required_fields: list[str] | None = None


@dataclass
class EditResult:
    """Result of an edit operation.

    Attributes:
        path: Relative path of the document that was edited.
        replacements: Number of text replacements made (always 1 for exact match).
        match_type: How the replacement was found: ``"exact"`` (verbatim match) or ``"normalized"`` (whitespace-normalised match).
        unresolved_links: Set only when the caller asked for the link report
            (``report_unresolved_links=True`` on
            :meth:`~markdown_vault_core.facets.writer.WriterFacet.edit`); the
            same contract as :attr:`WriteResult.unresolved_links`.
        missing_required_fields: The required frontmatter keys the edit
            removed; the same contract as
            :attr:`WriteResult.missing_required_fields`.
    """

    path: str
    replacements: int
    match_type: str = "exact"
    unresolved_links: list[str] | None = None
    missing_required_fields: list[str] | None = None


@dataclass
class DeleteResult:
    """Result of a delete operation.

    Attributes:
        path: Relative path of the document that was deleted.
    """

    path: str


@dataclass
class RenameResult:
    """Result of a rename operation.

    Attributes:
        old_path: Original relative path.
        new_path: New relative path after the rename.
        updated_links: Number of source documents whose links were actually
            rewritten. A source the rewrite left byte-identical is not
            counted, because it still names the old path (#1521).
        hint: Why no links were rewritten although ``update_links`` was
            requested — set when the renamed file is an attachment, whose
            references are not tracked as links (#1338) — or which linking
            notes inside a git submodule still name the old path, since
            this server does not change them (#1564). ``None`` otherwise.
        link_rewrites_since_etag: How many link rewrites the server made to
            the note since the caller's ``if_match`` etag, when the rename
            accepted that etag across them (#1492). ``None`` when the etag
            matched outright or none was passed.
    """

    old_path: str
    new_path: str
    updated_links: int = 0
    hint: str | None = None
    link_rewrites_since_etag: int | None = None


@dataclass
class MoveFolderResult:
    """Result of a folder-level move operation.

    Not frozen — ``failed_links`` is a mutable list (matching the other
    result dataclasses such as :class:`RenameResult` and :class:`IndexStats`),
    and a frozen dataclass holding a list neither prevents in-place mutation
    nor stays hashable.

    Attributes:
        old_dir: Original relative folder prefix that was moved.
        new_dir: New relative folder prefix after the move.
        files_moved: Total number of files moved (notes + attachments +
            other files).
        updated_links: Number of source documents whose links were
            successfully rewritten to point into the new prefix.
        failed_links: Relative paths of source documents whose link rewrite
            failed (best-effort; logged and skipped, not aborted).
    """

    old_dir: str
    new_dir: str
    files_moved: int
    updated_links: int = 0
    failed_links: list[str] = field(default_factory=list)


@dataclass
class IndexStats:
    """Statistics from :meth:`~markdown_vault_core.facets.index.IndexFacet.build_index`.

    Attributes:
        documents_indexed: Number of documents successfully indexed.
        chunks_indexed: Total number of chunks indexed.
        skipped: Number of documents skipped due to parse errors.
        walk_complete: ``False`` when a directory could not be read, so the
            scan may have missed notes; the keyword index records it, and no
            empty cold embedding build trusts that build (#1785).
        vault_root_empty: The vault folder held no entries while the index
            held notes, as when its volume is not mounted, so the build
            changed nothing and every count is 0 (#1791).
    """

    documents_indexed: int
    chunks_indexed: int
    skipped: int
    walk_complete: bool = True
    vault_root_empty: bool = False


@dataclass
class ReindexResult:
    """Result of :meth:`~markdown_vault_core.facets.index.IndexFacet.reindex`.

    Attributes:
        added: Documents added since the last index.
        modified: Documents that changed since the last index.
        deleted: Documents removed since the last index.
        unchanged: Documents with no changes.
        skipped: Files present on disk that were deliberately not indexed
            (missing required frontmatter, matching an exclude pattern, or
            unparseable), whether newly skipped this scan or unchanged since
            they were last skipped (#665).
        vault_root_empty: The vault folder held no entries while the index
            held notes, as when its volume is not mounted, so the pass changed
            nothing and every count is 0 (#1791).
        walk_complete: ``False`` when a directory could not be read, so the
            notes indexed under it were kept as they were (#1625).
    """

    added: int
    modified: int
    deleted: int
    unchanged: int
    skipped: int = 0
    vault_root_empty: bool = False
    walk_complete: bool = True


@dataclass
class AttachmentContent:
    """Full content of an attachment, returned by :meth:`~markdown_vault_core.facets.reader.ReaderFacet.read_attachment` for non-.md files.

    Attributes:
        path: Relative path from the vault root.
        mime_type: Detected MIME type, or ``None`` if unknown.
        size_bytes: File size in bytes.
        content_base64: Base64-encoded file content.
        modified_at: Last-modified time as a Unix timestamp float.
        etag: Lowercase hex SHA-256 of the file's raw bytes; pass it as
            ``if_match`` to guard a write.
    """

    path: str
    mime_type: str | None
    size_bytes: int
    content_base64: str
    modified_at: float
    etag: str | None = None


@dataclass
class AttachmentInfo:
    """Summary info for an attachment, returned by :meth:`~markdown_vault_core.facets.reader.ReaderFacet.list_documents` when ``include_attachments=True``.

    Attributes:
        path: Relative path from the vault root.
        folder: Parent folder path.
        mime_type: Detected MIME type, or ``None`` if unknown.
        size_bytes: File size in bytes.
        modified_at: Last-modified time as a Unix timestamp float.
        kind: Always ``"attachment"``; distinguishes from :class:`NoteInfo`.
    """

    path: str
    folder: str
    mime_type: str | None
    size_bytes: int
    modified_at: float
    kind: str = "attachment"


@dataclass
class FileEtag:
    """A file's etag without its body, returned by :meth:`~markdown_vault_core.facets.reader.ReaderFacet.read_etag`.

    Covers notes and allowed attachments alike, at any size: the read caps
    do not apply, because no bytes are returned.

    Attributes:
        path: Relative path from the vault root.
        size_bytes: File size in bytes.
        modified_at: Last-modified time as a Unix timestamp float.
        etag: Lowercase hex SHA-256 of the file's raw bytes, the same value
            a whole-file :meth:`~markdown_vault_core.facets.reader.ReaderFacet.read`
            or :meth:`~markdown_vault_core.facets.reader.ReaderFacet.read_attachment`
            returns and ``if_match`` checks.
    """

    path: str
    size_bytes: int
    modified_at: float
    etag: str


@dataclass
class VaultStats:
    """Vault-wide statistics, returned by :meth:`~markdown_vault_core.facets.reader.ReaderFacet.stats`.

    Attributes:
        document_count: Number of indexed markdown documents.
        chunk_count: Total number of indexed sections (chunks).
        folder_count: Number of distinct folder paths.
        semantic_search_available: ``True`` if a vector index is loaded and ready.
        indexed_frontmatter_fields: Frontmatter fields configured for tag indexing.
        attachment_extensions: File extensions recognised as attachments.
        link_count: Total number of links extracted from all documents.
        broken_link_count: Number of links whose target does not exist.
        orphan_count: Number of documents with no inbound or outbound links.
    """

    document_count: int
    chunk_count: int
    folder_count: int
    semantic_search_available: bool
    indexed_frontmatter_fields: list[str] = field(default_factory=list)
    attachment_extensions: list[str] = field(default_factory=list)
    link_count: int = 0
    broken_link_count: int = 0
    orphan_count: int = 0


@dataclass
class ChangeSet:
    """Documents that changed since the last index build.

    Attributes:
        added: Paths of newly discovered documents.
        modified: Paths of documents whose content changed.
        deleted: Paths of documents that no longer exist on disk.
        unchanged: Count of documents with no changes (not listed individually).
        skipped_unchanged: Count of files previously recorded as skipped
            (never indexed) whose content has not changed since; they appear
            in no other bucket and need no re-evaluation (#665).
        walk_complete: ``False`` when a directory could not be read, so the
            notes indexed under it were kept as they were (#1625).
    """

    added: list[str]
    modified: list[str]
    deleted: list[str]
    unchanged: int
    skipped_unchanged: int = 0
    walk_complete: bool = True


@dataclass
class BacklinkInfo:
    """A document that links to a given path, returned by :meth:`~markdown_vault_core.facets.graph.GraphFacet.get_backlinks`.

    Attributes:
        source_path: Relative path of the document containing the link.
        source_title: Title of the linking document.
        link_text: Display text of the link.
        link_type: Link syntax: ``"markdown"`` (``[text](path)``), ``"wikilink"`` (``[[path]]``), or ``"reference"`` (``[text][ref]``).
        fragment: Heading anchor (``#section``) if present in the link target.
        raw_target: The unresolved link target exactly as written in the source.
    """

    source_path: str
    source_title: str
    link_text: str
    link_type: Literal["markdown", "wikilink", "reference"]
    fragment: str | None = None
    raw_target: str = ""


@dataclass
class OutlinkInfo:
    """A link from a document to another path, returned by :meth:`~markdown_vault_core.facets.graph.GraphFacet.get_outlinks`.

    Attributes:
        target_path: Resolved relative path of the link target.
        link_text: Display text of the link.
        link_type: Link syntax: ``"markdown"``, ``"wikilink"``, or ``"reference"``.
        fragment: Heading anchor if present.
        raw_target: The unresolved link target exactly as written.
        exists: ``True`` if the target document exists in the vault.
    """

    target_path: str
    link_text: str
    link_type: Literal["markdown", "wikilink", "reference"]
    fragment: str | None = None
    raw_target: str = ""
    exists: bool = False


@dataclass
class BrokenLinkInfo:
    """A link whose target does not exist, returned by :meth:`~markdown_vault_core.facets.graph.GraphFacet.get_broken_links`.

    Attributes:
        source_path: Relative path of the document containing the broken link.
        source_title: Title of the linking document.
        target_path: Resolved path the link points to (does not exist);
            led by ``..`` when it lies above the vault root (``../x.md``, #2416).
        link_text: Display text of the link.
        link_type: Link syntax: ``"markdown"``, ``"wikilink"``, or ``"reference"``.
        fragment: Heading anchor if present.
        raw_target: The unresolved link target exactly as written.
    """

    source_path: str
    source_title: str
    target_path: str
    link_text: str
    link_type: Literal["markdown", "wikilink", "reference"]
    fragment: str | None = None
    raw_target: str = ""


@dataclass
class MostLinkedNote:
    """A document with its inbound backlink count, returned by :meth:`~markdown_vault_core.facets.graph.GraphFacet.get_most_linked`.

    Attributes:
        path: Relative path from the vault root.
        title: Document title.
        folder: Parent folder path (empty string for root-level documents).
        backlink_count: Number of other documents that link to this document.
    """

    path: str
    title: str
    folder: str
    backlink_count: int


@dataclass
class GraphNode:
    """One node in a link-graph view (#880).

    Attributes:
        id: Vault-relative document path (unique node identifier).
        label: Display name — the indexed title, falling back to the
            filename stem when the document is not indexed.
        group: Rendering group — ``"note"``, ``"orphan"``, or ``"hub"``.
        folder: Parent folder path (empty string for root-level documents).
        backlink_count: Inbound-link count, ``0`` for boundary nodes whose
            links were not expanded.
    """

    id: str
    label: str
    group: str
    folder: str
    backlink_count: int
    note_type: str | None = None


@dataclass
class GraphEdge:
    """One directed edge in a link-graph view (#880).

    Attributes:
        source: Path of the linking document.
        target: Path of the linked document.
        link_type: ``"markdown"``, ``"wikilink"``, ``"reference"``, or
            ``"semantic"`` (similarity edges from
            :meth:`~markdown_vault_core.facets.graph.GraphFacet.get_neighborhood`).
    """

    source: str
    target: str
    link_type: Literal["markdown", "wikilink", "reference", "semantic"]


@dataclass
class GraphView:
    """A node/edge graph assembled by the graph facet (#880).

    Attributes:
        nodes: Graph nodes, in first-seen traversal order.
        edges: Directed edges, deduplicated per ``(source, target)`` for
            explicit links.
        truncated: ``True`` when assembly stopped at the node cap.
    """

    nodes: list[GraphNode]
    edges: list[GraphEdge]
    truncated: bool = False


@dataclass
class NoteContext:
    """Consolidated context for a document, returned by :meth:`~markdown_vault_core.facets.reader.ReaderFacet.get_context`.

    Attributes:
        path: Relative path from the vault root.
        title: Document title.
        folder: Parent folder path.
        frontmatter: Parsed YAML frontmatter.
        modified_at: Last-modified time as a Unix timestamp float.
        backlinks: Documents that link to this document.
        outlinks: Links from this document with existence flags.
        similar: Up to ``similar_limit`` semantically similar notes,
            field-collapsed.  Each entry is a :class:`GroupedResult` with
            exactly one section (chunks_per_file=1 by default).
        folder_notes: Paths of other notes in the same folder (up to 20).
        tags: Tag values for each indexed frontmatter field.
        frontmatter_error: Why the note's frontmatter could not be read, as
            :attr:`NoteContent.frontmatter_error` gives it; ``None`` for
            every other note (#3258).
    """

    path: str
    title: str
    folder: str
    frontmatter: dict[str, Any]
    modified_at: float
    backlinks: list[BacklinkInfo]
    outlinks: list[OutlinkInfo]
    similar: list[GroupedResult]
    folder_notes: list[str]
    tags: dict[str, list[str]]
    frontmatter_error: str | None = None


@dataclass
class HistoryEntry:
    """A revision that changed a note or the vault, returned by :meth:`~markdown_vault_core.facets.reader.ReaderFacet.get_history`.

    Attributes:
        revision: The revision's identifier, opaque to the caller.  Pass it
            as given to
            :meth:`~markdown_vault_core.facets.reader.ReaderFacet.read_revision`
            or as ``since_revision`` to
            :meth:`~markdown_vault_core.facets.reader.ReaderFacet.get_diff`.
        timestamp: ISO 8601 timestamp of the revision.
        author: Name and email of who recorded the revision.
        message: First line of the revision's message.
        paths_changed: Files the revision changed.  Populated for vault-wide
            queries (``path=None``).  Always empty for single-note queries,
            since the path is already determined by the query arguments —
            callers know which file the revision changed without needing it
            echoed back.
    """

    revision: str
    timestamp: str
    author: str
    message: str
    paths_changed: list[str]


@dataclass
class RevisionDiff:
    """One revision's diff, returned by :meth:`~markdown_vault_core.facets.reader.ReaderFacet.get_diff` when ``per_revision=True``.

    Attributes:
        revision: The revision's identifier, opaque to the caller.
        timestamp: ISO 8601 timestamp of the revision.
        message: First line of the revision's message.
        diff: Unified diff text for the revision.
    """

    revision: str
    timestamp: str
    message: str
    diff: str


@dataclass
class TocEntry:
    """A single heading in a table of contents.

    Attributes:
        heading: Section heading text, as written after the ``#`` run;
            non-empty.
        level: Markdown heading depth, 1 (H1) through 6 (H6).
    """

    heading: str
    level: int


@dataclass
class SubtreeNote:
    """One note's TOC within a folder-subtree table of contents.

    Attributes:
        path: Relative note path (ends in ``.md``).
        title: Document title.
        headings: Ordered list of headings. As returned by the public
            ``DocumentManager.get_toc`` / ``ReaderFacet.get_toc`` the first
            entry is the synthetic H1 title; the raw ``FTSIndex.get_subtree_toc``
            result omits it (the manager layer prepends it).
        content_chars: Character count of the note body, frontmatter excluded,
            so a caller can budget batches without reading the note (#1039).
            ``0`` for a row indexed before this field existed.
    """

    path: str
    title: str
    headings: list[TocEntry]
    content_chars: int = 0


@dataclass
class SubtreeToc:
    """A folder-subtree table of contents: per-note headings under a prefix.

    Attributes:
        path: Folder prefix (no trailing slash, no ``.md`` extension).
        notes: Per-note TOCs, ordered by path ascending.
        truncated: True when more notes matched than ``max_notes`` (the count
            strictly exceeded the cap) and the list was capped.
    """

    path: str
    notes: list[SubtreeNote]
    truncated: bool


@dataclass
class SummarySource:
    """One note that contributed to a summary.

    Attributes:
        path: Relative note path (ends in ``.md``).
        title: Document title.
    """

    path: str
    title: str


SummarySkipReason = Literal[
    "not_found", "invalid_path", "over_read_limit", "unreadable"
]


@dataclass
class SummarySkip:
    """A note ``summarize`` matched but could not include (#1637).

    Attributes:
        path: Relative note path.
        reason: ``"not_found"`` (no note there), ``"invalid_path"`` (the path
            itself is refused), ``"over_read_limit"`` (too large to read
            whole; read it by section), or ``"unreadable"`` (the file exists
            but the server cannot read it).
    """

    path: str
    reason: SummarySkipReason


@dataclass
class SummaryResult:
    """Result of the ``summarize`` tool.

    Attributes:
        summary: The generated summary text. In ``"synthesis"`` mode this is a
            single cross-note summary that references the source notes by path;
            in ``"per_note"`` mode it concatenates per-note summaries, each
            headed by its note path.
        sources: The notes that were summarised, in the order they were fed to
            the model — always populated so individual notes are attributable
            even when the prose does not name every one.
        mode: ``"synthesis"`` or ``"per_note"``.
        truncated: True when content was lost — more notes matched than
            ``max_notes``, a matched note was skipped (see *skipped*), a
            single note body exceeded the per-request character budget
            (``max_input_chars``) and was cut, or a partial summary was
            clipped during the reduce phase.
        notes_included: Number of notes whose content reached the model.
        notes_omitted: Number of matched notes that were dropped by the
            note limit. Callers should surface a warning when this is
            non-zero (#922). Notes skipped for another reason are in
            *skipped*, not here (#1637).
        notes_limit: The note limit in effect for this call: the per-call
            ``max_notes`` argument clamped to the server's configured cap
            (#925).
        hint: Recovery guidance for the caller, set when notes were omitted
            or skipped, with the step for each cause; ``None`` when the
            selection was fully covered. Guidance in the result is acted on
            more reliably than schema docs (#925).
        skipped: The matched notes left out for a reason other than the note
            limit, each with its reason, in the order they were matched
            (#1637).
    """

    summary: str
    sources: list[SummarySource]
    mode: str
    truncated: bool
    notes_included: int = 0
    notes_omitted: int = 0
    notes_limit: int = 0
    hint: str | None = None
    skipped: list[SummarySkip] = field(default_factory=list)


WriteOperation = Literal["write", "edit", "delete", "rename"]

WriteCallback = Callable[[Path, str, WriteOperation], None]

#: Attribute name a :data:`WriteCallback` sets to ``True`` to opt into
#: receiving the ``old_path=`` keyword on ``rename`` dispatches (#894).
#:
#: A rename has two sides — the vanished old path and the new one — but the
#: callback signature carries a single path, which left the git strategy
#: staging the old side with a pathspec-less ``git add -u`` that swept every
#: unrelated tracked modification in the repository into the auto-commit.
#: The extra argument is an opt-in rather than a signature change so a
#: third-party three-argument callback keeps working untouched:
#: :class:`~markdown_vault_core.write_callback.WriteCallbackDispatcher` reads
#: this attribute once and passes ``old_path`` only to callbacks that
#: advertise it.
ACCEPTS_OLD_PATH_ATTR = "accepts_old_path"


class RenameAwareWriteCallback(Protocol):
    """A :data:`WriteCallback` that also accepts a rename's old path.

    Structural type for the opt-in described at
    :data:`ACCEPTS_OLD_PATH_ATTR`. It exists so the dispatcher can express
    the widened call in the type system instead of reaching for ``Any``;
    ``WriteCallback`` itself deliberately stays three-argument so an
    existing third-party callback is neither a type error nor a runtime one.
    """

    accepts_old_path: bool

    def __call__(
        self,
        path: Path,
        content: str,
        operation: WriteOperation,
        *,
        old_path: Path | None = None,
    ) -> None:
        """Handle one write, optionally told where a rename moved from."""
        ...


#: Attribute name a :data:`WriteCallback` sets to ``True`` to opt into
#: receiving the ``principal=`` keyword on dispatches (#1160).
#:
#: The write-callback dispatcher runs callbacks on its own daemon thread,
#: where the MCP request context does not exist — a callback that resolved
#: identity there always saw ``None`` (#1218). The dispatcher therefore
#: snapshots the :class:`~markdown_vault_core._identity.Principal` bound at
#: ``fire()`` time (on the request's ``to_thread`` worker, where the
#: contextvar is visible) into the queue item, and forwards it — but only to
#: callbacks that advertise this attribute, mirroring
#: :data:`ACCEPTS_OLD_PATH_ATTR` so a third-party three-argument callback
#: keeps working untouched.
ACCEPTS_PRINCIPAL_ATTR = "accepts_principal"

#: One buffered write: ``(path, operation, old_path, principal)``.
#:
#: Deliberately narrower than the dispatcher's queue tuple, which also carries
#: the written ``content``. Nothing on the batch path reads that content —
#: recording takes the stored bytes — so buffering it for the length of a tool
#: call would retain every written file's text for no consumer. The bytes a
#: write stored travel beside the items, to a callback that opted in through
#: :data:`ACCEPTS_WRITTEN_BYTES_ATTR`.
WriteBatchItem = tuple[Path, "WriteOperation", "Path | None", "Principal | None"]

#: Attribute a :data:`WriteCallback` sets to ``True`` to receive a whole tool
#: call's writes in one invocation via ``on_write_batch``, rather than one call
#: per file. A callback without it is never buffered at all: the dispatcher
#: fires each write as it arrives, so a third-party callback keeps its existing
#: contract and its existing timing, mirroring :data:`ACCEPTS_OLD_PATH_ATTR`
#: and :data:`ACCEPTS_PRINCIPAL_ATTR`.
ACCEPTS_BATCH_ATTR = "accepts_batch"


class BatchAwareWriteCallback(Protocol):
    """A :data:`WriteCallback` that can commit a whole group at once.

    Structural type for the opt-in described at :data:`ACCEPTS_BATCH_ATTR`.
    Implementations must remain callable per-write as well: the dispatcher
    still dispatches individually for writes in no group.
    """

    accepts_batch: bool

    def on_write_batch(
        self,
        items: Sequence[WriteBatchItem],
        tool_name: str,
    ) -> None:
        """Handle every write of one group.

        Args:
            items: The buffered writes, in the order they were fired. Never
                empty — the dispatcher discards empty groups.
            tool_name: The group's label. An implementation is
                free to prefer a per-file subject when *items* holds one
                write, as the git strategy does.
        """
        ...


#: Batch callbacks opt in to primary-path provenance separately, preserving
#: the four-field items and two-argument call received by existing callbacks.
ACCEPTS_PRIMARY_PATHS_ATTR = "accepts_primary_paths"


class PrimaryAwareBatchWriteCallback(Protocol):
    """A batch callback that also accepts the paths written outside maintenance."""

    def on_write_batch(
        self,
        items: Sequence[WriteBatchItem],
        tool_name: str,
        *,
        primary_paths: frozenset[Path] | None = None,
    ) -> None:
        """Handle all writes with optional primary-path provenance.

        Args:
            items: All writes, including secondary maintenance writes.
            tool_name: The group's label.
            primary_paths: Paths written outside secondary maintenance.
                ``None`` means provenance was not supplied, not an empty set.
        """
        ...


#: Attribute a :data:`WriteCallback` sets to ``True`` to receive the bytes a
#: write put on disk (#2726): ``written_bytes=`` on a per-write call, and on
#: ``on_write_batch`` a sequence with one entry per item, in the items' order.
#:
#: The ``content`` argument is text, and not what the file holds: an
#: attachment passes ``""``, and a moved note passes text read back with its
#: byte-order mark and carriage returns removed. ``written_bytes`` is exactly
#: what the write stored. ``None`` means only that the write carries no
#: bytes, and a callback that needs them reads the file. That is so for a
#: delete, for a move that left the file's bytes as they were, and for any
#: write whose bytes the dispatcher did not keep because it was already
#: holding its limit of them. So ``None`` on a move is not proof that the
#: file is unchanged. An empty ``bytes`` is an empty file, never a stand-in
#: for ``None``.
#:
#: The bytes are held from the write until the callback returns, which for a
#: batch is the end of the group. They are an opt-in, as
#: :data:`ACCEPTS_PRIMARY_PATHS_ATTR` is, so :data:`WriteBatchItem` and the
#: calls an existing callback receives keep their shape, and nothing is held
#: for a callback that did not ask.
ACCEPTS_WRITTEN_BYTES_ATTR = "accepts_written_bytes"


class WrittenBytesAwareWriteCallback(Protocol):
    """A :data:`WriteCallback` that also accepts the bytes a write stored.

    Structural type for the per-write half of the opt-in described at
    :data:`ACCEPTS_WRITTEN_BYTES_ATTR`. The dispatcher passes the keyword
    only for a write that carries bytes, next to whichever of ``old_path``
    and ``principal`` the callback also opted into.
    """

    accepts_written_bytes: bool

    def __call__(
        self,
        path: Path,
        content: str,
        operation: WriteOperation,
        *,
        written_bytes: bytes | None = None,
    ) -> None:
        """Handle one write, optionally given the bytes it stored."""
        ...


class WrittenBytesAwareBatchWriteCallback(Protocol):
    """A batch callback that also accepts the bytes each write stored."""

    def on_write_batch(
        self,
        items: Sequence[WriteBatchItem],
        tool_name: str,
        *,
        written_bytes: Sequence[bytes | None] | None = None,
    ) -> None:
        """Handle all writes, optionally given the bytes each one stored.

        Args:
            items: All writes, in the order they were fired.
            tool_name: The group's label.
            written_bytes: One entry per item, in the same order: the bytes
                that write stored, or ``None`` where it carries none. ``None``
                for the whole argument means no bytes were supplied.
        """
        ...


class PrincipalAwareWriteCallback(Protocol):
    """A :data:`WriteCallback` that also accepts the acting principal.

    Structural type for the opt-in described at
    :data:`ACCEPTS_PRINCIPAL_ATTR`, mirroring
    :class:`RenameAwareWriteCallback`. The ``old_path`` keyword is included
    so the dispatcher can express the combined call (a callback opted into
    both keywords, like ``GitWriteStrategy``) in the type system; the
    dispatcher only ever passes keywords the callback opted into.
    """

    accepts_principal: bool

    def __call__(
        self,
        path: Path,
        content: str,
        operation: WriteOperation,
        *,
        old_path: Path | None = None,
        principal: Principal | None = None,
    ) -> None:
        """Handle one write, optionally told who performed it."""
        ...


# Default set of allowed attachment extensions (without leading dot, lower-case).
# .md is always excluded — it is always handled as a markdown note.
DEFAULT_ATTACHMENT_EXTENSIONS: frozenset[str] = frozenset(
    [
        # Documents
        "pdf",
        "docx",
        "xlsx",
        "pptx",
        "odt",
        "ods",
        "odp",
        # Images
        "png",
        "jpg",
        "jpeg",
        "gif",
        "webp",
        "svg",
        "bmp",
        "tiff",
        # Archives
        "zip",
        "tar",
        "gz",
        # Audio / Video
        "mp3",
        "mp4",
        "wav",
        "ogg",
        # Text and data
        "txt",
        "csv",
        "tsv",
        "json",
        "yaml",
        "toml",
        "xml",
        "html",
        "css",
        "js",
        "ts",
    ]
)


# --- Storage contract (#1766) -------------------------------------------------

#: Which kind of store a backend opens; the registry is keyed by family and name.
StoreFamily = Literal["keyword", "vector"]

#: An opaque per-document revision marker, compared only for equality. The
#: keyword index's ``content_hash`` is the file-backed one.
RevisionToken: TypeAlias = str

#: What a conditional publication reports: the rows were published, or the
#: store held a different token than the caller expected and nothing changed.
PublicationOutcome = Literal["published", "conflict"]

#: A source's answer about one identity. Only ``"absent"`` authorises deleting
#: derived rows; ``"unavailable"`` means the answer could not be obtained.
SourceStatus = Literal["present", "absent", "unavailable"]


@dataclass(frozen=True)
class SourceState:
    """The answer a :class:`~markdown_vault_core.interfaces.SourceProbe` gives.

    Attributes:
        status: Whether the identity is present, absent, or could not be
            checked.
        token: The present revision's token; ``None`` for the other two
            statuses.

    Raises:
        ValueError: If ``present`` comes without a token, or another status
            comes with one.
    """

    status: SourceStatus
    token: RevisionToken | None = None

    def __post_init__(self) -> None:
        if self.status == "present" and self.token is None:
            raise ValueError("A present source carries a token.")
        if self.status != "present" and self.token is not None:
            raise ValueError(f"An {self.status} source carries no token.")


@dataclass(frozen=True)
class NavigationEntry:
    """One entry of a folder's synthesized navigation (#1442).

    Attributes:
        path: Vault-relative path of the note, or of the folder.
        kind: ``"note"``, or ``"folder"`` for a subfolder holding a note.
        title: The note's title, or the folder's name.
        description: The note's frontmatter ``description``; ``None`` for a
            folder or a note without one.
    """

    path: str
    kind: Literal["note", "folder"]
    title: str
    description: str | None


@dataclass(frozen=True)
class FolderNavigation:
    """A folder's navigation: its authored ``index.md``, or a synthesized listing (#1442).

    Attributes:
        folder: The folder, ``""`` for the vault root.
        source: ``"authored"`` when the folder has an ``index.md``, served
            as written; ``"synthesized"`` when it has none and the listing
            was built from the served notes, never written.
        content: The ``index.md`` text as stored, frontmatter included, or
            the synthesized markdown listing.
        entries: The synthesized listing's notes, then its subfolders, in
            the order the listing shows them; empty for an authored index.
    """

    folder: str
    source: Literal["authored", "synthesized"]
    content: str
    entries: tuple[NavigationEntry, ...] = ()


#: What a content entry is: a Markdown note or an attachment.
ContentKind = Literal["note", "attachment"]


@dataclass(frozen=True)
class ContentEntry:
    """One piece of content a store serves, with the facts the store knows (#1442).

    Attributes:
        path: Vault-relative path, ``/``-separated: the entry's identity.
        kind: ``"note"`` for a Markdown note, ``"attachment"`` otherwise.
        size: Size in bytes; ``None`` when the store sees the entry but cannot
            read its facts (inaccessible, not absent).
        version: The entry's content version, the token
            :class:`~markdown_vault_core.interfaces.SourceProbe` reports for a
            present document; ``None`` when it was not asked for or the store
            could not read the content.
        modified_at: When the content last changed, as a Unix timestamp;
            ``None`` when the store cannot read its facts. A display fact,
            left out of equality: the version identifies the content.
    """

    path: str
    kind: ContentKind
    size: int | None
    version: RevisionToken | None = None
    modified_at: float | None = field(default=None, compare=False)


@dataclass(frozen=True)
class ContentListing:
    """What a store serves, as one walk found it (#1442).

    Attributes:
        entries: Every content entry the walk found, sorted by path.
        complete: Whether the walk read every folder it should have. An
            unreadable folder, or a root that holds nothing (as an unmounted
            volume looks, #1791), makes it ``False``: the store is then
            unavailable in part, never empty, and a consumer that would
            remove or regenerate something from the listing must not.
    """

    entries: tuple[ContentEntry, ...]
    complete: bool


# --- Vector store contract (#1767) --------------------------------------------


@dataclass(frozen=True)
class EmbeddingIdentity:
    """The embedding space a vector store's rows belong to.

    Two stores hold comparable vectors only when every field matches: the
    same provider, model and variant embed the same text format into the
    same number of dimensions.

    Attributes:
        provider: The provider's name (``EmbeddingProvider.provider_name``).
        model: The model's name.
        variant: How the provider embeds (``provider_variant``), ``""`` for
            most providers.
        text_format: The embedding-text format token
            (``EmbedTextBuilder.format_token()``).
        dimension: Floats per vector; ``0`` when not known yet, in which
            case a store opened against the identity takes the dimension
            it has stored (and refuses writes until it knows one).
    """

    provider: str
    model: str
    variant: str
    text_format: str
    dimension: int

    @classmethod
    def of(cls, provider: EmbeddingProvider, text_format: str) -> EmbeddingIdentity:
        """Return the identity of *provider* embedding *text_format* text.

        Args:
            provider: The embedding provider.
            text_format: The embedding-text format token.

        Returns:
            The identity a store holding this provider's vectors records.
        """
        return cls(
            provider=provider.provider_name,
            model=provider.model_name,
            variant=provider.provider_variant,
            text_format=text_format,
            dimension=int(provider.dimension),
        )


@dataclass(frozen=True)
class StoreResources:
    """What a vector store costs, as ``embeddings_status`` reports it (#1377).

    Attributes:
        search_mode: ``"resident"`` when the rows are searched in memory,
            ``"streamed"`` when each search reads them in batches.
        search_workspace_bytes: The configured vector bytes per streamed
            batch; ``None`` when no vector batch passes through the vault
            process (resident, or scored by the database).
        stored_bytes: The measured size of the store's files or tables;
            ``None`` when it is held in memory.
        resident_vector_bytes: The measured bytes of the resident vector
            matrix; ``0`` when streamed.
    """

    search_mode: Literal["resident", "streamed"]
    search_workspace_bytes: int | None
    stored_bytes: int | None
    resident_vector_bytes: int


@dataclass(frozen=True)
class VectorRow:
    """One stored chunk: its vector and the metadata returned with it.

    Attributes:
        vector: The embedding, as the provider returned it; the store
            normalises it.
        metadata: Every key the store hands back with a search result.
    """

    vector: Sequence[float]
    metadata: dict[str, Any]


@dataclass(frozen=True)
class DocumentRows:
    """Every row of one document, with the source revision they came from.

    Attributes:
        path: The document's vault-relative path.
        token: The revision token of the source the rows were computed
            from; ``None`` when unknown.
        rows: The document's rows, possibly none.

    Raises:
        ValueError: If a row's ``metadata["path"]`` names another document.
    """

    path: str
    token: RevisionToken | None
    rows: Sequence[VectorRow]

    def __post_init__(self) -> None:
        object.__setattr__(self, "rows", tuple(self.rows))
        for row in self.rows:
            named = row.metadata.get("path", self.path)
            if named != self.path:
                raise ValueError(
                    f"A row of {self.path} names another document: {named}."
                )


class _AnyToken:
    """The type of :data:`ANY_TOKEN`; one instance exists."""

    _instance: _AnyToken | None = None

    def __new__(cls) -> _AnyToken:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "ANY_TOKEN"


#: Passed as ``expected_token``: publish whatever the store holds for the
#: document. ``None`` means something else: expect no token at all.
ANY_TOKEN: Final = _AnyToken()

#: What a publisher compares the stored token with before it publishes.
ExpectedToken: TypeAlias = RevisionToken | _AnyToken | None
