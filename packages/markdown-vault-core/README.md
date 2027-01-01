# markdown-vault-core

The vault library behind [markdown-vault-mcp](https://github.com/pvliesdonk/markdown-vault-mcp), for Python programs that work with a folder of Markdown files and need no server. The two packages are released together, at the same version.

```bash
pip install "markdown-vault-core"
```

```python
from pathlib import Path
from markdown_vault_core import Vault

vault = Vault(source_dir=Path("/path/to/vault"))
vault.index.build_index()
for hit in vault.reader.search("query text"):
    print(hit.path, hit.title)
vault.close()
```

Extras add search by meaning (`embeddings`, `embeddings-api`), summaries (`summarize`) and embeddings in PostgreSQL (`postgres`); `all` installs every one.

- [The Vault API](https://pvliesdonk.github.io/markdown-vault-mcp/latest/reference/api/vault/)
- [Supported names](https://pvliesdonk.github.io/markdown-vault-mcp/latest/reference/api/supported-names/): what a program can rely on, all imported from `markdown_vault_core`
- [Moving from markdown-vault-mcp 8.x](https://pvliesdonk.github.io/markdown-vault-mcp/latest/reference/api/moving-from-8/)
