---
description: "The embedding providers the library supports, and how one is chosen."
kind: reference
---

# Embedding Providers

The `providers` module defines an abstract base class for embedding providers and four concrete implementations for OpenAI, Voyage AI, Ollama, and FastEmbed.

The installed package carries its type annotations through a PEP 561 marker.
Type checkers can check subclasses of `EmbeddingProvider` against the installed
library without adding the source checkout to their search path.
Using a built-in provider is supported. Writing one of your own is not yet
([#2011](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2011)): what
the vault asks of an `EmbeddingProvider` can change in any release.

`EmbeddingProvider` itself is supported as a name for annotations, such as on a
function that builds a provider and hands it to a `Vault`. Its members carry no
promise. Those of the four built-in classes do, and `get_embedding_provider()`
always returns one of the four.

## Quick Start

```python { .fragment }
from markdown_vault_core import (
    EmbeddingProviderSettings,
    get_embedding_provider,
)

# Name a provider, or call get_embedding_provider() to detect one
provider = get_embedding_provider(
    EmbeddingProviderSettings(provider="ollama", ollama_model="nomic-embed-text")
)

# Embed a batch of texts
vectors = provider.embed(["hello world", "example text"])
print(f"Dimension: {provider.dimension}")
```

## Provider Selection

`get_embedding_provider()` reads no environment variables: everything it uses
is in the `EmbeddingProviderSettings` you pass. Set `provider` to `"openai"`,
`"voyage"`, `"ollama"` or `"fastembed"` to choose one. Without it, the function
takes the first provider available:

1. **OpenAI** (if `openai_api_key` is set)
2. **Ollama** (if a server answers at `ollama_host`)
3. **FastEmbed** (if the package is installed)

For another OpenAI-compatible API, set `openai_base_url` and `openai_model`.

`voyage` is a preset over the same OpenAI-compatible transport, pinned to
`https://api.voyageai.com/v1` and configured with `voyage_api_key` and
`voyage_model`. It is never auto-detected: select it explicitly.

The MCP server fills these settings from its environment variables, which are
in the [configuration reference](../configuration.md).

## Documents and Queries

`EmbeddingProvider` has two embedding doors. `embed()` is the document side,
used everywhere text is embedded for storage; `embed_query()` is the search
side. Only `embed()` is abstract. `embed_query()` defaults to it, so a
provider whose model draws no query/document distinction writes nothing
extra and embeds both sides identically.

```python { .fragment }
vectors = provider.embed(["a stored note"])       # index side
query_vector = provider.embed_query(["a search"])  # search side
```

`VoyageProvider` overrides both, sending Voyage's `input_type` parameter so
the vendor prepends its document or query retrieval prompt. Because that
changes the embedding space, it also reports a non-empty `provider_variant`,
which the vector sidecar records next to the provider and model names.

## API Reference

<!-- vale off -->
::: markdown_vault_core.EmbeddingProvider
    options:
      members: false

::: markdown_vault_core.OllamaProvider

::: markdown_vault_core.OpenAIProvider

::: markdown_vault_core.VoyageProvider

::: markdown_vault_core.FastEmbedProvider

::: markdown_vault_core.EmbeddingProviderSettings

::: markdown_vault_core.get_embedding_provider
<!-- vale on -->
