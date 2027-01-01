"""Manager modules for markdown-vault-core."""

from markdown_vault_core.managers.document import DocumentManager
from markdown_vault_core.managers.index import IndexManager
from markdown_vault_core.managers.link import LinkManager
from markdown_vault_core.managers.search import SearchManager

__all__ = ["DocumentManager", "IndexManager", "LinkManager", "SearchManager"]
