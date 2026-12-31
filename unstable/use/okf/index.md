# Open Knowledge Format (OKF) with markdown-vault-mcp

[Open Knowledge Format](https://github.com/open-knowledge-format/open-knowledge-format) (OKF) is a vendor-neutral convention for a folder of markdown files that serves as curated context for AI agents. A bundle is a directory of notes with YAML frontmatter: one concept per file, the file path as the concept identity, and a small set of frontmatter fields that describe each note's type, lifecycle, provenance, and trust. This guide shows how markdown-vault-mcp recognises OKF bundles, what it does with the metadata, and how to move an existing vault into the format.

Note

OKF support is read-only by default. Recognising a bundle only ever adds annotations and advice; it never changes your files. The migration tools that do change files are explicit, and this guide covers them near the end.

Example pack

The [`examples/okf/`](https://github.com/pvliesdonk/markdown-vault-mcp/tree/main/examples/okf/) directory ships a declaration index, typed note templates (`Concept`, `Capture`), and a prompt pack (author a concept, verify a note, triage stale content, migrate a vault) that you can copy into your vault and prompt folders.

## How the server recognises a bundle

The server treats a vault as an OKF bundle when the root `index.md` declares a version in its frontmatter:

```
---
okf_version: "0.3"
---
# My bundle
```

This declaration travels with the vault, so the same bundle behaves the same way here and in other OKF tools. The server reads every bundle by the rules of OKF 0.3, whatever version it declares, so a bundle that still declares `0.2` is read as 0.3. For a version it does not know, such as a later release, the server logs an `okf_unknown_version` warning and reads the bundle anyway. The `MARKDOWN_VAULT_MCP_OKF_MODE` environment variable controls how the server responds to it:

Files and folders whose names start with `.`, such as `.drafts/` or `.notes.md`, are not part of the bundle, as OKF 0.3 says. By default the server does not serve them at all; an operator who serves some of them through `MARKDOWN_VAULT_MCP_NO_ACCESS`, such as `.claude/`, makes them vault files that search can find. The server never treats them as bundle content, though: their results carry no `okf` annotation and match no OKF filter, and the `stats` tool leaves them out of its `okf` counts. `okf_validate` and the export pass over them. Generated `index.md` listings never link or create them, and the write layer neither stamps them nor keeps a `log.md` or `index.md` for them. Membership goes by a path's name, not by where it leads on disk. Through a plain-named symbolic link into such a folder, the files behind it count as bundle content under that name, so a vault whose dot folders must stay out of the bundle should hold no such link. To keep a file out of a bundle, give it, or a folder that contains it, a name starting with `.`.

| Value            | Behaviour                                                                                                                                      |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| `auto` (default) | Apply OKF read semantics once the root `index.md` declares `okf_version`, and keep them on until the server restarts.                          |
| `off`            | Never apply OKF semantics, and hide the OKF tools. Use this if your frontmatter happens to use keys such as `status` for an unrelated purpose. |
| `on`             | Force OKF semantics even without a declaration. Use this for a bundle you consume but do not own.                                              |

Under `auto`, a declaration turns OKF read semantics on and never off while the server runs. A declaration you add while the server is running takes effect on the next call, and OKF filters and the `type` tag work at once, without a restart or a reindex. Removing the declaration, or saving a root `index.md` whose frontmatter does not parse, leaves read semantics on until the next restart, so a file you are halfway through editing does not switch OKF off and on. Under `auto` the server indexes `type`, `status` and `stale_after` as tag fields whether or not the vault declares OKF, so they appear in `stats` as indexed fields on every vault; indexing a key gives it no OKF meaning. On a vault that did not index them before, the first start after upgrading rebuilds the keyword index once for that reason.

Check the current state through the `config://vault` resource. `okf_active` reports whether read semantics are on, and `okf_declared_version` what the root `index.md` declares right now, so after a removed declaration the first is true and the second is null.

### Checking what is in effect

`config://vault` reports each OKF capability under `okf_capabilities`, and the `stats` tool reports the same object as `okf.capabilities`, as does `markdown-vault-mcp stats --json`. All three come from the same builder, so they report the same thing. The `okf` section of `stats` is present even when read semantics are off; it then carries the capabilities and nothing else. For a writable vault that grants stamping and index upkeep but designates no listing, and declares no `okf_version`:

```
{
  "read_semantics": {"active": false, "reason": "not_declared"},
  "stamp": {"configured": true, "effective": true, "reason": "active"},
  "maintain_index": {"configured": true, "effective": false, "reason": "no_designation", "generated_indexes": []},
  "maintain_log": {"configured": false, "effective": false, "reason": "not_granted"},
  "verify": {"configured": true, "effective": true, "reason": "active"}
}
```

`stamp`, `maintain_index` and `maintain_log` are your three grants, and `verify` is whether the `okf_verify` tool is listed. `configured` is your setting: the grant, or for `verify` an `OKF_VERIFY` other than `off`. `effective` says whether the capability runs now, and `reason` names the first thing that stops it, checked in this order:

| Reason           | Meaning                                                                                                |
| ---------------- | ------------------------------------------------------------------------------------------------------ |
| `okf_mode_off`   | `OKF_MODE=off` vetoes every OKF capability.                                                            |
| `not_granted`    | The grant is off.                                                                                      |
| `verify_off`     | `OKF_VERIFY=off` hides `okf_verify`.                                                                   |
| `read_only`      | The vault is read-only, so the server changes nothing.                                                 |
| `no_designation` | Index upkeep is granted, but `OKF_GENERATED_INDEXES` designates no listing, so nothing is regenerated. |
| `active`         | The capability is in effect.                                                                           |

The declaration never appears as a reason, because a grant runs whatever the root `index.md` says. `read_semantics` is reported apart for the same reason: it follows `OKF_MODE` and the declaration, never a grant. Its reason is `okf_mode_on`, `declared` (a declaration was read since the server started, even if it is gone now), `not_declared` or `okf_mode_off`.

`okf_write_configured` and `okf_write_effective` on `config://vault`, and `write_configured` and `write_effective` in an active `stats` section, are kept for compatibility. They repeat the `stamp` entry.

## What the metadata means

On a recognised bundle, the server reads a few OKF frontmatter families and surfaces them in `search`, `read`, and `get_context` results under an `okf` key:

- **Type**: the free-text `type` field, such as `Playbook`, `Metric`, or `Reference`.
- **Lifecycle**: `status` is one of `draft`, `stable`, or `deprecated`. A note with no `status` is treated as `stable`. `stale_after` marks a note stale from an instant on (`2026-12-31T09:00:00+01:00`; a date-time needs its seconds and its offset, and a `T` between date and time) or from a date on (`2026-12-31`, which means the start of that day in UTC, as do the dates in `generated.at` and `verified[].at`). A value the server cannot parse, such as an instant without an offset, also marks the note stale. A deprecated note's annotation also carries `superseded_by`: the vault path of its replacement, resolved the way OKF resolves a path field (from the note's own folder, or from the bundle root when it starts with `/`), or `null` when the note names none or it points outside the bundle. Pass that path to `read` to follow it; filtering never follows it for you.
- **Recorded review tier**: `trust_tier` describes supplied review claims (a single entry may be a bare mapping). Only current records count: a record is current when its `at` is equal to or later than `generated.at`, or when the note has no `generated`, as OKF 0.3 requires. A current record with a usable `human:<id>` actor and an `at` that is a date or a date-time with an offset gives `human-reviewed`; otherwise, current records from any other actor, `team:<id>` and unknown schemes included, give `machine-confirmed`, and no current record gives `unverified`. A review older than the last content change stays in the file as history but no longer counts, and a note whose `generated` has no usable `at` has no current record, so even an `okf_verify` entry does not promote it. Malformed entries do not promote the tier. The server does not certify the reviewer, truth, or applicability to the current revision. The `stats` trust breakdown counts these same classifications.
- **Evidence**: `freshness.state` distinguishes `missing`, `malformed`, `unexpired`, and `expired`. `review` separates recorded and malformed entry counts, and splits the recorded ones into `current_entries` and `earlier_entries`, with `currency` naming how they were judged (`no_generation`, `generated_at`, or `no_generation_time`). Whole reads include the parsed values under `recorded`; compact results keep the summary. `stale: false` includes absent or malformed expiry, so it does not establish freshness.
- **Review applicability**: `review_applicability.state` is `unknown` whenever the note's `verified` value has entries or is malformed, because no review is bound to the content it covered. Its `basis` is `no_snapshot_binding`. `review` reports entry validity. No timestamp or extension establishes coverage of the current content. An absent `verified`, or one that is null, empty or an empty list, reports `state: none`. This assessment is separate from freshness and the recorded review tier.
- **Sources**: the `sources` provenance list, surfaced in full on `read` and as a count on search hits.
- **Provenance**: `attribution` reports the `sources` list in the same shape as `review`: `state` is `missing`, `malformed`, or `recorded`, with counts of entries that carry a `resource`, which the OKF spec requires in each entry (recorded), and of other entries (malformed), and `basis: supplied_metadata_only`. As OKF 0.3 asks, a single source written without the list dash is a list of one, and a null or empty `sources`, `verified`, `generated` or `stale_after` counts as absent. `generation` reports `generated` as `{state, basis}` with `state` `missing`, `malformed`, or `recorded`. It follows the OKF spec: `by` is required and is an actor (`<scheme>:<id>` such as `human:<id>`, `team:<id>` or `process:<id>`, or `<tool>/<version>`; any other scheme is accepted as non-human), and `at` is optional but, when present, must be a date or a date-time with an offset. A `verified` entry needs both. The server's own stamps meet it. Neither object repairs or hides the raw values, so mixed source lists stay intact on reads and keep their full count on hits.

The CLI labels recorded review metadata and unknown applicability in human-readable search output. For whole-note text reads, it sends that notice to `stderr`, leaving the note content on `stdout` unchanged. In both, a note without a review, where `review_applicability` reports `none` (no `verified` field or an empty one), gets no notice; a malformed or recorded `verified` field keeps it. The app's note and context views follow the same rule on an OKF bundle: a malformed or recorded `verified` field gets the notice, while an absent or empty one does not. On a vault without OKF they show no notice. The original metadata stays visible in all cases. These notices change only the human-readable presentation. JSON and agent output retain their existing payloads.

You can filter on these dimensions. `search` and `list_documents` accept `status`, `stale`, `trust_tier`, and `type` filters, so `{"stale": "true"}` or `{"status": "deprecated"}` builds a triage listing. On an active OKF bundle, use `{"type": null}` to find untyped notes: their `type` is absent, null, empty or an empty list. With `search` it finds the searchable ones, the ones `stats` counts in `untyped_count`. With `list_documents` it also finds an untyped note the index has not taken in yet, one whose `state` is `not_indexed`; a note whose frontmatter cannot be read (`state` `malformed` or `unreadable`) matches no filter. Reserved `index.md` and `log.md` files and files under a dot-prefixed path are never matched. Non-string values such as `type: 42` count as missing a usable type, while the existing string equality filter `{"type": "42"}` still matches that value. The filter judges the metadata the index holds where it holds the note: an unquoted date such as `type: 2026-11-17` is indexed as the string `"2026-11-17"` and does not match null. The null selector is available only to `search` and `list_documents`; CLI and exact query filters accept strings. See [`list_documents`](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/tools/reader/#list_documents) for the full filter set.

## Frontmatter fields

A conformant note needs only a non-empty `type`. Everything else is optional but recommended:

```
---
type: Playbook
title: Onboarding a new teammate
description: Step-by-step setup for the first week.
tags: [process, people]
status: stable
stale_after: 2027-01-01
sources:
  - resource: https://example.com/handbook
    id: handbook
verified:
  - by: human:alex
    at: "2026-08-01T09:14:00Z"
---
```

## Inspect citations in one note

Call `inspect_citations(path="research/note.md")` for an exact path you found with `search` or `list_documents`. The library equivalent is `vault.reader.inspect_citations("research/note.md")`. This opt-in read works without a bundle declaration, including when OKF annotations are off.

It joins body markers such as `[^handbook]` to frontmatter `sources` entries whose `id` is exactly `handbook`. The result includes the literal parsed source records, unknown fields included. `source_indices` identifies matching records by their zero-based positions in that response. Those positions can change when sources are reordered; the exact string `id` is the stable key. A `sources` written as one mapping rather than a list is read as a one-entry list, at position 0, and a null or empty `sources` as none, as OKF 0.3 §11.2 asks. Labels are not trimmed, case-folded or coerced from numbers.

- `matched`: exactly one source entry has the label's ID, even if that entry has a separately reported source-shape issue.
- `ambiguous`: multiple entries have that ID, even if their resources are equal.
- `unmatched`: no entry has that ID. This may be an ordinary explanatory footnote, not a broken citation.

The report also lists duplicate IDs whether cited or not, entries without IDs, and source-shape issues. An ID is optional; an entry without one is not invalid. A resource may describe a scope rather than a location. URLs and paths are also accepted. The inspector does not open resources or check whether they exist. It does not assess whether a source supports a claim or whether the claim is true.

### Find notes citing a source

Call `find_citing_notes(resource="https://example.org/source")` to find the notes with literal footnote labels matching a source record for that exact resource. It covers every note the server serves, including notes your exclude patterns keep out of search and notes not indexed yet, which it reads from disk. The templates folder is vault metadata and is never searched. The result includes label occurrence counts and unresolved or ambiguous labels, plus labels whose matched source has no valid resource, in notes declaring the resource. Results are unbounded. When OKF is active, reserved `index.md` and `log.md` files are excluded. Body links alone do not count. A `complete` of false means the server could not read a folder, or a note outside the index whose frontmatter declares the resource, so a citing note may be absent. On the first writer startup after an upgrade that changes how the server derives its index rows, the index rebuilds. `unconverted_notes` counts indexed notes whose citation rows were not derived with the current rules, such as a note that could not be re-read during that rebuild; they are left out of the result. An ordinary reindex skips unchanged notes, so if the count stays above zero, call the MCP tool `reindex(force=True)` or the library method `build_index(force=True)` for a full rebuild. The lookup does not fetch resources or assess whether they support a claim.

### Syntax coverage

The reader uses CommonMark block and inline parsing with a small literal marker extension. It recognizes single-line labels with no whitespace, brackets or backslashes. It skips code spans and fences, escaped markers, HTML blocks and attributes, navigation links, images, wikilinks, and footnote definition blocks. A citation right after inline code, an inline link or a wikilink is still recognized. A marker right after other bracketed text, such as the reference-style link in `[text][ref][^a]`, is read as part of that link and skipped. Footnote definition prose never supplies the source join. Other Markdown dialect extensions are not interpreted; an empty result is not an exhaustive citation audit. The response's `syntax` and `scope` fields retain these limits.

The existing whole-note read limits apply. The source list and body are parsed from one returned content string. `returned_text_sha256` hashes that complete string after line endings are normalized to LF and it is encoded as UTF-8. It is not the file's raw-byte etag or a portable file identity, and cannot be used as `if_match`. No index refresh, traversal, metadata write or permission change is part of this call. See the [tool reference](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/tools/reader/#inspect_citations).

## Browsing a folder's navigation

In OKF, the `index.md` in each folder is the way into a bundle, and an assistant can follow the same path with the `okf_navigation` tool. Give it a folder, or nothing for the top level. Where the folder has an `index.md`, the tool returns that file exactly as you wrote it, with your grouping, ordering and descriptions. Where it has none, the server builds a listing of the folder's notes and subfolders the way `okf_generate_index` would, and returns it marked as synthesized. Each entry gives its path, so the assistant can open a note with `read` or pass a subfolder back to `okf_navigation` to go one level down.

A synthesized listing is never written to your vault, so browsing leaves the vault as it was, on a read-only server too. The listing names every note the server serves in that folder, including notes your exclude patterns keep out of search, and leaves out `index.md`, `log.md`, attachments, files and folders whose names start with `.`, and the templates folder. If the server cannot read part of the folder, the tool reports that the request should be retried later rather than returning a short listing. An `index.md` that exists but cannot be read is reported as unreadable, never replaced by a listing. The tool disappears with the other OKF tools when `MARKDOWN_VAULT_MCP_OKF_MODE` is `off`. See the [tool reference](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/tools/reader/#okf_navigation).

## Reading the specification

The server serves the text of the one OKF version it follows, 0.3, as the `okf-spec` skill, so an assistant that reaches your vault only through this server can read the format it is asked to write. The specification doesn't have to live in your vault as a note. A client that supports skills over MCP, such as Claude or Claude Code, lists the skill by name and description and loads it when the assistant needs it; to other clients its files are ordinary resources, such as `skill://okf-spec/SPEC.md`. The skill disappears with the OKF tools when `MARKDOWN_VAULT_MCP_OKF_MODE` is `off`.

The file is the specification exactly as the [Open Knowledge Format project](https://github.com/open-knowledge-format/open-knowledge-format) published it, under the Apache License 2.0. The skill carries that license and a note naming the exact revision. A server release that moves to a newer OKF version replaces it.

## Migrating an existing vault

Adoption is incremental. A note is either conformant or not, and the server tolerates a mix, so you can convert a vault gradually rather than in one step. The recommended order is a ratchet: declare early so new notes are written correctly, then converge the backlog.

### 1. Audit

Run the `okf_validate` tool to see where the vault stands. It reports conformance as a degree rather than a pass or fail. The report gives the count of concepts (notes with a non-empty `type`) out of the total, alongside a per-rule breakdown with example paths (frontmatter that does not parse, unknown `status` values, and the like). A note without a `type` is not a concept: it does not count against conformance, and the report lists it under `missing_type` so you can decide whether it should become one. The audit reads from disk, so it works before you declare anything. Use it to decide whether to start.

The audit covers the whole bundle, including files your exclude patterns keep out of search and document listings. Exclude patterns decide what the server retrieves, not what the bundle contains, because another OKF consumer never sees them. To keep a file out of the bundle, and so out of the audit, move it outside the bundle root or give it, or a folder that contains it, a name starting with `.` (see [How the server recognises a bundle](#how-the-server-recognises-a-bundle)). The conventions files and the templates folder are vault metadata, not bundle content, so the audit never reads them: `.conventions.md`, the older `_conventions.md`, a name set with `MARKDOWN_VAULT_MCP_CONVENTIONS_FILE`, and every file in the `MARKDOWN_VAULT_MCP_TEMPLATES_FOLDER` folder. The audit, the generated listings and the export also see only what the server serves: a file `MARKDOWN_VAULT_MCP_NO_ACCESS` keeps from everything does not exist for OKF either, and a link to it is a broken link ([security model](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/security-model/index.md)).

The evidence findings report missing expiry, malformed expiry, review, source or `generated` records, and unavailable assessments. An assessment is unavailable when a discovered concept cannot be read or parsed, or exceeds the read cap. Missing expiry is informational; malformed fields are format observations, not failures of a team's editorial policy. These findings leave the existing conformance ratio unchanged. The report covers discovered paths regardless of retrieval exclusions and does not certify complete traversal or current-review applicability.

The report also lists folder `index.md` files and `log.md` files that carry frontmatter, which the format does not allow there; the root `index.md` may carry the bundle's `okf_version`, `title`, `description`, `license` and your own keys. That includes reserved files the server generated: with `MARKDOWN_VAULT_MCP_REQUIRED_FIELDS` set, the server writes the required fields into them so they stay indexed. Leave those fields in place, because an index without them drops out of search; `list_documents` still lists it, with the state `not_admitted`.

A folder `index.md` with frontmatter is also how OKF marks the root of a bundle, so the report lists each one under `nested_bundle_roots` as well: a bundle root inside your bundle, which bundles do not allow. The server reports it and does not decide which bundle the folder belongs to. Remove the frontmatter if the folder is part of the outer bundle, or move the folder out of it if it is a bundle of its own. This entry changes no count.

When a note opens with a list or a plain sentence between two `---` lines, the server treats it as part of the note's text: search finds it, and `okf_verify` keeps it. The audit still reports it under `unparseable_frontmatter`, because OKF requires a block there to hold keys and values. Put a line of text above the first rule, or write the rules as `***`, to clear the finding.

The audit also counts, under `retrieval_policy.index_excluded`, the notes your exclude patterns keep out of search, with example paths. They are still part of the bundle and audited like every other note; the count only tells you which ones search, `list_documents` and the similarity tools will not return. It sits apart from conformance and never changes the conformance ratio, because another OKF consumer never sees your exclude patterns.

If the server cannot read a folder of the vault, the report's `complete` is false: the notes in that folder are missing from every count, so a clean-looking report covers only part of the bundle. Fix the folder's permissions or storage and run the audit again.

The evidence findings `malformed_sources` and `malformed_generated` count notes whose `attribution` reports a malformed entry or whose `generation` is `malformed`, using the same rules as the read annotation. Like the other evidence findings, they are withheld for a note counted under `evidence_unavailable`. They leave the conformant count unchanged, and affected notes remain readable and searchable. Reading and auditing preserve your files; they never repair these fields.

### 2. Declare

Add `okf_version: "0.3"` to the root `index.md` frontmatter. From this point the server annotates results, the filters work, and the agent receives guidance to keep OKF conventions when it edits. Declaring early means every new note is authored conformantly while you work through the backlog.

### 3. Enrich

Backfill the missing metadata. This is where most of the work is, and an agent can do it note by note. For each note it proposes a `type` from the content and fills in the `title` and `description`. Approve the changes in batches, then re-run `okf_validate` to watch the conformant count climb.

When using `write` to update an existing note or root index, read its current content first and pass that read's etag as `if_match`. New files omit `if_match`. A failed replacement leaves the existing file intact; report the conflict before continuing with any dependent migration steps.

### 4. Mechanical transforms

Three tools handle the changes you should not make by hand. They are write tools, so they are hidden in read-only mode and when `OKF_MODE` is `off`, and on a git-backed vault each change is committed.

- **`okf_convert_links`** rewrites `[[wikilinks]]` as the root-absolute markdown links OKF recommends, such as `[text](/guides/note.md)`. Spaces in a note or folder name are percent-encoded, as Obsidian does when it writes a link, so `Project Notes/note.md` becomes `[text](/Project%20Notes/note.md)` and stays a link everywhere. Every destination is written as the URI reference OKF requires, so a `%`, `#`, `?`, bracket or accented letter in a name is percent-encoded too (`50% done.md` becomes `50%25%20done.md`), and an unbalanced parenthesis is encoded as well. A bracket in the link text is backslash-escaped. Only links whose target exists are converted, so your link graph is preserved exactly. Unresolvable wikilinks are left alone and reported. A note whose frontmatter does not parse is left unchanged and its links are counted in `links_skipped`; repair it and run the tool again. You can write in either link style day to day; run this before sharing the bundle.
- **`okf_generate_index`** writes a folder's `index.md` as a listing of the notes directly in that folder, plus a pointer into each subfolder's own `index.md`. It lists every note the server serves there, including notes your exclude patterns or `MARKDOWN_VAULT_MCP_REQUIRED_FIELDS` keep out of search. The templates folder is vault metadata, so no listing names it or its notes. If the server cannot read part of the folder, it changes no listing there and reports that the request should be retried later. A subfolder without an `index.md` gets one, at every level below, so no pointer leads to a missing file; a subfolder that already has one is left as it is. It draws the description from each note's frontmatter and lists one level at a time, so a nested bundle stays navigable rather than flattening into one long page. It preserves existing frontmatter byte for byte, comments and quoting included, so regenerating the root `index.md` keeps your `okf_version` declaration exactly as you wrote it. It never creates an `index.md` beside a file whose name differs from it only by case, such as your own `Index.md`: OKF says two such paths should not exist, and on macOS or Windows the new file would overwrite yours. It refuses that folder, and in a parent listing it leaves that subfolder out. Automatic upkeep and `okf_seed_log` treat `log.md` the same way.
- **`okf_seed_log`** creates a `log.md` change history from the history of the vault's notes, newest first. Each entry is one revision's message under its date; no revision identifier is written. The `folder` argument both places the log and scopes its content: seeding a folder includes only the revisions that touched that subtree, while seeding the bundle root includes the whole vault's history. It refuses to overwrite an existing `log.md`, so a hand-maintained history is safe.

### Reserved files on a vault with required fields

If you set `MARKDOWN_VAULT_MCP_REQUIRED_FIELDS`, documents missing any listed field are excluded from the index. The generated `index.md` and `log.md` are ordinary documents to the indexer, so the generators give them the fields your vault requires. Your title field is filled in from the file's heading; any other required field is written as `null`, for you to fill in. Without this the bundle's own listing and change history would be missing from `search`; `list_documents` would show them as `not_admitted`.

Anything already in the file wins, so a title you wrote yourself and the root `index.md`'s `okf_version` declaration are left alone. On a vault that sets no required fields nothing changes: the reserved files carry no frontmatter, exactly as before.

Client writes are not refused for missing fields. A write that leaves a new note without them, or drops one from a note that has it, still lands, and its result names the missing fields under `missing_required_fields` as advice; the index leaves the note out until they are added. In an active bundle that report leaves `index.md` and `log.md` alone, because they are navigation and history rather than concepts, so a client can write a body-only folder `index.md` or `log.md` as the format asks. Under `OKF_MODE=auto` the root `index.md` that declares `okf_version` counts as the bundle root from the write that declares it, so declaring a bundle reports no missing fields either. For now the index still leaves such a file out of `search`, as it does any file without the fields (`list_documents` lists it as `not_admitted`); [#1438](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1438) tracks admitting it.

## The server's own OKF actions

The steps above keep a bundle conformant by convention. You can also grant the server three actions of its own on the writes that go through it, each with its own setting:

| Setting                                      | What the server does                                                                                                                                                                          |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `MARKDOWN_VAULT_MCP_OKF_WRITE=true`          | Stamps provenance on each concept it writes (below).                                                                                                                                          |
| `MARKDOWN_VAULT_MCP_OKF_MAINTAIN_INDEX=true` | Keeps current the folder `index.md` listings you designate with `MARKDOWN_VAULT_MCP_OKF_GENERATED_INDEXES` ([Choosing which listings are generated](#choosing-which-listings-are-generated)). |
| `MARKDOWN_VAULT_MCP_OKF_MAINTAIN_LOG=true`   | Appends to the folder's `log.md` after each write ([Keeping `log.md` and `index.md` current](#keeping-logmd-and-indexmd-current)).                                                            |

Each is off by default, and none turns on another: `OKF_WRITE` stamps and nothing else. Each requires `OKF_MODE` to be `auto` or `on`; pairing one with `OKF_MODE=off` is a configuration error, since that mode vetoes OKF. With all three off the write path is untouched, so an ordinary vault behaves exactly as before. The [`okf_verify`](#recording-a-human-review) tool is not one of these grants.

A setting is your grant, so the action runs whatever the root `index.md` says. Under `auto` the server stamps or keeps `log.md` and `index.md` current on a vault that declares nothing, and it keeps doing so if a writer removes the declaration. Nobody who can write to the vault can switch the server's own actions off by editing that file. A grant does not turn on read semantics: without a declaration, results carry no `okf` annotation and OKF filters stay plain until you declare a version or set `OKF_MODE=on`. The server never adds an `okf_version` declaration of its own.

Granting any of them on a read-only deployment is valid, so a writable server and a read-only mirror can share an environment file. Stamping and reserved-file upkeep are inactive there; OKF read semantics remain available. Startup logs `okf_grants_inert` at INFO with each grant's value, and each granted capability reports `read_only` as its reason ([Checking what is in effect](#checking-what-is-in-effect)).

**Upgrading from 7.1 or earlier:** `OKF_WRITE=true` used to stamp, keep `log.md` and `index.md` current and expose `okf_verify` at once. It now stamps only. To keep the upkeep as it was, add `MARKDOWN_VAULT_MCP_OKF_MAINTAIN_LOG=true`, `MARKDOWN_VAULT_MCP_OKF_MAINTAIN_INDEX=true` and `MARKDOWN_VAULT_MCP_OKF_GENERATED_INDEXES=**`, which designates every folder's `index.md`, the root's included. Without a designation the index grant regenerates nothing, and startup logs `okf_generated_indexes_empty` at WARNING. A designated listing no longer accepts client writes, which 7.1 accepted and then overwrote at the next regeneration ([Keeping `log.md` and `index.md` current](#keeping-logmd-and-indexmd-current)). Startup logs `okf_write_stamping_only` at WARNING when `OKF_WRITE` is on without either of them. It is a reminder only, and the server does not grant the upkeep for you. `okf_verify` no longer needs `OKF_WRITE`, so a writable server now lists it whenever `OKF_MODE` is not `off`; set `MARKDOWN_VAULT_MCP_OKF_VERIFY=off` to keep it hidden. Generated listings no longer follow your exclude patterns either. A regenerated `index.md` now lists excluded notes and folders, and the templates folder drops out of it. To keep a file out of the listings, move it outside the bundle root or behind a name starting with `.`. The bundle export changes the same way: it now holds the notes your exclude patterns keep out of search, notes missing a required field and notes whose frontmatter does not parse, and the same move keeps a file out of it.

With stamping on, every `write` and `edit` of a concept, and each note a `replace_text` writes, stamps the note that lands and keeps its review history. A concept is a `.md` file other than `index.md` and `log.md` whose frontmatter, as written, has a non-empty `type`. Every other file is written exactly as you send it, with no `generated` added and no frontmatter created: `index.md` and `log.md`, which OKF says carry no frontmatter of their own, and files such as `README.md` or `SKILL.md` that have no `type`. A write that gives a file a `type` makes it a concept, so it is stamped.

- **Stamps provenance.** The server writes `generated: {by, at}` describing the bytes it just saved. `at` is the instant of the write, in UTC (`2026-09-07T05:32:29Z`), as the OKF spec requires of every timestamp. `by` is `human:<subject>` when the token carries a usable `sub` claim the issuer does not mark as an application's, and a tool actor such as `markdown-vault-mcp/1.4.0` otherwise. Static bearer credentials, including custom and mapped subjects, use the tool actor, as does an OAuth token the issuer marks as an application's rather than a person's: its `sub` equals the client ID (Amazon Cognito, Authelia, and Okta in its usual configuration), or it carries `gty: client-credentials` (Auth0) or `idtyp: app` (Microsoft Entra ID, when the API is set up to receive that optional claim). Keycloak, authentik and Zitadel issue client-credentials tokens to a service account the token does not mark. List those accounts' `sub` values in `MARKDOWN_VAULT_MCP_SERVICE_SUBJECTS` so their writes use the tool actor too; an unlisted one receives human attribution. It records who called the write, which is not the same as who wrote the words, so an agent writing under your token stamps your identity. Any existing `generated.by` and `generated.at` are replaced, including ones another tool wrote; any other key inside `generated`, such as `x-model`, keeps its value, as OKF 0.3 §4.1 requires. The field tracks the last write this server saw rather than the note's history. A write that changes only formatting or whitespace (the same frontmatter apart from `generated` and `verified`, and a body that renders the same) keeps the existing `generated`, as OKF says a trivial edit does.
- **Keeps recorded reviews.** The server carries the stored note's `verified` across every write, as OKF 0.3 §5.3 asks: earlier events stay in the file as history. The value comes from the note on disk, not from the content you send, so `verified` in the content of a write has no effect, and a new note is written without it. Use `okf_verify` to record a review. Because the write moves `generated.at`, a review recorded before it no longer counts toward the trust tier, which only events at or after `generated.at` set. The entry remains, so a reader can still show it as verified before the last change. A new `okf_verify` call records a review of the current content. A `rename` may mechanically rewrite links in the moved note when link updates are enabled; this rewrite leaves both fields alone.

Both fields describe what this server observed on its own write path. A note changed by anything else (a teammate's editor, a git pull, a script) carries whatever its author left there, and the server neither notices nor corrects that.

The one-shot migration transforms above (`okf_convert_links`, `okf_generate_index`, `okf_seed_log`) are exempt: a mechanical rewrite does not re-stamp provenance, so a human attestation stays current.

A write whose frontmatter block cannot be parsed has no `type` the server can read, so it is not a concept: it lands as you sent it, unstamped, as it does with stamping off. Search finds the note by its whole text, block included, but no property filter matches it until its frontmatter parses. `okf_validate` reports the block as unparseable.

### Recording a human review

The [`okf_verify`](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/tools/writer/#okf_verify) tool is listed on any writable vault whose `OKF_MODE` is not `off`, whether or not you grant stamping. Recording a review is an explicit client request, which the vault's write policy governs instead of an OKF grant. Call it on a note you have reviewed and it appends a `{by: human:<subject>, at}` entry (`at` a UTC instant) to that note's `verified` list, which promotes the note's trust tier to `human-reviewed` (unless the note's `generated` has no usable `at`; see [What the metadata means](#what-the-metadata-means)). The verification write is exempt from the stamp above: recording a review does not move `generated.at`, so the entry you just added counts.

One subtlety is worth understanding before you rely on the `human-reviewed` tier. The authenticated subject is *whose token* made the call, not proof that a person read the note. When an agent holds your token and attribution rests on the token alone, the model could promote a note to `human-reviewed` on its own, and the tier would mean nothing. `MARKDOWN_VAULT_MCP_OKF_VERIFY` controls how the tool guards against that. With `OKF_MODE=off` the tool is hidden and the setting is ignored; startup logs `okf_verify_inert` at INFO when it is set to anything but `elicit`.

- **`elicit`** (the default) makes `okf_verify` ask you to confirm the review through an MCP [elicitation](https://gofastmcp.com/servers/elicitation), a prompt your client shows you, and it writes the `verified` entry only when you answer yes. It fails closed. On modern MCP connections the tool returns an input request and your client repeats the call with your answer; on older handshake connections it uses server-initiated elicitation. When your client cannot show the prompt or you decline it, the call fails and writes nothing. Use a client whose elicitation handler actually presents the question to a person: an automatically affirmative handler would defeat the human-review gate. The recorded subject is your token's `sub` when it identifies a person, or `local` when you use a service credential, a token the issuer marks as an application's, a token whose `sub` is listed in `MARKDOWN_VAULT_MCP_SERVICE_SUBJECTS`, or no auth.
- **`off`** hides the tool entirely. Use this when reviews are recorded only by tooling outside the server (a CLI step, a git hook, or a CI job that writes `verified` directly) and you want no in-session path to the tier at all.
- **`trust-auth`** attributes to a token's `sub` with no confirmation. It refuses static bearer credentials, other client-ID-only identities, OAuth tokens the issuer marks as an application's or whose `sub` is listed in `MARKDOWN_VAULT_MCP_SERVICE_SUBJECTS` (see above), and callers without auth. Choose it only when the sole caller of `okf_verify` is a human-driven interface rather than an agent.

**Upgrading bearer-based review clients:** deployments that used `trust-auth` with a static or mapped bearer token must switch `MARKDOWN_VAULT_MCP_OKF_VERIFY` to `elicit` and use a client that presents the confirmation to a person. Existing provenance and verification entries are not rewritten.

The verification mode controls how this tool records a review claim. The `human-reviewed` tier itself only reports a `human:` prefix in supplied metadata, which can also arrive from other editors or imports. It does not prove that a person reviewed the note or that its content is correct.

A `verified` entry records a review claim without identifying the reviewed snapshot. This server keeps it when its own write path changes the note and moves `generated.at`, so the entry stays as history but no longer counts toward the tier. A change that arrives another way (a teammate's editor, a git pull, a script) moves neither field. Applicability to current content remains unknown, and `review_applicability` reports it as `unknown`. Review timestamps do not establish applicability. Neither do `generated.at`, missing history or changed bytes. The trust tier does compare them: a review older than `generated.at` is not current and no longer promotes the tier. The presentation layer leaves write behavior unchanged. Snapshot-bound reviews and change-history assessment remain separate work.

### Keeping `log.md` and `index.md` current

With the upkeep grants on, the server also maintains a folder's reserved files as a side effect of writing into it. After a successful `write` or `edit` on a note, and after each note a `replace_text` writes, it appends a dated `**Update**` bullet to that folder's `log.md` (creating the log, and the day's `## YYYY-MM-DD` section, when needed) under `OKF_MAINTAIN_LOG`, and regenerates the folder's `index.md` listing so a new note shows up without a manual step under `OKF_MAINTAIN_INDEX`, when you designate that listing (next section). Each grant works without the other, and the designation never limits the log. A note written into a folder with no `index.md` is listed from the nearest designated folder above that has one, and each designated level in between gets its own `index.md`. That covers the upkeep the advisory layer otherwise asks the agent to do by hand, on the write paths below and no others.

Under `OKF_MAINTAIN_INDEX`, a `delete`, `rename` or `move_folder` keeps the listings current too. A deleted note drops out of its folder's `index.md`. A renamed note leaves its old folder's listing and appears in its new folder's, as a write there would. After a folder move, every `index.md` that moved with it is regenerated for its new paths, and so are the listings of the old and the new parent folder. When a note or folder lands several levels below the nearest folder with an `index.md`, that folder's listing is regenerated and each designated level in between gets one, so no listing points at a missing file. Only designated listings are regenerated after these changes too. These changes add no `log.md` entry. Renaming a note to or from a reserved name triggers no listing refresh, so a note renamed onto a `log.md` keeps its content, as does one renamed onto an `index.md` outside the designation. Onto or off a designated listing, the rename is refused (next paragraph).

After a folder move, the refresh skips folders inside a git submodule or nested repository, and their descendants. It still updates ordinary containing folders and their other descendants, without attempting to rewrite those listings. The [Git integration guide](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/git-integration/#submodules-and-nested-repositories-in-the-vault) explains the read-only boundary.

A few boundaries keep this predictable, and they are also its limits. Maintenance runs whenever its grant is on, whatever the root `index.md` declares. A write whose target is itself a reserved file does not trigger it. The `okf_verify` tool and the one-shot migration transforms are exempt, so an attestation or a mechanical rewrite does not churn the reserved files. Only one listing is regenerated per write: that of the folder directly containing the note, or, when it has no `index.md`, that of the nearest folder above it with one. A folder's own listing is not otherwise refreshed when a note lands in one of its subfolders. A failure to update a reserved file is logged and skipped; it never fails or rolls back the note write that triggered it, so a listing can silently fall behind.

**The server refuses client changes to a listing it generates.** While `OKF_MAINTAIN_INDEX` is on and you designate a folder, a `write`, `edit`, `append`, `delete` or `rename` of that folder's `index.md` is refused, and so is creating it, renaming a note onto it, a `replace_text` that matches it, and an upload link to it. The refusal tells the agent that the server generates the listing and that it changes by writing the notes, which the listing then follows. The server decides on the real location, so a symbolic link to a designated folder or listing is refused too. A designated root `index.md` is refused as a whole, frontmatter included. Edit its frontmatter, the `okf_version` declaration among it, on disk outside the server; regeneration keeps it. A `move_folder` may carry a generated listing anywhere. It is refused only when an `index.md` the server does not generate would land on a designated listing, since regeneration would replace that file; give such an `index.md` another name before the move. Authored listings in folders you have not designated, and every `log.md`, stay writable. The server's own upkeep and the `okf_generate_index` tool still write designated listings. Edits that bypass the server are not refused: a change to a generated `index.md` made in Obsidian or arriving through a git pull survives only until the next regeneration of that folder's listing. Put anything you want to keep in a note, or leave that folder out of the designation. `log.md` is appended to rather than regenerated, so hand-written entries there are not overwritten, but a conflicting edit from another editor can still collide with the server's append.

One cost comes with this upkeep. Each `write` or `edit` waits for the search index to catch up before it regenerates `index.md`, so that a just-created note is listed; on a busy vault or with a slow embedding backend this adds latency to the write, bounded at 60 seconds. A `replace_text` that writes many notes waits once for each of them, so its upkeep takes longer the more notes it changes. A refresh failure keeps the existing listing and logs a warning; the note write is not rolled back. A folder the server cannot read in full is treated the same way. Every listing above that folder stays unchanged until the folder is readable again. Embedding jobs already in the queue can delay the refresh, but it does not wait for embeddings queued after it. On a git-backed vault the reserved-file updates are not extra commits: every write a tool call makes is committed together, so saving a note produces one commit naming the note, its `log.md` and its `index.md`.

To stop the upkeep, set `MARKDOWN_VAULT_MCP_OKF_MAINTAIN_INDEX` and `MARKDOWN_VAULT_MCP_OKF_MAINTAIN_LOG` to `false` and maintain the reserved files yourself. Turning a grant off stops further upkeep without repairing anything already written. Stamps the server added under `OKF_WRITE` stay in their notes, and a `log.md` that collected repeated frontmatter blocks from a version before 4.2 keeps them. Ordinary writes leave those blocks alone. The deliberate repair below requires review because the server cannot distinguish a block it stacked from one the log quotes on purpose.

### Choosing which listings are generated

Granting index upkeep designates nothing by itself. `MARKDOWN_VAULT_MCP_OKF_GENERATED_INDEXES` lists the folders whose `index.md` the server may regenerate, as comma-separated vault-relative patterns. Every other `index.md` is yours: the server never rewrites it, and never creates one in a folder you have not designated.

| Pattern   | Designates                                   |
| --------- | -------------------------------------------- |
| `.`       | the vault root's `index.md`                  |
| `docs`    | `docs/index.md` only, not `docs/a/index.md`  |
| `*`       | every top-level folder, not the root         |
| `docs/**` | every folder below `docs`, not `docs` itself |
| `**`      | every folder, the root included              |

A pattern matches whole folder names, case-sensitively, and `*` stays inside one name. `.,*` designates the root and its top-level folders; `.,docs,docs/**` designates the root and the whole `docs` tree. A pattern with a `..` segment is a configuration error. The server decides on the folder's real location, so a symbolic link to a folder does not designate it under another name, and it never regenerates an `index.md` that is itself a symbolic link to another file. Unset designates nothing; a designation without `OKF_MAINTAIN_INDEX` does nothing, and startup logs `okf_generated_indexes_inert` at INFO.

A designated listing points at a subfolder's `index.md` when that subfolder is designated, or already has an `index.md` of its own, which it leaves as it is. A subfolder you have not designated that has no `index.md` gets no pointer and no generated listing. Regenerating the root `index.md` keeps its frontmatter, `okf_version` included, and never adds a declaration. The [`okf_generate_index`](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/tools/writer/#okf_generate_index) tool is an explicit request, so the designation does not limit it. A listing that a `move_folder` or `rename` carries into a folder you have not designated is no longer regenerated, so it keeps the paths it had until you designate that folder or update the listing yourself.

## Repairing legacy log frontmatter

Versions 4.1.0 and 4.2.0-rc.0 could stack identical frontmatter blocks at the start of `log.md`. The [`admin repair-log`](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/cli/#markdown-vault-mcp-admin-repair-log) command repairs one such file at a time. Without `--apply` it only previews. As an operator command rather than an MCP tool, it is out of every client's reach.

Preview the affected log with its vault-relative path:

```
markdown-vault-mcp admin repair-log guides/log.md
```

The preview prints the exact bytes it would remove, with their byte offsets, between `>>> removal begins` and `<<< removal ends`. Below them it prints the command that applies the removal. It keeps the opening block and removes only the identical copies directly after it. Matching blocks alone do not prove the old defect wrote them: a log can quote its own frontmatter on purpose. Apply only when nothing in the removal was written deliberately. `Nothing to repair` means the file holds no supported repeated run: differing, interleaved or malformed blocks are left for you to edit by hand.

To apply, run the printed command. It carries the `etag` of the log as you previewed it:

```
markdown-vault-mcp admin repair-log guides/log.md --apply <etag>
```

If the log changed after the preview, apply refuses and changes nothing; preview it again and review the new removal. Apply first keeps the complete original as `log.md.frontmatter-repair.bak` beside the log, then removes only the previewed repeats. The opening frontmatter, provenance fields, line endings and the rest of the file stay byte for byte; no `log.md` entry or provenance stamp is added. On systems that enforce Unix file modes, only the account that ran the command can read the recovery file. It is not indexed as a note. In a Git-backed vault both files are committed like any other write. Keep the recovery file until you have checked the result. The same preview and apply are available to library callers as `Vault.writer.okf_preview_log_repair` and `Vault.writer.okf_apply_log_repair`. Both return a frozen dataclass. In 8.x they returned `pydantic` models: replace `result.model_dump()` with `dataclasses.asdict(result)`.

Any existing recovery entry blocks apply, even one with the same bytes. If apply stops part-way, its error says whether the log may already have changed. The recovery file may then be partial or missing, so inspect both files. Apply never reuses or deletes the recovery file: move it somewhere safe before a retry.

Stop the server before applying. Apply refuses while a server holds the on-disk index (`MARKDOWN_VAULT_MCP_INDEX_PATH`), but a server with an in-memory index, another editor, or a sync tool writing the same file is not detected. Apply is not a transaction and gives no guarantee across a power loss. Apply does not update the search index. The next `admin reindex`, or the reindex the server runs when it starts, finds the changed log.

## Using OKF with PARA or Zettelkasten

OKF composes with the [PARA](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/para/index.md) and [Zettelkasten](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/zettelkasten/index.md) methods. They organise where notes live and how work flows; OKF describes what each note is. A PARA or Zettelkasten vault can also be an OKF bundle. Three points of overlap matter (each method's guide has a matching section from its own angle: [Using PARA with OKF](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/para/#using-para-with-okf), [Using Zettelkasten with OKF](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/zettelkasten/#using-zettelkasten-with-okf)):

- **Status vocabulary**: PARA uses `status` for workflow state (`active`, `archived`), while OKF uses it for lifecycle (`draft`, `stable`, `deprecated`). These mean different things, so keep PARA's workflow state in its own frontmatter key and reserve `status` for OKF lifecycle. OKF preserves any extra keys you add.
- **Untyped inbox notes**: PARA's inbox holds quick captures that are typed later. Give them a placeholder `type: Capture` so they are conformant from the start, and let triage set the real type.
- **Wikilinks**: write in whichever link style you prefer. The server resolves both, and `okf_convert_links` produces the OKF link style when you are ready to share the bundle.

## Exporting a bundle

When you want a copy to share or hand to other OKF tooling, download one through the standard `create_download_link` tool with a bundle reference rather than a file path:

- `create_download_link` with `ref="okf-bundle"` returns a one-time URL for a zip of the whole vault.
- `create_download_link` with `ref="okf-bundle:guides"` scopes the zip to a folder subtree.

The export reads from the live vault and never changes it. It holds every note and attachment the server serves in scope, whatever search does with them: notes your exclude patterns keep out of search, notes missing a `MARKDOWN_VAULT_MCP_REQUIRED_FIELDS` field, and notes whose frontmatter does not parse are all in it. The reserved `index.md` and `log.md` stay in. Every path that is not part of the bundle is left out: a file or folder whose name starts with `.`, which includes the default `.conventions.md`. The conventions files and the templates folder are vault metadata, not bundle content, so they are never exported either. Selecting a dot folder, such as `ref="okf-bundle:.drafts"`, is refused as a folder that does not exist, because by default the server does not serve dot paths to clients ([security model](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/security-model/index.md)).

Wikilinks in the notes search returns become the root-absolute markdown links OKF recommends. Every other note goes into the archive byte for byte as it is stored, links included, because the server resolves links only for the notes it has indexed. Nothing is fixed to make a note conform: a non-conformant note appears as it is.

If the server cannot read part of the folder, or one of the files in it, the download fails with a temporary error rather than leaving files out. Retry once the vault is readable again.

It is a faithful package rather than a certified publication, in two specific ways. It reads the vault as it goes rather than from a point-in-time snapshot, so a write that lands mid-export can leave the archive internally inconsistent; quiesce writes if that matters. And nothing validates the result: the archive carries no conformance report, and building one does not run `okf_validate`. Run `okf_validate` yourself before you publish; it reads the same files.

Bundle export needs an HTTP or SSE transport with `MARKDOWN_VAULT_MCP_BASE_URL` set, the same requirement as any transfer link, and it is unavailable when `OKF_MODE` is `off`. A git-backed vault also remains a shareable bundle on its own: the repository is an interchange format.
