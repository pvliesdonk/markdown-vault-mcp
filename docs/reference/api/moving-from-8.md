---
description: "What a Python program that used the vault library of markdown-vault-mcp 8.x changes to use markdown-vault-core."
kind: how-to
---

# Moving from 8.x

Up to 8.x the vault library was part of the server's package. It now has a package of its own, `markdown-vault-core`, imported as `markdown_vault_core`. The old import paths are gone; there are no aliases. This page is for Python programs that import the library. If you only run the server or its command line, nothing here concerns you.

## Change what you install

Replace `markdown-vault-mcp` with `markdown-vault-core` in your requirements. Keep both if you also run the server, or if your program reads its settings from the server's environment variables with `ProjectConfig`. The extras `embeddings`, `embeddings-api`, `summarize`, `postgres` and `all` keep their names. [Installation](../../get-started/installation.md#the-python-library) lists what each one adds.

The server requires the library at exactly its own version, so an environment that has both always has matching versions.

## Change your imports

Replace `markdown_vault_mcp` with `markdown_vault_core`. The rest of the path stays the same:

| Up to 8.x | Now |
|---|---|
| `markdown_vault_mcp.vault` | `markdown_vault_core.vault` |
| `markdown_vault_mcp.facets` | `markdown_vault_core.facets` |
| `markdown_vault_mcp.git` | `markdown_vault_core.git` |
| `markdown_vault_mcp.providers` | `markdown_vault_core.providers` |
| `markdown_vault_mcp.summarizer` | `markdown_vault_core.summarizer` |
| `markdown_vault_mcp.types`, `markdown_vault_mcp.query_types` | `markdown_vault_core.types`, `markdown_vault_core.query_types` |
| `markdown_vault_mcp.exceptions` | `markdown_vault_core.exceptions` |
| any other module of the library | the same path under `markdown_vault_core` |

These modules belong to the server and stay in `markdown_vault_mcp`: `cli`, `config`, `config_sections`, `domain`, `prompts`, `resources`, `server`, `tools` and `utils.serialization`.

## Change these names and calls

The library's settings no longer depend on the server's configuration, so some names changed as well:

| Up to 8.x | Now |
|---|---|
| `markdown_vault_mcp.config_sections.VaultSettings` | `markdown_vault_core.vault.VaultSettings` |
| `markdown_vault_mcp.config_sections.vault_settings.VaultSettings` | `markdown_vault_core.vault.VaultSettings` |
| any other name in `markdown_vault_mcp.config_sections.vault_settings` | the same name in `markdown_vault_core.vault_settings` |
| `VaultSettings.from_project_config(config)` | `markdown_vault_mcp.config_sections._assembly.settings_from_config(config)`, with the same `embedding_context_length` argument. `config` is the server's, so this needs the server's package |
| `markdown_vault_mcp.providers.get_embedding_provider(config)` | `get_embedding_provider(EmbeddingProviderSettings(...))`, both from `markdown_vault_core.providers` |
| `markdown_vault_mcp.summarizer.get_summarizer(config)` | `get_summarizer(SummarizerSettings(...))`, both from `markdown_vault_core.summarizer` |
| `markdown_vault_mcp.okf_bundle.build_okf_bundle(vault, config, folder=...)` | `build_okf_bundle(vault, folder=...)`, from `markdown_vault_core.okf_bundle` |
| `VaultSettings(report_unresolved_links=...)` and `Vault.report_unresolved_links` | removed: pass `report_unresolved_links=True` to `vault.writer.write`, `edit` or `append` |
| `VaultSettings(max_attachment_size_mb=...)` and `Vault.max_attachment_size_mb` | removed: the library never applied this limit. To apply one, compare `vault.reader.attachment_size(path)` with it before reading |
| `VaultSettings(okf_verify=...)` | removed: it configured a tool of the server. `Vault.okf_capabilities()` and `Vault.okf_stats_report()` no longer have a `verify` entry |

In `EmbeddingProviderSettings`, two fields have other names than in the server's configuration: `openai_embedding_model` is `openai_model`, and `embed_timeout_s` is `timeout`.

The git names changed too: see [Git integration](git.md#migrating-from-8x).

## What stays the same

- **Your vault and its state.** The state folder is still `.markdown_vault_mcp`. The index and the embeddings keep their format and their place, so the move itself rebuilds nothing.
- **What the library writes.** Commits without an author of their own still come from `markdown-vault-mcp`, and so does the OKF actor.

The library's loggers are named after its modules, so they now start with `markdown_vault_core`. Change a logging configuration that names `markdown_vault_mcp`.
