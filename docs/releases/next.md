# Next release

<!-- notes-range-end: 7dab1a4a729c6c7a290c51688415ab4ffd6bba2a -->

<!-- RELEASE-SUMMARY NEXT START -->
By default the server no longer serves dot paths such as `.obsidian/`,
`.trash/` or `.claude/`, and it never serves `.git`. This covers clients, the
index, the watcher and the OKF audit alike. A new setting,
`MARKDOWN_VAULT_MCP_NO_ACCESS`, reopens a dot folder a vault serves on
purpose. `OKF_WRITE` now only stamps provenance. Upkeep of `log.md` and
`index.md` has grants of its own, and generated listings cover only the
folders you designate. One walk of the vault now feeds `list_documents`,
generated listings, citations and the bundle export, so notes that search
leaves out still appear there. A new tool,
`okf_navigation`, serves a folder's listing. `EXCLUDE` is renamed
`INDEX_EXCLUDE` and governs retrieval only. Writes report missing required
fields, and `get_index_status` says when its skip list may be out of date.
Several of these changes need action on upgrade, above all for `OKF_WRITE`
users and vaults that serve a dot folder; see [Upgrading](#upgrading).
<!-- RELEASE-SUMMARY NEXT END -->

## Upgrading

The steps below change what clients can reach and what the OKF upkeep does.
Read the ones that match your deployment:

- **If you set `MARKDOWN_VAULT_MCP_OKF_WRITE=true` to keep `log.md` and
  `index.md` current**, it now stamps provenance and nothing else. To keep the
  upkeep you had, also set `MARKDOWN_VAULT_MCP_OKF_MAINTAIN_LOG=true`,
  `MARKDOWN_VAULT_MCP_OKF_MAINTAIN_INDEX=true` and
  `MARKDOWN_VAULT_MCP_OKF_GENERATED_INDEXES=**`. Without a designation the
  index grant regenerates nothing, and startup logs
  `okf_generated_indexes_empty` at WARNING
  ([#2624](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2624),
  [#2627](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2627)).
- **If clients write, edit, rename or delete an `index.md` that the server
  maintains**, those calls are now refused while `OKF_MAINTAIN_INDEX` covers
  that folder. Edit the root `okf_version` declaration on disk; regeneration
  keeps it
  ([#2630](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2630)).
- **If you set `OKF_WRITE=true` under the default `OKF_MODE=auto` on a vault
  with no `okf_version` declaration**, the server now stamps there too, and
  removing the declaration no longer switches stamping off
  ([#2614](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2614)).
- **If your server is writable and `OKF_MODE` is not `off`**, clients now see
  the `okf_verify` tool, which used to need `OKF_WRITE`. Set
  `MARKDOWN_VAULT_MCP_OKF_VERIFY=off` to keep it hidden
  ([#2624](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2624)).
- **If a script tests for an `okf` key in `stats` to detect a bundle**, that
  key is now always present. Read `okf.capabilities.read_semantics.active`
  instead ([#2631](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2631)).
- **If your vault serves notes under a dot folder on purpose**, such as a
  vault rooted at a home directory that serves `.claude/projects/*/memory`,
  those notes are now closed by default. Set `MARKDOWN_VAULT_MCP_NO_ACCESS` to
  the paths that should stay closed. The value replaces the default list
  instead of adding to it, and patterns match from the vault root, so list
  nested forms too: `.obsidian/**,*/.obsidian/**,.trash/**,*/.trash/**`. An
  empty value counts as unset. See
  [Reopening a dot folder](#reopening-a-dot-folder).
- **If clients read or edited `.obsidian/`, `.trash/` or a `.conventions.md`
  file through note tools**, they now get "not found" for reads and a refusal
  for writes. Edit conventions files outside the server; `get_conventions` and
  write results still deliver them
  ([#2618](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2618)).
- **If clients pass a path with a `..` segment**, including one that stays
  inside the vault, it is now refused. Pass the plain vault-relative path
  ([#2611](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2611)).
- **If you set `MARKDOWN_VAULT_MCP_EXCLUDE`**, rename it to
  `MARKDOWN_VAULT_MCP_INDEX_EXCLUDE` when convenient. The old name still works
  and logs `exclude_env_deprecated` at WARNING. Setting both to different
  patterns fails at startup
  ([#2610](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2610)).
- **If your exclude patterns keep notes inside an OKF bundle root out of the
  audit, the generated listings or the export**, they no longer do.
  `okf_validate` now audits those notes, so its conformance figures can drop.
  Generated `index.md` listings, `okf_navigation`, `find_citing_notes` and the
  bundle export now include them, and regenerating a listing can write an
  `index.md` into an excluded folder. To keep a file out, move it outside the
  bundle root, give it or a folder holding it a name starting with `.`, or
  close it with `NO_ACCESS`. A dot name also hides the file from clients by
  default
  ([#2555](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2555),
  [#2649](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2649),
  [#2656](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2656)).
- **If you rely on the templates folder showing up in `list_documents`,
  `okf_validate`, `find_citing_notes` or a generated listing**, it no longer
  does. The templates folder is vault metadata now. `search` still returns
  templates unless `INDEX_EXCLUDE` covers them
  ([#2639](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2639),
  [#2645](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2645),
  [#2650](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2650)).
- **If you alert on log events**, two were renamed:
  `dirty_path_read_failed` is now `dirty_path_refresh_failed`
  ([#2083](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2083)), and
  `okf_write_inert` is now `okf_grants_inert`
  ([#2624](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2624)). A
  failed save of the change-tracking file no longer turns `get_index_status`
  to `failed`; it logs `tracker_state_save_failed` at WARNING and sets
  `skipped_files_stale_since`
  ([#2629](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2629)).

**Clients:** reconnect to pick up the new `okf_navigation` tool (on a server
whose `OKF_MODE` is not `off`), `okf_verify` on every writable server whose
`OKF_MODE` and `OKF_VERIFY` are not `off` (the defaults included), the
`state` field in `list_documents`, the `complete` field in
`find_citing_notes` and `okf_validate`, `missing_required_fields` in write
results and `skipped_files_stale_since` in `get_index_status`. No tool was
removed or renamed. A listed note is no longer always searchable: check its
`state`.

**State:** kept, apart from one keyword-index rebuild. The index semantics
version is unchanged. Under the default `OKF_MODE=auto` the server now always
indexes `type`, `status` and `stale_after`, so a vault that did not index them
before, such as one that declares no `okf_version`, rebuilds its keyword index
once on the first start. Embeddings of unchanged notes survive it
([#2614](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2614)). The
next reindex, including the one at boot, also drops rows and vectors that an
earlier release stored for paths the server no longer serves, or under a `..`
or `.` spelling of a path
([#2612](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2612),
[#2623](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2623)). With
`OKF_MAINTAIN_INDEX` on, regenerating a listing can create an `index.md` in an
excluded folder
([#2649](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2649)).

**Security posture:** by default every dot path is now closed to clients,
the index and the watcher. `.git` stays closed in any letter case whatever
the setting says. In 7.1, `.obsidian/**` in `EXCLUDE` did not stop a client
from reading or writing files there by exact path, plugin files included
([#2602](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2602)). A
path with `..` is refused. If you set `NO_ACCESS` to re-serve a dot folder,
close `.obsidian` there yourself. `INDEX_EXCLUDE` is not an access control:
excluded notes now appear in generated listings, `okf_navigation`,
`find_citing_notes` and the bundle export; use `NO_ACCESS` to keep a path from
clients and from OKF. `okf_verify` is now listed on every writable server
under the default `OKF_MODE=auto` unless `OKF_VERIFY=off`; its default
`elicit` mode fails closed when the client cannot ask the human or the
human declines. Under `OKF_MAINTAIN_INDEX`, clients can no longer change a
designated listing. No authentication setting or HTTP route was added.

## What the server serves

The server now decides once which paths exist, and every layer above it
follows. By default it serves no dot path, meaning any path with a segment
that starts with `.`: `.obsidian/`, `.trash/`, `.claude/` and
`.conventions.md` among them. It never serves `.git`. MCP clients, the index
(search, listings, the link graph and embeddings), the file watcher and the
OKF audit all see only that set
([#2618](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2618),
[#2623](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2623),
[#2625](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2625),
[#2635](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2635)).

The issue that started it probed 7.1 with `.obsidian/**` excluded. `search`
returned `.git/notes.md`, and `read` returned files under `.obsidian/`,
including a plugin's `data.json`, which the issue notes "often" holds API
keys. Writing `.obsidian/plugins/evil/main.js` and
`.obsidian/community-plugins.json` both succeeded, because "`js` and `json`
are in the default attachment allowlist." The exclude setting "is a retrieval
filter and does not stop exact-path access"
([#2602](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2602)).
The probe did not test whether a planted plugin would run. The account holder
chose the default ("All dot path is probably better") and, on the layering,
wrote "if the (storage) backend decided something didn't exist. Then it
cannot exist for higher layers"
([#2602](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2602)).

What a client sees:

- A read of a closed path answers as for a missing path, whether or not a
  file is there. A history or diff comes back empty.
- A write, edit, append, delete, rename, `move_folder`, `replace_text` or
  `fetch` destination aimed at one is refused with "is closed to clients: the
  server does not serve it. Pass a different path". The message names no
  pattern. The `okf_*` folder tools and the transfer links refuse closed
  paths too, and a transfer link redeemed after its path was closed answers
  410.
- `get_history` leaves closed paths out of `paths_changed`; the commit and
  its message still show.
- A path is judged by its spelling and by where it really points, so a
  plainly named symbolic link into `.obsidian/` is closed too. Patterns match
  in any letter case, so `.GIT/config` is closed
  ([#2634](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2634)).
- `move_folder` moves a folder as a whole, taking its closed files such as
  `.DS_Store`, `.gitkeep` or a `.conventions.md` along unchanged. It refuses
  before moving anything if either end is closed.
- `get_conventions` still serves conventions files, and git still works in
  `.git/`. Both are vault metadata the server uses for itself.
- A download link for a dot-folder bundle scope, such as
  `okf-bundle:.drafts`, is now rejected as a missing folder.

A dot path you re-serve is still never an OKF bundle member. See
[What an authenticated caller can reach](../security-model.md#what-an-authenticated-caller-can-reach).

### Reopening a dot folder

Closing every dot path would have broken the case
[@michael-denyer](https://github.com/michael-denyer)'s
[#828](https://github.com/pvliesdonk/markdown-vault-mcp/pull/828) delivered:
a vault rooted at a home directory that serves notes under `.claude/`. The
account holder's answer was "'Every dot-path' was intended to be safe
default. Overriding was in my mind still possible. If that is not possible.
Then we need an override setting"
([#2602](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2602)).

`MARKDOWN_VAULT_MCP_NO_ACCESS` takes comma-separated glob patterns of paths
the server does not serve, matched like `INDEX_EXCLUDE`
([#2634](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2634)):

- Unset, it closes every dot path.
- Set, it replaces that default instead of adding to it. `.git` is always
  added. To keep the default and close one more folder, list
  `.*,*/.*,private/**`.
- An empty value counts as unset and keeps the default.
- A pattern without a leading `*/` matches from the vault root. The
  `.obsidian/**,.trash/**` example in the docs closes the top-level folders but leaves
  a nested `notes/.obsidian/` served; add `*/.obsidian/**` for those. Once
  the list is set, `.conventions.md` files are closed only if a pattern names
  them.
- A served dot folder below a non-dot top-level folder, such as
  `notes/.drafts/`, is picked up by scans but not by the file watcher
  ([#2625](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2625)).

Nothing is refused at startup, and the configuration resource does not
reveal the list. When a client hits a closed path, the server logs
`client_path_closed` at INFO. See
[Configuration: Vault](../reference/configuration.md#vault).

### One spelling per note

A client path with a `..` segment is now refused, even one that stays inside
the vault, because a `..` after a symbolic link need not lead where its
spelling suggests. The server drops `.` segments, repeated
slashes and a leading `./`. What remains is the note's one identity in write
results, index rows and embeddings
([#2611](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2611)). As
the issue showed, a write to `sub/../z.md` succeeded and
`list_documents` then listed "both `sub/../z.md` and `z.md`"
([#2605](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2605)). The
next reindex drops index rows stored under such spellings
([#2612](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2612)).

## OKF upkeep, granted one action at a time

In 7.1 one setting did three jobs. As the tracking issue put it, "`OKF_WRITE`
setting couples provenance stamping, verification availability and
reserved-file maintenance into one switch, and nothing reports which
capabilities are configured or in effect"
([#2380](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2380)). The
account holder chose to take the breaking change: "Take the break"
([#2380](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2380)).

Each action now has its own grant, off by default, and none turns on another.
Each requires `OKF_MODE` to be `auto` or `on`; pairing one with
`OKF_MODE=off` is a configuration error.

| Setting | Default | What the server does |
|---|---|---|
| `MARKDOWN_VAULT_MCP_OKF_WRITE` | `false` | Stamps provenance on each concept it writes, and nothing else. |
| `MARKDOWN_VAULT_MCP_OKF_MAINTAIN_LOG` | `false` | Appends to the folder's `log.md` after writes and edits, in every folder. |
| `MARKDOWN_VAULT_MCP_OKF_MAINTAIN_INDEX` | `false` | Regenerates the folder `index.md` files that `OKF_GENERATED_INDEXES` designates, after writes, deletes, renames and folder moves. |
| `MARKDOWN_VAULT_MCP_OKF_GENERATED_INDEXES` | unset | Comma-separated folder patterns: `.` is the root, `*` one folder name, `**` any depth with the root included. Unset designates nothing. |

Designation starts empty, so hand-written listings stay as they are unless
you name their folders. In 7.1 the maintainer "accepts a client edit to an
index and may replace it on a later note write"
([#1419](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1419)). Now,
while the server maintains a designated listing, a client `write`, `edit`, `append`, `delete`, `rename`, upload or
`replace_text` aimed at it is refused, and the server logs
`okf_generated_listing_refused` at INFO. Authored listings and every `log.md`
stay writable. Edits made on disk, in Obsidian or through a git pull are not
refused; they last until the next regeneration
([#2627](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2627),
[#2630](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2630)). An
explicit `okf_generate_index` call is not limited by the designation.

A grant now runs whatever the root `index.md` declares. In 7.1, under `auto`,
the server's own actions followed the declaration call by call. A client
could bypass the tier invariant by writing a note with a fresh `human:` review
while the declaration was briefly removed
([#2487](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2487)).
Now nobody who can write to the vault can switch the server's actions off by
editing that file. Under `auto`, a declaration turns read semantics on for
the life of the process and never off. A grant never turns read semantics on;
set `OKF_MODE=on` for that. The server never writes an `okf_version` itself
([#2614](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2614)).

`okf_verify` follows the write policy instead of the stamping switch: it is
listed on any writable server whose `OKF_MODE` and `OKF_VERIFY` are not
`off` ([#2624](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2624)).

### Checking what is in effect

In 7.1 "an operator cannot tell from the server whether `OKF_WRITE` is in
effect" ([#1432](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1432)).
A capability report now answers that. It sits under `okf_capabilities` in the
`config://vault` resource and under `okf.capabilities` in `stats` and in
`markdown-vault-mcp stats --json`
([#2631](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2631)). Each
entry reports whether it is configured and in effect, with a reason:
`okf_mode_off`, `not_granted` or `verify_off`, `read_only`, `no_designation`
or `active`. `read_semantics` reports `okf_mode_on`, `declared`,
`not_declared` or `okf_mode_off`. The `maintain_index` entry also lists the
designated patterns. The server instructions now name the designated
patterns and tell the agent which `log.md` and `index.md` files to leave to
the server.

Startup logs say what a setting combination leaves undone:
`okf_write_stamping_only` at WARNING when `OKF_WRITE` is on without either
upkeep grant, `okf_generated_indexes_empty` at WARNING when the index grant
has no designation, `okf_generated_indexes_inert` at INFO for a designation
without the grant, and `okf_grants_inert` at INFO on a read-only vault.

[@salmonumbrella](https://github.com/salmonumbrella)'s contributed
[#2202](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2202), [#2210](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2210), [#2218](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2218) and [#2227](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2227)
were rebuilt here; #2627, #2630 and #2631 credit the author in their
commits. See
[The server's own OKF actions](../use/okf.md#the-enforced-write-layer),
[Choosing which listings are generated](../use/okf.md#choosing-which-listings-are-generated)
and [Checking what is in effect](../use/okf.md#checking-what-is-in-effect).

## One inventory of the bundle

In 7.1, listings and the export enumerated what search admits. As the epic
tracking it put it, "An untyped or malformed Markdown file can exist in a
bundle without appearing in its searchable population. Navigation and export
enumerate that searchable population"
([#1442](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1442)). A
single walk of the vault's storage now decides which notes and attachments
exist, and the index supplies only metadata and retrieval state
([#2639](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2639),
[#2640](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2640)). The
templates folder is vault metadata and is never part of the walk. Nothing
needs switching on.

**`list_documents`** lists from the walk, then leaves out `INDEX_EXCLUDE`
matches. Each note carries a `state`
([#2645](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2645)):

- `searchable`: search can return it.
- `not_indexed`: not taken into the index yet.
- `not_admitted`: missing a frontmatter field the vault requires for search.
- `malformed`: its frontmatter does not parse.
- `unreadable`: not readable as text.
- `unavailable`: the vault's storage could not be read where it was.

A `not_indexed` or `not_admitted` note carries the frontmatter read from its
file and the title search would give it. Filters match it like any note.
Before the index is built, the tool lists every note as `not_indexed`
instead of returning an empty list
([#2648](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2648),
[#2649](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2649)). See
[`list_documents`](../reference/tools/reader.md#list_documents).

**Generated `index.md` listings**, from `okf_generate_index` or the index
grant, are built from the walk. Excluded notes and notes missing a
required field are listed. A note whose frontmatter does not parse is listed by file
name with no description. An excluded folder gets a pointer and its own
`index.md`. Dot paths and the templates folder are never listed. When the
walk cannot read every folder, the tool fails before its first write with an
error worth retrying, and upkeep leaves the listing unchanged
([#2649](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2649)).
Generated listings walk the vault: in the pull request's words, "A
root-designated vault pays the whole-vault walk on every write into it."

**`find_citing_notes`** now covers every served note, including excluded
ones, notes not indexed yet and notes missing a required field. A new
`complete` field is false when a folder, or a note outside the index that
declares the resource, could not be read
([#2650](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2650)). See
[Find notes citing a source](../use/okf.md#find-notes-citing-a-source).

**The bundle export** (`create_download_link` with `okf-bundle` or
`okf-bundle:<folder>`) takes every note and attachment the walk serves in
scope. Excluded notes and notes missing a required field are now part of it,
as are notes with malformed frontmatter or non-UTF-8 text. Notes with an index row get
their wikilinks rewritten as before; every other note is copied byte for
byte. When part of the bundle cannot be read, the download answers a
503, which a client may retry, with "part of the bundle could not be read; retry shortly"
([#2656](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2656)). See
[Exporting a bundle](../use/okf.md#exporting-a-bundle).

**`okf_navigation`** is a new read-only tool that returns a folder's
navigation. When the folder has an `index.md`, it returns that file exactly
as stored (`source: "authored"`). Otherwise it builds a listing by the rule
generated listings use, without writing it (`source: "synthesized"`), with
`entries` naming each note or subfolder, its title and description. It is
hidden when `OKF_MODE=off`
([#2657](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2657)). See
[Browsing a folder's navigation](../use/okf.md#browsing-a-folders-navigation)
and [`okf_navigation`](../reference/tools/reader.md#okf_navigation).

**`okf_validate`** gains `nested_bundle_roots`, the folder `index.md` files
that carry frontmatter, and `retrieval_policy.index_excluded`, the audited
notes the exclude settings keep out of search. Neither changes a conformance
count. A `complete` flag says whether the walk reached every folder
([#2658](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2658)). The
audit no longer reads the templates folder
([#2639](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2639)). See
[Audit](../use/okf.md#1-audit).

**The `create_from_template` prompt**, called without a template name, now
lists the templates folder from disk, so `INDEX_EXCLUDE` can keep templates
out of search without hiding them here. If the folder cannot be listed, the
prompt tells the model to ask the user for the template's name
([#2632](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2632),
[#2646](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2646)).

The account holder chose the full inventory for this release and that
`list_documents` reads from it before applying `INDEX_EXCLUDE`
([#1442](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1442)).
[@salmonumbrella](https://github.com/salmonumbrella)'s contributed work is
credited in the commits of #2640, #2656 and #2657.

## What exclusion means, and required fields

The old `EXCLUDE` name did not say what a file was excluded from. On the
split the account holder wrote: "Semantically 'excluded' triggers 'excluded
from what? The vault, the index, embedding?'"
([#1610](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1610#issuecomment-5855519152)),
and later agreed on the name: "Index"
([#1610](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1610#issuecomment-7252627450)).

`MARKDOWN_VAULT_MCP_INDEX_EXCLUDE` is retrieval policy: the index, search,
`list_documents`, embeddings and the link graph skip a matched file. Tools
given its exact path still read and write it, and OKF bundle membership never
depends on it. `MARKDOWN_VAULT_MCP_EXCLUDE` stays as a deprecated alias. The
library field `exclude_patterns`, the `config://vault` key and the install
screen's saved value keep their names
([#2610](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2610)).

The OKF audit no longer treats exclude patterns as a whitelist. With the
skip, "a bundle with a malformed concept inside an excluded folder was
reported as conformant"
([#2555](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2555), by
[@salmonumbrella](https://github.com/salmonumbrella)). On a large excluded
tree inside the bundle root the audit now reads those files too, which takes
time. See [Audit](../use/okf.md#1-audit).

**Writes report missing required fields.** A live test found that an
`append` with `create_if_missing=True` "created a note with no `title` and
reported `{"created": true}`. The note was then invisible to every
index-backed tool"
([#1606](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1606)), and
7.1 still accepted such writes without a word. With
`MARKDOWN_VAULT_MCP_REQUIRED_FIELDS` set, such a write still lands. When it
creates a note without a required field or drops one, its result now names
them in `missing_required_fields`. This covers `write`, `edit`,
`append`, `fetch` to a `.md` path and the note-upload answer. The key is
absent when nothing is missing, and an edit to a note that already lacked the
field reports nothing. The server logs `write_missing_required_fields` at
INFO. Only key presence is checked
([#2655](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2655)). The
account holder chose reporting over refusal, having written that required
fields "may be considered a form of technical debt."
([#1610](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1610#issuecomment-7272949516)).
The changelog lists
[#2633](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2633) as a
breaking change that refused such writes. That refusal never shipped: #2655
replaced it with the reporting above before this release.

**Find untyped notes.** On an active OKF bundle, `search` and
`list_documents` accept `filters={"type": null}`. It matches a note whose
`type` is absent, null, empty, or not a string, and never `index.md`,
`log.md` or a dot path. Null on any other key raises an error. On
`list_documents` it also finds untyped notes that are `not_indexed` or
`not_admitted`; on `search` it finds searchable notes only. The filter is
[@salmonumbrella](https://github.com/salmonumbrella)'s
[#2199](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2199), merged
with changes from the maintainer. See
[What the metadata means](../use/okf.md#what-the-metadata-means).

## Index status you can trust

**`skipped_files` follows refreshes.** `get_index_status.skipped_files` now
updates after each index refresh. A note missing a required field or with
malformed YAML appears without waiting for a full scan, and a note that was
fixed or moved away drops out. The issue's live test found an untitled
note left out of the index while `skipped_files` stayed empty
([#1606](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1606)).
The change is [@salmonumbrella](https://github.com/salmonumbrella)'s
[#2083](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2083), merged
with changes from the maintainer. Status
reads still do not wait for pending writes.

**`skipped_files_stale_since`** is a new `get_index_status` field. It is
`null` while `skipped_files` is current, and otherwise the UTC time a refresh
first failed to read or save skip status, or a build or reindex failed to
save its state. A build or reindex that saves its state and reads every
folder resets it. It lives in memory, so a restart resets it too
([#2621](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2621),
[#2629](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2629)). A
failed status update never holds up the refresh: the note's embedding update
goes ahead and the next full scan repairs the entry.

**A full scan survives a failed state save.** In 7.1 the save error
"propagates out of the scan after the keyword index has been rebuilt"
([#2617](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2617)).
Status turned `failed` and the next boot rebuilt cold. Now `build_index` and
`reindex` keep the index they built and log `tracker_state_save_failed` at
WARNING. That also sets the stale marker. Only an `OSError` from the save is absorbed
([#2629](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2629)).

**A transient read failure during a full build is retried.** A note whose
read failed during `build_index` stayed out of the index "until its content
changes" ([#2604](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2604)).
The next reindex now parses it
([#2620](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2620)).

New WARNING events: `skip_status_read_failed`, `skip_status_update_failed`
and `tracker_state_save_failed`. The last one means the state file cannot be
written, as on a full disk; the server keeps serving, but its change
baseline does not advance.

## For Python library users

The top-level `markdown_vault_mcp` import surface is unchanged.

- `VaultSettings.no_access_patterns` sets the served set, and `Vault` gains
  a `path_policy` property. Facet reads of a closed path return
  `None` or raise `DocumentNotFoundError`; writes and `..` paths raise
  `InvalidRequestError`
  ([#2611](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2611),
  [#2618](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2618),
  [#2634](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2634)).
- `VaultSettings` gains `okf_maintain_index`, `okf_maintain_log`,
  `okf_generated_indexes` and `okf_verify`. `VaultSettings(okf_write=True)`
  alone no longer keeps `log.md` or `index.md`, and
  `effective_indexed_fields()` no longer takes `okf_active`. `Vault` gains
  `okf_capabilities()` and `okf_stats_report()`
  ([#2614](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2614),
  [#2624](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2624),
  [#2631](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2631)).
- `ReaderFacet.list_documents` returns `ListedNote`, a `NoteInfo` with a
  `state`. New: `ReaderFacet.list_served_content`, `ReaderFacet.okf_navigation`
  returning `FolderNavigation`, and the `ContentEnumerator` protocol
  ([#2639](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2639),
  [#2645](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2645),
  [#2656](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2656),
  [#2657](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2657)).
- `WriteResult` and `EditResult` gain `missing_required_fields`, `None` when
  nothing is missing
  ([#2655](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2655)).
