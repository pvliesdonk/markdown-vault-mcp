---
description: "Open a folder of Markdown notes from Python with markdown-vault-core: index, search, write and close."
kind: tutorial
---

# Python library

`markdown-vault-core` is the engine of Markdown Vault MCP as a Python library. A program that uses it needs no server. This page opens a folder of notes, searches it and adds a note.

## Install it

```bash
pip install "markdown-vault-core"
```

The library needs Python 3.11 or newer. The plain package searches by keyword. [Installation](../get-started/installation.md#the-python-library) lists the extras, such as the ones for search by meaning.

## Use it

Replace `/path/to/vault` with a folder that holds Markdown files. The example adds one note to it, `ideas/from-python.md`, so use a copy of your notes if you only want to try it.

```python { .run data-expect="found" }
from pathlib import Path

from markdown_vault_core import Vault, VaultSettings

vault = Vault(
    source_dir=Path("/path/to/vault"),
    settings=VaultSettings(read_only=False),
)

# Read the folder. A new vault has an empty index until you do this.
stats = vault.index.build_index()
print(f"Indexed {stats.documents_indexed} notes")

for hit in vault.reader.search("query text"):
    print(hit.path, hit.title)

# The note is on disk when write() returns; the index follows in the background.
vault.writer.write("ideas/from-python.md", "# From Python\n\nMy first scripted note.")
vault.index.wait_for_drain(timeout=60)

found = vault.reader.search("scripted")
print(f"Found {found[0].path}")
print(vault.reader.read(found[0].path).content)

vault.close()
```

- **Settings go in `VaultSettings`.** A vault is read-only unless you pass `read_only=False`. The index lives in memory unless you give it an `index_path`. The library reads no environment variables for its settings.
- **Close what you passed in yourself.** `close()` releases what the vault opened. An embedding provider or a git strategy that you built stays yours: [close it after the vault](../reference/api/vault.md#ownership).

## Where to go next

- [Vault](../reference/api/vault.md): every setting, and what a vault can do.
- [Facets](../reference/api/facets.md): the operations under `reader`, `writer`, `graph` and `index`.
- [Embedding providers](../reference/api/providers.md): search by meaning.
- [Git integration](../reference/api/git.md): record each change in git.
- [Supported names](../reference/api/supported-names.md): what stays compatible between releases.
