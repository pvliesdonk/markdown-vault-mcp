# Next release

<!-- notes-range-end: 587db0f2d91cbf658f2dacd923e17ca9744b6359 -->

<!-- RELEASE-SUMMARY NEXT START -->
A new write tool, `replace_text`, makes one change across many notes, by
literal text or regular expression, and shows the diff before it writes. A new setting picks what each note sends to
the embedding provider, so frontmatter stays keyword-searchable without being
embedded. A first build needs far less
memory on the SQLite and `numpy` vector stores, most of all on the default
streamed SQLite store. Per-folder conventions files move to the hidden name
`.conventions.md`; the old `_conventions.md` is still read. The server now
serves the OKF specification as a skill. On request, `read` returns a file's
SHA-256 without its body, and `stats` reports a clone that stopped reaching its
remote. On Windows a second process no longer writes beside a running server.
Nothing needs changing to upgrade, and nothing is rebuilt; see
[Upgrading](#upgrading) for the warnings to expect.
<!-- RELEASE-SUMMARY NEXT END -->

## Upgrading

No setting has to change, and the index and embeddings carry over as they
are. Read the steps that match your deployment:

- **If your vault keeps per-folder `_conventions.md` files and you never set
  `MARKDOWN_VAULT_MCP_CONVENTIONS_FILE`**, rename each one to
  `.conventions.md` when convenient. Until then the server still reads them
  and logs `conventions_legacy_filename_deprecated` once per folder. A later
  major release removes that fallback
  ([#1605](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1605)).
  If you set the variable to a name of your own, including `_conventions.md`,
  nothing changes.
- **If you use the default name and a folder already holds a note named
  `.conventions.md`**, it becomes that folder's conventions file and takes
  precedence over a `_conventions.md` there. It leaves search at the next
  reindex, which is the boot reindex unless you set
  `MARKDOWN_VAULT_MCP_BOOT_REINDEX=false`.
- **If you copy the PARA example conventions into a vault**, the files are now
  named `.conventions.md`, which a shell `*` glob skips. Copy them with
  `cp -R conventions/. /path/to/vault/`, as the
  [PARA guide](../use/para.md#folder-conventions) shows.
- **If you set `MARKDOWN_VAULT_MCP_EMBED_CONTEXT` to any value**, including the
  `false` that earlier example env files set, the server logs
  `embed_context_env_deprecated` at startup. Replace it with
  `MARKDOWN_VAULT_MCP_EMBED_INPUT`: `true` becomes `context+fields`, and
  `false` becomes leaving both unset. The old variable keeps working
  ([#2311](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2311)).
- **If you run on Windows and start a second server or an `admin` command
  against a running server's index or vector store**, it is now refused, as it
  already was on Linux and macOS
  ([#1923](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1923)).

**Clients:** reconnect to pick up the new `replace_text` tool (on a server
that is not read-only), the `okf-spec` skill, the new `include_content`
parameter on `read`, and the optional `remote` key in `stats`. No tool was
removed or renamed.

**State:** kept. The index semantics version is unchanged, so nothing
rebuilds. With your settings unchanged nothing is embedded again, because the
embedding input stays what it was; choosing a different
`MARKDOWN_VAULT_MCP_EMBED_INPUT` later re-embeds the vault once. The vector
stores write the same bytes as before.

**Security posture:** one write tool was added, `replace_text`. It is on
wherever the other write tools are, and `MARKDOWN_VAULT_MCP_READ_ONLY=true`
hides it with them. It writes only when called with `dry_run=false` and a plan
from a preview, and it runs a regular expression in a separate process that
stops after 3 seconds. No route or authentication default changed. With
`include_content=false`, `read` returns the SHA-256 of files over
the read limits, reading each in full on the server to compute it. `stats` now
tells clients, on read-only instances too, whether the clone's commits reach
its remote; it shows no remote address and no git output. By default the
embedding provider receives what it did before.

## Replace text across many notes

`replace_text` makes one textual change across many notes in one request. It
takes a literal string, or a Python regular expression whose capture groups
the replacement can use, and applies it to the notes named in `paths`, to
every note under `folders`, or both. Before, as the issue tracking the need
puts it, "In practice a vault-wide change means `search` to find candidates,
then `read` + `edit` per occurrence per note"
([#2031](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2031)). No
preview of the whole change existed.

A call previews unless told otherwise. With `dry_run` true, the default, it
returns a `plan` and lists the notes it is set to change, each with its count
of replacements and, for the first ten, a diff. It also lists the notes it
leaves alone. Nothing is written. Sending the same arguments with `dry_run=false` and that `plan`
writes the change. The server keeps no record of plans. Instead the plan
seals the arguments and the state of each previewed note, so a restarted
server accepts it too. With changed arguments or an altered plan the call
writes nothing and asks for a new dry run. Otherwise each note gets its own outcome:

- `applied`: the note is still as the preview showed it, and is written as
  `edit` writes it.
- `skipped`: the note changed since the preview, or the preview did not list
  it. It is left alone, and a new dry run covers it.
- `refused`: a note the server does not write, such as one inside a nested
  repository.

Only note bodies are matched; frontmatter is never touched. Literal matching
is exact, without the normalised fallback `edit` uses. A regular expression
runs in a separate process that stops after 3 seconds. Fixed bounds, such as
200 changed notes per request and 256 KiB per note, refuse a request instead
of truncating it. Folder walks leave out paths with a part starting with `.`.
On a git-backed vault the write makes one commit. No setting was added.

The account holder picked the options "Per-note outcomes" and "Body only"
([#2031](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2031#issuecomment-7239788112)).
For a stateless plan they picked "Go, lean rebuild (Recommended)"
([#2031](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2031#issuecomment-7241060214)).
For an apply that writes the unchanged notes and skips the changed ones they
picked "Per-note skip, follow-up PR"
([#2031](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2031#issuecomment-7243916494),
[#2592](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2592)). The
plan digest, the isolated regular-expression process with its time limit, the
refusing bounds and the preview default come from
[@salmonumbrella](https://github.com/salmonumbrella)'s
[#2187](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2187), credited
in each commit
([#2581](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2581),
[#2582](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2582),
[#2586](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2586),
[#2594](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2594)). See
[`replace_text`](../reference/tools/writer.md#replace_text).

## Choose what reaches the embedding provider

For each chunk of a note the embedding provider receives a text. Besides the
chunk itself, that text holds the note's title and the chunk's heading when
enabled, and on the first chunk the values of the frontmatter fields you made
searchable. Until now one setting decided both what keyword search indexes and
what the embedding provider receives. As the issue
[@salmonumbrella](https://github.com/salmonumbrella) filed put it,
"configuring `searchable_fields` for keyword search also enables contextual
embeddings and sends those configured scalar values on the first chunk"
([#2311](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2311)).

`MARKDOWN_VAULT_MCP_EMBED_INPUT` now makes that choice on its own:

- `body` sends the chunk text only.
- `context` adds the note's title and the chunk's heading.
- `context+fields` also adds the searchable-field values to each note's first
  chunk.

Keyword search and filters work the same under all three. Left unset, the
server keeps the earlier rule: `context+fields` when
`MARKDOWN_VAULT_MCP_EMBED_CONTEXT` is true or any searchable field is set, and
`body` otherwise. `EMBED_CONTEXT` is now a deprecated alias:
`EMBED_INPUT` wins when both are set, and `EMBED_CONTEXT=true` beside
`EMBED_INPUT=body` stops the server at startup. An unknown value also stops it
at startup. Changing what reaches the provider re-embeds the vault once on the
next start. Under `body`, or under `context` unless the title changed, an edit
to frontmatter alone sends nothing to the provider.

Asked how to settle the issue, the account holder picked the options
"Accept, one enum" and "Deprecated alias (Recommended)"
([#2311](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2311#issuecomment-7239787471)).
The change folds in the approach of
[@salmonumbrella](https://github.com/salmonumbrella)'s
[#2313](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2313), who is
credited in the commit
([#2576](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2576)). See
[Choose what reaches the embedding provider](../use/embeddings.md#choose-what-reaches-the-embedding-provider).

## A first build in much less memory

A cold build, the first indexing of a vault or a rebuild, used to hold several
copies of every vector while it stored them on the SQLite and `numpy` stores,
so its peak grew with the vault
([#1938](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1938)). Two
changes address it:

- The streamed SQLite store, the default, now checks and writes each note's
  vectors as the build hands them over, and keeps only the list of paths it
  has seen. "A cold build's peak at 32,520 notes falls from 2,267 MiB to
  137 MiB"
  ([#2575](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2575)).
- The `numpy` store and resident SQLite now build the matrix they search in one
  copy. "At 32,520 notes the cold build's peak falls from 3,459 to 1,442 MiB on
  numpy and from 3,219 to 1,201 MiB on resident SQLite"
  ([#2579](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2579)).

Both pull requests measured on one Linux host (16 threads, 125 GiB) with
Python 3.14.8 and a stand-in embedding provider, against the v7.0.0 release
commit. Building in one copy costs some time. For `numpy` and resident SQLite
the publish is "slower at deployed size, by about a tenth for numpy and a
quarter for SQLite"
([#2579](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2579)). At the
larger size the `numpy` publish got faster and the SQLite one "about an eighth
slower" ([#2579](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2579)).
PostgreSQL already streamed its publish and is unchanged. The stores write the
same bytes as before, so nothing needs rebuilding. For sizing advice see
[Choosing an embedding store](../use/embedding-stores.md#what-each-store-costs).

## Fewer requests to the embedding provider

The background flush and the `build_embeddings` pass now pack chunks from
several notes into one provider request, up to
`MARKDOWN_VAULT_MCP_EMBEDDING_BATCH_SIZE` (default `4`). Before, each note had
requests of its own, as the issue tracking it says: "Incremental indexing sends
one embedding-provider request per dirty document, even when one writer job
already holds a set of dirty paths"
([#1496](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1496)). When
a shared request fails, each note in it is retried alone, and a note waiting
for a retry is sent alone on later flushes. A reindex still embeds one note at
a time. No setting was added;
[Slow or CPU-only backends](../use/embeddings.md#slow-or-cpu-only-backends)
covers the batch size and the timeout on a slow provider. The change comes from
[@salmonumbrella](https://github.com/salmonumbrella)'s
[#2182](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2182), credited in
the commit
([#2573](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2573)).

## Conventions files are hidden by default

A conventions file holds authoring guidance the server hands to a client when
it writes into that folder. It is guidance for the server and its clients, not
a note anyone reads, yet its old name, `_conventions.md`, "sorts to the top of
a folder and shows up in file browsers, Obsidian's file explorer, and directory
listings"
([#1605](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1605)). The
default `MARKDOWN_VAULT_MCP_CONVENTIONS_FILE` is now `.conventions.md`. The
leading dot keeps it out of listings that skip dot files, and out of an
[OKF](../use/okf.md) bundle.

Under the default, a folder without a `.conventions.md` still reads its
`_conventions.md` and logs a deprecation warning once. A folder holding both
reads only `.conventions.md`. Both names stay out of search. `get_conventions`
reports the path of the file it read. The account holder picked
"Deprecate with a warning" for how long the fallback lives
([#1605](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1605#issuecomment-7239788532)).
The change re-lands [@salmonumbrella](https://github.com/salmonumbrella)'s
[#2177](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2177), credited in
the commit
([#2572](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2572)). See
[Folder conventions](../use/para.md#folder-conventions).

## The OKF specification as a skill

An assistant asked to write into an OKF bundle needs the format's rules. The
issue [@Fl0p](https://github.com/Fl0p) filed states the gap: "An agent that
writes into an OKF bundle through this server has no way to read the format it
is asked to follow, unless the client can open a web page"
([#2090](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2090)).

The server now serves the OKF 0.3 specification it follows as the `okf-spec`
skill, beside `vault-workflow`. A client that supports skills over MCP lists it
and loads it when needed; other clients see its files as resources, such as
`skill://okf-spec/SPEC.md`. The text is the specification as the Open
Knowledge Format project published it, with its Apache License 2.0 and a note
naming the exact revision. The skill is served when
`MARKDOWN_VAULT_MCP_OKF_MODE` is `auto` or `on`, and hidden when it is `off`.
The account holder picked "Accept, as a served skill" and "Vendor, keep
metadata MIT"
([#2090](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2090#issuecomment-7239788339)).
The way the skill ships the license and provenance comes from
[@Fl0p](https://github.com/Fl0p)'s
[#2094](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2094), whose
author is credited in the commit
([#2577](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2577)). See
[Reading the specification](../use/okf.md#reading-the-specification).

## A file's etag without its body

`read` takes a new parameter, `include_content`. With `include_content=false`
it returns only the path, `size_bytes`, `modified_at` and `etag` of a note or
an allowed attachment, whatever its size. The read limits do not apply. The
etag value is unchanged, and its documentation now names it: the lowercase hex
SHA-256 of the file's raw bytes, frontmatter included. `section` and
`revision` cannot be combined with it. Python callers get the same through
`ReaderFacet.read_etag`, which returns a `FileEtag`.

The need came from the issue [@salmonumbrella](https://github.com/salmonumbrella)
filed: "Avoid sending the file body just to obtain its identity"
([#2124](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2124)). The
account holder picked the option "Accept narrowed"
([#2124](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2124#issuecomment-7239786071)).
It kept the hash without the body and dropped the issue's portable references
and git hints.
[@salmonumbrella](https://github.com/salmonumbrella)'s
[#2168](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2168) shaped the
change and is credited in the commit
([#2574](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2574)). See
[`read`](../reference/tools/reader.md#read).

## `stats` reports a clone that stopped reaching its remote

Before this release, as the issue tracking it says, "An operator running a
managed-git deployment has no way, from the server, to tell whether the
clone's commits are reaching the remote"
([#1293](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1293)). Write
results already carried a `remote` object when a push or pull went wrong. The
`stats` tool and the `stats://vault` resource now carry the same object, with
its `state`, `reason`, `since` and `detail`, so a monitor sees the problem
without making a write. The key is absent when the server knows of no problem.
It covers failed and rejected pushes, pulls left with unresolved
conflicts, and uncommitted changes found at startup. Neither surface runs git;
both report what the server last observed, and a restart clears it. The
account holder picked "Yes: stats, failures only"
([#1293](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1293#issuecomment-7239787791)).
The wiring and tests come from
[@salmonumbrella](https://github.com/salmonumbrella)'s
[#2165](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2165), credited in
the commit
([#2571](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2571)). See
[When the clone stops reaching its remote](../use/git-integration.md#when-the-clone-stops-reaching-its-remote).

## Windows refuses a second writer

Only one process at a time writes an index or a vector store. Linux and macOS
enforce that with a lock, but on Windows the lock "locks nothing"
([#1923](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1923)), so
nothing stopped a second server or an `admin index` run from writing beside a
running server. Windows now takes a lock too. A second server starts with the
vault unavailable, and an `admin` command stops before writing, naming the
process that holds the lock. After a crash, Windows may take more than a few
seconds to release the lock. If the filesystem cannot lock, the writer
proceeds unlocked and logs `writer_lock_skipped` at DEBUG. The tests run
against a stand-in for the Windows locking call; the pull request lists what
was not checked on Windows itself. The account holder picked "Adopt, fake-only tests"
([#1923](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1923#issuecomment-7239786263)).
The change reworks [@salmonumbrella](https://github.com/salmonumbrella)'s
[#2170](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2170), credited
in the commit
([#2570](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2570)). See
[One process writes an index](../use/storage.md#one-process-writes-an-index).

## For Python library users

`ReaderFacet.read_attachment_bytes` returns an attachment's raw bytes. The
download link now uses it, where it used to encode the file to base64 and
decode it again, "roughly 1.33x peak memory for the intermediate string, none
of which reaches the caller"
([#1241](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1241)). The
saving was not profiled. The MCP `read` tool still returns attachments as
base64. The accessor and its tests come from
[@salmonumbrella](https://github.com/salmonumbrella)'s
[#2167](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2167), credited in
the commit
([#2569](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2569)). See
[Facets](../reference/api/facets.md).

`ProjectConfig.embed_context` is now `None` when `EMBED_CONTEXT` is unset,
where it was `False`
([#2576](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2576)).
