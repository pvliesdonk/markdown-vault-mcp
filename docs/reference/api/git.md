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
from markdown_vault_mcp.git import GitWriteStrategy
from markdown_vault_mcp.vault import Vault, VaultSettings

strategy = GitWriteStrategy(
    token="ghp_your_token",
    push_delay_s=30,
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

Group configuration in `GitWriteSettings` and pass the repository path separately:

```python { .fragment }
from pathlib import Path
from markdown_vault_mcp.git import GitWriteSettings, GitWriteStrategy

settings = GitWriteSettings(token="ghp_your_token", push_delay_s=30)
strategy = GitWriteStrategy(settings=settings, repo_path=Path("/path/to/vault"))
```

Legacy flat arguments remain supported. With `settings`, flat arguments must have their default values. The settings object takes precedence over default-valued flat arguments.

## Migrating from 4.x

`GitWriteStrategy` no longer accepts `commit_name_claim` or `commit_email_claim`. Remove these constructor arguments. The remaining `git_lfs` and `repo_path` options must now be passed by keyword, so old positional claim arguments cannot silently become LFS or repository settings:

```python { .fragment }
strategy = GitWriteStrategy(
    commit_name="vault-service",
    commit_email="vault-service@example.com",
    git_lfs=False,
    repo_path=Path("/path/to/vault"),
)
```

Author identity is supplied per write as a resolved `Principal`, through the callback's `principal=` argument. Integrations writing through `Vault` can use `markdown_vault_mcp._identity.bound_principal` around the write. Claim extraction belongs at the request boundary; the strategy does not read tokens.

Server operators keep using `MARKDOWN_VAULT_MCP_GIT_COMMIT_NAME_CLAIM` and `MARKDOWN_VAULT_MCP_GIT_COMMIT_EMAIL_CLAIM`. Configuration assembly registers those keys with the identity layer, which resolves them when the tool call arrives. A configured claim that an authenticated token cannot supply still produces its warning and falls back to the static identity.

The older startup warning about missing `git config user.email` is removed. The strategy supplies its configured committer name and email, falling back to `markdown-vault-mcp <noreply@markdown-vault-mcp>`, so an empty checkout identity is supported.

## API Reference

<!-- vale off -->
::: markdown_vault_mcp.git.GitWriteSettings

::: markdown_vault_mcp.git.GitWriteStrategy

::: markdown_vault_mcp.git.git_write_strategy
<!-- vale on -->

`GitWriteStrategy` declares every flag of the store protocol below as true.
Its `accepts_written_bytes` is computed: a subclass that overrides
`on_write_batch` or `__call__` does not inherit it. Accept the
`written_bytes` keyword in both, then set `accepts_written_bytes = True`.

## Implementing a store

A store is an object that satisfies the `VersionedStore` protocol of
`markdown_vault_mcp.git`. Its write half is `Versioner`, and that half
declares everything the vault asks of a store when a write completes. Every
member is required. `isinstance(store, VersionedStore)` is false for an object
that lacks one, and a type checker rejects it where a `VersionedStore` is
expected.

| Member | What the store declares |
|--------|-------------------------|
| `accepts_batch` | `True`: one tool call's writes arrive together, in one `on_write_batch` call. `False`: every write arrives in its own `__call__`. |
| `accepts_old_path` | Whether `__call__` is given `old_path=` for a rename |
| `accepts_principal` | Whether `__call__` is given `principal=`, the identity that made the write |
| `accepts_primary_paths` | Whether `on_write_batch` is given `primary_paths=` |
| `accepts_written_bytes` | Whether both methods are given `written_bytes=`, the bytes each write stored |
| `__call__(path, content, operation, *, old_path=None, principal=None, written_bytes=None)` | Records one write |
| `on_write_batch(items, tool_name, *, primary_paths=None, written_bytes=None)` | Records one tool call's writes as one change |

A flag is a `bool` the store exposes as a class attribute or as a read-only
property. The vault reads the flags once, when it is built, and passes a
keyword only where the matching flag is true. Both methods still declare every
keyword.

A store that does not batch sets `accepts_batch = False` and still defines
`on_write_batch`, which is then never called and can have an empty body. A
store that batches still receives `__call__` for a write made outside a tool
call.

The names are the same ones a plain `on_write` function can set as
attributes. For a function they stay optional. See
[`WriteCallback`](types.md).

<!-- vale off -->
::: markdown_vault_mcp.git.Versioner
<!-- vale on -->
