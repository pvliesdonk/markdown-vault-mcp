# PARA with markdown-vault-mcp

PARA (Projects, Areas, Resources, Archive) is Tiago Forte's system for organizing digital information around action (what you are doing, responsible for, or referencing). Where a Zettelkasten is idea-centric and emergent, PARA is action-oriented and top-down: every note has a home determined by what you do with it. This guide shows how to use markdown-vault-mcp as a PARA backend, using its frontmatter-aware search, linking, and templating to run the canonical Capture → Triage → Project Work → Weekly Review → Archive loop.

Note

This is one of many ways to organize a vault with markdown-vault-mcp. The server is a generic markdown vault backend; PARA conventions are applied in this guide but not required or enforced by the server.

This guide assumes you're working with a PARA vault through Claude (or another MCP client) as the primary interface. The four PARA prompts (capture-from-chats, triage, kickoff, and weekly review) are where most of the value lives; Claude handles surfacing, classification, and batch operations you'd otherwise skip or defer. The Python and CLI examples scattered throughout are the scripting escape hatch, not the day-to-day pattern.

## Get the prompts and templates

The four PARA prompts and five templates this guide uses are example files in the repository's [`examples/para/`](https://github.com/pvliesdonk/markdown-vault-mcp/tree/main/examples/para) folder. No install channel ships them: not the package, the Docker image or the Claude Code plugin. Download the folder, then:

- Copy `templates/` into the vault as `_templates/`. The template prompt looks for templates in that vault folder by default (`MARKDOWN_VAULT_MCP_TEMPLATES_FOLDER`, vault-relative).
- Copy the contents of `conventions/` into the vault root: `cp -R conventions/. /path/to/vault/`. The files are named `.conventions.md`, and a shell `*` glob skips names that start with a dot.
- Keep `prompts/` outside the vault, so the prompt files stay out of search results. Point `MARKDOWN_VAULT_MCP_PROMPTS_FOLDER` at it. For Claude Desktop:

```
{
  "mcpServers": {
    "markdown-vault-mcp": {
      "command": "/Users/me/.local/bin/markdown-vault-mcp",
      "args": ["serve"],
      "env": {
        "MARKDOWN_VAULT_MCP_SOURCE_DIR": "/Users/me/Documents/Notes",
        "MARKDOWN_VAULT_MCP_PROMPTS_FOLDER": "/Users/me/para/prompts"
      }
    }
  }
}
```

