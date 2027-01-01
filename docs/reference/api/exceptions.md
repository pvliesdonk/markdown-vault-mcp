---
description: "The exceptions the library raises, and what each one means."
kind: reference
---

# Exceptions

Import every exception from `markdown_vault_core`.

```python { .fragment }
from markdown_vault_core import DocumentNotFoundError, ReadOnlyError
```

Most exceptions inherit from `MarkdownMCPError`, so callers can catch the base class to handle any library error. The one exception is `ConfigurationError`, which is not a `MarkdownMCPError` subclass (see [Configuration Errors](#configuration-errors)). Startup config failures are meant to fail hard rather than be caught by a library-error handler.

## Base Exception

<!-- vale off -->
::: markdown_vault_core.MarkdownMCPError
<!-- vale on -->

## Request Errors

`InvalidRequestError` marks a request the caller must change, such as a path
outside the vault or a heading the document does not have. It is also a
`ValueError`, so an `except ValueError` handler still catches it.
`DocumentNotFoundError` is its subclass.

<!-- vale off -->
::: markdown_vault_core.InvalidRequestError

::: markdown_vault_core.SummarizeTimeoutError

::: markdown_vault_core.NoteTooLargeError

::: markdown_vault_core.EmbeddingsNotConfiguredError

::: markdown_vault_core.ExactQueriesNotSupportedError

::: markdown_vault_core.SubmodulePathError
<!-- vale on -->

## Document Errors

<!-- vale off -->
::: markdown_vault_core.DocumentNotFoundError

::: markdown_vault_core.DocumentUnreadableError

::: markdown_vault_core.DocumentExistsError

::: markdown_vault_core.EditConflictError

::: markdown_vault_core.ConcurrentModificationError

::: markdown_vault_core.FolderMoveInterruptedError

::: markdown_vault_core.OkfLogRepairInterruptedError
<!-- vale on -->

## Access Errors

<!-- vale off -->
::: markdown_vault_core.ReadOnlyError
<!-- vale on -->

## Vault, index and history errors

<!-- vale off -->
::: markdown_vault_core.VaultUnavailableError

::: markdown_vault_core.IndexUnavailableError

::: markdown_vault_core.EmbeddingsNotPublishedError

::: markdown_vault_core.EmbeddingsRebuildFailedError

::: markdown_vault_core.EmbeddingImportRefused

::: markdown_vault_core.NoHistoryError
<!-- vale on -->

## Store open outcomes

Opening a store fails in one of five ways, each its own subclass of `StoreOpenError`. None of them means the store is empty: a vault that cannot open its store never builds over it.

<!-- vale off -->
::: markdown_vault_core.StoreOpenError

::: markdown_vault_core.StoreNotConfiguredError

::: markdown_vault_core.StoreUnavailableError

::: markdown_vault_core.StoreBusyError

::: markdown_vault_core.StoreIncompatibleError

::: markdown_vault_core.StoreUnsupportedSchemaError

::: markdown_vault_core.StoreCorruptError
<!-- vale on -->

## Configuration Errors

`ConfigurationError` is raised for settings that cannot work, such as an unknown
provider name or a value outside its range. The server raises it for its
environment variables too. Unlike the other exceptions on this page it is not
a subclass of `MarkdownMCPError`.

<!-- vale off -->
::: markdown_vault_core.ConfigurationError
<!-- vale on -->
