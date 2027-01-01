---
description: "The Vault class, the library's entry point, and how to construct and configure it."
kind: reference
---

# Vault

The `Vault` class is the primary public API for the library. MCP tools, CLI commands, and direct integrations all go through this class. It is a thin composition root: the read / write / graph / index operations live on the four facets, reached through the `reader` / `writer` / `graph` / `index` accessors (see [Facets](facets.md)).

Import `Vault` and every other name a program needs from `markdown_vault_core`. [Supported names](supported-names.md) lists them and says what the compatibility promise covers.

## Quick Start

Install the library with `pip install "markdown-vault-core"` ([Installation](../../get-started/installation.md#the-python-library)).

Construction uses `VaultSettings`: pass `source_dir` plus a `VaultSettings` carrying the configuration knobs. Collaborator objects (`embedding_provider`, `summarizer`, `git_strategy`, `on_write`, and `chunk_strategy`) stay explicit keywords.

```python { .run data-expect="results" }
from pathlib import Path
from markdown_vault_core import Vault, VaultSettings

# Basic read-only vault (all settings at their defaults)
vault = Vault(source_dir=Path("/path/to/vault"))
stats = vault.index.build_index()
print(f"Indexed {stats.documents_indexed} documents")
vault.close()

# Configured vault: knobs travel on VaultSettings
vault = Vault(
    source_dir=Path("/path/to/vault"),
    settings=VaultSettings(
        read_only=False,
        index_path=Path("/path/to/index.db"),
        exclude_patterns=[".obsidian/**"],
    ),
)

# Build (or refresh) the index before the first search: construction never builds it
vault.index.build_index()

# Search (reader facet)
results = vault.reader.search("query text", limit=10)
for r in results:
    print(f"{r.path}: {r.title} (score: {r.score:.2f})")

# Read a document (reader facet)
note = vault.reader.read("Journal/note.md")
print(note.content)
vault.close()
```

## Ownership

`close()` releases what the vault opened: its index, its writer thread and the write-callback queue. The collaborators you pass in (`embedding_provider`, `summarizer`, `git_strategy`, `on_write`) stay yours. Close them after the vault, so a git push flush follows the drained commits.

## A vault without a store

Leave `git_strategy` out and the vault keeps no history. It builds its own store for that, the one a served vault has with `MARKDOWN_VAULT_MCP_VERSION_CONTROL=none`, and `close()` closes it. The store looks for no repository and runs no git command, even when the folder is inside one. Such a vault answers as that served vault does:

- `reader.get_history()` and `reader.get_diff()` check their arguments, then return nothing. A bad date, a bad revision, a path outside the vault, or both or neither of the diff bases raises `InvalidRequestError`.
- `reader.read_revision()` checks its arguments, then raises `InvalidRequestError`, because there is no revision to read.
- A write result carries no `previous_revision`.
- `current_revision()` returns `None`, and `reconcile_index_with_revision()` never reindexes: it returns `"current"`, or `"deferred"` while a reindex you handed to `adopt_boot_reindex()` is still running.
- `force_pull()` returns a `PullResult` with `applied=False` and the outcome `pull_disabled`; `force_push()` returns a `PushResult` with `applied=False` and the outcome `no_history`.
- `is_managed` is `False`, `sync_health()` returns `None`, `synchronizes` is `False` and `last_synchronized` is `None`.

To record writes, pass a `GitWriteStrategy` as both `git_strategy` and `on_write`.

Pass `vector_store=` to use a vector store you opened (the vault never closes or rebuilds it) or `vector_backend=` to choose the backend the vault opens and closes its store with.

## Recording several writes as one change

A vault with a store records each write on its own. To record a piece of work that touches several notes as one change, make its writes inside `group_writes()`:

```python { .fragment }
with vault.group_writes("import-minutes"):
    for path, text in minutes.items():
        vault.writer.write(path, text)
```

The label describes the change when it touched more than one note: in a git repository, the commit above is `import-minutes: 12 files`. A change that touched one note is described by that note's path instead, and one that is a folder move by its two folders.

- **It isn't a transaction.** Each write reaches the file at once. If the block raises, the writes it made stay, and the vault records them together.
- **Recording doesn't hold you up.** It happens in the background after the block ends.
- **A group belongs to its block and its vault.** Writes made through `asyncio.to_thread()` in the block join it. A write from a `threading.Thread` you start, from work still running when the block ends, or to another vault is recorded on its own.
- **A group inside a group** becomes a change of its own.
- **A pull or a history read during the block** first records what was written so far, so the group becomes two changes.
- **A change has one author.** A write by [another author](#naming-who-makes-a-change) than the one before it also starts a new change, with the same label.

Without a store, or with an `on_write` callback that didn't set `accepts_batch`, the block changes nothing.

## Naming who makes a change

A store records changes under the identity it was configured with. To record them under someone else, make the writes inside `change_author()`:

```python { .fragment }
from markdown_vault_core import change_author

with change_author(name="Ann Jansen", email="ann@example.com"):
    vault.writer.write("minutes/2026-12-31.md", text)
```

In a git repository, Ann is now the author of that commit, and the configured `commit_name` and `commit_email` stay its committer. If you leave out the name or the email, or pass a blank one, the configured one is used.

- **It names who asked for the change, not who wrote the text.** The `generated` stamp of an OKF note doesn't take it; [name the producer](#naming-who-wrote-a-text) for that.
- **It covers every vault you write to in the block.** Writes made through `asyncio.to_thread()` and tasks started in the block keep the author, even when they outlive it. A `threading.Thread` you start doesn't take it.
- **A block inside a block** replaces the author whole. If the inner one names no email, the configured email is used, not the outer one's.

::: markdown_vault_core.change_author

## Naming who wrote a text

With `VaultSettings.okf_write`, the vault stamps each [OKF](../../use/okf.md) note it saves with a `generated` record of its producer and the time. Who wrote the text is not something a vault can know, so the record says `markdown-vault-mcp/<version>` until you name the producer with `okf_producer()`:

```python { .fragment }
from markdown_vault_core import change_author, okf_producer

with change_author(name="Ann Jansen"), okf_producer("research-agent/2.1"):
    vault.writer.write("findings/retention.md", text, {"type": "Finding"})
```

Here Ann asked for the change and an agent wrote the text. Use `human:<id>` only when a person wrote it.

::: markdown_vault_core.okf_producer

## Moving embeddings to another store

Switching `VaultSettings.embedding_store` leaves the new store empty, and filling it from scratch embeds every note again. `import_embeddings()` copies the embeddings you already have:

```python { .fragment }
from pathlib import Path
from markdown_vault_core import EmbeddingSource, import_embeddings

report = import_embeddings(
    EmbeddingSource("numpy", path=Path("/path/to/embeddings")),
    source_dir=Path("/path/to/vault"),
    settings=settings,  # names the store to fill
    embedding_provider=provider,
)
print(f"{report.reused} copied, {report.embedded} embedded")
```

- **It opens the vault itself.** Close your own `Vault` on the same files first. One in another process is refused, but one in the same process isn't noticed, and the two can overwrite each other's work.
- **It needs what your `Vault` gets.** Pass the same settings, provider and, if you set one, `chunk_strategy`, because the import also brings the index up to date.
- **It copies only what is still right.** A chunk whose text changed is embedded again. A source made with another embedding model is refused.
- **It fills the configured store in one step.** The source is only read, so you can delete it afterwards.
- **`dry_run=True` counts and changes nothing.** You can use it while a server runs.
- **A refusal is an `EmbeddingImportRefused`.** Its `reason` is a fixed word, such as `same_store` or `identity_differs`, that your program can act on.

The server offers the same import as a [command](../../use/embeddings.md).

<!-- vale off -->
::: markdown_vault_core.import_embeddings

::: markdown_vault_core.EmbeddingSource

::: markdown_vault_core.EmbeddingImportReport
<!-- vale on -->

## Folder conventions

A conventions file says how the notes in its folder are to be written. The vault owner writes it, and its default name is `.conventions.md`. Conventions files stay out of the index. Ask the vault for the ones that apply before you write:

```python { .fragment }
for entry in vault.get_conventions("projects/atlas.md"):
    print(f"{entry.path}:\n{entry.content}")
```

The entries run from the vault root down to the note's folder, and each one adds to those before it. The note doesn't have to exist. `list_convention_folders()` names every folder that has a conventions file of its own. Both read the disk, so they answer before the index is built. `VaultSettings.conventions_file` changes the file's name, and `None` turns conventions off.

## Note templates

Templates live in the folder that `VaultSettings.templates_folder` names. Searches and listings of the vault's notes leave them out, so they have a listing of their own:

```python { .fragment }
for path in vault.list_templates() or []:
    print(path)

template = vault.reader.read("_templates/meeting.md")
```

`list_templates()` returns `None` when there is no such folder and an empty list when the folder holds no templates. It reads the disk, so it also answers before the index is built.

## Reading OKF records

A vault can be an [OKF bundle](../../use/okf.md), whose notes record their status, sources and reviews in their frontmatter. `okf_state()` says whether to read this vault as one, and `okf_annotation()` says what a note's records amount to:

```python { .fragment }
from markdown_vault_core import okf_annotation

hits = vault.reader.search("retention policy")
if vault.okf_state().active:
    for hit in hits:
        okf = okf_annotation(
            hit.path, hit.frontmatter, frontmatter_error=hit.frontmatter_error
        )
        if okf is not None:
            print(hit.path, okf["status"], okf["trust_tier"])
```

The annotation repeats what the note claims; the library doesn't check it.

<!-- vale off -->
::: markdown_vault_core.okf_annotation

::: markdown_vault_core.OkfState
<!-- vale on -->

## Exporting an OKF bundle

`build_okf_bundle()` packs the vault, or one folder of it, into a zip archive in the Open Knowledge Format. It changes nothing in the vault:

```python { .fragment }
from pathlib import Path

from markdown_vault_core import build_okf_bundle

bundle = build_okf_bundle(vault, folder="guides")
Path("guides.zip").write_bytes(bundle.data)
```

Build the index first: links between notes are rewritten to the form OKF recommends from what the index knows about them.

<!-- vale off -->
::: markdown_vault_core.build_okf_bundle

::: markdown_vault_core.OkfBundleResult
<!-- vale on -->

## Synchronising with a remote

A vault whose store exchanges revisions with a remote does so on request too:

- `force_pull()` brings the remote's revisions in and `force_push()` publishes the vault's own. Both wait for the remote and return what happened. With `dry_run=True` neither changes the vault's files or the remote. A pull then reports what it would bring in. A push cannot be previewed and answers `not_previewable`.
- `reconcile_index_with_revision(source=...)` updates the index after a pull; `force_pull()` leaves that to you.
- `is_managed` says whether the vault made its copy from a remote it was given, as a served vault does with `MARKDOWN_VAULT_MCP_GIT_REPO_URL`.
- `sync_health()` returns a `SyncHealth` while changes are not recorded or do not reach the remote, and `None` otherwise.
- `synchronizes` says whether the vault pulls or pushes at all. `last_synchronized` is the UTC time when it last held everything its other copies had published, or `None` until it has synchronized since it was opened. The time stands still while the remote cannot be reached.
- `current_revision()` returns `None` when nothing is recorded yet and when the revision cannot be read. Pass `strict=True` to get the error in the second case.

## Migrating from 4.x

The 31 configuration keywords on `Vault` have been removed. Move each value to the same-named field on `VaultSettings`. Replace `Vault(source_dir=root, read_only=False, index_path=index)` with:

```python { .fragment }
vault = Vault(
    source_dir=root,
    settings=VaultSettings(read_only=False, index_path=index),
)
```

Old keywords now raise `TypeError`, including when their values match the defaults or when `settings` is also supplied. `source_dir` and the five collaborator keywords remain on `Vault`.

Omitting `settings` (or passing `None`) uses `VaultSettings()`. Library defaults are unchanged: read-only, no chunk overlap, and no overwrite protection once writes are enabled. Server configuration continues to use its own defaults through [configuration assembly](config.md).

## Build completion

Synchronous, asynchronous, and legacy background builds use one build lifecycle. The Future from `vault.index.build_index_async()` completes after the scan, completion-marker write, and readiness update. Marker-write failures raise through this Future. Pending builds can be cancelled; running builds finish normally. The legacy `start_background_build_index()` method schedules work once on the same writer.

## Index freshness after writes

File writes complete before returning; index updates run on the background writer. For a following library search or graph read, use `vault.index.wait_for_drain(timeout=60)` and check whether it returns `True`. A disk `read` does not need this wait.

Link conversion, index generation, rename with `update_links=True`, and folder move perform their own queued refresh before reading index data. They fail before mutation if that refresh fails or exceeds 60 seconds. A timeout raised by the refresh job propagates as that job error; the generic refresh-timeout message is reserved for expiration of the wait budget. The wait covers prior writes; it does not isolate concurrent edits. The same 60-second budget covers the preceding build and its readiness update, including synchronous and background builds. A failed or cancelled build blocks these mutations; an index with no scheduled build still supports rename and folder move. OKF generators still reject an index that was never built. Healthy notes continue to receive vector updates when another note in their refresh batch fails. Retrying that batch reuses matching stored vectors, avoiding repeated provider requests for unchanged notes. Direct `DocumentManager` integrations can supply the `sync_index` callback to provide the same boundary.

## API Reference

<!-- vale off -->
::: markdown_vault_core.VaultSettings

::: markdown_vault_core.Vault
    options:
      filters: ["!^_[^_]"]
<!-- vale on -->
