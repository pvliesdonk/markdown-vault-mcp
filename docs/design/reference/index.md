---
okf_version: "0.3"
---

# External behavior references

These pages record external behavior, with source markers and review dates.
Read the relevant page before relying on its claims; research it again when
its `stale_after` date passes. Project decisions belong in `docs/design/`.

- [Windows CRT byte-range locks](windows-byte-locking.md) — offsets, nonblocking errors, release after a crash and binary mode for the writer lock.
- [Docker Hub PostgreSQL range tags](docker-hub-range-tags.md) — tag shapes and pagination for the scheduled image check.
- [Watchdog event filtering](watchdog-event-filtering.md) — mutation-only
  subscriptions, Linux native masks and the FSEvents 4.0.2 API floor. Read
  before changing `_file_watcher.py` subscriptions.
- [File creation permissions and default ACLs](file-creation-permissions.md) —
  kernel permission inheritance for atomic note and attachment writes.
- [LEANN query-time embedding recomputation](leann.md) — the external
  technique behind the deferred #1368 proposal; project revisit criteria
  remain in the embedding-store design.
- [CLI reader test logging lifetimes](cli-test-logging.md) — pytest capture
  teardown, root handlers and separate live destinations in the reader harness.
- [Linux ownership of disposable PostgreSQL test containers](test-postgres-container-ownership.md) —
  initial namespace identity, process liveness and static ownership labels used
  by the PostgreSQL fixture to recover after SIGKILL (#1952).
- [Bracket sets in Python's fnmatch](python-fnmatch-sets.md) — where a set
  ends, when `]`, `-` and `!` are members, and an unclosed `[`. Read before
  changing `any_case_glob` in `_path_policy.py`.
- [UTF-8 byte order mark before a frontmatter block](bom-before-frontmatter.md) —
  whether a leading BOM is content or an encoding signature under OKF 0.3
  §4, per the spec, OKF's own tooling, Unicode, RFC 3629, YAML and
  CommonMark. Read before changing how a frontmatter block is detected.
- [Python frontmatter serialization and mapping order](python-frontmatter-pyyaml.md) —
  pinned serializer keyword forwarding, recursive mapping order, formatting
  boundaries and the property names `Post` cannot take, for the document
  writer and OKF transforms.
- [Bounding a regular expression with a child process](regex-replacement-worker.md) —
  why `re` has no timeout, what `subprocess.run` does at one, and what
  `python -I` keeps off `sys.path`. Read before changing the regex worker of
  the text replacement across notes.
- [Publishing the same release a second time](repeated-publishing.md) — what
  PyPI, twine, the MCP Registry, GitHub and knope do with a file or a version
  they already have. Read before changing a publish job in `release.yml`.
- [GitHub and git behaviour behind integration branches](github-integration-branches.md) —
  up-to-date requirements, merge queue, workflow branch filters, closing
  keywords, retargeting, merge methods, knope's commit walk and git's
  review tools, as the integration-branch workflow relies on them.
- [pre-commit and the refs of a push](pre-commit-pre-push.md) — what git
  gives a pre-push hook, the one ref pre-commit passes on to its hooks, and
  the legacy hook that receives them all.
- [GitHub repository rulesets, as the protection files use them](github-rulesets.md) —
  bypass modes, the calling account's bypass, the app behind a required
  status check, allowed merge methods, which branch names a pattern
  matches, what creating a matching branch takes, what the ruleset
  endpoints return, GitHub's record of rule evaluations and the merge
  settings of the repository itself. Read before changing a file under
  `.github/rulesets/`, `.github/repository-settings.json` or
  `scripts/check_protection.py`.
- [Which pull request GitHub lists for a commit](github-commit-pull-requests.md) —
  what the endpoint for the pull requests of a commit returns for a commit
  on the default branch, and what `merge_commit_sha` holds after a merge.
  Read before changing `scripts/check_merge_method.py`.
- [How Vale resolves and installs style packages](vale-style-packages.md) —
  what an entry of `Packages` resolves to, what `vale sync` replaces, and
  which pack releases the pinned Vale loads. Read before changing
  `Packages` in `.vale.ini` or the Vale version.
- [Which styles Vale applies to a file](vale-format-sections.md) — how a
  section of `.vale.ini` is matched against a path, which section's
  `BasedOnStyles` wins, and what an empty one does. Read before adding or
  reordering a section of `.vale.ini`.
- [How GitHub stacks pull requests](github-stacks.md) — what makes a chain
  of pull requests a stack, linking one through the extension or the REST
  API, and what merging, rebasing and CI do with it. Read before changing
  the `stacking-prs` skill or telling anyone what merging a stack does.
- [What GitHub and GitLab do after a failed webhook delivery](webhook-delivery-failures.md) —
  when a delivery counts as failed, that neither host sends it again, and when
  GitLab switches the webhook off. Read before changing what `_webhooks.py`
  answers.
- [GitHub planning objects](github-planning-objects.md) — milestones,
  issue relationships, and PR design material used by roadmapping and releases.
- [GitHub repository security settings](github-repository-security-settings.md) —
  private vulnerability reporting, Dependabot alerts, push protection and the
  security policy file, as `bootstrap.yml` and `SECURITY.md` rely on them.
- [Claude as an MCP client](claude-mcp-client.md) — what Claude and Claude
  Code expect of a server that returns tasks, elicits input, serves skills or
  transfers files: negotiation, retention, polling, limits and where each
  works. Read before changing `_tasks.py` or the `okf_verify` elicitation.
- [MCP model-facing text](mcp-model-facing-text.md) — who reads each
  description field, how clients cut and index it, how FastMCP builds it from
  a docstring, and what the vendors say it should carry; the evidence behind
  the `writing-model-facing-text` skill.
- [MCP tool outcomes and errors](mcp-tool-outcomes-and-errors.md) — what the
  spec, FastMCP, the Python SDK, pvl-core, model vendors and published servers
  say and do about a tool's negative outcome versus a tool error, on the wire
  (`isError`) and in the logs.
- [Negative outcomes and faults outside MCP](negative-outcomes-and-faults.md) —
  how HTTP, gRPC, OpenTelemetry, GraphQL, JSON-RPC and five language error
  models separate a valid "no" from a fault; the companion to the MCP page.
- [Pull request size and review effectiveness](pull-request-size.md) — what
  review studies, practice guides and coding-agent benchmarks say about
  lines, files and concerns per change; the evidence behind the PR sizing
  rule in `AGENTS.md` and the `shipping-prs` skill.
- [Obsidian markdown dialect and link resolution](obsidian-markdown.md) —
  wikilinks, embeds, aliases, tags, link resolution as observed on 1.13.7
  (#1350, #1358: the tie-break, aliases never resolving, markdown destinations
  looked up vault-wide, what Obsidian writes). Read before `scanner.py`
  wikilink extraction or `fts_index.py` resolution.
- [Python packaging boundaries](python-packaging-boundaries.md) — what
  extras, draft default extras (PEP 771), console-script entry points,
  `py.typed` and overlapping installed files allow when one project serves a
  library caller, a server operator and a remote client; with the install
  footprints measured for #1473.
- [pgvector and PostgreSQL behaviour behind vector search and stored rows](pgvector-search.md) —
  the `vector` type and its limits, zero-vector scoring with `<#>` and `<=>`,
  `avg`, what `jsonb`, `text` and a btree index refuse, server-side cursors
  and the psycopg 3.3.0 cursor bug, `starts_with` (#1504). Read before
  `stores/_postgres_search.py` or `stores/_postgres_rows.py`.
- [PostgreSQL connections, errors and pooling behind the vector store](postgresql-connections.md) —
  SQLSTATE classes, connect-time failures and psycopg's password flags,
  message language, the connection pool and `conninfo_to_dict`, PgBouncer's
  pooling modes, libpq parameters and password sources (#1504). Read before
  `stores/_postgres.py`'s connecting and failure classification, or the
  error handling in `stores/postgres_vectors.py`.
- [PostgreSQL extension, schema and operations behind the vector store](postgresql-schema-and-operations.md) —
  who may install pgvector, the supported PostgreSQL and pgvector range,
  schemas and `search_path`, `pg_dump` of one schema, vacuuming and relation
  sizes (#1504). Read before `stores/_postgres.py`'s setup checks,
  `.github/workflows/postgres-range.yml` or `docs/use/postgresql.md`.
- [PostgreSQL transactions, locks, durability and COPY behind the vector store](postgresql-writes.md) —
  `REPEATABLE READ` snapshots, `DELETE` against `TRUNCATE` and `DROP`, row
  and advisory locks, timeouts, `synchronous_commit` and `fsync`, binary
  `COPY` (#1504). Read before `stores/_postgres_lease.py`,
  `stores/_postgres_tables.py`, the read snapshots in
  `stores/postgres_vectors.py`, or the durability and PgBouncer passages of
  `docs/use/postgresql.md`.
- [SQLite WAL durability, checkpoints, the WAL-reset bug and backup](sqlite-wal-durability.md) —
  what a WAL commit promises under `synchronous=FULL` and `NORMAL`,
  checkpoint modes and the `-wal`/`-shm` lifetime, `BEGIN IMMEDIATE` and
  Python's explicit transactions, which usage the WAL-reset bug threatens,
  and how to back up a live database (#1497). Read before changing how the
  SQLite vector store writes, checkpoints or closes.
- [The SQLite each installation channel brings](sqlite-runtime-by-channel.md) —
  which SQLite the Python running the server links against for the Docker
  image, PyPI through uvx or pip, the plugin and Desktop bundle, and the
  `.deb`/`.rpm` packages; how uv picks that Python; and why the index needs a
  local filesystem (#1896). Read before changing a channel's Python or the
  storage guidance.
- [SQLite read-only connections, WAL and FTS5's persisted rank](sqlite-read-only-connections.md) —
  what a `mode=ro` connection reads and refuses on a WAL database, how a
  path becomes a URI, and why FTS5's rank weights belong to the file and
  reach every open connection (#1758). Read before opening the index
  read-only or changing how `FTS_WEIGHTS` is stored.
- [CommonMark and GitHub Flavored Markdown](commonmark-gfm.md) — line endings,
  paragraph boundaries, link and reference grammar, code spans and fences, the
  #1334 decision table. Read before any regex in `scanner.py`.
- [Git push, credentials and remotes](git-push-and-remotes.md) — push refusals
  and their wording, `--porcelain`, askpass and `GIT_TERMINAL_PROMPT`, URL
  forms, `safe.directory`, `symbolic-ref` and `origin/HEAD`. Read before
  `git/health.py`, `git/push_scheduler.py`, `git/_run.py`, `git/bootstrap.py`
  or the startup operations of `git/_cli_engine.py`.
- [Git plumbing for recording handed bytes](git-recording-plumbing.md) —
  `hash-object --path` and clean filters (Git LFS included), a private index
  and what seeding it saves, `update-index --index-info`, `git commit`
  against a private index (hooks, unborn `HEAD`, `MERGE_HEAD`), the live
  index afterwards, exclude rules that plumbing does not ask (#2727). Read
  before the recording operations in `git/_cli_engine.py`.
- [Git plumbing for a merge computed away from the working tree](git-merge-plumbing.md) —
  `merge-tree --write-tree -z` (output, exit status, the conflict types it
  reports), merge attributes and Git LFS under it, `commit-tree` with two
  parents (identity, signing, hooks), `merge --ff-only` as the step that
  moves the checkout, unfinished operations, git 2.38 as the minimum
  (#2737). Read before integrating a diverged pull in `git/_cli_engine.py`.
- [Git staging, commits and rebase state](git-staging-and-commits.md) —
  pathspec magic, `add`/`check-ignore`, `commit --only` and identity, ancestry
  and fast-forward, rebase state on disk and conflict markers. Read before
  `git/strategy.py`, the unfinished-operation check in `git/_cli_engine.py`, or
  the pathspec part of `git/_run.py`.
- [Open Knowledge Format v0.3](okf-v0.3.md) — the current spec (moved to
  `open-knowledge-format/open-knowledge-format`): date-only timestamps at
  00:00 UTC, trust from current verification events only, any actor scheme,
  typeless files as non-concepts, root `index.md` metadata; the 0.2 → 0.3
  changes and the table of server departures (#2403). Read before `okf.py`,
  `_okf_write.py`, `_okf_convention.py`, `okf_bundle.py` or link resolution.
- [YAML 1.2 core schema](yaml-1-2-core-schema.md) — how YAML 1.2.2 resolves
  plain scalars, how PyYAML's YAML 1.1 resolution differs, and why writes
  must quote for both. Read before changing `_yaml12.py`, frontmatter
  parsing or any `frontmatter.dumps` call.
- [RFC 3339 timestamps](rfc3339-timestamps.md) — the `date-time` and
  `full-date` grammar OKF timestamps follow, the `Z` / `-00:00` meaning as
  RFC 9557 updated it, the open erratum on a space separator, and where
  PyYAML and `fromisoformat` depart. Read before changing timestamp parsing
  in `okf.py` or `scripts/check_references.py`.
- [Open Knowledge Format v0.2](okf-v0.2.md) — frontmatter families, trust
  tiers, `stale_after` in both texts of v0.2 (date in July, instant with offset
  since 2026-08-21), reserved files, links, conformance; the timestamp
  departures. Read before `okf.py`, `_okf_write.py`, `_okf_convention.py` or
  `okf_bundle.py`.
- [Git history and revision queries](git-history-queries.md) — `log
  -z`/`--name-status` framing, `--follow` and rename detection,
  `--since`/`--until` date semantics, `ls-tree -l`, symlink blobs, LFS
  pointers. Read before `git/query.py`.
- [obsidian-git and isomorphic-git in a shared vault](obsidian-git.md) — the
  plugin's default commit subject and placeholders, where its commit identity
  lives, when it commits, `syncMethod`/`mergeStrategy` and the pull sequence on
  desktop (system git) and mobile (isomorphic-git: no rebase, `mergeDriver`
  only, no `.gitattributes`), the `conflict-files-obsidian-git.md` note it
  writes into the vault, repository-layout settings, and what Obsidian writes
  on a new note. Read before touching the pull or conflict path in
  `git/strategy.py` / `git/conflict.py` for the other side's behaviour, or
  anything that renders or classifies commits by subject or identity.
- [Git submodules seen from a superproject](git-submodules.md) — plain nested
  repositories and gitfiles, silent skipped staging, gitlinks and
  `.gitmodules`, enumerating submodules, what superproject-level
  `add`/`ls-files`/`log`/`show` answer for a path inside one (`add` refuses
  it), how `clone`, `submodule update`, `fetch`, `merge --ff-only` and `pull`
  populate or leave a submodule, the detached HEAD `update` leaves, and the
  abort a dirty submodule causes. Read before touching `git/submodules.py`,
  the nesting operations of `git/_cli_engine.py`, or, for the submodule epics
  (#1561, #1562), `git/bootstrap.py`, the pull path in `git/strategy.py` or
  `git/query.py`.
- [FastMCP 4 protocol and server behaviour](fastmcp-4.md) — SDK field names,
  protocol-era elicitation, resource path screening, per-server tasks, and
  OAuth route mounting used by the v8 template migration (#1271).
- [fastmcp-pvl-core transfer errors and retries](fastmcp-transfer.md) —
  sink-selected HTTP errors, release on failure, and successful-upload replay.
  Read before changing `_transfer_sink.py` error handling or transfer retry
  guidance.
- [Authenticated subjects and human attribution](authenticated-subjects.md) —
  bearer client identifiers, token claims, the limits of OAuth identity for
  OKF provenance, and how eight issuers mark an application's access token.
  Read before changing `_identity.py`.
- [Python Future completion and cancellation](python-futures.md) — result
  publication, callback ordering, cancellation and executor lock ownership.
  Read before changing the index build lifecycle or writer cancellation.
- [OpenAI-compatible embedding responses](openai-compatible-embeddings.md) —
  the per-item `index` the OpenAI shape requires, how the `openai` SDK reads
  a field the endpoint left out (as `None`), ProtoJSON's omitted zero values,
  and Gemini's batches whose first item has no `index` (#2050). Read before
  changing how `providers.py` reads an embeddings response.
- [SQLite FTS5 delete cost and shadow-table architecture](sqlite-fts5.md) — why
  a content-carrying FTS5 table full-scans on non-rowid deletes (#1535), rowid
  vs. ordinary-column query plans, the `'delete'` special command's
  external-content-only restriction. Read before touching `_delete_document`,
  `_insert_sections`, or any `notes_fts` DELETE/INSERT in `fts_index.py`.

- [MCPB bundle variable substitution](mcpb-variable-substitution.md) —
  which `${...}` tokens an MCP Bundle host replaces in `mcp_config` and in
  `user_config` defaults (defaults are not substituted by the library), the
  default-versus-stored merge, `platform_overrides` env replacement in 2.1.2,
  the unreleased validator rejecting `${HOME}`, and the absence of a
  per-extension data directory. Read before `packaging/mcpb/manifest.json.in`.
- [Claude Code plugin variable substitution](claude-code-plugin-variables.md) —
  `${CLAUDE_PLUGIN_ROOT}`/`${CLAUDE_PLUGIN_DATA}`, plain `${VAR}` and
  `${VAR:-default}`, and `${user_config.*}` in a plugin's `.mcp.json`, how
  `userConfig` defaults and saved values reach the server, and the data
  directory's lifecycle. Read before `.claude-plugin/plugin/.mcp.json` or
  `plugin.json`.

- [Test sizes and test levels](test-sizes-and-levels.md) — Google's test
  sizes (what a test may use) and scopes (how much code it exercises), Bazel's
  size-to-timeout mapping, the test pyramid and its rivals (trophy, honeycomb)
  with their suggested mixes, the level at which to test a behaviour, larger
  and contract tests, and where the sources disagree.
- [Unit test design and test doubles](unit-test-design-and-doubles.md) —
  what a unit test is (solitary and sociable), Kent Beck's test properties and
  programmer-test principles, testing behaviour through public APIs, the test
  double taxonomy and when to prefer real implementations, and flaky tests.
- [pytest test design](pytest-test-design.md) — layout and import modes,
  fixtures and scopes, parametrize, markers, skip and xfail, isolation and
  order independence, pytest-xdist and pytest-randomly, timeouts, warnings and
  the built-in fixtures, as pytest 9 documents them.
- [Property-based testing, coverage and mutation testing in Python](python-property-and-coverage-testing.md) —
  what Hypothesis is for, its settings and CI profile, stateful testing, what
  branch and patch coverage do and do not measure, coverage at Google, and
  mutation testing as a measure of test quality.
- [CI pipeline design](ci-pipeline-design.md) — commit stage and later
  stages, feedback-time evidence, presubmit and postsubmit at Google, test
  selection and its safety nets, version matrices and support policies, flaky
  tests in CI, and observed pipelines of well-known Python projects.
- [OpenSSF Best Practices criteria on tests](openssf-best-practices-testing.md) —
  what the badge's passing, silver and gold levels require of automated
  tests, the test policy, CI, coverage, warnings and dynamic analysis, quoted
  from the badge project's criteria files.
- [GitHub Actions CI mechanics](github-actions-ci-mechanics.md) — events,
  path filters and skipped jobs against required checks, concurrency, runner
  sizes and job limits, caching, timeouts, reusable workflows, artifacts,
  schedules and merge-queue availability, as documented on 2026-12-09.
- [claude-code-action: who may start a run, forks, tokens and tools](claude-code-action.md) —
  the action's own checks on the actor, what it does with a pull request from
  a fork or from an author without write access, which token Claude works
  with, tag mode's tools, and what Claude Code reads and runs without a
  rule. Read before changing `.github/workflows/claude.yml`.
- [claude-code-action: how a run ends, subprocess isolation and the action's commits](claude-code-action-run.md) —
  the outputs that tell a review that came from one that did not, the Claude
  Code the action installs, why a run with background agents ends early, and
  what the subprocess scrub does without the sandbox's programs. Read before
  changing `.github/workflows/claude-code-review.yml`.

See the [research log](log.md) for completed research passes. Add project
references here as they are written.
- [Typer metadata for offline command discovery](typer-command-discovery.md) —
  vendored command types, unparsed contexts, runnable groups and native usage.
