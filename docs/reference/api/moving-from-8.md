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

Import every [supported name](supported-names.md) from `markdown_vault_core` itself, whatever module it came from:

| Up to 8.x | Now |
|---|---|
| `markdown_vault_mcp.vault` | `markdown_vault_core` |
| `markdown_vault_mcp.facets` | `markdown_vault_core` |
| `markdown_vault_mcp.git` | `markdown_vault_core` |
| `markdown_vault_mcp.providers` | `markdown_vault_core` |
| `markdown_vault_mcp.summarizer` | `markdown_vault_core` |
| `markdown_vault_mcp.types`, `markdown_vault_mcp.query_types` | `markdown_vault_core` |
| `markdown_vault_mcp.exceptions` | `markdown_vault_core` |
| a name that is not supported, in any module of the library | the same path under `markdown_vault_core`, without a promise that it stays |

These modules belong to the server and stay in `markdown_vault_mcp`: `cli`, `config`, `config_sections`, `domain`, `prompts`, `resources`, `server`, `tools` and `utils.serialization`.

## Change these names and calls

The library's settings no longer depend on the server's configuration, so some names changed as well:

| Up to 8.x | Now |
|---|---|
| `markdown_vault_mcp.config_sections.VaultSettings` | `markdown_vault_core.VaultSettings` |
| `markdown_vault_mcp.config_sections.vault_settings.VaultSettings` | `markdown_vault_core.VaultSettings` |
| any other name in `markdown_vault_mcp.config_sections.vault_settings` | the same name in `markdown_vault_core.vault_settings` |
| `VaultSettings.from_project_config(config)` | `markdown_vault_mcp.config_sections._assembly.settings_from_config(config)`, with the same `embedding_context_length` argument. `config` is the server's, so this needs the server's package |
| `markdown_vault_mcp.providers.get_embedding_provider(config)` | `get_embedding_provider(EmbeddingProviderSettings(...))`, both from `markdown_vault_core` |
| `markdown_vault_mcp.summarizer.get_summarizer(config)` | `get_summarizer(SummarizerSettings(...))`, both from `markdown_vault_core` |
| `markdown_vault_mcp.okf_bundle.build_okf_bundle(vault, config, folder=...)` | `build_okf_bundle(vault, folder=...)`, from `markdown_vault_core`. For a folder that isn't there it raises `DocumentNotFoundError`, where it used to return an empty archive |
| `Vault.conventions.for_path(path)` and `.list_folders()` | `Vault.get_conventions(path)` and `Vault.list_convention_folders()` |
| `Vault.okf.state()` | `Vault.okf_state()`. Of what it returns, `server_actions_active` is now `own_actions_active` |
| `markdown_vault_mcp.okf.derive_annotation(frontmatter, path=path)` | `okf_annotation(path, frontmatter)`, from `markdown_vault_core`. It returns `None` for a note that OKF says nothing about |
| `principal.subject` and `principal.kind` in a write callback that sets `accepts_principal` | removed: the library knows only the `display_name` and `email` that [`change_author()`](vault.md#naming-who-makes-a-change) was given. Keep what else you know about the caller in your own program |
| `Vault.path_policy` | removed: to check a path before you use it, call `vault.reader.check_file`, `vault.reader.check_folder` or `vault.writer.check_target`. Each returns the path in its canonical spelling |
| `VaultSettings(report_unresolved_links=...)` and `Vault.report_unresolved_links` | removed: pass `report_unresolved_links=True` to `vault.writer.write`, `edit` or `append` |
| `VaultSettings(max_attachment_size_mb=...)` and `Vault.max_attachment_size_mb` | removed: the library never applied this limit. To apply one, compare `vault.reader.attachment_size(path)` with it before reading |
| `VaultSettings(okf_verify=...)` | removed: it configured a tool of the server. `Vault.okf_capabilities()` and `Vault.okf_stats_report()` no longer have a `verify` entry |

In `EmbeddingProviderSettings`, two fields have other names than in the server's configuration: `openai_embedding_model` is `openai_model`, and `embed_timeout_s` is `timeout`.

The git names changed too: see [Git integration](git.md#migrating-from-8x).

## What stays the same

- **Your vault and its state.** The state folder is still `.markdown_vault_mcp`. The index and the embeddings keep their format and their place, so the move itself rebuilds nothing.
- **What the library writes.** Commits without an author of their own still come from `markdown-vault-mcp`, and so does the OKF actor.

The library's loggers are named after its modules, so they now start with `markdown_vault_core`. Change a logging configuration that names `markdown_vault_mcp`.
