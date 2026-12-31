---
description: "The exceptions the library raises, and what each one means."
kind: reference
---

# Exceptions

All exceptions are importable from the `markdown_vault_core.exceptions` module.

```python { .fragment }
from markdown_vault_core.exceptions import DocumentNotFoundError, ReadOnlyError
```

Most exceptions inherit from `MarkdownMCPError`, so callers can catch the base class to handle any library error. The one exception is `ConfigurationError`, which is not a `MarkdownMCPError` subclass (see [Configuration Errors](#configuration-errors)). Startup config failures are meant to fail hard rather than be caught by a library-error handler.

## Base Exception

<!-- vale off -->
::: markdown_vault_core.exceptions.MarkdownMCPError
<!-- vale on -->

## Request Errors

`InvalidRequestError` marks a request the caller must change, such as a path
outside the vault or a heading the document does not have. It is also a
`ValueError`, so an `except ValueError` handler still catches it.
`DocumentNotFoundError` is its subclass.

<!-- vale off -->
::: markdown_vault_core.exceptions.InvalidRequestError

::: markdown_vault_core.exceptions.SummarizeTimeoutError

::: markdown_vault_core.exceptions.NoteTooLargeError
<!-- vale on -->

## Document Errors

<!-- vale off -->
::: markdown_vault_core.exceptions.DocumentNotFoundError

::: markdown_vault_core.exceptions.DocumentUnreadableError

::: markdown_vault_core.exceptions.DocumentExistsError

::: markdown_vault_core.exceptions.EditConflictError

::: markdown_vault_core.exceptions.ConcurrentModificationError
<!-- vale on -->

## Access Errors

<!-- vale off -->
::: markdown_vault_core.exceptions.ReadOnlyError
<!-- vale on -->

## Store open outcomes

Opening a store fails in one of five ways, each its own subclass of `StoreOpenError`. None of them means the store is empty: a vault that cannot open its store never builds over it.

<!-- vale off -->
::: markdown_vault_core.exceptions.StoreOpenError

::: markdown_vault_core.exceptions.StoreNotConfiguredError

::: markdown_vault_core.exceptions.StoreUnavailableError

::: markdown_vault_core.exceptions.StoreIncompatibleError

::: markdown_vault_core.exceptions.StoreUnsupportedSchemaError

::: markdown_vault_core.exceptions.StoreCorruptError
<!-- vale on -->

## Configuration Errors

`markdown_vault_core.exceptions.ConfigurationError` is the server's one config
error. It is raised for invalid or out-of-range configuration at
startup (such as a non-numeric env var, a value outside its documented range, or a
missing required variable). Unlike the other exceptions on this page it is not
a subclass of `MarkdownMCPError`.
