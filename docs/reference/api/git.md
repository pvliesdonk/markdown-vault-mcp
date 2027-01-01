---
description: "The git module: commit strategies, history and diffs for a vault under git."
kind: reference
---

# Git Integration

The `git` module provides:

- Auto-commit + deferred push for write operations (via `on_write`)
- Periodic pull (ff-only) primitives used by the server to keep the working tree up to date

## Quick Start

```python { .fragment }
from pathlib import Path
from markdown_vault_core import (
    GitWriteSettings,
    GitWriteStrategy,
    Vault,
    VaultSettings,
)

strategy = GitWriteStrategy(
    GitWriteSettings(token="ghp_your_token", push_delay_s=30),
)

vault = Vault(
    source_dir=Path("/path/to/vault"),
    settings=VaultSettings(read_only=False),
    on_write=strategy,
)

# Writes are now auto-committed and pushed
vault.writer.write("notes/new.md", "Hello world")

# Clean up on shutdown: the vault first, then the strategy you built
vault.close()
strategy.close()
```

## Settings object

`GitWriteStrategy` takes its configuration as one `GitWriteSettings` object, positionally or as `settings=`. The repository path is a separate keyword:

```python { .fragment }
from pathlib import Path
from markdown_vault_core import GitWriteSettings, GitWriteStrategy

settings = GitWriteSettings(token="ghp_your_token", push_delay_s=30)
strategy = GitWriteStrategy(settings, repo_path=Path("/path/to/vault"))
```

Omitting `settings` (or passing `None`) uses `GitWriteSettings()`. The settings object is frozen; use `dataclasses.replace` to derive a changed copy.

## Version control on or off

`GitWriteSettings.version_control` names what keeps the vault's history:

- `"git"`, the default, uses the repository the folder is in. A folder in no repository has no history.
- `"none"` keeps no history and runs no git command, even for a folder inside a repository.

Any other value raises `ConfigurationError`. Use the setting when your program decides per vault:

```python { .run data-expect="settings" }
from markdown_vault_core import GitWriteSettings

keep_history = False
settings = GitWriteSettings(version_control="git" if keep_history else "none")
```

A vault that never keeps a history needs no strategy at all: see [A vault without a store](vault.md#a-vault-without-a-store).

## API Reference

<!-- vale off -->
::: markdown_vault_core.GitWriteSettings

::: markdown_vault_core.GitWriteStrategy
    options:
      members: [flush, close]

::: markdown_vault_core.PullResult

::: markdown_vault_core.PushResult

::: markdown_vault_core.SyncHealth
<!-- vale on -->

A program constructs a `GitWriteStrategy`, hands it to a `Vault` and closes it. Its other methods are what the vault calls on its store; use the vault's own operations instead.

Writing a subclass is not supported yet. `GitWriteStrategy` declares every flag of the store protocol below as true.
Its `accepts_written_bytes` is computed: a subclass that overrides
`on_write_batch` or `__call__` does not inherit it. Accept the
`written_bytes` keyword in both, then set `accepts_written_bytes = True`.

## Implementing a store

Implementing a store outside this repository is not supported yet ([#2011](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2011)). The protocol below can change in any release.

A store is an object that satisfies the `VersionedStore` protocol of
`markdown_vault_core.git`. Its write half is `Versioner`, and that half
declares everything the vault asks of a store when a write completes. Every
member is required. `isinstance(store, VersionedStore)` is false for an object
that lacks one, and a type checker rejects it where a `VersionedStore` is
expected.

| Member | What the store declares |
|--------|-------------------------|
| `accepts_batch` | `True`: the writes of one [group](vault.md#recording-several-writes-as-one-change) arrive together, in one `on_write_batch` call. `False`: every write arrives in its own `__call__`. |
| `accepts_old_path` | Whether `__call__` is given `old_path=` for a rename |
| `accepts_principal` | Whether `__call__` is given `principal=`, the identity that made the write |
| `accepts_primary_paths` | Whether `on_write_batch` is given `primary_paths=` |
| `accepts_written_bytes` | Whether both methods are given `written_bytes=`, the bytes each write stored |
| `__call__(path, content, operation, *, old_path=None, principal=None, written_bytes=None)` | Records one write |
| `on_write_batch(items, tool_name, *, primary_paths=None, written_bytes=None)` | Records the writes of one group as one change, all by the same author; `tool_name` is the group's label |

A flag is a `bool` the store exposes as a class attribute or as a read-only
property. The vault reads the flags once, when it is built, and passes a
keyword only where the matching flag is true. Both methods still declare every
keyword.

A store that does not batch sets `accepts_batch = False` and still defines
`on_write_batch`, which is then never called and can have an empty body. A
store that batches still receives `__call__` for a write made outside a
group.

The names are the same ones a plain `on_write` function can set as
attributes. For a function they stay optional. See
[`WriteCallback`](types.md).

<!-- vale off -->
::: markdown_vault_core.git.Versioner
<!-- vale on -->
