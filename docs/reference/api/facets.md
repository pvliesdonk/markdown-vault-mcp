---
description: "The reader, writer, graph and index facets that carry the library's operations."
kind: reference
---

# Facets

The read / write / graph / index operations live on four cohesive facets,
reached through the `reader` / `writer` / `graph` / `index` accessors on the
[`Vault`](vault.md) composition root.

Every path a facet method takes is vault-relative. A path with a `..` segment
raises `InvalidRequestError`, even one that stays inside the vault; pass the
plain path instead. A `.` segment or a repeated slash is dropped, so
`./Journal//note.md` names `Journal/note.md`, and results carry that spelling.

A path the vault does not serve is closed to the facets: by default every dot
path, one with a segment starting with `.` (`.obsidian/workspace.md`,
`.conventions.md`), always `.git`, and a symbolic link into one of them.
`VaultSettings(no_access_patterns=[...])` replaces the default list; `.git`
is added whatever it holds. A read method answers for a closed path as for a
missing path of the same spelling: the same refusal where the method refuses
that spelling, such as a non-note path for `get_backlinks`, and otherwise the
same not-found answer: `None` from `read` and `get_metadata`, an empty history
or diff, the "not present at revision" refusal from `read_revision`, and
`DocumentNotFoundError` elsewhere. `read_revision` and `get_diff` still refuse
a revision that names no commit, as they do for any path. `get_neighborhood`
returns the lone centre node a path the index does not hold gets, and
`summarize` skips a closed note as `not_found` and expands a closed folder to
no notes. A write method raises
`InvalidRequestError`. A migration script that needs a closed path opens the
file itself.

```python { .run data-expect="results" }
from pathlib import Path
from markdown_vault_core import Vault, VaultSettings

# The library is read-only by default; writes need read_only=False.
vault = Vault(source_dir=Path("/path/to/vault"), settings=VaultSettings(read_only=False))
vault.index.build_index()

# Reader facet — search / read / list / metadata
results = vault.reader.search("query text", limit=10)
note = vault.reader.read("Journal/note.md")

# Writer facet — write / edit / delete / rename / attachments
vault.writer.write("Journal/new.md", "# New note")

# Graph facet — backlinks / outlinks / orphans / paths
backlinks = vault.graph.get_backlinks("Journal/note.md")

# Index facet — build / reindex / embeddings / readiness
vault.index.reindex()
```

## ReaderFacet

