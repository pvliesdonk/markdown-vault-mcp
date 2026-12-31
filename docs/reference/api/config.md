---
description: "The configuration module: loading settings from environment variables into typed dataclasses."
kind: reference
---

# Configuration

The `config` module loads configuration from environment variables and provides a typed dataclass for all settings.

## Quick Start

`to_vault_settings` maps a loaded configuration onto a `VaultSettings`, and `to_vault_instances` resolves the constructed collaborators (embedding provider, summarizer, git strategy). Together they feed `Vault` construction:

```python { .fragment }
import os
from markdown_vault_mcp.config import ProjectConfig
from markdown_vault_mcp.config_sections._assembly import (
    to_vault_instances,
    to_vault_settings,
)
from markdown_vault_core.vault import Vault

os.environ["MARKDOWN_VAULT_MCP_SOURCE_DIR"] = "/path/to/vault"
config = ProjectConfig.from_env()
instances = to_vault_instances(config)
settings = to_vault_settings(config, instances=instances)
vault = Vault(
    source_dir=config.source_dir,
    settings=settings,
    embedding_provider=instances.embedding_provider,
    summarizer=instances.summarizer,
    git_strategy=instances.git_strategy,
    on_write=instances.on_write,
)
```

## Migrating from 8.x

The library's settings no longer depend on the server's configuration. Change these imports and calls:

| Up to 8.x | Now |
|---|---|
| `markdown_vault_mcp.config_sections.VaultSettings` | `markdown_vault_core.vault.VaultSettings` |
| `markdown_vault_mcp.config_sections.vault_settings.VaultSettings` | `markdown_vault_core.vault.VaultSettings` |
| any other name in `markdown_vault_mcp.config_sections.vault_settings` | the same name in `markdown_vault_core.vault_settings` |
| `VaultSettings.from_project_config(config)` | `markdown_vault_mcp.config_sections._assembly.settings_from_config(config)`, with the same `embedding_context_length` argument |
| `markdown_vault_mcp.providers.get_embedding_provider(config)` | `get_embedding_provider(EmbeddingProviderSettings(...))`, both from `markdown_vault_core.providers` |
| `markdown_vault_mcp.summarizer.get_summarizer(config)` | `get_summarizer(SummarizerSettings(...))`, both from `markdown_vault_core.summarizer` |
| `markdown_vault_mcp.okf_bundle.build_okf_bundle(vault, config, folder=...)` | `build_okf_bundle(vault, folder=...)` |
| `VaultSettings(report_unresolved_links=...)` and `Vault.report_unresolved_links` | removed: pass `report_unresolved_links=True` to `vault.writer.write`, `edit` or `append` |
| `VaultSettings(max_attachment_size_mb=...)` and `Vault.max_attachment_size_mb` | removed: the library never applied this limit. To apply one, compare `vault.reader.attachment_size(path)` with it before reading |
| `VaultSettings(okf_verify=...)` | removed: it configured a tool of the server. `Vault.okf_capabilities()` and `Vault.okf_stats_report()` no longer have a `verify` entry |

In `EmbeddingProviderSettings`, two fields have other names than in the server's configuration: `openai_embedding_model` is `openai_model`, and `embed_timeout_s` is `timeout`.

## Migrating from 4.x

`to_vault_kwargs` has been removed from both `markdown_vault_mcp.config` and `markdown_vault_mcp.config_sections._assembly`. Replace `Vault(**to_vault_kwargs(config))` with the construction shown above. Resolve `instances` once and pass it to `to_vault_settings` so the provider is loaded once and its context limit determines the chunk size.

For overrides formerly applied to the keyword dictionary, use `dataclasses.replace` on the settings before constructing the vault:

```python { .fragment }
from dataclasses import replace
from pathlib import Path

settings = replace(settings, index_path=Path("/path/to/other-index.db"))
```

Keep collaborator overrides on the corresponding `Vault` keyword arguments.

## API Reference

<!-- vale off -->
::: markdown_vault_mcp.config.ProjectConfig
<!-- vale on -->