The built-in prompts stay available beside the PARA ones; a file named like a built-in prompt replaces it. The four PARA prompts write to the vault, so a read-only server doesn't list them. They read the vault's [folder conventions](#folder-conventions) for which folder is the inbox, the projects, the areas, the resources and the archive, and ask you for any folder the conventions don't name.

## Vault Setup

### Recommended folder structure

A canonical PARA vault with markdown-vault-mcp uses five top-level folders plus a templates folder:

```
vault/
  0-Inbox/        # quick capture, untyped
  1-Projects/     # active projects with outcomes
  2-Areas/        # ongoing responsibilities
  3-Resources/    # reference material
  4-Archive/      # status=archived items (any type)
  _templates/     # pointed at by MARKDOWN_VAULT_MCP_TEMPLATES_FOLDER
```

The numeric prefixes (`0-`, `1-`, `…`) keep the buckets sorting in the canonical PARA order in any file explorer. `0-Inbox/` is added because triage is a named workflow step and deserves a dedicated location: notes land here first and move out once they are classified.

**The server does not enforce this layout.** You can flatten it, rename folders, or skip folders entirely and rely on the `type` and `status` frontmatter fields to drive queries. The prompts shipped with this pack take the folder names from the root `.conventions.md` (the sample in `examples/para/conventions/` lists the layout above) and ask you for any the file doesn't name.

### Frontmatter schemas

PARA has four note shapes. Each uses a distinct frontmatter block. The templates in `examples/para/templates/` provide these exactly:

**Inbox:** untyped quick capture. Triage assigns the `type` later.

```
---
title: "{{title}}"
tags: []
created: "{{date}}"
---
```

**Project:** a concrete outcome with a deadline.

```
---
title: "{{title}}"
type: project
status: active
outcome: "<one-sentence definition of done>"
deadline: YYYY-MM-DD
area: "<parent area name, or empty>"
tags: []
created: "{{date}}"
---
```

**Area:** an ongoing responsibility with no end state.

```
---
title: "{{title}}"
type: area
status: active
standard: "<what 'healthy' looks like for this area>"
review_cadence: "<weekly | monthly | quarterly>"
tags: []
created: "{{date}}"
---
```

**Resource:** reference material, not requiring action.

```
---
title: "{{title}}"
type: resource
status: active
tags: []
created: "{{date}}"
---
```

**Field meanings:**

- `title`: The note's heading. Used for display in lists and searches.
- `type`: One of `project`, `area`, `resource`. Stable across the note's lifetime.
- `status`: Lifecycle state: `active`, `on-hold`, `completed`, or `archived`. Flipped as the note transitions.
- `outcome`: Project-only. A specific, one-sentence definition of done. "Ship v2 with feature Y by date Z," not "improve v2."
- `deadline`: Project-only. Target date. Stored as ISO `YYYY-MM-DD` but not indexed for range queries (see [Future Enhancements](#future-enhancements)).
- `area`: Project-only. Names the parent Area for rollups (such as `"Health"`). This field is the authoritative signal for area→project linkage; wikilinks between them are supplementary.
- `standard`: Area-only. Describes what "healthy" looks like for the area. Used during the Weekly Review.
- `review_cadence`: Area-only. Informational hint about how often this area should be reviewed (`weekly`, `monthly`, `quarterly`). The `para-weekly-review` prompt does not yet act on this field; it audits all active areas each run. Tracked as a Future Enhancement.
- `tags`: Free-form list. Searchable via `filters={"tags": "value"}`.
- `created`: ISO date the note was written. Useful for reviewing note age.

Archive is a status, not a type

Forte's original PARA treats Archive as the fourth top-level category. Mechanically this is awkward: an archived project is still a project; archiving is a lifecycle transition, not a reclassification. This pack models archive as `status=archived`, with `type` preserved across the lifecycle. Queries like `type=project status=archived` remain useful, and the Weekly Review filters cleanly on `status=active` without union queries across types. The `4-Archive/` folder is a convenience location for browsing; the authoritative "is this archived" signal is the `status` field.

### Make frontmatter fields searchable

Configure `MARKDOWN_VAULT_MCP_INDEXED_FIELDS` so that `type`, `status`, `tags`, and `area` become structured filters in the search API:

```
export MARKDOWN_VAULT_MCP_INDEXED_FIELDS=type,status,tags,area
```

Indexed fields are also keyword-searchable by default (`SEARCHABLE_FIELDS` inherits this value; set it to `none` to keep them filter-only).

Then you can run targeted queries via the Python API:

```
# All active projects
results = vault.reader.search(
    "project",
    filters={"type": "project", "status": "active"},
    limit=50,
)

# All active projects in the Health area
results = vault.reader.search(
    "project",
    filters={"type": "project", "status": "active", "area": "Health"},
    limit=50,
)
```

The server treats each indexed field as an equality filter. Ranges (such as deadlines within the next week) are not yet supported; see [Future Enhancements](#future-enhancements).

### Filename conventions

The server uses the file's path (relative to the vault root) as its identity. Any naming scheme works, but for PARA a title-based lowercase-hyphen form is clearest:

- `1-Projects/ship-v2-launch.md`
- `2-Areas/health.md`
- `3-Resources/postgres-connection-pooling.md`

Do not embed dates in filenames. PARA uses the `deadline` and `created` frontmatter fields for dates, and the folder for lifecycle. A project's filename should describe its identity, not its moment in time.

### Folder conventions

PARA's biggest friction with LLM clients is that not every folder wants the same authoring behavior: a Resource note about a regulation should stay self-contained and timeless, while the LLM's instinct is to weave in your current projects ("this relates to yesterday's slide deck…"). Per-folder [convention files](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/tools/reader/#get_conventions) fix this: drop a `.conventions.md` into a folder and the server surfaces it to the client at write time (in the results of `write`, `edit`, `append` and `fetch`, and through the `get_conventions` tool). The files are excluded from search results. The leading dot makes each one a dot path, which no client tool reads or changes by path: the server reads it for `get_conventions` and the write results, and you edit it outside the server ([security model](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/security-model/index.md)). `move_folder` still moves a folder that holds one, and the file goes with it unchanged. The leading dot also keeps the files out of an [OKF](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/okf/index.md) bundle.

Earlier releases named the file `_conventions.md`. A folder without a `.conventions.md` still uses its `_conventions.md`, and the server logs `conventions_legacy_filename_deprecated` once for that folder. This fallback is deprecated and goes in a later major release: rename each `_conventions.md` to `.conventions.md`. A folder holding both uses only `.conventions.md`. If you set `MARKDOWN_VAULT_MCP_CONVENTIONS_FILE` to a name of your own, the server reads only that name.

Two example files that encode PARA's linking directionality:

`3-Resources/.conventions.md`:

```
Reference material. Notes here are self-contained and timeless:

- No "relates to project X" or "from yesterday's meeting" prose.
- Do not link out to 1-Projects, 2-Areas, or Journal notes.
- Projects and areas link *to* resources — never the reverse.
- Structure: summary first, then detail. External sources under
  `## References`.
```

`1-Projects/.conventions.md`:

```
Active project notes. Link out freely to 3-Resources for background
material (one-way: project → resource). Keep project state, decisions,
and next actions here — do not duplicate reference content from
3-Resources; link to it instead.
```

The reverse-linking rule costs nothing: `get_backlinks` (and Obsidian's backlinks pane) recover the project→resource references from the resource's side, so the resource never needs to mention the projects that cite it.

A root-level `.conventions.md` holds vault-wide rules (heading style, tag hygiene) and names the folder for each PARA bucket; nested files add to it. Every shipped prompt reads these conventions: the PARA prompts take their folders from them, the built-in `propose-links` prompt skips or reverses link proposals they forbid, and the read-only prompts use them to interpret the notes.

Each convention file reaches the client whole up to 32,768 characters. A longer file is cut there, ends with a note telling the client to `read` the file for the rest, and the server logs `conventions_truncated` once for it.

## Workflow

Whole-note replacements in these workflows read the current destination and pass its etag as `write`'s `if_match`. New notes omit `if_match`. A source or template read does not supply the destination's etag. If a write fails, report it and stop any dependent delete or rename.

The canonical PARA loop: **Capture → Triage → Project Work → Weekly Review → Archive**. Each stage has a corresponding prompt or manual action.

### 1. Capture (Inbox)

Capture whatever's in your head into `0-Inbox/` without worrying about classification. The `inbox.md` template exists for this: Claude can create notes from it on request ("create an inbox note titled X with content Y"), or you can drop files directly into the folder via Obsidian or the CLI. Review the inbox daily or every few days by invoking the triage prompt; Claude reads each note and proposes a target path.

Capture doesn't have to be something you type. If your MCP client exposes chat-history tools (Claude.ai has `conversation_search` and `recent_chats`), the vault can ingest ideas you've already discussed. The `para-capture-chats` prompt does this in one pass: it distills recent conversations into topic-scoped Inbox notes ready for triage. On Claude.ai you can fire it directly from the compose area's `+` menu once the MCP server is added as a connector (no typing required).

**Via Claude:**

```
Use the create_from_template prompt with template_name="inbox"
```

**Programmatically (scripting escape hatch):**

```
from markdown_vault_mcp.vault import Vault

vault = Vault(source_dir="/path/to/vault")
vault.writer.write(
    "0-Inbox/migrate-postgres.md",
    content="We should look into migrating to Postgres 16.",
    frontmatter={"tags": [], "created": "2026-04-19"},
)
```

**Goals for this stage:**

- Capture without deciding type or folder
- One idea per note
- Review the Inbox at least once per week

### 2. Triage (Inbox → P/A/R)

Triage is the decision step: every Inbox note either becomes a Project, Area, or Resource, or gets deleted. The `para-triage` prompt codifies the decision procedure. Give Claude the entire `0-Inbox/` folder and it processes each note sequentially, pausing for your call on anything ambiguous. What would take an hour of manual review runs in minutes.

**What Claude does autonomously:** classify unambiguous notes into their bucket, slug the filename from the title, fill type-specific frontmatter fields (`outcome`, `deadline`, `area`, `standard`) from the note body, and execute the rename and write on confirmation.

**What Claude asks about:** anything that could fit two buckets ("is this a one-off project or an ongoing responsibility?") or needs a slug when the title is generic ("thoughts"). Two shape decisions are also worth calling out:

- **Split.** When an Inbox note contains two distinct ideas, tell Claude to split. It creates two notes (one per idea) and triages each separately. Don't pre-split before triage; Claude handles it in one pass.
- **Merge.** Before classifying, Claude can search for existing notes covering the same ground. If a strong match exists, it proposes merging the inbox content into the existing note as a new section (or extending an existing section) and deleting the inbox note. This prevents the vault from accumulating near-duplicates.

The prompt walks through five steps:

1. **Load the note or notes.** If given a folder, enumerate with `list_documents` and iterate. If given a single note path, read it directly.
1. **Read and extract the central intent.** Call `read(path=note)` and identify the central subject. Ask whether the note describes a concrete deliverable with a deadline, an ongoing responsibility, or reference material.
1. **Classify** into one of three buckets:
1. **Project:** concrete outcome plus a plausible deadline; something that can be completed.
1. **Area:** ongoing responsibility with no end state (such as "Health" or "Team Management").
1. **Resource:** reference material, not requiring action.
1. **Ambiguous:** ask the user. Do not guess.
1. **Propose the move.** Present the proposed target path (`1-Projects/<slug>.md`, `2-Areas/<slug>.md`, `3-Resources/<slug>.md`) and the typed frontmatter block filled in from the note body.
1. **Execute on confirmation.**
   1. `rename(old, new, update_links=True)` preserves backlinks from other notes.
   1. `read(new)` loads the body and etag at the new path.
   1. `write(new, content=<body from read>, frontmatter=<typed frontmatter dict>, if_match=<etag from read>)` rewrites the file with the typed frontmatter, preserving the body.

See the full prompt body in `examples/para/prompts/para-triage.md`.

The prompt enforces a simple safety rule: **never rename or edit without explicit user confirmation**. When the note is ambiguous (a task that could be either a one-off Project or a recurring Area), the prompt asks the user rather than picking.

### 3. Project Work (`para-project-kickoff`)

Once a note has been classified as a Project, the `para-project-kickoff` prompt turns it into a concrete plan. This is the research work you'd otherwise skip: most people defining a project don't go back through archived work to check what's been tried, don't look across resources to find relevant reference material, don't re-read similar past projects for lessons. Claude does. You give Claude the project note; Claude does the homework and surfaces what's relevant; you approve the links to add.

The prompt walks through six steps:

1. **Verify the project is well-defined.** Read the note, check that `outcome` is a specific one-sentence definition of done (not a placeholder) and that `deadline` is a real date. If either is missing, ask the user.
1. **Survey the existing neighborhood.** Call `get_context(path=project)` to see existing backlinks, outlinks, similar notes, and tags.
1. **Resurface related material.** Run two searches:
1. If `stats()` reports `semantic_search_available=True`, call `search(query=outcome_text, mode='hybrid', limit=15)`. Otherwise fall back to `search(query=outcome_text, mode='keyword', limit=15)`.
1. Only when `semantic_search_available=True`: `get_similar(path=project, limit=10)`. Without embeddings the server refuses it.
1. **Classify results into three buckets.** For each result, use the **folder prefix fast path** when the vault follows the canonical layout:
1. `3-Resources/` → Resource
1. `4-Archive/` → archived project (similar past work)
1. `2-Areas/` → linkable Area Folder-prefix classification is one step; reading each note's frontmatter is N steps. Prefer the fast path, fall back to a targeted `search(filters={"type": "resource"})` per bucket when the layout is non-canonical.
1. **Propose links.** Present a `## Related` section grouped by bucket, with a one-sentence "why this is relevant" per link. Prefer `[[wikilinks]]`.
1. **Apply on confirmation.** Read the current project note, then `write` it back with the `## Related` section added and that read's etag as `if_match`. You can also use `edit` if you can match the section heading precisely.

See the full prompt body in `examples/para/prompts/para-project-kickoff.md`.

The kickoff prompt isn't just for project start. Re-invoke it mid-project when you're stuck: Claude will resurface whatever's changed in the vault since kickoff and propose additional links as context evolves.

Hybrid mode needs embeddings

`search(mode='hybrid')` combines BM25 keyword ranking with vector similarity via Reciprocal Rank Fusion. It requires embeddings to be built. If embeddings aren't configured, the prompt falls back to `mode='keyword'`, which still works but misses semantic matches (paraphrases, conceptual neighbors). Check `stats().semantic_search_available` before picking the mode.

### 4. Weekly Review (`para-weekly-review`)

The Weekly Review is a 10-minute guided session. Invoke the prompt, answer Claude's questions as they come, and decide on the archive candidates it surfaces. The stale-scan, area audit, and archive candidate list are what a manual review would take an hour to produce; the prompt does it in minutes so you just make the calls.

Invoke it in Claude with no arguments: it figures out the current ISO week and defaults everything:

```
In Claude, call: para-weekly-review()
```

Here is Claude's internal process across seven steps:

1. **Determine the review path.** Default is `3-Resources/reviews/<YYYY-WW>.md` (ISO week), or a user-supplied `review_path`.
1. **Enumerate active projects** with `list_documents(folder='1-Projects')` and filter client-side for `frontmatter.status == 'active'`. Record each project's path, title, deadline, and `modified_at` timestamp.
1. **Stale scan:** compute a threshold of `now - 14 * 86400` seconds and flag any active project whose `modified_at` is older (these are the candidates that need attention).
1. **Area audit.** `list_documents(folder='2-Areas')`, filter for `status=active`. For each Area, count active projects whose `area` frontmatter field matches the Area's title. Any Area with **zero** active projects is flagged as a candidate for archive or reassessment. The `area` frontmatter field is the authoritative signal; wikilinks between projects and areas are supplementary.
1. **Archive candidates.** Projects with `status=completed` still sitting in `1-Projects/` (should be moved to `4-Archive/`), plus projects stale for 30+ days (user may want to archive or revive).
1. **Write the review note** to the path from Step 1 via a direct `write()` call. The frontmatter matches the `weekly-review` template (Resource type, tagged `review`) and the body contains the seeded sections: `## Active projects`, `## Stale projects`, `## Area audit`, `## Archive candidates`, `## New projects / ideas`. The review note's section structure matches the `weekly-review.md` template (for consistency and for users who want to create reviews manually via `create_from_template`), but the prompt writes the note directly.
1. **Offer next actions.** Ask the user which archive candidates to act on. For each confirmed one: `read` the project to get the current body, frontmatter, and etag; `write` it back with `status=archived`, `archived_at=<today>`, and that etag as `if_match`; then `rename` it into `4-Archive/` only after the write succeeds.

Before writing a review note, read its destination. If it already exists, ask whether to replace it or choose a new path. An approved replacement passes the destination read's etag as `if_match`; a new note omits `if_match`.

See the full prompt body in `examples/para/prompts/para-weekly-review.md`.

The prompt presents all findings before asking for any action. It never archives, renames, or edits notes without explicit confirmation, and when the user confirms a batch ("archive all 5"), it still performs each operation individually so failures are isolated.

### 5. Archive (lifecycle transition)

Archiving is a two-step operation: flip the `status` to `archived` (and set `archived_at`), then move the file to `4-Archive/`. The order matters. The `status` field is what matters for queries; the folder is for browsing.

The easiest path is to use `para-weekly-review` Step 7, which handles the full lifecycle (surface candidates, flip status, move) with user confirmation. You can also invoke archiving ad-hoc outside the review cadence: "Claude, list everything with `status=completed` in `1-Projects/` and archive them." Claude runs `list_documents(folder='1-Projects')`, filters client-side on the frontmatter, and proposes each move for your confirmation (or batch confirmation if you prefer).

For scripting outside the prompt:

```
from datetime import date
from markdown_vault_mcp.vault import Vault

vault = Vault(source_dir="/path/to/vault")

today = date.today().isoformat()

# Flip status and add archived_at. One targeted replacement each.
vault.writer.edit(
    "1-Projects/ship-v2.md",
    old_text="status: active",
    new_text=f"status: archived\narchived_at: {today}",
)

# Move to the archive folder, preserving backlinks.
vault.writer.rename(
    "1-Projects/ship-v2.md",
    "4-Archive/ship-v2.md",
    update_links=True,
)
```

After this sequence, `search(filters={"type": "project", "status": "archived"})` surfaces the note, and `search(filters={"type": "project", "status": "active"})` excludes it, regardless of what folder it physically lives in.

## Using Templates

Templates accelerate note creation. The five PARA templates (`inbox`, `project`, `area`, `resource`, `weekly-review`) go in the vault's `_templates/` folder, as set out under [Get the prompts and templates](#get-the-prompts-and-templates).

**Use in Claude via the `create_from_template` prompt:**

The prompt will:

1. List available templates
1. Ask you to choose one
1. Gather required values (title, outcome, deadline, area, etc.)
1. Create the note with filled-in frontmatter

**Invoke via MCP prompt:**

`create_from_template` is an MCP prompt, not a Python API method. Invoke it through your MCP client (such as Claude):

```
Use the create_from_template prompt with template_name="project"
```

Without a `template_name`, the prompt lists the templates folder's templates itself, even when `MARKDOWN_VAULT_MCP_INDEX_EXCLUDE` keeps that folder out of search. It then `read`s the chosen template, substitutes placeholders, and `write`s the filled note, all through vault tools.

## Using the PARA Prompts

With `MARKDOWN_VAULT_MCP_PROMPTS_FOLDER` set ([Get the prompts and templates](#get-the-prompts-and-templates)), the `para-capture-chats`, `para-triage`, `para-project-kickoff` and `para-weekly-review` prompts are available. Each prompt file's front matter carries its description and arguments, which is what a client shows; the sections below say when to reach for each. [Running a prompt](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/prompts/#running-a-prompt) covers how each client offers them.

### `para-capture-chats`

**When to use:** at the end of a day or week, when you want ideas from your recent conversations captured into the vault without retyping them. Requires a client that exposes chat-history tools (such as Claude.ai's `conversation_search` and `recent_chats`); the prompt stops gracefully if they're not available.

```
In Claude, call: para-capture-chats()
```

Or with an explicit window:

```
In Claude, call: para-capture-chats(window='this week')
```

The prompt gathers relevant conversations and distills them topic by topic into one proposed Inbox note per topic. After you confirm, it suggests running `para-triage` on the fresh Inbox entries.

### `para-triage`

**When to use:** after capturing one or more notes in `0-Inbox/`, or any time you want to classify an untyped note into Project, Area, or Resource. Run it as part of a daily or weekly inbox sweep.

```
In Claude, call: para-triage(path='0-Inbox/')
```

Or for a single note:

```
In Claude, call: para-triage(path='0-Inbox/migrate-postgres.md')
```

The prompt iterates over the folder (or acts on the single note) and proposes a classification and target path for each note. On confirmation, it moves them.

### `para-project-kickoff`

**When to use:** right after creating a new Project note, or any time you want to define the outcome and pull in related context before starting work. Run it once per project: it's the onboarding step for the project itself.

```
In Claude, call: para-project-kickoff(path='1-Projects/ship-v2.md')
```

The prompt verifies the outcome and deadline are real, resurfaces related Resources and past archived Projects, and on confirmation adds a `## Related` section.

### `para-weekly-review`

**When to use:** weekly (or whenever you run your review cadence). Produces a dated review note and flags stale projects, zero-project Areas, and Archive candidates.

```
In Claude, call: para-weekly-review()
```

Or with an explicit path:

```
In Claude, call: para-weekly-review(review_path='3-Resources/reviews/2026-W17.md')
```

The review note is written as a Resource under `3-Resources/reviews/`, so it is searchable and linkable from other notes. Past reviews form a trail of how the vault has evolved.

## Tips and Best Practices

### Filter on status, not folder

The authoritative signal for "is this archived" is `status=archived`. The `4-Archive/` folder is a convenience (nice for browsing in a file explorer, nice for ambient separation), but a query that only checks the folder will miss archived items that haven't been moved yet and will mis-flag active items that happen to sit in an archive-adjacent folder. Always filter on `status`, not path, when writing automations.

### Archive by flipping status, then moving

When archiving a note, update `status=archived` and set `archived_at` **first**, then `rename` into `4-Archive/`. If you do the rename first, anyone querying `status=active` between the two steps will still see it as active. The `para-weekly-review` prompt enforces this order; if you archive manually, follow the same sequence.

### Link projects to areas via the `area` frontmatter field

The `area` field on a project is indexed (via `MARKDOWN_VAULT_MCP_INDEXED_FIELDS`) and makes area rollups reliable: `search(filters={"type": "project", "area": "Health", "status": "active"})` is precise and fast. Wikilinks from the project note to the area note (such as `[[health]]`) are optional and supplementary: they show up in `get_context(path)` as outlinks and help visual exploration, but the `area` field is the source of truth.

### Deadlines aren't indexed

You can store `deadline: YYYY-MM-DD` in project frontmatter, and the date round-trips cleanly, but the server does not yet support range queries like "projects with `deadline <= next week`." To spot upcoming deadlines, either:

- Filter the active-project list from `list_documents(folder='1-Projects')` client-side by parsing the `deadline` field
- Sort results by title if you use a date prefix (not recommended, as it complicates renames)
- Run the `para-weekly-review` prompt, which surfaces project deadlines in the review note

Date-range filters are tracked as a planned follow-up; see [Future Enhancements](#future-enhancements).

### Link aggressively within `## Related`, but respect direction

Same spirit as Zettelkasten: over-linking is better than under-linking. If an Area has three projects that reference a common book, link the book from each. `get_context(path)` will surface these connections later when you're editing, and `para-project-kickoff` will resurface them when you start a new related project. Don't agonize; the tools will help you rediscover what you linked.

The one rule worth keeping: link *from* projects and areas *to* resources, not the reverse. A Resource stays self-contained and `get_backlinks` recovers who cites it. Encode this in [folder conventions](#folder-conventions) so LLM clients honor it automatically.

### Let Claude split or merge captures

Two shape operations the triage prompt handles that manual workflows usually skip:

- **Split:** when an Inbox note contains two ideas, tell the triage prompt to split. Claude creates two notes, one per idea, and classifies each separately.
- **Merge:** when an Inbox note extends or restates something already in the vault, Claude proposes merging it into the existing note rather than creating a duplicate. This prevents near-duplicate accumulation, which is the main failure mode of long-lived PARA vaults.

Don't pre-split or pre-merge before triage; Claude handles both in one pass.

### Ask Claude for area assignments in batches

After a triage session produces 5-10 new projects, ask Claude to propose an `area` value for each based on the project's outcome. It's a one-shot operation that keeps the rollup queries useful and saves you from clicking through each note.

## Future Enhancements

**Date-range filter support** would enable deadline queries like `filters={"deadline": {"lte": "2026-05-01"}}`. This requires extending the FTS query layer to parse range operators on indexed date fields. Tracked as a planned follow-up issue.

**Review-cadence-aware weekly review.** The `review_cadence` frontmatter on Areas is currently informational. A future version of the `para-weekly-review` prompt could skip areas whose cadence is `monthly` or `quarterly` and it isn't their week.

**Consolidated triage-and-create prompt.** Today, triage classifies an existing Inbox note and moves it; `create_from_template` creates a new note from a template. A combined "triage a thought and create a typed note directly" prompt (with auto-suggested target folder based on classification) is possible as a `create_from_template` extension. It's a usability improvement, not a capability gap.

## Using PARA with OKF

PARA and the [Open Knowledge Format](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/okf/index.md) answer different questions. PARA decides where a note lives and how work flows through it; OKF describes what each note is and how much to trust it. A PARA vault can also be an OKF bundle (declare it by adding `okf_version: "0.3"` to the root `index.md`), and the two layers coexist once you resolve three points of friction.

**Status means two different things.** PARA overloads `status` for workflow state (`active`, `archived`), while OKF reads `status` as a lifecycle (`draft`, `stable`, `deprecated`). An archived project is not a deprecated concept, and the two vocabularies have no sensible mapping. On an OKF bundle, then, keep PARA's workflow state in its own frontmatter key (`workflow` or `para_status`) and leave `status` to OKF. The server preserves any extra keys you add, and its ranking reads only the OKF meaning, so an archived-but-current note is not quietly demoted. The shipped [`examples/para/`](https://github.com/pvliesdonk/markdown-vault-mcp/tree/main/examples/para/) templates keep `status` for PARA workflow by default (they are PARA-native, not OKF-first), so an OKF-declared vault built straight from them reports an `unknown_status` advisory on each typed note until you re-key as above. That is advisory only; it is never counted against conformance.

**Inbox captures need a type from note one.** A note is an OKF concept only when it has a non-empty `type`, but PARA's inbox holds quick captures that are classified later. The inbox template ships with a placeholder `type: Capture` so a capture is a concept the moment it lands and `okf_validate` never lists it under `missing_type`; triage replaces it with the real type. The typed templates (`project`, `area`, `resource`) already satisfy the rule.

**Wikilinks are fine while you work.** Write in whichever link style you prefer: the server resolves both `[[wikilinks]]` and root-absolute markdown links. Run `okf_convert_links` to produce the OKF link style when you are ready to share the bundle; day to day it makes no difference.

The [`examples/para/`](https://github.com/pvliesdonk/markdown-vault-mcp/tree/main/examples/para/) templates already carry the `type: Capture` inbox placeholder, and [`examples/okf/`](https://github.com/pvliesdonk/markdown-vault-mcp/tree/main/examples/okf/) adds the declaration index, typed note templates, and a prompt pack (author, verify, triage-stale, migrate) you can drop alongside the PARA prompts.

## Next Steps

- **Read the design document** for details on the linking system and search algorithms: [`docs/design/design.md`](https://github.com/pvliesdonk/markdown-vault-mcp/blob/main/docs/design/design.md)
- **Explore the MCP tools** to understand the full API: [tools reference](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/reference/tools/index.md)
- **Review the examples** for templates and prompts: [`examples/para/`](https://github.com/pvliesdonk/markdown-vault-mcp/tree/main/examples/para/)
- **Run this vault as an OKF bundle?** See the [OKF guide](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/okf/index.md) and the [`examples/okf/`](https://github.com/pvliesdonk/markdown-vault-mcp/tree/main/examples/okf/) pack
- **Prefer idea-centric knowledge management?** See the alternative workflow: [Zettelkasten](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/zettelkasten/index.md)
- **Ambient patterns**: [What you can do with it](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/#what-you-can-do-with-it) (flows the LLM handles from prose alone: URL capture, research, ad-hoc link proposal)
- **Research workflows**: [research-workflows.md](https://pvliesdonk.github.io/markdown-vault-mcp/unstable/use/research-workflows/index.md) (literature grounding, fact-checking, and writing papers from notes)