Search, exact queries, read, listing, table-of-contents, similarity, context,
history/diff, revision reads, and attachment reads. Use `read_attachment_bytes`
for raw bytes; `read_attachment` returns base64 content and metadata. To find
out whether a file or a folder is there without reading it, use `check_file` or
`check_folder`. Exact
query methods check library index readiness and raise `IndexUnavailableError`
if unavailable; an unavailable index is never an exact zero. They accept the
[query types](types.md#exact-query-types) and return the same projections as the
[keyword backend](storage.md#exact-keyword-queries).

```python { .fragment }
from markdown_vault_core import NoteGrouping, NoteQuery

request = NoteQuery(query="release", scope="body", limit=20)
page = vault.reader.query_documents(request)
count = vault.reader.count_documents_matching(request)
grouped = vault.reader.aggregate_documents(request, NoteGrouping(by="folder"))
```

Path discovery uses the same indexed metadata and readiness gate. It reports
approximate coverage separately from output truncation:

```python { .fragment }
from markdown_vault_core import PathQuery

paths = vault.reader.search_paths(PathQuery(query="releaze", fuzzy=True))
# Inspect paths.coverage and paths.reasons before treating an empty list as absence.
```

Exact paths rank first. Literal prefix matches rank ahead of matches within a path;
both tiers use `str.casefold()` before comparing. Typo matches follow those tiers.
Approximation is ASCII-only, bounded to 10,000 candidates and 200 ms; output
defaults to 100 items (maximum 1000). Unicode retains direct matching with `str.casefold()`.

Invalid indexed fields raise `InvalidRequestError`. Existing ranked search
continues to support computed OKF filters.

<!-- vale off -->
::: markdown_vault_core.ReaderFacet
<!-- vale on -->

## WriterFacet

Create, edit, append, delete, rename, and attachment writes, and one text
replacement across many notes. To find out whether a write could land at a
path before doing the work that leads up to it, such as a download, call
`check_target`. It writes nothing.

<!-- vale off -->
::: markdown_vault_core.WriterFacet
    options:
      filters: ["!^_[^_]"]
<!-- vale on -->

### Changing a note's body and frontmatter together

`read()` returns the whole text of a note in `content`, frontmatter included, and `write()` takes the body and the frontmatter apart. `split_note()` takes the text apart for you:

```python { .fragment }
from markdown_vault_core import split_note

note = vault.reader.read("Journal/note.md")
parts = split_note(note.content)
if parts.frontmatter_error is not None:
    raise SystemExit(f"{note.path}: {parts.frontmatter_error}")
result = vault.writer.write(
    note.path,
    parts.body + "\nChecked.\n",
    frontmatter=parts.frontmatter | {"checked": True},
    if_match=note.etag,
)
```

Check `frontmatter_error` before you write. Frontmatter that can't be read comes back empty, and writing it back would erase what the author typed. `parts.frontmatter_block` has that text.

<!-- vale off -->
::: markdown_vault_core.split_note
<!-- vale on -->

### Recording a human review

`okf_record_review` adds a person's review to a note's `verified` list, which raises the note's trust tier to `human-reviewed`. Pass the `etag` of the text the person read:

```python { .fragment }
note = vault.reader.read("guides/playbook.md")
print(note.content)  # let a person read it and confirm
review = vault.writer.okf_record_review(note.path, etag=note.etag, reviewer="alice")
print(f"Recorded {review.verifier}")  # human:alice
```

- **Your program vouches for the review.** The library asks nobody and can't tell whether a person looked. Call it only after a person confirmed.
- **It records a review of the text that was read.** If the note changed since, it raises `ConcurrentModificationError` and writes nothing.
- **It isn't a content change.** `generated` stays as it is, also on a vault that stamps its writes, so the review counts for the current text.

[Recording a human review](../../use/okf.md#recording-a-human-review) describes the server's tool for this, which asks the person itself, and when a note doesn't reach the tier.

### Repairing an OKF log

Versions 4.1.0 and 4.2.0-rc.0 could repeat the frontmatter block at the start of a `log.md`. `okf_preview_log_repair` shows the exact text a repair would remove, and `okf_apply_log_repair` removes it:

```python { .fragment }
preview = vault.writer.okf_preview_log_repair("guides/log.md")
if preview.status == "review_required":
    print(preview.removal_text)  # let a person decide
    result = vault.writer.okf_apply_log_repair("guides/log.md", etag=preview.etag)
    print(f"The original is at {result.recovery_path}")
```

- **A person has to look first.** Identical blocks can also be written on purpose, and the library can't tell.
- **It applies only what was previewed.** If the log changed since, it raises `ConcurrentModificationError` and changes nothing.
- **It keeps the original** beside the log and never overwrites or deletes such a copy. Move the copy away before you repair the same log again.
- **It isn't a transaction.** If it stops part-way, it raises `OkfLogRepairInterruptedError`, which says whether the log may have changed.

[Repairing legacy log frontmatter](../../use/okf.md#repairing-legacy-log-frontmatter) describes the same repair as a command, with its limits.

### Replacing text across notes

`preview_replace` computes one replacement across the notes a request covers
and writes nothing. `apply_replace` takes the plan from that preview,
recomputes it, and writes each planned note that is still as the preview read
it. Matches cover each note's body and never its frontmatter. Each write
behaves like `edit`, OKF stamping and upkeep included.

```python { .fragment }
from markdown_vault_core import ReplaceRequest

request = ReplaceRequest(
    pattern=r"(\d{2})/(\d{2})/(\d{4})",
    replacement=r"\3-\2-\1",
    folders=("Journal",),
    regex=True,
)
preview = vault.writer.preview_replace(request)
# preview.notes: each note it would change, with a count and, for the first
# ten, a diff; preview.refused: notes it would leave alone, with the reason.
result = vault.writer.apply_replace(request, preview.plan)
# Each of result.notes is applied, skipped or refused.
```

`apply_replace` raises `StalePlanError` and writes nothing when the request
differs from the previewed one, or the plan is not one a preview returned;
preview again and apply the new plan. Otherwise it writes the notes that
still match their preview and leaves the rest as they are:

- a previewed note that changed since the preview is reported `skipped`, with
  the reason `changed since the preview; preview again to include it`, as is one that changes between the
  check and its own write;
- a note that now matches but that the preview did not list is reported
  `skipped`, with the reason `not in the preview; preview again to include it`;
- `result.missing` counts the previewed notes the request no longer covers,
  such as a note deleted from a folder it walks.

Preview again to cover the skipped notes.

A request covers at most 1,000 notes, reads at most 256 KiB per note and
8 MiB in total, changes at most 200 notes and makes at most 10,000
replacements. Past a bound, the request is refused with `InvalidRequestError`
rather than cut short. A regular expression gets 3 seconds across the whole
selection. A preview shows diffs for the first 10 changed notes, each cut at
3,000 characters; narrow `paths` or `folders` to see the rest.

<!-- vale off -->
::: markdown_vault_core.ReplaceRequest

::: markdown_vault_core.ReplacePreview

::: markdown_vault_core.PlannedNote

::: markdown_vault_core.NoteRefusal

::: markdown_vault_core.ReplaceResult

::: markdown_vault_core.NoteOutcome

::: markdown_vault_core.StalePlanError
<!-- vale on -->

## GraphFacet

Backlinks, outlinks, broken links, orphans, most-linked notes, and connection
paths.

<!-- vale off -->
::: markdown_vault_core.GraphFacet
<!-- vale on -->

## IndexFacet

Index build / reindex / embeddings (sync + async), readiness, and writer
status.

The vault doesn't watch its files. A program that does can skip the folders the
index leaves out, where a change makes no difference to what the vault finds:

```python { .fragment }
watched = [
    folder
    for folder in vault.source_dir.iterdir()
    if folder.is_dir() and not vault.index.leaves_out_folder(folder.name)
]
```

After a change, call `vault.index.reindex()`. It writes the index files, so don't
watch a folder that holds those.

<!-- vale off -->
::: markdown_vault_core.IndexFacet
<!-- vale on -->

## SummarizeFacet

Summaries of one or more notes, through `vault.summarizer`. Pass the backend
that `get_summarizer` builds as the `summarizer` of the `Vault`. `Summarizer` is
its type, for annotations; its members carry no promise.

<!-- vale off -->
::: markdown_vault_core.SummarizeFacet

::: markdown_vault_core.SummarizerSettings

::: markdown_vault_core.get_summarizer

::: markdown_vault_core.Summarizer
    options:
      members: false
<!-- vale on -->
