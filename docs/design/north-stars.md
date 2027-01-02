# Subsystems governed by a north star

A north star describes the intended end state of one complex subsystem: the
few big ideas that take many milestones to come true, and why they matter. It
exists so that small changes add up to that picture instead of drifting from
it. It is not a plan, a specification or a record of decisions: the
[roadmap](roadmap.md) orders the work, and [design.md](design.md) says what is
built today.

The `working-under-a-north-star` skill
([.agents/skills/working-under-a-north-star](../../.agents/skills/working-under-a-north-star/SKILL.md))
says how to judge a change to a subsystem listed here. The
`writing-a-north-star` skill
([.agents/skills/writing-a-north-star](../../.agents/skills/writing-a-north-star/SKILL.md))
says how to write, revise or reopen a north star.

## Governed subsystems

### OKF

- **North star:** [okf-north-star.md](okf-north-star.md), adopted on
  11 September 2026 ([#1450](https://github.com/pvliesdonk/markdown-vault-mcp/pull/1450))
  and again on 25 November 2026
  ([#2476](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2476)), after it was
  reopened ([#2459](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2459)).
  Amended on 29 November 2026 with the storage north star, which separates
  the stored bundle from the one the server presents
  ([#2637](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2637)).
- **Under it:** [okf-roadmap.md](okf-roadmap.md) sequences the work.
  [okf.md](okf.md) records the earlier design; it is historical wherever it
  conflicts with the north star.
  [reference/okf-v0.3.md](reference/okf-v0.3.md) records what the external
  specification says.
- **Governs these modules** in `src/markdown_vault_mcp/`: `okf.py`,
  `_okf_write.py`, `_okf_convention.py`, `_okf_log_repair.py`, `okf_bundle.py`,
  `managers/okf_migrate.py`, `okf_navigation.py`, `citations.py`, `managers/citations.py`,
  `_frontmatter_splice.py`, `_trivial_edit.py` and `_yaml12.py`.
- **Governs OKF behaviour anywhere else:**
  - code that branches on OKF detection or the OKF settings (`OkfDetector`,
    `okf_mode`, `okf_write`, `okf_verify`);
  - the tools tagged `okf` or `okf-enforce`;
  - the OKF server-instructions snippet;
  - link resolution where OKF decides a link's meaning;
  - how reserved files (`index.md`, `log.md`) are written, recovered or
    merged;
  - the user guide [docs/use/okf.md](../use/okf.md).

### Version control

- **North star:** [version-control-north-star.md](version-control-north-star.md), adopted on 25 November 2026 by merging [#2501](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2501), after spike [#2462](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2462). Amended on 7 December 2026 by [#2731](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2731), after research [#2728](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2728): the other writers are in other copies, and a shared checkout carries no guarantee.
- **Under it:** epic [#1313](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1313) (the libgit2 engine) and the roadmap's "Reliable Git integration" and "Vaults with git submodules" sections sequence the work.
- **Governs these modules** in `src/markdown_vault_mcp/`: the `git/` package, `managers/git_query.py`, `_tools/git.py`, `write_callback.py`, `_commit_scope.py`, `_server_commit_scope.py` and `_webhooks.py`.
- **Governs version-control behaviour anywhere else:**
  - code that branches on whether a vault has version control, or on the git settings;
  - the history, revision-read and sync tools;
  - refusals of writes into nested repositories;
  - the user guide's git pages.

### Storage

- **North star:** [storage-north-star.md](storage-north-star.md), adopted on 29 November 2026 by merging [#2637](https://github.com/pvliesdonk/markdown-vault-mcp/pull/2637), after spike [#2463](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2463) ([#2538](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2538)). Rewritten as an end state, adopted by merging [#3304](https://github.com/pvliesdonk/markdown-vault-mcp/pull/3304) ([#3292](https://github.com/pvliesdonk/markdown-vault-mcp/issues/3292)).
- **Under it:**
  - epic [#1499](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1499) (embedding storage) and the storage side of epic [#1474](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1474) (database-owned vaults);
  - the roadmap's "Sustainable embedding storage and search" and "Versioned vaults without Git" sections;
  - [operating-envelope.md](operating-envelope.md), which records the measured capacity.
- **Governs these modules** in `src/markdown_vault_mcp/`: the `stores/` and `indexing/` packages, `fts_index.py`, `_fts_connection.py`, `_fts_queries.py`, `interfaces.py`, `source_probe.py`, `scanner.py` except its chunkers, `tracker.py`, `embed_text.py`, `managers/index.py`, `managers/embeddings.py`, `managers/_vector_slot.py` and `managers/embedding_import.py`. `indexing/head_reconciler.py` is where it meets version control: version control says when the vault moved, and this north star decides what the index does about it.
- **Governs storage behaviour anywhere else:**
  - what the vault holds: the setting that bounds it, and path admission (`_path_policy.py`) where it applies that bound;
  - any code that reads or writes the vault without going through the store, or that uses the search index to find out what exists;
  - the embedding providers, where they meet the stores (`providers.py`);
  - how metadata (conventions, templates, history) is offered apart from the data;
  - the user guide's storage pages (`docs/use/storage.md`, `embeddings.md`, `embedding-stores.md`, `embedding-state.md`, `postgresql.md`).

### The library and its public surfaces

- **North star:** [library-north-star.md](library-north-star.md), adopted on 30 December 2026 by merging [#3187](https://github.com/pvliesdonk/markdown-vault-mcp/pull/3187), after spike [#2464](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2464) ([#2540](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2540)). Rewritten as an end state, adopted by merging [#3301](https://github.com/pvliesdonk/markdown-vault-mcp/pull/3301) ([#3292](https://github.com/pvliesdonk/markdown-vault-mcp/issues/3292)).
- **Under it:** epics [#1471](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1471) (the first-class library) and [#2011](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2011) (custom backends), and the roadmap's "First-class library" and "Hosted terminal discovery" sections.
- **Governs these modules** in `src/markdown_vault_mcp/`: `vault.py`, the `facets/` package, `types.py`, `query_types.py`, `exceptions.py`, `cli.py` and the `_cli_*.py` modules.
- **Governs the public surfaces anywhere else:**
  - which names are supported, and the guards that pin them (`tests/public_import_surface.txt`);
  - the distributions, and what each depends on (`pyproject.toml`);
  - any import from library code to the server stack, and any private access from the server to the library;
  - whether a protocol in `interfaces.py` or `git/interfaces.py` is supported for outside implementers;
  - whether a tool's payload is the library's own result type;
  - what counts as a breaking change on each surface, which `AGENTS.md` states;
  - the library's documentation (`docs/reference/api/`).

### The release system

- **North star:** [release-north-star.md](release-north-star.md), adopted on 30 December 2026 by merging [#3192](https://github.com/pvliesdonk/markdown-vault-mcp/pull/3192), after spike [#2465](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2465) ([#2547](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2547)).
- **Under it:**
  - `design.md`, "Release channels", which describes what is built;
  - the contributor page [release-process.md](../contribute/release-process.md);
  - the `releasing` and `writing-release-notes` skills.

  [release-vision.md](release-vision.md) and [release-migration.md](release-migration.md) are historical.
- **Governs:**
  - `knope.toml`, `distributions.toml`, and the version fields and pins that knope or a script stamps;
  - the workflows `release-prepare.yml`, `release.yml`, `build-release.yml`, `release-notes-publish.yml`, `unstable.yml` and `pre-release-check.yml`;
  - the scripts they run, such as `distributions.py`, `stamp_manifests.py`, `promotion_guard.sh`, `promote_release_notes.py`, `port_bookkeeping.sh`, `package_milestones.py` and `edge_commit.sh`;
  - `packaging/`, and the composite actions that build the desktop bundle and the plugin;
  - the checks on pull-request titles and bodies, where they feed the version and the changelog;
  - `CHANGELOG.md` and `docs/releases/`.

## Not yet governed

This subsystem is to get a north star. Its research issue informs it, and its
writing issue carries the scope the account holder chose:

| Subsystem | Research | North star |
|---|---|---|
| The documentation system | [#2467](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2467) | [#2557](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2557) |

A subsystem moves into the governed list in the change that adopts its north
star.

## Deliberately ungoverned

### Search

How search fuses, ranks, groups and trims its results, how notes are cut into
chunks, and what the exclude settings keep out of it have no north star. In the
account holder's words, 2 January 2027: "I'm happy with the current hybrid
search and there is no 'big idea ' that is not already implemented"
([#3292](https://github.com/pvliesdonk/markdown-vault-mcp/issues/3292)). A
change is judged against [design.md](design.md): "Index exclusion", "Hybrid
Search: Reciprocal Rank Fusion" and the sections after it. A north star is
written if a new big idea comes up.

This covers `managers/search.py`, `managers/_ranking.py`, `_path_search.py` and
the chunkers in `scanner.py`. The listings in `managers/search.py` that say
which notes exist are storage's, and so are the indexes and vector stores that
search reads.

### Vault views

The MCP app and its visual surfaces have no north star. In the account
holder's words, 28 November 2026: "The visual surface does not have an actual
*vision*.  It has been created ad-hoc." They chose to omit a north star and
record why ([#2466](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2466)).
A change to vault views is judged on its own issue's outcome. A north star is
written if a vision forms.
